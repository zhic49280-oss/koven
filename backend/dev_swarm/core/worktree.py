"""Windows 安全的 Git Worktree 管理器（P2-04）。

分层：``core``（第 2 层）的**同步**领域逻辑，``api`` 层通过 ``asyncio.to_thread``
调用（ARCHITECTURE §2.2：core 内不得 ``await``）。与 :mod:`dev_swarm.core.project_manager`
一样，本模块是「怎么操作 git」的领域知识，所有 git 子进程只在这里执行。

三条硬约束（05 P2-04 / 01 §4.4-4.5）：

1. **短路径**：Worktree 只能落在 ``<DEV_SWARM_HOME>/wt/<proj_8hex>/<sess_8hex>``，
   整条路径必须 ``< 90`` 字符（Windows 长路径 + ``node_modules`` 嵌套很容易撞 260，
   不能把 Worktree 建在项目深层目录里）。
2. **依赖复用不复制**：``link_deps`` 只用 junction（``mklink /J``，非管理员可用）
   把主仓已存在的 ``node_modules`` / ``.venv`` / ``.next`` / ``target`` 链到 Worktree，
   调用后 Worktree 目录体积变化必须 ``< 1MB``；**禁止 npm install / 复制依赖**。
3. **删除绝不跟随 junction**：``unlink_deps`` 只对 reparse point 调用 ``os.rmdir``
   （删链接本身），递归扫描时遇到 reparse point 立刻停住、绝不进入目标；
   ``remove`` 必须「先 unlink_deps → git worktree remove --force → git worktree prune」。
   实测（git 2.56 / Py3.11）：junction 在场时 ``git worktree remove --force`` 返回 0
   却留下整个目录，必须先摘链接才能真正删干净；同时任何递归删除实现（不同 git /
   脚本 / 旧版 ``shutil``）是否跟随 junction 取决于版本，**不能把主仓依赖的安危押在
   实现细节上**——所以规则是「先摘链接，再删目录」，永不递归进入链接目标。

Windows 文件句柄有延迟释放，``remove`` 对 git 删除与目录清理各重试 3 次；
所有 git 命令统一带 ``--no-optional-locks``（不抢 ``index.lock``）与
``-c core.longpaths=true``（不改用户全局 ``.git/config``）。

典型用法::

    paths = AppPaths()
    manager = WorktreeManager(paths, project_manager)
    info = manager.create(project, "sess-1a2b3c4d", "main", "swarm/1a2b3c4d")
    manager.link_deps(project["root_path"], info["worktree_path"])
    ...
    manager.remove(project, "sess-1a2b3c4d")
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import stat
import subprocess
import time
from pathlib import Path
from typing import Any, Mapping, Optional

from dev_swarm.storage.paths import AppPaths

__all__ = [
    "DEP_DIR_NAMES",
    "MAX_LINK_DELTA_BYTES",
    "MAX_WORKTREE_PATH_LEN",
    "WorktreeError",
    "WorktreeManager",
    "is_reparse_point",
]

#: Worktree 路径总长上限（不含结尾分隔符）：``< 90`` 是 05 P2-04 的硬指标。
MAX_WORKTREE_PATH_LEN = 90

#: 允许以 junction 方式从主仓只读复用的依赖/构建目录（顺序即链接顺序）。
#: 只链接「主仓已存在且 Worktree 内不存在」的目录，绝不覆盖 Worktree 自己的内容。
DEP_DIR_NAMES: tuple[str, ...] = ("node_modules", ".venv", "venv", ".next", "target")

#: ``link_deps`` 后 Worktree 体积增长上限（字节）。junction 只占目录项、不复制内容，
#: 超过 1MB 说明实现退化成了复制——直接抛错并回滚本次链接。
MAX_LINK_DELTA_BYTES = 1024 * 1024

#: 单条 git 命令超时（秒）。worktree add/remove 在慢盘上可能偏慢，给足余量。
_GIT_TIMEOUT_SECONDS = 120.0

#: Windows 目录 junction / symlink 的 FILE_ATTRIBUTE_REPARSE_POINT 位。
_FILE_ATTRIBUTE_REPARSE_POINT = 0x400

#: ``unlink_deps`` 的递归深度上限：只兜住 ``apps/desktop/node_modules`` 这类浅层，
#: 同时给恶意/异常目录结构一个硬边界。
_MAX_SCAN_DEPTH = 12

_GIT_BASE_ARGS: tuple[str, ...] = ("--no-optional-locks", "-c", "core.longpaths=true")

_ID_PREFIXES: tuple[str, ...] = (
    "proj-",
    "proj_",
    "sess-",
    "sess_",
    "card-",
    "card_",
    "subagent-",
    "subagent_",
)

_HEX8_RE = re.compile(r"^[0-9a-fA-F]{8,}$")


class WorktreeError(RuntimeError):
    """带结构化错误码的 Worktree 操作异常（供 api 层映射 HTTP 响应）。

    错误码：

    - ``WORKTREE_UNSUPPORTED``：项目是 plain 目录 / 不是 Git 仓库，不支持 worktree；
    - ``WORKTREE_REPO_NOT_FOUND``：项目根目录已不存在；
    - ``WORKTREE_PATH_TOO_LONG``：短路径仍 ``>= 90`` 字符（配置的 DEV_SWARM_HOME 太深）；
    - ``WORKTREE_EXISTS``：目标目录已有内容，拒绝覆盖；
    - ``WORKTREE_CREATE_FAILED`` / ``WORKTREE_REMOVE_FAILED``：git 命令失败（附 stderr）；
    - ``WORKTREE_BRANCH_INVALID``：分支名不合法；
    - ``WORKTREE_BASE_INVALID``：无法确定基线分支（detached HEAD / 空仓库）；
    - ``WORKTREE_ID_INVALID`` / ``WORKTREE_PROJECT_INVALID``：ID 或项目记录不可用；
    - ``WORKTREE_NOT_FOUND`` / ``WORKTREE_LIST_FAILED`` / ``WORKTREE_PRUNE_FAILED`` /
      ``WORKTREE_GIT_FAILED``：目录不存在、查询/prune 失败、git 不可执行；
    - ``WORKTREE_LINK_FAILED``：junction 创建失败，或自检发现体积像是「复制」；
    - ``WORKTREE_UNLINK_REFUSED``：要对真实目录调用删除（安全兜底，绝不执行）。
    """

    def __init__(self, code: str, message: str, hint: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
        self.status_code = status_code

    def to_detail(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message, "hint": self.hint}

    def __str__(self) -> str:  # pragma: no cover - 便于日志
        return f"[{self.code}] {self.message}"


# ---------------------------------------------------------------------------
# 链接（junction）判定与安全删除
# ---------------------------------------------------------------------------


def is_reparse_point(path: str | os.PathLike[str]) -> bool:
    """路径本身是不是 reparse point（Windows junction / symlink）。

    只 ``lstat`` 自身，**不跟随**：Python 3.11 没有 ``os.path.isjunction``，
    因此直接读 ``st_file_attributes`` 的 ``FILE_ATTRIBUTE_REPARSE_POINT`` 位，
    并在可用时优先用标准库判定（3.12+）。
    """
    try:
        info = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(info.st_mode):
        return True
    checker = getattr(os.path, "isjunction", None)
    if checker is not None:  # pragma: no cover - 3.12+ 走这里
        try:
            if checker(path):
                return True
        except OSError:
            return False
    return bool(getattr(info, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT)


def _remove_link(path: Path) -> None:
    """只删除链接本身；对真实目录一律拒绝（防 junction 误删主仓依赖）。"""
    if is_reparse_point(path):
        # Windows：RemoveDirectoryW 对 junction/symlink 只摘链接，不进入目标。
        # POSIX：目录 symlink 用 unlink（rmdir 会 ENOTDIR）。
        if os.name == "nt":
            os.rmdir(path)
        else:
            os.unlink(path)
        return
    raise WorktreeError(
        "WORKTREE_UNLINK_REFUSED",
        f"拒绝删除非链接目录：{path}",
        "unlink_deps 只允许剥离 junction/symlink；删除真实目录请走 git worktree remove。",
    )


def _tree_size_no_follow(root: Path) -> int:
    """目录体积，**跳过 reparse point**（否则会把主仓 node_modules 算进来）。"""
    total = 0
    stack = [root]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    if is_reparse_point(entry.path):
                        continue
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total


def _rmtree_safe(path: Path, *, attempts: int = 3) -> None:
    """清掉 Worktree 残留目录：先剥 junction，再按需重试（Windows 句柄延迟）。"""

    def _onerror(func, target, _exc):  # noqa: ANN001 - shutil 3.11 回调签名
        try:
            os.chmod(target, stat.S_IWRITE | stat.S_IREAD)
            func(target)
        except OSError:
            pass

    last: Optional[BaseException] = None
    for index in range(max(1, attempts)):
        try:
            # 每轮都先剥链接：即便上一轮只删掉了一半，也绝不会跟进目标目录。
            _strip_links(path)
            shutil.rmtree(path, onerror=_onerror)
            return
        except OSError as exc:  # 文件被占用/只读：退避后重试
            last = exc
            time.sleep(0.2 * (index + 1))
    if last is not None and path.exists():
        raise WorktreeError(
            "WORKTREE_REMOVE_FAILED",
            f"Worktree 目录删除失败（重试 {attempts} 次）：{path}（{last}）",
            "请确认没有进程占用该目录（关闭终端/编辑器）后重试清理。",
        )


def _strip_links(root: Path) -> list[str]:
    """``unlink_deps`` 的实现体（供内部复用，不抛链接错误）。"""
    removed: list[str] = []
    if not root.is_dir():
        return removed
    stack: list[tuple[Path, int]] = [(root, 0)]
    while stack:
        current, depth = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    path = Path(entry.path)
                    if is_reparse_point(path):
                        # 绝不进入目标：只摘链接本身，然后继续下一个同级项。
                        _remove_link(path)
                        removed.append(str(path))
                        continue
                    if depth >= _MAX_SCAN_DEPTH:
                        continue
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append((path, depth + 1))
                    except OSError:
                        continue
        except OSError:
            continue
    return removed


# ---------------------------------------------------------------------------
# 短 ID / 短路径
# ---------------------------------------------------------------------------


def _short_component(value: object, label: str) -> str:
    """``proj-1a2b3c4d`` / ``sess-1a2b3c4d`` → ``1a2b3c4d``；非 hex 则取 SHA256 前 8。"""
    if value is None:
        raise WorktreeError(
            "WORKTREE_ID_INVALID",
            f"{label} 为空",
            "创建 Worktree 需要稳定的项目 ID 与会话 ID。",
        )
    text = str(value).strip()
    lowered = text.lower()
    for prefix in _ID_PREFIXES:
        if lowered.startswith(prefix):
            text = text[len(prefix):]
            break
    text = text.strip("-_ ")
    if not text:
        raise WorktreeError(
            "WORKTREE_ID_INVALID",
            f"{label} 去掉前缀后为空：{value!r}",
            "请传入形如 project-1a2b3c4d 的稳定 ID。",
        )
    if _HEX8_RE.match(text):
        return text[:8].lower()
    # 非 8 位 hex（例如 title/slug）：确定性地哈希，保证同一 ID 永远同一目录。
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]


class WorktreeManager:
    """会话隔离 Worktree 的生命周期门面（全部同步方法）。

    :param paths: 数据根（决定 ``wt/<proj_8hex>/<sess_8hex>`` 的落点）。
    :param project_manager: 可选；``create``/``remove`` 收到项目 ID 字符串时用它
        解析出 ``root_path``。传 dict 时不需要它。
    """

    def __init__(self, paths: AppPaths, project_manager: Any = None) -> None:
        self._paths = paths
        self._project_manager = project_manager

    # ---- 路径 ---------------------------------------------------------

    def short_path(self, project_id: str, session_id: str) -> Path:
        """``<DEV_SWARM_HOME>/wt/<proj_8hex>/<sess_8hex>``，并断言总长 ``< 90``。"""
        project = _short_component(project_id, "project_id")
        session = _short_component(session_id, "session_id")
        path = self._paths.wt_dir / project / session
        text = str(path)
        if len(text) >= MAX_WORKTREE_PATH_LEN:
            raise WorktreeError(
                "WORKTREE_PATH_TOO_LONG",
                f"Worktree 路径 {len(text)} 字符，超过 {MAX_WORKTREE_PATH_LEN} 上限：{text}",
                "请把 DEV_SWARM_HOME 设在更短的目录（如 %LOCALAPPDATA%\\DevSwarmDesktop），"
                "或在设置中缩短数据根路径。",
            )
        return path

    # ---- 创建 ---------------------------------------------------------

    def create(
        self,
        project: Mapping[str, Any] | str,
        session_id: str,
        base_branch: str = "",
        session_branch: str = "",
    ) -> dict[str, Any]:
        """``git -C <repo> worktree add -b <branch> <short_path> <base>``。

        ``base_branch`` 为空时回退项目 ``default_base_branch``，再回退当前分支；
        ``session_branch`` 为空时用 ``swarm/<sess_8hex>``。
        """
        record = self._coerce_project(project)
        repo = self._require_git_repo(record)
        base = (base_branch or str(record.get("default_base_branch") or "")).strip()
        if not base:
            base = self._current_branch(repo)
        branch = (session_branch or "").strip() or f"swarm/{_short_component(session_id, 'session_id')}"

        target = self.short_path(str(record["id"]), session_id)
        if target.exists():
            try:
                has_content = any(target.iterdir())
            except OSError as exc:
                raise WorktreeError(
                    "WORKTREE_EXISTS",
                    f"Worktree 目录无法读取：{target}（{exc}）",
                    "请检查目录权限，或先在「会话」面板删除旧会话再重试。",
                ) from exc
            if has_content:
                raise WorktreeError(
                    "WORKTREE_EXISTS",
                    f"Worktree 目录已存在且非空：{target}",
                    "同一会话只允许一个 Worktree；请先删除旧会话，或为本次运行新建会话。",
                )

        self._assert_branch_name(repo, branch)
        target.parent.mkdir(parents=True, exist_ok=True)

        completed = self._git(
            repo,
            ["worktree", "add", "-b", branch, str(target), base],
        )
        if completed.returncode != 0:
            raise WorktreeError(
                "WORKTREE_CREATE_FAILED",
                f"git worktree add 失败（{base} → {branch}）：{_detail(completed)}",
                "请确认基线分支存在、分支名未被占用，且磁盘路径可写。",
            )
        return {
            "project_id": str(record["id"]),
            "session_id": str(session_id),
            "worktree_path": str(target),
            "path_length": len(str(target)),
            "branch": branch,
            "base_branch": base,
            "head_sha": self._rev_parse(target, "HEAD"),
        }

    # ---- 依赖复用（junction） -----------------------------------------

    def head_sha(self, workspace: str | os.PathLike[str]) -> str:
        """读取某个工作区当前 ``HEAD`` 提交（Fork 基于源会话真实提交点，P2-07）。

        不使用 ``swarm_sessions.head_commit_sha``：它只是上次写入时的水位，
        会话内手工提交后不会自动更新，按它 Fork 会丢失真实进度。
        """
        path = Path(workspace)
        if not path.is_dir():
            raise WorktreeError(
                "WORKTREE_MISSING",
                f"工作区目录不存在：{path}",
                "请确认源会话的 Worktree 未被手工删除；缺失时请新建会话而不是 Fork。",
                status_code=409,
            )
        sha = self._rev_parse(path, "HEAD")
        if not sha:
            raise WorktreeError(
                "WORKTREE_HEAD_UNREADABLE",
                f"无法读取工作区 HEAD：{path}",
                "请确认该目录仍是有效 Git 工作区（.git 指针完好）。",
                status_code=409,
            )
        return sha

    def link_deps(
        self,
        main_repo_path: str | os.PathLike[str],
        wt_path: str | os.PathLike[str],
    ) -> list[dict[str, str]]:
        """把主仓已存在的依赖目录以 junction 链进 Worktree（**不复制**）。

        只处理 :data:`DEP_DIR_NAMES` 中「主仓存在 && Worktree 内不存在」的目录；
        Worktree 里已有真实目录或链接时原样跳过，绝不覆盖、绝不写入目标。
        返回已建立的链接列表 ``[{name, link, target, method}]``。
        """
        main = Path(main_repo_path)
        worktree = Path(wt_path)
        if not worktree.is_dir():
            raise WorktreeError(
                "WORKTREE_NOT_FOUND",
                f"Worktree 目录不存在：{worktree}",
                "请先调用 create() 创建 Worktree，再复用主仓依赖。",
            )
        linked: list[dict[str, str]] = []
        size_before = _tree_size_no_follow(worktree)
        for name in DEP_DIR_NAMES:
            source = main / name
            try:
                if not source.is_dir() or is_reparse_point(source):
                    continue
            except OSError:
                continue
            destination = worktree / name
            if os.path.lexists(destination):  # 已存在（真实目录或链接）→ 跳过
                continue
            method = self._create_link(destination, source)
            linked.append(
                {
                    "name": name,
                    "link": str(destination),
                    "target": str(source),
                    "method": method,
                }
            )
        delta = _tree_size_no_follow(worktree) - size_before
        if delta >= MAX_LINK_DELTA_BYTES:
            # 自检：只建链接时体积几乎不变；一旦像是复制了依赖，立刻回滚并报错。
            for item in linked:
                _remove_link(Path(item["link"]))
            raise WorktreeError(
                "WORKTREE_LINK_FAILED",
                f"复用依赖后 Worktree 体积增长 {delta} 字节（≥ {MAX_LINK_DELTA_BYTES}），疑似复制",
                "link_deps 只允许 junction/symlink；请检查磁盘与权限，禁止复制 node_modules。",
            )
        return linked

    def _create_link(self, link: Path, target: Path) -> str:
        """Windows 优先 ``mklink /J``（junction，非管理员可用），失败回退 dir symlink。"""
        detail = ""
        if os.name == "nt":
            try:
                completed = subprocess.run(
                    ["cmd", "/c", "mklink", "/J", str(link), str(target)],
                    cwd=str(link.parent),
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=30,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError) as exc:  # 回退 symlink
                detail = str(exc)
            else:
                if completed.returncode == 0 and is_reparse_point(link):
                    return "junction"
                detail = (completed.stderr or completed.stdout or "").strip()
        try:
            os.symlink(target, link, target_is_directory=True)
        except (OSError, NotImplementedError) as exc:
            raise WorktreeError(
                "WORKTREE_LINK_FAILED",
                f"依赖链接创建失败：{link} → {target}（{detail or exc}）",
                "请确认当前账户可创建 junction（mklink /J 不需要管理员），"
                "或改用 NODE_PATH / VIRTUAL_ENV 只读环境变量注入依赖。",
            ) from exc
        return "symlink"

    def unlink_deps(self, wt_path: str | os.PathLike[str]) -> list[str]:
        """只剥掉 Worktree 内的 junction/symlink，**绝不进入目标删除内容**。

        对每个 reparse point 调用 ``os.rmdir``（Windows）或 ``os.unlink``（POSIX），
        真实目录一律跳过（并把它们当作可继续扫描的容器）。返回被摘除的链接路径。
        """
        return _strip_links(Path(wt_path))

    # ---- 删除 ---------------------------------------------------------

    def remove(
        self,
        project: Mapping[str, Any] | str,
        session_id: str,
        *,
        worktree_path: str | os.PathLike[str] | None = None,
        attempts: int = 3,
    ) -> dict[str, Any]:
        """``unlink_deps`` → ``git worktree remove --force`` → ``git worktree prune``。

        分支保留（会话分支由 Merge Queue 决定何时删）。git 删除与残留目录清理各
        重试 ``attempts`` 次以吸收 Windows 文件句柄延迟；任何情况下都不会递归进入
        junction 指向的主仓依赖目录。
        """
        record = self._coerce_project(project)
        repo = str(record["root_path"])
        target = (
            Path(worktree_path)
            if worktree_path is not None
            else self.short_path(str(record["id"]), session_id)
        )

        unlinked = self.unlink_deps(target)

        detail = ""
        for index in range(max(1, attempts)):
            completed = self._git(repo, ["worktree", "remove", "--force", str(target)])
            if completed.returncode == 0:
                detail = ""
                break
            detail = _detail(completed)
            if "is not a working tree" in detail or "not a working tree" in detail:
                break  # 已不在 git 记录里，交给 prune
            time.sleep(0.2 * (index + 1))

        # git 已摘记录但目录仍被句柄占住（Windows 常见）：安全清理 + 重试。
        if target.exists():
            if not self._paths.is_inside(target):
                raise WorktreeError(
                    "WORKTREE_REMOVE_FAILED",
                    f"拒绝清理数据根之外的目录：{target}（{detail}）",
                    "Worktree 必须位于 DEV_SWARM_HOME\\wt 下；请人工核对该路径。",
                )
            _rmtree_safe(target, attempts=attempts)

        prune = self._git(repo, ["worktree", "prune"], attempts=attempts)
        if prune.returncode != 0:
            raise WorktreeError(
                "WORKTREE_REMOVE_FAILED",
                f"git worktree prune 失败：{_detail(prune)}",
                "请确认仓库未被其他进程锁定后重试。",
            )

        still_registered = any(
            os.path.normcase(entry["path"]) == os.path.normcase(str(target))
            for entry in self.list_worktrees(repo)
        )
        if target.exists() or still_registered:
            raise WorktreeError(
                "WORKTREE_REMOVE_FAILED",
                f"Worktree 未彻底删除：{target}（{detail}）",
                "请关闭占用该目录的终端/编辑器/测试进程后重试。",
            )
        return {
            "project_id": str(record["id"]),
            "session_id": str(session_id),
            "worktree_path": str(target),
            "unlinked": unlinked,
            "branch_kept": True,
            "pruned": True,
        }

    def prune(self, project_root: str | os.PathLike[str]) -> dict[str, Any]:
        """``git worktree prune``：清掉目录已消失的幽灵记录（保留分支）。"""
        repo = str(project_root)
        completed = self._git(repo, ["worktree", "prune"])
        if completed.returncode != 0:
            raise WorktreeError(
                "WORKTREE_PRUNE_FAILED",
                f"git worktree prune 失败：{_detail(completed)}",
                "请确认仓库路径有效且未被锁定。",
            )
        return {"project_root": repo, "output": (completed.stdout or "").strip()}

    # ---- 查询 ---------------------------------------------------------

    def list_worktrees(self, project_root: str | os.PathLike[str]) -> list[dict[str, str]]:
        """解析 ``git worktree list --porcelain``（顺序：主工作树在最前）。"""
        repo = str(project_root)
        completed = self._git(repo, ["worktree", "list", "--porcelain"])
        if completed.returncode != 0:
            raise WorktreeError(
                "WORKTREE_LIST_FAILED",
                f"git worktree list 失败：{_detail(completed)}",
                "请确认项目根目录仍是有效的 Git 仓库。",
            )
        entries: list[dict[str, str]] = []
        current: dict[str, str] = {}
        for raw in (completed.stdout or "").splitlines():
            line = raw.rstrip()
            if not line:
                if current:
                    entries.append(current)
                    current = {}
                continue
            if line.startswith("worktree "):
                if current:
                    entries.append(current)
                current = {"path": line[len("worktree "):]}
            elif line.startswith("HEAD "):
                current["head"] = line[len("HEAD "):]
            elif line.startswith("branch "):
                current["branch"] = line[len("branch "):]
            elif line == "detached":
                current["branch"] = ""
                current["detached"] = "true"
            elif line == "bare":
                current["bare"] = "true"
            elif line.startswith("locked"):
                current["locked"] = line[len("locked"):].strip() or "true"
            elif line.startswith("prunable"):
                current["prunable"] = line[len("prunable"):].strip() or "true"
        if current:
            entries.append(current)
        return entries

    def list_orphans(self, project_root: str | os.PathLike[str]) -> list[dict[str, str]]:
        """幽灵 Worktree：目录已不存在，或不在 ``DEV_SWARM_HOME/wt`` 下。

        主工作树（第一条 / 路径等于 ``project_root``）永远不算孤儿——它是用户仓库本身。
        返回 ``[{path, branch, head, reason}]``，``reason`` 为 ``missing`` /
        ``outside_dev_swarm_home``，两者都命中时用 ``+`` 连接。
        """
        repo = Path(project_root)
        main_norm = os.path.normcase(os.path.abspath(str(repo)))
        orphans: list[dict[str, str]] = []
        for index, entry in enumerate(self.list_worktrees(repo)):
            raw_path = entry.get("path", "")
            if not raw_path:
                continue
            normalized = os.path.normcase(os.path.abspath(raw_path))
            if index == 0 or normalized == main_norm:
                continue
            reasons: list[str] = []
            if not os.path.isdir(raw_path):
                reasons.append("missing")
            try:
                inside = self._paths.is_inside(raw_path)
            except OSError:  # 非法盘符/权限等：按越界处理，不让清单查询炸掉
                inside = False
            if not inside:
                reasons.append("outside_dev_swarm_home")
            if not reasons:
                continue
            orphans.append(
                {
                    "path": raw_path,
                    "branch": entry.get("branch", ""),
                    "head": entry.get("head", ""),
                    "reason": "+".join(reasons),
                }
            )
        return orphans

    # ---- 内部辅助 -----------------------------------------------------

    def _coerce_project(self, project: Mapping[str, Any] | str) -> Mapping[str, Any]:
        if isinstance(project, Mapping):
            if not project.get("id") or not project.get("root_path"):
                raise WorktreeError(
                    "WORKTREE_PROJECT_INVALID",
                    f"项目记录缺少 id/root_path：{dict(project)}",
                    "请传入 ProjectManager.add_project() 返回的项目记录。",
                )
            return project
        if self._project_manager is None:
            raise WorktreeError(
                "WORKTREE_PROJECT_INVALID",
                f"收到项目 ID {project!r}，但没有注入 project_manager 无法解析",
                "构造 WorktreeManager(paths, project_manager) 或直接传项目 dict。",
            )
        record = self._project_manager.require_project(str(project))
        return record

    def _require_git_repo(self, record: Mapping[str, Any]) -> str:
        root = str(record.get("root_path") or "")
        if not root or not os.path.isdir(root):
            raise WorktreeError(
                "WORKTREE_REPO_NOT_FOUND",
                f"项目根目录不存在：{root}",
                "该文件夹可能被移动/删除；请恢复路径或在项目列表重新添加。",
            )
        if str(record.get("vcs_type") or "").lower() == "plain":
            raise WorktreeError(
                "WORKTREE_UNSUPPORTED",
                f"plain 目录不支持 git worktree：{root}",
                "该项目不是 Git 仓库；请改用 direct_workspace 只读/独占写模式，"
                "或把项目迁移为 Git 仓库后再启用会话隔离 Worktree。",
            )
        marker = Path(root) / ".git"
        if not (marker.is_dir() or marker.is_file()):
            raise WorktreeError(
                "WORKTREE_UNSUPPORTED",
                f"未找到 .git，无法创建 worktree：{root}",
                "会话隔离 Worktree 需要 Git 仓库；请确认项目根目录就是仓库根（而不是子目录）。",
            )
        return root

    def _assert_branch_name(self, repo: str, branch: str) -> None:
        completed = self._git(repo, ["check-ref-format", "--branch", branch])
        if completed.returncode != 0:
            raise WorktreeError(
                "WORKTREE_BRANCH_INVALID",
                f"分支名不合法：{branch!r}",
                "分支名不能包含空格、..、~、^、: 等字符；请用 swarm/<sess_8hex> 形式。",
            )

    def _current_branch(self, repo: str) -> str:
        completed = self._git(repo, ["symbolic-ref", "--short", "HEAD"])
        branch = (completed.stdout or "").strip() if completed.returncode == 0 else ""
        if not branch:
            raise WorktreeError(
                "WORKTREE_BASE_INVALID",
                "无法确定基线分支（detached HEAD 或空仓库）",
                "请显式传入 base_branch，或先让仓库处于有 commit 的分支上。",
            )
        return branch

    def _rev_parse(self, cwd: Path | str, ref: str) -> str:
        completed = self._git(str(cwd), ["rev-parse", ref], timeout=30)
        return (completed.stdout or "").strip() if completed.returncode == 0 else ""

    def _git(
        self,
        cwd: str,
        args: list[str],
        *,
        timeout: float = _GIT_TIMEOUT_SECONDS,
        attempts: int = 1,
    ) -> subprocess.CompletedProcess[str]:
        """统一 git 调用：``--no-optional-locks`` + ``core.longpaths`` + 可选重试。"""
        command = ["git", *_GIT_BASE_ARGS, *args]
        env = dict(os.environ)
        env["GIT_OPTIONAL_LOCKS"] = "0"
        env["GIT_TERMINAL_PROMPT"] = "0"
        completed: Optional[subprocess.CompletedProcess[str]] = None
        last_error: Optional[BaseException] = None
        for index in range(max(1, attempts)):
            try:
                completed = subprocess.run(
                    command,
                    cwd=cwd,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=timeout,
                    check=False,
                    env=env,
                )
            except subprocess.TimeoutExpired as exc:
                last_error = exc
                completed = None
                time.sleep(0.2 * (index + 1))
                continue
            except OSError as exc:
                last_error = exc
                completed = None
                time.sleep(0.2 * (index + 1))
                continue
            if completed.returncode == 0 or index + 1 >= max(1, attempts):
                return completed
            time.sleep(0.2 * (index + 1))
        if completed is not None:
            return completed
        raise WorktreeError(
            "WORKTREE_GIT_FAILED",
            f"git 调用失败：{' '.join(command)}（{last_error}）",
            "请确认 git 已安装并在 PATH 中。",
        )


def _detail(completed: subprocess.CompletedProcess[str]) -> str:
    text = (completed.stderr or "").strip() or (completed.stdout or "").strip()
    return text.replace("\n", " | ")[:800]
