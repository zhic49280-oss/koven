"""05 P3-07：角色最小权限工具沙箱（``ToolSandbox`` 四道硬防线）。

本模块是 ``runtime.interfaces.ToolExecutor`` 的生产实现：``LocalWorkerLoop`` 只
把模型发来的 :class:`ToolInvocation` 交给它，由它**在调用工具之前**完成权限判定，
再把放行的调用转交给真正的工具实现（``tools.builtin_tools`` 等经
``ComposedExecutor`` 装配的模块）。所有拦截都返回结构化
``ToolExecutionResult(ok=False, error_code=...)`` 并落 ``tool_execution_logs``，
绝不靠 System Prompt 嘱咐模型。

四道防线：

1. **角色工具白名单硬裁切**（:meth:`tool_definitions`）：``architect`` /
   ``researcher`` / ``security``（:data:`roles.profiles.WRITE_FORBIDDEN_ROLES`）
   的 schema 里**物理不存在**写/删/执行类工具，不是调用时才报错；
   ``RoleProfile.tool_overrides[name] = False`` 可再关掉单个工具（``True`` 也
   无法给红线角色开回写工具）。另外按 :data:`roles.registry.TOOLSET_TOOL_NAMES`
   二次裁切能力组工具：``browser_*`` 只下发给声明了 ``browser`` 能力组的角色
   （frontend / verifier），``web_extract`` 归 ``web`` 能力组（历史
   ``web_fetch`` 入参经 ``web_`` 前缀兜底，同样不给只读角色）；
   即使 MCP 工具声明是 ``roles=()``（全员可见），architect 也不能直达浏览器。
2. **Canonical Path Containment**：所有带 ``path`` 的工具先把路径 ``resolve``，
   再要求同时满足 ``is_relative_to(workspace_root)`` 与 ``os.path.realpath``
   双重包含——``../``、Windows 盘符切换、Junction/Symlink 逃逸一律
   ``PATH_ESCAPE``，且不调用底层工具。
3. **ownership + Write-Before-Fresh-Read**：写/删类工具目标必须命中本卡
   ``ownership`` glob（空 ownership 一律拒绝，``NOT_OWNED``）；目标已存在时
   必须存在 ``fresh`` 的 ``context_anchors`` 行（无锚点 ``WRITE_UNREAD_FILE``，
   锚点过期 ``WRITE_STALE_ANCHOR``），锚点哈希与磁盘不一致时也会就地标 stale。
4. **危险命令 + 后置重扫**：``run_command`` 先过
   :func:`core.guards.is_destructive_command`（``DESTRUCTIVE_COMMAND``）；成功后
   立即对比工作区 ``(mtime_ns, size)`` 快照，变更文件刷新/失效锚点并推送
   ``context.stale.detected``；``architect`` 另受直读上限 3 约束
   （``READ_CAP_EXCEEDED``，本地兜底 + ``orchestrator.pre_tool_call`` 权威判定）。

边界：本模块只**包扎**，不修改 ``tools/base.py`` 与任何工具实现；DB 只调用
``core/db.py`` 已有的 ``upsert_context_anchor`` / ``list_anchors`` /
``log_tool_execution``。事件总线由构造参数注入，缺失时跳过事件但锚点照常更新。
"""

from __future__ import annotations

import hashlib
import inspect
import json
import os
import time
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from dev_swarm.core.db import tool_call_from_log
from dev_swarm.core.guards import is_destructive_command
from dev_swarm.roles.profiles import (
    WRITE_FORBIDDEN_ROLES,
    WRITE_TOOL_NAMES,
    RoleProfile,
    default_profile,
)
from dev_swarm.roles.registry import role_toolsets, tool_allowed_by_toolsets
from dev_swarm.runtime.interfaces import ToolExecutionResult, ToolInvocation
from dev_swarm.schemas import WsEventType
from dev_swarm.tools.base import TOOL_ACTIVITY, ToolContext, ToolError

__all__ = [
    "ANCHOR_TYPE",
    "ARCHITECT_READ_CAP",
    "EXEC_TOOLS",
    "READONLY_EXEC_ROLES",
    "is_readonly_command",
    "PATH_ARG_TOOLS",
    "READ_TOOLS",
    "ToolSandbox",
    "WRITE_PATH_TOOLS",
]

#: ``context_anchors.anchor_type``（与 ``session_fork`` / 现有测试一致）。
ANCHOR_TYPE = "file"

#: ``architect`` 单次运行内的直读上限（05 P3-07 固定 <= 3）。
ARCHITECT_READ_CAP = 3

#: 带 ``path`` 参数、必须做路径围禁的工具（``search_code`` 的 path 可缺省）。
PATH_ARG_TOOLS: frozenset[str] = frozenset(
    {"read_file", "list_dir", "search_code", "write_file", "edit_file", "delete_file"}
)

#: 会改盘的写类工具：需要 ownership + Write-Before-Fresh-Read。
WRITE_PATH_TOOLS: frozenset[str] = frozenset({"write_file", "edit_file", "delete_file"})

#: 只读工具：``architect`` 直读上限按这些名字计数。
READ_TOOLS: frozenset[str] = frozenset({"read_file", "list_dir", "search_code", "git_inspect"})

#: 执行类工具。
EXEC_TOOLS: frozenset[str] = frozenset({"run_command"})

#: 只读角色：整表禁用写/执行工具，但允许跑「只读白名单」命令来取证（B-D11）。
READONLY_EXEC_ROLES: frozenset[str] = frozenset({"researcher"})

#: 只读命令白名单：第一个 token（取 basename）必须在这里。
READONLY_COMMAND_HEADS: frozenset[str] = frozenset(
    {"rg", "grep", "ls", "dir", "cat", "type", "head", "tail", "wc", "find", "tree", "pwd", "echo"}
)

#: ``git`` 只放行只读子命令。
READONLY_GIT_SUBCOMMANDS: frozenset[str] = frozenset(
    {"status", "log", "diff", "show", "rev-parse", "ls-files", "blame", "shortlog", "describe", "cat-file", "grep"}
)

#: 命令里出现这些片段一律拒绝（重定向、命令替换、管道到写操作等都留不住）。
READONLY_COMMAND_FORBIDDEN_FRAGMENTS: tuple[str, ...] = (">", "$(", "`", "&&", "||", ";")


def is_readonly_command(command: str) -> tuple[bool, str]:
    """判断一条命令是否属于只读白名单。返回 ``(ok, 原因)``。

    只做保守的静态判断：只要含重定向 / 命令替换 / 串联符，就当作不可判定并拒绝，
    宁可让只读角色换一条更简单的命令，也不放它绕过写保护。
    """

    text = (command or "").strip()
    if not text:
        return False, "空命令"
    for fragment in READONLY_COMMAND_FORBIDDEN_FRAGMENTS:
        if fragment in text:
            return False, f"包含 {fragment!r}，只读角色不接受组合命令"
    tokens = text.split()
    head = tokens[0].replace("\\", "/").rsplit("/", 1)[-1].lower()
    if head.endswith(".exe"):
        head = head[: -len(".exe")]
    if head == "git":
        sub = tokens[1].lower() if len(tokens) > 1 else ""
        if sub not in READONLY_GIT_SUBCOMMANDS:
            return False, f"git {sub or '（无子命令）'} 不在只读子命令白名单"
        return True, "git 只读子命令"
    if head in READONLY_COMMAND_HEADS:
        return True, f"{head} 属只读命令"
    return False, f"{head} 不在只读命令白名单"


#: 写/执行工具名前缀：兜底识别 ``ToolSpec.write`` 未标注的别名。
_WRITE_NAME_PREFIXES = (
    "write_",
    "edit_",
    "delete_",
    "remove_",
    "create_file",
    "apply_",
    "run_",
    "exec_",
)

#: 后置重扫跳过的目录（与 ``builtin_tools.IGNORED_DIRS`` 语义一致，另加构建产物）。
_SNAPSHOT_SKIP_DIRS: frozenset[str] = frozenset(
    {".git", "node_modules", ".venv", "__pycache__", ".tmp", "dist", "build"}
)

#: 单次重扫的文件数上限，避免在巨型工作区里把工具调用拖死。
_SNAPSHOT_MAX_FILES = 5_000

_HASH_CHUNK = 1 << 20


def _is_write_exec_name(name: str) -> bool:
    lowered = str(name or "").strip().lower()
    if not lowered:
        return False
    return lowered in WRITE_TOOL_NAMES or lowered.startswith(_WRITE_NAME_PREFIXES)


def _role_value(role_profile: RoleProfile | str) -> str:
    role = getattr(role_profile, "role", role_profile)
    return str(getattr(role, "value", role) or "").strip().lower()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(_HASH_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _glob_match(path: str, pattern: str) -> bool:
    """段感知 glob 匹配，支持 ``**`` 跨目录（``PurePath.match`` 在 3.11 不支持）。

    ``backend/**`` 命中 ``backend/app.py`` 与 ``backend/x/y.py``；
    ``**/*.py`` 命中任意层级的 ``.py``。单个 ``*`` 不跨 ``/``。
    """

    path_parts = [part for part in str(path or "").replace("\\", "/").split("/") if part]
    pat_parts = [part for part in str(pattern or "").replace("\\", "/").split("/") if part]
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
        import fnmatch

        if not fnmatch.fnmatchcase(path_parts[i], segment):
            return False
        return match(i + 1, j + 1)

    return match(0, 0)


class _Blocked(Exception):
    """内部信号：带 code/hint 的拦截（不用于底层工具错误）。"""

    def __init__(self, code: str, message: str, hint: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint


class ToolSandbox:
    """角色最小权限工具执行器（实现 ``runtime.interfaces.ToolExecutor``）。"""

    def __init__(
        self,
        executor: Any,
        db: Any,
        *,
        workspace_root: str | os.PathLike[str],
        role_profile: RoleProfile | str,
        ownership: Sequence[str] = (),
        session_id: str,
        workspace_key: str = "session",
        orchestrator: Any = None,
        event_bus: Any = None,
        run_id: str = "",
        card_id: str = "",
        subagent_id: str = "",
        evidence_sink: Any = None,
        cancel_token: Any = None,
        extras: Mapping[str, Any] | None = None,
    ) -> None:
        if not str(session_id or "").strip():
            raise ValueError("ToolSandbox.session_id 不能为空")
        self._executor = executor
        self._db = db
        self._root = Path(str(workspace_root)).resolve(strict=False)
        self._real_root = Path(os.path.realpath(self._root))
        profile = (
            default_profile(role_profile)
            if isinstance(role_profile, str)
            else role_profile
        )
        self._profile: RoleProfile = profile
        self._role = _role_value(profile)
        # 该角色实际生效的能力组（红线角色已在这里被剥掉 terminal / browser）。
        # 工具 spec 的 roles=() 只表示「工具层不限制」，最终下发给哪些模型工具
        # 仍由这里的能力组二次裁切，避免 MCP browser_* 绕过 architect 只读红线。
        self._granted_toolsets = role_toolsets(self._role)
        self._ownership = tuple(
            str(glob).strip() for glob in (ownership or ()) if str(glob or "").strip()
        )
        self._session_id = str(session_id)
        self._workspace_key = str(workspace_key or "session").strip() or "session"
        self._orchestrator = orchestrator
        self._event_bus = event_bus
        self._run_id = str(run_id or "")
        self._card_id = str(card_id or "")
        self._subagent_id = str(subagent_id or "")
        self._evidence_sink = evidence_sink
        self._cancel_token = cancel_token
        self._extras = dict(extras or {})
        self._architect_reads: list[str] = []
        self._project_id_cache: str | None = None
        self._specs = tuple(getattr(executor, "specs", ()) or ())
        self._allowed_names = self._build_allowed_names()

    # ------------------------------------------------------------------
    # 防线 1：角色工具白名单硬裁切
    # ------------------------------------------------------------------
    def _tool_rows(self) -> list[tuple[str, bool, tuple[str, ...]]]:
        """``(name, write, roles)`` 三元组；executor 只有 schema 时按名字兜底。"""

        if self._specs:
            return [
                (str(spec.name), bool(getattr(spec, "write", False)), tuple(getattr(spec, "roles", ()) or ()))
                for spec in self._specs
            ]
        rows: list[tuple[str, bool, tuple[str, ...]]] = []
        for definition in self._executor.tool_definitions():
            name = str(dict(definition).get("name") or "")
            if name:
                rows.append((name, _is_write_exec_name(name), ()))
        return rows

    def _build_allowed_names(self) -> tuple[str, ...]:
        forbidden_role = self._role in WRITE_FORBIDDEN_ROLES
        overrides = dict(getattr(self._profile, "tool_overrides", {}) or {})
        allowed: list[str] = []
        allow_readonly_exec = self._role in READONLY_EXEC_ROLES
        for name, write, roles in self._tool_rows():
            if forbidden_role and (write or _is_write_exec_name(name)):
                # 物理裁切：不是调用期拒绝，而是 schema 里根本没有。
                # 例外：只读角色保留 run_command，但调用期只能跑白名单命令（B-D11）。
                if not (allow_readonly_exec and name in EXEC_TOOLS):
                    continue
            if roles and self._role not in roles:
                continue
            # 能力组二次裁切：browser_* 只给声明 browser 的角色，web_extract
            # （历史 web_fetch 经 web_ 前缀兜底）只给声明 web 的角色；
            # 未登记能力组的工具不受影响。
            if not tool_allowed_by_toolsets(name, self._granted_toolsets):
                continue
            if overrides.get(name) is False:
                continue
            allowed.append(name)
        return tuple(allowed)

    def tool_definitions(self) -> Sequence[Mapping[str, Any]]:
        allowed = set(self._allowed_names)
        if self._specs:
            return tuple(
                spec.to_schema()
                for spec in self._specs
                if str(spec.name) in allowed
            )
        return tuple(
            dict(definition)
            for definition in self._executor.tool_definitions()
            if str(dict(definition).get("name") or "") in allowed
        )

    # ------------------------------------------------------------------
    # ToolExecutor 协议入口
    # ------------------------------------------------------------------
    async def execute(
        self,
        invocation: ToolInvocation,
        *,
        worker_id: str = "",
        working_directory: str = "",
    ) -> ToolExecutionResult:
        """执行一次工具调用；任何拦截都返回结构化结果 + ``blocked`` 日志。

        ``working_directory`` 仅为协议兼容保留：围禁根**始终**是构造期冻结的
        ``workspace_root``，调用方无法用参数把执行面挪到别的目录。
        """

        name = str(getattr(invocation, "tool_name", "") or "").strip()
        args = dict(getattr(invocation, "arguments", {}) or {})
        # 模型给的调用号：worker 侧由 worker_loop 从 provider 分片里还原。
        # 父会话 chat_turns 的去重与前端配对都靠它，必须原样往下传。
        call_id = str(getattr(invocation, "call_id", "") or "").strip()
        started = time.perf_counter()

        if name not in self._allowed_names:
            return self._blocked(
                name,
                args,
                "TOOL_FORBIDDEN",
                f"角色 {self._role} 的工具白名单里没有 {name}",
                "写/执行类工具对只读角色物理不可用；请派发有权限的子成员。",
                started=started,
                worker_id=worker_id,
                call_id=call_id,
            )

        denied = await self._pre_tool_guard(name, args)
        if denied is not None:
            code, message, hint = denied
            return self._blocked(
                name,
                args,
                code,
                message,
                hint,
                started=started,
                worker_id=worker_id,
                call_id=call_id,
            )

        rel = ""
        target: Path | None = None
        try:
            if name in PATH_ARG_TOOLS:
                raw = args.get("path")
                if raw is None and name in {"list_dir", "search_code"}:
                    raw = "."
                if not isinstance(raw, str) or not raw.strip():
                    raise _Blocked("INVALID_ARGUMENT", f"{name} 需要非空字符串 path")
                target, rel = self._resolve_path(raw)

            if name in WRITE_PATH_TOOLS:
                if not self._ownership_matches(rel):
                    raise _Blocked(
                        "NOT_OWNED",
                        f"{rel} 不在本卡 ownership 范围内",
                        f"本卡声明的写权限：{', '.join(self._ownership) or '（空，只读）'}；"
                        "不要修改其他卡的文件。",
                    )
                assert target is not None
                self._guard_write_freshness(rel, target)

            if name in EXEC_TOOLS:
                command = args.get("command")
                if not isinstance(command, str) or not command.strip():
                    raise _Blocked("INVALID_ARGUMENT", "run_command 需要非空字符串 command")
                if self._role in READONLY_EXEC_ROLES:
                    ok, why = is_readonly_command(command)
                    if not ok:
                        raise _Blocked(
                            "READONLY_COMMAND_DENIED",
                            f"只读角色只能运行只读命令：{why}",
                            "可用：git status/log/diff/show/rev-parse/ls-files/blame、"
                            "rg、grep、ls、cat、head、tail、wc、find、tree、pwd、echo（单条命令，不要用管道/重定向）。",
                        )
                destructive, why = is_destructive_command(command)
                if destructive:
                    raise _Blocked(
                        "DESTRUCTIVE_COMMAND",
                        f"危险命令被拦截：{why}",
                        "破坏性命令（强推/硬重置/根目录递归删除/DDL）一律禁止；"
                        "请改用可回滚的最小命令。",
                    )
        except _Blocked as blocked:
            return self._blocked(
                name,
                args,
                blocked.code,
                blocked.message,
                blocked.hint,
                started=started,
                worker_id=worker_id,
                call_id=call_id,
            )

        before = self._snapshot() if name in EXEC_TOOLS else None
        result = await self._delegate(name, args, worker_id=worker_id)

        if result.ok and name in WRITE_PATH_TOOLS:
            assert target is not None
            self._sync_anchor_after_write(name, rel, target)
        if before is not None and result.ok:
            result = self._post_command_scan(result, before)

        duration_ms = int((time.perf_counter() - started) * 1000)
        summary = result.content[:800] if result.ok else f"[{result.error_code}] {result.content[:600]}"
        self._log(
            name,
            args,
            status="ok" if result.ok else "error",
            summary=summary,
            duration_ms=duration_ms,
            worker_id=worker_id,
            call_id=call_id,
        )
        return result

    # ------------------------------------------------------------------
    # 防线 2：Canonical Path Containment
    # ------------------------------------------------------------------
    def _within(self, candidate: Path, root: Path) -> bool:
        try:
            return candidate == root or candidate.is_relative_to(root)
        except (OSError, ValueError):  # pragma: no cover - 极端路径
            return False

    def _resolve_path(self, raw: str) -> tuple[Path, str]:
        """解析并围禁路径，返回 ``(resolved, rel_posix)``；越界抛 ``_Blocked``。"""

        try:
            candidate = Path(raw)
            if not candidate.is_absolute():
                candidate = self._root / candidate
            resolved = candidate.resolve(strict=False)
            real = Path(os.path.realpath(resolved))
        except (OSError, ValueError, RuntimeError) as exc:
            raise _Blocked("INVALID_ARGUMENT", f"路径非法：{raw!r}（{exc}）") from exc

        # 双重校验：逻辑 resolve 防 ``../``/盘符切换，realpath 防 Junction/Symlink 逃逸。
        if not self._within(resolved, self._root) or not self._within(real, self._real_root):
            raise _Blocked(
                "PATH_ESCAPE",
                f"路径越出工作区：{raw}",
                "只允许操作本卡 worktree 内的路径；不要使用 ../、其他盘符或指向外部的 junction。",
            )
        try:
            rel = resolved.relative_to(self._root).as_posix()
        except ValueError:  # pragma: no cover - 已被 _within 拦住
            raise _Blocked("PATH_ESCAPE", f"路径越出工作区：{raw}") from None
        if not rel or rel == ".":
            rel = "."
        return resolved, rel

    # ------------------------------------------------------------------
    # 防线 3：ownership + Write-Before-Fresh-Read
    # ------------------------------------------------------------------
    def _ownership_matches(self, rel: str) -> bool:
        if not self._ownership:
            return False  # 未声明 ownership = 只读（fail closed）
        target = rel.strip("/") or "."
        for raw in self._ownership:
            glob = raw.replace("\\", "/").strip()
            if not glob:
                continue
            if glob in {"*", "**", ".", "/"}:
                return True
            if glob.endswith("/"):
                glob += "**"
            if _glob_match(target, glob):
                return True
        return False

    def _latest_anchor(self, rel: str) -> dict[str, Any] | None:
        if self._db is None or not rel or rel == ".":
            return None
        try:
            rows = self._db.list_anchors(
                self._session_id,
                workspace_key=self._workspace_key,
                target_path=rel,
                limit=200,
            )
        except Exception:  # noqa: BLE001 - 锚点查询失败不应放行写
            return None
        files = [row for row in rows if str(row.get("anchor_type") or ANCHOR_TYPE) == ANCHOR_TYPE]
        if not files:
            return None
        return max(
            files,
            key=lambda row: float(row.get("last_verified_at") or row.get("created_at") or 0.0),
        )

    def _guard_write_freshness(self, rel: str, target: Path) -> None:
        """目标已存在时必须有 fresh 锚点，否则拦截（提示先 read_file 重锚）。"""

        if not target.exists() or target.is_dir():
            return  # 新建文件无需先读；目录交给底层 IS_DIRECTORY
        anchor = self._latest_anchor(rel)
        if anchor is None:
            raise _Blocked(
                "WRITE_UNREAD_FILE",
                f"{rel} 尚未读取，禁止盲写",
                "先 read_file 读取该文件建立 fresh 锚点，再执行 write/edit/delete。",
            )
        status = str(anchor.get("status") or "")
        if status != "fresh":
            raise _Blocked(
                "WRITE_STALE_ANCHOR",
                f"{rel} 的锚点状态为 {status or 'unknown'}，内容可能已过期",
                "先 read_file 重新锚定（会刷新 sha256），再执行写入。",
            )
        stored = str(anchor.get("content_sha256") or "")
        if stored:
            try:
                current = _sha256_file(target)
            except OSError as exc:
                raise _Blocked("WRITE_FAILED", f"无法校验 {rel} 的当前内容：{exc}") from exc
            if current != stored:
                self._upsert_anchor(rel, "", 0.0, 0, status="stale", stale_reason="文件在锚点之后被外部修改")
                raise _Blocked(
                    "WRITE_STALE_ANCHOR",
                    f"{rel} 的磁盘内容已偏离锚点 sha256（外部修改）",
                    "先 read_file 重新锚定，再执行写入。",
                )

    def _sync_anchor_after_write(self, name: str, rel: str, target: Path) -> None:
        if name == "delete_file" or not target.exists():
            if self._latest_anchor(rel) is not None:
                self._upsert_anchor(rel, "", 0.0, 0, status="stale", stale_reason="文件已被 delete_file 删除")
            return
        try:
            stat = target.stat()
            sha = _sha256_file(target)
        except OSError:
            return
        self._upsert_anchor(rel, sha, stat.st_mtime, stat.st_size)

    # ------------------------------------------------------------------
    # 防线 4：危险命令 + 后置重扫 + architect 直读上限
    # ------------------------------------------------------------------
    async def _pre_tool_guard(
        self, name: str, args: Mapping[str, Any]
    ) -> tuple[str, str, str] | None:
        """architect 直读上限（本地兜底）与编排层前置守卫。"""

        if name in READ_TOOLS and self._role == "architect":
            if len(self._architect_reads) >= ARCHITECT_READ_CAP:
                return (
                    "READ_CAP_EXCEEDED",
                    f"Architect 直读上限 {ARCHITECT_READ_CAP} 次已用完",
                    "请派发 researcher/子成员读取；总控只保留 <=3 次直读用于定位。",
                )
            self._architect_reads.append(str(args.get("path") or args.get("query") or name))

        orchestrator = self._orchestrator
        if orchestrator is None or self._role != "architect":
            return None
        pre_call = getattr(orchestrator, "pre_tool_call", None)
        if not callable(pre_call):
            return None
        try:
            info = pre_call(session_id=self._session_id, tool_name=name, args=dict(args))
            if inspect.isawaitable(info):
                info = await info
        except Exception:  # noqa: BLE001 - 守卫自身异常按放行处理，不阻断干活的工具
            return None
        if not isinstance(info, Mapping) or str(info.get("action") or "") != "block":
            return None
        code = str(info.get("code") or "TOOL_BLOCKED")
        if code == "ARCHITECT_READ_CAP":
            code = "READ_CAP_EXCEEDED"
        return code, str(info.get("reason") or "编排层拒绝了本次工具调用"), ""

    def _snapshot(self) -> dict[str, tuple[int, int]]:
        """工作区 ``(mtime_ns, size)`` 快照；不跟随 junction/symlink 目录。"""

        root = self._root
        snapshot: dict[str, tuple[int, int]] = {}
        stack: list[tuple[Path, str]] = [(root, "")]
        while stack:
            directory, prefix = stack.pop()
            try:
                entries = list(os.scandir(directory))
            except OSError:
                continue
            for entry in entries:
                if entry.name in _SNAPSHOT_SKIP_DIRS:
                    continue
                rel = f"{prefix}/{entry.name}" if prefix else entry.name
                try:
                    if entry.is_dir(follow_symlinks=False):
                        stack.append((Path(entry.path), rel))
                    elif entry.is_file(follow_symlinks=False):
                        stat = entry.stat(follow_symlinks=False)
                        snapshot[rel] = (int(stat.st_mtime_ns), int(stat.st_size))
                        if len(snapshot) >= _SNAPSHOT_MAX_FILES:
                            return snapshot
                except OSError:
                    continue
        return snapshot

    def _post_command_scan(
        self, result: ToolExecutionResult, before: Mapping[str, tuple[int, int]]
    ) -> ToolExecutionResult:
        """对比快照，刷新/失效锚点并发 ``context.stale.detected``。"""

        after = self._snapshot()
        added = sorted(set(after) - set(before))
        deleted = sorted(set(before) - set(after))
        modified = sorted(
            path for path in set(after) & set(before) if after[path] != before[path]
        )
        if not (added or modified or deleted):
            return result

        refreshed = 0
        marked = 0
        for rel in added + modified:
            anchor = self._latest_anchor(rel)
            if anchor is None:
                continue  # 没锚点的文件不会被读进上下文，无需刷新/失效
            path = self._root / rel
            try:
                stat = path.stat()
                sha = _sha256_file(path)
            except OSError:
                self._upsert_anchor(rel, "", 0.0, 0, status="stale", stale_reason="run_command 后文件不可读")
                marked += 1
                continue
            self._upsert_anchor(rel, sha, stat.st_mtime, stat.st_size)
            refreshed += 1
        for rel in deleted:
            if self._latest_anchor(rel) is None:
                continue
            self._upsert_anchor(rel, "", 0.0, 0, status="stale", stale_reason="文件已被 run_command 删除")
            marked += 1

        payload = {
            "tool": "run_command",
            "files": sorted(set(added) | set(modified) | set(deleted)),
            "added": added,
            "modified": modified,
            "deleted": deleted,
            "anchors_refreshed": refreshed,
            "anchors_stale": marked,
        }
        self._publish_stale(payload)
        meta = dict(result.meta or {})
        meta["workspace_changes"] = payload
        return replace(result, meta=meta)

    def _publish_stale(self, payload: Mapping[str, Any]) -> None:
        bus = self._event_bus
        if bus is None:
            return
        event = {
            "type": WsEventType.context_stale_detected,
            "project_id": self._project_id(),
            "session_id": self._session_id,
            "run_id": self._run_id or None,
            "card_id": self._card_id or None,
            "actor": self._role,
            "payload": dict(payload),
        }
        try:
            bus.publish(event)
        except Exception:  # noqa: BLE001 - 事件失败不影响锚点刷新与工具结果
            return

    # ------------------------------------------------------------------
    # 委托 / 日志 / DB 小工具
    # ------------------------------------------------------------------
    def _project_id(self) -> str:
        if self._project_id_cache is not None:
            return self._project_id_cache
        project_id = ""
        if self._db is not None:
            try:
                row = self._db.get_session(self._session_id)
                if row:
                    project_id = str(row.get("project_id") or "")
            except Exception:  # noqa: BLE001 - 事件/锚点降级
                project_id = ""
        self._project_id_cache = project_id
        return project_id

    def _anchor_writer(self, rel: str, sha256: str, mtime: float, size: int) -> None:
        """注入 ``ToolContext.extras['anchor_writer']``，供 ``read_file`` 重锚。"""

        self._upsert_anchor(str(rel), str(sha256), float(mtime), int(size))

    def _upsert_anchor(
        self,
        rel: str,
        sha256: str,
        mtime: float,
        size: int,
        *,
        status: str = "fresh",
        stale_reason: str = "",
    ) -> dict[str, Any]:
        if self._db is None or not rel or rel == ".":
            return {}
        try:
            return self._db.upsert_context_anchor(
                session_id=self._session_id,
                anchor_type=ANCHOR_TYPE,
                target_path=rel,
                workspace_key=self._workspace_key,
                project_id=self._project_id(),
                run_id=self._run_id,
                content_sha256=sha256,
                file_mtime=mtime,
                file_size=int(size),
                status=status,
                stale_reason=stale_reason,
            )
        except Exception:  # noqa: BLE001 - 锚点失败不改变工具本身的成败
            return {}

    def _default_evidence_sink(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """把 run_command 的真实执行结果落 evidence_records（worker 默认 sink）。"""

        data = dict(payload or {})
        attempt = 1
        if self._card_id:
            try:
                card = self._db.get_card(self._session_id, self._card_id) or {}
                attempt = max(1, int(card.get("attempt") or 1))
            except Exception:  # noqa: BLE001 - 卡片读不到按 attempt=1
                attempt = 1
        output = f"{data.get('stdout_tail') or ''}\n{data.get('stderr_tail') or ''}".strip()
        return self._db.add_evidence(
            session_id=self._session_id,
            run_id=self._run_id,
            card_id=self._card_id,
            actor_role=self._role,
            kind=str(data.get("kind") or "command"),
            command=str(data.get("command") or ""),
            cwd=str(data.get("cwd") or ""),
            exit_code=int(data["exit_code"]) if data.get("exit_code") is not None else None,
            output_excerpt=output[-4000:],
            output_sha256=hashlib.sha256(
                json.dumps(data, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
            ).hexdigest(),
            files_touched=[],
            attempt=attempt,
        )

    def _build_context(self) -> ToolContext:
        extras = dict(self._extras)
        if self._db is not None:
            # swarm_tools（submit_card_result / pin_memory 等）通过 ctx.extras['db']
            # 落库；组合根注入的 db 必须在这里下传，否则真实 Worker 交卷恒 DB_UNAVAILABLE。
            extras.setdefault("db", self._db)
        evidence_sink = self._evidence_sink
        if evidence_sink is None and self._db is not None:
            # Worker 没有像 verifier_flow 那样显式注入 sink；不补这一层时
            # run_command 永远拿不到 ev-*，证据门禁必然 DOD_NOT_RUN。
            evidence_sink = self._default_evidence_sink
        extras.setdefault("anchor_writer", self._anchor_writer)
        if self._event_bus is not None:
            extras.setdefault("event_bus", self._event_bus)
        return ToolContext(
            session_id=self._session_id,
            worktree_path=str(self._root),
            repo_root=str(self._root),
            project_id=self._project_id(),
            run_id=self._run_id,
            card_id=self._card_id,
            role=self._role,
            ownership=self._ownership,
            evidence_sink=evidence_sink,
            cancel_token=self._cancel_token,
            extras=extras,
        )

    async def _delegate(
        self, name: str, args: Mapping[str, Any], *, worker_id: str = ""
    ) -> ToolExecutionResult:
        ctx = self._build_context()
        try:
            outcome = self._executor.execute(ctx, name, dict(args))
            if inspect.isawaitable(outcome):
                outcome = await outcome
        except ToolError as exc:  # executor 直接抛 ToolError（raw 模块）
            return self._error_result(name, exc)
        except Exception as exc:  # noqa: BLE001 - 工具层不得把裸异常漏进循环
            cause = self._find_tool_error(exc)
            if cause is not None:
                return self._error_result(name, cause)
            return ToolExecutionResult(
                tool_name=name,
                ok=False,
                content=f"[TOOL_EXECUTION_FAILED] {type(exc).__name__}: {exc}",
                error_code="TOOL_EXECUTION_FAILED",
                activity_kind=TOOL_ACTIVITY.get(name, ""),
            )
        if not isinstance(outcome, ToolExecutionResult):
            return ToolExecutionResult(
                tool_name=name,
                ok=False,
                content="[TOOL_EXECUTION_FAILED] executor 返回了非 ToolExecutionResult",
                error_code="TOOL_EXECUTION_FAILED",
                activity_kind=TOOL_ACTIVITY.get(name, ""),
            )
        if outcome.tool_name:
            return outcome
        return replace(outcome, tool_name=name)

    @staticmethod
    def _find_tool_error(exc: BaseException) -> ToolError | None:
        """沿异常链找原始 :class:`ToolError`。

        ``tools/base.ComposedExecutor`` 的错误分支目前会先抛 ``TypeError``
        （``exc.to_result(name)`` 与当前签名不符）。本沙箱只包扎、不改 base.py，
        因此从 ``__context__``/``__cause__`` 里恢复原始 code，保证
        ``NO_MATCH`` / ``BINARY_FILE`` 等业务错误码不丢。
        """

        seen: set[int] = set()
        current: BaseException | None = exc
        while current is not None and id(current) not in seen:
            if isinstance(current, ToolError):
                return current
            seen.add(id(current))
            current = current.__cause__ or current.__context__
        return None

    def _error_result(self, name: str, exc: ToolError) -> ToolExecutionResult:
        content = f"[{exc.code}] {exc.message}" + (f"\n提示：{exc.hint}" if exc.hint else "")
        return ToolExecutionResult(
            tool_name=name,
            ok=False,
            content=content,
            error_code=exc.code,
            activity_kind=TOOL_ACTIVITY.get(name, ""),
        )

    def _blocked(
        self,
        name: str,
        args: Mapping[str, Any],
        code: str,
        message: str,
        hint: str = "",
        *,
        started: float,
        worker_id: str = "",
        call_id: str = "",
    ) -> ToolExecutionResult:
        content = f"[{code}] {message}" + (f"\n提示：{hint}" if hint else "")
        self._log(
            name,
            args,
            status="blocked",
            summary=content,
            duration_ms=int((time.perf_counter() - started) * 1000),
            worker_id=worker_id,
            call_id=call_id,
        )
        return ToolExecutionResult(
            tool_name=name,
            ok=False,
            content=content,
            error_code=code,
            activity_kind=TOOL_ACTIVITY.get(name, ""),
            meta={"blocked": True, "reason": code},
        )

    def _json_safe(self, args: Mapping[str, Any]) -> dict[str, Any]:
        try:
            return json.loads(json.dumps(dict(args), ensure_ascii=False, default=str))
        except (TypeError, ValueError):
            return {"_unserializable": True}

    def _log(
        self,
        name: str,
        args: Mapping[str, Any],
        *,
        status: str,
        summary: str,
        duration_ms: int,
        worker_id: str = "",
        call_id: str = "",
    ) -> None:
        if self._db is None:
            return
        try:
            row = self._db.log_tool_execution(
                session_id=self._session_id,
                actor_role=self._role,
                tool_name=name,
                run_id=self._run_id,
                card_id=self._card_id,
                subagent_id=self._subagent_id or str(worker_id or ""),
                args=self._json_safe(args),
                result_summary=str(summary)[:1000],
                status=status,
                duration_ms=int(duration_ms),
            )
            # 父会话对话流：把这次 worker 工具调用并入本轮 chat_turns。
            # 内存里的实时工具日志刷新即失，只有落库才能在页面重载后撑住
            # 「停止后改动仍保留」等提示；这里失败绝不改变工具结果。
            if row:
                record = tool_call_from_log(row)
                if call_id:
                    record["call_id"] = call_id
                self._db.append_run_tool_calls(
                    session_id=self._session_id,
                    run_id=self._run_id,
                    calls=[record],
                )
        except Exception:  # noqa: BLE001 - 审计/回写失败不得改变工具结果
            return
