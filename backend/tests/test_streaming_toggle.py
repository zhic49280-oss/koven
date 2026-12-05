"""``streaming.enabled`` 开关的真实行为（harness.loop 假 brain + 假 sink）。

关闭时必须：模型照常 ``brain.stream`` 跑完、``turn.end`` 照发，但增量
delta/reasoning **不外发**；本轮收齐后只补发一条**完整**文本。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

from koven.harness.guardrails import Guardrails
from koven.harness.loop import run_turn
from koven.harness.types import RunPolicy
from koven.storage.app_config import streaming_enabled

SESSION_ID = "sess-streaming-toggle"


class ScriptedBrain:
    """按脚本吐块的假模型；记录被调用的次数，证明拉取路径没被跳过。"""

    def __init__(self, script: list[list[dict[str, Any]]]) -> None:
        self._script = [list(round_) for round_ in script]
        self.calls = 0

    async def stream(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG002 - 只需存在
        self.calls += 1
        for chunk in self._script.pop(0):
            yield chunk


class NullExecutor:
    async def run_all(self, *args: Any, **kwargs: Any) -> list[Any]:  # noqa: ARG002
        return []


class RecordingSink:
    def __init__(self) -> None:
        self.events: list[tuple[str, tuple[Any, ...]]] = []

    def delta(self, session_id: str, text: str) -> None:
        self.events.append(("delta", (session_id, text)))

    def reasoning(self, session_id: str, text: str) -> None:
        self.events.append(("reasoning", (session_id, text)))

    def tool_start(self, *args: Any) -> None:
        self.events.append(("tool_start", args))

    def tool_result(self, *args: Any) -> None:
        self.events.append(("tool_result", args))

    def turn_end(self, session_id: str, turn: Any) -> None:
        self.events.append(("turn_end", (session_id, turn)))

    def run_blocked(self, *args: Any) -> None:
        self.events.append(("run_blocked", args))

    def text_events(self) -> list[tuple[str, tuple[Any, ...]]]:
        return [event for event in self.events if event[0] in {"delta", "reasoning"}]


def _text(text: str) -> dict[str, Any]:
    return {"kind": "text", "text": text}


async def test_streaming_disabled_emits_at_most_one_complete_text() -> None:
    brain = ScriptedBrain(
        [[_text("你好"), {"kind": "reasoning", "reasoning": "想一下"}, _text("，世界")]]
    )
    sink = RecordingSink()

    result = await run_turn(
        session_id=SESSION_ID,
        messages=[{"role": "user", "content": "打个招呼"}],
        policy=RunPolicy(max_turns=3),
        brain=brain,
        executor=NullExecutor(),
        guardrails=Guardrails(RunPolicy(max_turns=3)),
        events=sink,
        streaming=False,
    )

    # 模型仍走 stream；没有逐块事件，只有一条完整 delta。
    assert brain.calls == 1
    assert len(sink.text_events()) <= 1
    deltas = [args[1] for name, args in sink.events if name == "delta"]
    assert deltas == ["你好，世界"]
    assert result.joined_text == "你好，世界"
    # 收口事件保持原样（UI 不会因为关流式而卡死）。
    assert [name for name, _ in sink.events].count("turn_end") == 1


async def test_streaming_default_keeps_incremental_deltas() -> None:
    brain = ScriptedBrain([[_text("你"), _text("好")]])
    sink = RecordingSink()

    await run_turn(
        session_id=SESSION_ID,
        messages=[{"role": "user", "content": "打个招呼"}],
        policy=RunPolicy(max_turns=3),
        brain=brain,
        executor=NullExecutor(),
        guardrails=Guardrails(RunPolicy(max_turns=3)),
        events=sink,
    )

    # 默认 True：逐块 delta 仍在（证明开关不是无条件静音）。
    assert [args[1] for name, args in sink.events if name == "delta"] == ["你", "好"]


def test_streaming_enabled_reads_config_and_defaults_true() -> None:
    assert streaming_enabled(SimpleNamespace(streaming=SimpleNamespace(enabled=False))) is False
    assert streaming_enabled(SimpleNamespace(streaming=SimpleNamespace(enabled=True))) is True
    # 老配置没有 streaming 段：默认 True，行为不变。
    assert streaming_enabled(SimpleNamespace()) is True
    assert streaming_enabled(None) is True
