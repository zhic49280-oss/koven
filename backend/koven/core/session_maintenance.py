"""会话维护动作（手动强制折叠 / 裁剪旧工具输出），core 层。

两个动作与自动压缩同源，但由用户显式触发、结果可见：

1. :func:`compact_session` —— **强制折叠**（``force=True``）早期轮次。窗口只认
   ``model_catalog``（经 :func:`koven.core.session_usage.resolve_context_window`），
   取不到就是 ``None`` + ``window_source="unavailable"``，**绝不拿估算值当窗口**。
2. :func:`prune_session` —— 把**可重放**的旧工具输出替换成一行占位
   ``[已裁剪 <tool>：<原字符数> 字符，可重新调用获取]``，并把每一次裁剪写进
   ``tool_prune_runs``（迁移 v13，只追加）。最近 ``keep_recent_turns`` 轮一律不动。

不变量（两边都成立）：

- **不许静默**：``before_*`` / ``after_*`` 是真实测量（``token_meter``）；没有可测
  内容时为 ``None``，不用 0 顶替。
- **不假装压了**：没有可折叠 / 可裁剪的内容时 ``ok=True`` + 计数 0 + ``reason``，
  且 ``before == after``。
- **串行**：同一会话的维护动作共用一把进程内锁（``session_lock``）；``compaction_runs``
  只记录阶段，不提供互斥，两个并发 compact 会重复标记，因此锁是必需的。

测量口径（写清楚以免误读）：

- 折叠的 ``after_tokens`` = ``before_tokens - freed_tokens``。``token_meter.measure``
  只认 ``chat_turns`` 行，不认识 ``is_compacted``；折叠释放的是**装配后**的上下文
  （折叠轮次被索引替换），``freed_tokens`` 正是 ``memory_compactor`` 里
  「被折轮次 token − 索引 token」的差额。
- 裁剪的 ``tokens_*`` = 被裁工具输出面的 ``token_meter.estimate_text`` 估算总量。
  工具输出**不在** ``chat_turns`` 里（存在 ``tool_execution_logs.result_summary``），
  所以会话上下文的 ``measure`` 不会因裁剪变化；这里如实报告被裁面的变化，并在
  ``token_source`` 标明来源，不把两个不同口径的数字混成一个。
"""

from __future__ import annotations

import re
import threading
from collections import Counter
from typing import Any, Iterable, Mapping, Optional

from koven.core import token_meter
from koven.core.db import SwarmDB, require_session_id
from koven.core.memory_compactor import fold_session
from koven.core.session_usage import (
    WINDOW_SOURCE_CATALOG,
    WINDOW_SOURCE_UNAVAILABLE,
    resolve_context_window,
)

__all__ = [
    "COMPACT_STRATEGY",
    "DEFAULT_PRUNE_KEEP_RECENT_TURNS",
    "PRUNE_PLACEHOLDER_PREFIX",
    "TOKEN_SOURCE_TOOL_OUTPUTS",
    "compact_session",
    "prune_placeholder",
    "prune_session",
    "session_lock",
]

#: 折叠策略标识（响应里的 ``strategy``，前端据此区分手动折叠与自动压缩）。
COMPACT_STRATEGY = "fold"
#: 裁剪默认保护最近 3 轮（本卡契约）。
DEFAULT_PRUNE_KEEP_RECENT_TURNS = 3
#: 裁剪占位行的固定前缀（幂等判定用：已是占位行不再重复裁）。
PRUNE_PLACEHOLDER_PREFIX = "[已裁剪 "
#: 裁剪 ``tokens_*`` 的测量来源（工具输出面，不是 chat_turns 上下文）。
TOKEN_SOURCE_TOOL_OUTPUTS = "tool_outputs"

#: 证据编号形如 ``ev-xxxxxxxx``；输出里一旦出现就按「被证据引用」跳过。
_EVIDENCE_RE = re.compile(r"\bev-[A-Za-z0-9]{2,}\b")
_RATIO_DIGITS = 6

# ---- 进程内会话锁 ---------------------------------------------------------

_LOCKS: dict[str, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()


def session_lock(session_id: str) -> threading.RLock:
    """取该会话的进程内可重入锁（同一会话的折叠/裁剪串行执行）。"""

    sid = str(session_id or "")
    with _LOCKS_GUARD:
        lock = _LOCKS.get(sid)
        if lock is None:
            lock = threading.RLock()
            _LOCKS[sid] = lock
        return lock


# ---- 折叠 -----------------------------------------------------------------


def _ratio(tokens: Optional[int], window: Optional[int]) -> Optional[float]:
    if tokens is None or not window or int(window) <= 0:
        return None
    return round(int(tokens) / int(window), _RATIO_DIGITS)


def compact_session(
    db: SwarmDB,
    session_id: str,
    *,
    pressure_threshold: float,
    keep_recent_turns: int,
    force: bool = True,
) -> Optional[dict[str, Any]]:
    """强制折叠早期轮次；会话不存在返回 ``None``（api 层映射 404）。

    ``pressure_threshold`` / ``keep_recent_turns`` 由调用方从
    ``config.compression`` 传入（本层不读配置文件，便于测试给定值）。
    """

    sid = require_session_id(session_id)
    if db.get_session(sid) is None:
        return None

    window: Optional[int] = None
    window_source = WINDOW_SOURCE_UNAVAILABLE
    latest = db.latest_llm_request(sid)
    if latest is not None:
        window = resolve_context_window(
            str(latest.get("provider") or ""), str(latest.get("model") or "")
        )
        if window is not None:
            window_source = WINDOW_SOURCE_CATALOG

    meter = token_meter.TokenMeter(db)
    before_measure = meter.measure(sid)
    before_tokens: Optional[int] = (
        int(before_measure.total_tokens) if before_measure.nodes else None
    )

    keep = max(0, int(keep_recent_turns))
    with session_lock(sid):
        result = fold_session(
            db,
            sid,
            force=bool(force),
            context_window=window,
            pressure_threshold=float(pressure_threshold),
            keep_recent_turns=keep,
        )

    folded_turns = int(result.folded_count)
    freed = int(result.freed_tokens) if result.folded else 0
    after_tokens = (
        max(0, int(before_tokens) - freed) if before_tokens is not None else None
    )
    reason = "" if result.folded else "nothing_to_fold"

    return {
        "ok": True,
        "strategy": COMPACT_STRATEGY,
        "before_tokens": before_tokens,
        "after_tokens": after_tokens,
        "before_ratio": _ratio(before_tokens, window),
        "after_ratio": _ratio(after_tokens, window),
        "folded_turns": folded_turns,
        "keep_recent_turns": keep,
        "window": window,
        "window_source": window_source,
        "handoff_used": bool(result.handoff_used),
        "reason": reason,
        # 折叠走 compaction_runs 的 started→pruned→committed，run id 供排障对齐。
        "compaction_run_id": result.compaction_run_id,
    }


# ---- 裁剪 -----------------------------------------------------------------


def prune_placeholder(tool: str, chars: int) -> str:
    """裁剪后的占位行（固定格式，便于幂等判定与人工核对）。"""

    return f"{PRUNE_PLACEHOLDER_PREFIX}{tool}：{int(chars)} 字符，可重新调用获取]"


def _turn_seq_for(created_at: float, user_turns: Iterable[Mapping[str, Any]]) -> int:
    """工具输出归属的 user 轮 ``seq``：创建时间不晚于该输出的**最新** user 轮。

    取满足条件的最大 ``seq``（而不是遇到第一个不满足的就停）：``created_at``
    在旧数据里可能不严格随 ``seq`` 递增（导入/回填/时钟漂移），取最大 seq
    会让归属偏向「更新的轮次」→ 更容易落进保留窗口 → 更保守。
    找不到所属轮返回 0——宁可留空也不编一个轮号。
    """

    seq = 0
    for turn in user_turns:
        if float(turn.get("created_at") or 0.0) <= created_at:
            seq = max(seq, int(turn.get("seq") or 0))
    return seq


def _evidence_referenced(row: Mapping[str, Any]) -> bool:
    """输出（或其参数）里出现 ``ev-*`` 编号即视为被证据引用，绝不裁。"""

    summary = str(row.get("result_summary") or "")
    if _EVIDENCE_RE.search(summary):
        return True
    args = row.get("args")
    return bool(args) and bool(_EVIDENCE_RE.search(str(args)))


def prune_session(
    db: SwarmDB,
    session_id: str,
    *,
    keep_recent_turns: int = DEFAULT_PRUNE_KEEP_RECENT_TURNS,
    prunable_tools: Iterable[str] | None = None,
    canonicalize: Any = None,
) -> Optional[dict[str, Any]]:
    """裁剪旧的可重放工具输出；会话不存在返回 ``None``（api 层映射 404）。

    ``prunable_tools`` 必须由调用方从工具注册表推导后传入
    （见 :mod:`koven.tools.prune_policy`）；core 层不 import ``tools``（分层约束），
    因此这里没有默认白名单——传 ``None`` 等于「一个都不裁」。
    """

    sid = require_session_id(session_id)
    if db.get_session(sid) is None:
        return None

    allowed = frozenset(str(name) for name in (prunable_tools or ()))
    normalize = canonicalize if callable(canonicalize) else (lambda name: str(name or "").strip())
    keep = max(0, int(keep_recent_turns))

    turns = db.list_turns(sid, limit=1_000_000)
    #: 「轮」的锚点：优先 user 轮（一轮 = 一条 user 起头）；没有任何 user 轮时
    #: 退化为「最近 K 条 turn」——否则协作/worker 会话永远无从判定边界而一条都裁不动。
    user_turns = [turn for turn in turns if str(turn.get("role") or "") == "user"]
    boundary_turns = user_turns or turns
    # 连一条 turn 都没有就无从判定「最近 K 轮」——保守起来一个都不裁。
    protect_all = not boundary_turns
    protected_floor = 0
    if not protect_all and keep > 0:
        protected_floor = int(boundary_turns[-keep:][0].get("seq") or 0)

    rows = db.list_tool_logs(sid, limit=1_000_000)
    scope: list[dict[str, Any]] = []
    for row in rows:
        tool = normalize(str(row.get("tool_name") or ""))
        if tool not in allowed:
            continue
        # 失败结果（status != ok）一律不动：错误证据必须可复核。
        if str(row.get("status") or "") != "ok":
            continue
        summary = str(row.get("result_summary") or "")
        if not summary or summary.startswith(PRUNE_PLACEHOLDER_PREFIX):
            continue
        scope.append({**row, "_tool": tool, "_summary": summary})

    tokens_before = (
        sum(token_meter.estimate_text(item["_summary"]) for item in scope) if scope else None
    )
    tokens_after = tokens_before
    pruned_items = 0
    pruned_chars = 0
    saved_tokens = 0
    by_tool: Counter[str] = Counter()

    if scope:
        with session_lock(sid):
            # 锁内逐条改写：先换 ``result_summary``，再写审计行（顺序保证
            # 「改了却没有账本」不会发生——账本写失败时这一条不算裁过）。
            for item in scope:
                turn_seq = _turn_seq_for(float(item.get("created_at") or 0.0), boundary_turns)
                if protect_all or (keep > 0 and turn_seq >= protected_floor):
                    continue
                if keep > 0 and turn_seq <= 0:
                    # 归属不明（找不到所属轮）时保守不动：裁错的代价比多留一条大。
                    continue
                if _evidence_referenced(item):
                    continue
                tool = str(item["_tool"])
                summary = str(item["_summary"])
                placeholder = prune_placeholder(tool, len(summary))
                if len(placeholder) >= len(summary):
                    # 占位行不比原文短：裁了也不省，别动它。
                    continue
                if not db.overwrite_tool_log_summary(int(item["id"]), placeholder):
                    continue
                db.record_tool_prune_run(
                    session_id=sid, turn_seq=turn_seq, tool=tool, chars=len(summary)
                )
                pruned_items += 1
                pruned_chars += len(summary)
                by_tool[tool] += 1
                saved_tokens += max(
                    0,
                    token_meter.estimate_text(summary)
                    - token_meter.estimate_text(placeholder),
                )

    if tokens_before is not None:
        tokens_after = max(0, int(tokens_before) - int(saved_tokens))

    return {
        "ok": True,
        "pruned_items": pruned_items,
        "pruned_chars": pruned_chars,
        "tokens_before": tokens_before,
        "tokens_after": tokens_after,
        "kept_recent_turns": keep,
        "by_tool": dict(sorted(by_tool.items())),
        "token_source": TOKEN_SOURCE_TOOL_OUTPUTS,
        "reason": "pruned" if pruned_items else "no_prunable_outputs",
    }
