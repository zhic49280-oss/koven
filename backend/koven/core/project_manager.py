"""项目管理与 Git / Plain 目录探测（P2-03）。

分层：``core``（第 2 层）的**同步**领域逻辑，可被 ``api`` 通过
``asyncio.to_thread`` 调用；本模块不允许 ``await``，也不得被 ``api`` 之外的上层反向依赖。

边界与硬约束（05 P2-03 / ARCHITECTURE §2）：

- 所有 ``git`` 子进程只在这里执行（``api`` 层禁止 import ``subprocess``）；
- 统一带 ``--no-optional-locks``（等价 ``GIT_OPTIONAL_LOCKS=0``）：``git status``
  不再顺手刷新索引，**绝不与用户编辑器/终端争抢 ``index.lock``**；
- 统一带 ``-c core.longpaths=true``（不写用户全局 gitconfig），兼容 Windows 长路径；
- ``.git`` 是目录或文件（``git worktree`` 的 linked worktree 用文件指向
  ``gitdir``）都判定为 Git 仓库；
- unborn HEAD（``git init`` 后尚无 commit）：``git rev-parse --verify HEAD`` 失败
  但 ``git symbolic-ref --short HEAD`` 成功 → ``unborn_head=True``、``head_sha=""``，
  **不得抛异常**（05 P2-03 防敷衍红线）；
- :meth:`ProjectManager.delete_project` 只删 ``projects`` 表记录，**绝不触碰磁盘源码**，
  返回被删记录（含 ``root_path``）供 UI 提示。

典型用法::

    probe(normalize_path("e:/Code/Demo/"))
    with ProjectManager() as manager:
        project = manager.add_project("E:/Code/Demo")
        manager.delete_project(project["id"])

    # 普通模式默认工作区（幂等，id 固定 "default"，路径 <home>/workspaces/default）
    ensure_default_project()
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
import stat
import subprocess
from pathlib import Path
from typing import Any, Optional

from koven.core.db import SwarmDB
from koven.core.guard_errors import GuardBlocked
from koven.core.path_guard import PathGuard
from koven.storage.paths import AppPaths, PathEscapeError

__all__ = [
    "AGENTS_FILENAMES",
    "COMPLETION_IGNORED_DIRS",
    "DEFAULT_PROJECT_ID",
    "DEFAULT_PROJECT_NAME",
    "GIT_TIMEOUT_SECONDS",
    "ProjectError",
    "ProjectManager",
    "add_project",
    "default_workspace_path",
    "delete",
    "ensure_default_project",
    "normalize_path",
    "probe",
]

#: 普通模式固定使用的默认工作区项目 id（前端按此字符串硬编码，不可更改）。
DEFAULT_PROJECT_ID = "default"
#: 默认项目在列表里展示的名字。
DEFAULT_PROJECT_NAME = "默认工作区"

#: 探测基线文件优先级：AGENTS.md 优先，其次 CLAUDE.md（05 P2-03）。
AGENTS_FILENAMES: tuple[str, ...] = ("AGENTS.md", "CLAUDE.md")

#: `@file` 补全遍历时跳过的目录（依赖/构建/版本库），避免把几十万文件扫进来。
COMPLETION_IGNORED_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        "dist",
        "build",
        "out",
        "target",
        ".worktrees",
        ".tmp",
        ".cache",
    }
)

#: 单次补全列举最多访问的文件数；超出后返回 `truncated=true`（不静默截断）。
COMPLETION_MAX_SCAN = 20000

#: 单条 git 探测命令超时；超时按「探测失败」降级，不让 API 挂死。
GIT_TIMEOUT_SECONDS = 10.0

_GIT_BASE_ARGS: tuple[str, ...] = (
    "--no-optional-locks",
    "-c",
    "core.longpaths=true",
)


class ProjectError(ValueError):
    """带结构化错误码的项目操作异常，由 ``api/projects.py`` 映射成 HTTP 响应。

    错误码与 05 P2-03 对齐：``PATH_NOT_FOUND`` / ``NOT_A_DIRECTORY`` /
    ``PERMISSION_DENIED`` / ``PROJECT_EXISTS`` / ``PROJECT_NOT_FOUND`` /
    ``PATH_INVALID``。``hint`` 必须是可执行的中文引导语（前端直接展示）。
    """

    def __init__(
        self,
        code: str,
        message: str,
        hint: str,
        *,
        status_code: int = 400,
        path: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
        self.status_code = status_code
        self.path = path

    def to_detail(self) -> dict[str, str]:
        """HTTP ``detail`` 负载：``code`` / ``message`` / ``hint``（含 path 时附加）。"""
        detail = {"code": self.code, "message": self.message, "hint": self.hint}
        if self.path:
            detail["path"] = self.path
        return detail


# ---------------------------------------------------------------------------
# 路径规范化
# ---------------------------------------------------------------------------


def _strip_trailing_separator(value: str) -> str:
    """去掉尾部分隔符，但保留盘符根 / UNC 根（``E:\\`` 不能变成 ``E:``）。"""
    drive, tail = os.path.splitdrive(value)
    if not tail or tail in (os.sep, os.altsep):
        return value
    return value.rstrip("/\\")


def normalize_path(path: str | os.PathLike[str]) -> str:
    """规范化本地项目路径，作为项目唯一键。

    - ``os.path.abspath``：补全相对路径、统一分隔符；
    - Windows 盘符字母大写归一：``e:/foo`` → ``E:\\foo``；
    - 去尾部分隔符：``E:/foo/`` 与 ``e:/foo`` 归一为同一值；
    - 输出统一用 ``os.sep`` 拼接后的原生形式（Windows 为反斜杠）。
    """
    try:
        raw = os.fspath(path)
    except TypeError as exc:  # 非路径类型：明确报错，不静默当字符串
        raise ProjectError(
            "PATH_INVALID",
            f"无法识别的路径类型：{type(path).__name__}",
            "请传入字符串形式的本地文件夹绝对路径，例如 E:\\Code\\demo。",
        ) from exc
    if isinstance(raw, bytes):
        raw = os.fsdecode(raw)
    text = str(raw).strip()
    if not text:
        raise ProjectError(
            "PATH_INVALID",
            "路径为空",
            "请选择一个本地文件夹后再添加项目。",
        )

    absolute = os.path.abspath(text)
    drive, tail = os.path.splitdrive(absolute)
    if len(drive) == 2 and drive[1] == ":":  # 盘符大小写归一（仅盘符，不动其余大小写）
        drive = drive[0].upper() + ":"
    normalized = os.path.normpath(drive + tail)
    return _strip_trailing_separator(normalized)


# ---------------------------------------------------------------------------
# Git 探测
# ---------------------------------------------------------------------------


def _run_git(root_path: str, args: list[str]) -> Optional[str]:
    """执行只读 git 命令；失败/超时一律返回 ``None``（探测降级，不抛异常）。"""
    command = ["git", *_GIT_BASE_ARGS, *args]
    env = dict(os.environ)
    env["GIT_OPTIONAL_LOCKS"] = "0"  # 双保险：任何子命令都不拿可选锁
    env["GIT_TERMINAL_PROMPT"] = "0"  # 绝不因凭据提示卡住后台进程
    try:
        completed = subprocess.run(
            command,
            cwd=root_path,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=GIT_TIMEOUT_SECONDS,
            check=False,
            env=env,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    return completed.stdout.strip()


def _run_git_write(root_path: str, args: list[str]) -> subprocess.CompletedProcess[str]:
    """执行会改仓库的 git 命令（``init`` / ``commit``），失败由调用方判读。

    与只读探测分开：写命令必须拿到真实 stderr 才能给用户可执行的报错，
    不能像 :func:`_run_git` 那样静默降级成 ``None``（初始化失败却报成功＝伪造）。
    """
    command = ["git", *_GIT_BASE_ARGS, *args]
    env = dict(os.environ)
    env["GIT_OPTIONAL_LOCKS"] = "0"
    env["GIT_TERMINAL_PROMPT"] = "0"  # 绝不因凭据提示卡住后台进程
    return subprocess.run(
        command,
        cwd=root_path,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=GIT_TIMEOUT_SECONDS,
        check=False,
        env=env,
    )


def _local_branches(root_path: str) -> list[str]:
    raw = _run_git(root_path, ["for-each-ref", "--format=%(refname:short)", "refs/heads/"])
    if not raw:
        return []
    return [line.strip() for line in raw.splitlines() if line.strip()]


def _default_base_branch(root_path: str, current_branch: str) -> str:
    """默认基线：有 ``main`` 用 ``main``，否则 ``master``，都没有用当前分支。"""
    branches = set(_local_branches(root_path))
    if "main" in branches:
        return "main"
    if "master" in branches:
        return "master"
    return current_branch


def _agents_md_sha256(root_path: str) -> str:
    """``AGENTS.md`` 优先、否则 ``CLAUDE.md`` 的原始字节 SHA256；都不存在返回空串。"""
    for filename in AGENTS_FILENAMES:
        candidate = Path(root_path) / filename
        try:
            if candidate.is_file():
                return hashlib.sha256(candidate.read_bytes()).hexdigest()
        except OSError:
            continue
    return ""


def _probe_git(root_path: str) -> dict[str, Any]:
    head_sha = _run_git(root_path, ["rev-parse", "--verify", "HEAD"]) or ""
    current_branch = _run_git(root_path, ["symbolic-ref", "--short", "HEAD"]) or ""
    if not current_branch and head_sha:
        # detached HEAD：symbolic-ref 失败但 commit 存在，用 abbrev-ref 得到 "HEAD"
        current_branch = _run_git(root_path, ["rev-parse", "--abbrev-ref", "HEAD"]) or "HEAD"
    unborn_head = not head_sha and bool(current_branch)
    status_porcelain = _run_git(root_path, ["status", "--porcelain"])
    return {
        "vcs_type": "git",
        "current_branch": current_branch,
        "default_base_branch": _default_base_branch(root_path, current_branch),
        "is_dirty": bool((status_porcelain or "").strip()),
        "head_sha": head_sha,
        "unborn_head": unborn_head,
        "agents_md_sha256": _agents_md_sha256(root_path),
    }


def probe(path: str | os.PathLike[str]) -> dict[str, Any]:
    """探测目录的 VCS 类型与 Git 状态（纯读，不修改仓库）。

    返回字段：``root_path`` / ``vcs_type``(``git`` | ``plain``) / ``current_branch`` /
    ``default_base_branch`` / ``is_dirty`` / ``head_sha`` / ``unborn_head`` /
    ``agents_md_sha256``。非 Git 目录除 ``root_path`` 与 ``agents_md_sha256`` 外均为
    ``plain``/空值，绝不执行 git 命令。
    """
    root_path = normalize_path(path)
    git_marker = Path(root_path) / ".git"
    try:
        is_git = git_marker.is_dir() or git_marker.is_file()
    except OSError:
        is_git = False
    if not is_git:
        return {
            "root_path": root_path,
            "vcs_type": "plain",
            "current_branch": "",
            "default_base_branch": "",
            "is_dirty": False,
            "head_sha": "",
            "unborn_head": False,
            "agents_md_sha256": _agents_md_sha256(root_path),
        }
    result = _probe_git(root_path)
    result["root_path"] = root_path
    return result


# ---------------------------------------------------------------------------
# 目录校验
# ---------------------------------------------------------------------------


def _validate_directory(root_path: str) -> None:
    """添加项目前的目录校验：存在 → 是目录 → 至少能读一个目录项。"""
    try:
        info = os.stat(root_path)
    except FileNotFoundError as exc:
        raise ProjectError(
            "PATH_NOT_FOUND",
            f"路径不存在：{root_path}",
            "请先在文件管理器中创建该文件夹，或点击「+ 添加本地项目」重新选择已存在的目录。",
            path=root_path,
        ) from exc
    except PermissionError as exc:
        raise ProjectError(
            "PERMISSION_DENIED",
            f"没有权限访问：{root_path}",
            "请用有权限的账户运行 Koven Desktop，或在文件夹属性→安全中授予当前用户读取权限。",
            path=root_path,
        ) from exc
    except OSError as exc:
        raise ProjectError(
            "PATH_INVALID",
            f"路径无法访问：{root_path}（{exc}）",
            "请确认路径拼写正确（例如 U 盘/网络盘是否已挂载）后重试。",
            path=root_path,
        ) from exc

    if not stat.S_ISDIR(info.st_mode):
        raise ProjectError(
            "NOT_A_DIRECTORY",
            f"不是文件夹：{root_path}",
            "项目管理只接受文件夹；请选择包含源码的目录，而不是单个文件。",
            path=root_path,
        )

    try:
        with os.scandir(root_path) as entries:
            next(entries, None)
    except PermissionError as exc:
        raise ProjectError(
            "PERMISSION_DENIED",
            f"没有读取权限：{root_path}",
            "请在文件夹属性→安全中为当前用户勾选「读取和执行」，或换一个可读目录。",
            path=root_path,
        ) from exc
    except OSError as exc:
        raise ProjectError(
            "PERMISSION_DENIED",
            f"无法读取目录内容：{root_path}（{exc}）",
            "请确认目录未被其他进程独占、且当前账户有读取权限后重试。",
            path=root_path,
        ) from exc


def _project_name(root_path: str) -> str:
    name = os.path.basename(root_path.rstrip("/\\"))
    return name or root_path


def _same_path(left: str, right: str) -> bool:
    """同一性比较：先比规范化值，再按平台大小写规则兜底（Windows 不区分大小写）。"""
    if left == right:
        return True
    return os.path.normcase(left) == os.path.normcase(right)


# ---------------------------------------------------------------------------
# 默认工作区（普通模式不需要用户先选文件夹）
# ---------------------------------------------------------------------------


def default_workspace_path(paths: AppPaths) -> Path:
    """默认工作区目录：``<home>/workspaces/default``（只算路径，不落盘）。

    走 :meth:`AppPaths.resolve_inside` 兜一层「仍在数据根内」校验，
    避免数据根被配置成符号链接等场景下写出根外。
    """
    try:
        return paths.resolve_inside(Path("workspaces") / DEFAULT_PROJECT_ID)
    except (OSError, PathEscapeError) as exc:  # 明确报错，不静默换目录
        raise ProjectError(
            "DEFAULT_WORKSPACE_INVALID",
            f"无法解析默认工作区路径：{paths.root}（{exc}）",
            "请检查数据目录（KOVEN_HOME / LOCALAPPDATA 下的 Koven）是否可访问后重启应用。",
            status_code=500,
            path=str(paths.root),
        ) from exc


def _ensure_directory(root_path: str) -> None:
    """确保目录存在（``mkdir -p`` 语义），失败映射成可读的 :class:`ProjectError`。"""
    target = Path(root_path)
    try:
        if target.is_dir():
            return
        if target.exists():  # 同名的是文件：不能当工作区
            raise ProjectError(
                "NOT_A_DIRECTORY",
                f"默认工作区路径被同名文件占用：{root_path}",
                "请把该文件改名或移走，再重启应用让默认工作区重新创建。",
                path=root_path,
            )
        target.mkdir(parents=True, exist_ok=True)
    except ProjectError:
        raise
    except PermissionError as exc:
        raise ProjectError(
            "PERMISSION_DENIED",
            f"没有权限创建默认工作区：{root_path}",
            "请用有权限的账户运行 Koven Desktop，或在数据目录属性→安全中授予当前用户写入权限。",
            path=root_path,
        ) from exc
    except OSError as exc:
        raise ProjectError(
            "DEFAULT_WORKSPACE_INVALID",
            f"无法创建默认工作区：{root_path}（{exc}）",
            "请确认数据目录所在磁盘未满、未被占用，且路径中没有同名文件挡路后重启应用。",
            status_code=500,
            path=root_path,
        ) from exc


# ---------------------------------------------------------------------------
# ProjectManager：CRUD（DB 记录 ↔ 探测结果）
# ---------------------------------------------------------------------------


class ProjectManager:
    """项目注册表门面：全部同步方法，API 层经 ``asyncio.to_thread`` 调用。

    每次实例化会打开一条 ``SwarmDB`` 连接（迁移器幂等），``close()`` 后释放；
    也接受外部注入的 ``db``（单测/复用）。
    """

    def __init__(
        self,
        db: SwarmDB | None = None,
        *,
        db_path: str | os.PathLike[str] | None = None,
        create_dirs: bool = True,
    ) -> None:
        if db is not None:
            self._db = db
            self._owns_db = False
        else:
            path = Path(db_path) if db_path is not None else AppPaths(create=create_dirs).db_path
            self._db = SwarmDB(path)
            self._owns_db = True

    def __enter__(self) -> "ProjectManager":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def close(self) -> None:
        if self._owns_db:
            self._db.close()

    # ---- 查询 ---------------------------------------------------------

    def list_projects(self, limit: int = 100) -> list[dict[str, Any]]:
        return self._db.list_projects(limit=limit)

    def get_project(self, project_id: str) -> Optional[dict[str, Any]]:
        return self._db.get_project(project_id)

    def require_project(self, project_id: str) -> dict[str, Any]:
        """取项目或抛 ``PROJECT_NOT_FOUND``（404），供 API/内部复用。"""
        project = self._db.get_project(project_id)
        if project is None:
            raise ProjectError(
                "PROJECT_NOT_FOUND",
                f"项目不存在：{project_id}",
                "请刷新项目列表；若项目已被移除，请重新点击「+ 添加本地项目」注册该文件夹。",
                status_code=404,
            )
        return project

    def find_by_root_path(self, root_path: str) -> Optional[dict[str, Any]]:
        """按规范化路径查重（覆盖 ``E:/x`` 与 ``e:/x/`` 这类写法差异）。"""
        target = normalize_path(root_path)
        for project in self._db.list_projects(limit=1000):
            if _same_path(project["root_path"], target):
                return project
        return None

    def ensure_default_project(self, paths: AppPaths | None = None) -> dict[str, Any]:
        """幂等保证「默认工作区」项目存在，返回其记录（``id="default"``）。

        契约（前端按此硬编码，改动即破坏兼容）：

        - id 固定为 :data:`DEFAULT_PROJECT_ID`；
        - 路径固定为 ``<home>/workspaces/default``（``home`` 即 ``AppPaths.root``，
          未传 ``paths`` 时取 :func:`koven.storage.paths.default_home`）；
        - ``vcs_type="plain"``、``default_base_branch=""``（不是 Git 仓库）。

        幂等性：**先查 DB 再决定是否创建**。已有记录时只校验磁盘目录，
        目录被用户删掉就原地 ``mkdir -p`` 重建，绝不产生第二条记录、也不覆盖
        记录上已有的字段（用户可能对默认工作区执行过 ``init-git``）。
        并发下两个请求同时创建会撞主键，此时回读已存在的记录而不是报错。
        """
        resolved_paths = paths if paths is not None else AppPaths(create=True)
        expected = default_workspace_path(resolved_paths)

        existing = self._db.get_project(DEFAULT_PROJECT_ID)
        if existing is not None:
            _ensure_directory(str(existing["root_path"]))
            return existing

        target = normalize_path(expected)
        occupant = self.find_by_root_path(target)
        if occupant is not None:
            # 该目录已被别的项目登记（UNIQUE(root_path)），无法再建 id="default"。
            raise ProjectError(
                "DEFAULT_PROJECT_CONFLICT",
                f"默认工作区目录已被项目「{occupant['name']}」占用：{target}",
                "请在项目列表中移除该文件夹记录（不会删除磁盘文件），然后重启应用。",
                status_code=409,
                path=target,
            )

        _ensure_directory(target)
        try:
            return self._db.create_project(
                name=DEFAULT_PROJECT_NAME,
                root_path=target,
                vcs_type="plain",
                default_base_branch="",
                default_dod_commands=[],
                agents_md_sha256="",
                project_id=DEFAULT_PROJECT_ID,
            )
        except sqlite3.IntegrityError:
            # 并发：另一个请求刚建好同 id 的记录 → 回读，不报错、不重复插入。
            record = self._db.get_project(DEFAULT_PROJECT_ID)
            if record is not None:
                return record
            raise

    def git_status(self, project_id: str) -> dict[str, Any]:
        """项目实时 Git / Plain 状态（供 ``GET /projects/{id}/git-status``）。"""
        project = self.require_project(project_id)
        root_path = project["root_path"]
        if not os.path.isdir(root_path):
            raise ProjectError(
                "PATH_NOT_FOUND",
                f"项目目录已不存在：{root_path}",
                "该文件夹可能被移动或删除；请在文件管理器中恢复路径，或从列表移除后重新添加项目。",
                path=root_path,
            )
        status = probe(root_path)
        status["project_id"] = project["id"]
        status["name"] = project["name"]
        status["registered_vcs_type"] = project["vcs_type"]
        status["registered_agents_md_sha256"] = project["agents_md_sha256"]
        return status

    def list_files(
        self,
        project_id: str,
        *,
        query: str = "",
        limit: int = 50,
    ) -> dict[str, Any]:
        """列举项目内文件（供输入区 `@file` 补全），不做任何索引或缓存。

        只读目录树：跳过 :data:`COMPLETION_IGNORED_DIRS` 与隐藏目录/文件，
        相对路径统一 ``/`` 分隔。``query`` 按「相对路径子串」大小写不敏感过滤；
        结果按「文件名前缀 → 文件名包含 → 路径包含」排序，再按层级/长度稳定收敛。

        诚实性：访问文件数超过 :data:`COMPLETION_MAX_SCAN`、或结果多于 ``limit``
        时返回 ``truncated=True``，调用方不得声称已列全。
        """
        project = self.require_project(project_id)
        root_path = str(project["root_path"])
        if not os.path.isdir(root_path):
            raise ProjectError(
                "PATH_NOT_FOUND",
                f"项目目录已不存在：{root_path}",
                "该文件夹可能被移动或删除；请在文件管理器中恢复路径，或从列表移除后重新添加项目。",
                path=root_path,
            )

        needle = query.strip().lower()
        max_results = max(0, int(limit))
        candidates: list[str] = []
        scanned = 0
        truncated = False

        for dirpath, dirnames, filenames in os.walk(root_path, onerror=lambda _exc: None):
            dirnames[:] = sorted(
                name
                for name in dirnames
                if name not in COMPLETION_IGNORED_DIRS and not name.startswith(".")
            )
            for filename in sorted(filenames):
                if filename.startswith("."):
                    continue
                scanned += 1
                if scanned > COMPLETION_MAX_SCAN:
                    truncated = True
                    break
                absolute = os.path.join(dirpath, filename)
                relative = os.path.relpath(absolute, root_path).replace(os.sep, "/")
                if needle and needle not in relative.lower():
                    continue
                candidates.append(relative)
            if truncated:
                break

        def rank(path: str) -> tuple[int, int, int, str]:
            lowered = path.lower()
            base = lowered.rsplit("/", 1)[-1]
            if not needle:
                bucket = 0
            elif base.startswith(needle):
                bucket = 0
            elif needle in base:
                bucket = 1
            else:
                bucket = 2
            return (bucket, lowered.count("/"), len(lowered), lowered)

        ordered = sorted(candidates, key=rank)
        if len(ordered) > max_results:
            truncated = True
        return {
            "project_id": str(project["id"]),
            "root_path": root_path,
            "files": ordered[:max_results],
            "truncated": truncated,
        }

    def update_project(
        self,
        project_id: str,
        *,
        name: str | None = None,
        icon: str | None = None,
        color: str | None = None,
    ) -> dict[str, Any]:
        """Update editable project display metadata (`name`, `icon`, `color`)."""
        project = self.require_project(project_id)
        fields: dict[str, Any] = {}
        if name is not None:
            cleaned_name = str(name).strip()
            if not cleaned_name:
                raise ProjectError(
                    "PROJECT_NAME_EMPTY",
                    "Project name cannot be empty",
                    "Provide a non-empty project display name.",
                    status_code=400,
                )
            fields["name"] = cleaned_name
        if icon is not None:
            fields["icon"] = str(icon).strip()[:64]
        if color is not None:
            fields["color"] = str(color).strip()[:32]
        if not fields:
            return project
        updated = self._db.update_project(project_id, **fields)
        if updated is None:
            raise ProjectError(
                "PROJECT_NOT_FOUND",
                f"项目不存在：{project_id}",
                "请刷新左侧项目列表后再试。",
                status_code=404,
            )
        return updated

    def list_tree(
        self,
        project_id: str,
        *,
        sub_path: str = "",
        max_depth: int = 3,
        limit: int = 500,
    ) -> dict[str, Any]:
        """Return a bounded, path-confined directory tree under project root."""
        project = self.require_project(project_id)
        root_path = str(project["root_path"])
        if not os.path.isdir(root_path):
            raise ProjectError(
                "PATH_NOT_FOUND",
                f"项目目录已不存在：{root_path}",
                "该文件夹可能被移动或删除；请在文件管理器中恢复路径，或从列表移除后重新添加项目。",
                path=root_path,
            )
        guard = PathGuard(root_path)
        target_rel = str(sub_path or "").strip()
        try:
            start_dir, _ = guard.resolve(target_rel or ".")
        except GuardBlocked as exc:
            raise ProjectError(exc.code, exc.message, exc.hint, status_code=400) from exc
        if not start_dir.is_dir():
            raise ProjectError(
                "NOT_A_DIRECTORY",
                f"Not a directory: {target_rel or '.'}",
                "Provide a valid relative directory path inside the project root.",
                status_code=400,
            )

        depth_limit = max(1, min(int(max_depth), 8))
        count_limit = max(1, min(int(limit), 2000))
        counter = [0]
        truncated = [False]

        def walk_dir(directory: Path, depth: int) -> list[dict[str, Any]]:
            if depth > depth_limit or counter[0] >= count_limit:
                if counter[0] >= count_limit:
                    truncated[0] = True
                return []
            try:
                entries = sorted(
                    directory.iterdir(),
                    key=lambda p: (not p.is_dir(), p.name.lower()),
                )
            except OSError:
                return []
            nodes: list[dict[str, Any]] = []
            for entry in entries:
                name = entry.name
                if name in COMPLETION_IGNORED_DIRS or name == ".git":
                    continue
                if counter[0] >= count_limit:
                    truncated[0] = True
                    break
                # Resolve via PathGuard to guard against external symlinks/junctions.
                try:
                    resolved_entry, rel_posix = guard.resolve(str(entry))
                except GuardBlocked:
                    continue
                counter[0] += 1
                if resolved_entry.is_dir():
                    children = walk_dir(resolved_entry, depth + 1) if depth < depth_limit else []
                    nodes.append(
                        {
                            "name": name,
                            "path": rel_posix,
                            "kind": "dir",
                            "size": None,
                            "children": children,
                        }
                    )
                elif resolved_entry.is_file():
                    try:
                        size = int(resolved_entry.stat().st_size)
                    except OSError:
                        size = None
                    nodes.append(
                        {
                            "name": name,
                            "path": rel_posix,
                            "kind": "file",
                            "size": size,
                            "children": [],
                        }
                    )
            return nodes

        return {
            "project_id": str(project["id"]),
            "root_path": root_path,
            "nodes": walk_dir(start_dir, 1),
            "truncated": truncated[0],
        }

    def read_file(
        self,
        project_id: str,
        *,
        rel_path: str,
        max_bytes: int = 512_000,
    ) -> dict[str, Any]:
        """Read a UTF-8 file safely within project root (no path escapes / .git access)."""
        project = self.require_project(project_id)
        root_path = str(project["root_path"])
        if not os.path.isdir(root_path):
            raise ProjectError(
                "PATH_NOT_FOUND",
                f"项目目录已不存在：{root_path}",
                "该文件夹可能被移动或删除；请在文件管理器中恢复路径，或从列表移除后重新添加项目。",
                path=root_path,
            )

        raw = str(rel_path or "").strip()
        if not raw:
            raise ProjectError(
                "INVALID_ARGUMENT",
                "File path is required",
                "Provide a relative path inside the project root.",
                status_code=400,
            )
        guard = PathGuard(root_path)
        try:
            resolved, rel_posix = guard.resolve(raw)
        except GuardBlocked as exc:
            raise ProjectError(exc.code, exc.message, exc.hint, status_code=400) from exc

        parts = [part for part in rel_posix.split("/") if part and part != "."]
        if rel_posix == "." or ".git" in parts:
            raise ProjectError(
                "PATH_FORBIDDEN",
                f"Access denied for protected path: {rel_posix}",
                "Repository internal files cannot be previewed directly.",
                status_code=403,
            )
        if not resolved.exists():
            raise ProjectError(
                "FILE_NOT_FOUND",
                f"File not found: {rel_posix}",
                "Refresh the file tree and select an existing file.",
                status_code=404,
                path=rel_posix,
            )
        if resolved.is_dir():
            raise ProjectError(
                "PATH_IS_DIRECTORY",
                f"Cannot read directory as file: {rel_posix}",
                "Select a file instead of a folder.",
                status_code=400,
                path=rel_posix,
            )

        cap = max(1024, min(int(max_bytes), 2_000_000))
        try:
            total_size = int(resolved.stat().st_size)
            with resolved.open("rb") as fh:
                raw_bytes = fh.read(cap + 1)
        except OSError as exc:
            raise ProjectError(
                "PERMISSION_DENIED",
                f"Unable to read file {rel_posix}: {exc}",
                "Check read permissions on this file.",
                status_code=403,
                path=rel_posix,
            ) from exc

        truncated = len(raw_bytes) > cap
        sample = raw_bytes[:cap]
        if b"\x00" in sample:
            return {
                "project_id": str(project["id"]),
                "path": rel_posix,
                "content": "",
                "size": total_size,
                "truncated": False,
                "binary": True,
            }
        return {
            "project_id": str(project["id"]),
            "path": rel_posix,
            "content": sample.decode("utf-8", errors="replace"),
            "size": total_size,
            "truncated": truncated,
            "binary": False,
        }

    # ---- 写入 ---------------------------------------------------------

    def init_git(self, project_id: str) -> dict[str, Any]:
        """把已注册的非 Git 文件夹就地初始化成 Git 仓库（``POST /projects/{id}/init-git``）。

        为什么需要：plain 项目在「新建对话」里「独立分支」被置灰，用户既不知道
        原因也没有可点的出口；这里给一条可执行修复路径 —— ``git init`` + 首个
        空提交，让 ``isolated_worktree`` 立即可用，不需要用户自己开终端敲命令。

        约束与诚实性（05 P2-03 防敷衍红线）：

        - 只有「目录里没有 ``.git``」时才初始化，已有仓库返回 ``ALREADY_GIT``（409），
          **绝不动用户已有历史**；
        - ``git init`` / ``commit`` 失败时把真实 stderr 带回 API（``GIT_INIT_FAILED``），
          不返回假成功；
        - 成功后原地刷新 DB 的 ``vcs_type``/``default_base_branch``，否则会话创建
          仍会按旧的 ``plain`` 快照拒绝独立分支。
        """
        project = self.require_project(project_id)
        root_path = str(project["root_path"])
        if not os.path.isdir(root_path):
            raise ProjectError(
                "PATH_NOT_FOUND",
                f"项目目录已不存在：{root_path}",
                "该文件夹可能被移动或删除；请在文件管理器中恢复路径，或从列表移除后重新添加项目。",
                path=root_path,
            )

        marker = Path(root_path) / ".git"
        try:
            already_git = marker.is_dir() or marker.is_file()
        except OSError:
            already_git = False
        if already_git:
            raise ProjectError(
                "ALREADY_GIT",
                f"该文件夹已经是 Git 仓库：{root_path}",
                "刷新项目状态后即可直接使用独立分支，无需再次初始化。",
                status_code=409,
                path=root_path,
            )

        try:
            initialized = _run_git_write(root_path, ["init", "-q"])
        except (OSError, subprocess.SubprocessError) as exc:
            raise ProjectError(
                "GIT_INIT_FAILED",
                f"无法执行 git init：{exc}",
                "请确认已安装 Git 并加入 PATH（终端里能运行 git --version）后重试。",
                status_code=500,
                path=root_path,
            ) from exc
        if initialized.returncode != 0:
            detail = (initialized.stderr or initialized.stdout or "").strip()
            raise ProjectError(
                "GIT_INIT_FAILED",
                f"git init 失败（退出码 {initialized.returncode}）：{detail or '无输出'}",
                "请检查文件夹权限，或先在终端里手动运行 git init 看具体报错。",
                status_code=500,
                path=root_path,
            )

        # 空提交：没有它 HEAD 仍是 unborn，`git worktree add` 无法基于 HEAD 建工作树。
        # 身份用 -c 临时注入，绝不写用户全局 gitconfig。
        try:
            committed = _run_git_write(
                root_path,
                [
                    "-c",
                    "user.name=Koven",
                    "-c",
                    "user.email=koven@localhost",
                    "commit",
                    "--allow-empty",
                    "-q",
                    "-m",
                    "init",
                ],
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise ProjectError(
                "GIT_INIT_FAILED",
                f"git commit 无法执行：{exc}",
                "仓库已 git init 但首个提交未创建；请检查 Git 安装后在终端运行 git status 排查。",
                status_code=500,
                path=root_path,
            ) from exc
        if committed.returncode != 0:
            detail = (committed.stderr or committed.stdout or "").strip()
            raise ProjectError(
                "GIT_INIT_FAILED",
                f"首个提交失败（退出码 {committed.returncode}）：{detail or '无输出'}",
                "仓库已 git init 但缺少首个提交；请按上面的 git 报错处理后重试。",
                status_code=500,
                path=root_path,
            )

        status = probe(root_path)
        branch = str(status.get("current_branch") or "")
        commit_sha = str(status.get("head_sha") or "")
        if not branch or not commit_sha:
            raise ProjectError(
                "GIT_INIT_FAILED",
                f"git init 完成但无法读取分支/HEAD（branch={branch!r}, head={commit_sha!r}）",
                "请在该文件夹运行 git status 与 git log -1 后反馈，不要据此认为初始化成功。",
                status_code=500,
                path=root_path,
            )

        self._db.update_project(
            project_id,
            vcs_type="git",
            default_base_branch=str(status.get("default_base_branch") or branch),
            agents_md_sha256=str(status.get("agents_md_sha256") or ""),
        )
        return {
            "ok": True,
            "project_id": project_id,
            "root_path": root_path,
            "branch": branch,
            "commit": commit_sha,
        }

    def add_project(
        self,
        root_path: str | os.PathLike[str],
        *,
        name: str | None = None,
        default_dod_commands: list[str] | None = None,
    ) -> dict[str, Any]:
        """校验并注册一个本地目录；路径重复返回 ``PROJECT_EXISTS``（409）。"""
        target = normalize_path(root_path)
        _validate_directory(target)
        if self.find_by_root_path(target) is not None:
            raise ProjectError(
                "PROJECT_EXISTS",
                f"该项目已添加：{target}",
                "请直接切换到左侧已有项目；若要更换名称，请先移除旧记录（不会删除磁盘源码）再重新添加。",
                status_code=409,
                path=target,
            )

        detected = probe(target)
        try:
            return self._db.create_project(
                name=(name or "").strip() or _project_name(target),
                root_path=target,
                vcs_type=detected["vcs_type"],
                default_base_branch=detected["default_base_branch"],
                default_dod_commands=default_dod_commands or [],
                agents_md_sha256=detected["agents_md_sha256"],
            )
        except sqlite3.IntegrityError as exc:  # UNIQUE(root_path) 兜底（并发双击等）
            raise ProjectError(
                "PROJECT_EXISTS",
                f"该项目已添加：{target}",
                "请刷新左侧项目列表；重复提交不会创建第二条记录。",
                status_code=409,
                path=target,
            ) from exc

    def delete_project(self, project_id: str) -> dict[str, Any]:
        """只删除 ``projects`` 记录，**绝不触碰磁盘源码**；返回被删记录（含 root_path）。

        外键 ``ON DELETE CASCADE`` 会清理项目下会话/运行等数据库记录，但
        ``root_path`` 指向的真实文件与 ``.git`` 完全保留（05 P2-03 防敷衍红线）。

        默认工作区（``id="default"``）是普通模式的固定入口，删掉它会让
        「直接开始对话」失去落点，因此直接拒绝（400），并给出可执行的替代做法。
        """
        if project_id == DEFAULT_PROJECT_ID:
            raise ProjectError(
                "DEFAULT_PROJECT_PROTECTED",
                f"「{DEFAULT_PROJECT_NAME}」是普通模式的固定工作目录，不能删除。",
                "如需换个目录工作，请点「+ 添加本地项目」新建项目并切换到它；默认工作区可以继续留着。",
                status_code=400,
            )
        deleted = self._db.delete_project(project_id)
        if deleted is None:
            raise ProjectError(
                "PROJECT_NOT_FOUND",
                f"项目不存在：{project_id}",
                "列表可能已刷新过；请重新加载项目列表后再操作。",
                status_code=404,
            )
        return deleted


# ---------------------------------------------------------------------------
# 模块级便捷函数（卡片签名：delete(project_id)）
# ---------------------------------------------------------------------------


def add_project(
    root_path: str | os.PathLike[str],
    *,
    name: str | None = None,
    default_dod_commands: list[str] | None = None,
    db: SwarmDB | None = None,
) -> dict[str, Any]:
    """单次注册（自带连接生命周期），便于脚本与轻量调用。"""
    with ProjectManager(db=db) as manager:
        return manager.add_project(root_path, name=name, default_dod_commands=default_dod_commands)


def delete(project_id: str, *, db: SwarmDB | None = None) -> dict[str, Any]:
    """删除项目记录（不碰磁盘），返回 ``{"id", "root_path", ...}``。"""
    with ProjectManager(db=db) as manager:
        return manager.delete_project(project_id)


def ensure_default_project(
    paths: AppPaths | None = None,
    *,
    db: SwarmDB | None = None,
) -> dict[str, Any]:
    """幂等保证默认工作区存在并返回记录（``id="default"``，自带连接生命周期）。

    ``paths`` 缺省时按 :func:`koven.storage.paths.default_home` 解析数据根；
    测试与多环境可显式传入 ``AppPaths(root=...)``。
    """
    with ProjectManager(db=db) as manager:
        return manager.ensure_default_project(paths)
