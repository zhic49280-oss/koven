"""通知中心的事件写入器（v15）。

职责边界：

- **只写真实发生过的事件**：Run 收口、Run 熔断失败、合并终态、审批请求/超时。
  这里不做任何轮询、不猜状态——调用点都在状态机已经落库之后。
- **只依赖 ``SwarmDB`` 的公共方法**（:meth:`SwarmDB.add_notification`），
  不写 SQL、不 import ``runtime`` / ``api``（分层：``core`` 第 2 层）。
- **失败不打断业务**：通知是增强信息；写不进去只记日志，绝不让 Run 收口或
  合并状态机因为「收件箱写失败」而回滚。

幂等：Run 收口用 ``dedupe_key=run:<id>:completed``，重复收口只留一条；
手动暂停、合并重试这类可以重复发生的事件不设 dedupe（每次都是新事实）。
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable, Mapping
from typing import Any

from koven.core.db import SwarmDB

__all__ = [
    "KIND_APPROVAL_REQUESTED",
    "KIND_APPROVAL_TIMEOUT",
    "KIND_MERGE_COMPLETED",
    "KIND_MERGE_CONFLICT",
    "KIND_MERGE_FAILED",
    "KIND_RUN_COMPLETED",
    "KIND_RUN_FAILED",
    "KIND_RUN_PAUSED",
    "notify_approval_requested",
    "notify_approval_timeout",
    "notify_merge_updated",
    "notify_run_completed",
    "notify_run_failed",
    "notify_run_paused",
]

_LOGGER = logging.getLogger(__name__)

KIND_RUN_COMPLETED = "run.completed"
KIND_RUN_FAILED = "run.failed"
KIND_RUN_PAUSED = "run.paused"
KIND_MERGE_COMPLETED = "merge.completed"
KIND_MERGE_FAILED = "merge.failed"
KIND_MERGE_CONFLICT = "merge.conflict"
KIND_APPROVAL_REQUESTED = "approval.requested"
KIND_APPROVAL_TIMEOUT = "approval.timeout"

#: 正文上限：通知是摘要，不是日志（完整内容在 Run 详情/合并详情里）。
_MAX_BODY = 2000


def _add(db: SwarmDB, **kwargs: Any) -> dict[str, Any] | None:
    """统一写入口：异常降级为日志，返回 ``None`` 表示没写成。"""

    try:
        return db.add_notification(**kwargs)
    except Exception as exc:  # noqa: BLE001 - 通知失败不得打断业务
        _LOGGER.warning("写通知失败（不影响主流程）：%s: %s", type(exc).__name__, exc)
        return None


def _blocked_count(cards: Iterable[Mapping[str, Any]] | None) -> int:
    total = 0
    for card in cards or ():
        if str(card.get("status") or "") in {"blocked", "interrupted"}:
            total += 1
    return total


def notify_run_completed(
    db: SwarmDB,
    run: Mapping[str, Any],
    cards: Iterable[Mapping[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Run 进入 ``completed`` 后写一条收口通知（含阻塞卡计数，不粉饰）。"""

    run_id = str(run.get("id") or run.get("run_id") or "")
    if not run_id:
        return None
    title_text = str(run.get("title") or run_id)
    summary = ""
    raw_summary = run.get("summary")
    if isinstance(raw_summary, Mapping):
        summary = str(raw_summary.get("summary") or "")
    elif isinstance(raw_summary, str):
        summary = raw_summary
    if not summary:
        # ``runs.summary_json`` 在 DAL 里保持原始文本（``_run`` 不解析），这里按需解。
        try:
            raw_json = run.get("summary_json")
            parsed = json.loads(raw_json) if isinstance(raw_json, str) and raw_json.strip() else None
        except (TypeError, ValueError):
            parsed = None
        if isinstance(parsed, Mapping):
            summary = str(parsed.get("summary") or "")
    blocked = _blocked_count(cards)
    lines = [summary.strip()] if summary.strip() else []
    lines.append(f"阻塞卡片 {blocked} 张" if blocked else "全部卡片已完成")
    return _add(
        db,
        kind=KIND_RUN_COMPLETED,
        level="warning" if blocked else "success",
        title=f"Run 完成：{title_text}",
        body="\n".join(lines)[:_MAX_BODY],
        project_id=str(run.get("project_id") or ""),
        session_id=str(run.get("session_id") or ""),
        run_id=run_id,
        source="run",
        source_id=run_id,
        dedupe_key=f"run:{run_id}:completed",
    )


def notify_run_failed(
    db: SwarmDB,
    run: Mapping[str, Any],
    *,
    reason: str,
    error_code: str = "RUN_FAILED",
) -> dict[str, Any] | None:
    """Run 因熔断/失败停下来时写一条 ``error`` 通知。"""

    run_id = str(run.get("id") or run.get("run_id") or "")
    if not run_id:
        return None
    title_text = str(run.get("title") or run_id)
    return _add(
        db,
        kind=KIND_RUN_FAILED,
        level="error",
        title=f"Run 失败：{title_text}",
        body=f"[{error_code}] {str(reason or '').strip()}"[:_MAX_BODY],
        project_id=str(run.get("project_id") or ""),
        session_id=str(run.get("session_id") or ""),
        run_id=run_id,
        source="run",
        source_id=run_id,
        dedupe_key=f"run:{run_id}:failed:{error_code}",
    )


def notify_run_paused(
    db: SwarmDB, run: Mapping[str, Any], *, note: str = ""
) -> dict[str, Any] | None:
    """人工暂停：每次暂停都是新事实，不设 dedupe。"""

    run_id = str(run.get("id") or run.get("run_id") or "")
    if not run_id:
        return None
    title_text = str(run.get("title") or run_id)
    return _add(
        db,
        kind=KIND_RUN_PAUSED,
        level="warning",
        title=f"Run 已暂停：{title_text}",
        body=str(note or "Run 被暂停，等待人工处理。")[:_MAX_BODY],
        project_id=str(run.get("project_id") or ""),
        session_id=str(run.get("session_id") or ""),
        run_id=run_id,
        source="run",
        source_id=run_id,
    )


def notify_merge_updated(db: SwarmDB, item: Mapping[str, Any]) -> dict[str, Any] | None:
    """合并项进入终态（merged / failed / conflict）时写通知。

    ``queued`` 等非终态不写：合并队列每次状态变更都会走同一个出口，
    这里只挑用户真正需要知道的三种。
    """

    status = str(item.get("status") or "").strip()
    if status not in {"merged", "failed", "conflict"}:
        return None
    merge_id = item.get("id")
    if merge_id is None:
        return None
    branch = str(item.get("branch") or "")
    target = str(item.get("target_branch") or "")
    level = "success" if status == "merged" else ("error" if status == "failed" else "warning")
    kind = {
        "merged": KIND_MERGE_COMPLETED,
        "failed": KIND_MERGE_FAILED,
        "conflict": KIND_MERGE_CONFLICT,
    }[status]
    headline = {
        "merged": "合并完成",
        "failed": "合并失败",
        "conflict": "合并冲突",
    }[status]
    detail = str(item.get("detail") or "").strip()
    if status == "merged":
        sha = str(item.get("merged_commit_sha") or "")
        changed = list(item.get("changed_files") or [])
        facts = [f"{branch} → {target}" if target else branch]
        if sha:
            facts.append(f"commit {sha[:12]}")
        facts.append(f"{len(changed)} 个文件")
        body = "；".join(facts)
    elif status == "conflict":
        conflicts = [str(path) for path in (item.get("conflict_files") or []) if str(path)]
        body = detail or (f"冲突文件：{', '.join(conflicts[:12])}" if conflicts else "rebase 已中止")
    else:
        body = detail or "合并失败（详见 Merge Queue）"
    stamp = item.get("updated_at")
    key = f"merge:{merge_id}:{status}"
    if stamp is not None:
        key = f"{key}:{round(float(stamp), 3)}"
    return _add(
        db,
        kind=kind,
        level=level,
        title=f"{headline}：{branch or f'merge #{merge_id}'}",
        body=body[:_MAX_BODY],
        project_id=str(item.get("project_id") or ""),
        session_id=str(item.get("session_id") or ""),
        run_id=str(item.get("run_id") or ""),
        card_id=str(item.get("card_id") or ""),
        source="merge",
        source_id=str(merge_id),
        dedupe_key=key,
    )


def notify_approval_requested(db: SwarmDB, approval: Mapping[str, Any]) -> dict[str, Any] | None:
    """工具调用挂起等待审批时提醒用户（收件箱里能看到"在等你决定"）。"""

    approval_id = str(approval.get("id") or "")
    if not approval_id:
        return None
    tool = str(approval.get("tool_name") or "")
    reason = str(approval.get("reason") or "").strip()
    return _add(
        db,
        kind=KIND_APPROVAL_REQUESTED,
        level="warning",
        title=f"等待审批：{tool}",
        body=(reason or "工具调用已挂起，等待允许/拒绝。")[:_MAX_BODY],
        session_id=str(approval.get("session_id") or ""),
        run_id=str(approval.get("run_id") or ""),
        card_id=str(approval.get("card_id") or ""),
        source="approval",
        source_id=approval_id,
        dedupe_key=f"approval:{approval_id}:requested",
    )


def notify_approval_timeout(db: SwarmDB, approval: Mapping[str, Any]) -> dict[str, Any] | None:
    """审批超时（无人决定）时写 ``error``；工具调用已按拒绝处理。"""

    approval_id = str(approval.get("id") or "")
    if not approval_id:
        return None
    tool = str(approval.get("tool_name") or "")
    return _add(
        db,
        kind=KIND_APPROVAL_TIMEOUT,
        level="error",
        title=f"审批超时：{tool}",
        body="等待审批超时，本次工具调用已按拒绝处理。",
        session_id=str(approval.get("session_id") or ""),
        run_id=str(approval.get("run_id") or ""),
        card_id=str(approval.get("card_id") or ""),
        source="approval",
        source_id=approval_id,
        dedupe_key=f"approval:{approval_id}:timeout",
    )
