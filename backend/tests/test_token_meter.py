"""A-008：``core.token_meter`` 行为测试（CJK 感知估算 / usage 锚点增量 / 压力占比）。

全部数据落在仓库内 ``.tmp/meter-home``（``DEV_SWARM_HOME`` 注入），不写 C 盘
用户目录；断言只依赖真实 ``SwarmDB`` 写入的 ``chat_turns``，不 mock 被测函数。
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Iterator

import pytest

from dev_swarm.core.db import SwarmDB
from dev_swarm.core.token_meter import (
    BASELINE_ESTIMATED,
    BASELINE_USAGE,
    ROLE_FRAME_TOKENS,
    ProviderUsage,
    TokenMeter,
    estimate_message,
    estimate_text,
    measure,
    pressure,
)
from dev_swarm.storage.paths import AppPaths

REPO_ROOT = Path(__file__).resolve().parents[2]
DB_HOME = REPO_ROOT / ".tmp" / "meter-home"

CJK_1000 = "中" * 1000
ASCII_1000 = "a" * 1000
MIXED_CHUNK = "执行 npm test 并检查 输出：OK\n"


@pytest.fixture()
def db(monkeypatch: pytest.MonkeyPatch) -> Iterator[SwarmDB]:
    shutil.rmtree(DB_HOME, ignore_errors=True)
    DB_HOME.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DEV_SWARM_HOME", str(DB_HOME))
    database = SwarmDB(AppPaths().db_path)
    try:
        yield database
    finally:
        database.close()
        shutil.rmtree(DB_HOME, ignore_errors=True)


def _seed_session(db: SwarmDB, title: str = "meter") -> dict:
    project = db.create_project(name="a-008", root_path=str(DB_HOME / "repo"))
    return db.create_session(project_id=project["id"], title=title)


def _add_turns(db: SwarmDB, session_id: str, count: int, text: str, role: str = "user") -> None:
    for _ in range(count):
        db.add_chat_turn(session_id=session_id, role=role, content=text)


# ---------------------------------------------------------------------------
# 1. 估算规则：CJK / ASCII / 空白 / 单调
# ---------------------------------------------------------------------------


def test_cjk_1000_chars_costs_far_more_than_ascii_1000_chars() -> None:
    cjk = estimate_text(CJK_1000)
    ascii_ = estimate_text(ASCII_1000)

    # CJK 1 char ≈ 1 token；ASCII 4 chars ≈ 1 token
    assert cjk == 1000
    assert ascii_ == 250
    assert cjk / ascii_ >= 3.5, f"中文被低估：{cjk} vs {ascii_}"
    # 两者都必须在合理区间，而不是极端值
    assert 200 <= ascii_ <= 300
    assert 800 <= cjk <= 1200


def test_whitespace_and_empty_text_are_cheap_but_non_zero() -> None:
    assert estimate_text("") == 0
    assert estimate_text(None) == 0
    assert estimate_text("      ") == 1  # 6 空白 ≈ 1 token
    assert estimate_text(" " * 600) == 100
    # 换行/制表符同属空白，不按 ASCII 的 1/4 计
    assert estimate_text("\n\t") == 1
    assert estimate_text("中 文") == 3  # 2 CJK + 1 空白(ceil(1/6))


def test_mixed_text_is_monotonic_and_never_raises() -> None:
    chunk = MIXED_CHUNK
    mixed_1000 = (chunk * 30)[:1000]
    counts = [estimate_text(mixed_1000[:n]) for n in (0, 10, 50, 100, 500, 1000)]

    assert counts == sorted(counts)
    assert len(set(counts)) == len(counts), f"更长文本必须 token 更多：{counts}"
    # 混排 1000 字：既不能按纯 ASCII 的 250 估（会低估），也不该按 1 char = 1 token
    assert 300 <= counts[-1] <= 800, counts[-1]
    assert counts[-1] > estimate_text(ASCII_1000)
    assert counts[-1] < estimate_text(CJK_1000)


def test_estimate_message_adds_fixed_role_frame_only() -> None:
    assert ROLE_FRAME_TOKENS == 4
    for role in ("user", "assistant", "system"):
        assert estimate_message(role, CJK_1000) - estimate_text(CJK_1000) == 4
        assert estimate_message(role, "") == 4
    # 角色名长短不影响固定框开销
    assert estimate_message("user", "hello") == estimate_message("a-very-long-role-name", "hello")


# ---------------------------------------------------------------------------
# 2. 纯读测量：节点、based_on_seq、空会话
# ---------------------------------------------------------------------------


def test_measure_reports_nodes_and_based_on_seq_from_chat_turns(db: SwarmDB) -> None:
    session = _seed_session(db)
    _add_turns(db, session["id"], 2, "第一轮", role="user")
    _add_turns(db, session["id"], 1, "第二轮", role="assistant")

    result = measure(session["id"], db=db)

    assert result.based_on_seq == 3
    assert [n.seq for n in result.nodes] == [1, 2, 3]
    assert [n.role for n in result.nodes] == ["user", "user", "assistant"]
    assert result.nodes[0].tokens == estimate_message("user", "第一轮")
    assert result.surface_tokens == sum(n.tokens for n in result.nodes)
    assert result.surface_delta == result.surface_tokens  # 无锚点 = 全量增量
    assert result.total_tokens == result.surface_tokens
    assert result.baseline == BASELINE_ESTIMATED
    assert result.output_reserve == 0


def test_based_on_seq_is_monotonic_when_session_grows(db: SwarmDB) -> None:
    session = _seed_session(db)
    seqs = [measure(session["id"], db=db).based_on_seq]
    for _ in range(3):
        _add_turns(db, session["id"], 2, "新增一轮对话内容")
        seqs.append(measure(session["id"], db=db).based_on_seq)

    assert seqs == [0, 2, 4, 6]
    assert seqs == sorted(seqs)


def test_unknown_session_returns_empty_measurement_without_raising(db: SwarmDB) -> None:
    empty = measure("sess-does-not-exist", db=db)

    assert empty.based_on_seq == 0
    assert empty.nodes == ()
    assert empty.surface_tokens == empty.surface_delta == empty.total_tokens == 0
    assert empty.baseline == BASELINE_ESTIMATED
    assert pressure("sess-does-not-exist", 8000, db=db) == 0.0
    # 不存在的库文件也不能为了「读」而建库
    assert not (DB_HOME / "ghost-home").exists()


def test_output_reserve_is_added_only_to_total(db: SwarmDB) -> None:
    session = _seed_session(db)
    _add_turns(db, session["id"], 1, "hello world")
    result = measure(session["id"], db=db, output_reserve=4096)

    assert result.surface_tokens == estimate_message("user", "hello world")
    assert result.output_reserve == 4096
    assert result.total_tokens == result.surface_tokens + 4096


# ---------------------------------------------------------------------------
# 3. usage 锚点：只对锚点之后的 turn 估增量
# ---------------------------------------------------------------------------


def test_usage_anchor_replaces_history_and_prices_only_new_turns(db: SwarmDB) -> None:
    session = _seed_session(db)
    _add_turns(db, session["id"], 10, "会" * 50)  # 10 × (50 + 4) = 540 估算

    before = measure(session["id"], db=db)
    assert before.based_on_seq == 10
    assert before.surface_tokens == 540

    _add_turns(db, session["id"], 2, "新" * 200)  # 2 × (200 + 4) = 408

    anchored = measure(
        session["id"],
        db=db,
        provider_usage={"prompt_tokens": 5000, "cached_tokens": 3000, "based_on_seq": 10},
    )

    # 手算：真实基线 5000 + 新增 2 轮（200 中文字 + 4 框）× 2 = 5408
    expected_total = 5000 + 2 * (200 + ROLE_FRAME_TOKENS)
    assert anchored.baseline == BASELINE_USAGE
    assert anchored.based_on_seq == 12
    assert anchored.surface_delta == 408
    assert anchored.total_tokens == expected_total == 5408
    assert abs(anchored.total_tokens - expected_total) / expected_total < 0.02
    # 锚点确实生效：total 不再等于全量估算的 surface
    assert anchored.surface_tokens == 540 + 408 == 948
    assert anchored.total_tokens != anchored.surface_tokens
    assert anchored.provider_prompt_tokens == 5000
    assert anchored.cached_tokens == 3000
    assert anchored.provider_anchor_seq == 10
    assert anchored.surface_tokens == sum(n.tokens for n in anchored.nodes)


def test_usage_anchor_accepts_provider_usage_object_and_clamps_delta_to_anchor(db: SwarmDB) -> None:
    session = _seed_session(db)
    _add_turns(db, session["id"], 3, "abc")
    usage = ProviderUsage(prompt_tokens=1234, cached_tokens=0, based_on_seq=3)

    same_seq = measure(session["id"], db=db, provider_usage=usage)
    assert same_seq.baseline == BASELINE_USAGE
    assert same_seq.surface_delta == 0
    assert same_seq.total_tokens == 1234

    _add_turns(db, session["id"], 1, "x" * 400)  # 400 ASCII → 100 + 4
    grown = measure(session["id"], db=db, provider_usage=usage)
    assert grown.surface_delta == 104
    assert grown.total_tokens == 1338


def test_unaligned_or_malformed_usage_falls_back_to_estimated(db: SwarmDB) -> None:
    session = _seed_session(db)
    _add_turns(db, session["id"], 2, "内容")

    # 缺 based_on_seq：无法判断覆盖范围，不猜
    no_anchor = measure(session["id"], db=db, provider_usage={"prompt_tokens": 9000})
    assert no_anchor.baseline == BASELINE_ESTIMATED
    assert no_anchor.total_tokens == no_anchor.surface_tokens

    # 锚点指向未来（seq 99 > 当前 2）：不能把用量贴到更短的历史上
    future = measure(
        session["id"], db=db, provider_usage={"prompt_tokens": 9000, "based_on_seq": 99}
    )
    assert future.baseline == BASELINE_ESTIMATED
    assert future.total_tokens == future.surface_tokens

    with pytest.raises(ValueError):
        measure(session["id"], db=db, provider_usage={"cached_tokens": 1})
    with pytest.raises(TypeError):
        measure(session["id"], db=db, provider_usage=42)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 4. pressure：0..1 占比与非法窗口
# ---------------------------------------------------------------------------


def test_pressure_rejects_non_positive_context_window(db: SwarmDB) -> None:
    session = _seed_session(db)
    for bad in (0, -1, -8000):
        with pytest.raises(ValueError):
            pressure(session["id"], bad, db=db)
        with pytest.raises(ValueError):
            TokenMeter(db).pressure(session["id"], bad)


def test_pressure_exceeds_80_percent_for_100_large_turns_in_8k_window(db: SwarmDB) -> None:
    session = _seed_session(db)
    _add_turns(db, session["id"], 100, "长" * 100)  # 每轮 104 token，共 10400

    ratio = pressure(session["id"], 8000, db=db)
    assert ratio > 0.8
    assert ratio == 1.0  # 超过窗口时截断到 1.0，不返回 >1 的比值
    assert 0.0 <= ratio <= 1.0

    half = pressure(session["id"], 20_800, db=db)  # 10400 / 20800 = 0.5
    assert half == pytest.approx(0.5)


# ---------------------------------------------------------------------------
# 5. 纯读契约：测量不写库
# ---------------------------------------------------------------------------


def test_measure_never_writes_to_the_database(db: SwarmDB) -> None:
    session = _seed_session(db)
    _add_turns(db, session["id"], 5, "只读检查内容")

    def snapshot() -> dict[str, object]:
        conn = db.connection
        tables = [
            "chat_turns",
            "board_messages",
            "working_memory_items",
            "swarm_sessions",
            "projects",
        ]
        counts = {
            table: conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"]
            for table in tables
        }
        return {
            "counts": counts,
            "max_seq": conn.execute(
                "SELECT COALESCE(MAX(seq), 0) AS s FROM chat_turns WHERE session_id = ?",
                (session["id"],),
            ).fetchone()["s"],
            "updated_at": db.get_session(session["id"])["updated_at"],  # type: ignore[index]
        }

    before = snapshot()
    for _ in range(2):
        measure(
            session["id"],
            db=db,
            context_window=8000,
            output_reserve=512,
            provider_usage={"prompt_tokens": 777, "based_on_seq": 5},
        )
        pressure(session["id"], 8000, db=db)
    after = snapshot()

    assert after == before
