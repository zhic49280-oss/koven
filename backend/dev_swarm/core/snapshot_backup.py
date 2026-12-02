"""非 Git ``direct_workspace`` 的增量快照备份 / 完整还原（P2-05）。

为什么需要它
------------
非 Git 项目没有 Worktree / commit 可用，写会话直接作用于用户目录。Wave 开始前必须把
目标文件冻结到 ``<DEV_SWARM_HOME>/snapshots/<proj8>/<sess8>/wave_<n>/``，任何一次
写坏都能逐字节回滚。目录布局与 01 §4.8 / P1-05 的 ``snapshots`` 受管目录一致。

增量规则
--------
每次 :meth:`SnapshotBackup.backup` 读取该会话**上一个** manifest（任意 kind），逐文件
比对 SHA256：

- 内容相同 → 不复制，manifest 里沿用 ``stored_wave``（指向内容实际所在的旧 Wave）；
- 内容变化 / 新文件 → 复制到当前 Wave，``stored_wave = 当前 Wave``。

因此 Wave 目录只存「相对上次有变动的文件」，但 manifest 始终记录完整文件集合，还原时
可沿 ``stored_wave`` 链取回任意版本。还原前自动追加一次 ``kind='pre_restore'`` 快照，
保证「回滚的回滚」也可用。

还原语义
--------
:meth:`restore` 做两件事：

1. 把目标 Wave 的每个文件按 manifest 的 SHA256 校验后原子写回（先写同目录临时文件再
   ``os.replace``，不会出现半文件）；
2. 删除快照之后新增的文件：目录型 scope 内的全部多余文件、历史 manifest 中已不存在的
   文件，以及显式文件所在目录中 mtime 晚于目标快照的新增文件。

体积红线
--------
单会话快照累计体积（所有 Wave 实际落盘文件之和）上限 :attr:`MAX_TOTAL_BYTES` =
200MB；超限在**写入任何文件前**抛 :class:`SnapshotError`（``SNAPSHOT_TOO_LARGE``）。

分层：``core``（第 2 层）同步模块，只依赖 stdlib + :mod:`dev_swarm.storage.paths`。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
import uuid
from pathlib import Path
from typing import Any, Iterable, Optional

from dev_swarm.storage.paths import AppPaths

__all__ = [
    "MAX_TOTAL_BYTES",
    "SnapshotBackup",
    "SnapshotError",
    "manifest_path",
    "session_snapshot_dir",
]

#: 单会话快照累计体积上限（200MB，05 P2-05）。
MAX_TOTAL_BYTES = 200 * 1024 * 1024

#: 目录快照/回滚时跳过的重型目录（依赖与构建产物，不属于源码回滚范围）。
SKIP_DIR_NAMES: frozenset[str] = frozenset(
    {".git", "node_modules", ".venv", "venv", ".next", "target", "__pycache__", ".mypy_cache"}
)

_ID_PREFIXES: tuple[str, ...] = (
    "proj-",
    "proj_",
    "project-",
    "project_",
    "sess-",
    "sess_",
    "session-",
    "session_",
)
_HEX_RE = re.compile(r"^[0-9a-fA-F]{8,}$")
_FILE_ATTRIBUTE_REPARSE_POINT = 0x400
_WAVE_RE = re.compile(r"^wave_(\d+)$")


class SnapshotError(RuntimeError):
    """带结构化错误码的快照异常（供 API / 编排层映射）。"""

    def __init__(self, code: str, message: str, hint: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
        self.status_code = status_code

    def to_detail(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message, "hint": self.hint}


# ---------------------------------------------------------------------------
# 路径与 id
# ---------------------------------------------------------------------------


def _short_id(value: object, label: str = "id") -> str:
    """``proj-1a2b3c4d`` / ``sess-1a2b3c4d`` → 8 位 hex；其他稳定哈希。"""
    text = str(value or "").strip()
    lowered = text.lower()
    for prefix in _ID_PREFIXES:
        if lowered.startswith(prefix):
            text = text[len(prefix) :]
            break
    text = text.strip("-_ ")
    if not text:
        raise SnapshotError(
            "SNAPSHOT_ID_INVALID",
            f"{label} 为空",
            "快照需要稳定的 project_id / session_id。",
        )
    if _HEX_RE.match(text):
        return text[:8].lower()
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]


def session_snapshot_dir(paths: AppPaths, project_id: str, session_id: str) -> Path:
    """``<snapshots>/<proj8>/<sess8>``，解析后强制仍在数据根内。"""
    root = paths.snapshots_dir / _short_id(project_id, "project_id") / _short_id(
        session_id, "session_id"
    )
    return paths.resolve_inside(root)


def manifest_path(snapshot_dir: str | os.PathLike[str]) -> Path:
    return Path(snapshot_dir) / "manifest.json"


def _is_reparse(path: Path) -> bool:
    try:
        info = os.lstat(path)
    except OSError:
        return False
    attrs = int(getattr(info, "st_file_attributes", 0) or 0)
    return bool(attrs & _FILE_ATTRIBUTE_REPARSE_POINT) or path.is_symlink()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _rel_posix(path: Path, root: Path) -> str:
    return path.resolve().relative_to(root).as_posix()


def _resolve_under(root: Path, relative: str) -> Path:
    candidate = Path(relative)
    if candidate.is_absolute():
        raise SnapshotError(
            "SNAPSHOT_PATH_ESCAPE",
            f"manifest 中出现绝对路径：{relative}",
            "快照 manifest 只能保存项目根内的相对路径；请重新生成快照。",
        )
    resolved = (root / candidate).resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise SnapshotError(
            "SNAPSHOT_PATH_ESCAPE",
            f"路径逃逸出项目根：{relative}",
            "该项目可能被移动；请重新创建快照后再回滚。",
        ) from exc
    return resolved


def _atomic_write_bytes(target: Path, payload: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(f".{target.name}.restore-{uuid.uuid4().hex[:8]}")
    try:
        temp.write_bytes(payload)
        os.replace(temp, target)
    finally:
        if temp.exists():
            try:
                temp.unlink()
            except OSError:
                pass


# ---------------------------------------------------------------------------
# SnapshotBackup
# ---------------------------------------------------------------------------


class SnapshotBackup:
    """非 Git 项目增量快照门面（全部同步方法）。"""

    MAX_TOTAL_BYTES: int = MAX_TOTAL_BYTES

    def __init__(self, paths: Optional[AppPaths] = None) -> None:
        self._paths = paths or AppPaths()

    # ---- 备份 ---------------------------------------------------------

    def backup(
        self,
        project_root: str | os.PathLike[str],
        session_id: str,
        wave_no: int,
        paths: Iterable[str | os.PathLike[str]],
        *,
        project_id: str = "",
        kind: str = "wave",
    ) -> dict[str, Any]:
        """备份 ``paths`` 覆盖的文件；只复制相对上个快照有变动的文件。

        ``project_id`` 缺省时用项目根路径的 SHA256 前 8 位，保证同一项目稳定落同一目录。
        """
        root = Path(project_root).expanduser().resolve()
        if not root.is_dir():
            raise SnapshotError(
                "SNAPSHOT_PROJECT_MISSING",
                f"项目目录不存在：{root}",
                "请恢复项目目录后重试。",
            )
        try:
            wave = int(wave_no)
        except (TypeError, ValueError) as exc:
            raise SnapshotError(
                "SNAPSHOT_WAVE_INVALID",
                f"非法 Wave 序号：{wave_no!r}",
                "Wave 序号必须是大于 0 的整数。",
            ) from exc
        if wave <= 0:
            raise SnapshotError(
                "SNAPSHOT_WAVE_INVALID",
                f"非法 Wave 序号：{wave_no!r}",
                "Wave 序号必须是大于 0 的整数。",
            )
        resolved_project = project_id or hashlib.sha256(str(root).encode("utf-8")).hexdigest()[:8]
        sess_dir = session_snapshot_dir(self._paths, resolved_project, session_id)
        sess_dir.mkdir(parents=True, exist_ok=True)
        wave_dir = sess_dir / f"wave_{wave}"
        if (wave_dir / "manifest.json").exists():
            raise SnapshotError(
                "SNAPSHOT_WAVE_EXISTS",
                f"Wave {wave} 快照已存在：{wave_dir}",
                "请使用新的 Wave 序号；已有快照不会被覆盖。",
            )
        wave_dir.mkdir(parents=True, exist_ok=True)

        scope, current = self._collect(root, list(paths))
        manifest_files = sorted(current)
        latest = self._load_latest_manifest(sess_dir)
        previous = {entry["path"]: entry for entry in (latest or {}).get("files", [])}

        pending: list[tuple[dict[str, Any], Path]] = []
        entries: list[dict[str, Any]] = []
        copied_bytes = 0
        for relative, source in sorted(current.items()):
            digest = _sha256(source)
            size = source.stat().st_size
            prior = previous.get(relative)
            stored_wave = wave
            if (
                prior
                and str(prior.get("sha256")) == digest
                and int(prior.get("stored_wave") or 0) > 0
                and (sess_dir / f"wave_{int(prior['stored_wave'])}" / relative).is_file()
            ):
                stored_wave = int(prior["stored_wave"])
            else:
                pending.append(
                    ({"path": relative, "sha256": digest, "size": size, "stored_wave": wave}, source)
                )
                copied_bytes += size
            entries.append(
                {"path": relative, "sha256": digest, "size": size, "stored_wave": stored_wave}
            )

        existing_bytes = self._session_disk_bytes(sess_dir, exclude=wave_dir)
        limit = int(getattr(self, "MAX_TOTAL_BYTES", MAX_TOTAL_BYTES))
        if existing_bytes + copied_bytes > limit:
            shutil.rmtree(wave_dir, ignore_errors=True)
            budget = (
                f"{limit // (1024 * 1024)}MB"
                if limit >= 1024 * 1024
                else f"{limit} 字节"
            )
            raise SnapshotError(
                "SNAPSHOT_TOO_LARGE",
                f"快照体积将达 {existing_bytes + copied_bytes} 字节，超过上限 {budget}",
                "请缩小 paths 范围（只备份 Wave 目标文件），或先清理旧 Wave 快照。",
            )

        for entry, source in pending:
            destination = _resolve_under(wave_dir, entry["path"])
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)

        for entry in entries:
            # 直链文件必须留在当前 Wave 目录内才能被 restore 找到；已复制过则跳过。
            if entry["stored_wave"] == wave:
                continue
            source = sess_dir / f"wave_{int(entry['stored_wave'])}" / entry["path"]
            if not source.is_file():  # 防御：旧 Wave 被手工删除时退化重拷
                raise SnapshotError(
                    "SNAPSHOT_CORRUPT",
                    f"增量链断裂：{source} 缺失",
                    "请重新执行一次完整 Wave 备份（删除该会话 snapshots 目录后重试）。",
                )

        manifest: dict[str, Any] = {
            "schema": 1,
            "kind": kind,
            "project_id": _short_id(resolved_project, "project_id"),
            "project_root": str(root),
            "session_id": str(session_id),
            "wave": wave,
            "created_at": time.time(),
            "paths": scope,
            "files": entries,
            "copied": [entry["path"] for entry, _src in pending],
            "reused": len(entries) - len(pending),
            "file_count": len(entries),
            "total_bytes": sum(entry["size"] for entry in entries),
            "previous_wave": int(latest["wave"]) if latest else None,
        }
        _atomic_write_bytes(
            wave_dir / "manifest.json",
            json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"),
        )
        self._write_index(sess_dir, root, resolved_project, session_id, wave)
        return {
            "snapshot_dir": str(wave_dir),
            "manifest": str(wave_dir / "manifest.json"),
            "project_id": manifest["project_id"],
            "project_root": str(root),
            "session_id": str(session_id),
            "wave": wave,
            "kind": kind,
            "file_count": len(entries),
            "copied_count": len(pending),
            "reused_count": len(entries) - len(pending),
            "copied_bytes": copied_bytes,
            "total_bytes": manifest["total_bytes"],
            "files": manifest_files,
        }

    # ---- 还原 ---------------------------------------------------------

    def restore(
        self,
        session_id: str,
        wave_no: int,
        *,
        project_id: str = "",
        create_pre_restore: bool = True,
    ) -> dict[str, Any]:
        """把会话完整还原到 ``wave_no``，还原前自动追加 pre_restore 快照。"""
        sess_dir = self._find_session_dir(session_id, project_id)
        target_dir, manifest = self._load_wave(sess_dir, int(wave_no))
        root = Path(manifest["project_root"]).expanduser().resolve()
        if not root.is_dir():
            raise SnapshotError(
                "SNAPSHOT_PROJECT_MISSING",
                f"项目目录不存在：{root}",
                "请先恢复项目目录，再执行回滚。",
            )

        pre_restore_wave: Optional[int] = None
        if create_pre_restore:
            pre_paths = self._union_paths(sess_dir, root)
            if pre_paths:
                next_wave = max(self._wave_numbers(sess_dir) or [0]) + 1
                pre_restore_wave = next_wave
                self.backup(
                    root,
                    session_id,
                    next_wave,
                    pre_paths,
                    project_id=manifest.get("project_id") or project_id,
                    kind="pre_restore",
                )

        target = {entry["path"]: entry for entry in manifest.get("files", [])}
        restored: list[dict[str, Any]] = []
        for relative, entry in sorted(target.items()):
            source = sess_dir / f"wave_{int(entry['stored_wave'])}" / relative
            if not source.is_file():
                raise SnapshotError(
                    "SNAPSHOT_CORRUPT",
                    f"快照文件缺失：{source}",
                    "增量链可能被手工破坏；请从更早的 Wave 恢复或重新创建会话。",
                )
            payload = source.read_bytes()
            digest = hashlib.sha256(payload).hexdigest()
            if digest != str(entry["sha256"]):
                raise SnapshotError(
                    "SNAPSHOT_CORRUPT",
                    f"SHA256 不匹配：{relative}",
                    "快照文件已损坏；请勿继续回滚，改用 pre_restore 快照。",
                )
            destination = _resolve_under(root, relative)
            _atomic_write_bytes(destination, payload)
            restored.append({"path": relative, "sha256": digest, "size": len(payload)})

        deleted = self._delete_extra(root, sess_dir, target, float(manifest.get("created_at") or 0.0))
        return {
            "session_id": str(session_id),
            "wave": int(wave_no),
            "project_root": str(root),
            "pre_restore_wave": pre_restore_wave,
            "restored": restored,
            "restored_count": len(restored),
            "deleted": deleted,
            "deleted_count": len(deleted),
        }

    # ---- 内部：采集 ---------------------------------------------------

    def _collect(
        self, root: Path, paths: list[str | os.PathLike[str]]
    ) -> tuple[list[dict[str, str]], dict[str, Path]]:
        scope: list[dict[str, str]] = []
        files: dict[str, Path] = {}
        if not paths:
            raise SnapshotError(
                "SNAPSHOT_PATHS_EMPTY",
                "backup() 需要至少一个目标文件或目录",
                "请传入本 Wave 会修改的文件路径，或项目根目录做全量快照。",
            )
        for raw in paths:
            try:
                candidate = Path(raw)
                if not candidate.is_absolute():
                    candidate = root / candidate
                resolved = candidate.resolve()
                resolved.relative_to(root)
            except ValueError as exc:
                raise SnapshotError(
                    "SNAPSHOT_PATH_ESCAPE",
                    f"路径不在项目根内：{raw}",
                    "快照只允许备份项目目录内的文件。",
                ) from exc
            except OSError as exc:
                raise SnapshotError(
                    "SNAPSHOT_PATH_INVALID",
                    f"无法解析路径：{raw}（{exc}）",
                    "请检查路径拼写与访问权限。",
                ) from exc
            relative = _rel_posix(resolved, root) if resolved != root else "."
            if resolved.is_dir():
                scope.append({"path": relative, "type": "dir"})
                for item in self._walk_files(resolved):
                    files[_rel_posix(item, root)] = item
            elif resolved.is_file():
                scope.append({"path": relative, "type": "file"})
                files[relative] = resolved
            else:
                # 允许备份「本次会被创建」的目标文件：先记 scope，当前无内容。
                scope.append({"path": relative, "type": "file"})
        return scope, files

    @staticmethod
    def _walk_files(root: Path) -> list[Path]:
        collected: list[Path] = []
        for current, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames[:] = sorted(
                name
                for name in dirnames
                if name not in SKIP_DIR_NAMES and not _is_reparse(Path(current) / name)
            )
            for name in sorted(filenames):
                candidate = Path(current) / name
                if _is_reparse(candidate):
                    continue
                if candidate.is_file():
                    collected.append(candidate)
        return collected

    # ---- 内部：manifest / 索引 ---------------------------------------

    @staticmethod
    def _wave_numbers(sess_dir: Path) -> list[int]:
        waves: list[int] = []
        try:
            for entry in sess_dir.iterdir():
                match = _WAVE_RE.match(entry.name)
                if match and entry.is_dir():
                    waves.append(int(match.group(1)))
        except OSError:
            return []
        return sorted(waves)

    def _load_wave(self, sess_dir: Path, wave: int) -> tuple[Path, dict[str, Any]]:
        wave_dir = sess_dir / f"wave_{int(wave)}"
        manifest_file = wave_dir / "manifest.json"
        if not manifest_file.is_file():
            raise SnapshotError(
                "SNAPSHOT_NOT_FOUND",
                f"Wave {wave} 快照不存在：{wave_dir}",
                "请确认 Wave 序号；可先调用 get 列表接口查看已存在的快照。",
                status_code=404,
            )
        try:
            data = json.loads(manifest_file.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise SnapshotError(
                "SNAPSHOT_CORRUPT",
                f"manifest 无法解析：{manifest_file}（{exc}）",
                "请从备份中恢复该 manifest，或重新创建快照。",
            ) from exc
        if not isinstance(data, dict) or not isinstance(data.get("files"), list):
            raise SnapshotError(
                "SNAPSHOT_CORRUPT",
                f"manifest 结构非法：{manifest_file}",
                "请重新创建该会话快照。",
            )
        return wave_dir, data

    def _load_latest_manifest(self, sess_dir: Path) -> Optional[dict[str, Any]]:
        waves = self._wave_numbers(sess_dir)
        for wave in reversed(waves):
            try:
                _dir, data = self._load_wave(sess_dir, wave)
            except SnapshotError:
                continue
            return data
        return None

    @staticmethod
    def _session_disk_bytes(sess_dir: Path, *, exclude: Optional[Path] = None) -> int:
        total = 0
        for wave_dir in sess_dir.glob("wave_*"):
            if exclude is not None and wave_dir.resolve() == exclude.resolve():
                continue
            if not wave_dir.is_dir():
                continue
            for current, _dirnames, filenames in os.walk(wave_dir):
                for name in filenames:
                    if name == "manifest.json":
                        continue
                    try:
                        total += (Path(current) / name).stat().st_size
                    except OSError:
                        continue
        return total

    def _write_index(
        self, sess_dir: Path, root: Path, project_id: str, session_id: str, wave: int
    ) -> None:
        index = {
            "project_id": _short_id(project_id, "project_id"),
            "project_root": str(root),
            "session_id": str(session_id),
            "latest_wave": int(wave),
            "updated_at": time.time(),
        }
        _atomic_write_bytes(
            sess_dir / "index.json",
            json.dumps(index, ensure_ascii=False, indent=2).encode("utf-8"),
        )

    def _find_session_dir(self, session_id: str, project_id: str = "") -> Path:
        if project_id:
            sess_dir = session_snapshot_dir(self._paths, project_id, session_id)
            if sess_dir.is_dir():
                return sess_dir
        else:
            short = _short_id(session_id, "session_id")
            candidates = [p for p in self._paths.snapshots_dir.glob(f"*/{short}") if p.is_dir()]
            if len(candidates) == 1:
                return candidates[0]
            if len(candidates) > 1:
                candidates.sort(key=lambda p: (p / "index.json").stat().st_mtime if (p / "index.json").exists() else 0)
                return candidates[-1]
        raise SnapshotError(
            "SNAPSHOT_NOT_FOUND",
            f"会话 {session_id} 没有快照记录",
            "请先执行至少一次 backup；非 Git 会话在 Wave 开始前会自动备份。",
            status_code=404,
        )

    # ---- 内部：还原删除 ----------------------------------------------

    def _union_paths(self, sess_dir: Path, root: Path) -> list[str]:
        paths: list[str] = []
        seen: set[str] = set()
        for wave in self._wave_numbers(sess_dir):
            try:
                _dir, manifest = self._load_wave(sess_dir, wave)
            except SnapshotError:
                continue
            for item in manifest.get("paths", []):
                text = str(item.get("path") or "")
                if text and text not in seen:
                    seen.add(text)
                    paths.append(str(root / text) if text != "." else str(root))
            for item in manifest.get("files", []):
                text = str(item.get("path") or "")
                if text and text not in seen:
                    seen.add(text)
                    paths.append(str(root / text))
        return paths

    def _delete_extra(
        self,
        root: Path,
        sess_dir: Path,
        target: dict[str, dict[str, Any]],
        target_created_at: float,
    ) -> list[str]:
        keep = set(target)
        candidates: set[str] = set()
        explicit_parent_dirs: set[str] = set()

        # 1) 历史 manifest 中出现过、但目标 Wave 没有的文件（覆盖「后来新增」）。
        for wave in self._wave_numbers(sess_dir):
            try:
                _dir, manifest = self._load_wave(sess_dir, wave)
            except SnapshotError:
                continue
            for item in manifest.get("files", []):
                candidates.add(str(item.get("path") or ""))
            for item in manifest.get("paths", []):
                path = str(item.get("path") or "")
                if item.get("type") == "dir" and path:
                    candidates.update(self._scope_dir_files(root, path))
                elif item.get("type") == "file" and path:
                    explicit_parent_dirs.add(Path(path).parent.as_posix())

        # 2) 显式文件所在目录中，mtime 晚于目标快照的新增文件（没有第二次 backup 也能删）。
        for parent in explicit_parent_dirs:
            directory = root if parent in ("", ".") else _resolve_under(root, parent)
            if not directory.is_dir():
                continue
            try:
                for entry in directory.iterdir():
                    if entry.is_file() and not _is_reparse(entry):
                        try:
                            if entry.stat().st_mtime >= target_created_at - 1.0:
                                candidates.add(_rel_posix(entry, root))
                        except OSError:
                            continue
            except OSError:
                continue

        deleted: list[str] = []
        for relative in sorted(candidates):
            if not relative or relative in keep:
                continue
            try:
                path = _resolve_under(root, relative)
            except SnapshotError:
                continue
            if path.is_file() and not _is_reparse(path):
                try:
                    path.unlink()
                    deleted.append(relative)
                except OSError:
                    continue
        return deleted

    def _scope_dir_files(self, root: Path, relative: str) -> list[str]:
        directory = root if relative in ("", ".") else root / relative
        if not directory.is_dir():
            return []
        return [_rel_posix(path, root) for path in self._walk_files(directory)]
