"""四道工具防线的一体化门面（core 层，无宿主依赖）。

``ToolSandbox``（runtime 第 3 层）与 ``harness.executor``（harness 第 3 层）
不能互相 import，但必须**行为一致**。这里把四道防线的可复用实现收成唯一一份：

1. **ownership 判定** → :mod:`koven.core.ownership`
2. **Write-Before-Fresh-Read** → :mod:`koven.core.write_guard`
3. **Canonical 路径围禁** → :mod:`koven.core.path_guard`
4. **后置重扫** → :mod:`koven.core.write_guard`

调用方只做两件事：执行前 ``check_target()``（拦截即抛 :class:`GuardBlocked`），
执行后 ``sync_after_write()`` / ``scan_changes()``。
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from koven.core.guard_errors import GuardBlocked
from koven.core.ownership import normalize_ownership, ownership_matches
from koven.core.path_guard import PATH_ARG_TOOLS, WRITE_PATH_TOOLS, PathGuard
from koven.core.write_guard import AnchorGuard, snapshot_workspace

__all__ = [
    "EXEC_TOOLS",
    "PATH_ARG_TOOLS",
    "WRITE_PATH_TOOLS",
    "ToolGuard",
]

#: 执行类工具：执行前后要拍工作区快照做后置重扫。
EXEC_TOOLS: frozenset[str] = frozenset({"run_command"})


class ToolGuard:
    """一次（卡/会话）工具调用的四道防线门面。"""

    __slots__ = ("paths", "ownership", "anchors", "_db")

    def __init__(
        self,
        workspace_root: str | os.PathLike[str],
        *,
        ownership: Iterable[str] | str | None = (),
        db: Any = None,
        session_id: str = "",
        workspace_key: str = "session",
        run_id: str = "",
        project_id: str = "",
    ) -> None:
        self.paths = PathGuard(workspace_root)
        # 空 ownership = 只读（fail closed）；绝不把「没取到」当成全放行。
        self.ownership = normalize_ownership(ownership)
        self._db = db
        self.anchors = AnchorGuard(
            db,
            session_id=session_id,
            workspace_key=workspace_key,
            run_id=run_id,
            project_id=project_id,
        )

    # ------------------------------------------------------------------
    # 防线 2/3：路径围禁 + ownership + Write-Before-Fresh-Read
    # ------------------------------------------------------------------
    def check_target(
        self, name: str, args: Mapping[str, Any]
    ) -> tuple[str, Path | None]:
        """执行前判定；放行返回 ``(rel_posix, resolved_or_None)``。

        路径类工具越界 → ``PATH_ESCAPE``；写类工具未命中 ownership →
        ``NOT_OWNED``；写已存在文件但没有 fresh 锚点 → ``WRITE_UNREAD_FILE`` /
        ``WRITE_STALE_ANCHOR``。拦截信息必含具体路径。
        """

        rel = ""
        target: Path | None = None
        if name in PATH_ARG_TOOLS:
            raw = args.get("path")
            if raw is None and name in {"list_dir", "search_code"}:
                raw = "."
            if not isinstance(raw, str) or not raw.strip():
                raise GuardBlocked(
                    "INVALID_ARGUMENT", f"{name} 需要非空字符串 path"
                )
            target, rel = self.paths.resolve(raw)
            if not rel:
                rel = "."

        if name in WRITE_PATH_TOOLS:
            if not ownership_matches(rel, self.ownership):
                raise GuardBlocked(
                    "NOT_OWNED",
                    f"{rel} 不在本卡 ownership 范围内",
                    f"本卡声明的写权限：{', '.join(self.ownership) or '（空，只读）'}；"
                    "不要修改其他卡的文件。",
                )
            if target is None:  # pragma: no cover - 写类工具都在 PATH_ARG_TOOLS 内
                raise GuardBlocked("INVALID_ARGUMENT", f"{name} 缺少 path")
            self.anchors.check_write(rel, target)

        return rel, target

    # ------------------------------------------------------------------
    # 防线 4：后置重扫
    # ------------------------------------------------------------------
    def snapshot(self) -> dict[str, tuple[int, int]]:
        return snapshot_workspace(self.paths.root)

    def scan_changes(
        self, before: Mapping[str, tuple[int, int]]
    ) -> dict[str, Any]:
        return self.anchors.scan_changes(self.paths.root, before)

    # ------------------------------------------------------------------
    # 写后锚点刷新 / read_file 重锚
    # ------------------------------------------------------------------
    def sync_after_write(self, name: str, rel: str, target: Path) -> None:
        self.anchors.sync_after_write(name, rel, target)

    def anchor_writer(
        self, rel: str, sha256: str, mtime: float, size: int
    ) -> None:
        self.anchors.anchor_writer(rel, sha256, mtime, size)
