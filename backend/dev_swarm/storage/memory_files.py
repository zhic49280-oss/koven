"""长期记忆文件的读取与清空（storage 层，含原子写）。

桌面端「记忆可看可清」的落盘侧实现：``<home>/memories/MEMORY.md``（长期事实）与
``<home>/memories/USER.md``（用户画像）。本模块只做**文件 IO**，路由与响应形状在
``api/memory.py``；API 层据此实现 ``GET/DELETE /api/v1/memory``。

设计约束：

- **只碰这两个文件**：``target`` 只认 ``memory`` / ``user``，由固定映射解析成文件名，
  调用方永远无法拼出任意路径；
- **清空 = 写回模板**：清空后保留标题/引用等模板骨架，正文归零；写盘走同目录临时
  文件 + :func:`os.replace`，失败清理临时文件，不留半截文件；
- **字符口径**：``chars`` 只算正文（标题 ``#``、引用 ``>``、分隔线、空条目与空行都不
  计），与 :mod:`dev_swarm.runtime.memory_store` 的「模板视为空」判定一致——模板文件
  的 ``chars`` 恒为 ``0``，界面据此显示空态；
- **不抛**：文件缺失/目录/权限/坏编码一律降级为空内容（``exists=False`` 或空串），
  记忆页不能因为一个坏文件整页失败。

分层：本模块属 ``storage``（第 1 层），只依赖同层 ``app_config`` / ``layout`` /
``paths``，不得 import ``runtime`` / ``tools`` / ``api``。
"""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path
from typing import Any, Final

from .app_config import ConfigError, load_config
from .layout import MEMORY_TEMPLATE, USER_TEMPLATE
from .paths import AppPaths

__all__ = [
    "MEMORY_DIR",
    "MEMORY_FILE",
    "TARGETS",
    "USER_FILE",
    "MemoryFile",
    "clear_memory_file",
    "count_body_chars",
    "load_memory_files",
    "read_memory_file",
]

#: 家目录下长期记忆目录（相对数据根）。
MEMORY_DIR: Final = "memories"
#: 长期记忆文件名。
MEMORY_FILE: Final = "MEMORY.md"
#: 用户画像文件名。
USER_FILE: Final = "USER.md"
#: 固定顺序：GET 响应里 ``files`` 先 memory 后 user。
TARGETS: Final[tuple[str, ...]] = ("memory", "user")

#: ``target`` → 固定文件名（唯一允许读写的两个文件）。
_TARGET_FILES: Final[dict[str, str]] = {"memory": MEMORY_FILE, "user": USER_FILE}
#: ``target`` → 配置里的字符上限键。
_LIMIT_KEYS: Final[dict[str, str]] = {
    "memory": "memory_char_limit",
    "user": "user_char_limit",
}
#: 代码内兜底上限，与 ``MemoryConfig`` / ``config.yaml`` 模板一致。
_DEFAULT_LIMITS: Final[dict[str, int]] = {"memory": 8_000, "user": 4_000}
#: ``target`` → 清空后写回的模板。
_TARGET_TEMPLATES: Final[dict[str, str]] = {"memory": MEMORY_TEMPLATE, "user": USER_TEMPLATE}

#: 单文件读取上限（字节），防止误把超大文件读进内存。
MEMORY_READ_BYTES: Final = 256 * 1024

#: 纯装饰行：标题/引用/注释前缀。
_DECORATION_PREFIXES: Final = ("#", ">", "<!--", "-->")
#: 只有空条目 ``-`` / ``*`` / ``+`` 时不算正文。
_EMPTY_BULLET_RE: Final = re.compile(r"^[-*+]\s*$")
#: 纯分隔线（``---`` / ``***`` / ``___``）。
_RULE_RE: Final = re.compile(r"^([-*_])\1{2,}\s*$")


class MemoryTargetError(ValueError):
    """``target`` 不是 ``memory`` / ``user``（路由据此回 404）。"""


def _resolve(paths: AppPaths | str | os.PathLike[str] | None) -> AppPaths:
    if isinstance(paths, AppPaths):
        return paths
    # 读取路径不该顺手创建目录。
    return AppPaths(paths, create=False)


def _memories_dir(paths: AppPaths) -> Path:
    return paths.root / MEMORY_DIR


def _file_for(target: str) -> tuple[str, str]:
    """校验 ``target`` 并返回 ``(文件名, 模板)``；非法值抛 :class:`MemoryTargetError`。"""

    if target not in _TARGET_FILES:
        raise MemoryTargetError(f"未知 target：{target!r}（只允许 memory / user）")
    return _TARGET_FILES[target], _TARGET_TEMPLATES[target]


def count_body_chars(text: str) -> int:
    """统计「正文」字符数：标题/引用/注释/分隔线/空条目/空行都不计入。

    逐行去掉首尾空白后累加长度；只有空标题/空条目的模板因此得 ``0``，与
    :class:`~dev_swarm.runtime.memory_store.MemoryBundle` 的「模板视为空」一致。
    """

    total = 0
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith(_DECORATION_PREFIXES):
            continue
        if _EMPTY_BULLET_RE.match(line) or _RULE_RE.match(line):
            continue
        total += len(line)
    return total


def read_memory_file(
    paths: AppPaths | str | os.PathLike[str] | None, target: str
) -> tuple[str, bool]:
    """读取单个记忆文件，返回 ``(内容, 是否存在)``；读不了按空串 + 是否在盘处理。"""

    file_name, _tpl = _file_for(target)
    path = _memories_dir(_resolve(paths)) / file_name
    try:
        if not path.is_file():
            return "", False
        with path.open("rb") as handle:
            raw = handle.read(MEMORY_READ_BYTES)
        return raw.decode("utf-8-sig"), True
    except (OSError, UnicodeDecodeError):
        # 目录/权限/坏编码：内容是空串，但只要文件在盘就照实报 exists。
        try:
            exists = path.is_file()
        except OSError:
            exists = False
        return "", exists


def _memory_section(config: Any, paths: AppPaths) -> Any:
    """取 ``config.memory``；``config`` 为 None 时按 ``<home>/config.yaml`` 读一次。"""

    resolved = config
    if resolved is None:
        try:
            resolved = load_config(paths)
        except (ConfigError, OSError, UnicodeError):
            resolved = None
    return getattr(resolved, "memory", None)


def _limit_for(section: Any, target: str) -> int:
    key = _LIMIT_KEYS[target]
    value = getattr(section, key, None) if section is not None else None
    try:
        limit = int(value)
    except (TypeError, ValueError):
        limit = _DEFAULT_LIMITS[target]
    return max(0, limit)


def _enabled(section: Any) -> bool:
    if section is None:
        return True
    return bool(getattr(section, "enabled", True))


class MemoryFile:
    """单个记忆文件的只读快照（``chars`` 为正文口径）。"""

    __slots__ = ("target", "path", "content", "chars", "limit", "exists")

    def __init__(
        self,
        *,
        target: str,
        path: str,
        content: str,
        chars: int,
        limit: int,
        exists: bool,
    ) -> None:
        self.target = target
        self.path = path
        self.content = content
        self.chars = chars
        self.limit = limit
        self.exists = exists

    def as_payload(self) -> dict[str, Any]:
        return {
            "target": self.target,
            "path": self.path,
            "content": self.content,
            "chars": self.chars,
            "limit": self.limit,
            "exists": self.exists,
        }


def load_memory_files(
    paths: AppPaths | str | os.PathLike[str] | None = None,
    config: Any = None,
) -> dict[str, Any]:
    """读取两个记忆文件，组装 ``GET /memory`` 的响应体。

    顺序固定 ``memory`` → ``user``；``chars`` 只算正文；``path`` 用相对数据根的
    ``memories/<FILE>`` 标签（不泄露绝对家目录，也不含任何密钥）。开关 ``enabled``
    取自 ``config.memory.enabled``（缺省视为开）。
    """

    resolved = _resolve(paths)
    section = _memory_section(config, resolved)

    files: list[dict[str, Any]] = []
    for target in TARGETS:
        content, exists = read_memory_file(resolved, target)
        file_name = _TARGET_FILES[target]
        files.append(
            MemoryFile(
                target=target,
                path=f"{MEMORY_DIR}/{file_name}",
                content=content,
                chars=count_body_chars(content),
                limit=_limit_for(section, target),
                exists=exists,
            ).as_payload()
        )
    return {"files": files, "enabled": _enabled(section)}


def _atomic_write(path: Path, text: str) -> None:
    """同目录临时文件 + ``os.replace``；失败清理临时文件，不留半截文件。"""

    data = text.encode("utf-8")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
        )
    except OSError:
        raise
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:  # pragma: no cover - best effort
                pass


def clear_memory_file(
    paths: AppPaths | str | os.PathLike[str] | None, target: str
) -> int:
    """把单个记忆文件清空为模板（保留标题行），返回清空后的正文 ``chars``（恒 0）。

    非法 ``target`` 抛 :class:`MemoryTargetError`（路由回 404 且不动任何文件）。
    """

    file_name, template = _file_for(target)
    path = _memories_dir(_resolve(paths)) / file_name
    _atomic_write(path, template)
    return count_body_chars(template)
