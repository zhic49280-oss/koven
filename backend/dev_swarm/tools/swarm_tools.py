"""记忆与交卡工具（05 P3-06 第 10 项，P3-06b 先行两个）。

本轮只实现 ``devswarm_pin_memory`` 与 ``devswarm_submit_card_result``；
剩余 7 个总控编排工具（``init_run`` / ``lock_contract`` / ``dispatch_wave`` /
``advance`` / ``card_update`` / ``post_message`` / ``status``）等 P3-04
``ControllerLoop`` 落地后再补，避免对着不存在的编排接口写空壳。

契约（与 02 §4.3 / 06 §2.1 对齐）：

* ``devswarm_pin_memory``：把 ``pinned_fact`` / ``decision`` / ``open_question``
  确定性写入 ``working_memory_items``。``evidence_ledger`` 只允许系统追加，
  模型调用一律 ``BAD_CATEGORY``。同会话同标题幂等复用，不产生第二行。
* ``devswarm_submit_card_result``：发一条 ``kind='handoff'`` 的看板消息并推进
  卡片状态（只允许 ``done`` / ``blocked``）。必须能定位收件方——要么
  ``ToolContext.card_id`` 提供 ``thread_id=card_id``，要么显式 ``to_roles``；
  两者都没有直接 ``MISSING_ROUTING``，禁止写进 ``thread_id='session'`` 的无主消息。

DB 通过 ``ctx.extras['db']``（``SwarmDB`` 实例）注入；工具层不自行打开数据库，
也不在持有 DB 锁时 ``await``（本模块没有网络调用）。
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Any

from dev_swarm.runtime.interfaces import ToolExecutionResult
from dev_swarm.tools.base import (
    ToolContext,
    ToolError,
    ToolSpec,
    activity_kind_for,
)

__all__ = ["MEMORY_CATEGORIES", "SPECS", "execute"]

_LOGGER = logging.getLogger("dev_swarm.tools.swarm_tools")

#: 模型可写的记忆分区；``evidence_ledger`` 由系统生命周期钩子追加。
MEMORY_CATEGORIES: tuple[str, ...] = ("pinned_fact", "decision", "open_question")
#: 交卡状态：本轮只认终态两值（``review`` 由 P3-09 Evidence Gate 决定）。
CARD_RESULT_STATUSES: tuple[str, ...] = ("done", "blocked")
#: 看板正文预算（06 §3.7：2000 字符）；留出 ``[交卡 done]`` 前缀空间。
_BOARD_BODY_LIMIT = 2000
_SUMMARY_LIMIT = 1800
_TITLE_LIMIT = 200
_CONTENT_LIMIT = 8_000

SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="devswarm_pin_memory",
        description=(
            "把经过确认的事实/设计决策/未决问题写入结构化工作记忆（压缩时逐字保留）。"
            "category 只能是 pinned_fact、decision、open_question；同会话同标题幂等。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "category": {
                    "type": "string",
                    "enum": list(MEMORY_CATEGORIES),
                    "description": "pinned_fact=已实测事实；decision=已锁定决策；open_question=未决问题",
                },
                "title": {"type": "string", "description": "一句话标题（同会话内唯一键）"},
                "content": {"type": "string", "description": "可独立阅读的完整内容"},
            },
            "required": ["category", "title", "content"],
            "additionalProperties": False,
        },
        write=False,
        roles=(),
    ),
    ToolSpec(
        name="devswarm_submit_card_result",
        description=(
            "提交本卡结果：向看板发一条 handoff 消息并把卡片置为 done/blocked。"
            "evidence_ids 填真实 ev-* 编号；必须带 card_id 线程或 to_roles 收件人。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "summary": {"type": "string", "description": "结果摘要（含真实测试/构建结论）"},
                "status": {
                    "type": "string",
                    "enum": list(CARD_RESULT_STATUSES),
                    "description": "done=完成；blocked=阻塞（需在 summary 写清原因）",
                },
                "evidence_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "本次实测证据编号列表（ev-*），可为空但不建议",
                },
                "to_roles": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "可选收件角色；缺省时用 card_id 作为 thread_id 路由",
                },
            },
            "required": ["summary", "status"],
            "additionalProperties": False,
        },
        write=False,
        roles=(),
    ),
)


# ---------------------------------------------------------------------------
# 公共助手
# ---------------------------------------------------------------------------


def _error(name: str, code: str, message: str, *, hint: str = "") -> ToolExecutionResult:
    text = f"[{code}] {message}" + (f"\n提示：{hint}" if hint else "")
    return ToolExecutionResult(
        tool_name=name,
        ok=False,
        content=text,
        error_code=code,
        activity_kind=activity_kind_for(name),
    )


def _from_tool_error(name: str, exc: ToolError) -> ToolExecutionResult:
    return _error(name, exc.code, exc.message, hint=exc.hint)


def _require_session(ctx: ToolContext) -> str:
    session_id = str(ctx.session_id or "").strip()
    if not session_id:
        raise ToolError(
            "MISSING_SESSION",
            "工具上下文缺少 session_id",
            "由 LocalWorkerLoop 构造 ToolContext 时传入会话 id。",
        )
    return session_id


def _require_db(ctx: ToolContext) -> Any:
    db = (ctx.extras or {}).get("db")
    if db is None:
        raise ToolError(
            "DB_UNAVAILABLE",
            "工具上下文缺少 db（ctx.extras['db']）",
            "组合根创建工具执行器时注入 SwarmDB 实例。",
        )
    return db


def _clean_text(args: Mapping[str, Any], key: str) -> str:
    value = args.get(key)
    if value is None:
        return ""
    return str(value).strip()


def _str_list(value: Any) -> list[str]:
    """把模型可能给成 ``["ev-1"]`` / ``"ev-1"`` / ``None`` 的值规整为去重列表。"""

    if value is None or value == "":
        return []
    if isinstance(value, str):
        raw: Sequence[Any] = [value]
    elif isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
        raw = value
    else:
        raise ToolError("BAD_ARGUMENT", f"期望字符串数组，收到 {type(value).__name__}")
    out: list[str] = []
    for item in raw:
        text = str(item or "").strip()
        if text and text not in out:
            out.append(text)
    return out


def _find_existing_memory(db: Any, session_id: str, title: str) -> dict[str, Any] | None:
    """同会话同标题的活跃记忆（跨分区比较，标题就是幂等键）。"""

    rows = db.list_memory(session_id, status="active", limit=1000)
    for row in rows:
        if str(row.get("title") or "").strip() == title:
            return row
    return None


# ---------------------------------------------------------------------------
# devswarm_pin_memory
# ---------------------------------------------------------------------------


def _pin_memory(ctx: ToolContext, args: Mapping[str, Any]) -> ToolExecutionResult:
    name = "devswarm_pin_memory"
    category = _clean_text(args, "category").lower()
    if category not in MEMORY_CATEGORIES:
        raise ToolError(
            "BAD_CATEGORY",
            f"非法记忆分区 {category!r}",
            "只允许 pinned_fact / decision / open_question；evidence_ledger 由系统追加。",
        )
    title = _clean_text(args, "title")
    content = _clean_text(args, "content")
    if not title:
        raise ToolError("BAD_TITLE", "title 不能为空")
    if len(title) > _TITLE_LIMIT:
        raise ToolError("BAD_TITLE", f"title 超过 {_TITLE_LIMIT} 字符上限", "压缩成一句话标题。")
    if not content:
        raise ToolError("BAD_CONTENT", "content 不能为空")
    if len(content) > _CONTENT_LIMIT:
        raise ToolError(
            "BAD_CONTENT", f"content 超过 {_CONTENT_LIMIT} 字符上限", "拆成多条记忆或先精简。"
        )

    session_id = _require_session(ctx)
    db = _require_db(ctx)

    existing = _find_existing_memory(db, session_id, title)
    if existing is not None:
        existing_id = str(existing.get("id") or "")
        return ToolExecutionResult(
            tool_name=name,
            ok=True,
            content=(
                f"[{existing_id}] 已存在同标题记忆（{existing.get('category')} / {title}），"
                "本次未重复写入"
            ),
            evidence_id="",
            activity_kind=activity_kind_for(name),
            meta={
                "id": existing_id,
                "category": existing.get("category"),
                "title": title,
                "created": False,
                "deduped": True,
            },
        )

    row = db.add_memory_item(
        session_id=session_id,
        category=category,
        title=title,
        content=content,
        project_id=str(ctx.project_id or ""),
        run_id=str(ctx.run_id or ""),
        source_role=str(ctx.role or "worker"),
    )
    memory_id = str(row.get("id") or "")
    return ToolExecutionResult(
        tool_name=name,
        ok=True,
        content=f"[{memory_id}] 已写入 {category}：{title}",
        activity_kind=activity_kind_for(name),
        meta={
            "id": memory_id,
            "category": category,
            "title": title,
            "created": True,
            "deduped": False,
        },
    )


# ---------------------------------------------------------------------------
# devswarm_submit_card_result
# ---------------------------------------------------------------------------


def _submit_card_result(ctx: ToolContext, args: Mapping[str, Any]) -> ToolExecutionResult:
    name = "devswarm_submit_card_result"
    summary = _clean_text(args, "summary")
    status = _clean_text(args, "status").lower()
    evidence_ids = _str_list(args.get("evidence_ids"))
    to_roles = _str_list(args.get("to_roles"))

    card_id = str(ctx.card_id or "").strip()
    thread_id = card_id
    if not thread_id and not to_roles:
        # 既没有卡片线程也没有收件角色：拒绝写进无主的 thread_id='session'。
        raise ToolError(
            "MISSING_ROUTING",
            "交卡结果缺少路由：既没有 card_id 线程，也没有 to_roles 收件人",
            "在 ToolContext.card_id 指定本卡，或显式传 to_roles=['architect'] 等。",
        )
    if status not in CARD_RESULT_STATUSES:
        raise ToolError(
            "BAD_STATUS",
            f"非法交卡状态 {status!r}",
            "只允许 done 或 blocked；review 由 P3-09 Evidence Gate 决定。",
        )
    if not summary:
        raise ToolError("BAD_SUMMARY", "summary 不能为空", "写清改了什么、跑了什么、结果如何。")
    if len(summary) > _SUMMARY_LIMIT:
        raise ToolError(
            "BAD_SUMMARY",
            f"summary 超过 {_SUMMARY_LIMIT} 字符上限（看板正文预算 {_BOARD_BODY_LIMIT}）",
            "保留结论与实测输出摘要，细节放 evidence_ids。",
        )

    session_id = _require_session(ctx)
    db = _require_db(ctx)

    card: dict[str, Any] | None = None
    if card_id:
        card = db.get_card(session_id, card_id)
        if card is None:
            raise ToolError(
                "CARD_NOT_FOUND",
                f"当前会话不存在卡片 {card_id}",
                "确认 ToolContext.card_id 与当前会话一致。",
            )

    body = f"[交卡 {status}] {summary}"
    if len(body) > _BOARD_BODY_LIMIT:  # pragma: no cover - 已由 summary 上限保证
        raise ToolError("BAD_SUMMARY", "看板正文超过 2000 字符预算")

    message = db.post_message(
        session_id=session_id,
        author=str(ctx.role or "worker"),
        kind="handoff",
        body=body,
        run_id=str(ctx.run_id or ""),
        card_id=card_id,
        thread_id=thread_id,
        to_roles=to_roles or None,
        evidence_refs=evidence_ids or None,
        meta={
            "mode": "card_result",
            "result_status": status,
            "card_id": card_id,
            "attempt": int(card.get("attempt") or 0) if card else 0,
            "evidence_ids": evidence_ids,
        },
    )

    updated: dict[str, Any] | None = None
    if card_id:
        fields: dict[str, Any] = {"status": status, "summary": summary}
        if status == "blocked":
            fields["blocked_reason"] = summary
        updated = db.update_card(session_id, card_id, **fields)
        if updated is None:  # pragma: no cover - get_card 已存在时不可达
            raise ToolError("CARD_NOT_FOUND", f"更新卡片 {card_id} 失败：记录已不存在")

    seq = int(message.get("seq") or 0)
    target = card_id or thread_id or "session"
    return ToolExecutionResult(
        tool_name=name,
        ok=True,
        content=(
            f"[{target}] 已交卡 status={status}，board_seq={seq}，"
            f"证据 {len(evidence_ids)} 条，路由 thread_id={thread_id or '-'} "
            f"to_roles={','.join(to_roles) or '-'}"
        ),
        activity_kind=activity_kind_for(name),
        meta={
            "card_id": card_id,
            "thread_id": thread_id,
            "board_seq": seq,
            "to_roles": to_roles,
            "evidence_ids": evidence_ids,
            "status": status,
            "previous_status": str(card.get("status") or "") if card else "",
            "card_status": str(updated.get("status") or "") if updated else "",
        },
    )


# ---------------------------------------------------------------------------
# 模块入口
# ---------------------------------------------------------------------------


async def execute(
    ctx: ToolContext, name: str, args: Mapping[str, Any]
) -> ToolExecutionResult:
    """只处理本模块 ``SPECS`` 里的工具名；失败只返回结构化错误。"""

    try:
        if name == "devswarm_pin_memory":
            return _pin_memory(ctx, args)
        if name == "devswarm_submit_card_result":
            return _submit_card_result(ctx, args)
    except ToolError as exc:
        return _from_tool_error(name, exc)
    except Exception as exc:  # 兜底：DB 的 ValueError 等也不能漏到循环层
        _LOGGER.warning("swarm 工具 %s 未预期异常：%s", name, exc, exc_info=True)
        if name in ("devswarm_pin_memory", "devswarm_submit_card_result"):
            return _error(name, "SWARM_TOOL_FAILED", f"工具内部错误：{type(exc).__name__}: {exc}")
        return ToolExecutionResult(
            tool_name=name,
            ok=False,
            content=f"[TOOL_NOT_FOUND] 未注册的工具 {name!r}",
            error_code="TOOL_NOT_FOUND",
        )
    return ToolExecutionResult(
        tool_name=name,
        ok=False,
        content=f"[TOOL_NOT_FOUND] {name} 不在 swarm_tools 的 SPECS 中",
        error_code="TOOL_NOT_FOUND",
    )
