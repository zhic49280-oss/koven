"""Harness 内核数据结构（规格 §4.1）。

这里只定义**可序列化、无宿主依赖**的纯数据对象，供 ``loop.py`` / ``executor.py``
/ ``guardrails.py`` 与（未来的）前端事件层共用。任何字段的语义都写进注释，
后续批次的循环实现只认这些类型，不再各自造一份。
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, runtime_checkable

__all__ = [
    "EVENT_NAMES",
    "EventSink",
    "NullEvents",
    "SINK_METHOD_EVENT_NAMES",
    "SinkMethod",
    "RUN_MODES",
    "STOP_REASONS",
    "RunPolicy",
    "ToolCall",
    "ToolOutcome",
    "Turn",
]

#: 允许的运行模式（``chat`` 不在 ``schemas.RunMode`` 里，属于会话级模式）。
RUN_MODES: frozenset[str] = frozenset({"chat", "audit", "collab", "goal", "batch"})

#: ``Turn.stop_reason`` 的合法取值（规格 §4.1 注释）。
STOP_REASONS: frozenset[str] = frozenset(
    {"stop", "tool_calls", "max_turns", "guardrail", "error"}
)

#: 事件名单一事实源：前端/CLI 都订阅这一套（规格 §4.2）。
EVENT_NAMES: tuple[str, ...] = (
    "llm.delta",
    "llm.reasoning",
    "tool.start",
    "tool.result",
    "turn.end",
    "delegation.start",
    "delegation.result",
    "run.blocked",
)

#: ``EventSink`` 方法名 → 对外事件名（单一映射表）。
#:
#: 左边是内核内部调用的方法名（``events.delta(...)``），右边是前端 / WS / CLI
#: 订阅的事件名（``llm.delta``）。两层刻意分开：外部契约以 :data:`EVENT_NAMES`
#: 为准，sink 实现方按这张表转发，改内部方法名不会破坏外部订阅。
#: ``delegation.start`` / ``delegation.result`` 由委派层直接发事件，不经过
#: :class:`EventSink`，因此不在这张表里。
SINK_METHOD_EVENT_NAMES: dict[str, str] = {
    "delta": "llm.delta",
    "reasoning": "llm.reasoning",
    "tool_start": "tool.start",
    "tool_result": "tool.result",
    "turn_end": "turn.end",
    "run_blocked": "run.blocked",
}

#: ``EventSink`` 允许的方法名；``loop._emit`` 用它做静态约束，新增事件必须先
#: 在协议与映射表里登记，避免再次出现「调用了协议上不存在的方法」。
SinkMethod = Literal[
    "delta",
    "reasoning",
    "tool_start",
    "tool_result",
    "turn_end",
    "run_blocked",
]


@dataclass(slots=True)
class ToolCall:
    """模型发起的一次工具调用（参数已解析为 dict）。"""

    id: str
    name: str
    args: dict[str, Any]

    def __post_init__(self) -> None:
        if not str(self.id or "").strip():
            raise ValueError("ToolCall.id 不能为空")
        if not str(self.name or "").strip():
            raise ValueError("ToolCall.name 不能为空")
        if not isinstance(self.args, Mapping):
            raise TypeError("ToolCall.args 必须是 dict/Mapping")
        # 复制一份，避免调用方事后修改影响正在执行的调用。
        self.args = dict(self.args)

    def signature(self) -> str:
        """用于「同参重复调用」判定的稳定签名。

        键排序 + 紧凑分隔符，嵌套结构也能稳定比较；不可序列化对象降级为
        ``str``，宁可多判一次重复，也不让守卫自身崩掉。
        """

        try:
            payload = json.dumps(
                self.args, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str
            )
        except (TypeError, ValueError):  # pragma: no cover - default=str 已兜底
            payload = repr(self.args)
        return f"{self.name}:{payload}"

    def as_openai(self) -> dict[str, Any]:
        """转成 OpenAI 兼容的 assistant ``tool_calls`` 条目。"""

        try:
            arguments = json.dumps(self.args, ensure_ascii=False, sort_keys=True)
        except (TypeError, ValueError):  # pragma: no cover - 正常参数均可序列化
            arguments = "{}"
        return {
            "id": self.id,
            "type": "function",
            "function": {"name": self.name, "arguments": arguments},
        }


@dataclass(slots=True)
class ToolOutcome:
    """一次工具执行结果；``content`` 是已截断、可直接回填给模型的文本。"""

    call: ToolCall
    ok: bool
    content: str
    error_code: str = ""
    meta: dict[str, Any] = field(default_factory=dict)
    duration_ms: int = 0

    def __post_init__(self) -> None:
        self.content = str(self.content or "")
        self.error_code = str(self.error_code or "")
        self.meta = dict(self.meta or {})
        self.duration_ms = max(0, int(self.duration_ms))

    def as_message(self) -> dict[str, Any]:
        """OpenAI ``role=tool`` 消息；错误码始终出现在正文开头，模型看得见。"""

        content = self.content
        if not self.ok and self.error_code and not content.lstrip().startswith("["):
            content = f"[{self.error_code}] {content}"
        return {
            "role": "tool",
            "tool_call_id": self.call.id,
            "name": self.call.name,
            "content": content,
        }


@dataclass(slots=True)
class Turn:
    """一轮模型输出（文本 / 推理 / 工具调用 / usage / 停止原因）。"""

    turn_id: str
    text: str = ""
    reasoning: str = ""
    calls: list[ToolCall] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)
    stop_reason: str = ""  # stop | tool_calls | max_turns | guardrail | error

    def __post_init__(self) -> None:
        if not str(self.turn_id or "").strip():
            raise ValueError("Turn.turn_id 不能为空")
        self.text = str(self.text or "")
        self.reasoning = str(self.reasoning or "")
        self.calls = list(self.calls or [])
        self.usage = {str(k): int(v) for k, v in dict(self.usage or {}).items()}
        if self.stop_reason and self.stop_reason not in STOP_REASONS:
            raise ValueError(
                f"Turn.stop_reason 非法：{self.stop_reason!r}（允许：{sorted(STOP_REASONS)}）"
            )

    @property
    def has_tool_calls(self) -> bool:
        return bool(self.calls)


@dataclass(slots=True)
class RunPolicy:
    """一次 Run 的策略快照（只读语义，循环层据此选择工具与预算）。"""

    role: str = "main"
    mode: str = "chat"  # chat | audit | collab | goal | batch
    max_turns: int = 30
    max_cost_usd: float = 5.0
    allow_writes: bool = True
    tools: frozenset[str] = frozenset()
    system_prompt: str = ""
    ownership: tuple[str, ...] = ()
    #: 规格 §4.2 的伪代码使用 ``policy.model``；放在这里避免循环层再传一份。
    model: str = ""

    def __post_init__(self) -> None:
        self.role = str(self.role or "").strip() or "main"
        self.mode = str(self.mode or "").strip().lower() or "chat"
        if self.mode not in RUN_MODES:
            raise ValueError(f"RunPolicy.mode 非法：{self.mode!r}（允许：{sorted(RUN_MODES)}）")
        if int(self.max_turns) < 1:
            raise ValueError("RunPolicy.max_turns 必须 >= 1")
        if float(self.max_cost_usd) < 0:
            raise ValueError("RunPolicy.max_cost_usd 不能为负")
        self.max_turns = int(self.max_turns)
        self.max_cost_usd = float(self.max_cost_usd)
        self.allow_writes = bool(self.allow_writes)
        self.tools = frozenset(str(name) for name in (self.tools or ()) if str(name).strip())
        self.system_prompt = str(self.system_prompt or "")
        self.ownership = tuple(
            str(glob).strip() for glob in (self.ownership or ()) if str(glob or "").strip()
        )
        self.model = str(self.model or "")

    def allows_tool(self, name: str) -> bool:
        """``tools`` 为空表示「不额外限制」，由角色/模式规则决定。"""

        return True if not self.tools else str(name) in self.tools


@runtime_checkable
class EventSink(Protocol):
    """事件出口协议（规格 §4.2 的事件名）。

    循环 / 执行器只调用下面这些方法；实现方可以是 WebSocket 总线、CLI 打印或
    测试假对象。所有方法允许同步实现，执行器用 ``inspect.isawaitable`` 兼容
    async 版本。

    方法名与对外事件名的映射（以 :data:`SINK_METHOD_EVENT_NAMES` 为准）：

    ==========================  ==================
    sink 方法                   对外事件名
    ==========================  ==================
    ``delta(session_id, text)``  ``llm.delta``
    ``reasoning(id, text)``      ``llm.reasoning``
    ``tool_start(id, call)``     ``tool.start``
    ``tool_result(id, out)``     ``tool.result``
    ``turn_end(id, turn)``       ``turn.end``
    ``run_blocked(id, code, r)`` ``run.blocked``
    ==========================  ==================

    外部事件名保持不变，内部方法名可以独立演进；新增事件必须同时更新
    :data:`EVENT_NAMES` 与 :data:`SINK_METHOD_EVENT_NAMES`。
    """

    def delta(self, session_id: str, text: str) -> Any: ...

    def reasoning(self, session_id: str, text: str) -> Any: ...

    def tool_start(self, session_id: str, call: ToolCall) -> Any: ...

    def tool_result(self, session_id: str, outcome: ToolOutcome) -> Any: ...

    def turn_end(self, session_id: str, turn: Turn) -> Any: ...

    def run_blocked(self, session_id: str, code: str, reason: str) -> Any: ...


class NullEvents:
    """默认空事件出口（headless 测试 / 不需要前端时使用）。"""

    def delta(self, session_id: str, text: str) -> None:  # noqa: ARG002
        return None

    def reasoning(self, session_id: str, text: str) -> None:  # noqa: ARG002
        return None

    def tool_start(self, session_id: str, call: ToolCall) -> None:  # noqa: ARG002
        return None

    def tool_result(self, session_id: str, outcome: ToolOutcome) -> None:  # noqa: ARG002
        return None

    def turn_end(self, session_id: str, turn: Turn) -> None:  # noqa: ARG002
        return None

    def run_blocked(self, session_id: str, code: str, reason: str) -> None:  # noqa: ARG002
        return None
