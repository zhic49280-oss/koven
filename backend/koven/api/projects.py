"""项目 CRUD 与 Git / Plain 状态 REST 适配层（P2-03）。

路由（全部挂在 ``/api/v1``）：

- ``GET    /projects``                       项目列表（按 ``updated_at`` 倒序）
- ``POST   /projects``                       添加本地文件夹（规范化 + 探测 + 注册）
- ``GET    /projects/{project_id}``          单项目详情
- ``DELETE /projects/{project_id}``          仅移除 DB 记录（**不删磁盘源码**）
- ``GET    /projects/{project_id}/git-status`` 实时分支/脏状态/unborn HEAD 探测
- ``POST   /projects/{project_id}/init-git``   非 Git 文件夹就地 ``git init`` + 首个空提交

分层约束（ARCHITECTURE §2.2）：本层只做 HTTP 映射，**禁止**出现 SQL、
``subprocess`` 或文件读写；全部业务在 :mod:`koven.core.project_manager`
（同步），路由是 ``async def``，通过 ``asyncio.to_thread`` 隔离阻塞调用，
保证 ``git status`` / 迁移器不会卡住事件循环。
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import TypeVar

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from koven.core.project_manager import ProjectError, ProjectManager

__all__ = ["router"]

router = APIRouter(prefix="/api/v1", tags=["projects"])

T = TypeVar("T")


# ---------------------------------------------------------------------------
# 响应/请求模型（字段镜像 apps/desktop/src/types/swarm.ts，禁止 any）
# ---------------------------------------------------------------------------


class ProjectOut(BaseModel):
    """``projects`` 行；字段与 TS ``Project`` 一一对应（``*_json`` 为解析后的数组）。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    root_path: str
    vcs_type: str
    default_base_branch: str
    default_dod_commands_json: list[str] = Field(default_factory=list)
    agents_md_sha256: str = ""
    icon: str = ""
    color: str = ""
    created_at: float
    updated_at: float

    @classmethod
    def from_record(cls, record: dict[str, object]) -> "ProjectOut":
        return cls(
            id=str(record["id"]),
            name=str(record["name"]),
            root_path=str(record["root_path"]),
            vcs_type=str(record.get("vcs_type") or "plain"),
            default_base_branch=str(record.get("default_base_branch") or ""),
            default_dod_commands_json=list(record.get("default_dod_commands") or []),  # type: ignore[arg-type]
            agents_md_sha256=str(record.get("agents_md_sha256") or ""),
            icon=str(record.get("icon") or ""),
            color=str(record.get("color") or ""),
            created_at=float(record["created_at"]),  # type: ignore[arg-type]
            updated_at=float(record["updated_at"]),  # type: ignore[arg-type]
        )


class ProjectPatchIn(BaseModel):
    """``PATCH /projects/{id}`` editable project display metadata."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=200)
    icon: str | None = Field(default=None, max_length=64)
    color: str | None = Field(default=None, max_length=32)


class ProjectFileTreeNodeOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    path: str
    kind: str
    size: int | None = None
    children: list["ProjectFileTreeNodeOut"] = Field(default_factory=list)


ProjectFileTreeNodeOut.model_rebuild()


class ProjectTreeOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: str
    root_path: str
    nodes: list[ProjectFileTreeNodeOut] = Field(default_factory=list)
    truncated: bool = False


class ProjectFileContentOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: str
    path: str
    content: str
    size: int
    truncated: bool = False
    binary: bool = False


class ProjectCreate(BaseModel):
    """``POST /projects`` 请求体：只接受本地文件夹路径与可选展示名。"""

    model_config = ConfigDict(extra="forbid")

    root_path: str = Field(min_length=1, description="本地文件夹绝对路径（容忍 E:/x 写法）")
    name: str | None = Field(default=None, max_length=200, description="展示名，缺省取文件夹名")
    default_dod_commands: list[str] | None = Field(
        default=None, description="项目级默认 DoD 命令（写入 default_dod_commands_json）"
    )


class ProjectDeleteOut(BaseModel):
    """删除结果：``root_path`` 供 UI 明确提示「本地代码仍保留」。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    root_path: str
    deleted: bool = True
    source_preserved: bool = True


class ProjectGitStatusOut(BaseModel):
    """``GET /projects/{id}/git-status``：实时探测结果 + 注册时快照。"""

    model_config = ConfigDict(extra="forbid")

    project_id: str
    name: str
    root_path: str
    vcs_type: str
    current_branch: str
    default_base_branch: str
    is_dirty: bool
    head_sha: str
    unborn_head: bool
    agents_md_sha256: str
    registered_vcs_type: str
    registered_agents_md_sha256: str


class ProjectFilesOut(BaseModel):
    """``GET /projects/{id}/files``：`@file` 补全的只读目录列举结果。

    路径是相对项目根的 POSIX 形式；``truncated=true`` 表示结果按 ``limit``
    截断或遍历达到扫描上限，前端不得把它当成完整文件列表。
    """

    model_config = ConfigDict(extra="forbid")

    project_id: str
    root_path: str
    files: list[str] = Field(default_factory=list)
    truncated: bool = False


class ApiErrorOut(BaseModel):
    """统一错误 ``detail`` 负载：错误码 + 人类可读信息 + 可执行引导语。"""

    model_config = ConfigDict(extra="forbid")

    code: str
    message: str
    hint: str
    path: str | None = None


class InitGitOut(BaseModel):
    """``POST /projects/{id}/init-git``：真实初始化结果（分支 + 首个提交 SHA）。

    字段全部来自 ``git`` 的真实输出；失败走 ``ProjectError`` → HTTP 错误，
    不存在「ok=true 但没有提交」这种假成功。
    """

    model_config = ConfigDict(extra="forbid")

    ok: bool
    project_id: str
    root_path: str
    branch: str
    commit: str


# ---------------------------------------------------------------------------
# 线程隔离与错误映射
# ---------------------------------------------------------------------------


async def _call(fn: Callable[[ProjectManager], T]) -> T:
    """在 worker 线程执行同步核心逻辑（每次请求自建/自关连接）。"""

    def work() -> T:
        with ProjectManager() as manager:
            return fn(manager)

    return await asyncio.to_thread(work)


def _http_error(exc: ProjectError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.to_detail())


# ---------------------------------------------------------------------------
# 路由
# ---------------------------------------------------------------------------


@router.get("/projects", response_model=list[ProjectOut])
async def list_projects() -> list[ProjectOut]:
    """列出已注册项目（最多 100 条，最近更新优先）。

    每次请求先幂等 ``ensure_default_project`` 再读库：普通模式的默认工作区
    ``id="default"`` 必须出现在结果里，即使数据库被清空、目录被删也一样
    （目录会就地重建），避免「普通模式没有可用工作区」的死路。
    """

    def work(manager: ProjectManager) -> list[dict[str, object]]:
        manager.ensure_default_project()
        return manager.list_projects()

    try:
        records = await _call(work)
    except ProjectError as exc:
        raise _http_error(exc) from exc
    return [ProjectOut.from_record(record) for record in records]


@router.post("/projects", response_model=ProjectOut, status_code=201)
async def create_project(payload: ProjectCreate) -> ProjectOut:
    """添加本地文件夹：路径规范化 → 目录校验 → VCS 探测 → 写库。

    错误码：``PATH_NOT_FOUND`` / ``NOT_A_DIRECTORY`` / ``PERMISSION_DENIED``（400），
    归一化后路径重复 ``PROJECT_EXISTS``（409）；均带可执行引导语。
    """
    try:
        record = await _call(
            lambda manager: manager.add_project(
                payload.root_path,
                name=payload.name,
                default_dod_commands=payload.default_dod_commands,
            )
        )
    except ProjectError as exc:
        raise _http_error(exc) from exc
    return ProjectOut.from_record(record)


@router.get("/projects/{project_id}", response_model=ProjectOut)
async def get_project(project_id: str) -> ProjectOut:
    """单项目详情；未知 id 返回 404 ``PROJECT_NOT_FOUND``。"""
    try:
        record = await _call(lambda manager: manager.require_project(project_id))
    except ProjectError as exc:
        raise _http_error(exc) from exc
    return ProjectOut.from_record(record)


@router.patch("/projects/{project_id}", response_model=ProjectOut)
async def patch_project(project_id: str, payload: ProjectPatchIn) -> ProjectOut:
    """Update project display metadata (`name`, `icon`, `color`)."""
    try:
        record = await _call(
            lambda manager: manager.update_project(
                project_id, name=payload.name, icon=payload.icon, color=payload.color
            )
        )
    except ProjectError as exc:
        raise _http_error(exc) from exc
    return ProjectOut.from_record(record)


@router.delete("/projects/{project_id}", response_model=ProjectDeleteOut)
async def delete_project(project_id: str) -> ProjectDeleteOut:
    """从列表中移除项目：**只删 DB 记录，绝不删除磁盘源码**。

    响应回传 ``root_path`` 与 ``source_preserved=true``，供 UI 提示
    「已从列表移除，本地代码未被改动」。

    默认工作区（``id="default"``）不可删除：普通模式直接开始对话要靠它，
    返回 400 ``DEFAULT_PROJECT_PROTECTED`` + 人话引导（新增项目而不是删掉它）。
    """
    try:
        record = await _call(lambda manager: manager.delete_project(project_id))
    except ProjectError as exc:
        raise _http_error(exc) from exc
    return ProjectDeleteOut(
        id=str(record["id"]),
        name=str(record["name"]),
        root_path=str(record["root_path"]),
    )


@router.get("/projects/{project_id}/files", response_model=ProjectFilesOut)
async def list_project_files(
    project_id: str,
    q: str = Query(default="", max_length=200, description="相对路径子串（大小写不敏感）"),
    limit: int = Query(default=50, ge=1, le=200, description="返回条数上限"),
) -> ProjectFilesOut:
    """只读列出项目文件，供输入区 `@file` 补全（不建索引、不缓存）。"""
    try:
        result = await _call(lambda manager: manager.list_files(project_id, query=q, limit=limit))
    except ProjectError as exc:
        raise _http_error(exc) from exc
    return ProjectFilesOut(**result)


@router.get("/projects/{project_id}/tree", response_model=ProjectTreeOut)
async def get_project_tree(
    project_id: str,
    sub_path: str = Query(default="", max_length=512, description="Relative subdirectory under project root"),
    max_depth: int = Query(default=3, ge=1, le=8),
    limit: int = Query(default=500, ge=1, le=2000),
) -> ProjectTreeOut:
    """Read-only project directory tree constrained inside project root."""
    try:
        result = await _call(
            lambda manager: manager.list_tree(
                project_id, sub_path=sub_path, max_depth=max_depth, limit=limit
            )
        )
    except ProjectError as exc:
        raise _http_error(exc) from exc
    return ProjectTreeOut(**result)


@router.get("/projects/{project_id}/file", response_model=ProjectFileContentOut)
async def read_project_file(
    project_id: str,
    path: str = Query(..., min_length=1, max_length=1024, description="Relative path inside project root"),
    max_bytes: int = Query(default=512_000, ge=1024, le=2_000_000),
) -> ProjectFileContentOut:
    """Read-only UTF-8 file preview constrained inside project root."""
    try:
        result = await _call(
            lambda manager: manager.read_file(project_id, rel_path=path, max_bytes=max_bytes)
        )
    except ProjectError as exc:
        raise _http_error(exc) from exc
    return ProjectFileContentOut(**result)


@router.get("/projects/{project_id}/git-status", response_model=ProjectGitStatusOut)
async def get_git_status(project_id: str) -> ProjectGitStatusOut:
    """实时探测分支 / 脏状态 / HEAD（unborn 空仓返回 ``unborn_head=true``）。"""
    try:
        status = await _call(lambda manager: manager.git_status(project_id))
    except ProjectError as exc:
        raise _http_error(exc) from exc
    return ProjectGitStatusOut(**status)


@router.post("/projects/{project_id}/init-git", response_model=InitGitOut)
async def init_project_git(project_id: str) -> InitGitOut:
    """把非 Git 文件夹就地初始化成仓库（``git init`` + 首个空提交）。

    错误码：目录已不存在 ``PATH_NOT_FOUND``（400）；已有 ``.git``
    ``ALREADY_GIT``（409，绝不动用户历史）；git 执行失败 ``GIT_INIT_FAILED``（500，
    ``message`` 带真实 stderr）。成功后 ``vcs_type`` 原地刷新为 ``git``，
    前端重新拉 git-status 即可解锁「独立分支」。
    """
    try:
        result = await _call(lambda manager: manager.init_git(project_id))
    except ProjectError as exc:
        raise _http_error(exc) from exc
    return InitGitOut(**result)
