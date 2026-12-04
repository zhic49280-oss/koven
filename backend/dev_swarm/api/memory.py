"""长期记忆的可看可清接口（``GET/DELETE /api/v1/memory``）。

桌面端「记忆」页的数据来源：

- ``GET    /api/v1/memory``            返回两个记忆文件的内容快照、字符占用、上限与总开关；
- ``DELETE /api/v1/memory/{target}``   把一个记忆文件清空为模板（保留标题行），只认
  ``memory`` / ``user``，其它一律 ``404`` 且不动任何文件。

响应形状（顺序固定 ``memory`` → ``user``）::

    {"files": [{"target": "memory", "path": "memories/MEMORY.md",
                "content": "...", "chars": 12, "limit": 8000, "exists": true},
               {"target": "user", ...}],
     "enabled": true}

约定：

- ``chars`` 只算正文（标题/引用/空行不计），与 runtime 记忆读写的「模板视为空」一致；
- ``path`` 是相对数据根的标签，不返回绝对家目录，更不返回任何密钥；
- 文件 IO 全部下沉到 :mod:`dev_swarm.storage.memory_files`，本层只做 HTTP 映射。

分层（ARCHITECTURE §2.1）：``api``（第 4 层）只向下依赖 ``storage``，不出现文件读写。
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict

from dev_swarm.storage.memory_files import (
    TARGETS,
    clear_memory_file,
    load_memory_files,
)
from dev_swarm.storage.paths import AppPaths

__all__ = ["router", "MemoryFileOut", "MemoryOut", "ClearedOut"]

router = APIRouter(prefix="/api/v1", tags=["memory"])


class MemoryFileOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target: str
    path: str
    content: str
    chars: int
    limit: int
    exists: bool


class MemoryOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    files: list[MemoryFileOut]
    enabled: bool


class ClearedOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target: str
    chars: int


def _paths() -> AppPaths:
    """只解析路径，读取请求不顺手建目录（清空时由存储层按需 mkdir）。"""

    return AppPaths(create=False)


def _not_found(target: str) -> HTTPException:
    return HTTPException(
        status_code=404,
        detail={
            "code": "MEMORY_TARGET_NOT_FOUND",
            "message": f"未知记忆目标 {target!r}；只支持 memory / user。",
            "targets": list(TARGETS),
        },
    )


@router.get("/memory", response_model=MemoryOut)
def get_memory() -> MemoryOut:
    """返回两个记忆文件的正文预览、字符占用与总开关。"""

    return MemoryOut(**load_memory_files(_paths()))


@router.delete("/memory/{target}", response_model=ClearedOut)
def clear_memory(target: str) -> ClearedOut:
    """把 ``target`` 对应的记忆文件清空为模板；非法目标 404 且不动文件。"""

    if target not in TARGETS:
        raise _not_found(target)
    chars = clear_memory_file(_paths(), target)
    return ClearedOut(target=target, chars=chars)
