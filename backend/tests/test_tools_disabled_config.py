"""``tools.disabled`` 全局工具黑名单接线测试（Hermes 对照判决 #3）。

两条路径都必须生效，否则就是「假禁用」：

* harness：``koven.harness.tools.select_tools`` 下发的 schema 里没有它，
  ``ToolExecutor`` 硬调也返回 ``TOOL_DISABLED``；
* runtime：``koven.tools.base.ComposedExecutor`` 的 ``specs`` /
  ``tool_definitions()`` 里没有它，``execute`` 同样拒绝。

另外覆盖「未知工具名不静默接受」：拼错的名字只 warning 一次，且不影响其他
工具的正常启用。
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

import pytest

from koven.harness import tools as harness_tools
from koven.harness.executor import ToolExecutor
from koven.harness.types import RunPolicy, ToolCall
from koven.tools import builtin_tools, disabled as disabled_mod, web_tools
from koven.tools.base import ComposedExecutor, ToolContext


@pytest.fixture(autouse=True)
def _reset_warnings():
    disabled_mod.reset_warning_cache()
    yield
    disabled_mod.reset_warning_cache()


def _home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, config: str = "") -> Path:
    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    if config:
        (home / "config.yaml").write_text(config, encoding="utf-8")
    monkeypatch.setenv("KOVEN_HOME", str(home))
    return home


# ---------------------------------------------------------------------------
# 解析层
# ---------------------------------------------------------------------------


def test_configured_disabled_normalizes_values(caplog: pytest.LogCaptureFixture) -> None:
    assert disabled_mod.configured_disabled({}) == ()
    assert disabled_mod.configured_disabled({"tools": {"disabled": []}}) == ()
    assert disabled_mod.configured_disabled(
        {"tools": {"disabled": [" web_search ", "web_search", "read_file"]}}
    ) == ("web_search", "read_file")
    # 单个字符串按一条处理，不按字符拆
    assert disabled_mod.configured_disabled({"tools": {"disabled": "web_search"}}) == (
        "web_search",
    )

    with caplog.at_level(logging.WARNING, logger="koven.storage.runtime_settings"):
        assert disabled_mod.configured_disabled({"tools": {"disabled": {"a": 1}}}) == ()
        assert disabled_mod.configured_disabled({"tools": {"disabled": ["web_search", 3]}}) == (
            "web_search",
        )
    assert "is not a list" in caplog.text
    assert "is not a string" in caplog.text


def test_unknown_disabled_name_warns_once(caplog: pytest.LogCaptureFixture) -> None:
    known = {"web_search", "read_file"}
    config = {"tools": {"disabled": ["web_sarch"]}}  # 故意拼错

    with caplog.at_level(logging.WARNING, logger="koven.tools.disabled"):
        assert disabled_mod.effective_disabled(known, config) == ()
        assert disabled_mod.effective_disabled(known, config) == ()

    warnings = [item for item in caplog.records if "unknown tool" in item.getMessage()]
    assert len(warnings) == 1
    assert "web_sarch" in caplog.text


# ---------------------------------------------------------------------------
# harness 路径
# ---------------------------------------------------------------------------


def test_harness_select_tools_hides_disabled_tools(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _home(tmp_path, monkeypatch, "tools:\n  disabled: [web_search]\n")

    names = set(harness_tools.select_tool_names("backend", "chat"))
    assert "web_search" not in names
    assert "web_extract" in names
    assert "read_file" in names

    schemas = {item["function"]["name"] for item in harness_tools.tool_definitions("backend")}
    assert "web_search" not in schemas


def test_harness_select_tools_explicit_disabled_overrides_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _home(tmp_path, monkeypatch, "tools:\n  disabled: [web_search]\n")

    names = set(harness_tools.select_tool_names("backend", "chat", disabled=["memory"]))
    assert "memory" not in names
    assert "web_search" in names  # 显式集合覆盖配置，不再读 config


def test_harness_executor_refuses_disabled_tool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _home(tmp_path, monkeypatch, "tools:\n  disabled: [web_search]\n")

    async def dispatch(call: ToolCall, *, session_id: str, policy: RunPolicy):
        raise AssertionError("被禁工具不应该走到 dispatch")

    executor = ToolExecutor(dispatch=dispatch, max_chars=0)
    messages = asyncio.run(
        executor.run_all(
            "s1",
            [ToolCall(id="c1", name="web_search", args={"query": "x"})],
            RunPolicy(role="backend"),
        )
    )

    assert len(messages) == 1
    assert messages[0]["content"].startswith("[TOOL_DISABLED]")


# ---------------------------------------------------------------------------
# runtime 路径（ComposedExecutor）
# ---------------------------------------------------------------------------


def test_composed_executor_filters_and_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _home(tmp_path, monkeypatch, "tools:\n  disabled: [read_file]\n")
    executor = ComposedExecutor([builtin_tools, web_tools])

    assert "read_file" not in {spec.name for spec in executor.specs}
    assert "read_file" not in {str(item.get("name")) for item in executor.tool_definitions()}
    assert "read_file" not in {spec.name for spec in executor.allowed_for("backend")}
    assert executor.disabled == frozenset({"read_file"})

    ctx = ToolContext(session_id="s1", worktree_path=str(tmp_path), role="backend")
    result = asyncio.run(executor.execute(ctx, "read_file", {"path": "a.py"}))
    assert result.ok is False
    assert result.error_code == "TOOL_DISABLED"


def test_composed_executor_empty_config_keeps_every_tool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _home(tmp_path, monkeypatch)  # 没有 config.yaml
    executor = ComposedExecutor([builtin_tools, web_tools])

    assert executor.disabled == frozenset()
    names = {spec.name for spec in executor.specs}
    assert "read_file" in names
    assert "web_search" in names


def test_composed_executor_subset_does_not_warn_about_missing_tool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """只挂部分模块的执行器（verifier 只读沙箱）不该把别的工具名当拼错误报。"""

    _home(tmp_path, monkeypatch, "tools:\n  disabled: [web_search]\n")

    with caplog.at_level(logging.WARNING, logger="koven.tools.disabled"):
        executor = ComposedExecutor([builtin_tools])

    assert executor.disabled == frozenset()
    assert not [item for item in caplog.records if "unknown tool" in item.getMessage()]


def test_composed_executor_explicit_disabled_overrides_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _home(tmp_path, monkeypatch, "tools:\n  disabled: [read_file]\n")
    executor = ComposedExecutor([builtin_tools], disabled=["write_file"])

    names = {spec.name for spec in executor.specs}
    assert "write_file" not in names
    assert "read_file" in names  # 显式集合覆盖配置
