"""子代理委派（``koven_delegate`` 工具的后端实现）。

职责只有三件事：

1. 为子代理建一个独立的 **child session**（``swarm_sessions.parent_session_id``
   指向调用方），让它的对话/工具日志与主会话隔离；
2. 按**角色档案**组装 ``WorkerTaskSpec``，交给注入的 runtime 跑一个 worker
   （生产 = :class:`koven.runtime.agent_runtime.LocalAgentRuntime`，测试 =
   同协议的假对象）；
3. 把 worker 终态收敛成 :class:`DelegateResult`（child_session_id / status /
   output / evidence_count）。

三条边界：

- **不 import runtime 实现**：runtime、spec_factory 全部由组合根注入。harness
  只依赖 ``runtime.interfaces`` 的数据契约，避免 harness ↔ runtime 反向依赖
  （``harness/loop.py`` / ``harness/tools.py`` 的同一约束）。
- **默认只读**：``ownership`` 显式给出时永远可写；留空时按
  ``config.delegation.default_readonly`` 决定（配置缺失回落旧行为=只读）。
  只读时把 ``spec.stage`` 标成 :data:`READONLY_STAGE`，组合根
  （``SwarmService._executor_factory``）据此把写/执行类工具从子代理的工具集里物理
  裁掉。只读角色（researcher / security）本来就在
  ``roles.registry.WRITE_FORBIDDEN_ROLE_IDS`` 里，双重保险。
- **worktree 隔离**：按 ``config.delegation.worktree_isolation``；``false`` 直接用
  会话工作区，``true`` 才为子会话建独立 git worktree（非 git 仓/建失败回落并说明）。
- **禁止递归委派**：子代理的 session 命中 :data:`_CHILD_SESSIONS` 时直接返回
  ``NESTED_DELEGATION``，不让「委派里再委派」无限套娃。
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from koven.roles.registry import role_toolsets

__all__ = [
    "DELEGATE_ROLES",
    "DelegateResult",
    "READONLY_STAGE",
    "delegate",
    "pending_delegate",
]

#: 允许被委派的角色（架构师/总控不参与委派；其余 6 个均可）。
DELEGATE_ROLES: tuple[str, ...] = (
    "researcher",
    "security",
    "docs",
    "verifier",
    "backend",
    "frontend",
)

#: 只读委派的 stage 标记：组合根看到它就把写/执行工具裁掉。
READONLY_STAGE = "delegate_readonly"

#: 模型常见的角色别名（与 ``core.orchestrator.ROLE_ALIASES`` 同义；此处保留一份
#: 是为了 harness 不 import core）。
_ROLE_ALIASES: dict[str, str] = {
    "analyst": "researcher",
    "research": "researcher",
    "sec": "security",
    "writer": "docs",
    "doc": "docs",
    "qa": "verifier",
    "test": "verifier",
    "ui": "frontend",
    "fe": "frontend",
    "be": "backend",
    "api": "backend",
}

#: 运行中的后台委派（``wait=False``）：child_session_id → task。
_PENDING: dict[str, asyncio.Task[Any]] = {}
#: 已完成的委派终态（后台任务被取走 / 落定后保留，便于宿主二次查询）。
_FINISHED: dict[str, "DelegateResult"] = {}
#: 所有已派出的子代理 session；用于拒绝递归委派。
_CHILD_SESSIONS: set[str] = set()

#: 回填给模型的输出上限（完整输出由上层 JSON 预算二次截断）。
_OUTPUT_LIMIT = 4_000


@dataclass(slots=True)
class DelegateResult:
    """一次委派的终态（可直接 JSON 化返回给模型）。

    ``status`` 取值：``succeeded`` / ``failed`` / ``fused`` / ``cancelled`` /
    ``timed_out``（worker 终态）或 ``running``（``wait=False`` 后台启动）。
    """

    child_session_id: str = ""
    status: str = "failed"
    output: str = ""
    evidence_count: int = 0
    role: str = ""
    task: str = ""
    error_code: str = ""
    turns: int = 0
    tokens: int = 0
    #: 停机原因：``max_iterations(config)`` 表示轮次被 ``delegation.max_iterations`` 截断。
    stop_reason: str = ""
    #: 只读来源：``config.delegation.default_readonly`` / ``ownership`` / 空串（旧默认）。
    readonly_source: str = ""
    #: worktree 隔离回落原因（非空表示配置要求隔离但按会话工作区运行）。
    worktree_note: str = ""
    diagnostics: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        """``running`` 也算受理成功；failed/timed_out 才是失败。"""

        return self.status in {"succeeded", "running"}

    def as_dict(self) -> dict[str, Any]:
        return {
            "child_session_id": self.child_session_id,
            "status": self.status,
            "output": self.output,
            "evidence_count": int(self.evidence_count),
            "role": self.role,
            "turns": int(self.turns),
            "error_code": self.error_code,
            "stop_reason": self.stop_reason,
            "readonly_source": self.readonly_source,
            "worktree_note": self.worktree_note,
            "diagnostics": dict(self.diagnostics),
        }


def _normalize_role(raw: Any) -> str:
    text = str(raw or "").strip().lower()
    text = _ROLE_ALIASES.get(text, text)
    return text


def _config_delegation(config: Any, key: str) -> Any:
    """读 ``config.delegation.<key>``；支持 pydantic 对象与 dict，缺失返回 ``None``。"""

    section = getattr(config, "delegation", None)
    if section is None:
        return None
    if isinstance(section, Mapping):
        return section.get(key)
    return getattr(section, key, None)


def _config_bool(config: Any, key: str) -> bool | None:
    """把配置布尔值解析成 bool；缺失/坏值返回 ``None``（调用方决定回落）。"""

    raw = _config_delegation(config, key)
    if isinstance(raw, bool):
        return raw
    if raw is None:
        return None
    text = str(raw).strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off"}:
        return False
    return None


def _resolve_readonly(
    config: Any, ownership: Sequence[str]
) -> tuple[bool, tuple[str, ...], str]:
    """决定子代理是否只读，返回 ``(readonly, ownership_globs, source)``。

    - 显式给 ``ownership``：永远可写，配置不覆盖（``source=ownership``）；
    - 未给 ``ownership`` 且配置缺失：保持旧行为（只读，``source=""``）；
    - 未给 ``ownership`` 且配置在：按 ``delegation.default_readonly`` 生效；
      ``false`` 时把会话工作区（``**``）作为写范围，否则子代理即使拿到写工具也
      没有可写边界，等于配置没生效。
    """

    if ownership:
        return False, tuple(ownership), "ownership"
    configured = _config_bool(config, "default_readonly")
    if configured is None:
        return True, (), ""
    if configured:
        return True, (), "config.delegation.default_readonly"
    return False, ("**",), "config.delegation.default_readonly"


def _resolve_workspace(
    *,
    config: Any,
    paths: Any,
    db: Any,
    project_id: str,
    child_session_id: str,
    session_workspace: str,
) -> tuple[str, str, str]:
    """按 ``delegation.worktree_isolation`` 决定子代理工作目录。

    返回 ``(working_directory, workspace_mode, note)``：

    - ``false``（默认）：不建 worktree，直接用会话工作区；
    - ``true``：为子会话建独立 git worktree；项目不是 git 仓 / 缺数据根 /
      创建失败时回落到会话工作区，并在 ``note`` 里写清原因（不静默）。
    """

    isolation = _config_bool(config, "worktree_isolation")
    if isolation is not True:
        return str(session_workspace or "."), "", ""
    if paths is None or db is None or not str(project_id or "").strip():
        return (
            str(session_workspace or "."),
            "",
            "worktree_isolation=true 但缺少数据根/项目信息，按会话工作区运行",
        )
    try:
        project = db.get_project(str(project_id))
    except Exception:  # noqa: BLE001 - 项目读失败按回落处理
        project = None
    if not project:
        return (
            str(session_workspace or "."),
            "",
            "worktree_isolation=true 但项目记录不存在，按会话工作区运行",
        )
    project_root = str(project.get("root_path") or "").strip()
    if str(project.get("vcs_type") or "").strip().lower() != "git":
        return (
            project_root or str(session_workspace or "."),
            "direct_workspace",
            "worktree_isolation=true 但项目不是 git 仓，回落到项目目录",
        )
    try:
        from koven.core.worktree import WorktreeManager

        manager = WorktreeManager(paths)
        info = manager.create(
            project,
            child_session_id,
            str(project.get("default_base_branch") or ""),
        )
        worktree_path = str(info.get("worktree_path") or "").strip()
        if not worktree_path:
            raise RuntimeError("WorktreeManager 未返回 worktree_path")
    except Exception as exc:  # noqa: BLE001 - 建 worktree 失败必须回落并说明
        return (
            str(session_workspace or "."),
            "",
            f"worktree_isolation=true 但创建 worktree 失败"
            f"（{type(exc).__name__}: {exc}），按会话工作区运行",
        )
    return worktree_path, "isolated_worktree", ""


def _failed(
    child_session_id: str,
    code: str,
    message: str,
    *,
    role: str = "",
    task: str = "",
) -> DelegateResult:
    return DelegateResult(
        child_session_id=child_session_id,
        status="failed",
        output=f"[{code}] {message}",
        role=role,
        task=task,
        error_code=code,
    )


def _child_session(
    *,
    db: Any,
    child_session_id: str,
    parent_session_id: str,
    project_id: str,
    role: str,
    task: str,
    working_directory: str,
    workspace_mode: str = "",
) -> str:
    """建 child session；拿不到父会话/项目时退化为纯内存 id（不阻断委派）。"""

    child_id = child_session_id or f"csess_{uuid.uuid4().hex[:12]}"
    if db is None or not parent_session_id:
        return child_id
    try:
        parent = db.get_session(parent_session_id) or {}
    except Exception:  # noqa: BLE001 - 审计库异常不应阻断子代理
        parent = {}
    pid = str(project_id or parent.get("project_id") or "")
    if not pid:
        return child_id
    parent_mode = str(parent.get("workspace_mode") or "").strip()
    # 没建独立 worktree 时只继承只读模式；其余记为 direct_workspace，避免子会话
    # 声称拥有一个并不存在的 worktree。
    mode = str(workspace_mode or "").strip()
    if not mode:
        mode = "readonly_head" if parent_mode == "readonly_head" else "direct_workspace"
    try:
        db.create_session(
            project_id=pid,
            title=f"delegate.{role}: {task[:40]}".strip(),
            workspace_mode=mode,
            worktree_path=str(working_directory or parent.get("worktree_path") or ""),
            base_branch=str(parent.get("base_branch") or "main"),
            parent_session_id=str(parent_session_id),
            session_id=child_id,
        )
    except Exception:  # noqa: BLE001 - 建会话失败时仍允许 worker 跑（只是不落审计）
        return child_id
    return child_id


def _system_context(role: str, task: str, ownership: Sequence[str]) -> str:
    scope = ", ".join(ownership) if ownership else "只读（禁止写文件、删文件与执行命令）"
    return (
        "## 子代理任务\n"
        f"- 角色：{role}\n"
        f"- 任务：{task}\n"
        f"- 写入范围：{scope}\n"
        "- 只做被要求的事；不要派新的子代理。\n"
        "- 结论要写清：做了什么、依据（文件/命令输出/ev-* 证据编号）、剩余风险。\n"
    )


def _build_spec(
    *,
    spec_factory: Any,
    child_session_id: str,
    parent_session_id: str,
    project_id: str,
    role: str,
    task: str,
    ownership: Sequence[str],
    readonly: bool,
    working_directory: str,
) -> Any:
    """优先用组合根注入的 spec_factory（保证与编排层同一套字段）。"""

    kwargs: dict[str, Any] = {
        "session_id": child_session_id,
        "run_id": "",
        "card_id": "",
        "role": role,
        "worker_role": "developer",
        # 只读委派用 stage 标记（WorkerTaskSpec 是 frozen，不能用额外属性传参）。
        "stage": READONLY_STAGE if readonly else "delegation",
        "goal": task,
        "system_context": _system_context(role, task, ownership),
        "working_directory": str(working_directory or "."),
        "ownership_globs": tuple(ownership),
        "allowed_tools": tuple(role_toolsets(role)),
        "project_id": str(project_id or ""),
        "worker_id": f"dlg_{uuid.uuid4().hex[:8]}",
    }
    if spec_factory is not None:
        return spec_factory(**kwargs)
    # 组合根没注入时用运行时契约的默认 spec（同一字段集合）。
    from koven.runtime.interfaces import WorkerTaskSpec

    return WorkerTaskSpec(**kwargs)


def _evidence_count(db: Any, child_session_id: str) -> int:
    if db is None:
        return 0
    try:
        return len(db.list_evidence(child_session_id, limit=10_000))
    except Exception:  # noqa: BLE001 - 证据计数失败不影响委派结论
        return 0


def _finish(
    result: Any,
    *,
    child_session_id: str,
    role: str,
    task: str,
    db: Any,
    readonly_source: str = "",
    worktree_note: str = "",
) -> DelegateResult:
    output = str(getattr(result, "output", "") or "")
    if len(output) > _OUTPUT_LIMIT:
        output = output[:_OUTPUT_LIMIT] + "\n[...output truncated...]"
    return DelegateResult(
        child_session_id=child_session_id,
        status=str(getattr(result, "status", "") or "failed"),
        output=output,
        evidence_count=_evidence_count(db, child_session_id),
        role=role,
        task=task,
        error_code=str(getattr(result, "error_code", "") or ""),
        turns=int(getattr(result, "turns", 0) or 0),
        tokens=int(getattr(result, "tokens", 0) or 0),
        stop_reason=str(getattr(result, "stop_reason", "") or ""),
        readonly_source=readonly_source,
        worktree_note=worktree_note,
    )


async def delegate(
    role: str,
    task: str,
    ownership: Sequence[str] = (),
    wait: bool = True,
    *,
    runtime: Any = None,
    spec_factory: Any = None,
    working_directory: str = "",
    parent_session_id: str = "",
    project_id: str = "",
    db: Any = None,
    timeout_seconds: int = 0,
    config: Any = None,
    paths: Any = None,
) -> DelegateResult:
    """派一个子代理去干 ``task``，返回 :class:`DelegateResult`。

    参数
    ----
    role:
        ``DELEGATE_ROLES`` 之一（支持 ui/fe/be/api/qa 等别名）。
    task:
        可独立执行的任务描述；子代理拿到的 system prompt 只包含它 + 只读约束。
    ownership:
        允许写入的工作区相对 glob；**留空时**按 ``delegation.default_readonly``
        决定只读与否（显式给出时永远优先）。
    wait:
        ``True`` 等子代理跑完再返回结论；``False`` 立即返回 ``running``，
        任务在后台继续（用 :func:`pending_delegate` 取终态）。
    runtime / spec_factory / db / parent_session_id / project_id / config / paths:
        组合根注入（``SwarmService.chat_executor`` 的 context_extras）。
    """

    child_id = ""
    normalized = _normalize_role(role)
    body = str(task or "").strip()

    if normalized not in DELEGATE_ROLES:
        return _failed(
            child_id,
            "UNKNOWN_ROLE",
            f"非法委派角色 {role!r}；只允许 {', '.join(DELEGATE_ROLES)}",
            role=normalized,
            task=body,
        )
    if not body:
        return _failed(child_id, "EMPTY_TASK", "task 不能为空", role=normalized, task=body)
    if runtime is None:
        return _failed(
            child_id,
            "DELEGATION_UNAVAILABLE",
            "组合根未注入 delegation runtime（ctx.extras['delegation_runtime']）",
            role=normalized,
            task=body,
        )
    if parent_session_id and parent_session_id in _CHILD_SESSIONS:
        return _failed(
            "",
            "NESTED_DELEGATION",
            "子代理不能再派子代理；请把任务写成结论返回给上层",
            role=normalized,
            task=body,
        )

    scopes = tuple(str(item).strip() for item in (ownership or ()) if str(item or "").strip())
    readonly, effective_scopes, readonly_source = _resolve_readonly(config, scopes)
    child_id = f"csess_{uuid.uuid4().hex[:12]}"
    resolved_dir, workspace_mode, worktree_note = _resolve_workspace(
        config=config,
        paths=paths,
        db=db,
        project_id=str(project_id or ""),
        child_session_id=child_id,
        session_workspace=str(working_directory or ""),
    )
    child_id = _child_session(
        db=db,
        child_session_id=child_id,
        parent_session_id=str(parent_session_id or ""),
        project_id=str(project_id or ""),
        role=normalized,
        task=body,
        working_directory=str(resolved_dir or ""),
        workspace_mode=workspace_mode,
    )
    _CHILD_SESSIONS.add(child_id)

    try:
        spec = _build_spec(
            spec_factory=spec_factory,
            child_session_id=child_id,
            parent_session_id=str(parent_session_id or ""),
            project_id=str(project_id or ""),
            role=normalized,
            task=body,
            ownership=effective_scopes,
            readonly=readonly,
            working_directory=str(resolved_dir or ""),
        )
        if int(timeout_seconds or 0) > 0 and hasattr(spec, "__dataclass_fields__"):
            # frozen dataclass：只能通过 object.__setattr__ 覆盖超时（测试/调试用）。
            object.__setattr__(spec, "timeout_seconds", int(timeout_seconds))
    except Exception as exc:  # noqa: BLE001 - spec 组装失败必须结构化返回
        return _failed(
            child_id,
            "BAD_SPEC",
            f"组装子代理 spec 失败：{type(exc).__name__}: {exc}",
            role=normalized,
            task=body,
        )

    async def _run() -> DelegateResult:
        try:
            result = await runtime.run(spec)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - 子代理崩溃收敛成 failed
            return _failed(
                child_id,
                "DELEGATION_FAILED",
                f"{type(exc).__name__}: {exc}",
                role=normalized,
                task=body,
            )
        return _finish(
            result,
            child_session_id=child_id,
            role=normalized,
            task=body,
            db=db,
            readonly_source=readonly_source,
            worktree_note=worktree_note,
        )

    if wait:
        return await _run()

    task_obj = asyncio.create_task(_run(), name=f"delegate:{child_id}")
    _PENDING[child_id] = task_obj

    def _remember(done: asyncio.Task[Any]) -> None:
        _PENDING.pop(child_id, None)
        try:
            _FINISHED[child_id] = done.result()
        except asyncio.CancelledError:
            _FINISHED[child_id] = _failed(
                child_id, "CANCELLED", "子代理已取消", role=normalized, task=body
            )
        except Exception as exc:  # noqa: BLE001 - 后台任务异常不能变成未处理告警
            _FINISHED[child_id] = _failed(
                child_id, "DELEGATION_FAILED", f"{type(exc).__name__}: {exc}", role=normalized, task=body
            )
        # 终态表只是宿主二次查询的缓存：限定大小，避免长进程无限增长。
        while len(_FINISHED) > 256:
            _FINISHED.pop(next(iter(_FINISHED)), None)

    task_obj.add_done_callback(_remember)
    return DelegateResult(
        child_session_id=child_id,
        status="running",
        output=f"子代理已启动（role={normalized}，child_session_id={child_id}）；可用 pending_delegate 取终态。",
        evidence_count=0,
        role=normalized,
        task=body,
    )


async def pending_delegate(
    child_session_id: str, *, timeout: float | None = None
) -> DelegateResult | None:
    """取 ``wait=False`` 委派的终态；未知 id 返回 ``None``，超时抛 ``TimeoutError``。"""

    cid = str(child_session_id or "").strip()
    if not cid:
        return None
    finished = _FINISHED.get(cid)
    if finished is not None:
        return finished
    running = _PENDING.get(cid)
    if running is None:
        return None
    if timeout is None:
        await asyncio.shield(running)
    else:
        await asyncio.wait_for(asyncio.shield(running), timeout=float(timeout))
    return _FINISHED.get(cid)


def _reset_for_tests() -> None:
    """测试辅助：清空进程级登记表（生产不在运行期调用）。"""

    _PENDING.clear()
    _FINISHED.clear()
    _CHILD_SESSIONS.clear()
