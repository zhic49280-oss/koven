"""P3-04 总控循环：Architect（#1 档案）在 ``SwarmSession`` 内的多轮 Tool-Calling。

职责与边界（05 P3-04 + 三条红线）：

- **只通过协议驱动子成员**：本模块拿到的 ``runtime`` 是
  :class:`koven.runtime.interfaces.AgentRuntime`；派发/推进全部经
  :class:`~koven.core.orchestrator.KovenOrchestrator`，本文件不出现
  ``subprocess``，也不直接调 LLM（总控的模型流由注入的 ``brain`` 提供，
  生产实现包一层 ``LLMGateway``）。
- **``llm.delta`` 只进内存环形缓冲**：流式分片写 ``deque(maxlen=N)`` +
  可选 WS 事件回调，**不写 SQLite**；收尾才落一条 ``chat_turns``。
- **Wave settled 信号不丢**：每轮与 ``orchestrator.next_wake()`` 竞速；子成员
  完成信号到达时立即把唤醒文案注入下一轮上下文，即使正在等模型也不会被丢弃。
- **账本**：每轮结束把 P3-02 ``llm_requests`` 的**增量**聚合成一条 ``cost_ledger``
  并回写 ``runs.estimated_cost_usd``；``runs`` 表没有 token 列且本步禁止新增迁移，
  因此 token 水位写进 ``chat_turns.token_count`` 并由
  ``orchestrator.token_watermark()`` 以「水位 + 台账」可重算读模型暴露。
- **Anti-Fabrication Gate**：最终回复先核验 ``ev-*`` / 路径；命中编造证据 →
  把可重试提示注回对话，允许总控补调工具后重提；重试耗尽 → ``blocked`` 且
  编造内容**不落库**。
- **模式只读策略表**：审计模式禁止总控派发子成员（``policy_for`` 判定）。
"""

from __future__ import annotations

import json

import asyncio
import inspect
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Callable, Deque, Final, Iterable, Mapping, Optional, Sequence

from koven.core.guards import estimate_tokens_cost_usd
from koven.core.mode_policy import policy_for
from koven.core.orchestrator import KovenOrchestrator, parse_shortcut
from koven.core.token_meter import estimate_text
from koven.core.token_meter import measure as measure_tokens
from koven.runtime.anti_fabrication import AntiFabricationGate, GateResult
from koven.schemas import RunMode
from koven.storage.app_config import streaming_enabled

__all__ = [
    "CONTROLLER_TOOLS",
    "CallableBrain",
    "ControllerBrain",
    "ControllerChunk",
    "ControllerLoop",
    "ControllerTurn",
]


def _first_role(value: Any) -> str:
    """``to_roles`` / ``to_role`` 统一成单个角色名（空值返回空串）。"""

    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (list, tuple)):
        for item in value:
            text = str(item or "").strip()
            if text:
                return text
    return ""


def _call_error(call: Mapping[str, Any]) -> str:
    """从工具调用记录里取失败原因（没有就返回空串）。"""

    result = call.get("result")
    if isinstance(result, Mapping):
        error = result.get("error")
        if error:
            return str(error)[:2000]
    return ""

#: 总控可用的编排/协作工具（对应 P3-06 的 ``swarm_tools``；此处只声明契约）。
CONTROLLER_TOOLS: tuple[dict[str, Any], ...] = (
    {"name": "koven_init_run", "description": "新建 Run", "parameters": {"title": "str", "goal": "str", "mode": "str"}},
    {"name": "koven_lock_contract", "description": "锁契约 + 落卡片", "parameters": {"run_id": "str", "contract_md": "str", "cards": "list"}},
    {"name": "koven_dispatch_wave", "description": "派发一个 wave", "parameters": {"run_id": "str", "wave": "int"}},
    {"name": "koven_advance", "description": "推进 wave（启动 verifier / 收口 Run）", "parameters": {"run_id": "str"}},
    {"name": "koven_card_update", "description": "回写卡片状态/打回", "parameters": {"run_id": "str", "card_id": "str"}},
    {"name": "koven_post_message", "description": "发协作板消息", "parameters": {"run_id": "str", "content": "str", "to_role": "str"}},
    {"name": "koven_status", "description": "查看 Run 状态", "parameters": {"run_id": "str"}},
)

#: 审计模式（只读结论）允许的工具：编排派发一律裁掉。
AUDIT_FORBIDDEN_TOOLS: frozenset[str] = frozenset(
    {"koven_dispatch_wave", "koven_advance", "koven_lock_contract"}
)

MAX_REPLY_CHARS = 24_000


@dataclass(frozen=True)
class ControllerChunk:
    """总控流式分片：``text`` / ``reasoning`` / ``tool_call`` 三类。"""

    text: str = ""
    reasoning: str = ""
    tool_name: str = ""
    tool_args: Mapping[str, Any] = field(default_factory=dict)
    call_id: str = ""
    usage: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "tool_args", dict(self.tool_args or {}))
        object.__setattr__(self, "usage", dict(self.usage or {}))


class ControllerBrain:
    """总控模型流协议（生产 = LLMGateway 适配；测试 = 脚本化替身）。"""

    async def stream(
        self,
        *,
        session_id: str,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]],
    ) -> AsyncIterator[ControllerChunk]:  # pragma: no cover - 协议声明
        raise NotImplementedError


class CallableBrain:
    """把一个 ``async def handler(session_id, messages, tools) -> list[ControllerChunk]``
    包装成 :class:`ControllerBrain`；测试与 CLI 注入用。"""

    def __init__(self, handler: Callable[..., Any]) -> None:
        self._handler = handler
        self.calls: list[dict[str, Any]] = []

    async def stream(
        self,
        *,
        session_id: str,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]],
    ) -> AsyncIterator[ControllerChunk]:
        self.calls.append({"session_id": session_id, "messages": [dict(m) for m in messages], "tools": [dict(t) for t in tools]})
        produced = self._handler(session_id=session_id, messages=messages, tools=tools)
        if inspect.isawaitable(produced):
            produced = await produced
        for chunk in produced or ():
            if isinstance(chunk, ControllerChunk):
                yield chunk
            elif isinstance(chunk, Mapping):
                yield ControllerChunk(**dict(chunk))
            else:  # pragma: no cover - 防御
                raise TypeError(f"Unsupported controller chunk: {chunk!r}")


@dataclass
class ControllerTurn:
    """一轮总控交互的最终产物（可序列化，便于 WS 推送与测试断言）。"""

    session_id: str
    run_id: str = ""
    mode: str = ""
    final_text: str = ""
    rounds: int = 0
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    gate: Optional[GateResult] = None
    blocked: bool = False
    reason: str = ""
    wakes: list[str] = field(default_factory=list)
    ring_preview: str = ""
    turn_id: str = ""
    token_watermark: int = 0
    accounting: dict[str, Any] = field(default_factory=dict)
    written: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "run_id": self.run_id,
            "mode": self.mode,
            "final_text": self.final_text,
            "rounds": self.rounds,
            "tool_calls": list(self.tool_calls),
            "gate": self.gate.to_dict() if self.gate else None,
            "blocked": self.blocked,
            "reason": self.reason,
            "wakes": list(self.wakes),
            "ring_preview": self.ring_preview,
            "turn_id": self.turn_id,
            "token_watermark": self.token_watermark,
            "accounting": dict(self.accounting),
            "written": self.written,
        }


#: 普通模式（chat）的系统提示：一个 agent，没有团队。
CHAT_SYSTEM_PROMPT: Final[str] = (
    "你是 Koven 助手。普通模式没有团队：直接对话回答用户，不建 Run、不拆任务卡、"
    "不派子成员、不谈 DoD 契约或证据编号。需要读文件、查资料、跑命令时用工具；"
    "做不到就直说做不到，不编造结果。回答用中文，先结论。"
)

#: 开发模式（collab）的系统提示：架构师职责。
ARCHITECT_SYSTEM_PROMPT: Final[str] = (
    "你是 Koven 的架构师（#1 档案）。职责：需求对齐、拆解卡片、锁定契约、"
    "派发 wave、按证据验收。禁止直接改代码或跑终端命令；所有执行都派给子成员。"
    "最终回复前必须确保引用的 ev-* 与文件路径都来自本会话真实证据。"
    "用户给出的 DoD 命令必须逐字复制进 contract，禁止改写、简化或替换解释器；也不要自行安装依赖。"
)


def system_prompt_for(agent_mode: str) -> str:
    """按会话的 ``agent_mode`` 选系统提示：``chat`` 是普通助手，其余按架构师。

    真机（2026-12-05）：普通模式里模型自称「Koven 的架构师」并要 DoD/证据——
    因为控制器循环对两种模式共用同一段架构师提示。
    """

    return CHAT_SYSTEM_PROMPT if str(agent_mode or "").strip().lower() == "chat" else ARCHITECT_SYSTEM_PROMPT


class ControllerLoop:
    """驱动 Architect 多轮 Tool-Calling，并把结果收敛进 DB 与 Run 账本。"""

    def __init__(
        self,
        orchestrator: KovenOrchestrator,
        runtime: Any,
        db: Any,
        paths: Any = None,
        *,
        brain: Optional[Any] = None,
        provider_id: str = "",
        model: str = "",
        ring_capacity: int = 512,
        max_rounds: int = 6,
        max_gate_retries: int = 2,
        event_sink: Optional[Callable[[str, Mapping[str, Any]], Any]] = None,
        brain_factory: Optional[Callable[[str, str], Any]] = None,
        config: Optional[Any] = None,
    ) -> None:
        self.orchestrator = orchestrator
        self.runtime = runtime
        self.db = db
        self.paths = paths
        self.brain = brain
        self.provider_id = str(provider_id or "")
        self.model = str(model or "")
        #: 会话级模型选择与默认路由不同时，用它按 ``(provider, model)`` 造临时 brain；
        #: 未注入时保持原行为（永远用 ``self.brain``）。
        self.brain_factory = brain_factory
        self.ring_capacity = int(ring_capacity)
        self.max_rounds = int(max_rounds)
        self.max_gate_retries = int(max_gate_retries)
        self.gate = AntiFabricationGate(db)
        self._event_sink = event_sink
        #: ``streaming.enabled`` 的生效值；False 时只发布每轮完整文本（不发增量）。
        self._streaming = streaming_enabled(config)

        self._ring: Deque[ControllerChunk] = deque(maxlen=self.ring_capacity)
        self._last_llm_request_id = 0
        self.turns: list[ControllerTurn] = []

    # ------------------------------------------------------------------ 公共
    def ring(self) -> tuple[ControllerChunk, ...]:
        """当前内存环形缓冲（只读快照；高频 delta 永不落 SQLite）。"""
        return tuple(self._ring)

    def ring_text(self) -> str:
        return "".join(chunk.text or chunk.reasoning for chunk in self._ring)

    async def run_turn(
        self,
        session_id: str,
        user_text: str,
        *,
        attachments: Sequence[Any] = (),
        run_id: str = "",
        mode: Optional[str] = None,
        route: Optional[tuple[str, str]] = None,
    ) -> ControllerTurn:
        """跑一轮总控：解析快捷指令 → 多轮工具调用 → 门禁 → 落库/记账。

        ``route`` 是本轮真实模型选择 ``(provider_id, model)``：与 ``self.provider_id``
        / ``self.model`` 不同时，用 ``brain_factory`` 造一个临时 brain，只影响本轮。
        """

        if not str(session_id or "").strip():
            raise ValueError("ControllerLoop.run_turn 需要 session_id")
        if self.brain is None:
            raise RuntimeError("ControllerLoop 需要注入 brain（总控模型流），不得在此直接调 LLM")
        brain = self._brain_for_route(route)

        shortcut = parse_shortcut(user_text)
        if shortcut.explicit and shortcut.mode is not None:
            created = self.orchestrator.handle_shortcut(
                user_text, session_id=session_id, session_key=session_id
            )
            run = created.get("run") or {}
            run_id = str(run.get("id") or "")
            mode_value = str(run.get("mode") or shortcut.mode.value)
        else:
            run = self._active_run(session_id)
            run_id = run_id or str((run or {}).get("id") or "")
            mode_value = str(mode or (run or {}).get("mode") or "collab")
        policy = policy_for(mode_value)

        system_context = self._system_context(session_id, user_text)
        messages: list[dict[str, Any]] = [{"role": "system", "content": system_context}]
        user_content = str(user_text or "")
        if attachments:
            user_content += "\n\n[attachments] " + ", ".join(
                f"{getattr(a, 'id', '')}:{getattr(a, 'mime_type', '')}" for a in attachments
            )
        messages.append({"role": "user", "content": user_content})

        tools = [
            tool
            for tool in CONTROLLER_TOOLS
            if policy.mode is not RunMode.audit or tool["name"] not in AUDIT_FORBIDDEN_TOOLS
        ]
        wake_key = self._wake_key(session_id, run)
        turn = ControllerTurn(session_id=session_id, run_id=run_id, mode=mode_value)
        retries = 0
        final_text = ""

        for round_index in range(1, self.max_rounds + 1):
            turn.rounds = round_index
            pending = self.orchestrator.pop_wake(wake_key)
            if pending is not None:
                messages.append({"role": "system", "content": f"[wave settled] {pending.text}"})
                turn.wakes.append(pending.text)

            if round_index >= self.max_rounds:
                # 最后一轮：明确要求收口，避免模型继续调工具把预算打满。
                messages.append(
                    {
                        "role": "system",
                        "content": "这是最后一轮：不要再调用任何工具，直接用一句话给出本轮结论。",
                    }
                )
            chunks, wake = await self._race_round(
                session_id, messages, tools, wake_key, brain=brain
            )
            for chunk in chunks:
                self._ring.append(chunk)
                if self._streaming:
                    self._publish_delta(chunk, session_id)
            if not self._streaming:
                # 非流式：本轮收齐后只发一条完整文本；turn.done / 工具事件不变。
                full_text = "".join(c.text for c in chunks if c.text)
                if full_text:
                    self._publish(
                        "llm.delta",
                        {"session_id": session_id, "delta": full_text, "activity_kind": "thinking"},
                    )
            tool_calls = [c for c in chunks if c.tool_name]
            text = "".join(c.text for c in chunks if c.text)

            if wake is not None:
                # 子成员完成信号打断本轮：注入上下文后继续，信号已被消费但内容保留。
                messages.append({"role": "system", "content": f"[wave settled] {wake.text}"})
                turn.wakes.append(wake.text)
                if tool_calls:
                    assistant_msg = self._assistant_tool_message(chunks, text)
                    if assistant_msg is not None:
                        messages.append(assistant_msg)
                    messages.extend(await self._execute_tools(tool_calls, turn, session_id, run_id))
                if run_id:
                    turn.accounting = self._settle_accounting(session_id, run_id)
                continue

            if tool_calls:
                assistant_msg = self._assistant_tool_message(chunks, text)
                if assistant_msg is not None:
                    messages.append(assistant_msg)
                    turn.kept_assistant_tool_calls = getattr(turn, "kept_assistant_tool_calls", 0) + 1
                messages.extend(await self._execute_tools(tool_calls, turn, session_id, run_id))
                if run_id:
                    turn.accounting = self._settle_accounting(session_id, run_id)
                continue

            candidate = text.strip()
            if not candidate:
                messages.append({"role": "system", "content": "请给出结论或调用工具；不要空回复。"})
                continue
            gate = self.gate.check(session_id=session_id, text=candidate, run_id=run_id)
            turn.gate = gate
            if gate.ok:
                final_text = candidate
                break
            retries += 1
            if retries > self.max_gate_retries:
                turn.blocked = True
                turn.reason = gate.code or "GATE_BLOCKED"
                break
            messages.append({"role": "system", "content": gate.retry_prompt})

        if not final_text and not turn.blocked:
            turn.blocked = True
            turn.reason = "MAX_ROUNDS"
        turn.final_text = final_text[:MAX_REPLY_CHARS]

        if not turn.blocked and final_text:
            turn.written = True
            self._persist_turn(session_id, run_id, turn)
        self.turns.append(turn)
        self._publish("turn.done", {"session_id": session_id, "run_id": run_id, "blocked": turn.blocked})
        return turn

    # ------------------------------------------------------------------ 内部
    def _active_run(self, session_id: str) -> Optional[dict[str, Any]]:
        runs = self.orchestrator.controller_runs(session_id)
        return runs[0] if runs else None

    def _wake_key(self, session_id: str, run: Optional[Mapping[str, Any]]) -> str:
        if run:
            return str(
                run.get("controller_session_key")
                or run.get("controller_session_id")
                or run.get("session_id")
                or session_id
            )
        return str(session_id)

    def _system_context(self, session_id: str, user_text: str) -> str:
        injected = self.orchestrator.pre_llm_call(session_id=session_id, user_message=user_text) or {}
        session = {}
        try:
            session = self.db.get_session(session_id) or {}
        except Exception:  # pragma: no cover - 取不到会话时按开发模式处理（保守）
            session = {}
        base = system_prompt_for(str(session.get("agent_mode") or "chat"))
        from koven.storage.runtime_settings import runtime_shell
        from koven.storage.shell_env import shell_hint

        extra = str(injected.get("context") or "").strip()
        parts = [base, shell_hint(runtime_shell())]
        if extra:
            parts.append(extra)
        return "\n\n".join(parts)

    def _brain_for_route(self, route: Optional[tuple[str, str]]) -> Any:
        """按本轮路由选 brain：与默认路由相同就复用单例，否则临时构造。"""

        if route is None:
            return self.brain
        provider_id, model = (str(route[0] or ""), str(route[1] or ""))
        if provider_id == self.provider_id and model == self.model:
            return self.brain
        if self.brain_factory is None:
            return self.brain
        return self.brain_factory(provider_id, model)

    async def _race_round(
        self,
        session_id: str,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]],
        wake_key: str,
        *,
        brain: Any = None,
    ) -> tuple[list[ControllerChunk], Optional[Any]]:
        """单轮模型流与 ``next_wake`` 竞速：信号到达即中断本轮，绝不丢弃。"""

        turn_task = asyncio.ensure_future(self._collect(session_id, messages, tools, brain=brain))
        wake_task = asyncio.ensure_future(self.orchestrator.next_wake(wake_key))
        done, _pending = await asyncio.wait({turn_task, wake_task}, return_when=asyncio.FIRST_COMPLETED)
        signal = None
        if wake_task in done:
            # 无论本轮是否同时结束，已取出的信号都必须交回调用方（不丢）。
            signal = wake_task.result()
        else:
            wake_task.cancel()
            try:
                await wake_task
            except asyncio.CancelledError:
                pass
            except Exception:  # noqa: BLE001 - 取消等待失败不影响主流程
                pass
        chunks = await turn_task
        return chunks, signal

    async def _collect(
        self,
        session_id: str,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]],
        *,
        brain: Any = None,
    ) -> list[ControllerChunk]:
        out: list[ControllerChunk] = []
        brain = brain or self.brain
        if brain is None:  # pragma: no cover - run_turn 已前置校验
            raise RuntimeError("ControllerLoop 未注入 brain")
        async for chunk in brain.stream(session_id=session_id, messages=messages, tools=tools):
            out.append(chunk)
        return out

    def _assistant_tool_message(self, chunks, text):
        """把本轮模型发起的工具调用还原成 assistant 消息（OpenAI 兼容协议要求）。"""

        calls = []
        for chunk in chunks:
            if not chunk.tool_name:
                continue
            calls.append(
                {
                    "id": str(chunk.call_id or ""),
                    "type": "function",
                    "function": {
                        "name": chunk.tool_name,
                        "arguments": json.dumps(dict(chunk.tool_args), ensure_ascii=False),
                    },
                }
            )
        if not calls:
            return None
        return {"role": "assistant", "content": text or "", "tool_calls": calls}

    async def _execute_tools(
        self,
        chunks: Iterable[ControllerChunk],
        turn: ControllerTurn,
        session_id: str,
        run_id: str,
    ) -> list[dict[str, Any]]:
        messages: list[dict[str, Any]] = []
        for chunk in chunks:
            result = self.dispatch_controller_tool(
                chunk.tool_name, dict(chunk.tool_args), session_id=session_id, run_id=run_id
            )
            turn.tool_calls.append(
                {"name": chunk.tool_name, "args": dict(chunk.tool_args), "ok": bool(result.get("ok", True)), "result": result}
            )
            payload = result.get("text") or result.get("error") or result.get("status") or "ok"
            messages.append(
                {
                    "role": "tool",
                    "name": chunk.tool_name,
                    "call_id": chunk.call_id,
                    "content": str(payload)[:4000],
                }
            )
        return messages

    def dispatch_controller_tool(
        self,
        name: str,
        args: Mapping[str, Any],
        *,
        session_id: str,
        run_id: str = "",
    ) -> dict[str, Any]:
        """总控工具路由：全部转调编排层（不含任何 LLM/子进程调用）。"""

        data = dict(args or {})
        run = self._active_run(session_id)
        mode = str((run or {}).get("mode") or (data.get("mode") or "collab"))
        policy = policy_for(mode)
        if policy.mode is RunMode.audit and name in AUDIT_FORBIDDEN_TOOLS:
            return {
                "ok": False,
                "error": (
                    "AUDIT_MODE_READONLY：审计模式不派子成员、不改编排状态；"
                    "直接把只读结论写给用户，或改用 /swarm 开启实现模式。"
                ),
            }
        rid = str(data.get("run_id") or run_id or (run or {}).get("id") or "")
        try:
            if name == "koven_init_run":
                return {**self.orchestrator.init_run({**data, "session_id": session_id}), "text": "run created"}
            if name == "koven_lock_contract":
                result = self.orchestrator.lock_contract({**data, "run_id": rid})
                return {**result, "text": f"added {len(result.get('added_cards') or [])} cards" if result.get("ok") else result.get("error")}
            if name == "koven_dispatch_wave":
                return {**self.orchestrator.dispatch_wave({**data, "run_id": rid}), "text": "dispatched"}
            if name == "koven_advance":
                return {**self.orchestrator.advance({**data, "run_id": rid}), "text": "advanced"}
            if name == "koven_card_update":
                return {**self.orchestrator.card_update({**data, "run_id": rid}), "text": "card updated"}
            if name == "koven_post_message":
                # 工具 schema 用 body/to_roles，编排层签名是 content/to_role；
                # 两者都接受，且 run_id 只传一次（曾因 **data 重复传参 100% TypeError）。
                posted = self.orchestrator.post_message(
                    session_id=session_id,
                    run_id=rid,
                    kind=str(data.get("kind") or "progress"),
                    content=str(data.get("body") or data.get("content") or ""),
                    to_role=_first_role(data.get("to_roles") if "to_roles" in data else data.get("to_role")),
                    card_id=str(data.get("card_id") or ""),
                    thread_id=str(data.get("thread_id") or ""),
                )
                return {**posted, "text": "message posted"}
            if name == "koven_status":
                return {"ok": True, "status": self.orchestrator.status_text(rid), "text": self.orchestrator.status_text(rid)}
        except Exception as exc:  # noqa: BLE001 - 工具失败必须是结构化结果
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        return {"ok": False, "error": f"未知工具：{name}"}

    def _publish(self, event: str, payload: Mapping[str, Any]) -> None:
        if self._event_sink is None:
            return
        try:
            self._event_sink(event, dict(payload))
        except Exception:  # noqa: BLE001
            pass

    def _publish_delta(self, chunk: ControllerChunk, session_id: str) -> None:
        if self._event_sink is None or not (chunk.text or chunk.reasoning):
            return
        self._publish(
            "llm.delta",
            {
                "session_id": session_id,
                "delta": chunk.text,
                "reasoning": chunk.reasoning,
                "activity_kind": "thinking",
            },
        )

    def _persist_turn(self, session_id: str, run_id: str, turn: ControllerTurn) -> None:
        accounting = self._settle_accounting(session_id, run_id)
        measured = int(accounting.get("token_watermark") or 0) or int(
            measure_tokens(session_id, db=self.db).total_tokens
        )
        # 本轮回复本身也占用上下文：token_count = 会话水位 + 本轮新增文本估算。
        watermark = measured + estimate_text(turn.final_text)
        tool_calls = [
            {
                "name": call["name"],
                "args": call["args"],
                "ok": call["ok"],
                # 失败原因必须落库：否则事后只能看到 ok=false，无法排障。
                "error": _call_error(call),
            }
            for call in turn.tool_calls
        ]
        # 子代理（worker）的工具调用不在 controller 的 turn.tool_calls 里，但执行时
        # 已经落进 tool_execution_logs。按 call_id 补进本轮，页面重载后
        # 「停止后改动仍保留在工作区」提示仍能从 chat_turns.tool_calls_json 读出。
        try:
            tool_calls.extend(self.db.pending_run_tool_calls(session_id, run_id))
        except Exception:  # noqa: BLE001 - 补写失败不能阻断本轮结论落库
            pass
        record = self.db.add_chat_turn(
            session_id=session_id,
            run_id=run_id,
            role="architect",
            content=turn.final_text,
            token_count=int(watermark),
            tool_calls=tool_calls,
        )
        turn.turn_id = str(record.get("id") or "")
        turn.token_watermark = int(watermark)
        turn.accounting = accounting
        turn.ring_preview = self.ring_text()[-200:]

    def _settle_accounting(self, session_id: str, run_id: str) -> dict[str, Any]:
        """把 P3-02 的 ``llm_requests`` 增量聚合成 ``cost_ledger`` 并更新 runs 成本水位。"""

        rows = self.db.list_llm_requests(session_id, limit=10_000)
        fresh = [row for row in rows if int(row.get("id") or 0) > self._last_llm_request_id]
        if fresh:
            self._last_llm_request_id = max(int(row.get("id") or 0) for row in fresh)
        input_tokens = sum(int(row.get("prompt_tokens") or 0) for row in fresh)
        output_tokens = sum(int(row.get("completion_tokens") or 0) for row in fresh)
        cost = 0.0
        for row in fresh:
            cost += float(
                estimate_tokens_cost_usd(
                    str(row.get("model") or ""),
                    int(row.get("prompt_tokens") or 0),
                    int(row.get("completion_tokens") or 0),
                )
            )
        breaker = False
        total_cost = 0.0
        if run_id and fresh:
            outcome = self.orchestrator.record_usage(
                session_id=session_id,
                run_id=run_id,
                model=str(fresh[-1].get("model") if fresh else self.model or ""),
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cost_usd=cost,
            )
            breaker = bool(outcome.get("breaker"))
            total_cost = float(outcome.get("total_cost_usd") or 0.0)
        return {
            "requests": len(fresh),
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cost_usd": round(cost, 6),
            "run_cost_usd": total_cost,
            "breaker": breaker,
            "token_watermark": self.orchestrator.token_watermark(session_id, run_id),
            "ring_size": len(self._ring),
            "settled_at": time.time(),
        }
