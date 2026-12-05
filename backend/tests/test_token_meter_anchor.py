"""token 计量「provider prompt_tokens 锚点 + 只估增量」的行为测试。

覆盖本卡契约（全部落在真实 SQLite + 真实 ``LLMGateway``，不 mock 被测函数）：

(a) 没有锚点 → ``baseline='estimated'``，``total = 全量估算``；
(b) 写入真实用量锚点 → ``baseline='usage'``，``total = prompt_tokens + 增量估算``；
(c) 已计价消息被改写 / 折叠 / 裁短 → 锚点作废，退回 ``estimated``；
(d) ``cached_tokens`` 只保留在字段里，不进上下文占用；
(e) 网关成功调用结束后真的会把 usage 落成锚点（fail-safe：失败调用不落）。

数据落 ``tmp_path``（``KOVEN_HOME`` 注入），锚点表是进程内字典，所以每个用例
前后都 ``clear_anchors()``，避免用例互相污染。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, Iterator

import httpx
import pytest

from koven.core import token_meter
from koven.core.db import SwarmDB
from koven.core.token_meter import (
    BASELINE_ESTIMATED,
    BASELINE_USAGE,
    ROLE_FRAME_TOKENS,
    ProviderUsage,
    anchor_for,
    clear_anchors,
    content_fingerprint,
    measure,
    record_provider_usage,
)
from koven.providers.gateway import LLMGateway
from koven.providers.types import ProviderConfig, merge_tool_calls
from koven.providers.usage_hooks import usage_sink_count
from koven.storage.paths import AppPaths


@pytest.fixture(autouse=True)
def clean_anchors() -> Iterator[None]:
    clear_anchors()
    try:
        yield
    finally:
        clear_anchors()


@pytest.fixture()
def db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[SwarmDB]:
    home = tmp_path / "home"
    monkeypatch.setenv("KOVEN_HOME", str(home))
    database = SwarmDB(AppPaths().db_path)
    try:
        yield database
    finally:
        database.close()


def seed_session(db: SwarmDB, title: str = "anchor") -> str:
    project = db.create_project(name="token-anchor", root_path="E:/vscode/koven-agent")
    return str(db.create_session(project_id=project["id"], title=title)["id"])


def add_turns(db: SwarmDB, session_id: str, count: int, text: str, role: str = "user") -> None:
    for _ in range(count):
        db.add_chat_turn(session_id=session_id, role=role, content=text)


# ---------------------------------------------------------------------------
# (a) 无锚点：保持字符估算
# ---------------------------------------------------------------------------


def test_without_anchor_measurement_stays_estimated(db: SwarmDB) -> None:
    sid = seed_session(db)
    add_turns(db, sid, 3, "中" * 100)

    result = measure(sid, db=db)

    # 每轮 100 CJK + 4 角色框
    assert result.surface_tokens == 3 * (100 + ROLE_FRAME_TOKENS)
    assert result.total_tokens == result.surface_tokens
    assert result.baseline == BASELINE_ESTIMATED
    assert result.provider_prompt_tokens is None
    assert result.provider_anchor_seq is None
    assert result.anchor_fingerprint is None
    assert anchor_for(sid) is None


# ---------------------------------------------------------------------------
# (b) 有锚点：total = prompt_tokens + 增量估算
# ---------------------------------------------------------------------------


def test_recorded_anchor_prices_only_new_turns(db: SwarmDB) -> None:
    sid = seed_session(db)
    add_turns(db, sid, 10, "会" * 50)  # 10 × 54 = 540 估算

    before = measure(sid, db=db)
    assert before.based_on_seq == 10
    assert before.surface_tokens == 540

    anchor = record_provider_usage(
        sid, ProviderUsage(prompt_tokens=5000, cached_tokens=0), db=db
    )
    assert anchor is not None
    assert anchor.based_on_seq == 10
    assert anchor.turn_count == 10
    assert anchor.char_count == 10 * 50
    assert len(anchor.fingerprint) == 64
    assert anchor_for(sid) == anchor

    # 锚点覆盖全部 10 轮：此刻 total 就是 provider 报的 5000，没有任何增量
    anchored = measure(sid, db=db)
    assert anchored.baseline == BASELINE_USAGE
    assert anchored.provider_prompt_tokens == 5000
    assert anchored.provider_anchor_seq == 10
    assert anchored.surface_delta == 0
    assert anchored.total_tokens == 5000
    assert anchored.anchor_fingerprint == anchor.fingerprint
    # 全量估算仍然可读（对比用），但不参与 total
    assert anchored.surface_tokens == 540

    add_turns(db, sid, 2, "新" * 200)  # 2 × 204 = 408 增量

    grown = measure(sid, db=db)
    assert grown.based_on_seq == 12
    assert grown.baseline == BASELINE_USAGE
    assert grown.surface_delta == 2 * (200 + ROLE_FRAME_TOKENS)
    assert grown.total_tokens == 5000 + 2 * (200 + ROLE_FRAME_TOKENS) == 5408
    # 增量是真的被加了：不等于锚点值，也不等于全量估算
    assert grown.total_tokens not in (5000, grown.surface_tokens)

    # 显式 provider_usage 仍然优先（worker_loop 的 in-memory 锚点路径）
    explicit = measure(sid, db=db, provider_usage={"prompt_tokens": 7000, "based_on_seq": 12})
    assert explicit.baseline == BASELINE_USAGE
    assert explicit.total_tokens == 7000
    assert explicit.anchor_fingerprint is None  # 显式锚点无法核验指纹


def test_record_anchor_uses_explicit_seq_as_watermark(db: SwarmDB) -> None:
    sid = seed_session(db)
    add_turns(db, sid, 6, "历史" * 20)

    # 声明这次请求只发到第 4 轮（后续 2 轮是本进程后来追加的）
    anchor = record_provider_usage(sid, {"prompt_tokens": 3000}, seq=4, db=db)
    assert anchor is not None and anchor.based_on_seq == 4

    result = measure(sid, db=db)
    assert result.baseline == BASELINE_USAGE
    assert result.surface_delta == 2 * (40 + ROLE_FRAME_TOKENS)
    assert result.total_tokens == 3000 + 2 * (40 + ROLE_FRAME_TOKENS)


# ---------------------------------------------------------------------------
# (c) 已计价消息变了 → 锚点失效
# ---------------------------------------------------------------------------


def _rewrite_turn(db: SwarmDB, session_id: str, seq: int, content: str) -> None:
    """模拟 prune / 重生成：同一 seq 的正文被改写（真实 SQL，不是 mock）。"""
    with db.tx() as conn:
        conn.execute(
            "UPDATE chat_turns SET content = ? WHERE session_id = ? AND seq = ?",
            (content, session_id, seq),
        )


def test_rewriting_a_priced_turn_invalidates_the_anchor(db: SwarmDB) -> None:
    sid = seed_session(db)
    add_turns(db, sid, 4, "原始内容" * 10)
    assert record_provider_usage(sid, {"prompt_tokens": 4000}, db=db) is not None

    _rewrite_turn(db, sid, 2, "[已裁剪] 旧工具输出被替换成占位")

    after = measure(sid, db=db)
    assert after.baseline == BASELINE_ESTIMATED
    assert after.total_tokens == after.surface_tokens
    assert after.provider_prompt_tokens is None
    assert after.provider_anchor_seq is None
    assert anchor_for(sid) is None  # 就地作废，不再反复误用


def test_folding_a_priced_turn_invalidates_the_anchor(db: SwarmDB) -> None:
    sid = seed_session(db)
    add_turns(db, sid, 4, "折叠前的正文" * 5)
    assert record_provider_usage(sid, {"prompt_tokens": 4000}, db=db) is not None

    turns = db.list_turns(sid)
    marked = db.mark_turns_compacted(session_id=sid, turn_ids=[turns[0]["id"]])
    assert marked == 1

    after = measure(sid, db=db)
    assert after.baseline == BASELINE_ESTIMATED
    assert anchor_for(sid) is None


def test_anchor_shorter_than_history_is_rejected(db: SwarmDB) -> None:
    sid = seed_session(db)
    add_turns(db, sid, 5, "长历史")
    assert record_provider_usage(sid, {"prompt_tokens": 4000}, db=db) is not None

    # 历史被裁到比锚点更短（只剩 2 轮）：旧锚点覆盖的消息已不存在
    with db.tx() as conn:
        conn.execute(
            "DELETE FROM chat_turns WHERE session_id = ? AND seq > 2", (sid,)
        )

    after = measure(sid, db=db)
    assert after.based_on_seq == 2
    assert after.baseline == BASELINE_ESTIMATED
    assert after.total_tokens == after.surface_tokens
    assert anchor_for(sid) is None


def test_fingerprint_tracks_seq_role_content_and_compaction() -> None:
    base = [{"seq": 1, "role": "user", "content": "ab"}]
    assert content_fingerprint(base) == content_fingerprint(list(base))

    changed = [
        base[0],
        {"seq": 2, "role": "assistant", "content": "unpriced-append"},
    ]
    # 追加（seq 超过锚点）不影响已计价前缀
    assert content_fingerprint(changed, 1) == content_fingerprint(base, 1)
    assert content_fingerprint(changed) != content_fingerprint(base)

    for mutate in (
        [{"seq": 1, "role": "user", "content": "ac"}],  # 正文
        [{"seq": 1, "role": "system", "content": "ab"}],  # role
        [{"seq": 9, "role": "user", "content": "ab"}],  # seq
        [{"seq": 1, "role": "user", "content": "ab", "is_compacted": 1}],  # 折叠
        [{"seq": 1, "role": "user", "content": "abc"}],  # 字符数
    ):
        assert content_fingerprint(mutate) != content_fingerprint(base), mutate


# ---------------------------------------------------------------------------
# (d) cached_tokens 只进字段，不进占用
# ---------------------------------------------------------------------------


def test_cached_tokens_are_reported_but_not_counted_as_occupancy(db: SwarmDB) -> None:
    sid = seed_session(db)
    add_turns(db, sid, 3, "缓存测试" * 10)

    record_provider_usage(sid, {"prompt_tokens": 2500, "cached_tokens": 2000}, db=db)
    result = measure(sid, db=db)

    assert result.baseline == BASELINE_USAGE
    assert result.cached_tokens == 2000
    assert result.provider_prompt_tokens == 2500
    # 缓存命中是价格折扣，不是额外的上下文占用
    assert result.total_tokens == 2500
    assert result.total_tokens != 2500 + 2000
    assert result.to_dict()["cached_tokens"] == 2000


# ---------------------------------------------------------------------------
# 落锚点的前置条件：不编数
# ---------------------------------------------------------------------------


def test_record_rejects_usage_without_real_prompt_tokens_or_messages(db: SwarmDB) -> None:
    sid = seed_session(db)

    # 没有任何已计价消息：不能拿 prompt_tokens 去贴空历史
    assert record_provider_usage(sid, {"prompt_tokens": 900}, db=db) is None
    assert anchor_for(sid) is None

    add_turns(db, sid, 2, "有内容")
    # provider 没报真实 prompt_tokens
    assert record_provider_usage(sid, {"prompt_tokens": 0}, db=db) is None
    assert record_provider_usage(sid, {"completion_tokens": 5}, db=db) is None
    # 声称覆盖到不存在的更远 seq
    assert record_provider_usage(sid, {"prompt_tokens": 900}, seq=99, db=db) is None
    # 空会话 id
    assert record_provider_usage("", {"prompt_tokens": 900}, db=db) is None
    assert anchor_for(sid) is None


# ---------------------------------------------------------------------------
# (e) gateway 成功调用 → 真实落锚（端到端，不 mock）
# ---------------------------------------------------------------------------


def sse_body(events: list[dict[str, Any]]) -> bytes:
    return "".join(
        "data: " + json.dumps(event, ensure_ascii=False) + "\n\n" for event in events
    ).encode("utf-8")


def make_provider() -> ProviderConfig:
    return ProviderConfig.from_dict(
        {
            "id": "openai-main",
            "type": "openai",
            "base_url": "https://fake.local/v1",
            "default_model": "gpt-test",
            "models": ["gpt-test"],
            "timeout_s": 5.0,
        }
    )


OK_EVENTS = [
    {"choices": [{"delta": {"role": "assistant", "content": "ack"}}]},
    {
        "choices": [{"delta": {}, "finish_reason": "stop"}],
        "usage": {
            "prompt_tokens": 4321,
            "completion_tokens": 7,
            "prompt_tokens_details": {"cached_tokens": 1234},
        },
    },
]


async def _drain(gateway: LLMGateway, session_id: str) -> list[Any]:
    chunks = []
    async for chunk in gateway.stream_chat(
        [{"role": "user", "content": "hi"}], None, session_id=session_id
    ):
        chunks.append(chunk)
    return chunks


def test_gateway_success_reports_usage_and_anchors_the_session(db: SwarmDB) -> None:
    sid = seed_session(db)
    add_turns(db, sid, 3, "网关前的历史")

    # core.token_meter 在 import 时注册了默认落锚点
    assert usage_sink_count() >= 1

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, content=sse_body(OK_EVENTS)))
    )
    gateway = LLMGateway([make_provider()], http_client=client, recorder=db.add_llm_request)
    try:
        chunks = asyncio.run(_drain(gateway, sid))
    finally:
        asyncio.run(gateway.aclose())

    assert merge_tool_calls(chunks) == []
    anchor = anchor_for(sid)
    assert anchor is not None, "网关成功调用必须把真实 usage 落成锚点"
    assert anchor.prompt_tokens == 4321
    assert anchor.cached_tokens == 1234
    assert anchor.based_on_seq == 3  # 本轮回复尚未写回 chat_turns

    measured = measure(sid, db=db)
    assert measured.baseline == BASELINE_USAGE
    assert measured.provider_prompt_tokens == 4321
    assert measured.cached_tokens == 1234
    assert measured.total_tokens == 4321


def test_gateway_failure_does_not_anchor(db: SwarmDB) -> None:
    sid = seed_session(db)
    add_turns(db, sid, 2, "失败前历史")
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(400, json={"error": {"message": "bad request"}})
        )
    )
    gateway = LLMGateway(
        [make_provider()], http_client=client, recorder=db.add_llm_request, max_attempts=1
    )
    try:
        with pytest.raises(Exception):
            asyncio.run(_drain(gateway, sid))
    finally:
        asyncio.run(gateway.aclose())

    assert anchor_for(sid) is None
    assert measure(sid, db=db).baseline == BASELINE_ESTIMATED


def test_probe_without_session_never_anchors(db: SwarmDB) -> None:
    """``probe`` 的 session_id 为空：广播必须被网关挡掉（不留空会话锚点）。"""
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, content=sse_body(OK_EVENTS)))
    )
    gateway = LLMGateway([make_provider()], http_client=client)
    try:
        result = asyncio.run(gateway.probe("openai-main", "gpt-test"))
    finally:
        asyncio.run(gateway.aclose())

    assert result["ok"] is True
    assert token_meter._ANCHORS == {}


def test_injected_surface_projection_never_drops_the_db_anchor(db: SwarmDB) -> None:
    """worker_loop 的内存 surface 与 chat_turns 不同域：不能拿它核验/作废 DB 锚点。"""
    sid = seed_session(db)
    add_turns(db, sid, 3, "真库历史")
    anchor = record_provider_usage(sid, {"prompt_tokens": 3000}, db=db)
    assert anchor is not None

    class _SurfaceTurns:
        """与 ``runtime.worker_loop._SurfaceTurns`` 同形：只有 list_turns。"""

        def __init__(self, rows: list[dict[str, Any]]) -> None:
            self._rows = rows

        def list_turns(self, session_id: str = "", limit: int = 200) -> list[dict[str, Any]]:
            return self._rows[: int(limit)]

    surface = _SurfaceTurns([{"seq": 1, "role": "system", "content": "in-memory prompt"}])
    projected = token_meter.TokenMeter(surface).measure(sid)  # type: ignore[arg-type]

    # 内存快照没有锚点语义 → 估算；但真库锚点必须原样保留
    assert projected.baseline == BASELINE_ESTIMATED
    assert anchor_for(sid) == anchor
    assert measure(sid, db=db).baseline == BASELINE_USAGE


# ---------------------------------------------------------------------------
# (f) 状态栏占比与压缩阈值共用同一口径
# ---------------------------------------------------------------------------


def test_status_bar_usage_switches_to_anchored_total(db: SwarmDB) -> None:
    from koven.core.session_usage import build_session_usage

    sid = seed_session(db)
    add_turns(db, sid, 4, "状态栏" * 10)
    db.add_llm_request(
        session_id=sid,
        provider="openai-main",
        model="gpt-test",
        prompt_tokens=2000,
        completion_tokens=10,
        cached_tokens=500,
        latency_ms=1000,
    )

    estimated = build_session_usage(db, sid)
    assert estimated is not None
    assert estimated["context"]["baseline"] == BASELINE_ESTIMATED
    assert estimated["context"]["used_tokens"] == 4 * (30 + ROLE_FRAME_TOKENS)

    record_provider_usage(sid, {"prompt_tokens": 2000, "cached_tokens": 500}, db=db)
    anchored = build_session_usage(db, sid)
    assert anchored is not None
    # 状态栏的 used_tokens 就是 token_meter 的 total_tokens（同一口径）
    assert anchored["context"]["used_tokens"] == 2000
    assert anchored["context"]["baseline"] == BASELINE_USAGE
    assert anchored["context"]["anchored_at_seq"] == 4
