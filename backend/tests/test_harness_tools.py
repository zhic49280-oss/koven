"""Harness 工具注册表 + 执行器测试（规格 §4.3）。

只覆盖新增包，不触碰现有 runtime/controller_loop；用注入的 ``dispatch`` 验证
并行/串行/超时/异常/截断，避免真的读写工作区或联网。
"""

from __future__ import annotations

import asyncio
import time

import pytest

from koven.harness import tools as harness_tools
from koven.harness.executor import ToolExecutor
from koven.harness.types import RunPolicy, ToolCall
from koven.runtime.interfaces import ToolExecutionResult


def _call(call_id: str, name: str, **args: object) -> ToolCall:
    return ToolCall(id=call_id, name=name, args=dict(args))


def _ok(call: ToolCall, content: str = "") -> ToolExecutionResult:
    return ToolExecutionResult(
        tool_name=call.name, ok=True, content=content or f"{call.name}:ok"
    )


# ---------------------------------------------------------------------------
# 注册表
# ---------------------------------------------------------------------------


def test_registry_merges_all_tool_modules() -> None:
    expected = {
        "read_file",
        "write_file",
        "edit_file",
        "delete_file",
        "list_dir",
        "search_code",
        "run_command",
        "git_inspect",
        "web_search",
        "web_extract",
        "image_generate",
        "memory",
        "koven_pin_memory",
        "koven_submit_card_result",
        "koven_delegate",
        "koven_init_run",
        "koven_lock_contract",
        "koven_dispatch_wave",
        "koven_advance",
        "koven_card_update",
        "koven_post_message",
        "koven_status",
    }
    assert set(harness_tools.REGISTRY) == expected
    assert len(harness_tools.all_specs()) == len(expected)
    binding = harness_tools.require_tool("write_file")
    assert binding.write is True
    assert binding.module == "builtin_tools"
    assert binding.activity == "writing"
    assert harness_tools.get_tool("not_a_tool") is None


def test_to_openai_schema_shape() -> None:
    schema = harness_tools.to_openai_schema("web_search")
    assert schema["type"] == "function"
    function = schema["function"]
    assert function["name"] == "web_search"
    assert "query" in function["parameters"]["properties"]
    assert function["parameters"]["required"] == ["query"]

    with pytest.raises(KeyError):
        harness_tools.to_openai_schema("missing_tool")


def test_select_tools_excludes_write_tools_for_readonly_roles() -> None:
    names = set(harness_tools.select_tool_names("researcher", "chat"))
    assert "read_file" in names
    assert "web_search" in names
    assert "write_file" not in names
    assert "run_command" not in names

    architect = set(harness_tools.select_tool_names("architect", "chat"))
    assert "write_file" not in architect
    assert "edit_file" not in architect
    assert "delete_file" not in architect


def test_select_tools_audit_mode_is_read_only() -> None:
    names = set(harness_tools.select_tool_names("backend", "audit"))
    assert "read_file" in names
    assert "git_inspect" in names
    assert "write_file" not in names
    assert "run_command" not in names

    editable = set(harness_tools.select_tool_names("backend", "collab"))
    assert "write_file" in editable
    assert "run_command" in editable


def test_select_tools_respects_spec_roles_and_allowed() -> None:
    assert "delete_file" not in set(harness_tools.select_tool_names("docs", "chat"))
    assert "delete_file" in set(harness_tools.select_tool_names("backend", "chat"))

    limited = harness_tools.select_tool_names(
        "backend", "chat", allowed=["read_file", "write_file"]
    )
    assert limited == ("read_file", "write_file")

    with pytest.raises(ValueError):
        harness_tools.select_tools("backend", "unknown-mode")


def test_tool_definitions_batch() -> None:
    definitions = harness_tools.tool_definitions("verifier", "chat")
    assert {item["function"]["name"] for item in definitions} == set(
        harness_tools.select_tool_names("verifier", "chat")
    )


# ---------------------------------------------------------------------------
# 执行器
# ---------------------------------------------------------------------------


async def test_executor_runs_read_tools_in_parallel() -> None:
    async def dispatch(call, *, session_id, policy):  # noqa: ARG001
        await asyncio.sleep(0.08)
        return _ok(call)

    executor = ToolExecutor(dispatch=dispatch, max_parallel=4, max_chars=0)
    calls = [_call(f"c{i}", "read_file", path=f"f{i}.py") for i in range(3)]
    started = time.perf_counter()
    messages = await executor.run_all("s1", calls, RunPolicy(role="backend"), guard=None)
    elapsed = time.perf_counter() - started

    assert len(messages) == 3
    assert elapsed < 0.2  # 串行至少 0.24s
    assert [message["tool_call_id"] for message in messages] == ["c0", "c1", "c2"]
    assert all(message["role"] == "tool" for message in messages)


async def test_executor_runs_write_tools_serially_in_order() -> None:
    active = 0
    peak = 0
    order: list[str] = []

    async def dispatch(call, *, session_id, policy):  # noqa: ARG001
        nonlocal active, peak
        if call.name == "write_file":
            active += 1
            peak = max(peak, active)
            order.append(str(call.args["path"]))
            await asyncio.sleep(0.05)
            active -= 1
        return _ok(call, content=f"{call.name}:{call.args.get('path')}")

    executor = ToolExecutor(dispatch=dispatch, max_parallel=4, max_chars=0)
    calls = [
        _call("w1", "write_file", path="a.txt", content="a"),
        _call("w2", "write_file", path="b.txt", content="b"),
    ]
    messages = await executor.run_all(
        "s1", calls, RunPolicy(role="backend", ownership=("**",))
    )

    assert peak == 1
    assert order == ["a.txt", "b.txt"]
    assert [message["content"] for message in messages] == [
        "write_file:a.txt",
        "write_file:b.txt",
    ]


async def test_executor_timeout_is_structured() -> None:
    async def dispatch(call, *, session_id, policy):  # noqa: ARG001
        await asyncio.sleep(0.2)
        return _ok(call)

    executor = ToolExecutor(dispatch=dispatch, timeout_s=0.01)
    messages = await executor.run_all(
        "s1", [_call("c1", "read_file", path="a.py")], RunPolicy()
    )
    assert len(messages) == 1
    assert "TIMEOUT" in messages[0]["content"]


async def test_executor_exception_is_structured() -> None:
    async def dispatch(call, *, session_id, policy):  # noqa: ARG001
        raise RuntimeError("boom")

    executor = ToolExecutor(dispatch=dispatch)
    messages = await executor.run_all(
        "s1", [_call("c1", "read_file", path="a.py")], RunPolicy()
    )
    assert "TOOL_EXECUTION_FAILED" in messages[0]["content"]
    assert "boom" in messages[0]["content"]


async def test_executor_spills_oversized_result_and_saves_full_text(tmp_path) -> None:
    full_text = "x" * 500

    async def dispatch(call, *, session_id, policy):  # noqa: ARG001
        return _ok(call, content=full_text)

    executor = ToolExecutor(dispatch=dispatch, max_chars=50, cache_dir=tmp_path)
    messages = await executor.run_all(
        "s1", [_call("big-call", "list_dir")], RunPolicy()
    )
    content = messages[0]["content"]
    assert content.startswith("[已落盘 500 字符：")
    assert full_text in content
    saved = list((tmp_path / "spillover").glob("*.txt"))
    assert len(saved) == 1
    assert saved[0].read_text(encoding="utf-8") == full_text


async def test_executor_blocks_unknown_and_forbidden_tools() -> None:
    executor = ToolExecutor(dispatch=lambda *a, **k: _ok(a[0]), max_chars=0)
    messages = await executor.run_all(
        "s1",
        [
            _call("u1", "not_a_tool"),
            _call("f1", "write_file", path="a.txt", content="x"),
            _call("f2", "delete_file", path="a.txt"),
        ],
        RunPolicy(role="researcher"),
    )
    assert "TOOL_NOT_FOUND" in messages[0]["content"]
    assert "WRITE_FORBIDDEN" in messages[1]["content"]
    assert "TOOL_FORBIDDEN" in messages[2]["content"]


async def test_executor_applies_injected_guard_and_events() -> None:
    events: list[tuple[str, str]] = []

    class _Events:
        def tool_start(self, session_id, call):
            events.append(("start", call.name))

        def tool_result(self, session_id, outcome):
            events.append(("result", outcome.error_code))

    class _Guard:
        def pre_call(self, call):
            if call.name == "read_file":
                return {"code": "REPEATED_CALL", "reason": "重复调用"}
            return None

    async def dispatch(call, *, session_id, policy):  # noqa: ARG001
        return _ok(call)

    executor = ToolExecutor(dispatch=dispatch, events=_Events())
    messages = await executor.run_all(
        "s1", [_call("c1", "read_file", path="a.py")], RunPolicy(), guard=_Guard()
    )
    assert "REPEATED_CALL" in messages[0]["content"]
    # 被守卫拒绝的调用不应触发 tool_start，但必须给前端一个 tool.result。
    assert events == [("result", "REPEATED_CALL")]
