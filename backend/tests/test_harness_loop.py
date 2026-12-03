"""``harness/loop.py`` 主循环回归测试（规格 §4.2）。

用**脚本化的假 brain** 驱动 ``run_turn``，只验证循环本身的收口语义，不联网、
不碰真实工具注册表执行：

1. 纯文本：模型不再给工具调用 → ``stop``，messages 不被追加；
2. 工具往返一轮：assistant ``tool_calls`` + ``role=tool`` 结果按序回填，
   第二轮文本才是最终答复 → ``stop``；
3. ``max_turns`` 收口：守卫同步到上限 → ``max_turns`` + ``run.blocked``；
4. 守卫不同步 policy 时的兜底：循环自己按 ``index >= max_turns`` 收口。

真实签名（与最初设想有差异，测试按仓库实际为准）::

    async def run_turn(*, session_id, messages, policy, brain, executor,
                       guardrails, events=None, memory=None) -> AgentTurn

即：全关键字参数、必须显式给 ``session_id`` 与 ``RunPolicy``；``executor`` 只要求
``async run_all(session_id, calls, policy, events, guard)``；``guardrails`` 只要求
``reset/after_turn/should_stop``（执行器另用 ``pre_call``）。
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterable
from typing import Any, get_args

import pytest

from dev_swarm.harness.guardrails import MAX_TURNS, Guardrails
from dev_swarm.harness.loop import AgentTurn, run_turn
from dev_swarm.harness.types import (
    EVENT_NAMES,
    SINK_METHOD_EVENT_NAMES,
    EventSink,
    NullEvents,
    RunPolicy,
    SinkMethod,
    ToolCall,
    ToolOutcome,
)

SESSION_ID = "sess-test-1"


# ---------------------------------------------------------------------------
# 假件：brain / executor / guardrails / events
# ---------------------------------------------------------------------------
class ScriptedBrain:
    """按脚本逐轮吐块的假模型。

    ``script`` 每个元素是一轮的块列表；一轮吐完即 ``stream`` 结束，循环进入下一轮
    （或收口）。记录每次调用收到的 ``messages``（system 视图）与 ``tools``，方便
    断言「循环到底把什么喂回给模型」。
    """

    def __init__(self, script: Iterable[list[Any]]) -> None:
        self._script: list[list[Any]] = [list(turn) for turn in script]
        self.calls: list[tuple[list[dict[str, Any]], list[dict[str, Any]]]] = []
        self.cost_so_far = 0.0

    async def stream(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> AsyncIterator[Any]:
        self.calls.append(([dict(message) for message in messages], list(tools)))
        if not self._script:
            # 脚本耗尽还来要：给个空文本，让循环按「模型没话说」收口。
            yield {"kind": "text", "text": ""}
            return
        for chunk in self._script.pop(0):
            yield chunk


class FakeExecutor:
    """只要求 ``async run_all(...)`` 的假执行器；回填 ``role=tool`` 消息。"""

    def __init__(self, content: str | None = None) -> None:
        self.batches: list[list[str]] = []
        self._content = content

    async def run_all(
        self,
        session_id: str,
        calls: list[ToolCall] | tuple[ToolCall, ...],
        policy: RunPolicy,
        events: Any = None,
        guard: Any = None,
    ) -> list[dict[str, Any]]:
        call_list = list(calls)
        self.batches.append([call.name for call in call_list])
        messages: list[dict[str, Any]] = []
        for call in call_list:
            text = self._content or f"{call.name} ok"
            messages.append(ToolOutcome(call=call, ok=True, content=text).as_message())
        return messages


class SilentGuard:
    """永不停机的守卫：用于验证「守卫不同步 policy」时的循环兜底。"""

    def __init__(self) -> None:
        self.turns = 0
        self.stop_code = ""

    def reset(self) -> None:
        self.turns = 0
        self.stop_code = ""

    def pre_call(self, call: ToolCall) -> None:  # noqa: ARG002 - 只需存在
        return None

    def after_turn(self, turn: Any, total_cost_usd: float = 0.0) -> None:  # noqa: ARG002
        self.turns += 1

    def should_stop(self) -> None:
        return None


class RecordingEvents:
    """记录事件顺序的事件出口（同步实现，循环会用 isawaitable 兼容）。"""

    def __init__(self) -> None:
        self.events: list[tuple[str, tuple[Any, ...]]] = []

    def delta(self, session_id: str, text: str) -> None:
        self.events.append(("delta", (session_id, text)))

    def reasoning(self, session_id: str, text: str) -> None:
        self.events.append(("reasoning", (session_id, text)))

    def tool_start(self, session_id: str, call: ToolCall) -> None:
        self.events.append(("tool_start", (session_id, call)))

    def tool_result(self, session_id: str, outcome: ToolOutcome) -> None:
        self.events.append(("tool_result", (session_id, outcome)))

    def turn_end(self, session_id: str, turn: Any) -> None:
        self.events.append(("turn_end", (session_id, turn)))

    def run_blocked(self, session_id: str, code: str, reason: str) -> None:
        self.events.append(("run_blocked", (session_id, code, reason)))

    def names(self) -> list[str]:
        return [name for name, _ in self.events]

    def codes(self) -> list[str]:
        return [args[1] for name, args in self.events if name == "run_blocked"]


# ---------------------------------------------------------------------------
# 0. 事件契约：sink 方法 ↔ 对外事件名
# ---------------------------------------------------------------------------
def test_event_sink_contract_maps_to_public_event_names() -> None:
    """内部 sink 方法与外部事件名一一对应，且默认实现满足协议。"""

    expected = {
        "delta": "llm.delta",
        "reasoning": "llm.reasoning",
        "tool_start": "tool.start",
        "tool_result": "tool.result",
        "turn_end": "turn.end",
        "run_blocked": "run.blocked",
    }
    # 映射表就是唯一事实源：改名/加事件必须先改这里，再改 Protocol。
    assert SINK_METHOD_EVENT_NAMES == expected
    # 六个 sink 方法都被 Literal 约束住，loop._emit 不可能再传未定义方法名。
    assert set(get_args(SinkMethod)) == set(expected)
    # 外部事件名保持不变（delegation.* 不由 EventSink 发，故排除）。
    assert set(expected.values()) <= set(EVENT_NAMES)
    # 结构性兼容：默认空实现与测试记录器都能直接当 EventSink 用。
    assert isinstance(NullEvents(), EventSink)
    assert isinstance(RecordingEvents(), EventSink)


def _text(text: str) -> dict[str, Any]:
    return {"kind": "text", "text": text}


def _tool_call(call_id: str, name: str, **args: Any) -> dict[str, Any]:
    return {"kind": "tool_call", "tool_call": ToolCall(id=call_id, name=name, args=dict(args))}


def _user_messages() -> list[dict[str, Any]]:
    return [{"role": "user", "content": "把 README 里的待办条目列出来"}]


# ---------------------------------------------------------------------------
# 1. 纯文本收口
# ---------------------------------------------------------------------------
async def test_run_turn_text_only_finishes_with_stop() -> None:
    brain = ScriptedBrain(
        [
            [
                _text("先看结论："),
                {"kind": "reasoning", "reasoning": "整理条目"},
                _text("共 3 条待办。"),
                {"kind": "usage", "usage": {"prompt_tokens": 11, "completion_tokens": 7}},
            ]
        ]
    )
    executor = FakeExecutor()
    guard = Guardrails(RunPolicy(max_turns=5))
    events = RecordingEvents()
    messages = _user_messages()

    result = await run_turn(
        session_id=SESSION_ID,
        messages=messages,
        policy=RunPolicy(max_turns=5),
        brain=brain,
        executor=executor,
        guardrails=guard,
        events=events,
    )

    assert isinstance(result, AgentTurn)
    assert result.turn_index == 1
    assert result.stop_reason == "stop"
    assert result.text == "先看结论：共 3 条待办。"
    # 单轮：text 不变，text_parts 就是该轮文本（同一轮的多个文本块先合并）。
    assert result.text_parts == ["先看结论：共 3 条待办。"]
    assert result.joined_text == "先看结论：共 3 条待办。"
    assert result.reasoning == "整理条目"
    assert result.calls == []
    assert result.has_tool_calls is False
    assert result.usage == {"prompt_tokens": 11, "completion_tokens": 7}

    # 没有工具调用就不该动 messages，也不该调执行器。
    assert messages == _user_messages()
    assert executor.batches == []

    # 事件顺序：逐块 delta/reasoning → 一次 turn_end；没有 run_blocked。
    assert events.names() == ["delta", "reasoning", "delta", "turn_end"]
    assert events.codes() == []
    assert events.events[0] == ("delta", (SESSION_ID, "先看结论："))

    # system prompt 是「视图」：喂给模型的第一条是 system，但没写回 messages。
    first_context = brain.calls[0][0]
    assert first_context[0]["role"] == "system"
    assert first_context[-1] == {"role": "user", "content": "把 README 里的待办条目列出来"}
    assert all(message["role"] != "system" for message in messages)


# ---------------------------------------------------------------------------
# 2. 工具往返一轮
# ---------------------------------------------------------------------------
async def test_run_turn_executes_one_tool_round_trip() -> None:
    brain = ScriptedBrain(
        [
            [_text("我先读一下文件。"), _tool_call("call_1", "read_file", path="README.md")],
            [_text("文件里共 3 条待办：A/B/C。")],
        ]
    )
    executor = FakeExecutor(content="1. A\n2. B\n3. C")
    guard = Guardrails(RunPolicy(max_turns=5))
    events = RecordingEvents()
    messages = _user_messages()

    result = await run_turn(
        session_id=SESSION_ID,
        messages=messages,
        policy=RunPolicy(max_turns=5),
        brain=brain,
        executor=executor,
        guardrails=guard,
        events=events,
    )

    # 最终答复来自第二轮：返回值只保留**最后一轮**的文本（不是累积）。
    assert result.turn_index == 2
    assert result.stop_reason == "stop"
    assert result.text == "文件里共 3 条待办：A/B/C。"
    # 多轮：每轮非空文本都保留，joined_text 才是完整答复。
    assert result.text_parts == ["我先读一下文件。", "文件里共 3 条待办：A/B/C。"]
    assert result.joined_text == "我先读一下文件。\n\n文件里共 3 条待办：A/B/C。"

    # 执行器只被调一次，且拿到的是模型那一轮的全部调用。
    assert executor.batches == [["read_file"]]

    # messages 被原地追加：user → assistant(tool_calls) → tool。
    assert [message["role"] for message in messages] == ["user", "assistant", "tool"]
    assistant = messages[1]
    assert assistant["content"] == "我先读一下文件。"
    assert assistant["tool_calls"][0]["id"] == "call_1"
    assert assistant["tool_calls"][0]["function"]["name"] == "read_file"
    assert assistant["tool_calls"][0]["function"]["arguments"] == '{"path": "README.md"}'
    tool_message = messages[2]
    assert tool_message["tool_call_id"] == "call_1"
    assert tool_message["name"] == "read_file"
    assert tool_message["content"] == "1. A\n2. B\n3. C"

    # 第二轮确实看到了工具结果（system 视图 + 原 messages）。
    second_context = brain.calls[1][0]
    assert second_context[0]["role"] == "system"
    assert second_context[-1]["role"] == "tool"
    assert second_context[-1]["tool_call_id"] == "call_1"
    assert len(brain.calls) == 2

    # 两轮各一次 turn_end；没有触发守卫 → 无 run_blocked。
    assert events.names().count("turn_end") == 2
    assert events.codes() == []


# ---------------------------------------------------------------------------
# 2b. 空文本轮次不进 text_parts，拼接不产生空行
# ---------------------------------------------------------------------------
async def test_run_turn_skips_empty_text_parts_when_joining() -> None:
    brain = ScriptedBrain(
        [
            [_text(""), _text("   \n "), _tool_call("call_1", "read_file", path="README.md")],
            [_text("最终：A/B/C。")],
        ]
    )
    events = RecordingEvents()

    result = await run_turn(
        session_id=SESSION_ID,
        messages=_user_messages(),
        policy=RunPolicy(max_turns=5),
        brain=brain,
        executor=FakeExecutor(content="1. A\n2. B\n3. C"),
        guardrails=Guardrails(RunPolicy(max_turns=5)),
        events=events,
    )

    # 空白轮次被剔除；text 仍是最后一轮文本。
    assert result.text == "最终：A/B/C。"
    assert result.text_parts == ["最终：A/B/C。"]
    assert result.joined_text == "最终：A/B/C。"
    # 拼接结果既没有开头/结尾空行，也没有连续三个换行。
    assert not result.joined_text.startswith("\n")
    assert not result.joined_text.endswith("\n")
    assert "\n\n\n" not in result.joined_text


# ---------------------------------------------------------------------------
# 2c. 最后一轮只有工具调用时，text 回退为全部轮次的拼接文本
# ---------------------------------------------------------------------------
async def test_run_turn_falls_back_to_joined_text_when_last_turn_is_empty() -> None:
    brain = ScriptedBrain(
        [
            [_text("先查日志。"), _tool_call("call_1", "read_file", path="app.log")],
            [_tool_call("call_2", "read_file", path="README.md")],
        ]
    )
    policy = RunPolicy(max_turns=2)

    result = await run_turn(
        session_id=SESSION_ID,
        messages=_user_messages(),
        policy=policy,
        brain=brain,
        executor=FakeExecutor(),
        guardrails=Guardrails(policy),
        events=RecordingEvents(),
    )

    # 最后一轮没正文、但仍发起了工具调用 → text 不能是空串，回退为拼接文本。
    assert result.stop_reason == "max_turns"
    assert result.turn_index == 2
    assert result.calls[0].name == "read_file"
    assert result.text == "先查日志。"
    assert result.text_parts == ["先查日志。"]
    assert result.joined_text == result.text


# ---------------------------------------------------------------------------
# 2e. 有序片段：正文与工具调用按真实输出顺序交错
# ---------------------------------------------------------------------------
async def test_run_turn_records_segments_in_true_order() -> None:
    brain = ScriptedBrain(
        [
            [
                _text("我先读一下 README。"),
                _tool_call("call_1", "read_file", path="README.md"),
                _text("再查一下日志。"),
                _tool_call("call_2", "read_file", path="app.log"),
            ],
            [_text("结论：A/B/C。")],
        ]
    )

    result = await run_turn(
        session_id=SESSION_ID,
        messages=_user_messages(),
        policy=RunPolicy(max_turns=5),
        brain=brain,
        executor=FakeExecutor(),
        guardrails=Guardrails(RunPolicy(max_turns=5)),
        events=RecordingEvents(),
    )

    # 连续正文合并成一段；工具调用保留它在正文之间的真实位置。
    assert result.segments == [
        {"kind": "text", "text": "我先读一下 README。"},
        {"kind": "tool", "name": "read_file", "call_id": "call_1"},
        {"kind": "text", "text": "再查一下日志。"},
        {"kind": "tool", "name": "read_file", "call_id": "call_2"},
        {"kind": "text", "text": "结论：A/B/C。"},
    ]
    # 旧字段继续可用：text_parts / joined_text 不受片段记录影响。
    assert result.text_parts == ["我先读一下 README。再查一下日志。", "结论：A/B/C。"]
    assert result.joined_text == "我先读一下 README。再查一下日志。\n\n结论：A/B/C。"


async def test_run_turn_empty_segments_stay_empty() -> None:
    """模型只给 reasoning/usage、没有正文与工具调用时，片段必须是空列表。"""

    brain = ScriptedBrain(
        [[{"kind": "reasoning", "reasoning": "只想不说"}, {"kind": "usage", "usage": {"prompt_tokens": 1}}]]
    )

    result = await run_turn(
        session_id=SESSION_ID,
        messages=_user_messages(),
        policy=RunPolicy(max_turns=3),
        brain=brain,
        executor=FakeExecutor(),
        guardrails=Guardrails(RunPolicy(max_turns=3)),
        events=RecordingEvents(),
    )

    assert result.text == ""
    assert result.text_parts == []
    assert result.segments == []


def test_agent_turn_segments_normalize_and_legacy_compat() -> None:
    # 只传 text 的旧调用：片段回退为单段正文，旧字段语义保持不变。
    legacy = AgentTurn(turn_index=1, text="旧调用")
    assert legacy.segments == [{"kind": "text", "text": "旧调用"}]

    # 脏片段被清洗：空白正文丢弃、缺名的工具占位丢弃、多余字段不对外。
    dirty = AgentTurn(
        turn_index=1,
        text="保留",
        segments=[
            {"kind": "text", "text": "   "},
            {"kind": "tool", "_index": 0},
            {"kind": "tool", "name": "read_file", "call_id": "call_1", "_index": 0},
            {"kind": "unknown", "text": "忽略"},
        ],
    )
    assert dirty.segments == [{"kind": "tool", "name": "read_file", "call_id": "call_1"}]


# ---------------------------------------------------------------------------
# 2d. AgentTurn 直接构造的兼容性（只传 text 的旧调用 / 只传 text_parts）
# ---------------------------------------------------------------------------
def test_agent_turn_keeps_text_compatibility() -> None:
    legacy = AgentTurn(turn_index=1, text="只传 text")
    assert legacy.text == "只传 text"
    assert legacy.text_parts == ["只传 text"]
    assert legacy.joined_text == legacy.text

    from_parts = AgentTurn(turn_index=2, text_parts=["第一轮", "", "第二轮"])
    assert from_parts.text_parts == ["第一轮", "第二轮"]
    assert from_parts.text == "第二轮"  # text 仍取最后一轮
    assert from_parts.joined_text == "第一轮\n\n第二轮"

    empty = AgentTurn(turn_index=1)
    assert empty.text == ""
    assert empty.text_parts == []
    assert empty.joined_text == ""


# ---------------------------------------------------------------------------
# 3. max_turns 收口（真实 Guardrails 同步到上限）
# ---------------------------------------------------------------------------
async def test_run_turn_stops_at_max_turns() -> None:
    # 模型一直想调工具：脚本给 3 轮，但 policy 只允许 2 轮。
    always_tool = [_tool_call(f"call_{index}", "read_file", path="README.md") for index in (1, 2, 3)]
    brain = ScriptedBrain([[chunk] for chunk in always_tool])
    executor = FakeExecutor()
    events = RecordingEvents()
    messages = _user_messages()
    policy = RunPolicy(max_turns=2)

    result = await run_turn(
        session_id=SESSION_ID,
        messages=messages,
        policy=policy,
        brain=brain,
        executor=executor,
        guardrails=Guardrails(policy),
        events=events,
    )

    assert result.stop_reason == "max_turns"
    assert result.turn_index == 2  # 恰好跑满 2 轮就停，不吃第三轮脚本
    assert result.has_tool_calls is True  # 最后一轮的调用已被记录
    assert len(brain.calls) == 2
    assert executor.batches == [["read_file"], ["read_file"]]
    assert [message["role"] for message in messages] == [
        "user",
        "assistant",
        "tool",
        "assistant",
        "tool",
    ]
    assert events.codes() == [MAX_TURNS]
    blocked = [args for name, args in events.events if name == "run_blocked"][0]
    assert blocked[0] == SESSION_ID
    assert "轮次上限 2" in blocked[2]


# ---------------------------------------------------------------------------
# 4. 守卫不同步时的兜底：循环自己按 index >= max_turns 收口
# ---------------------------------------------------------------------------
async def test_run_turn_falls_back_to_max_turns_when_guard_silent() -> None:
    brain = ScriptedBrain([[_tool_call("call_1", "read_file", path="README.md")]] * 3)
    executor = FakeExecutor()
    events = RecordingEvents()
    guard = SilentGuard()  # should_stop 永远返回 None

    result = await run_turn(
        session_id=SESSION_ID,
        messages=_user_messages(),
        policy=RunPolicy(max_turns=1),
        brain=brain,
        executor=executor,
        guardrails=guard,
        events=events,
    )

    assert result.stop_reason == "max_turns"
    assert result.turn_index == 1
    assert executor.batches == [["read_file"]]  # 只跑一轮就收口
    assert guard.turns == 1
    assert events.codes() == [MAX_TURNS]


# ---------------------------------------------------------------------------
# 入参校验（签名契约）
# ---------------------------------------------------------------------------
async def test_run_turn_rejects_bad_inputs() -> None:
    brain = ScriptedBrain([])
    executor = FakeExecutor()
    guard = Guardrails(RunPolicy())

    with pytest.raises(ValueError):
        await run_turn(
            session_id="   ",
            messages=[],
            policy=RunPolicy(),
            brain=brain,
            executor=executor,
            guardrails=guard,
        )

    with pytest.raises(TypeError):
        await run_turn(
            session_id=SESSION_ID,
            messages={"role": "user"},  # type: ignore[arg-type] - 故意传错
            policy=RunPolicy(),
            brain=brain,
            executor=executor,
            guardrails=guard,
        )

    with pytest.raises(TypeError):
        await run_turn(
            session_id=SESSION_ID,
            messages=[],
            policy={"max_turns": 3},  # type: ignore[arg-type] - 故意传错
            brain=brain,
            executor=executor,
            guardrails=guard,
        )
