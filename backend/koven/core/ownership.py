"""ownership glob 判定（第一道防线，core 层，无宿主依赖）。

``ownership`` 是相对工作区根的路径 glob 列表（来自卡片的 ``ownership_json`` 或
会话创建时声明的写范围）。语义必须与历史 ``ToolSandbox`` **逐字一致**：

- ``backend/**`` 命中 ``backend/app.py`` 与 ``backend/x/y.py``；
- ``**/*.py`` 命中任意层级的 ``.py``；单 ``*`` 不跨 ``/``；
- ``*`` / ``**`` / ``.`` / ``/`` 是「整个工作区」的显式写法；
- **空 ownership = 只读**（fail closed），调用方不得把「没取到」当成全放行。
"""

from __future__ import annotations

import fnmatch
from collections.abc import Iterable, Sequence

__all__ = ["glob_match", "normalize_ownership", "ownership_matches"]


def _split_parts(value: str) -> list[str]:
    return [part for part in str(value or "").replace("\\", "/").split("/") if part]


def glob_match(path: str, pattern: str) -> bool:
    """段感知 glob 匹配，支持 ``**`` 跨目录（``PurePath.match`` 在 3.11 不跨段）。"""

    path_parts = _split_parts(path)
    pat_parts = _split_parts(pattern)
    if not pat_parts:
        return False

    def match(i: int, j: int) -> bool:
        if j == len(pat_parts):
            return i == len(path_parts)
        segment = pat_parts[j]
        if segment == "**":
            if j == len(pat_parts) - 1:
                return True
            return any(match(k, j + 1) for k in range(i, len(path_parts) + 1))
        if i >= len(path_parts):
            return False
        if not fnmatch.fnmatchcase(path_parts[i], segment):
            return False
        return match(i + 1, j + 1)

    return match(0, 0)


def normalize_ownership(values: Iterable[str] | str | None) -> tuple[str, ...]:
    """归一化 ownership 序列：去空白、反斜杠转正斜杠、丢弃空项。

    传单个字符串时按一项处理（避免被逐字符拆开）。
    """

    if values is None:
        return ()
    if isinstance(values, str):
        values = (values,)
    cleaned: list[str] = []
    for raw in values:
        glob = str(raw or "").replace("\\", "/").strip()
        if glob:
            cleaned.append(glob)
    return tuple(cleaned)


def ownership_matches(rel: str, ownership: Sequence[str]) -> bool:
    """``rel`` 是否命中 ownership 任一条 glob；空 ownership 一律不命中（只读）。"""

    if not ownership:
        return False
    target = str(rel or "").strip("/") or "."
    for raw in ownership:
        glob = str(raw or "").replace("\\", "/").strip()
        if not glob:
            continue
        if glob in {"*", "**", ".", "/"}:
            return True
        if glob.endswith("/"):
            glob += "**"
        if glob_match(target, glob):
            return True
    return False
