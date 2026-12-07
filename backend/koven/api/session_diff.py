"""会话 diff 查询与审阅接受/拒绝 REST 适配层。

路由（挂在 ``/api/v1``）：

- ``GET  /sessions/{session_id}/diff``   工作区 unified diff（含未跟踪文件，按文件+hunk 结构化）
- ``POST /sessions/{session_id}/review`` ``{path, decision}``：
  ``accept`` 保留改动（纯读，不写盘）；``reject`` 用 ``git checkout -- <path>`` 回退该文件

HTTP 语义：

- 非 Git / 无工作区 → **200**，``is_git=false`` + ``reason``（``NOT_A_GIT_REPO`` /
  ``NO_WORKSPACE``），空 ``files``，不抛 500；
- 会话不存在 → 404 ``SESSION_NOT_FOUND``（由 ``SessionManager`` 抛）；
- 路径越界 / 目录 / ``.git/**`` → 400 ``PATH_ESCAPE`` / ``PATH_IS_DIRECTORY`` / ``PATH_FORBIDDEN``；
- 只读会话 reject → 409 ``SESSION_READONLY``；非 Git reject → 409 ``WORKSPACE_NOT_GIT``；
- 未跟踪文件 reject → 409 ``REVIEW_UNTRACKED_NO_BASELINE``（不偷偷删文件）；
- git 超时 → 504 ``DIFF_TIMEOUT`` / ``REVIEW_TIMEOUT``。

分层：本层只做请求/响应映射与线程隔离，**禁止** SQL / subprocess / 文件读写；
真实 git 全在 :mod:`koven.core.session_diff`。
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any, Literal, TypeVar

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from koven.core.session_diff import DiffError, SessionDiff
from koven.core.session_manager import SessionError, SessionManager

__all__ = ["router"]

router = APIRouter(prefix="/api/v1", tags=["sessions"])

T = TypeVar("T")


# ---------------------------------------------------------------------------
# 请求 / 响应模型
# ---------------------------------------------------------------------------


class DiffLineOut(BaseModel):
    """unified diff 的一行；``kind`` 只有 context/add/delete 三种。"""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["context", "add", "delete"]
    old: int = 0
    new: int = 0
    text: str = ""


class DiffHunkOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    header: str
    lines: list[DiffLineOut] = Field(default_factory=list)


class DiffFileOut(BaseModel):
    """单文件改动；``status`` 取值 modified/added/deleted/renamed/untracked。"""

    model_config = ConfigDict(extra="forbid")

    path: str
    status: str = "modified"
    additions: int = 0
    deletions: int = 0
    hunks: list[DiffHunkOut] = Field(default_factory=list)
    #: 二进制文件没有 hunk 文本，只有 status/计数（恒为 0）。
    binary: bool = False


class SessionDiffOut(BaseModel):
    """``GET /sessions/{id}/diff``：工作区根 + 是否 Git + 文件级结构化 diff。"""

    model_config = ConfigDict(extra="forbid")

    session_id: str
    workspace: str = ""
    is_git: bool = False
    #: 非 Git / 无工作区的原因码；正常为空串。
    reason: str = ""
    #: 文件数超过上限被截断（仍按 path 升序返回前 N 个）。
    truncated: bool = False
    files: list[DiffFileOut] = Field(default_factory=list)


class ReviewIn(BaseModel):
    """``POST /sessions/{id}/review``：只接受 accept / reject。"""

    model_config = ConfigDict(extra="forbid")

    path: str = Field(min_length=1, max_length=1024, description="会话工作区内的相对路径")
    decision: Literal["accept", "reject"]


class ReviewOut(BaseModel):
    """真实执行结果：``reverted`` 只在 checkout 成功后为 true。"""

    model_config = ConfigDict(extra="forbid")

    session_id: str
    path: str
    decision: str
    tracked: bool = False
    #: 审阅前该路径是否有未提交改动。
    changed: bool = False
    reverted: bool = False
    #: 回退后该路径是否仍有改动（false = 干净）。
    changed_after: bool = False
    detail: str = ""


class DiffCommentIn(BaseModel):
    """``POST /sessions/{id}/diff/comments`` inline review note."""

    model_config = ConfigDict(extra="forbid")

    file_path: str = Field(min_length=1, max_length=1024)
    line_number: int = Field(ge=1, le=1_000_000)
    body: str = Field(min_length=1, max_length=4000)
    author: str = Field(default="user", max_length=128)


class DiffCommentOut(BaseModel):
    """Inline comment stored in ``diff_comments``."""

    model_config = ConfigDict(extra="forbid")

    id: str
    session_id: str
    file_path: str
    line_number: int
    author: str = "user"
    body: str
    created_at: float


# ---------------------------------------------------------------------------
# 线程隔离与错误映射
# ---------------------------------------------------------------------------


async def _call(fn: Callable[[SessionManager], T]) -> T:
    def work() -> T:
        with SessionManager() as manager:
            return fn(manager)

    return await asyncio.to_thread(work)


def _http_error(exc: SessionError | DiffError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.to_detail())


# ---------------------------------------------------------------------------
# 路由
# ---------------------------------------------------------------------------


@router.get("/sessions/{session_id}/diff", response_model=SessionDiffOut)
async def session_diff(
    session_id: str,
    include_untracked: bool = Query(
        default=True, description="是否把未跟踪文件按 status=untracked 一并返回"
    ),
) -> SessionDiffOut:
    """会话工作区 ``git diff --no-ext-diff --unified=3``（非 Git 返回空结果，不 500）。"""

    try:
        payload: dict[str, Any] = await _call(
            lambda manager: SessionDiff(manager).diff(
                session_id, include_untracked=include_untracked
            )
        )
    except (SessionError, DiffError) as exc:
        raise _http_error(exc) from exc
    return SessionDiffOut(**payload)


@router.post("/sessions/{session_id}/review", response_model=ReviewOut)
async def review_session_diff(session_id: str, payload: ReviewIn) -> ReviewOut:
    """accept = 保留改动（不写盘）；reject = ``git checkout --`` 回退该文件。"""

    try:
        result: dict[str, Any] = await _call(
            lambda manager: SessionDiff(manager).review(
                session_id, path=payload.path, decision=payload.decision
            )
        )
    except (SessionError, DiffError) as exc:
        raise _http_error(exc) from exc
    return ReviewOut(**result)


@router.get("/sessions/{session_id}/diff/comments", response_model=list[DiffCommentOut])
async def list_diff_comments(
    session_id: str,
    file_path: str = Query(default="", max_length=1024),
) -> list[DiffCommentOut]:
    """List persisted inline review comments on session diff files."""

    try:
        records = await _call(
            lambda manager: manager.list_diff_comments(session_id, file_path=file_path)
        )
    except SessionError as exc:
        raise _http_error(exc) from exc
    return [DiffCommentOut(**item) for item in records]


@router.post(
    "/sessions/{session_id}/diff/comments",
    response_model=DiffCommentOut,
    status_code=201,
)
async def create_diff_comment(
    session_id: str, payload: DiffCommentIn
) -> DiffCommentOut:
    """Create an inline review comment anchored to a diff file and line number."""

    try:
        record = await _call(
            lambda manager: manager.add_diff_comment(
                session_id,
                file_path=payload.file_path,
                line_number=payload.line_number,
                body=payload.body,
                author=payload.author,
            )
        )
    except SessionError as exc:
        raise _http_error(exc) from exc
    return DiffCommentOut(**record)
