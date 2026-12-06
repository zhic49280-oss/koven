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

from koven.core.db import tool_call_from_log
from koven.core.approvals import ApprovalOutcome
from koven.core.guard_errors import GuardBlocked
from koven.core.guards import is_destructive_command
from koven.core.path_guard import PATH_ARG_TOOLS, WRITE_PATH_TOOLS
from koven.core.tool_guard import EXEC_TOOLS, ToolGuard
from koven.core.write_guard import ANCHOR_TYPE
from koven.roles.profiles import (
    WRITE_FORBIDDEN_ROLES,
    WRITE_TOOL_NAMES,
    RoleProfile,
    default_profile,
)
from koven.roles.registry import role_toolsets, tool_allowed_by_toolsets
from koven.runtime.interfaces import ToolExecutionResult, ToolInvocation
from koven.schemas import WsEventType
from koven.tools.base import TOOL_ACTIVITY, ToolContext, ToolError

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

#: ``architect`` 单次运行内的直读上限（05 P3-07 固定 <= 3）。
ARCHITECT_READ_CAP = 3

#: 只读工具：``architect`` 直读上限按这些名字计数。
READ_TOOLS: frozenset[str] = frozenset({"read_file", "list_dir", "search_code", "git_inspect"})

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

#: 后置重扫的跳过目录与上限由 :mod:`koven.core.write_guard` 统一维护。


def _is_write_exec_name(name: str) -> bool:
    lowered = str(name or "").strip().lower()
    if not lowered:
        return False
    return lowered in WRITE_TOOL_NAMES or lowered.startswith(_WRITE_NAME_PREFIXES)


def _role_value(role_profile: RoleProfile | str) -> str:
    role = getattr(role_profile, "role", role_profile)
    return str(getattr(role, "value", role) or "").strip().lower()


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
        approval_gate: Any = None,
    ) -> None:
        if not str(session_id or "").strip():
            raise ValueError("ToolSandbox.session_id 不能为空")
        self._executor = executor
        self._db = db
        self._session_id = str(session_id)
        self._workspace_key = str(workspace_key or "session").strip() or "session"
        self._run_id = str(run_id or "")
        # 四道防线共用 core 实现（与 harness.executor 同一份逻辑）。
        self._guard = ToolGuard(
            workspace_root,
            ownership=ownership,
            db=db,
            session_id=self._session_id,
            workspace_key=self._workspace_key,
            run_id=self._run_id,
        )
        self._root = self._guard.paths.root
        self._real_root = self._guard.paths.real_root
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
        self._ownership = self._guard.ownership
        self._orchestrator = orchestrator
        self._event_bus = event_bus
        self._card_id = str(card_id or "")
        self._subagent_id = str(subagent_id or "")
        self._evidence_sink = evidence_sink
        self._cancel_token = cancel_token
        self._extras = dict(extras or {})
        #: v15 命令审批闸门：``None`` / 未启用时 ``requires()`` 恒 False，不阻塞。
        self._approval_gate = approval_gate
        self._architect_reads: list[str] = []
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
            # 防线 2/3：路径围禁 + ownership + Write-Before-Fresh-Read（core 唯一实现）。
            rel, target = self._guard.check_target(name, args)

            if name in EXEC_TOOLS:
                command = args.get("command")
                if not isinstance(command, str) or not command.strip():
                    raise GuardBlocked("INVALID_ARGUMENT", "run_command 需要非空字符串 command")
                if self._role in READONLY_EXEC_ROLES:
                    ok, why = is_readonly_command(command)
                    if not ok:
                        raise GuardBlocked(
                            "READONLY_COMMAND_DENIED",
                            f"只读角色只能运行只读命令：{why}",
                            "可用：git status/log/diff/show/rev-parse/ls-files/blame、"
                            "rg、grep、ls、cat、head、tail、wc、find、tree、pwd、echo（单条命令，不要用管道/重定向）。",
                        )
                destructive, why = is_destructive_command(command)
                if destructive:
                    raise GuardBlocked(
                        "DESTRUCTIVE_COMMAND",
                        f"危险命令被拦截：{why}",
                        "破坏性命令（强推/硬重置/根目录递归删除/DDL）一律禁止；"
                        "请改用可回滚的最小命令。",
                    )
        except GuardBlocked as blocked:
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

        # v15：命令审批。必须在**任何执行**之前挂起；拒绝/超时都返回结构化错误，
        # 底层执行器零调用。闸门未启用时 `_approval_verdict` 直接返回 None。
        verdict = await self._approval_verdict(name, args, worker_id=worker_id)
        if verdict is not None:
            return self._blocked(
                name,
                args,
                verdict.error_code or "APPROVAL_DENIED",
                verdict.message or "工具调用未获批准",
                "在界面里批准后重试；如果命令不该跑，请换一条更小的命令。",
                started=started,
                worker_id=worker_id,
                call_id=call_id,
                meta={"approval_id": verdict.approval_id},
            )

        before = self._snapshot() if name in EXEC_TOOLS else None
        result = await self._delegate(name, args, worker_id=worker_id)

        if result.ok and name in WRITE_PATH_TOOLS:
            assert target is not None
            self._guard.sync_after_write(name, rel, target)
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
    # 防线 2/3：全部委托 core.tool_guard（与 harness.executor 同一实现）
    # ------------------------------------------------------------------
    def _resolve_path(self, raw: str) -> tuple[Path, str]:
        """兼容入口：解析并围禁路径，返回 ``(resolved, rel_posix)``。"""

        return self._guard.paths.resolve(raw)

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
        """工作区 ``(mtime_ns, size)`` 快照（core.write_guard 唯一实现）。"""

        return self._guard.snapshot()

    def _post_command_scan(
        self, result: ToolExecutionResult, before: Mapping[str, tuple[int, int]]
    ) -> ToolExecutionResult:
        """对比快照，刷新/失效锚点并发 ``context.stale.detected``。"""

        changes = self._guard.scan_changes(before)
        if not changes["files"]:
            return result
        payload = {"tool": "run_command", **changes}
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
    # v15：命令审批（工具执行前真正挂起）
    # ------------------------------------------------------------------
    async def _approval_verdict(
        self, name: str, args: Mapping[str, Any], *, worker_id: str
    ) -> ApprovalOutcome | None:
        """需要审批就挂起等待；``None`` 表示直接放行（闸门关闭/工具不在名单）。"""

        gate = self._approval_gate
        if gate is None:
            return None
        requires = getattr(gate, "requires", None)
        if not callable(requires) or not requires(name):
            return None
        try:
            outcome = await gate.request(
                session_id=self._session_id,
                tool_name=name,
                args=dict(args),
                run_id=self._run_id,
                card_id=self._card_id,
                worker_id=worker_id,
                role=self._role,
                reason=self._approval_reason(name, args),
            )
        except Exception as exc:  # noqa: BLE001 - 闸门故障一律 fail closed
            return ApprovalOutcome(
                allowed=False,
                status="error",
                error_code="APPROVAL_UNAVAILABLE",
                message=(
                    "[APPROVAL_UNAVAILABLE] 审批闸门异常，未获批准的命令不会执行："
                    f"{type(exc).__name__}: {exc}"
                ),
            )
        if isinstance(outcome, ApprovalOutcome):
            return None if outcome.allowed else outcome
        # 鸭子类型兜底：只要 `allowed` 是 True 就放行。
        if bool(getattr(outcome, "allowed", False)):
            return None
        return ApprovalOutcome(
            allowed=False,
            status=str(getattr(outcome, "status", "") or "denied"),
            approval_id=str(getattr(outcome, "approval_id", "") or ""),
            error_code=str(getattr(outcome, "error_code", "") or "APPROVAL_DENIED"),
            message=str(getattr(outcome, "message", "") or "工具调用未获批准"),
        )

    @staticmethod
    def _approval_reason(name: str, args: Mapping[str, Any]) -> str:
        """给审批人看的一句话：带真实命令（截断），不含上下文的废话。"""

        command = args.get("command")
        if command is None:
            command = args.get("cmd")
        text = str(command or "").strip()
        if text:
            return f"{name}: {text[:300]}"
        return f"{name} 需要审批后执行"

    # ------------------------------------------------------------------
    # 委托 / 日志 / DB 小工具
    # ------------------------------------------------------------------
    def _project_id(self) -> str:
        return self._guard.anchors.project_id()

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
        return self._guard.anchors.upsert(
            rel,
            sha256,
            mtime,
            size,
            status=status,
            stale_reason=stale_reason,
        )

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
        meta: Mapping[str, Any] | None = None,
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
        payload = {"blocked": True, "reason": code}
        payload.update(dict(meta or {}))
        return ToolExecutionResult(
            tool_name=name,
            ok=False,
            content=content,
            error_code=code,
            activity_kind=TOOL_ACTIVITY.get(name, ""),
            meta=payload,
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
