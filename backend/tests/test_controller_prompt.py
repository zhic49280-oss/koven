"""控制器系统提示按 ``agent_mode`` 分流（普通模式不该自称架构师）。

真机 2026-12-05：普通模式里模型回「你好！我是 Koven 的架构师…请告诉我 DoD 命令」——
控制器循环对 chat / collab 共用同一段架构师提示，普通模式被当成了开发模式。
"""

from __future__ import annotations

from koven.runtime.controller_loop import (
    ARCHITECT_SYSTEM_PROMPT,
    CHAT_SYSTEM_PROMPT,
    system_prompt_for,
)


def test_chat_mode_is_a_plain_assistant() -> None:
    prompt = system_prompt_for("chat")

    assert prompt == CHAT_SYSTEM_PROMPT
    # 提示里可以出现「不派子成员」这类否定句，所以只钉真正会误导模型的词。
    for forbidden in ("你是 Koven 的架构师", "DoD 命令", "派发 wave", "ev-*"):
        assert forbidden not in prompt, forbidden


def test_collab_mode_keeps_architect_prompt() -> None:
    prompt = system_prompt_for("collab")

    assert prompt == ARCHITECT_SYSTEM_PROMPT
    assert "架构师" in prompt
    assert "DoD" in prompt


def test_unknown_mode_defaults_to_architect() -> None:
    """缺字段/脏数据按开发模式处理（保守：不给普通模式误加团队能力，反之更危险）。"""

    assert system_prompt_for("") == ARCHITECT_SYSTEM_PROMPT
    assert system_prompt_for("COLLAB") == ARCHITECT_SYSTEM_PROMPT
