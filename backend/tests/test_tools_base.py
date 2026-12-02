"""工具层公共契约的回归测试（`tools/base.py`）。

这里只锁**装配层**的行为，具体工具的语义由 `test_builtin_tools.py` /
`test_web_swarm_tools.py` 覆盖。

存在理由：`ToolError → ToolExecutionResult` 的转换曾因参数/字段不匹配而
抛 `TypeError`，把"可预期失败"变成"崩栈"。那段代码是所有工具的公共路径，
所以单独钉住。
"""

from __future__ import annotations

import pytest

from dev_swarm.runtime.interfaces import ToolExecutionResult
from dev_swarm.tools.base import (
    TOOL_ACTIVITY,
    ComposedExecutor,
    ToolContext,
    ToolError,
    ToolSpec,
    activity_kind_for,
)


class _Raising:
    """一个只会抛 `ToolError` 的模块，用来走公共错误路径。"""

    SPECS = (ToolSpec(name="read_file", description="d", parameters={}),)

    async def execute(self, ctx, name, args):  # noqa: ANN001
        raise ToolError("PATH_ESCAPE", "路径越界", "只能用工作区内的相对路径")


class _Echo:
    SPECS = (ToolSpec(name="write_file", description="d", parameters={}, write=True),)

    async def execute(self, ctx, name, args):  # noqa: ANN001
        return ToolExecutionResult(tool_name=name, ok=True, content="ok", activity_kind="writing")


def _ctx(role: str = "frontend") -> ToolContext:
    return ToolContext(session_id="s1", worktree_path=".", role=role)


@pytest.mark.asyncio
async def test_tool_error_becomes_structured_result_not_exception() -> None:
    ex = ComposedExecutor([_Raising()])
    result = await ex.execute(_ctx(), "read_file", {})
    assert isinstance(result, ToolExecutionResult)
    assert result.ok is False
    assert result.error_code == "PATH_ESCAPE"
    assert result.tool_name == "read_file"
    assert result.activity_kind == TOOL_ACTIVITY["read_file"]
    assert "路径越界" in result.content


@pytest.mark.asyncio
async def test_unknown_tool_is_structured_and_names_the_tool() -> None:
    ex = ComposedExecutor([_Echo()])
    result = await ex.execute(_ctx(), "delete_file", {})
    assert result.ok is False
    assert result.error_code == "TOOL_NOT_FOUND"
    assert result.tool_name == "delete_file"


@pytest.mark.asyncio
async def test_role_restriction_blocks_before_dispatch() -> None:
    spec = ToolSpec(name="delete_file", description="d", parameters={}, roles=("frontend",))
    ex = ComposedExecutor([type("M", (), {"SPECS": (spec,), "execute": _Echo.execute})()])
    blocked = await ex.execute(_ctx(role="architect"), "delete_file", {})
    assert blocked.ok is False and blocked.error_code == "TOOL_FORBIDDEN"
    allowed = await ex.execute(_ctx(role="frontend"), "delete_file", {})
    assert allowed.ok is True


def test_activity_kind_cannot_be_invented() -> None:
    with pytest.raises(ToolError) as excinfo:
        ToolSpec(name="not_a_real_tool", description="d", parameters={})
    assert excinfo.value.code == "TOOL_ACTIVITY_UNKNOWN"
    assert activity_kind_for("run_command") == "running_cmd"


def test_duplicate_tool_names_are_rejected_at_assembly() -> None:
    with pytest.raises(ValueError):
        ComposedExecutor([_Echo(), _Echo()])
