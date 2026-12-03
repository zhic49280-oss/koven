"""Sidecar 组合根：把 Provider → 网关 → 运行时 → 工具沙箱 → 编排 → 总控接起来。

背景（P5-02 发现的缺口）：`P0`~`P4` 把每一段都实现成了独立模块，但**没有任何
生产路径把它们装配进 FastAPI 进程**——`api/sessions.py` 只有会话 CRUD，
前端 `POST /sessions/{id}/turns` 一直没有对应路由（真实 E2E 会拿到 404）。
本模块补上这一层「组合根」，并保持既有分层：

- 位于 ``api`` 层（第 4 层），只 import 下层（core/runtime/providers/tools/storage）；
- **不做 SQL/subprocess**（分层门禁禁止）：所有持久化都走 ``SwarmDB`` 的公共方法；
- 单例：编排器的 wave 状态、唤醒队列、Runtime 的 worker 句柄都是进程内状态，
  必须是**进程级单例**，否则每次请求新建 orchestrator 会把在途 worker 的唤醒信号丢掉。

两个能力：

:meth:`SwarmService.run_turn`
    落一条 user turn → 驱动 ``ControllerLoop``（Architect + 真实 tool-calling）
    → （成功时）由 ControllerLoop 落 architect turn。本轮只负责「Architect 这一轮」，
    子成员在后台跑，wave 结算后由下一次 turn（或 :meth:`advance`）推进。
:meth:`SwarmService.advance`
    机械推进（``orchestrator.advance``）：启动 verifier / 收口 Run。等价于 UI 的
    「推进」按钮，不消耗 token。

默认值注入（显式、可审计）：模型不一定记得传 ``repo_path``/``dod_commands``/
``ownership``，而缺任何一项都会让下游（worktree、Verifier、沙箱）直接失败。
:class:`_DefaultsControllerLoop` 只在**字段缺失**时补项目级默认值，并在返回值里
带 ``defaults_applied``，绝不覆盖模型已经给出的值。
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, AsyncIterator, Mapping, Sequence, cast

from dev_swarm.core.db import SwarmDB
from dev_swarm.core.evidence_gate import EvidenceGate
from dev_swarm.core.orchestrator import DevSwarmOrchestrator
from dev_swarm.providers.gateway import LLMGateway
from dev_swarm.providers.store import ProviderStore
from dev_swarm.providers.types import NormalizedChunk, merge_tool_calls
from dev_swarm.providers.vault import DpapiVault
from dev_swarm.roles.profiles import default_profile
from dev_swarm.runtime.agent_runtime import LocalAgentRuntime
from dev_swarm.runtime.controller_loop import (
    CONTROLLER_TOOLS,
    ControllerChunk,
    ControllerLoop,
)
from dev_swarm.runtime.event_bus import EVENT_BUS
from dev_swarm.runtime.interfaces import SteerPayload, WorkerTaskSpec
from dev_swarm.runtime.tool_sandbox import ToolSandbox
from dev_swarm.runtime.verifier_flow import VerifierFlow
from dev_swarm.schemas import WsEventEnvelope, WsEventType
from dev_swarm.storage.paths import AppPaths
from dev_swarm.tools import builtin_tools, swarm_tools
from dev_swarm.tools.base import ComposedExecutor

__all__ = ["GatewayBrain", "ServiceError", "SwarmService"]

#: 会话级默认 DoD（项目未配置时兜底）；只写 pytest，避免误跑构建脚本。
DEFAULT_DOD = "python -m pytest -q"

#: ControllerLoop 单轮最多轮次（工具调用 + 收尾）；防止真实模型空转烧额度。
MAX_CONTROLLER_ROUNDS = 6

#: ``llm_requests`` 允许写入的字段（与 ``SwarmDB.add_llm_request`` 对齐）。
_LLM_ROW_FIELDS = frozenset(
    {
        "session_id",
        "run_id",
        "card_id",
        "provider",
        "model",
        "purpose",
        "prompt_tokens",
        "completion_tokens",
        "cached_tokens",
        "latency_ms",
        "error_code",
        "attempt_no",
    }
)


class ServiceError(RuntimeError):
    """可预期的服务层失败（缺 provider / 会话不存在等），带稳定 ``code``。"""

    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = int(status_code)


def _tool_schemas(tools: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """把 ``CONTROLLER_TOOLS`` 换成真实 JSON Schema（复用 ``swarm_tools.SPECS``）。

    ``CONTROLLER_TOOLS`` 只是名字/描述占位（``parameters`` 是 ``{"title": "str"}``），
    直接喂给 OpenAI 兼容端点会得到非法 schema。这里按名字映射到工具模块里的
    规范定义，模型才能稳定产出可解析参数。
    """

    specs = {spec.name: spec for spec in swarm_tools.SPECS}
    out: list[dict[str, Any]] = []
    for tool in tools:
        name = str(tool.get("name") or "")
        if not name:
            continue
        spec = specs.get(name)
        if spec is not None:
            out.append(
                {
                    "type": "function",
                    "function": {
                        "name": name,
                        "description": spec.description,
                        "parameters": dict(spec.parameters),
                    },
                }
            )
            continue
        out.append(
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": str(tool.get("description") or name),
                    "parameters": {"type": "object", "properties": {}},
                },
            }
        )
    return out


class GatewayBrain:
    """``ControllerBrain`` 的生产实现：一层薄适配，把网关流翻译成总控 chunk。"""

    def __init__(
        self,
        gateway: LLMGateway,
        *,
        provider_id: str = "",
        model: str = "",
        max_tokens: int | None = None,
        on_usage: Any = None,
    ) -> None:
        self.gateway = gateway
        self.provider_id = str(provider_id or "")
        self.model = str(model or "")
        self.max_tokens = max_tokens
        self.on_usage = on_usage
        self.calls = 0

    async def stream(
        self,
        *,
        session_id: str,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]],
    ) -> AsyncIterator[ControllerChunk]:
        buffered: list[NormalizedChunk] = []
        self.calls += 1
        async for chunk in self.gateway.stream_chat(
            messages,
            _tool_schemas(tools) or None,
            provider_id=self.provider_id,
            model=self.model,
            purpose="chat",
            session_id=session_id,
            max_tokens=self.max_tokens,
            temperature=None,
        ):
            if chunk.kind == "text" and chunk.text:
                yield ControllerChunk(text=chunk.text)
            elif chunk.kind == "reasoning" and chunk.reasoning:
                yield ControllerChunk(reasoning=chunk.reasoning)
            elif chunk.kind == "tool_call_delta":
                buffered.append(chunk)
            elif chunk.kind == "usage" and chunk.usage is not None:
                yield ControllerChunk(usage=chunk.usage.as_dict())

        if not buffered:
            return
        for call in merge_tool_calls(buffered):
            try:
                args = call.parsed if isinstance(call.parsed, Mapping) else {}
            except Exception:  # noqa: BLE001 - 残缺 JSON 由循环层报错，不在此猜
                args = {}
            yield ControllerChunk(
                tool_name=call.name,
                tool_args=dict(args),
                call_id=call.id or f"call_{call.index}",
            )


class _DefaultsControllerLoop(ControllerLoop):
    """只补缺失字段的总控循环（见模块 docstring 的「默认值注入」）。"""

    def __init__(self, *args: Any, defaults_provider: Any = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.defaults_provider = defaults_provider

    def dispatch_controller_tool(  # type: ignore[override]
        self,
        name: str,
        args: Mapping[str, Any],
        *,
        session_id: str,
        run_id: str = "",
    ) -> dict[str, Any]:
        data = dict(args or {})
        defaults: dict[str, Any] = {}
        if self.defaults_provider is not None:
            try:
                defaults = dict(self.defaults_provider(session_id) or {})
            except Exception:  # noqa: BLE001 - 默认值拿不到不阻断主流程
                defaults = {}

        if name == "devswarm_init_run":
            if not str(data.get("repo_path") or "").strip() and defaults.get("repo_path"):
                data["repo_path"] = defaults["repo_path"]
            if not data.get("dod_commands") and defaults.get("dod_commands"):
                data["dod_commands"] = list(defaults["dod_commands"])
            if not str(data.get("mode") or "").strip() and defaults.get("mode"):
                data["mode"] = defaults["mode"]
            # 奇偶校验：cards 若在 init_run 里给出，也按同一规则补 ownership。
            if isinstance(data.get("cards"), list):
                data["cards"] = [self._fill_card(item, defaults) for item in data["cards"]]
        elif name == "devswarm_lock_contract":
            if isinstance(data.get("cards"), list):
                data["cards"] = [self._fill_card(item, defaults) for item in data["cards"]]
            if not str(data.get("contract_md") or "").strip() and defaults.get("contract_md"):
                data["contract_md"] = defaults["contract_md"]

        result = super().dispatch_controller_tool(name, data, session_id=session_id, run_id=run_id)
        if isinstance(result, Mapping):
            result = dict(result)
            applied = self._applied(name, data, defaults)
            if applied:
                result["defaults_applied"] = applied
        return result

    @staticmethod
    def _fill_card(item: Any, defaults: Mapping[str, Any]) -> Any:
        if not isinstance(item, Mapping):
            return item
        card = dict(item)
        role = str(card.get("role") or "").strip().lower()
        if not card.get("ownership") and role not in {"researcher", "security", "docs"}:
            if defaults.get("ownership"):
                card["ownership"] = list(defaults["ownership"])
        return card

    @staticmethod
    def _applied(name: str, data: Mapping[str, Any], defaults: Mapping[str, Any]) -> list[str]:
        if name == "devswarm_init_run":
            out = []
            if defaults.get("repo_path") and str(data.get("repo_path") or "") == str(defaults["repo_path"]):
                out.append("repo_path")
            if defaults.get("dod_commands") and list(data.get("dod_commands") or []) == list(defaults["dod_commands"]):
                out.append("dod_commands")
            return out
        if name == "devswarm_lock_contract":
            cards = data.get("cards") or []
            if defaults.get("ownership") and any(
                list((card or {}).get("ownership") or []) == list(defaults["ownership"]) for card in cards
            ):
                return ["ownership"]
        return []


class SwarmService:
    """进程级组合根（单例）；非线程安全，只在 uvicorn 单事件循环里使用。"""

    _instance: "SwarmService | None" = None

    @classmethod
    def instance(cls) -> "SwarmService":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    @classmethod
    def reset_instance(cls) -> None:
        """测试用：丢掉单例（下次 ``instance()`` 重新装配）。"""

        cls._instance = None

    def __init__(
        self,
        paths: AppPaths | None = None,
        *,
        db: Any = None,
        gateway: Any = None,
        event_bus: Any = None,
        provider_store: Any = None,
        max_controller_tokens: int = 2048,
    ) -> None:
        self.paths = paths or AppPaths()
        self.db = db or SwarmDB(self.paths.db_path)
        self._gateway = gateway
        self._store = provider_store
        self._bus = event_bus if event_bus is not None else EVENT_BUS
        self._runtime: LocalAgentRuntime | None = None
        self._orchestrator: DevSwarmOrchestrator | None = None
        self._loop: ControllerLoop | None = None
        self._brain: GatewayBrain | None = None
        self._locks: dict[str, asyncio.Lock] = {}
        self.max_controller_tokens = int(max_controller_tokens)
        self.defaults: dict[str, dict[str, Any]] = {}

    # ---------------------------------------------------------------- 配置
    def provider_store(self) -> ProviderStore:
        if self._store is None:
            self._store = ProviderStore(self.paths, vault=DpapiVault(self.paths))
        return self._store

    def _default_route(self) -> tuple[str, str]:
        try:
            configs = [cfg for cfg in self.provider_store().configs() if cfg.id and cfg.enabled]
        except Exception:  # noqa: BLE001 - 配置文件坏了按「未配置」处理
            configs = []
        if not configs:
            return "", ""
        first = configs[0]
        model = str(first.default_model or (first.models[0] if first.models else "") or "")
        return str(first.id), model

    def gateway(self) -> Any:
        if self._gateway is None:
            configs = [cfg for cfg in self.provider_store().configs() if cfg.id]
            if not configs:
                raise ServiceError(
                    "PROVIDER_MISSING",
                    "尚未配置任何模型供应商（先 POST /api/v1/providers 或在配置中心添加）",
                    409,
                )
            self._gateway = LLMGateway(
                configs,
                vault=DpapiVault(self.paths),
                recorder=self._record_llm,
                emit=self._emit,
            )
        return self._gateway

    def _record_llm(self, **row: Any) -> Any:
        payload = {key: value for key, value in row.items() if key in _LLM_ROW_FIELDS}
        try:
            return self.db.add_llm_request(**payload)
        except Exception:  # noqa: BLE001 - 记账失败不能打断对话
            return None

    def _emit(self, event: str, payload: Mapping[str, Any]) -> None:
        """把编排/网关事件发到 WS 总线；未知事件类型安静跳过（不伪造 seq）。"""

        try:
            kind = WsEventType(str(event))
        except ValueError:
            return
        data = dict(payload or {})
        try:
            self._bus.publish(
                WsEventEnvelope(
                    seq=0,
                    ts=time.time(),
                    project_id=str(data.get("project_id") or ""),
                    session_id=str(data.get("session_id") or ""),
                    run_id=str(data.get("run_id") or "") or None,
                    card_id=str(data.get("card_id") or "") or None,
                    actor=str(data.get("actor") or "system"),
                    type=kind,
                    payload=data,
                )
            )
        except Exception:  # noqa: BLE001 - 事件是增强信息，失败不阻断编排
            return

    # ---------------------------------------------------------------- 装配
    def _spec_factory(self, **kwargs: Any) -> WorkerTaskSpec:
        return WorkerTaskSpec(**kwargs)

    def _executor_factory(self, spec: WorkerTaskSpec) -> ToolSandbox:
        executor = ComposedExecutor(cast(Any, [builtin_tools, swarm_tools]))
        profile = default_profile(str(spec.role))
        return ToolSandbox(
            executor,
            self.db,
            workspace_root=str(spec.working_directory),
            role_profile=profile,
            ownership=tuple(spec.ownership_globs or ()),
            session_id=str(spec.session_id),
            run_id=str(spec.run_id),
            card_id=str(spec.card_id),
            orchestrator=self.orchestrator(),
            event_bus=self._bus,
            subagent_id=str(spec.worker_id or ""),
        )

    def runtime(self) -> LocalAgentRuntime:
        if self._runtime is None:
            self._runtime = LocalAgentRuntime(
                self.gateway(),
                db=self.db,
                event_bus=self._bus,
                tool_executor_factory=self._executor_factory,
            )
        return self._runtime

    def orchestrator(self) -> DevSwarmOrchestrator:
        if self._orchestrator is None:
            provider_id, model = self._default_route()
            config = {
                "default_provider": provider_id,
                "default_model": model,
                "default_mode": "collab",
            }
            self._orchestrator = DevSwarmOrchestrator(
                self.db,
                runtime=self.runtime(),
                paths=self.paths,
                spec_factory=self._spec_factory,
                config=config,
                repo_root="",
                evidence_gate=EvidenceGate(self.db),
                verifier_flow=VerifierFlow(
                    self.db,
                    executor=ComposedExecutor(cast(Any, [builtin_tools])),
                ),
                event_sink=self._emit,
            )
        return self._orchestrator

    def brain(self) -> GatewayBrain:
        if self._brain is None:
            provider_id, model = self._default_route()
            self._brain = GatewayBrain(
                self.gateway(),
                provider_id=provider_id,
                model=model,
                max_tokens=self.max_controller_tokens,
            )
        return self._brain

    def controller(self) -> ControllerLoop:
        if self._loop is None:
            provider_id, model = self._default_route()
            self._loop = _DefaultsControllerLoop(
                self.orchestrator(),
                self.runtime(),
                self.db,
                self.paths,
                brain=self.brain(),
                provider_id=provider_id,
                model=model,
                max_rounds=MAX_CONTROLLER_ROUNDS,
                event_sink=self._emit,
                defaults_provider=self.session_defaults,
            )
        return self._loop

    # ---------------------------------------------------------------- 默认值
    def session_defaults(self, session_id: str) -> dict[str, Any]:
        """项目级默认值：worktree 路径 / DoD / ownership / contract。"""

        session = self.db.get_session(session_id)
        if session is None:
            raise ServiceError("SESSION_NOT_FOUND", f"会话 {session_id} 不存在", 404)
        project = self.db.get_project(str(session.get("project_id") or "")) or {}
        root = str(project.get("root_path") or "")
        worktree = str(session.get("worktree_path") or "") or root
        dod = [str(item) for item in (project.get("default_dod_commands") or []) if str(item).strip()]
        if not dod:
            dod = [DEFAULT_DOD]
        return {
            "repo_path": worktree,
            "dod_commands": dod,
            "ownership": ["**"],
            "mode": "collab",
            "contract_md": (
                "## Contract\n"
                f"- 工作目录：{worktree}\n"
                "- 只改本卡 ownership 内的文件；改前先 read_file\n"
                f"- DoD：{' / '.join(dod)} 必须真实 exit 0 才能交卡\n"
            ),
        }

    # ---------------------------------------------------------------- 对外
    def run_lock(self, session_id: str) -> asyncio.Lock:
        key = str(session_id)
        lock = self._locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[key] = lock
        return lock

    async def steer_run(self, session_id: str, text: str, *, card_id: str = "") -> dict[str, Any]:
        """运行中把用户消息当「引导」投给正在跑的 worker（不是开新一轮）。"""

        body = str(text or "").strip()
        if not body:
            raise ServiceError("EMPTY_STEER", "引导内容不能为空", 422)
        if self.db.get_session(session_id) is None:
            raise ServiceError("SESSION_NOT_FOUND", f"会话 {session_id} 不存在", 404)
        payload = SteerPayload(text=body, card_id=str(card_id or ""))
        delivered = await self.runtime().steer_card(session_id, str(card_id or ""), payload)
        return {"ok": delivered > 0, "delivered": delivered, "text": body}

    async def interrupt_run(self, session_id: str, run_id: str) -> dict[str, Any]:
        """停止一轮运行：取消本会话所有在跑的 worker，并把未收口的卡与 run 标为 interrupted。

        只做「停」，不做「回滚」：已改的文件留在 worktree 里，由用户决定合并还是丢弃。
        """

        session = self.db.get_session(session_id)
        if session is None:
            raise ServiceError("SESSION_NOT_FOUND", f"会话 {session_id} 不存在", 404)
        run = self.db.get_run(session_id, run_id)
        if run is None:
            raise ServiceError("RUN_NOT_FOUND", f"运行 {run_id} 不存在", 404)

        cancelled = await self.runtime().cancel_session(session_id)
        stopped: list[str] = []
        for card in self.db.list_cards(session_id, run_id=run_id, limit=10_000):
            status = str(card.get("status") or "")
            if status in {"queued", "contract", "develop", "review", "running", "verifying"}:
                self.db.update_card(
                    session_id,
                    str(card["id"]),
                    status="interrupted",
                    summary=str(card.get("summary") or "") or "已被用户停止",
                )
                stopped.append(str(card["id"]))
        phase = str(run.get("phase") or "")
        if phase not in {"completed", "cancelled", "interrupted"}:
            self.db.update_run(session_id, run_id, phase="interrupted")
            phase = "interrupted"
        self._emit(
            "run.updated",
            {"session_id": session_id, "run_id": run_id, "project_id": str(session.get("project_id") or "")},
        )
        return {
            "ok": True,
            "run_id": run_id,
            "phase": phase,
            "cancelled_workers": cancelled,
            "stopped_cards": stopped,
        }

    async def run_turn(
        self,
        session_id: str,
        content: str,
        *,
        mode: str = "",
        attachments: Sequence[Mapping[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """落 user turn 并驱动一轮 Architect；返回本轮真实结果（不伪造 success）。"""

        text = str(content or "").strip()
        if not text:
            raise ServiceError("EMPTY_TURN", "消息内容不能为空", 422)
        session = self.db.get_session(session_id)
        if session is None:
            raise ServiceError("SESSION_NOT_FOUND", f"会话 {session_id} 不存在", 404)

        # 先装配（缺 Provider/Key 时在落任何 turn 之前就失败，不留半条记录）
        loop = self.controller()
        attachment_rows = [dict(item) for item in (attachments or [])]
        turn_user = self.db.add_chat_turn(
            session_id=session_id,
            role="user",
            content=text,
            attachments=attachment_rows or None,
        )
        started = time.perf_counter()
        async with self.run_lock(session_id):
            turn = await loop.run_turn(session_id, text, mode=(str(mode or "") or None))
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        run_id = turn.run_id or self._latest_run_id(session_id)

        if turn.blocked and not turn.written:
            self.db.add_chat_turn(
                session_id=session_id,
                role="architect",
                run_id=turn.run_id,
                content=f"[blocked: {turn.reason or 'GATE_BLOCKED'}] 本轮未落结论。",
            )
        return {
            "ok": not turn.blocked,
            "session_id": session_id,
            "run_id": run_id,
            "mode": turn.mode,
            "blocked": bool(turn.blocked),
            "reason": turn.reason,
            "rounds": int(turn.rounds),
            "final_text": turn.final_text,
            "turn_id": turn.turn_id,
            "user_turn_id": str(turn_user.get("id") or ""),
            "tool_calls": [
                {"name": call.get("name"), "ok": bool(call.get("ok", True))}
                for call in (turn.tool_calls or [])
            ],
            "elapsed_ms": elapsed_ms,
        }

    def _latest_run_id(self, session_id: str) -> str:
        """本轮工具调用新建了 Run 时，``ControllerTurn.run_id`` 仍是轮前值 → 兜底取最新。"""

        try:
            runs = self.db.list_runs(session_id, limit=1)
        except Exception:  # noqa: BLE001 - 读模型失败不影响本轮结果
            return ""
        return str((runs[0] or {}).get("id") or "") if runs else ""

    def advance(self, session_id: str, run_id: str) -> dict[str, Any]:
        """机械推进（不调模型）：启动 verifier / 收口 review 卡 / 完成 Run。"""

        orchestrator = self.orchestrator()
        result = orchestrator.advance({"run_id": run_id})
        run = result.get("run") or {}
        cards = self.db.list_cards(session_id, run_id=run_id, limit=1000)
        return {
            "ok": True,
            "run_id": run_id,
            "phase": str(run.get("phase") or ""),
            "launched_verifiers": len(result.get("launched_verifiers") or []),
            "completed_now": list(result.get("completed_now") or []),
            "cards": [
                {"id": card["id"], "role": card["role"], "status": card["status"], "title": card["title"]}
                for card in cards
            ],
        }

    async def aclose(self) -> None:
        if self._runtime is not None:
            await self._runtime.shutdown()
        gateway = self._gateway
        if gateway is not None and hasattr(gateway, "aclose"):
            await gateway.aclose()
        try:
            self.db.close()
        except Exception:  # noqa: BLE001 - 关闭失败不影响退出码
            pass
        SwarmService._instance = None
