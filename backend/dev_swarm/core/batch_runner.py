"""A-006 ``batch`` 执行器：定时导入 / 批处理（无 worktree、无 verifier、无 merge、无 UI）。

与 ``collab`` / ``goal`` 的差别**全部来自** :data:`~dev_swarm.core.mode_policy.MODE_POLICY`
的 ``batch`` 条目，本模块不写任何按模式名字面量判断的分支：

| 能力 | batch |
|---|---|
| 独立 worktree | ❌（直接读项目根，卡片 ``worktree_path`` 必须为空） |
| Verifier | ❌（卡片刻度 done 直接收口） |
| Merge Queue | ❌（不产生 merge_queue 行） |
| UI | ❌（CLI / cron 可拉起） |
| 并行卡片 | ❌（逐卡串行，单卡失败不拖垮整批） |

结果全部落库：``runs``（批次 Run）、``cards``（每项一张）、``evidence_records``
（每个子成员的真实结果，由编排层在 ``on_worker_finished`` 写入）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Optional, Sequence

from dev_swarm.core.mode_policy import ModePolicy, policy_for
from dev_swarm.core.orchestrator import DevSwarmOrchestrator, compute_counts
from dev_swarm.schemas import RunMode

__all__ = ["BatchItem", "BatchPolicyError", "BatchRunner"]


class BatchPolicyError(RuntimeError):
    """策略表与 batch 执行器能力不一致（防止有人悄悄改成带 verifier/merge）。"""


@dataclass(frozen=True)
class BatchItem:
    title: str
    goal: str
    role: str = "backend"
    ownership: tuple[str, ...] = ()
    ui_mode: str = "app"

    def to_card(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "goal": self.goal or self.title,
            "role": self.role,
            "ownership": list(self.ownership),
            "ui_mode": self.ui_mode,
        }


def _coerce_item(raw: Any, index: int) -> BatchItem:
    if isinstance(raw, BatchItem):
        return raw
    if isinstance(raw, str):
        return BatchItem(title=raw.strip() or f"item {index}", goal=raw.strip())
    if isinstance(raw, Mapping):
        title = str(raw.get("title") or raw.get("goal") or f"item {index}").strip()
        return BatchItem(
            title=title,
            goal=str(raw.get("goal") or raw.get("description") or title).strip(),
            role=str(raw.get("role") or "backend").strip(),
            ownership=tuple(str(p) for p in (raw.get("ownership") or ())),
            ui_mode=str(raw.get("ui_mode") or "app"),
        )
    raise TypeError(f"不支持的 batch item：{raw!r}")


class BatchRunner:
    """按 ``MODE_POLICY['batch']`` 串行跑一批卡片，并把结果写回 DB。"""

    def __init__(
        self,
        orchestrator: DevSwarmOrchestrator,
        db: Any,
        *,
        session_id: str,
        title: str = "Batch Run",
        goal: str = "",
        repo_root: str = "",
        max_items: int = 0,
    ) -> None:
        if not hasattr(orchestrator, "init_run"):  # pragma: no cover - 结构校验
            raise TypeError("BatchRunner 需要 DevSwarmOrchestrator")
        self.orchestrator = orchestrator
        self.db = db
        self.session_id = str(session_id)
        self.title = str(title)
        self.goal = str(goal or title)
        self.repo_root = str(repo_root or "")
        self.max_items = int(max_items)
        self.policy: ModePolicy = policy_for(RunMode.batch)
        self._assert_policy(self.policy)

    # ------------------------------------------------------------------ 校验
    @staticmethod
    def _assert_policy(policy: ModePolicy) -> None:
        problems: list[str] = []
        if policy.isolated_worktree:
            problems.append("isolated_worktree 必须为 False")
        if policy.requires_verifier:
            problems.append("requires_verifier 必须为 False")
        if policy.requires_merge:
            problems.append("requires_merge 必须为 False")
        if policy.requires_ui:
            problems.append("requires_ui 必须为 False")
        if policy.allows_parallel_cards:
            problems.append("allows_parallel_cards 必须为 False（逐卡串行）")
        if problems:
            raise BatchPolicyError("batch 策略与执行器能力不一致：" + "；".join(problems))

    # ------------------------------------------------------------------- 计划
    def plan(self, items: Sequence[Any]) -> dict[str, Any]:
        """只建 Run + 卡片（不派发），CLI ``--dry-run`` 与预检用。"""

        coerced = [_coerce_item(item, index + 1) for index, item in enumerate(items)]
        if self.max_items > 0:
            coerced = coerced[: self.max_items]
        run = self.orchestrator.init_run(
            {
                "session_id": self.session_id,
                "title": self.title,
                "goal": self.goal,
                "mode": RunMode.batch.value,
                "repo_path": self.repo_root,
                "cards": [item.to_card() for item in coerced],
            }
        )
        cards = list(run.get("cards") or [])
        for index, card in enumerate(cards, start=1):
            # 单卡串行：每张卡独占一个 wave（策略 max_cards_default = 1）。
            if int(card.get("wave") or 1) != index:
                self.db.update_card(self.session_id, str(card["id"]), wave=index)
                card["wave"] = index
        return {"ok": True, "run": run.get("run"), "cards": cards, "policy": self.policy.__dict__}

    # ------------------------------------------------------------------- 执行
    async def run(self, items: Sequence[Any], *, run_id: str = "", planned: Optional[Mapping[str, Any]] = None) -> dict[str, Any]:
        """逐卡执行；单卡失败只记失败，不中断后续条目。

        ``planned`` 允许复用 :meth:`plan` 的结果（测试预置失败脚本 / CLI 先预览再执行）。
        """

        created = dict(planned or self.plan(items))
        run = created.get("run") or {}
        actual_run_id = run_id or str(run.get("id") or "")
        cards = list(created.get("cards") or [])
        results: list[dict[str, Any]] = []
        done = 0
        failed = 0
        for card in cards:
            wave = int(card.get("wave") or 1)
            dispatched = self.orchestrator.dispatch_wave({"run_id": actual_run_id, "wave": wave})
            launched = list(dispatched.get("launched") or [])
            if not launched:
                results.append({"card_id": card["id"], "status": "skipped", "reason": "no_launch"})
                continue
            await self.orchestrator.wait_wave(actual_run_id, wave)
            # batch 无 verifier：review 卡由 advance 直接收口为 done，且不入 merge。
            self.orchestrator.advance({"run_id": actual_run_id})
            current = self.db.get_card(self.session_id, str(card["id"])) or card
            status = str(current.get("status") or "")
            ok = status == "done"
            done += int(ok)
            failed += int(not ok)
            results.append(
                {
                    "card_id": str(card["id"]),
                    "wave": wave,
                    "status": status,
                    "ok": ok,
                    "worker_id": launched[0].get("worker_id"),
                    "worktree_path": str(current.get("worktree_path") or ""),
                    "blocked_reason": str(current.get("blocked_reason") or ""),
                }
            )

        self.orchestrator.advance({"run_id": actual_run_id})
        final_run = self.db.get_run(self.session_id, actual_run_id) or run
        if str(final_run.get("phase")) not in {"completed", "paused"}:
            final_run = self.db.update_run(self.session_id, actual_run_id, phase="completed") or final_run
        cards_after = self.db.list_cards(self.session_id, run_id=actual_run_id, limit=10_000)
        # 收口摘要（v8 runs.summary_json）：整批结束后按真实数据再写一次，覆盖中间状态；
        # 内容只来自库里已有的 assistant 文本 / 卡片摘要 / handle_json.changed_files。
        run_summary = self.orchestrator.record_run_summary(
            self.session_id,
            actual_run_id,
            self.orchestrator.collect_run_summary(self.session_id, cards_after, run_id=actual_run_id),
        )
        final_run = self.db.get_run(self.session_id, actual_run_id) or final_run
        evidence = self.db.list_evidence(self.session_id, limit=10_000)
        merges = self.db.list_merge_items(session_id=self.session_id, limit=1_000)
        summary = {
            "ok": failed == 0,
            "run_id": actual_run_id,
            "mode": RunMode.batch.value,
            "items": results,
            "done": done,
            "failed": failed,
            "counts": compute_counts(cards_after),
            "run_phase": str(final_run.get("phase") or ""),
            "run_summary": run_summary,
            "evidence_rows": len(evidence),
            "merge_rows": len(merges),
            "worktrees": [str(c.get("worktree_path") or "") for c in cards_after],
            "policy": {
                "isolated_worktree": self.policy.isolated_worktree,
                "requires_verifier": self.policy.requires_verifier,
                "requires_merge": self.policy.requires_merge,
                "requires_ui": self.policy.requires_ui,
            },
        }
        return summary
