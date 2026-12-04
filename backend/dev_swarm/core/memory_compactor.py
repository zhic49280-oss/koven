"""零 LLM 确定性折叠（P3-08 / A-009 / A-012）。

本模块只做**机械折叠**：把会话早期 ``chat_turns`` 标成 ``is_compacted=1``，并
按固定顺序拼装四分区工作记忆。默认路径**不产生任何模型调用**——这是 A-012 的
第一条红线：压缩不能靠一次不可验证的 LLM 摘要冒充事实。

四分区（顺序冻结）：

1. ``Active Decisions``：来自 ``working_memory_items.category='decision'``，
   **逐字保留**（不摘要、不改写、不排序改写内容）；
2. ``Fresh|Stale Pinned Facts``：来自 ``pinned_fact``，按锚点当前状态分
   ``fresh`` / ``stale``（``unknown`` 与找不到锚点都算 stale：无法自证即不可信）；
3. ``Open Questions``：来自 ``open_question``；
4. ``Evidence Ledger``：来自 ``evidence_ledger``，保留 ``ev-*`` 编号。

可选 ``handoff``（A-012）默认关闭：只有「折叠后仍超阈值」且调用方显式开启时，
才把**折叠后的索引**（分区文本 + 锚点状态 + 证据编号 + 机械 turn 索引）交给
注入的 ``handoff`` 可调用对象；**绝不重放任何旧 turn 正文**。产物最后附
``[compacted: N turns folded, M anchors stale, re-read required]``，并列出 stale
锚点路径，要求模型重读。

写前日志：每次真正折叠都用 ``compaction_runs`` 记录 ``started → pruned →
committed``（异常 → ``failed`` + 回滚未标记的 turn），满足 A-009。
"""

from __future__ import annotations


from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Optional

import dev_swarm.core.token_meter as token_meter
from dev_swarm.core.db import SwarmDB, require_session_id

__all__ = [
    "DEFAULT_KEEP_RECENT_TURNS",
    "DEFAULT_PRESSURE_THRESHOLD",
    "DEFAULT_TURN_TRIGGER",
    "HANDOFF_SECTIONS",
    "MemoryCompactor",
    "PARTITION_NAMES",
    "FoldResult",
    "PROTECT_HEAD_TURNS",
    "fold_session",
]

#: 默认压力阈值（与 P3-03 的 80% 一致）。
DEFAULT_PRESSURE_THRESHOLD = 0.8

#: 会话轮数触发线（05 P3-08 硬验收：40 轮）。
DEFAULT_TURN_TRIGGER = 40

#: 折叠后保留的最近轮数（保证模型仍有近期对话）。
DEFAULT_KEEP_RECENT_TURNS = 8

#: 永不折叠的头部轮数（system context + 含 Contract 的首个 user）。
PROTECT_HEAD_TURNS = 2

#: 四分区顺序（A-012 冻结）。
PARTITION_NAMES: tuple[str, ...] = (
    "Active Decisions",
    "Fresh|Stale Pinned Facts",
    "Open Questions",
    "Evidence Ledger",
)

#: A-012 规定的 handoff 八段模板（只作为提示骨架，不在此处调用模型）。
HANDOFF_SECTIONS: tuple[str, ...] = (
    "Primary Request",
    "Key Technical Concepts",
    "Files and Code",
    "Errors and Fixes",
    "Pending Jobs",
    "Current Work",
    "Next Step",
    "Critical Context",
)

#: 无法自证的状态一律按 stale 对待（与 ``refresh_session_grounding`` 同口径）。
_UNTRUSTED_ANCHOR_STATUSES = frozenset({"stale", "missing", "unknown"})


@dataclass(frozen=True)
class FoldResult:
    """一次折叠（或跳过）的不可变结果。"""

    session_id: str
    folded: bool
    folded_count: int = 0
    folded_turn_ids: tuple[str, ...] = ()
    group_id: str = ""
    compaction_run_id: Optional[int] = None
    pressure_before: Optional[float] = None
    pressure_after: Optional[float] = None
    freed_tokens: int = 0
    partitions: Mapping[str, str] = field(default_factory=dict)
    markdown: str = ""
    index_text: str = ""
    hint: str = ""
    stale_anchor_paths: tuple[str, ...] = ()
    active_decisions: tuple[str, ...] = ()
    handoff_used: bool = False
    handoff_prompt: str = ""
    handoff_output: str = ""
    llm_calls: int = 0
    reason: str = ""

    @property
    def output(self) -> str:
        """最终注入模型的文本：折叠产物（+ handoff）+ 压缩事实提示。"""
        body = self.handoff_output if self.handoff_used else self.markdown
        if not body:
            return ""
        return f"{body}\n\n{self.hint}" if self.hint else body

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "folded": self.folded,
            "folded_count": self.folded_count,
            "folded_turn_ids": list(self.folded_turn_ids),
            "group_id": self.group_id,
            "compaction_run_id": self.compaction_run_id,
            "pressure_before": self.pressure_before,
            "pressure_after": self.pressure_after,
            "freed_tokens": self.freed_tokens,
            "partitions": dict(self.partitions),
            "hint": self.hint,
            "stale_anchor_paths": list(self.stale_anchor_paths),
            "handoff_used": self.handoff_used,
            "llm_calls": self.llm_calls,
            "reason": self.reason,
        }


class MemoryCompactor:
    """确定性折叠器；``handoff`` 是唯一（可选）的模型调用点。"""

    def __init__(
        self,
        db: SwarmDB,
        *,
        meter: Optional[token_meter.TokenMeter] = None,
        handoff: Optional[Callable[[str], Any]] = None,
        handoff_enabled: bool = False,
    ) -> None:
        self._db = db
        self._meter = meter or token_meter.TokenMeter(db)
        self._handoff = handoff
        self._handoff_enabled = bool(handoff_enabled)

    # ---- 判定 ---------------------------------------------------------

    def should_fold(
        self,
        session_id: str,
        *,
        context_window: Optional[int] = None,
        pressure_threshold: float = DEFAULT_PRESSURE_THRESHOLD,
        turn_trigger: int = DEFAULT_TURN_TRIGGER,
        force: bool = False,
    ) -> bool:
        """轮数达到触发线或 ``token_meter`` 压力过阈值（只读，不写库）。"""
        sid = require_session_id(session_id)
        turns = self._db.list_turns(sid, limit=1_000_000)
        if force or len(turns) >= int(turn_trigger):
            return True
        if context_window:
            measurement = self._meter.measure(sid, context_window=int(context_window))
            return measurement.total_tokens / int(context_window) >= float(pressure_threshold)
        return False

    # ---- 主流程 -------------------------------------------------------

    def fold(
        self,
        session_id: str,
        *,
        context_window: Optional[int] = None,
        pressure_threshold: float = DEFAULT_PRESSURE_THRESHOLD,
        turn_trigger: int = DEFAULT_TURN_TRIGGER,
        keep_recent_turns: int = DEFAULT_KEEP_RECENT_TURNS,
        protect_head_turns: int = PROTECT_HEAD_TURNS,
        force: bool = False,
        reason: str = "pressure",
        run_id: str = "",
    ) -> FoldResult:
        """折叠早期轮次并按四分区重建工作记忆。

        未超预算 → 返回满分区的 ``folded=False`` 结果，**不写任何表**；
        真正折叠 → ``compaction_runs`` 走 ``started → pruned → committed``，
        任一步异常都写 ``failed`` 并把异常抛回调用方。
        """
        sid = require_session_id(session_id)
        if int(keep_recent_turns) < 0 or int(protect_head_turns) < 0:
            raise ValueError("keep_recent_turns / protect_head_turns 不能为负")
        turns = self._db.list_turns(sid, limit=1_000_000)
        measure = None
        pressure_before: Optional[float] = None
        if context_window:
            measure = self._meter.measure(sid, context_window=int(context_window))
            pressure_before = min(1.0, measure.total_tokens / int(context_window))

        triggered = bool(force) or len(turns) >= int(turn_trigger)
        if pressure_before is not None and pressure_before >= float(pressure_threshold):
            triggered = True

        partitions, stale_paths, decisions, anchor_index = self._build_partitions(sid)
        index_base = self._index_text(partitions, anchor_index, turns, [])
        markdown = self._render_partitions(partitions)

        if not triggered:
            hint = self._hint(0, stale_paths)
            return FoldResult(
                session_id=sid,
                folded=False,
                partitions=partitions,
                markdown=markdown,
                index_text=index_base,
                hint=hint,
                stale_anchor_paths=stale_paths,
                active_decisions=decisions,
                reason="below_budget",
            )

        cut = max(0, len(turns) - int(keep_recent_turns))
        head = min(int(protect_head_turns), len(turns))
        candidates = [
            turn
            for turn in turns[head:cut]
            if int(turn.get("is_compacted") or 0) == 0
        ]
        if not candidates:
            return FoldResult(
                session_id=sid,
                folded=False,
                partitions=partitions,
                markdown=markdown,
                index_text=index_base,
                hint=self._hint(0, stale_paths),
                stale_anchor_paths=stale_paths,
                active_decisions=decisions,
                pressure_before=pressure_before,
                reason="no_eligible_turns",
            )

        folded_ids = tuple(str(turn["id"]) for turn in candidates)
        from_seq = int(candidates[0].get("seq") or 0)
        to_seq = int(candidates[-1].get("seq") or 0)
        folded_tokens = sum(
            token_meter.estimate_message(turn.get("role"), turn.get("content"))
            for turn in candidates
        )
        index_text = self._index_text(partitions, anchor_index, turns, candidates)
        index_tokens = token_meter.estimate_text(index_text)
        freed_tokens = max(0, folded_tokens - index_tokens)

        compaction_run = self._db.start_compaction_run(
            session_id=sid,
            run_id=str(run_id or ""),
            reason=str(reason if reason in SwarmDB.COMPACTION_REASONS else "pressure"),
            shadowed_from_seq=from_seq,
            shadowed_to_seq=to_seq,
            meta={
                "method": "deterministic_fold",
                "turn_count_before": len(turns),
                "turn_trigger": int(turn_trigger),
                "pressure_threshold": float(pressure_threshold),
                "pressure_before": pressure_before,
                "context_window": int(context_window) if context_window else None,
                "keep_recent_turns": int(keep_recent_turns),
            },
        )
        group_id = f"cmp-{compaction_run}"
        handoff_used = False
        handoff_prompt = ""
        handoff_output = ""
        llm_calls = 0
        try:
            marked = self._db.mark_turns_compacted(
                session_id=sid, turn_ids=folded_ids, group_id=group_id
            )
            if marked != len(folded_ids):
                raise RuntimeError(
                    f"折叠标记不一致：期望 {len(folded_ids)}，实际 {marked}"
                )
            self._db.advance_compaction_run(
                compaction_run,
                "pruned",
                shadowed_from_seq=from_seq,
                shadowed_to_seq=to_seq,
                freed_tokens=freed_tokens,
                meta={"folded_turns": len(folded_ids), "method": "deterministic_fold"},
            )

            pressure_after = self._pressure_after(
                turns,
                folded_ids=set(folded_ids),
                index_text=index_text,
                context_window=context_window,
            )

            if (
                self._handoff_enabled
                and self._handoff is not None
                and pressure_after is not None
                and pressure_after >= float(pressure_threshold)
            ):
                handoff_prompt = self._handoff_prompt(index_text, stale_paths)
                handoff_output = str(self._handoff(handoff_prompt) or "")
                handoff_used = True
                llm_calls = 1

            self._db.finish_compaction_run(
                compaction_run,
                stage="committed",
                freed_tokens=freed_tokens,
                meta={
                    "folded_turns": len(folded_ids),
                    "folded_turn_ids": list(folded_ids),
                    "handoff_used": handoff_used,
                    "llm_calls": llm_calls,
                    "pressure_after": pressure_after,
                    "stale_anchors": list(stale_paths),
                    # 折叠索引（无 turn 正文）：快照据此给「已压缩」分隔行提供可展开摘要。
                    "summary": index_text,
                },
            )
        except Exception as exc:  # noqa: BLE001 - 失败必须落 failed 再抛
            try:
                self._db.finish_compaction_run(
                    compaction_run,
                    stage="failed",
                    error_code="COMPACTOR_ERROR",
                    meta={"error": str(exc)[:500], "method": "deterministic_fold"},
                )
            except Exception:  # pragma: no cover - 落库失败不掩盖原始异常
                pass
            raise

        hint = self._hint(len(folded_ids), stale_paths)
        return FoldResult(
            session_id=sid,
            folded=True,
            folded_count=len(folded_ids),
            folded_turn_ids=folded_ids,
            group_id=group_id,
            compaction_run_id=compaction_run,
            pressure_before=pressure_before,
            pressure_after=pressure_after,
            freed_tokens=freed_tokens,
            partitions=partitions,
            markdown=markdown,
            index_text=index_text,
            hint=hint,
            stale_anchor_paths=stale_paths,
            active_decisions=decisions,
            handoff_used=handoff_used,
            handoff_prompt=handoff_prompt,
            handoff_output=handoff_output,
            llm_calls=llm_calls,
            reason="folded",
        )

    # ---- 四分区 -------------------------------------------------------

    def _build_partitions(
        self, session_id: str
    ) -> tuple[dict[str, str], tuple[str, ...], tuple[str, ...], list[dict[str, Any]]]:
        items = self._db.list_memory(session_id, limit=10_000)
        anchors = self._db.list_anchors(session_id, limit=10_000)
        anchor_by_id = {str(row.get("id") or ""): row for row in anchors}
        anchor_by_path: dict[str, dict[str, Any]] = {}
        for row in anchors:
            anchor_by_path.setdefault(str(row.get("target_path") or ""), row)

        def _active(item: Mapping[str, Any]) -> bool:
            return str(item.get("status") or "") == "active" and not str(
                item.get("superseded_by") or ""
            )

        decisions = [
            item
            for item in items
            if item.get("category") == "decision" and _active(item)
        ]
        pinned = [
            item
            for item in items
            if item.get("category") == "pinned_fact" and _active(item)
        ]
        questions = [
            item
            for item in items
            if item.get("category") == "open_question" and _active(item)
        ]
        evidence = [
            item
            for item in items
            if item.get("category") == "evidence_ledger"
            and not str(item.get("superseded_by") or "")
        ]

        def _sort_key(item: Mapping[str, Any]) -> tuple[float, int, str]:
            # created_at 在 Windows 上只有 ~15.6ms 粒度，必须用查询顺序兜底，
            # 否则同一毫秒写入的两条决定会随机换位（破坏确定性折叠）。
            return (
                float(item.get("created_at") or 0.0),
                positions.get(id(item), 0),
                str(item.get("id") or ""),
            )

        positions = {id(item): index for index, item in enumerate(items)}

        decisions.sort(key=_sort_key)
        pinned.sort(key=_sort_key)
        questions.sort(key=_sort_key)
        evidence.sort(key=_sort_key)

        decision_lines = [str(item.get("content") or "") for item in decisions]
        fresh_lines: list[str] = []
        stale_lines: list[str] = []
        anchor_index: list[dict[str, Any]] = []
        for item in pinned:
            anchor_id = str(item.get("anchor_id") or "")
            anchor = anchor_by_id.get(anchor_id) if anchor_id else None
            if anchor is None and anchor_id:
                state = "stale"
            elif anchor is not None and str(anchor.get("status") or "") in _UNTRUSTED_ANCHOR_STATUSES:
                state = "stale"
            else:
                state = "fresh"
            line = f"- ({state}) {str(item.get('content') or '')}"
            path = str((anchor or {}).get("target_path") or "")
            if path:
                line += f" [anchor: {path}]"
            (stale_lines if state == "stale" else fresh_lines).append(line)
            anchor_index.append(
                {
                    "path": path,
                    "status": state,
                    "anchor_id": anchor_id,
                    "evidence_id": str(item.get("evidence_id") or ""),
                }
            )

        partitions = {
            "Active Decisions": self._render_lines(decision_lines),
            "Fresh|Stale Pinned Facts": self._render_lines(
                [f"Fresh ({len(fresh_lines)}):"] + fresh_lines
                + [f"Stale ({len(stale_lines)}):"] + stale_lines
            ),
            "Open Questions": self._render_lines(
                [str(item.get("content") or "") for item in questions]
            ),
            "Evidence Ledger": self._render_lines(
                [
                    self._evidence_line(item)
                    for item in evidence
                ]
            ),
        }
        stale_paths = tuple(
            sorted(
                {
                    str(row.get("target_path") or "")
                    for row in anchors
                    if str(row.get("status") or "") in _UNTRUSTED_ANCHOR_STATUSES
                    and str(row.get("target_path") or "")
                }
            )
        )
        return partitions, stale_paths, tuple(decision_lines), anchor_index

    @staticmethod
    def _render_lines(lines: Sequence[str]) -> str:
        return "\n".join(lines) if lines else "- (none)"

    @staticmethod
    def _evidence_line(item: Mapping[str, Any]) -> str:
        evidence_id = str(item.get("evidence_id") or "").strip()
        content = str(item.get("content") or "")
        prefix = f"{evidence_id}: " if evidence_id else ""
        return f"- {prefix}{content}"

    def _render_partitions(self, partitions: Mapping[str, str]) -> str:
        blocks = [f"## {name}\n{partitions.get(name, '- (none)')}" for name in PARTITION_NAMES]
        return "\n\n".join(blocks)

    # ---- 索引 / 提示 / handoff ---------------------------------------

    def _index_text(
        self,
        partitions: Mapping[str, str],
        anchor_index: Sequence[Mapping[str, Any]],
        turns: Sequence[Mapping[str, Any]],
        folded: Sequence[Mapping[str, Any]],
    ) -> str:
        """折叠后索引：四分区 + 锚点状态 + 证据编号 + 机械 turn 索引。

        这里**只**使用 ``seq`` / ``role`` / token 计数，绝不拼接 ``chat_turns.content``
        （A-012 禁止重放原始历史）。
        """
        folded_ids = {str(turn.get("id") or "") for turn in folded}
        lines = ["## Partition Index"]
        lines.extend(self._render_partitions(partitions).splitlines())
        lines.append("")
        lines.append("## Anchor State")
        if anchor_index:
            for entry in anchor_index:
                lines.append(
                    "- path={path} state={status} anchor={anchor_id} ev={evidence_id}".format(
                        path=entry.get("path") or "(none)",
                        status=entry.get("status") or "unknown",
                        anchor_id=entry.get("anchor_id") or "(none)",
                        evidence_id=entry.get("evidence_id") or "(none)",
                    )
                )
        else:
            lines.append("- (none)")
        lines.append("")
        lines.append("## Folded Turn Index (no bodies)")
        folded_rows = [turn for turn in turns if str(turn.get("id") or "") in folded_ids]
        if folded_rows:
            for turn in folded_rows:
                lines.append(
                    "- seq={seq} role={role} tokens={tokens} compacted".format(
                        seq=int(turn.get("seq") or 0),
                        role=str(turn.get("role") or ""),
                        tokens=token_meter.estimate_message(
                            turn.get("role"), turn.get("content")
                        ),
                    )
                )
        else:
            lines.append("- (none)")
        return "\n".join(lines)

    def _pressure_after(
        self,
        turns: Sequence[Mapping[str, Any]],
        *,
        folded_ids: set[str],
        index_text: str,
        context_window: Optional[int],
    ) -> Optional[float]:
        if not context_window:
            return None
        kept_tokens = sum(
            token_meter.estimate_message(turn.get("role"), turn.get("content"))
            for turn in turns
            if str(turn.get("id") or "") not in folded_ids
        )
        total = kept_tokens + token_meter.estimate_text(index_text)
        return min(1.0, total / int(context_window))

    def _hint(self, folded_count: int, stale_paths: Sequence[str]) -> str:
        hint = (
            f"[compacted: {int(folded_count)} turns folded, "
            f"{len(stale_paths)} anchors stale, re-read required]"
        )
        if stale_paths:
            hint += "\nstale anchors:\n" + "\n".join(f"- {path}" for path in stale_paths)
        return hint

    def _handoff_prompt(self, index_text: str, stale_paths: Sequence[str]) -> str:
        sections = " / ".join(HANDOFF_SECTIONS)
        return (
            "你是上下文交接器。只依据下方折叠索引作答，禁止猜测索引外的事实；"
            "每条结论标注对应的 ev-* 或锚点路径。\n"
            f"输出必须包含以下 8 段：{sections}。\n"
            f"已知 stale 锚点：{', '.join(stale_paths) if stale_paths else '(none)'}\n\n"
            f"{index_text}"
        )


def fold_session(
    db: SwarmDB,
    session_id: str,
    **kwargs: Any,
) -> FoldResult:
    """模块级便捷入口（默认零 LLM；需要 handoff 时自行构造 :class:`MemoryCompactor`）。"""
    return MemoryCompactor(db).fold(session_id, **kwargs)
