"""P0-05 测试替身：严格对齐 ``docs/design/01`` §4.2 的 ``AgentRuntime`` 契约。

本模块只被测试使用，但它不是空壳：每个方法都有可观测的真实行为，并由
``tests/test_core_guards_and_skills.py`` 逐个覆盖：

- :class:`FakeAgentRuntime`
  - ``run_controller_turn()`` 记录总控入参并向事件流发射 ``llm.delta`` / ``llm.done``；
  - ``spawn_worker()`` 校验 spec、分配 ``wk_0001`` 句柄、记录 spec 并发射 ``worker.started``；
  - ``steer_worker()``（别名 ``steer``）拒绝未知/终态句柄，其余把 payload 入队；
  - ``cancel_worker()``（别名 ``cancel``）把句柄置 ``cancelled``（幂等，二次返回 ``False``）；
  - ``cancel_session()`` 只取消该会话内仍在跑的句柄；
  - ``subscribe_events()`` / ``drain_events()`` 提供可消费的 ``RuntimeEvent`` 流；
  - ``stream_chat()`` 按预设 chunks 产出 ``text`` / ``reasoning`` / ``tool_call`` 三类分片，
    并同步发射 ``llm.delta`` / ``tool.started``。
- :class:`MemoryVault`：纯内存凭据库（``set`` / ``get`` / ``delete`` / ``mask``），
  只用于单测注入，绝不触碰 DPAPI，也不落盘。

数据类字段顺序、类型与默认值逐字对齐 01 §4.2；``P3-03`` 落地
``dev_swarm/runtime/agent_runtime.py`` 后，本文件的契约镜像应改为从该模块导入，
避免两份契约漂移（见模块底部 ``RUNTIME_CONTRACT_SOURCE``）。
"""

from __future__ import annotations

import asyncio
import time
import types
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Literal, Mapping, Optional, Protocol, Sequence, runtime_checkable

from dev_swarm.roles.registry import BUILT_IN_ROLES

try:  # P3-04：生产 ``AgentRuntime`` 返回的终态（P3-03 已落地）。
    from dev_swarm.runtime.interfaces import WorkerResult as _RuntimeWorkerResult
except Exception:  # pragma: no cover - 仅当分层裁剪掉 runtime 时兜底
    _RuntimeWorkerResult = None  # type: ignore[assignment]

__all__ = [
    "AgentHandle",
    "AgentRuntime",
    "AttachmentRef",
    "FakeAgentRuntime",
    "FakeChunk",
    "MemoryVault",
    "RUNTIME_CONTRACT_SOURCE",
    "RuntimeEvent",
    "SteerPayload",
    "WorkerTaskSpec",
]

RUNTIME_CONTRACT_SOURCE = "docs/design/01_architecture_tech_stack.md#4.2"

_TERMINAL_STATUSES = frozenset({"succeeded", "failed", "cancelled", "timed_out"})
_WORKER_ROLES = frozenset({"developer", "verifier"})
_REASONING_EFFORTS = frozenset({"low", "medium", "high"})


@dataclass(frozen=True)
class AttachmentRef:
    id: str
    mime_type: str              # e.g. "image/png"
    local_path: str             # %LOCALAPPDATA%\DevSwarmDesktop\attachments\...
    width: int = 0
    height: int = 0


@dataclass(frozen=True)
class SteerPayload:
    author: str                 # "user" | "architect"
    text: str
    attachments: tuple[AttachmentRef, ...] = ()
    card_id: str = ""


@dataclass(frozen=True)
class WorkerTaskSpec:
    session_id: str
    run_id: str
    card_id: str
    role: str                   # "researcher" | "frontend" | "backend" | "security" | "docs" | "verifier"
    worker_role: str            # "developer" | "verifier"
    stage: str
    goal: str
    system_context: str         # 由 skill_loader + context_anchor 组装
    working_directory: str      # Git Worktree 路径或只读项目根目录
    ownership_globs: tuple[str, ...]
    provider_id: str
    model: str
    reasoning_effort: Literal["low", "medium", "high"] = "medium"
    allowed_tools: tuple[str, ...] = ()
    mcp_server_ids: tuple[str, ...] = ()
    timeout_seconds: int = 300
    max_turns: int = 40


@dataclass
class AgentHandle:
    handle_id: str              # e.g. "wk_<uuid>"
    session_id: str
    run_id: str
    card_id: str
    role: str
    status: Literal["starting", "running", "succeeded", "failed", "cancelled", "timed_out"]


@dataclass(frozen=True)
class RuntimeEvent:
    seq: int
    ts: float
    project_id: str
    session_id: str
    actor: str                  # "architect" | "researcher" | ... | "system"
    type: str                   # 见 4.7 节统一事件信封契约
    run_id: Optional[str] = None
    card_id: Optional[str] = None
    payload: dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class AgentRuntime(Protocol):
    """01 §4.2 的协议镜像，供 ``isinstance`` 结构校验与签名对照使用。"""

    async def run_controller_turn(
        self,
        *,
        session_id: str,
        user_text: str,
        attachments: tuple[AttachmentRef, ...] = (),
        system_context: str,
        provider_id: str,
        model: str,
        reasoning_effort: str = "high",
    ) -> None:
        ...  # pragma: no cover - 协议声明

    async def spawn_worker(self, spec: WorkerTaskSpec) -> AgentHandle:
        ...  # pragma: no cover - 协议声明

    async def steer_worker(self, handle_id: str, payload: SteerPayload) -> bool:
        ...  # pragma: no cover - 协议声明

    async def cancel_worker(self, handle_id: str, reason: str = "") -> bool:
        ...  # pragma: no cover - 协议声明

    async def cancel_session(self, session_id: str) -> None:
        ...  # pragma: no cover - 协议声明

    def subscribe_events(self, session_id: Optional[str] = None) -> AsyncIterator[RuntimeEvent]:
        ...  # pragma: no cover - 协议声明


@dataclass(frozen=True)
class FakeChunk:
    """脚本化流式分片：``text`` / ``reasoning`` / ``tool_call`` 三类。

    ``stream_chat()`` 同时接受本类实例与 ``{"kind": ..., ...}`` 形式的 dict，
    便于测试里用最少的样板声明脚本。
    """

    kind: Literal["text", "reasoning", "tool_call"]
    text: str = ""
    tool_name: str = ""
    tool_args: dict[str, Any] = field(default_factory=dict)
    call_id: str = ""

    def __post_init__(self) -> None:
        if self.kind not in ("text", "reasoning", "tool_call"):
            raise ValueError(f"Unsupported FakeChunk.kind: {self.kind!r}")
        if self.kind == "tool_call" and not self.tool_name:
            raise ValueError("tool_call chunk requires a tool_name")
        if self.kind in ("text", "reasoning") and not self.text:
            raise ValueError(f"{self.kind} chunk requires non-empty text")

    def to_event(self) -> tuple[str, dict[str, Any]]:
        """Map a chunk onto the unified WS envelope ``(type, payload)``."""
        if self.kind == "tool_call":
            return "tool.started", {
                "tool_name": self.tool_name,
                "args": dict(self.tool_args),
                "call_id": self.call_id,
            }
        if self.kind == "reasoning":
            return "llm.delta", {"delta": "", "reasoning": self.text, "activity_kind": "thinking"}
        return "llm.delta", {"delta": self.text, "activity_kind": "thinking"}


class FakeAgentRuntime:
    """Deterministic, side-effect-free stand-in for the real ``AgentRuntime``.

    Nothing here touches the network, subprocesses or disk: the class records what
    the orchestrator asked for, emits the events the real runtime would emit, and
    replays whatever scripted chunks the test installed.
    """

    def __init__(self, project_id: str = "proj-p0-05", *, clock: Optional[Any] = None) -> None:
        self.project_id = project_id
        self._clock = clock or time.time
        self.specs: list[WorkerTaskSpec] = []
        self.handles: dict[str, AgentHandle] = {}
        self.steer_queues: dict[str, list[SteerPayload]] = {}
        self.controller_turns: list[dict[str, Any]] = []
        self.cancelled_sessions: list[str] = []
        self.events: list[RuntimeEvent] = []
        self._scripts: dict[str, tuple[FakeChunk, ...]] = {}
        #: P3-04：生产协议 ``run(spec)`` 的记录与结果脚本（key = card_id / role / "*"）。
        self.run_specs: list[Any] = []
        self.results: list[Any] = []
        self._result_scripts: dict[str, Any] = {}
        self.production_steers: list[tuple[str, Any]] = []
        self._seq = 0
        self._cursor = 0
        self._events_closed = False

    # ------------------------------------------------------------------ helpers
    def script(self, key: str, chunks: Sequence[FakeChunk | Mapping[str, Any]]) -> None:
        """Install a chunk script for *key* (a handle id, a role id, or ``"default"``)."""
        self._scripts[key] = tuple(self._coerce_chunk(chunk) for chunk in chunks)

    def emit(
        self,
        event_type: str,
        *,
        session_id: str = "",
        actor: str = "system",
        run_id: Optional[str] = None,
        card_id: Optional[str] = None,
        payload: Optional[Mapping[str, Any]] = None,
    ) -> RuntimeEvent:
        self._seq += 1
        event = RuntimeEvent(
            seq=self._seq,
            ts=float(self._clock()),
            project_id=self.project_id,
            session_id=session_id,
            actor=actor,
            type=event_type,
            run_id=run_id,
            card_id=card_id,
            payload=dict(payload or {}),
        )
        self.events.append(event)
        return event

    def handle(self, handle_id: str) -> Optional[AgentHandle]:
        return self.handles.get(handle_id)

    def drain_steers(self, handle_id: str) -> list[SteerPayload]:
        return list(self.steer_queues.get(handle_id, ()))

    def drain_events(self, session_id: Optional[str] = None) -> list[RuntimeEvent]:
        """Return and consume already-emitted events (optionally filtered by session)."""
        out = [ev for ev in self.events if session_id is None or ev.session_id == session_id]
        self.events = [ev for ev in self.events if not (session_id is None or ev.session_id == session_id)]
        self._cursor = 0
        return out

    def close_event_stream(self) -> None:
        self._events_closed = True

    # ------------------------------------------------------- AgentRuntime protocol
    async def run_controller_turn(
        self,
        *,
        session_id: str,
        user_text: str,
        attachments: tuple[AttachmentRef, ...] = (),
        system_context: str,
        provider_id: str,
        model: str,
        reasoning_effort: str = "high",
    ) -> None:
        if not str(session_id or "").strip():
            raise ValueError("run_controller_turn requires a session_id")
        if not str(user_text or "").strip():
            raise ValueError("run_controller_turn requires user_text")
        if reasoning_effort not in _REASONING_EFFORTS:
            raise ValueError(f"Unsupported reasoning_effort: {reasoning_effort!r}")

        record = {
            "session_id": session_id,
            "user_text": user_text,
            "attachments": tuple(attachments),
            "system_context": system_context,
            "provider_id": provider_id,
            "model": model,
            "reasoning_effort": reasoning_effort,
        }
        self.controller_turns.append(record)
        self.emit(
            "llm.delta",
            session_id=session_id,
            actor="architect",
            payload={"delta": user_text, "activity_kind": "thinking"},
        )
        self.emit(
            "llm.done",
            session_id=session_id,
            actor="architect",
            payload={"turns": len(self.controller_turns), "attachments": len(attachments)},
        )

    async def spawn_worker(self, spec: WorkerTaskSpec) -> AgentHandle:
        self._validate_spec(spec)
        handle_id = f"wk_{len(self.handles) + 1:04d}"
        handle = AgentHandle(
            handle_id=handle_id,
            session_id=spec.session_id,
            run_id=spec.run_id,
            card_id=spec.card_id,
            role=spec.role,
            status="running",
        )
        self.specs.append(spec)
        self.handles[handle_id] = handle
        self.steer_queues[handle_id] = []
        self.emit(
            "worker.started",
            session_id=spec.session_id,
            actor=spec.role,
            run_id=spec.run_id,
            card_id=spec.card_id,
            payload={"handle_id": handle_id, "worker_role": spec.worker_role, "model": spec.model},
        )
        return handle

    async def steer_worker(self, handle_id: str, payload: SteerPayload) -> bool:
        if not (isinstance(payload, SteerPayload) or (hasattr(payload, "text") and hasattr(payload, "author"))):
            raise TypeError("steer_worker expects a SteerPayload")
        handle = self.handles.get(handle_id)
        if handle is None or handle.status in _TERMINAL_STATUSES:
            return False
        self.steer_queues[handle_id].append(payload)  # type: ignore[arg-type]
        self.production_steers.append((handle_id, payload))
        self.emit(
            "worker.steer",
            session_id=handle.session_id,
            actor="user",
            run_id=handle.run_id,
            card_id=payload.card_id or handle.card_id,
            payload={"handle_id": handle_id, "author": payload.author, "attachments": len(payload.attachments)},
        )
        return True

    async def cancel_worker(self, handle_id: str, reason: str = "") -> bool:
        handle = self.handles.get(handle_id)
        if handle is None or handle.status in _TERMINAL_STATUSES:
            return False
        handle.status = "cancelled"
        self.emit(
            "worker.cancelled",
            session_id=handle.session_id,
            actor="system",
            run_id=handle.run_id,
            card_id=handle.card_id,
            payload={"handle_id": handle_id, "reason": reason},
        )
        return True

    async def cancel_session(self, session_id: str) -> None:
        self.cancelled_sessions.append(session_id)
        for handle_id, handle in self.handles.items():
            if handle.session_id == session_id and handle.status not in _TERMINAL_STATUSES:
                await self.cancel_worker(handle_id, reason=f"session {session_id} cancelled")
        self.emit("session.cancelled", session_id=session_id, actor="system", payload={})

    def subscribe_events(self, session_id: Optional[str] = None) -> AsyncIterator[RuntimeEvent]:
        async def _iterate() -> AsyncIterator[RuntimeEvent]:
            while True:
                while self._cursor < len(self.events):
                    event = self.events[self._cursor]
                    self._cursor += 1
                    if session_id is None or event.session_id == session_id:
                        yield event
                if self._events_closed:
                    return
                await asyncio.sleep(0)

        return _iterate()

    # 交付物命名要求的短别名：与协议方法完全同一实现，避免双份行为。
    steer = steer_worker
    cancel = cancel_worker

    # ------------------------------------------------- P3-04 生产协议 run(spec)
    def set_result(self, key: str, result: Any) -> None:
        """为某个 ``card_id`` / ``role`` / ``"*"`` 预置生产协议 ``run()`` 的终态。"""

        self._result_scripts[str(key)] = result

    async def run(self, spec: Any) -> Any:
        """实现生产 :class:`dev_swarm.runtime.interfaces.AgentRuntime` 的 ``run``。

        记录 spec、发射 ``worker.started/finished``，并按 ``set_result`` 预置返回
        ``WorkerResult``（默认成功）。难度点被保留：``await asyncio.sleep(0)`` 让
        编排层的并发/唤醒竞速真的发生。
        """

        for name in ("session_id", "run_id", "card_id", "role", "goal", "working_directory"):
            if not str(getattr(spec, name, "") or "").strip():
                raise ValueError(f"WorkerTaskSpec.{name} must be non-empty")
        self.run_specs.append(spec)
        card_id = str(getattr(spec, "card_id", ""))
        role = str(getattr(spec, "role", ""))
        worker_role = str(getattr(spec, "worker_role", "") or "")
        worker_id = str(getattr(spec, "worker_id", "") or f"wk_{len(self.run_specs):04d}")
        handle = AgentHandle(
            handle_id=worker_id,
            session_id=str(getattr(spec, "session_id", "")),
            run_id=str(getattr(spec, "run_id", "")),
            card_id=card_id,
            role=role,
            status="running",
        )
        self.handles.setdefault(worker_id, handle)
        self.steer_queues.setdefault(worker_id, [])
        self.emit(
            "worker.started",
            session_id=handle.session_id,
            actor=role or "worker",
            run_id=handle.run_id,
            card_id=card_id,
            payload={"handle_id": worker_id, "worker_role": getattr(spec, "worker_role", "")},
        )
        await asyncio.sleep(0)
        result = (
            self._result_scripts.get(card_id)
            or self._result_scripts.get(worker_role)
            or self._result_scripts.get(role)
            or self._result_scripts.get("*")
        )
        if result is None:
            result = self._default_result(spec)
        handle.status = str(getattr(result, "status", "succeeded"))  # type: ignore[assignment]
        self.results.append(result)
        self.emit(
            "worker.finished",
            session_id=handle.session_id,
            actor=role or "worker",
            run_id=handle.run_id,
            card_id=card_id,
            payload={
                "handle_id": worker_id,
                "status": str(getattr(result, "status", "")),
                "turns": int(getattr(result, "turns", 0) or 0),
                "output": str(getattr(result, "output", ""))[:500],
            },
        )
        return result

    @staticmethod
    def _default_result(spec: Any) -> Any:
        payload = {
            "status": "succeeded",
            "turns": 1,
            "tokens": 32,
            "output": f"{getattr(spec, 'role', 'worker')} 完成：{getattr(spec, 'goal', '')}",
        }
        if _RuntimeWorkerResult is not None:
            return _RuntimeWorkerResult(**payload)
        return types.SimpleNamespace(**payload)

    # ------------------------------------------------------------- scripted stream
    async def stream_chat(
        self,
        *,
        handle_id: str = "",
        prompt: str = "",
        script: Optional[Sequence[FakeChunk | Mapping[str, Any]]] = None,
    ) -> AsyncIterator[FakeChunk]:
        """Yield the scripted chunks for *handle_id* (falling back to ``"default"``).

        Every chunk is mirrored into the runtime event stream exactly once, so tests
        can assert both the model-facing stream and the WS-facing events.
        """
        handle = self.handles.get(handle_id)
        if script is not None:
            chunks = tuple(self._coerce_chunk(chunk) for chunk in script)
        else:
            chunks = self._scripts.get(handle_id) or self._scripts.get("default") or ()
        if not chunks and not handle_id:
            raise ValueError("stream_chat needs a handle_id, a script, or a 'default' script")

        actor = handle.role if handle is not None else "architect"
        session_id = handle.session_id if handle is not None else ""
        run_id = handle.run_id if handle is not None else None
        card_id = handle.card_id if handle is not None else None

        for chunk in chunks:
            event_type, payload = chunk.to_event()
            payload["prompt"] = prompt
            self.emit(
                event_type,
                session_id=session_id,
                actor=actor,
                run_id=run_id,
                card_id=card_id,
                payload=payload,
            )
            yield chunk

        self.emit(
            "llm.done",
            session_id=session_id,
            actor=actor,
            run_id=run_id,
            card_id=card_id,
            payload={"chunks": len(chunks), "prompt": prompt},
        )

    # -------------------------------------------------------------------- private
    @staticmethod
    def _coerce_chunk(chunk: FakeChunk | Mapping[str, Any]) -> FakeChunk:
        if isinstance(chunk, FakeChunk):
            return chunk
        if isinstance(chunk, Mapping):
            return FakeChunk(**dict(chunk))
        raise TypeError(f"Unsupported chunk: {chunk!r}")

    @staticmethod
    def _validate_spec(spec: WorkerTaskSpec) -> None:
        if not isinstance(spec, WorkerTaskSpec):
            raise TypeError("spawn_worker expects a WorkerTaskSpec")
        for name in ("session_id", "run_id", "card_id", "role", "goal", "working_directory"):
            if not str(getattr(spec, name) or "").strip():
                raise ValueError(f"WorkerTaskSpec.{name} must be non-empty")
        if spec.role not in BUILT_IN_ROLES:
            raise ValueError(f"Unknown worker role: {spec.role!r}")
        if spec.worker_role not in _WORKER_ROLES:
            raise ValueError(f"Unsupported worker_role: {spec.worker_role!r}")
        if spec.reasoning_effort not in _REASONING_EFFORTS:
            raise ValueError(f"Unsupported reasoning_effort: {spec.reasoning_effort!r}")
        if int(spec.timeout_seconds) <= 0:
            raise ValueError("WorkerTaskSpec.timeout_seconds must be > 0")
        if int(spec.max_turns) <= 0:
            raise ValueError("WorkerTaskSpec.max_turns must be > 0")


class MemoryVault:
    """In-memory stand-in for the DPAPI vault (tests must never touch real secrets)."""

    def __init__(self) -> None:
        self._secrets: dict[str, str] = {}

    def set(self, key: str, value: str) -> None:
        clean_key = str(key or "").strip()
        if not clean_key:
            raise ValueError("MemoryVault key must be non-empty")
        if not isinstance(value, str) or not value:
            raise ValueError("MemoryVault value must be a non-empty str")
        self._secrets[clean_key] = value

    def get(self, key: str) -> str:
        try:
            return self._secrets[str(key)]
        except KeyError as exc:
            raise KeyError(f"Unknown vault key: {key!r}") from exc

    def delete(self, key: str) -> bool:
        return self._secrets.pop(str(key), None) is not None

    def has(self, key: str) -> bool:
        return str(key) in self._secrets

    def keys(self) -> tuple[str, ...]:
        return tuple(sorted(self._secrets))

    def mask(self, key: str) -> str:
        """Return the UI-safe mask (``sk-****a9f2``) without exposing the secret."""
        return mask_secret(self.get(key))

    def __len__(self) -> int:
        return len(self._secrets)


def mask_secret(value: str) -> str:
    """Mask a credential for API payloads: keep 3 leading + 4 trailing chars."""
    secret = str(value or "")
    if not secret:
        return ""
    if len(secret) <= 8:
        return "*" * len(secret)
    return f"{secret[:3]}****{secret[-4:]}"


def new_attachment(index: int = 1) -> AttachmentRef:
    """Convenience factory keeping attachment ids deterministic in tests."""
    return AttachmentRef(
        id=f"att_{index:04d}",
        mime_type="image/png",
        local_path=f"E:/tmp/attachments/att_{index:04d}.png",
        width=640,
        height=480,
    )
