"""工具输出体积防爆（单条 10 万 / 单轮 20 万 / 按窗口缩放）的验收测试。

覆盖卡片要求的五类真实行为：

(a) 超单条上限 → 全文落盘、结果带路径与头尾预览；
(b) 单轮多条合计超限 → 从最大的开始落盘；
(c) 写盘失败 → 退回内联截断且 meta 标原因；
(d) ``read_file`` 不被落盘（避免落盘→读→落盘死循环）；
(e) 小输出完全不变。

另加窗口缩放：目录命中 15% / 30%，查不到时标 ``window_source=unavailable``。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

import pytest

from koven.harness.executor import (
    DEFAULT_MAX_CHARS,
    DEFAULT_TURN_BUDGET_CHARS,
    SPILLOVER_DIRNAME,
    ToolBudget,
    ToolExecutor,
)
from koven.harness.types import RunPolicy, ToolCall, ToolOutcome
from koven.runtime.interfaces import ToolExecutionResult
from koven.storage.paths import AppPaths


@dataclass
class _Sink:
    outcomes: list[ToolOutcome]

    def __init__(self) -> None:
        self.outcomes = []

    def tool_result(self, session_id: str, outcome: ToolOutcome) -> None:  # noqa: ARG002
        self.outcomes.append(outcome)


def _call(call_id: str, name: str = "list_dir", **args: object) -> ToolCall:
    return ToolCall(id=call_id, name=name, args=dict(args))


def _dispatch_for(payloads: dict[str, str]):
    async def dispatch(call: ToolCall, *, session_id: str, policy: RunPolicy):  # noqa: ARG001
        return ToolExecutionResult(
            tool_name=call.name, ok=True, content=payloads[call.id]
        )

    return dispatch


async def _run(
    executor: ToolExecutor, calls: list[ToolCall], policy: RunPolicy | None = None
) -> tuple[list[dict[str, object]], _Sink]:
    sink = _Sink()
    messages = await executor.run_all(
        "s1", calls, policy or RunPolicy(), events=sink
    )
    return messages, sink


@pytest.mark.asyncio
async def test_oversized_result_spills_full_text_with_head_tail_preview(tmp_path) -> None:
    head_tag, tail_tag = "<<HEAD>>", "<<TAIL>>"
    text = head_tag + "A" * DEFAULT_MAX_CHARS + tail_tag
    executor = ToolExecutor(
        dispatch=_dispatch_for({"c1": text}),
        cache_dir=tmp_path,
    )

    messages, sink = await _run(executor, [_call("c1")])

    content = str(messages[0]["content"])
    assert content.startswith("[已落盘 ")
    assert "用 read_file 的 start_line/end_line 续读" in content
    # 头尾各 750 字符都在占位消息里，原文中段被省略。
    assert text[:750] in content
    assert text[-750:] in content
    assert head_tag in content and tail_tag in content
    assert "省略" in content

    spill_dir = tmp_path / SPILLOVER_DIRNAME
    files = sorted(spill_dir.glob("*.txt"))
    assert len(files) == 1
    expected_name = hashlib.sha1(text.encode("utf-8")).hexdigest() + ".txt"
    assert files[0].name == expected_name
    assert files[0].read_text(encoding="utf-8") == text

    meta = sink.outcomes[0].meta
    assert meta["spillover"] is True
    assert meta["truncated"] is True
    assert meta["chars"] == len(text)
    assert meta["path"] == str(files[0])
    assert meta["window_source"] == "unavailable"


@pytest.mark.asyncio
async def test_turn_budget_spills_largest_results_first(tmp_path) -> None:
    texts = {"big": "B" * 70_000, "mid": "C" * 50_000, "small": "D" * 20_000}
    executor = ToolExecutor(
        dispatch=_dispatch_for(texts),
        cache_dir=tmp_path,
        turn_budget=100_000,
    )

    messages, sink = await _run(
        executor,
        [_call("big"), _call("mid"), _call("small")],
    )

    # 只落最大的那一条即可回到预算内；其余两条逐字不变。
    assert sink.outcomes[0].meta["spillover"] is True
    assert sink.outcomes[1].meta["spillover"] is False
    assert sink.outcomes[2].meta["spillover"] is False
    assert sink.outcomes[1].content == texts["mid"]
    assert sink.outcomes[2].content == texts["small"]
    spill = sorted((tmp_path / SPILLOVER_DIRNAME).glob("*.txt"))
    assert len(spill) == 1
    assert spill[0].read_text(encoding="utf-8") == texts["big"]
    assert "已落盘 70000 字符" in str(messages[0]["content"])


@pytest.mark.asyncio
async def test_spillover_write_failure_falls_back_to_inline_truncation(tmp_path) -> None:
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("占位文件，让 mkdir 失败", encoding="utf-8")
    text = "Z" * 3_000
    executor = ToolExecutor(
        dispatch=_dispatch_for({"c1": text}),
        max_chars=100,
        spillover_dir=blocker,
    )

    messages, sink = await _run(executor, [_call("c1")])

    content = str(messages[0]["content"])
    meta = sink.outcomes[0].meta
    assert meta["spillover"] is False
    assert meta["truncated"] is True
    assert "spillover_write_failed" in str(meta["reason"])
    assert "[TRUNCATED]" in content
    # 内联截断有界（预览 1,500 + 提示），不会把 3,000 字符原样塞回上下文。
    assert len(content) < 2_000
    assert text not in content


@pytest.mark.asyncio
async def test_read_file_is_exempt_from_spillover(tmp_path) -> None:
    text = "R" * (DEFAULT_MAX_CHARS + 50_000)
    executor = ToolExecutor(
        dispatch=_dispatch_for({"c1": text}),
        cache_dir=tmp_path,
    )

    messages, sink = await _run(executor, [_call("c1", "read_file", path="a.py")])

    assert messages[0]["content"] == text
    assert not (tmp_path / SPILLOVER_DIRNAME).exists()
    meta = sink.outcomes[0].meta
    assert meta["spillover"] is False
    assert meta["truncated"] is False
    assert meta["chars"] == len(text)


@pytest.mark.asyncio
async def test_small_output_is_untouched(tmp_path) -> None:
    text = "hello world"
    executor = ToolExecutor(dispatch=_dispatch_for({"c1": text}), cache_dir=tmp_path)

    messages, sink = await _run(executor, [_call("c1")])

    assert messages[0]["content"] == text
    meta = sink.outcomes[0].meta
    assert meta["chars"] == len(text)
    assert meta["spillover"] is False
    assert meta["truncated"] is False
    assert not (tmp_path / SPILLOVER_DIRNAME).exists()


def test_budget_defaults_and_window_scaling(tmp_path) -> None:
    # 查不到窗口：默认 100,000 / 200,000，并标 unavailable。
    default_executor = ToolExecutor(dispatch=lambda *a, **k: None)
    budget = default_executor.resolve_budget(RunPolicy(model="unknown-model"))
    assert isinstance(budget, ToolBudget)
    assert budget.per_result == DEFAULT_MAX_CHARS == 100_000
    assert budget.per_turn == DEFAULT_TURN_BUDGET_CHARS == 200_000
    assert budget.window_source == "unavailable"

    # 目录命中 65,000 token 窗口：15% = 39,000；30% = 78,000。
    home = tmp_path / "home"
    paths = AppPaths(str(home))
    record = {
        "context_window": 65_000,
        "max_output": 8_192,
        "source": "endpoint",
        "verified_at": "2026-01-01T00:00:00Z",
    }
    (paths.root / "model_catalog.json").write_text(
        json.dumps({"models": {"prov/test-model@https://api.example.com": record}}),
        encoding="utf-8",
    )
    executor = ToolExecutor(
        dispatch=lambda *a, **k: None,
        context_extras={"paths": paths, "provider_id": "prov"},
    )
    budget = executor.resolve_budget(RunPolicy(model="test-model"))
    assert budget.window == 65_000
    assert budget.window_source == "model_catalog"
    assert budget.per_result == 39_000
    assert budget.per_turn == 78_000


@pytest.mark.asyncio
async def test_window_source_is_recorded_in_result_meta(tmp_path) -> None:
    home = tmp_path / "home"
    paths = AppPaths(str(home))
    record = {
        "context_window": 200_000,
        "source": "models_dev",
        "verified_at": "2026-01-01T00:00:00Z",
    }
    (paths.root / "model_catalog.json").write_text(
        json.dumps({"models": {"prov/test-model@": record}}), encoding="utf-8"
    )
    executor = ToolExecutor(
        dispatch=_dispatch_for({"c1": "ok"}),
        context_extras={"paths": paths, "provider_id": "prov"},
    )

    _, sink = await _run(executor, [_call("c1")], RunPolicy(model="test-model"))

    assert sink.outcomes[0].meta["window_source"] == "model_catalog"
