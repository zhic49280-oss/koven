"""Canonical 路径围禁（第三道防线，core 层，无宿主依赖）。

唯一实现，供 ``runtime/tool_sandbox.py`` 与 ``harness/executor.py`` 共用：

1. 相对路径挂到构造期冻结的 ``workspace_root``（调用方无法用参数改根）；
2. ``Path.resolve(strict=False)`` 消掉 ``../``、Windows 盘符切换；
3. 再用 ``os.path.realpath`` 做第二重校验，挡住 Junction / Symlink 逃逸。

任一步越界都抛 :class:`koven.core.guard_errors.GuardBlocked`（``PATH_ESCAPE``），
并且**不调用底层工具**。
"""

from __future__ import annotations

import os
from pathlib import Path

from koven.core.guard_errors import GuardBlocked

__all__ = [
    "PATH_ARG_TOOLS",
    "WRITE_PATH_TOOLS",
    "PathGuard",
    "is_within",
    "workspace_roots",
]

#: 带 ``path`` 参数、必须做路径围禁的工具（``search_code`` / ``list_dir`` 可缺省）。
PATH_ARG_TOOLS: frozenset[str] = frozenset(
    {"read_file", "list_dir", "search_code", "write_file", "edit_file", "delete_file"}
)

#: 会改盘的写类工具：在路径围禁之外还要 ownership + Write-Before-Fresh-Read。
WRITE_PATH_TOOLS: frozenset[str] = frozenset({"write_file", "edit_file", "delete_file"})


def is_within(candidate: Path, root: Path) -> bool:
    """``candidate`` 是否等于 ``root`` 或位于其下（``Path.is_relative_to`` 兜底）。"""

    try:
        return candidate == root or candidate.is_relative_to(root)
    except (OSError, ValueError):  # pragma: no cover - 极端路径
        return False


def workspace_roots(workspace_root: str | os.PathLike[str]) -> tuple[Path, Path]:
    """返回 ``(逻辑根, realpath 根)``；两个根都在构造期冻结。"""

    root = Path(str(workspace_root)).resolve(strict=False)
    return root, Path(os.path.realpath(root))


class PathGuard:
    """把调用方路径解析成工作区内的 ``(resolved, rel_posix)``。"""

    __slots__ = ("root", "real_root")

    def __init__(self, workspace_root: str | os.PathLike[str]) -> None:
        self.root, self.real_root = workspace_roots(workspace_root)

    def resolve(self, raw: str) -> tuple[Path, str]:
        """解析并围禁路径；越界抛 ``GuardBlocked``，返回 ``(resolved, rel_posix)``。"""

        try:
            candidate = Path(raw)
            if not candidate.is_absolute():
                candidate = self.root / candidate
            resolved = candidate.resolve(strict=False)
            real = Path(os.path.realpath(resolved))
        except (OSError, ValueError, RuntimeError) as exc:
            raise GuardBlocked(
                "INVALID_ARGUMENT", f"路径非法：{raw!r}（{exc}）"
            ) from exc

        # 双重校验：逻辑 resolve 防 ../ / 盘符切换，realpath 防 Junction/Symlink 逃逸。
        if not is_within(resolved, self.root) or not is_within(real, self.real_root):
            raise GuardBlocked(
                "PATH_ESCAPE",
                f"路径越出工作区：{raw}",
                "只允许操作本卡 worktree 内的路径；不要使用 ../、其他盘符或指向外部的 junction。",
            )
        try:
            rel = resolved.relative_to(self.root).as_posix()
        except ValueError:  # pragma: no cover - 已被 is_within 拦住
            raise GuardBlocked("PATH_ESCAPE", f"路径越出工作区：{raw}") from None
        return resolved, (rel or ".")
