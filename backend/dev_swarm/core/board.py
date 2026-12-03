"""协作板投递语义：超时扫描与确认（多智能体通讯设计 §3.4 / §3.5）。

职责边界（Koven）：

- **只做状态推进与升级摘要**，不新增 REST/WS 入口——api 层后续再接周期性
  扫描任务，本模块只被编排层/任务调度调用；
- **不写 SQL**：所有读写都走 :class:`dev_swarm.core.db.SwarmDB` 的 DAL，
  保证「唯一写库入口」与连接级 ``BEGIN IMMEDIATE`` 锁不被绕过；
- **幂等可重放**：``scan_overdue`` 用 CAS 抢单（``expected_status``），同一条
  消息只会被标一次 ``timeout``、只产出一条升级摘要；``ack`` 以
  ``correlation_id`` 去重，重复确认直接返回已有 ``seq``。

升级路径固定两级（设计 §3.4「子代理 → 项目经理 → 用户，禁止无限重试」）：
``level=1`` 升级给项目经理（``project_manager``）；已经是一级升级产物
（``meta.escalation_level >= 1``）或再次超时，则 ``level=2`` 升级给用户
（``user``）。没有第三级，也不看作者角色——派活的人本来就是项目经理，
它的消息超时先回到它自己，由它决定是否惊动用户。
"""

from __future__ import annotations

import time
from typing import Any, Optional

from dev_swarm.core.db import BOARD_OPEN_STATUSES, SwarmDB, require_session_id

__all__ = [
    "ESCALATE_TO_MANAGER",
    "ESCALATE_TO_USER",
    "ESCALATION_LEVELS",
    "TIMEOUT_CORRELATION_PREFIX",
    "ack",
    "pending_escalations",
    "scan_overdue",
    "timeout_correlation_id",
]

#: 最多两级升级，禁止无限重试（设计 §3.4）。
ESCALATION_LEVELS = 2
#: 第一级收件人：项目经理（架构/主 agent）。
ESCALATE_TO_MANAGER = "project_manager"
#: 第二级收件人：用户本人。
ESCALATE_TO_USER = "user"

#: 升级消息的 ``correlation_id`` 前缀：一条原消息对应一条升级消息，
#: 格式 ``board-timeout-<原消息 seq>``。投递端（``board_tick``）与补发查询
#: （:func:`pending_escalations`）共用这一处定义，避免两边格式漂移后
#: 「明明发过却永远查出残留」或反过来重复升级。
TIMEOUT_CORRELATION_PREFIX = "board-timeout-"


#: 摘要正文截断长度：升级摘要只传结论，原文继续留在 board_messages。
_BODY_EXCERPT_LIMIT = 200


def _now() -> float:
    return time.time()


def _body_excerpt(body: str) -> str:
    text = " ".join(str(body or "").split())
    if len(text) <= _BODY_EXCERPT_LIMIT:
        return text
    return text[: _BODY_EXCERPT_LIMIT - 1] + "…"


def _escalation_target(message: dict[str, Any]) -> tuple[int, str]:
    """算出这条消息超时后该升到第几级、给谁（最多两级）。

    - 普通消息（``meta.escalation_level`` 缺失或 0）→ ``level=1`` → 项目经理；
    - 已经是一级升级产物（``meta.escalation_level >= 1``）→ ``level=2`` → 用户；
    - 任何情况下不超过 :data:`ESCALATION_LEVELS`，没有第三级、不无限重试。

    注意：这里**不看作者角色**——派活的人（architect）本来就是项目经理，它的
    消息超时应当先回到它自己（level 1），由它决定是否惊动用户；若把
    architect 的消息直接升到用户，等于把每次 worker 迟到都变成用户打扰。
    """
    meta = message.get("meta") or {}
    try:
        prior_level = int(meta.get("escalation_level") or 0)
    except (TypeError, ValueError):
        prior_level = 0
    level = 2 if prior_level >= 1 else 1
    level = max(1, min(level, ESCALATION_LEVELS))
    return level, (ESCALATE_TO_USER if level >= 2 else ESCALATE_TO_MANAGER)


def _escalation_summary(message: dict[str, Any], now: float) -> dict[str, Any]:
    deadline = float(message.get("deadline_at") or 0.0)
    overdue_seconds = max(0.0, now - deadline)
    level, escalate_to = _escalation_target(message)
    seq = int(message.get("seq") or 0)
    correlation_id = str(message.get("correlation_id") or "")
    recipients = ", ".join(str(role) for role in (message.get("to_roles") or [])) or "thread"
    summary = (
        f"[{message.get('kind') or 'note'}] {message.get('author') or '-'} → {recipients} "
        f"等待回复超时 {int(overdue_seconds)}s（seq={seq}, "
        f"correlation_id={correlation_id or '-'}）"
    )
    return {
        "seq": seq,
        "session_id": str(message.get("session_id") or ""),
        "run_id": str(message.get("run_id") or ""),
        "card_id": str(message.get("card_id") or ""),
        "thread_id": str(message.get("thread_id") or ""),
        "correlation_id": correlation_id,
        "kind": str(message.get("kind") or ""),
        "author": str(message.get("author") or ""),
        "to_roles": list(message.get("to_roles") or []),
        "priority": str(message.get("priority") or ""),
        "status": str(message.get("status") or ""),
        "deadline_at": deadline,
        "overdue_seconds": round(overdue_seconds, 3),
        "escalation_level": level,
        "escalate_to": escalate_to,
        "summary": summary,
        "body_excerpt": _body_excerpt(str(message.get("body") or "")),
    }


def scan_overdue(
    db: SwarmDB,
    session_id: str,
    now: Optional[float] = None,
) -> list[dict[str, Any]]:
    """把本会话里过期未回的消息标 ``timeout``，返回需要升级的摘要列表。

    命中条件（与 :meth:`SwarmDB.list_overdue_messages` 一致）：
    ``requires_reply=1``、``deadline_at > 0`` 且已到期、状态仍是
    ``queued/delivered/working``。

    - **CAS 抢单**：只有把状态从「未收口」改成 ``timeout`` 的那一次扫描才算
      命中，重复扫描（或并发扫描）返回空列表，不会重复升级；
    - **不改卡片、不发新消息**：摘要交给调用方决定怎么投递（设计要求的
      ``progress(timeout)`` 与 ``blocked_reason=TIMEOUT`` 由编排层落，本模块
      不制造二次副作用，避免「扫描 → 发消息 → 再被扫描」的环）；
    - 每条摘要含 ``escalation_level`` / ``escalate_to`` / ``overdue_seconds``，
      调用方照抄即可，不需要再算一遍升级目标。
    """
    sid = require_session_id(session_id)
    ts = float(now if now is not None else _now())
    escalations: list[dict[str, Any]] = []
    for candidate in db.list_overdue_messages(ts):
        if str(candidate.get("session_id") or "") != sid:
            continue
        updated = db.update_message_status(
            sid,
            int(candidate.get("seq") or 0),
            "timeout",
            expected_status=BOARD_OPEN_STATUSES,
        )
        # changed=False 说明别的扫描器（或上一次扫描）已经抢到了这条，跳过。
        if updated is None or not updated.get("changed"):
            continue
        escalations.append(_escalation_summary(updated, ts))
    return escalations


def timeout_correlation_id(seq: int) -> str:
    """原消息 ``seq`` → 它那条升级消息的 ``correlation_id``。

    全库自增 ``seq`` 天然唯一，所以一条原消息最多对应一条升级消息；
    投递与补发都走这个函数，格式只有这一处定义。
    """
    return f"{TIMEOUT_CORRELATION_PREFIX}{int(seq)}"


def pending_escalations(
    db: SwarmDB,
    now: Optional[float] = None,
    *,
    limit: int = 500,
) -> list[dict[str, Any]]:
    """跨会话找出「已标 ``timeout`` 但升级消息还没落库」的残留，返回升级摘要。

    这是崩溃窗口的补发入口：``scan_overdue`` 先把状态 CAS 成 ``timeout``，再由
    调用方投递升级消息；进程若恰好死在两者之间，这条消息既不会再被
    ``list_overdue_messages`` 命中（状态已不是未收口），也不会有人知道升级没发。
    本查询用升级消息的 ``correlation_id`` 反查缺口，摘要格式与
    :func:`scan_overdue` 完全一致，调用方可以直接复用投递逻辑。

    幂等前提：判定「已升级」只看升级消息本身是否存在，所以**已有升级消息就
    不会进结果**；原消息状态保持 ``timeout``，不做任何写操作——本函数纯读。
    """
    ts = float(now if now is not None else _now())
    rows = db.list_unescalated_timeout_messages(TIMEOUT_CORRELATION_PREFIX, limit=limit)
    return [_escalation_summary(row, ts) for row in rows]


def ack(
    db: SwarmDB,
    session_id: str,
    seq: int,
) -> dict[str, Any]:
    """确认一条消息已处理（``status=done``），返回确认回执。

    幂等规则（设计 §3.4「至少一次投递」）：

    1. 同一 ``session_id`` + ``seq`` 重复确认：第二次返回同一 ``seq``，状态
       仍是 ``done``，``idempotent=True``，不产生任何新行；
    2. ``correlation_id`` 非空且该任务已经有一条 ``done`` 的消息时，**直接返回
       那条已有的 ``seq``**（``seq`` 字段是已经确认过的那条，``requested_seq``
       是本次请求的），不重复标记、不让同一任务被执行第二次；
    3. ``seq`` 不在当前会话 → ``ValueError``（跨会话确认必须拒绝，避免串台）。

    超时后再补做（``timeout → done``）是允许的：迟到的回复仍然算完成，
    但升级摘要已经发出过，不会被撤回。
    """
    sid = require_session_id(session_id)
    requested_seq = int(seq)
    target = db.get_message(sid, requested_seq)
    if target is None:
        raise ValueError(f"board_messages seq={requested_seq} 不存在于当前会话")

    correlation_id = str(target.get("correlation_id") or "").strip()
    if correlation_id:
        done = [
            message
            for message in db.list_messages(sid, correlation_id=correlation_id, limit=1000)
            if str(message.get("status") or "") == "done"
        ]
        if done:
            # 优先返回本次请求的那条（它自己已 done），否则返回该任务最早确认的那条。
            done.sort(
                key=lambda item: (
                    0 if int(item.get("seq") or 0) == requested_seq else 1,
                    int(item.get("seq") or 0),
                )
            )
            return _ack_receipt(done[0], requested_seq, idempotent=True)

    updated = db.update_message_status(sid, requested_seq, "done")
    if updated is None:
        raise ValueError(f"board_messages seq={requested_seq} 确认失败：消息已不存在")
    return _ack_receipt(updated, requested_seq, idempotent=not updated.get("changed", True))


def _ack_receipt(
    message: dict[str, Any],
    requested_seq: int,
    *,
    idempotent: bool,
) -> dict[str, Any]:
    """组回执：``seq`` 是真正确认的那条，``requested_seq`` 是调用方请求的。"""
    return {
        "seq": int(message.get("seq") or 0),
        "requested_seq": int(requested_seq),
        "session_id": str(message.get("session_id") or ""),
        "correlation_id": str(message.get("correlation_id") or ""),
        "kind": str(message.get("kind") or ""),
        "thread_id": str(message.get("thread_id") or ""),
        "status": str(message.get("status") or ""),
        "idempotent": bool(idempotent),
    }
