"""chat 历史注入工具消息（``role=tool`` + ``assistant.tool_calls`` 配对）的真实行为测试。

覆盖本卡契约：

1. **真注入**：``chat_turns.segments`` 里的工具片段按真实顺序变成
   ``assistant.tool_calls`` + ``role=tool``（``tool_call_id`` 一一对应），正文不拼进
   工具消息；
2. **读裁剪后的文本**：工具内容来自 ``tool_execution_logs.result_summary``；
   被 ``/prune`` 换成占位行的，注入的就是占位行（证明 prune 真省 token）；
3. **预算硬上限**：工具消息总字符超 ``CHAT_TOOL_HISTORY_CHARS`` 时从最旧的成对丢弃，
   正文一个字都不截，丢弃条数进 ``stats``；
4. **兼容旧数据**：``segments`` 缺失 / 非法 / 取不到输出 → 回退改动前的纯正文行为；
5. **确实变大**：注入后的 ``token_meter.estimate_text`` 总量比改动前（只看正文）大。

时间戳全部显式给定（不 sleep），工具日志落在「上一轮 turn → 本轮 turn」之间，
与 harness 的真实写入顺序一致。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterator

import pytest

from koven.api import swarm_service as swarm_service_module
from koven.api.swarm_service import (
    CHAT_TOOL_HISTORY_CHARS,
    CHAT_TOOL_HISTORY_KEEP_TURNS,
    SwarmService,
    _ChatToolExecutor,
)
from koven.core import token_meter
from koven.core.db import SwarmDB
from koven.core.session_maintenance import prune_placeholder, prune_session
from koven.harness.types import ToolCall, ToolOutcome
from koven.runtime import handshake
from koven.storage.paths import AppPaths
from koven.tools.prune_policy import canonical_tool_name

TOKEN = "cafe" * 16
READ_OUTPUT = "README\n" + "a" * 300


@pytest.fixture()
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    target = tmp_path / "home"
    monkeypatch.setenv("KOVEN_HOME", str(target))
    handshake.set_handshake_token(TOKEN)
    try:
        yield target
    finally:
        handshake.clear_handshake_token()


@pytest.fixture()
def db(home: Path) -> Iterator[SwarmDB]:
    database = SwarmDB(AppPaths().db_path)
    try:
        yield database
    finally:
        database.close()


def _seed_session(database: SwarmDB, title: str = "history") -> str:
    project = database.create_project(
        name=f"history-{title}", root_path=str(Path.home() / "repo" / title)
    )
    return str(database.create_session(project_id=project["id"], title=title)["id"])


def _seed_turn(
    database: SwarmDB,
    session_id: str,
    *,
    role: str,
    content: str,
    created_at: float,
    segments: Any = None,
) -> dict[str, Any]:
    return database.add_chat_turn(
        session_id=session_id,
        role=role,
        content=content,
        created_at=created_at,
        segments=segments,
    )


def _log(
    database: SwarmDB,
    session_id: str,
    *,
    tool: str,
    summary: str,
    created_at: float,
    args: dict[str, Any] | None = None,
    status: str = "ok",
) -> dict[str, Any]:
    return database.log_tool_execution(
        session_id=session_id,
        actor_role="architect",
        tool_name=tool,
        args=args or {},
        result_summary=summary,
        status=status,
        created_at=created_at,
    )


def _tool_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [message for message in messages if message.get("role") == "tool"]


def _call_ids(messages: list[dict[str, Any]]) -> list[str]:
    out: list[str] = []
    for message in messages:
        for call in message.get("tool_calls") or []:
            out.append(str(call.get("id") or ""))
    return out


# ---------------------------------------------------------------------------
# (a) 有工具段 → role=tool 消息 + assistant.tool_calls 严格配对
# ---------------------------------------------------------------------------


def test_tool_segments_become_paired_tool_messages(db: SwarmDB) -> None:
    session_id = _seed_session(db)
    _seed_turn(db, session_id, role="user", content="看下 README", created_at=1000.0)
    _log(
        db,
        session_id,
        tool="read_file",
        summary=READ_OUTPUT,
        created_at=1001.0,
        args={"path": "README.md"},
    )
    _seed_turn(
        db,
        session_id,
        role="architect",
        content="README 里写了用法。",
        created_at=1002.0,
        segments=[
            {"kind": "tool", "name": "read_file", "call_id": "call_1"},
            {"kind": "text", "text": "README 里写了用法。"},
        ],
    )

    service = SwarmService(AppPaths(), db=db)
    messages = service._chat_history(session_id)

    tools = _tool_messages(messages)
    assert len(tools) == 1, messages
    tool = tools[0]
    # 内容取日志里的真实输出，且不掺正文
    assert tool["content"] == READ_OUTPUT
    assert tool["tool_call_id"] == "call_1"
    assert tool["name"] == "read_file"

    # 调用声明与结果成对：id 出现在前一条 assistant.tool_calls 里
    assert _call_ids(messages).count("call_1") == 1
    call_owner = [
        message
        for message in messages
        if any(str(call.get("id")) == "call_1" for call in message.get("tool_calls") or [])
    ]
    assert len(call_owner) == 1
    declared = call_owner[0]["tool_calls"][0]["function"]
    assert declared["name"] == "read_file"
    assert json.loads(declared["arguments"]) == {"path": "README.md"}
    # 工具声明消息在结果之前，正文（assistant 文本）跟在结果之后
    assert messages.index(call_owner[0]) < messages.index(tool)
    assert messages[-1] == {"role": "assistant", "content": "README 里写了用法。"}


def test_unpaired_segment_falls_back_to_text_without_empty_tool_message(db: SwarmDB) -> None:
    """日志缺失时不给模型空工具结果（宁可只给正文），且不编造内容。"""

    session_id = _seed_session(db)
    _seed_turn(db, session_id, role="user", content="看下代码", created_at=1000.0)
    _seed_turn(
        db,
        session_id,
        role="architect",
        content="我没拿到文件内容。",
        created_at=1002.0,
        segments=[
            {"kind": "tool", "name": "read_file", "call_id": "call_9"},
            {"kind": "text", "text": "我没拿到文件内容。"},
        ],
    )

    service = SwarmService(AppPaths(), db=db)
    messages, stats = service._chat_history_with_stats(session_id)

    assert _tool_messages(messages) == []
    assert stats["unpaired_tool_segments"] == 1
    assert {"role": "assistant", "content": "我没拿到文件内容。"} in messages


# ---------------------------------------------------------------------------
# (b) 被 /prune 换掉的旧输出 → 注入的就是占位行（prune 真生效）
# ---------------------------------------------------------------------------


def test_pruned_placeholder_is_injected_verbatim(db: SwarmDB) -> None:
    session_id = _seed_session(db)
    # 旧轮（可裁）：user@1000 → 工具@1001 → architect@1002
    _seed_turn(db, session_id, role="user", content="旧问题", created_at=1000.0)
    old_log = _log(db, session_id, tool="read_file", summary=READ_OUTPUT, created_at=1001.0)
    _seed_turn(
        db,
        session_id,
        role="architect",
        content="旧回答",
        created_at=1002.0,
        segments=[
            {"kind": "tool", "name": "read_file", "call_id": "call_old"},
            {"kind": "text", "text": "旧回答"},
        ],
    )
    # 后续 3 轮（受保护），最后一轮也带工具输出
    for index, at in enumerate((2000.0, 3000.0, 4000.0), start=1):
        _seed_turn(db, session_id, role="user", content=f"问题{index}", created_at=at)
        _log(
            db,
            session_id,
            tool="read_file",
            summary=f"recent-{index}",
            created_at=at + 1.0,
        )
        _seed_turn(
            db,
            session_id,
            role="architect",
            content=f"回答{index}",
            created_at=at + 2.0,
            segments=[
                {"kind": "tool", "name": "read_file", "call_id": f"call_{index}"},
                {"kind": "text", "text": f"回答{index}"},
            ],
        )

    result = prune_session(
        db,
        session_id,
        keep_recent_turns=3,
        prunable_tools={"read_file"},
        canonicalize=canonical_tool_name,
    )
    assert result is not None
    assert result["pruned_items"] == 1, result
    placeholder = prune_placeholder("read_file", len(READ_OUTPUT))
    assert (
        db.list_tool_logs(session_id, limit=100)[0]["result_summary"] == placeholder
    ), "prune 没换掉旧行的 result_summary"

    service = SwarmService(AppPaths(), db=db)
    messages, stats = service._chat_history_with_stats(session_id)

    tools = _tool_messages(messages)
    assert len(tools) == 4, messages
    assert tools[0]["content"] == placeholder  # 逐字注入占位行
    assert READ_OUTPUT not in json.dumps(messages, ensure_ascii=False)
    # 受保护轮的原输出仍在
    assert [item["content"] for item in tools[1:]] == ["recent-1", "recent-2", "recent-3"]
    assert stats["tool_messages"] == 4
    assert stats["dropped_tool_messages"] == 0


# ---------------------------------------------------------------------------
# (c) 超预算：从最旧的工具消息开始成对丢弃，正文不截
# ---------------------------------------------------------------------------


def test_budget_drops_oldest_tool_messages_and_never_truncates_text(
    db: SwarmDB, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_id = _seed_session(db)
    big = "x" * 400
    # 5 轮，每轮一条 400 字符工具输出；正文用可识别标记
    for index in range(5):
        at = 1000.0 + index * 1000
        body = f"正文-{index}"
        _seed_turn(db, session_id, role="user", content=f"问{index}", created_at=at)
        _log(
            db,
            session_id,
            tool="read_file",
            summary=f"out-{index}-{big}",
            created_at=at + 1.0,
        )
        _seed_turn(
            db,
            session_id,
            role="architect",
            content=body,
            created_at=at + 2.0,
            segments=[
                {"kind": "tool", "name": "read_file", "call_id": f"call_{index}"},
                {"kind": "text", "text": body},
            ],
        )

    monkeypatch.setattr(swarm_service_module, "CHAT_TOOL_HISTORY_CHARS", 900)
    service = SwarmService(AppPaths(), db=db)
    messages, stats = service._chat_history_with_stats(session_id)

    tools = _tool_messages(messages)
    # 900 / ~406 → 只留得下最近 2 条
    assert len(tools) == 2, [item["content"][:20] for item in tools]
    assert stats["dropped_tool_messages"] == 3
    assert stats["tool_chars"] <= 900
    assert stats["budget_overflow_chars"] == 0
    # 保留的是最新的两条，内容是完整原文（不是截断）
    assert tools[0]["content"].startswith("out-3-")
    assert tools[1]["content"].startswith("out-4-")
    assert all(len(item["content"]) == len(f"out-0-{big}") for item in tools)
    # 成对：丢掉的 call_id 不再出现在 tool_calls 里，也不再是孤儿 tool 消息
    assert sorted(_call_ids(messages)) == ["call_3", "call_4"]
    assert {item["tool_call_id"] for item in tools} == {"call_3", "call_4"}
    # 正文一个都没丢、没截
    texts = [item["content"] for item in messages if item.get("role") == "assistant" and not item.get("tool_calls")]
    for index in range(5):
        assert f"正文-{index}" in texts


def test_budget_prefers_dropping_older_unprotected_turns_first(db: SwarmDB) -> None:
    """两阶段淘汰：先丢保护区外的旧工具消息，保护区内的最后才动。"""

    session_id = _seed_session(db)
    for index in range(3):
        at = 1000.0 + index * 1000
        _seed_turn(db, session_id, role="user", content=f"问{index}", created_at=at)
        _log(db, session_id, tool="read_file", summary="y" * 300, created_at=at + 1.0)
        _seed_turn(
            db,
            session_id,
            role="architect",
            content=f"答{index}",
            created_at=at + 2.0,
            segments=[
                {"kind": "tool", "name": "read_file", "call_id": f"call_{index}"},
                {"kind": "text", "text": f"答{index}"},
            ],
        )

    # 最近 1 轮受保护；预算只装得下 1 条 → 淘汰顺序必须是「旧的两条」
    service = SwarmService(AppPaths(), db=db)
    messages, stats = service._chat_history_with_stats(session_id)
    assert stats["tool_messages"] == 3

    trimmed, dropped, overflow = swarm_service_module._trim_tool_history(
        messages,
        [
            {"turn_index": 1, "call_id": "call_0", "chars": 300},
            {"turn_index": 3, "call_id": "call_1", "chars": 300},
            {"turn_index": 5, "call_id": "call_2", "chars": 300},
        ],
        turn_count=6,
        budget=300,
        keep_turns=1,
    )
    assert trimmed == 300 and dropped == 2 and overflow == 0
    assert sorted(_call_ids(messages)) == ["call_2"]


# ---------------------------------------------------------------------------
# (d) 兼容旧数据：segments 缺失 / 非法 / 取不到输出 → 回退纯正文
# ---------------------------------------------------------------------------


def test_missing_segments_keeps_legacy_text_only_history(db: SwarmDB) -> None:
    session_id = _seed_session(db)
    _seed_turn(db, session_id, role="user", content="旧问", created_at=1000.0)
    _seed_turn(db, session_id, role="architect", content="旧答", created_at=1001.0)

    service = SwarmService(AppPaths(), db=db)
    messages, stats = service._chat_history_with_stats(session_id)

    assert messages == [
        {"role": "user", "content": "旧问"},
        {"role": "assistant", "content": "旧答"},
    ]
    assert stats["tool_messages"] == 0 and stats["dropped_tool_messages"] == 0


def test_invalid_segments_never_raise_and_fall_back_to_text(db: SwarmDB) -> None:
    session_id = _seed_session(db)
    _seed_turn(db, session_id, role="user", content="问", created_at=1000.0)
    # 写入非法 JSON 字符串（列值原样落库，读取侧必须容错）
    _seed_turn(
        db,
        session_id,
        role="architect",
        content="答",
        created_at=1002.0,
        segments="not-json",  # type: ignore[arg-type]
    )
    _seed_turn(
        db,
        session_id,
        role="architect",
        content="第二答",
        created_at=1003.0,
        segments={"kind": "tool"},  # type: ignore[arg-type]
    )

    service = SwarmService(AppPaths(), db=db)
    messages, stats = service._chat_history_with_stats(session_id)

    assert messages == [
        {"role": "user", "content": "问"},
        {"role": "assistant", "content": "答"},
        {"role": "assistant", "content": "第二答"},
    ]
    assert stats["tool_messages"] == 0


def test_segment_without_matching_log_falls_back_to_turn_text(db: SwarmDB) -> None:
    session_id = _seed_session(db)
    _seed_turn(db, session_id, role="user", content="问", created_at=1000.0)
    _seed_turn(
        db,
        session_id,
        role="architect",
        content="答",
        created_at=1002.0,
        segments=[
            {"kind": "tool", "name": "read_file", "call_id": "call_x"},
        ],
    )

    service = SwarmService(AppPaths(), db=db)
    messages = service._chat_history(session_id)

    assert messages == [
        {"role": "user", "content": "问"},
        {"role": "assistant", "content": "答"},
    ]


# ---------------------------------------------------------------------------
# (e) 注入工具消息后 token 估算确实比改动前大
# ---------------------------------------------------------------------------


def test_tool_injection_increases_estimated_tokens(db: SwarmDB) -> None:
    session_id = _seed_session(db)
    _seed_turn(db, session_id, role="user", content="问", created_at=1000.0)
    _log(db, session_id, tool="read_file", summary="z" * 500, created_at=1001.0)
    _seed_turn(
        db,
        session_id,
        role="architect",
        content="答",
        created_at=1002.0,
        segments=[
            {"kind": "tool", "name": "read_file", "call_id": "call_1"},
            {"kind": "text", "text": "答"},
        ],
    )

    service = SwarmService(AppPaths(), db=db)
    messages, stats = service._chat_history_with_stats(session_id)
    after = sum(token_meter.estimate_text(str(item.get("content") or "")) for item in messages)
    # 改动前的行为（只有正文）
    before = sum(
        token_meter.estimate_text(str(item.get("content") or ""))
        for item in messages
        if item.get("role") != "tool" and not item.get("tool_calls")
    )
    assert stats["tool_messages"] == 1
    assert after > before
    assert stats["tool_chars"] == 500


# ---------------------------------------------------------------------------
# chat 工具输出必须落进 tool_execution_logs（注入/裁剪的唯一数据源）
# ---------------------------------------------------------------------------


def test_chat_executor_persists_tool_output_for_history(db: SwarmDB) -> None:
    session_id = _seed_session(db)
    executor = _ChatToolExecutor(
        context_extras={"db": db},
        worktree_path=str(Path.home()),
    )
    call = ToolCall(id="call_7", name="read_file", args={"path": "README.md"})
    outcome = ToolOutcome(call=call, ok=True, content="文件内容", duration_ms=12)

    executor._record_tool_outcome(session_id, call, outcome)

    rows = db.list_tool_logs(session_id, limit=10)
    assert len(rows) == 1
    assert rows[0]["tool_name"] == "read_file"
    assert rows[0]["result_summary"] == "文件内容"
    assert rows[0]["args"] == {"path": "README.md"}
    assert rows[0]["status"] == "ok"


def test_default_budget_constants_are_documented() -> None:
    """预算常量是模块级、可测的：值变了要让 /prune 的收益评估跟着变。"""

    assert CHAT_TOOL_HISTORY_CHARS >= 40_000
    assert CHAT_TOOL_HISTORY_KEEP_TURNS >= 1


@pytest.mark.asyncio
async def test_injected_history_survives_provider_adapters(db: SwarmDB) -> None:
    """注入形状必须被真实 provider 适配器接受：OpenAI 的 tool_calls/tool 配对、
    Anthropic 的 tool_use/tool_result 配对都不能出现孤儿。"""

    from koven.providers.adapters import anthropic_adapter, openai_compat

    session_id = _seed_session(db)
    _seed_turn(db, session_id, role="user", content="看下 README", created_at=1000.0)
    _log(
        db,
        session_id,
        tool="read_file",
        summary=READ_OUTPUT,
        created_at=1001.0,
        args={"path": "README.md"},
    )
    _seed_turn(
        db,
        session_id,
        role="architect",
        content="看完了。",
        created_at=1002.0,
        segments=[
            {"kind": "tool", "name": "read_file", "call_id": "call_1"},
            {"kind": "text", "text": "看完了。"},
        ],
    )
    messages = SwarmService(AppPaths(), db=db)._chat_history(session_id)

    normalized = openai_compat.normalize_messages(messages)
    assistant_calls = [
        call for item in normalized for call in item.get("tool_calls") or []
    ]
    tool_ids = [item["tool_call_id"] for item in normalized if item["role"] == "tool"]
    assert [call["id"] for call in assistant_calls] == tool_ids == ["call_1"]
    assert assistant_calls[0]["function"]["name"] == "read_file"

    _system, blocks = anthropic_adapter._messages(messages)
    uses = [block for item in blocks for block in item["content"] if block["type"] == "tool_use"]
    results = [
        block for item in blocks for block in item["content"] if block["type"] == "tool_result"
    ]
    assert [block["id"] for block in uses] == [block["tool_use_id"] for block in results] == ["call_1"]
    assert results[0]["content"] == READ_OUTPUT


# ---------------------------------------------------------------------------
# 端到端：真 harness 跑一次工具调用 → 下一轮历史里能看到它（并可用于 prune）
# ---------------------------------------------------------------------------


class _ScriptedGateway:
    """按步播放脚本的网关：一次 ``stream_chat`` 消费一个 step，并记录 messages。"""

    def __init__(self, steps: list[dict[str, Any]]) -> None:
        self.steps = list(steps)
        self.requests: list[list[dict[str, Any]]] = []

    def provider(self, provider_id: str = "") -> Any:  # pragma: no cover - 协议占位
        return type("P", (), {"id": provider_id or "fake", "type": "openai"})()

    async def stream_chat(self, messages, tools=None, **kwargs):  # noqa: ANN001
        from koven.providers.types import NormalizedChunk, TokenUsage

        self.requests.append([dict(message) for message in messages])
        step = self.steps.pop(0) if self.steps else {"text": "（脚本耗尽）"}
        for chunk in step.get("chunks") or []:
            yield chunk
        if step.get("text"):
            yield NormalizedChunk(kind="text", text=str(step["text"]))
        yield NormalizedChunk(
            kind="usage", usage=TokenUsage(prompt_tokens=10, completion_tokens=5)
        )
        yield NormalizedChunk(kind="done", finish_reason="stop")

    async def aclose(self) -> None:  # pragma: no cover - 组合根关闭路径
        return None


@pytest.mark.asyncio
async def test_real_chat_turn_injects_its_own_tool_output_next_round(
    home: Path, tmp_path: Path
) -> None:
    """真执行 read_file → 落 tool_execution_logs → 下一轮历史注入 role=tool。"""

    from koven.providers.types import NormalizedChunk

    workspace = tmp_path / "ws-e2e"
    workspace.mkdir()
    (workspace / "greet.py").write_text('def greet():\n    return "hello"\n', encoding="utf-8")
    database = SwarmDB(AppPaths().db_path)
    try:
        project = database.create_project(
            name="history-e2e",
            root_path=str(workspace),
            vcs_type="plain",
            default_dod_commands=["python -m pytest -q"],
        )
        session_id = str(
            database.create_session(
                project_id=str(project["id"]),
                title="history-e2e",
                workspace_mode="plain",
                worktree_path=str(workspace),
                base_branch="main",
            )["id"]
        )
        gateway = _ScriptedGateway(
            [
                {
                    "chunks": [
                        NormalizedChunk(
                            kind="tool_call",
                            tool_call_index=0,
                            tool_call_id="call_e2e",
                            tool_call_name="read_file",
                            arguments_delta=json.dumps({"path": "greet.py"}),
                        )
                    ]
                },
                {"text": "读完了。"},
                {"text": "第二轮。"},
            ]
        )
        service = SwarmService(AppPaths(), db=database, gateway=gateway)

        first = await service.run_turn(session_id, "读下 greet.py")
        assert first["ok"] is True, first

        # 工具输出真的落库了（历史注入与 prune 的唯一数据源）
        logs = database.list_tool_logs(session_id, limit=10)
        assert [row["tool_name"] for row in logs] == ["read_file"], logs
        assert "def greet" in str(logs[0]["result_summary"])

        second = await service.run_turn(session_id, "再确认一下")
        assert second["ok"] is True, second

        history_seen = gateway.requests[2]
        tool_messages = [item for item in history_seen if item.get("role") == "tool"]
        assert len(tool_messages) == 1, history_seen
        assert "def greet" in str(tool_messages[0]["content"])
        # 成对：声明和结果都在，且 id 对得上
        call_ids = [
            str(call.get("id"))
            for item in history_seen
            for call in item.get("tool_calls") or []
        ]
        assert tool_messages[0]["tool_call_id"] in call_ids
    finally:
        database.close()
