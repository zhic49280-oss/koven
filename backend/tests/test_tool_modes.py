"""工具「模式归属」测试：协作编排工具只在需要的模式下下发。

背景：普通聊天（``mode='chat'``）此前会拿到 7 个总控编排工具
（``koven_init_run`` / ``koven_lock_contract`` / ``koven_dispatch_wave`` /
``koven_advance`` / ``koven_card_update`` / ``koven_post_message`` /
``koven_status``），在聊天里基本用不上却白占 schema 预算。

归属写在 ``ToolSpec.modes`` 上（空 = 全模式可见），由
``koven.harness.tools.select_tools`` 统一过滤；选择器里没有按工具名前缀
硬编码的黑名单。本文件同时锁定 collab / audit 的工具名单，防止误伤。
"""

from __future__ import annotations

import json

import pytest

from koven.harness import tools as harness_tools

#: chat 模式不再下发的 7 个协作编排工具。
ORCHESTRATION_TOOLS: tuple[str, ...] = (
    "koven_init_run",
    "koven_lock_contract",
    "koven_dispatch_wave",
    "koven_advance",
    "koven_card_update",
    "koven_post_message",
    "koven_status",
)

#: collab 模式（main 角色）的工具名单——本改动前后必须逐字一致。
COLLAB_MAIN_TOOLS: tuple[str, ...] = (
    "read_file",
    "write_file",
    "edit_file",
    "list_dir",
    "search_code",
    "run_command",
    "git_inspect",
    "web_search",
    "web_extract",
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
    "memory",
)

#: audit 模式（main 角色）的工具名单——只读，但没有写工具以外的变化。
AUDIT_MAIN_TOOLS: tuple[str, ...] = (
    "read_file",
    "list_dir",
    "search_code",
    "git_inspect",
    "web_search",
    "web_extract",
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
)


def _schema_chars(role: str, mode: str) -> int:
    specs = harness_tools.tool_definitions(role, mode)
    return sum(len(json.dumps(item, ensure_ascii=False)) for item in specs)


# ---------------------------------------------------------------------------
# (a) chat 不再下发协作编排工具，但保留 koven_delegate
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("role", ["main", "backend"])
def test_chat_excludes_orchestration_tools_but_keeps_delegate(role: str) -> None:
    names = set(harness_tools.select_tool_names(role, "chat"))

    for orchestration in ORCHESTRATION_TOOLS:
        assert orchestration not in names, f"{orchestration} 不该出现在 chat"
    assert "koven_delegate" in names, "聊天里的子代理委派必须保留"


def test_chat_tool_count_is_cut_to_13_or_14() -> None:
    # 基线：main 20 → 13（backend 20+delete_file → 14）。
    assert 13 <= len(harness_tools.select_tool_names("main", "chat")) <= 14
    assert 13 <= len(harness_tools.select_tool_names("backend", "chat")) <= 14


# ---------------------------------------------------------------------------
# (b) collab / audit 工具名单不变
# ---------------------------------------------------------------------------


def test_collab_keeps_every_tool() -> None:
    names = harness_tools.select_tool_names("main", "collab")
    assert names == COLLAB_MAIN_TOOLS
    for orchestration in ORCHESTRATION_TOOLS:
        assert orchestration in names


def test_audit_tool_list_is_unchanged() -> None:
    assert harness_tools.select_tool_names("main", "audit") == AUDIT_MAIN_TOOLS


def test_orchestration_specs_declare_modes_not_name_prefix() -> None:
    """归属必须落在 spec 字段上；不是选择器里的名字前缀判断。"""

    for name in ORCHESTRATION_TOOLS:
        binding = harness_tools.require_tool(name)
        assert binding.modes == ("audit", "collab", "goal", "batch")
    # 非协作工具默认全模式可见（modes 为空元组）。
    assert harness_tools.require_tool("koven_delegate").modes == ()
    assert harness_tools.require_tool("read_file").modes == ()


# ---------------------------------------------------------------------------
# (c) schema 字符数降幅 ≥ 25%
# ---------------------------------------------------------------------------


def test_chat_schema_shrinks_at_least_25_percent() -> None:
    for role in ("main", "backend"):
        chat_chars = _schema_chars(role, "chat")
        collab_chars = _schema_chars(role, "collab")
        assert collab_chars > 0
        drop = 1 - chat_chars / collab_chars
        assert drop >= 0.25, (
            f"{role}: chat={chat_chars} collab={collab_chars} drop={drop:.1%}"
        )


# ---------------------------------------------------------------------------
# (d) 回归：tools.disabled 与角色白名单过滤仍然生效
# ---------------------------------------------------------------------------


def test_disabled_still_filters_in_every_mode() -> None:
    chat = set(
        harness_tools.select_tool_names("main", "chat", disabled=["koven_delegate"])
    )
    assert "koven_delegate" not in chat
    assert "read_file" in chat

    collab = set(
        harness_tools.select_tool_names("main", "collab", disabled=["koven_status"])
    )
    assert "koven_status" not in collab
    assert "koven_delegate" in collab


def test_role_whitelist_and_write_redline_still_apply() -> None:
    # spec.roles 白名单：delete_file 只给 frontend/backend。
    assert "delete_file" not in set(
        harness_tools.select_tool_names("docs", "chat")
    )
    assert "delete_file" in set(harness_tools.select_tool_names("backend", "chat"))

    # 只读角色物理拿不到写工具。
    researcher = set(harness_tools.select_tool_names("researcher", "chat"))
    assert "write_file" not in researcher
    assert "run_command" not in researcher


def test_mode_gate_beats_explicit_allowlist() -> None:
    """即使 RunPolicy.tools 显式允许，chat 也不该拿到编排工具。"""

    allowed = harness_tools.select_tool_names(
        "main", "chat", allowed=["koven_status", "read_file"]
    )
    assert allowed == ("read_file",)

    collab = harness_tools.select_tool_names(
        "main", "collab", allowed=["koven_status", "read_file"]
    )
    assert collab == ("read_file", "koven_status")
