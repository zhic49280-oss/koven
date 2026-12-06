"""多模态附件落盘（P1-07）：魔数校验、原子写入、按会话清理。

设计约束（05 P1-07 / 03 §4.3 / ARCHITECTURE §2）：

- 目录固定为 ``<root>/attachments/<session_id>/<att_id>.<ext>``；API 层只做
  HTTP 适配，任何磁盘读写（含流式下载的块读取）都留在本模块；
- **只看二进制魔数，不看后缀**：PNG / JPEG / GIF / WEBP 四种安全位图，其余
  （SVG / HTML / 文本）一律拒绝，避免把可执行内容当图片回显造成 XSS；
- 单文件上限 15MB；先校验再落盘，超限不会留下半截文件；
- 原子命名：同目录临时文件 + ``fsync`` + ``os.replace``，读者永远看不到半截
  图片；文件名由进程生成 ``uuid4().hex``，原始文件名只进元数据，不参与路径；
- 每个附件旁边有一份 ``<att_id>.meta.json``（绝不包含图片 Base64），
  ``cleanup_orphans()`` 依据它清理崩溃/中断留下的无主文件。

本模块只依赖标准库与同层 ``paths``（storage 层只依赖 ``schemas``，见
ARCHITECTURE §2.1）。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, BinaryIO, Final, Iterator, Mapping

from .paths import AppPaths, PathEscapeError, _validate_component

__all__ = [
    "AttachmentMeta",
    "AttachmentStore",
    "AttachmentError",
    "AttachmentTooLargeError",
    "UnsupportedAttachmentError",
    "MAX_ATTACHMENT_BYTES",
    "ALLOWED_MIME_TYPES",
    "MIME_BY_EXT",
]

#: 单文件上限：15MB（05 P1-07 冻结；超限在写入前拒绝）。
MAX_ATTACHMENT_BYTES: Final = 15 * 1024 * 1024
#: 流式读取块大小。
CHUNK_SIZE: Final = 64 * 1024

#: 扩展名 → MIME。扩展名只由魔数决定，用户给的后缀仅作提示。
MIME_BY_EXT: Final[dict[str, str]] = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "gif": "image/gif",
    "webp": "image/webp",
}
ALLOWED_MIME_TYPES: Final[frozenset[str]] = frozenset(MIME_BY_EXT.values())

_META_SUFFIX: Final = ".meta.json"
_ATT_ID_RE: Final = re.compile(r"^[0-9a-f]{32}$")
_TEMP_MARKERS: Final = (".upload-", ".tmp")
#: JPEG SOF 标记（C0-C3 / C5-C7 / C9-CB / CD-CF）。
_JPEG_SOF_MARKERS: Final[frozenset[int]] = frozenset(
    {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
)


class AttachmentError(ValueError):
    """附件校验/落盘失败的基类；API 层据此返回 4xx。"""


class UnsupportedAttachmentError(AttachmentError):
    """内容不是允许的安全位图（SVG/HTML/文本/未知二进制）。"""


class AttachmentTooLargeError(AttachmentError):
    """文件超过 :data:`MAX_ATTACHMENT_BYTES`。"""


@dataclass(frozen=True)
class AttachmentMeta:
    """一个已落盘附件的元数据；``ext`` 由魔数决定，``filename`` 仅作展示。"""

    id: str
    project_id: str
    session_id: str
    filename: str
    mime: str
    size: int
    ext: str
    width: int | None = None
    height: int | None = None
    created_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class _OpenedAttachment:
    meta: AttachmentMeta
    handle: BinaryIO


# ---------------------------------------------------------------------------
# 魔数识别与尺寸解析
# ---------------------------------------------------------------------------


def _detect_raster(data: bytes) -> tuple[str, str, int | None, int | None]:
    """按魔数识别格式，返回 ``(mime, ext, width, height)``；不识别的抛异常。"""
    if not data:
        raise UnsupportedAttachmentError("empty file is not a valid image")
    if len(data) > MAX_ATTACHMENT_BYTES:
        raise AttachmentTooLargeError(
            f"file too large: {len(data)} bytes exceeds {MAX_ATTACHMENT_BYTES} byte limit"
        )

    head = data[:512].lstrip(b"\xef\xbb\xbf \t\r\n")
    lowered = head[:64].lower()
    # 明确拒绝标记文本：SVG / HTML / XML。只看开头，避免二进制图片里偶然出现
    # "<svg" 这类字节序列被误杀；即使它们伪造成 .png，魔数校验也会在下面拒绝。
    if lowered.startswith(b"<svg"):
        raise UnsupportedAttachmentError("SVG content is not allowed; only raster images are accepted")
    if head.startswith(b"<") or lowered.startswith((b"<!doctype html", b"<?xml", b"<html")):
        raise UnsupportedAttachmentError("text/HTML content is not allowed; only raster images are accepted")

    # PNG: \x89PNG\r\n\x1a\n
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        width = height = None
        if len(data) >= 24 and data[12:16] == b"IHDR":
            width = int.from_bytes(data[16:20], "big")
            height = int.from_bytes(data[20:24], "big")
        return "image/png", "png", width, height

    # JPEG: \xff\xd8\xff
    if data.startswith(b"\xff\xd8\xff"):
        width, height = _jpeg_size(data)
        return "image/jpeg", "jpg", width, height

    # GIF: GIF87a / GIF89a
    if data.startswith(b"GIF8"):
        width = height = None
        if len(data) >= 10:
            width = int.from_bytes(data[6:8], "little")
            height = int.from_bytes(data[8:10], "little")
        return "image/gif", "gif", width, height

    # WEBP: RIFF....WEBP
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        width, height = _webp_size(data)
        return "image/webp", "webp", width, height

    raise UnsupportedAttachmentError(
        "unsupported file type: signature does not match png/jpeg/gif/webp"
    )


def _jpeg_size(data: bytes) -> tuple[int | None, int | None]:
    """扫描 JPEG 段，从 SOF 段读取宽高；解析失败返回 ``(None, None)``。"""
    index = 2
    length = len(data)
    while index + 4 <= length:
        if data[index] != 0xFF:
            index += 1
            continue
        marker = data[index + 1]
        if marker == 0xFF:  # 填充字节
            index += 1
            continue
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            index += 2
            continue
        if marker == 0xD9 or marker == 0xDA:  # EOI / SOS 之后不会再有 SOF
            break
        segment_length = int.from_bytes(data[index + 2 : index + 4], "big")
        if segment_length < 2:
            break
        if marker in _JPEG_SOF_MARKERS and index + 9 <= length:
            height = int.from_bytes(data[index + 5 : index + 7], "big")
            width = int.from_bytes(data[index + 7 : index + 9], "big")
            return width, height
        index += 2 + segment_length
    return None, None


def _webp_size(data: bytes) -> tuple[int | None, int | None]:
    """解析 VP8 / VP8L / VP8X 的 canvas 尺寸；解析失败返回 ``(None, None)``。"""
    if len(data) < 30:
        return None, None
    chunk = data[12:16]
    if chunk == b"VP8X":
        width = 1 + int.from_bytes(data[24:27], "little")
        height = 1 + int.from_bytes(data[27:30], "little")
        return width, height
    if chunk == b"VP8L" and len(data) >= 25:
        bits = int.from_bytes(data[21:25], "little")
        width = (bits & 0x3FFF) + 1
        height = ((bits >> 14) & 0x3FFF) + 1
        return width, height
    if chunk == b"VP8 " and len(data) >= 30:
        width = int.from_bytes(data[26:28], "little") & 0x3FFF
        height = int.from_bytes(data[28:30], "little") & 0x3FFF
        return width, height
    return None, None


# ---------------------------------------------------------------------------
# 元数据校验
# ---------------------------------------------------------------------------


def _clean_filename(filename: str | None) -> str:
    """只保留 basename 与安全字符，供展示用；绝不参与磁盘路径。"""
    raw = str(filename or "").replace("\\", "/").split("/")[-1].strip()
    raw = "".join(char for char in raw if char.isprintable() and char not in "\x00")
    if not raw:
        return "upload"
    return raw[:180]


def _parse_meta(raw: Mapping[str, Any], *, expected_session: str) -> AttachmentMeta | None:
    """严格校验元数据 JSON；任何字段不合法都返回 ``None``（按损坏处理）。"""
    try:
        att_id = str(raw["id"])
        session_id = str(raw["session_id"])
        ext = str(raw["ext"])
        mime = str(raw["mime"])
        size = int(raw["size"])
        project_id = str(raw["project_id"])
        filename = _clean_filename(raw.get("filename"))
        width = raw.get("width")
        height = raw.get("height")
        created_at = float(raw.get("created_at", 0.0))
    except (KeyError, TypeError, ValueError):
        return None
    if not _ATT_ID_RE.match(att_id):
        return None
    if session_id != expected_session or session_id != _safe_component(session_id, "session_id"):
        return None
    if ext not in MIME_BY_EXT or MIME_BY_EXT[ext] != mime:
        return None
    if size < 0 or size > MAX_ATTACHMENT_BYTES:
        return None
    if width is not None and (not isinstance(width, int) or width < 0):
        return None
    if height is not None and (not isinstance(height, int) or height < 0):
        return None
    if project_id != _safe_component(project_id, "project_id"):
        return None
    return AttachmentMeta(
        id=att_id,
        project_id=project_id,
        session_id=session_id,
        filename=filename,
        mime=mime,
        size=size,
        ext=ext,
        width=width,
        height=height,
        created_at=created_at,
    )


def _safe_component(value: str, label: str) -> str | None:
    try:
        return _validate_component(value, label)
    except PathEscapeError:
        return None


# ---------------------------------------------------------------------------
# AttachmentStore
# ---------------------------------------------------------------------------


class AttachmentStore:
    """``attachments/`` 目录的唯一读写门面。"""

    def __init__(self, paths: AppPaths | str | os.PathLike[str] | None = None) -> None:
        if isinstance(paths, AppPaths):
            self.paths = paths
        else:
            self.paths = AppPaths(paths)
        self._root = self.paths.attachments_dir

    # ---- 路径 ---------------------------------------------------------
    @property
    def root(self) -> Path:
        return self._root

    def session_dir(self, session_id: str) -> Path:
        """``attachments/<session_id>``；session_id 必须是单个安全路径段。"""
        sid = _validate_component(session_id, "session_id")
        return self.paths.resolve_inside(self._root / sid)

    def _attachment_path(self, meta: AttachmentMeta) -> Path:
        session_dir = self.session_dir(meta.session_id)
        return self.paths.resolve_inside(session_dir / f"{meta.id}.{meta.ext}")

    def _meta_path(self, session_id: str, att_id: str) -> Path:
        session_dir = self.session_dir(session_id)
        return self.paths.resolve_inside(session_dir / f"{att_id}{_META_SUFFIX}")

    # ---- 写 -----------------------------------------------------------
    def save(
        self,
        project_id: str,
        session_id: str,
        filename: str | None,
        data: bytes,
    ) -> AttachmentMeta:
        """校验并原子落盘，返回元数据；失败时目录内不留下任何半成品。"""
        project = _validate_component(project_id, "project_id")
        session = _validate_component(session_id, "session_id")
        payload = bytes(data)
        if len(payload) > MAX_ATTACHMENT_BYTES:
            raise AttachmentTooLargeError(
                f"file too large: {len(payload)} bytes exceeds {MAX_ATTACHMENT_BYTES} byte limit"
            )
        mime, ext, width, height = _detect_raster(payload)

        session_dir = self.session_dir(session)
        session_dir.mkdir(parents=True, exist_ok=True)

        att_id = uuid.uuid4().hex
        final_path = self.paths.resolve_inside(session_dir / f"{att_id}.{ext}")
        meta = AttachmentMeta(
            id=att_id,
            project_id=project,
            session_id=session,
            filename=_clean_filename(filename),
            mime=mime,
            size=len(payload),
            ext=ext,
            width=width,
            height=height,
            created_at=time.time(),
        )
        meta_path = self._meta_path(session, att_id)

        fd, temp_name = tempfile.mkstemp(prefix=".upload-", suffix=".tmp", dir=str(session_dir))
        temp_path = Path(temp_name)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, final_path)
            self._atomic_write_json(meta_path, meta.to_dict())
        except BaseException:
            for leftover in (temp_path, final_path, meta_path):
                try:
                    leftover.unlink()
                except OSError:
                    pass
            raise
        return meta

    @staticmethod
    def _atomic_write_json(target: Path, value: Mapping[str, Any]) -> None:
        """元数据同样原子写：临时文件 + fsync + ``os.replace``。"""
        payload = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        fd, temp_name = tempfile.mkstemp(prefix=".meta-", suffix=".tmp", dir=str(target.parent))
        temp_path = Path(temp_name)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, target)
        except BaseException:
            try:
                temp_path.unlink()
            except OSError:
                pass
            raise

    # ---- 读 -----------------------------------------------------------
    def get(self, att_id: str) -> AttachmentMeta | None:
        """按全局唯一 id 查元数据；文件缺失或元数据损坏都返回 ``None``。"""
        if not _ATT_ID_RE.match(str(att_id or "")):
            return None
        for meta_path in sorted(self._root.glob(f"*/{att_id}{_META_SUFFIX}")):
            session = meta_path.parent.name
            meta = self._read_meta(meta_path, expected_session=session)
            if meta is None:
                continue
            if not self._attachment_path(meta).is_file():
                continue
            return meta
        return None

    def read_bytes(self, att_id: str) -> tuple[AttachmentMeta, bytes] | None:
        """读取完整字节（仅供测试/小图内嵌；HTTP 下载走 :meth:`stream`）。"""
        opened = self._open(att_id)
        if opened is None:
            return None
        with opened.handle as handle:
            return opened.meta, handle.read()

    def stream(self, att_id: str) -> tuple[AttachmentMeta, Iterator[bytes]] | None:
        """打开文件并返回分块迭代器；磁盘 IO 全部留在 storage 层。"""
        opened = self._open(att_id)
        if opened is None:
            return None

        def _chunks() -> Iterator[bytes]:
            with opened.handle as handle:
                while True:
                    chunk = handle.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    yield chunk

        return opened.meta, _chunks()

    def _open(self, att_id: str) -> _OpenedAttachment | None:
        meta = self.get(att_id)
        if meta is None:
            return None
        try:
            handle = self._attachment_path(meta).open("rb")
        except OSError:
            return None
        return _OpenedAttachment(meta=meta, handle=handle)

    def _read_meta(self, meta_path: Path, *, expected_session: str) -> AttachmentMeta | None:
        try:
            raw = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return None
        if not isinstance(raw, dict):
            return None
        return _parse_meta(raw, expected_session=expected_session)

    # ---- 清理 ---------------------------------------------------------
    def delete(self, att_id: str) -> AttachmentMeta | None:
        """删除附件本体与它的元数据记录；不存在返回 ``None``。

        Koven 的附件**没有独立 DB 表**：一份附件 = 目录里的 ``<att_id>.<ext>``
        数据文件 + 同目录的 ``<att_id>.meta.json`` 记录（DB 只在
        ``chat_turns.attachments_json`` / ``board_messages.attachments_json``
        里持有引用）。因此这里的「删记录」就是删这份 sidecar，顺序是先真数据、
        后记录：

        - 图片 unlink 失败（占用 / 权限）→ ``OSError`` 原样抛出，记录保留，
          调用方拿到 5xx 而不是一个假的「已删除」；
        - 记录 unlink 失败 → 同样抛出：此时图片已不存在，``get()`` 自然返回
          ``None``（下次下载 404），不会留下可下载的残片；
        - 非法 / 不存在的 id 返回 ``None``（API 层映射 404），不做目录猜测。
        """

        meta = self.get(att_id)
        if meta is None:
            return None
        self._attachment_path(meta).unlink()
        self._meta_path(meta.session_id, meta.id).unlink()
        return meta

    def delete_session(self, session_id: str) -> bool:
        """同步删除整个会话附件目录；目录不存在返回 ``False``。"""
        session_dir = self.session_dir(session_id)
        if not session_dir.exists():
            return False
        shutil.rmtree(session_dir)
        return True

    def cleanup_orphans(self) -> list[str]:
        """清理无元数据的残留图片、悬空元数据与中断临时文件。

        返回被删除的绝对路径列表（按字典序），便于日志与测试断言。目录结构为
        ``attachments/<session>/``，根下其他文件不在本方法职责内。
        """
        removed: list[str] = []
        if not self._root.is_dir():
            return removed
        for session_dir in sorted(path for path in self._root.iterdir() if path.is_dir()):
            known: dict[str, AttachmentMeta] = {}
            meta_files: dict[str, Path] = {}
            for meta_path in session_dir.glob(f"*{_META_SUFFIX}"):
                att_id = meta_path.name[: -len(_META_SUFFIX)]
                meta = (
                    self._read_meta(meta_path, expected_session=session_dir.name)
                    if _ATT_ID_RE.match(att_id)
                    else None
                )
                if meta is None:
                    self._unlink(meta_path, removed)
                    continue
                known[att_id] = meta
                meta_files[att_id] = meta_path

            for entry in sorted(session_dir.iterdir()):
                if not entry.is_file():
                    continue
                name = entry.name
                if any(marker in name for marker in _TEMP_MARKERS):
                    self._unlink(entry, removed)
                    continue
                if name.endswith(_META_SUFFIX):
                    continue
                if entry.suffix.lstrip(".").lower() not in MIME_BY_EXT:
                    # 非白名单位图（例如崩溃后误落盘的文件）一律清掉。
                    self._unlink(entry, removed)
                    continue
                att_id = entry.stem
                meta = known.get(att_id)
                if meta is None or entry.suffix.lstrip(".").lower() != meta.ext:
                    self._unlink(entry, removed)

            for att_id, meta_path in meta_files.items():
                if not self._attachment_path(known[att_id]).is_file():
                    self._unlink(meta_path, removed)

            # 清空后的会话目录一并移除，避免磁盘上留下空壳。
            try:
                next(session_dir.iterdir())
            except StopIteration:
                try:
                    session_dir.rmdir()
                except OSError:
                    pass
        return sorted(removed)

    @staticmethod
    def _unlink(path: Path, removed: list[str]) -> None:
        try:
            path.unlink()
        except OSError:
            return
        removed.append(str(path))
