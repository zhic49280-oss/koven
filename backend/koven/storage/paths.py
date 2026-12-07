"""本地数据目录规范化：``%LOCALAPPDATA%\\Koven\\`` 或 ``KOVEN_HOME``。

设计约束（05 P1-05 / 01 §4.8）：

- 默认根为 ``%LOCALAPPDATA%\\Koven``；只要 ``KOVEN_HOME`` 非空，
  就**完全**以它为准（测试、便携版、多环境隔离都靠它）；
- 走平台默认根时只读探测旧版 ``Koven``，有数据就提示手动迁移；
  **绝不自动搬迁/删除**（实现见 ``storage.migration``）；
- 一次性幂等创建 ``config/ db/ skills/ attachments/ wt/ snapshots/ cache/ logs/``；
- 所有派生路径都必须先 ``resolve()`` 再确认仍在根内，``..``、绝对路径、路径分隔符
  注入一律拒绝，避免配置/会话 ID 被用来写出数据根之外。

本模块只依赖 Python 标准库（storage 层只允许依赖 ``schemas``，见 ARCHITECTURE §2.1）。
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Final

__all__ = [
    "AppPaths",
    "PathEscapeError",
    "MANAGED_DIRS",
    "DEFAULT_APP_DIR_NAME",
    "default_home",
]

DEFAULT_APP_DIR_NAME: Final = "Koven"
#: 启动时幂等创建的固定子目录（顺序即创建顺序）。
MANAGED_DIRS: Final[tuple[str, ...]] = (
    "config",
    "db",
    "skills",
    "attachments",
    "wt",
    "snapshots",
    "cache",
    "logs",
)
#: SQLite 主库文件名（01 §4.8 目录树）。
DB_FILENAME: Final = "swarm.db"
LOG_FILENAME: Final = "backend.log"

_FORBIDDEN_COMPONENT_CHARS: Final = ("/", "\\", "\x00", ":", "*", "?", '"', "<", ">", "|")


class PathEscapeError(ValueError):
    """派生路径解析后落在了数据根之外（``..`` / 绝对路径注入）。"""


def default_home() -> Path:
    """返回未显式传 root 时的数据根。

    优先级：``KOVEN_HOME``（非空白）→ ``%LOCALAPPDATA%\\Koven``
    → ``$XDG_DATA_HOME/Koven`` → ``~/AppData/Local/Koven``（环境变量缺失时的兜底）。

    走到平台默认根时，还会**只读**探测旧版目录（更名前的 ``Koven``）
    并打一条提示；见 :func:`_probe_legacy_home`。``KOVEN_HOME`` 显式覆盖时
    不探测——用户已经自己选定了数据根。
    """
    override = os.environ.get("KOVEN_HOME", "")
    if override.strip():
        return Path(override).expanduser()

    local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app_data:
        home = Path(local_app_data) / DEFAULT_APP_DIR_NAME
    else:
        xdg = os.environ.get("XDG_DATA_HOME", "").strip()
        if xdg:
            home = Path(xdg) / DEFAULT_APP_DIR_NAME
        elif os.name == "nt":
            home = Path.home() / "AppData" / "Local" / DEFAULT_APP_DIR_NAME
        else:
            home = Path.home() / ".koven"

    return home


def _strip_extended_prefix(path: Path) -> Path:
    r"""Drop the Windows ``\\?\`` prefix that ``resolve()`` sometimes returns.

    Under concurrent ``mkdir`` on Windows, ``Path.resolve()`` can return the
    extended-length form for the very same directory, which would make the
    ``relative_to(root)`` containment check fail spuriously.
    """

    text = str(path)
    if text.startswith("\\\\?\\") and not text.startswith("\\\\?\\UNC\\"):
        return Path(text[4:])
    return path


def _validate_component(value: object, label: str) -> str:
    """校验单个路径段（project_id / session_id）。

    拒绝空值、``.``/``..``、任何路径分隔符与 NUL；这样即便上层传入恶意 ID，
    也无法借 ``worktree_root`` 逃出数据根。
    """
    if not isinstance(value, str):
        raise PathEscapeError(f"{label} 必须是字符串，收到 {type(value).__name__}")
    text = value.strip()
    if not text:
        raise PathEscapeError(f"{label} 不能为空")
    if text in (".", ".."):
        raise PathEscapeError(f"{label} 不能是 '.' 或 '..'")
    for char in _FORBIDDEN_COMPONENT_CHARS:
        if char in text:
            raise PathEscapeError(f"{label} 不能包含路径分隔符/NUL：{value!r}")
    # Windows 会静默去掉结尾的点与空格，导致同一 ID 指向不同目录；直接拒绝。
    if text.endswith((" ", ".")):
        raise PathEscapeError(f"{label} 不能以空格或点结尾：{value!r}")
    if len(text) > 128:
        raise PathEscapeError(f"{label} 过长（>128）：{value!r}")
    return text


class AppPaths:
    """Koven Desktop 的本地数据根与固定子目录。

    构造时即创建全部 ``MANAGED_DIRS``（幂等）。``root`` 显式给出时优先于环境变量，
    便于单测直接指向临时目录。
    """

    def __init__(self, root: str | os.PathLike[str] | None = None, *, create: bool = True) -> None:
        raw = Path(root) if root is not None else default_home()
        self._root = raw.expanduser().resolve()
        self._create = bool(create)
        if create:
            self.ensure_dirs()

    # ---- 根与固定目录 -------------------------------------------------
    @property
    def root(self) -> Path:
        return self._root

    def ensure_dirs(self) -> None:
        """幂等创建根目录与全部受管子目录。"""
        self._root.mkdir(parents=True, exist_ok=True)
        for name in MANAGED_DIRS:
            self.resolve_inside(self._root / name).mkdir(parents=True, exist_ok=True)

    @property
    def config_dir(self) -> Path:
        return self.resolve_inside(self._root / "config")

    @property
    def db_dir(self) -> Path:
        return self.resolve_inside(self._root / "db")

    @property
    def skills_dir(self) -> Path:
        return self.resolve_inside(self._root / "skills")

    @property
    def attachments_dir(self) -> Path:
        return self.resolve_inside(self._root / "attachments")

    @property
    def wt_dir(self) -> Path:
        return self.resolve_inside(self._root / "wt")

    @property
    def snapshots_dir(self) -> Path:
        return self.resolve_inside(self._root / "snapshots")

    @property
    def cache_dir(self) -> Path:
        return self.resolve_inside(self._root / "cache")

    @property
    def logs_dir(self) -> Path:
        return self.resolve_inside(self._root / "logs")

    @property
    def updates_dir(self) -> Path:
        """``<home>/updates``：更新产物落点（``koven update`` 与 ``/updates/download`` 共用）。

        不在 :data:`MANAGED_DIRS` 里：没走更新通道的机器不该凭空多一个空目录，
        由下载路径按需 ``mkdir``。
        """

        return self.resolve_inside(self._root / "updates")

    @property
    def db_path(self) -> Path:
        return self.resolve_inside(self.db_dir / DB_FILENAME)

    @property
    def log_path(self) -> Path:
        return self.resolve_inside(self.logs_dir / LOG_FILENAME)

    # ---- 路径约束 -----------------------------------------------------
    def resolve_inside(self, path: str | os.PathLike[str]) -> Path:
        """``resolve()`` 后校验仍在根内，否则抛 :class:`PathEscapeError`。"""
        candidate = Path(path)
        if not candidate.is_absolute():
            candidate = self._root / candidate
        resolved = _strip_extended_prefix(candidate.resolve())
        try:
            resolved.relative_to(self._root)
        except ValueError as exc:
            raise PathEscapeError(f"路径逃逸出数据根 {self._root}：{path!r} -> {resolved}") from exc
        return resolved

    def is_inside(self, path: str | os.PathLike[str]) -> bool:
        try:
            self.resolve_inside(path)
        except PathEscapeError:
            return False
        return True

    # ---- Worktree 短路径 ---------------------------------------------
    def worktree_root(self, project_id: str, session_id: str) -> Path:
        """``wt/<proj>/<sess>``（01 §4.8 / 05 P2-04）。

        ID 必须是不含分隔符的单个路径段；解析后再校验一次仍在根内。
        目录本身延迟到 WorktreeManager 真正创建时再落盘。
        """
        project = _validate_component(project_id, "project_id")
        session = _validate_component(session_id, "session_id")
        return self.resolve_inside(self.wt_dir / project / session)

    def __repr__(self) -> str:  # pragma: no cover - 调试辅助
        return f"AppPaths(root={str(self._root)!r})"
