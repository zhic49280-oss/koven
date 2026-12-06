"""会话 diff 查询与审阅接受/拒绝（真实 git，core 层）。

对应路由（API 层只做 HTTP 映射）：

- ``GET  /api/v1/sessions/{id}/diff``   会话 workspace 的工作区改动（含未跟踪文件）
- ``POST /api/v1/sessions/{id}/review`` ``accept`` = 保留改动（只读确认）；``reject`` =
  ``git checkout -- <path>`` 回退单个文件

设计约束：

1. **工作区根**只认 ``session.worktree_path``（harness 也用它作 sandbox 根），为空时回落到
   ``workspace_path``；两者都没有 → 返回空结果 + ``reason``，不抛 500。
2. **非 Git**：``git rev-parse --is-inside-work-tree`` 失败即返回 ``is_git=False`` 的空结果，
   不是错误；审阅（reject）才需要 Git，非 Git 返回 409 ``WORKSPACE_NOT_GIT``。
3. **路径安全**：审阅路径先过 :class:`koven.core.path_guard.PathGuard`（``../``、
   其他盘符、指向外部的 junction/symlink 全部拦下），再拒绝目录与 ``.git/**``。
4. **pathspec 注入**：``git checkout`` 用 ``GIT_LITERAL_PATHSPECS=1``，``:(glob)`` 之类别名
   不会被当成路径魔法。
5. **稳定错误码**：git 超时 → 504 ``DIFF_TIMEOUT`` / ``REVIEW_TIMEOUT``；git 不可用 →
   500 ``DIFF_GIT_FAILED``；checkout 失败 → 409 ``REVIEW_CHECKOUT_FAILED``；
   未跟踪文件没有基线 → 409 ``REVIEW_UNTRACKED_NO_BASELINE``（不会偷偷删文件）。

分层：``core`` 同步实现，API 用 ``asyncio.to_thread`` 调用；本模块出现 subprocess 是允许的
（``api/`` 才是禁区）。
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Any, Optional

from koven.core.guard_errors import GuardBlocked
from koven.core.path_guard import PathGuard
from koven.core.session_manager import SessionManager

__all__ = [
    "DiffError",
    "SessionDiff",
    "parse_unified_diff",
]

#: git 基础设施参数：并发安全 + Windows 长路径 + 不转义非 ASCII 路径。
_GIT_BASE_ARGS: tuple[str, ...] = (
    "--no-optional-locks",
    "-c",
    "core.longpaths=true",
    "-c",
    "core.quotePath=false",
)

#: 单次 git 读操作超时（diff / ls-files / status）。
_GIT_READ_TIMEOUT = 60.0
#: 单次 checkout 超时。
_GIT_WRITE_TIMEOUT = 60.0

#: 未跟踪文件逐个 ``git diff --no-index``，上限防止 10k 个新文件把接口拖死。
_MAX_UNTRACKED = 100
#: 单次返回文件数上限。
_MAX_FILES = 400

_HUNK_RE = re.compile(
    r"^@@ -(?P<old_start>\d+)(?:,(?P<old_count>\d+))? "
    r"\+(?P<new_start>\d+)(?:,(?P<new_count>\d+))? @@(?P<section>.*)$"
)


class DiffError(RuntimeError):
    """带结构化错误码的 diff / review 异常（API 层映射 HTTP 状态）。"""

    def __init__(
        self,
        code: str,
        message: str,
        hint: str = "",
        *,
        status_code: int = 400,
        detail: Optional[dict[str, Any]] = None,
    ) -> None:
        super().__init__(message)
        self.code = str(code)
        self.message = str(message)
        self.hint = str(hint)
        self.status_code = int(status_code)
        self.detail = detail

    def to_detail(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
            "hint": self.hint,
        }
        if self.detail:
            payload.update(self.detail)
        return payload

    def __str__(self) -> str:  # pragma: no cover - 日志辅助
        return f"[{self.code}] {self.message}"


# ---------------------------------------------------------------------------
# git 调用
# ---------------------------------------------------------------------------


def _git_env(*, literal_pathspecs: bool = False) -> dict[str, str]:
    env = dict(os.environ)
    env["GIT_OPTIONAL_LOCKS"] = "0"
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_EDITOR"] = ":"
    env["GIT_SEQUENCE_EDITOR"] = ":"
    if literal_pathspecs:
        env["GIT_LITERAL_PATHSPECS"] = "1"
    return env


def _run_git(
    root: Path,
    args: list[str],
    *,
    timeout: float,
    literal_pathspecs: bool = False,
    error_code: str = "DIFF_GIT_FAILED",
) -> subprocess.CompletedProcess[str]:
    """统一 git 调用；进程起不来 / 超时都转成 :class:`DiffError`。"""

    command = ["git", *_GIT_BASE_ARGS, *args]
    try:
        return subprocess.run(
            command,
            cwd=str(root),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
            env=_git_env(literal_pathspecs=literal_pathspecs),
        )
    except subprocess.TimeoutExpired as exc:
        raise DiffError(
            error_code.replace("GIT_FAILED", "TIMEOUT"),
            f"git 超过 {timeout:.0f}s 未返回：{' '.join(command)}",
            "仓库过大或磁盘锁死；稍后重试或缩小改动范围。",
            status_code=504,
        ) from exc
    except (OSError, subprocess.SubprocessError) as exc:
        raise DiffError(
            error_code,
            f"git 调用失败：{' '.join(command)}（{exc}）",
            "请确认 git 已安装并在 PATH 中。",
            status_code=500,
        ) from exc


def _is_git_repo(root: Path) -> bool:
    """root 本身必须是 Git 工作树的**顶层**（父目录是仓库不算）。

    会话工作区可能是仓库子目录之外/之内的普通文件夹；``rev-parse --is-inside-work-tree``
    会把「位于某个仓库子目录里的普通文件夹」误判成 Git，这里用 ``--show-toplevel`` 比对。
    """

    completed = _run_git(root, ["rev-parse", "--show-toplevel"], timeout=_GIT_READ_TIMEOUT)
    top = (completed.stdout or "").strip()
    if completed.returncode != 0 or not top:
        return False
    try:
        return os.path.normcase(os.path.realpath(top)) == os.path.normcase(
            os.path.realpath(root)
        )
    except OSError:  # pragma: no cover - 极端路径
        return False


def _has_head(root: Path) -> bool:
    completed = _run_git(
        root, ["rev-parse", "--verify", "--quiet", "HEAD"], timeout=_GIT_READ_TIMEOUT
    )
    return completed.returncode == 0


# ---------------------------------------------------------------------------
# unified diff 解析
# ---------------------------------------------------------------------------


def _clean_path(raw: str) -> str:
    """把 diff 头里的 ``b/foo`` / 引号路径还原成仓库相对路径。"""

    text = (raw or "").strip()
    if text == "/dev/null":
        return ""
    if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
        text = text[1:-1]
    if text.startswith(("a/", "b/")):
        text = text[2:]
    return text


def _new_file() -> dict[str, Any]:
    return {
        "path": "",
        "status": "modified",
        "additions": 0,
        "deletions": 0,
        "hunks": [],
        "_old_path": "",
        "_binary": False,
    }


def parse_unified_diff(text: str) -> list[dict[str, Any]]:
    """解析 ``git diff`` 输出；返回按出现顺序的文件列表（同路径合并 hunk）。

    单行契约：``{path,status,additions,deletions,hunks:[{header,lines:[{kind,old,new,text}]}]}``。
    行号语义：context 两侧都有；add 只填 ``new``（``old=0``）；delete 只填 ``old``
    （``new=0``）。前端按 0 判断「该侧不存在」。
    """

    files: list[dict[str, Any]] = []
    by_path: dict[str, dict[str, Any]] = {}
    current: Optional[dict[str, Any]] = None
    hunk: Optional[dict[str, Any]] = None
    old_no = 0
    new_no = 0
    in_hunk = False

    def _close_hunk() -> None:
        nonlocal hunk, in_hunk
        if current is not None and hunk is not None:
            current["hunks"].append(hunk)
        hunk = None
        in_hunk = False

    def _close_file() -> None:
        nonlocal current
        _close_hunk()
        if current is None:
            return
        if not current["path"]:
            current = None
            return
        existing = by_path.get(current["path"])
        if existing is None:
            by_path[current["path"]] = current
            files.append(current)
        else:
            existing["hunks"].extend(current["hunks"])
            existing["additions"] += current["additions"]
            existing["deletions"] += current["deletions"]
            if current["status"] != "modified":
                existing["status"] = current["status"]
            existing["_binary"] = existing["_binary"] or current["_binary"]
        current = None

    for raw in text.splitlines():
        if raw.startswith("diff --git "):
            _close_file()
            current = _new_file()
            # 二进制文件的 diff 没有 ---/+++ 行，路径只能从头部取。
            match_pair = re.match(r"^diff --git (a/.+?) (b/.+)$", raw)
            if match_pair:
                current["_old_path"] = _clean_path(match_pair.group(1))
                current["path"] = _clean_path(match_pair.group(2))
            continue

        if current is None:
            continue

        if raw.startswith("new file mode"):
            current["status"] = "added"
            continue
        if raw.startswith("deleted file mode"):
            current["status"] = "deleted"
            continue
        if raw.startswith("rename from "):
            current["_old_path"] = raw[len("rename from ") :].strip()
            current["status"] = "renamed"
            continue
        if raw.startswith("rename to "):
            current["path"] = raw[len("rename to ") :].strip()
            current["status"] = "renamed"
            continue
        if raw.startswith(("Binary files ", "GIT binary patch")):
            current["_binary"] = True
            continue

        if not in_hunk:
            if raw.startswith("--- "):
                old_path = _clean_path(raw[4:])
                if old_path:
                    current["_old_path"] = old_path
                continue
            if raw.startswith("+++ "):
                new_path = _clean_path(raw[4:])
                if new_path:
                    current["path"] = new_path
                elif current["_old_path"]:
                    current["path"] = current["_old_path"]
                continue

        match = _HUNK_RE.match(raw)
        if match:
            _close_hunk()
            old_no = int(match.group("old_start"))
            new_no = int(match.group("new_start"))
            hunk = {
                "header": raw.rstrip(),
                "lines": [],
            }
            in_hunk = True
            continue

        if not in_hunk or hunk is None:
            continue

        marker = raw[:1]
        payload = raw[1:]
        if raw == "":
            # 空行在 unified diff 里等价于内容为空的行；按上下文行处理。
            marker, payload = " ", ""
        if marker == " ":
            line = {"kind": "context", "old": old_no, "new": new_no, "text": payload}
            old_no += 1
            new_no += 1
        elif marker == "+":
            # add 没有旧文件对应行 → old=0；new 是该行在新文件里的行号。
            line = {"kind": "add", "old": 0, "new": new_no, "text": payload}
            new_no += 1
            current["additions"] += 1
        elif marker == "-":
            # delete 没有新文件对应行 → new=0；old 是该行在旧文件里的行号。
            line = {"kind": "delete", "old": old_no, "new": 0, "text": payload}
            old_no += 1
            current["deletions"] += 1
        elif raw.startswith("\\ "):
            # "No newline at end of file" 不是内容行。
            continue
        else:
            continue
        hunk["lines"].append(line)

    _close_file()

    cleaned: list[dict[str, Any]] = []
    for item in files:
        cleaned.append(
            {
                "path": item["path"],
                "status": item["status"],
                "additions": item["additions"],
                "deletions": item["deletions"],
                "hunks": item["hunks"],
                "binary": item["_binary"],
            }
        )
    return cleaned


# ---------------------------------------------------------------------------
# 服务门面
# ---------------------------------------------------------------------------


class SessionDiff:
    """会话工作区 diff / 审阅门面（同步方法，API 层负责线程隔离）。"""

    def __init__(self, manager: SessionManager) -> None:
        self._manager = manager

    # ---- 会话 → 工作区 -------------------------------------------------

    def _workspace(self, session_id: str) -> tuple[Path, dict[str, Any]]:
        session = self._manager.get_session(session_id)  # 不存在 → SessionError 404
        raw = str(session.get("worktree_path") or "").strip()
        if not raw:
            raw = str(session.get("workspace_path") or "").strip()
        return Path(raw), session

    # ---- 查询 ---------------------------------------------------------

    def diff(self, session_id: str, *, include_untracked: bool = True) -> dict[str, Any]:
        root, _session = self._workspace(session_id)
        payload: dict[str, Any] = {
            "session_id": session_id,
            "workspace": str(root) if str(root) not in ("", ".") else "",
            "is_git": False,
            "reason": "",
            "truncated": False,
            "files": [],
        }
        if str(root) in ("", ".") or not root.is_dir():
            payload["reason"] = "NO_WORKSPACE"
            return payload
        if not _is_git_repo(root):
            payload["reason"] = "NOT_A_GIT_REPO"
            return payload

        payload["is_git"] = True
        files = self._collect_tracked(root)
        if include_untracked:
            untracked, untracked_truncated = self._collect_untracked(root)
            files.extend(untracked)
            payload["truncated"] = untracked_truncated
        if len(files) > _MAX_FILES:
            payload["truncated"] = True
            files = files[:_MAX_FILES]
        files.sort(key=lambda item: item["path"])
        payload["files"] = files
        return payload

    def _collect_tracked(self, root: Path) -> list[dict[str, Any]]:
        """已跟踪文件的改动：有 HEAD 用 ``git diff HEAD``（含已暂存），无 HEAD 用暂存区。"""

        base = ["diff", "--no-ext-diff", "--unified=3", "--no-color"]
        texts: list[str] = []
        if _has_head(root):
            completed = _run_git(root, [*base, "HEAD", "--"], timeout=_GIT_READ_TIMEOUT)
            if completed.returncode != 0:
                raise DiffError(
                    "DIFF_GIT_FAILED",
                    f"git diff 失败：{(completed.stderr or '').strip()[:400]}",
                    "请检查仓库是否损坏（git fsck）。",
                    status_code=500,
                )
            texts.append(completed.stdout or "")
        else:
            # unborn HEAD：暂存区（index vs 空树）+ 工作区（index vs 磁盘）各来一份。
            for extra in (["--cached", "--"], ["--"]):
                completed = _run_git(
                    root, [*base, *extra], timeout=_GIT_READ_TIMEOUT
                )
                if completed.returncode != 0:
                    raise DiffError(
                        "DIFF_GIT_FAILED",
                        f"git diff 失败：{(completed.stderr or '').strip()[:400]}",
                        "请检查仓库是否损坏（git fsck）。",
                        status_code=500,
                    )
                if completed.stdout:
                    texts.append(completed.stdout)

        files: list[dict[str, Any]] = []
        seen: dict[str, dict[str, Any]] = {}
        for text in texts:
            for item in parse_unified_diff(text):
                existing = seen.get(item["path"])
                if existing is None:
                    seen[item["path"]] = item
                    files.append(item)
                else:
                    existing["hunks"].extend(item["hunks"])
                    existing["additions"] += item["additions"]
                    existing["deletions"] += item["deletions"]
                    if item["status"] != "modified":
                        existing["status"] = item["status"]
                    existing["binary"] = existing["binary"] or item["binary"]
        return files

    def _untracked_paths(self, root: Path) -> list[str]:
        completed = _run_git(
            root,
            ["ls-files", "--others", "--exclude-standard", "-z"],
            timeout=_GIT_READ_TIMEOUT,
        )
        if completed.returncode != 0:
            return []
        return [item for item in (completed.stdout or "").split("\0") if item]

    def _collect_untracked(self, root: Path) -> tuple[list[dict[str, Any]], bool]:
        all_paths = self._untracked_paths(root)
        paths = all_paths[:_MAX_UNTRACKED]
        truncated = len(all_paths) > _MAX_UNTRACKED
        files: list[dict[str, Any]] = []
        for rel in paths:
            item: dict[str, Any] = {
                "path": rel,
                "status": "untracked",
                "additions": 0,
                "deletions": 0,
                "hunks": [],
                "binary": False,
            }
            completed = _run_git(
                root,
                [
                    "diff",
                    "--no-index",
                    "--no-ext-diff",
                    "--unified=3",
                    "--no-color",
                    "--",
                    "/dev/null",
                    rel,
                ],
                timeout=_GIT_READ_TIMEOUT,
            )
            # --no-index 有差异时返回 1；>1 才是真实失败。
            if completed.returncode in (0, 1) and completed.stdout:
                parsed = parse_unified_diff(completed.stdout)
                if parsed:
                    item.update({k: parsed[0][k] for k in ("additions", "deletions", "hunks", "binary")})
                    item["status"] = "untracked"
            files.append(item)
        return files, truncated

    # ---- 审阅 ---------------------------------------------------------

    def review(self, session_id: str, *, path: str, decision: str) -> dict[str, Any]:
        root, session = self._workspace(session_id)
        mode = str(session.get("workspace_mode") or "")
        if str(root) in ("", ".") or not root.is_dir():
            raise DiffError(
                "WORKSPACE_NOT_FOUND",
                "会话没有可用的工作区目录",
                "请重新创建会话或指定 workspace_path。",
                status_code=404,
            )
        if decision not in ("accept", "reject"):
            raise DiffError(
                "REVIEW_DECISION_INVALID",
                f"未知审阅决定：{decision}",
                "只接受 accept / reject。",
                status_code=422,
            )

        is_git = _is_git_repo(root)
        if decision == "reject":
            # reject 会写盘，才需要 Git / 写权限前置条件。
            if mode == "readonly_head":
                raise DiffError(
                    "SESSION_READONLY",
                    "只读会话不允许审阅回退文件",
                    "readonly_head 会话共享项目主工作树，reject 会改到别人的未提交改动。",
                    status_code=409,
                )
            if not is_git:
                raise DiffError(
                    "WORKSPACE_NOT_GIT",
                    "当前工作区不是 Git 仓库，无法回退",
                    "非 Git 项目请手动修改；accept 依然可用（它不写盘）。",
                    status_code=409,
                )

        try:
            resolved, rel = PathGuard(root).resolve(path)
        except GuardBlocked as exc:
            raise DiffError(
                exc.code if exc.code in ("PATH_ESCAPE", "INVALID_ARGUMENT") else "PATH_ESCAPE",
                exc.message,
                exc.hint or "只允许操作会话工作区内的文件。",
                status_code=400,
            ) from exc

        if rel in (".", ""):
            raise DiffError(
                "PATH_NOT_FILE",
                "路径指向工作区根目录，不是文件",
                "请传具体文件路径。",
                status_code=400,
            )
        if rel == ".git" or rel.startswith(".git/"):
            raise DiffError(
                "PATH_FORBIDDEN",
                "不允许操作 .git 内部路径",
                "只审阅工作区里的源文件。",
                status_code=400,
            )
        if resolved.is_dir():
            raise DiffError(
                "PATH_IS_DIRECTORY",
                f"路径是目录，不是文件：{rel}",
                "请传具体文件路径。",
                status_code=400,
            )

        tracked = self._is_tracked(root, rel) if is_git else False
        result: dict[str, Any] = {
            "session_id": session_id,
            "path": rel,
            "decision": decision,
            "tracked": tracked,
            "changed": bool(self._status_paths(root, rel)) if is_git else False,
            "reverted": False,
            "changed_after": False,
            "detail": "",
        }

        if decision == "accept":
            # accept = 保留当前工作区改动，不做任何写操作（非 Git 会话同样可用）。
            result["detail"] = "已保留当前工作区改动（未写盘）。"
            return result

        if not tracked:
            raise DiffError(
                "REVIEW_UNTRACKED_NO_BASELINE",
                f"未跟踪文件没有 Git 基线，无法回退：{rel}",
                "reject 不会删除文件；如需丢弃请先 git add 再回退，或手动删除。",
                status_code=409,
            )

        completed = _run_git(
            root,
            ["checkout", "--", rel],
            timeout=_GIT_WRITE_TIMEOUT,
            literal_pathspecs=True,
            error_code="REVIEW_GIT_FAILED",
        )
        if completed.returncode != 0:
            raise DiffError(
                "REVIEW_CHECKOUT_FAILED",
                f"git checkout 失败：{(completed.stderr or '').strip()[:400] or rel}",
                "文件可能被其他进程占用，或路径不在索引中。",
                status_code=409,
            )

        result["reverted"] = True
        result["changed_after"] = bool(self._status_paths(root, rel))
        result["detail"] = "已用 git checkout -- 回退该文件到索引/HEAD 版本。"
        return result

    def _status_paths(self, root: Path, rel: str) -> list[str]:
        completed = _run_git(
            root,
            ["status", "--porcelain", "-z", "--untracked-files=all", "--", rel],
            timeout=_GIT_READ_TIMEOUT,
            literal_pathspecs=True,
        )
        if completed.returncode != 0:
            return []
        return [entry for entry in (completed.stdout or "").split("\0") if entry.strip()]

    def _is_tracked(self, root: Path, rel: str) -> bool:
        completed = _run_git(
            root,
            ["ls-files", "--error-unmatch", "--", rel],
            timeout=_GIT_READ_TIMEOUT,
            literal_pathspecs=True,
        )
        return completed.returncode == 0
