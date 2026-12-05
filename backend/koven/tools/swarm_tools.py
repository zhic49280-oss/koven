"""记忆与交卡工具 + 总控编排工具（05 P3-06 第 10 项）。

本模块分两批交付：

* **P3-06b**：``koven_pin_memory`` / ``koven_submit_card_result``；
* **P3-06c**：7 个总控编排工具 ``koven_init_run`` / ``koven_lock_contract`` /
  ``koven_dispatch_wave`` / ``koven_advance`` / ``koven_card_update`` /
  ``koven_post_message`` / ``koven_status``。编排状态一律委托
  ``KovenOrchestrator``（``ctx.extras['orchestrator']``），工具层不自己维护
  Run/Wave/Card 影子状态。

契约（与 02 §4.3 / 06 §2.1 对齐）：

* ``koven_pin_memory``：把 ``pinned_fact`` / ``decision`` / ``open_question``
  确定性写入 ``working_memory_items``。``evidence_ledger`` 只允许系统追加，
  模型调用一律 ``BAD_CATEGORY``。同会话同标题幂等复用，不产生第二行。
* ``koven_submit_card_result``：发一条 ``kind='handoff'`` 的看板消息并推进
  卡片状态（只允许 ``done`` / ``blocked``）。必须能定位收件方——要么
  ``ToolContext.card_id`` 提供 ``thread_id=card_id``，要么显式 ``to_roles``；
  两者都没有直接 ``MISSING_ROUTING``，禁止写进 ``thread_id='session'`` 的无主消息。
* 7 个编排工具：只认 ``ctx.extras['orchestrator']``（缺失 → ``ORCHESTRATOR_UNAVAILABLE``），
  输出**紧凑 JSON**（不 dump 整表），错误一律结构化 ``{"error": {...}}``。
  派发前做 ownership 前置门禁（写模式缺 ownership → ``MISSING_OWNERSHIP``），
  派单按 06 §3.1 逐卡写 ``handoff`` 且按 ``(card_id, attempt)`` 幂等。

DB 通过 ``ctx.extras['db']``（``SwarmDB`` 实例）注入（编排工具走
``orchestrator.db``）；工具层不自行打开数据库，也不在持有 DB 锁时 ``await``。
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Mapping, Sequence
from typing import Any, Callable

from koven.core.mode_policy import policy_for
from koven.runtime.interfaces import ToolExecutionResult
from koven.schemas import BoardMessageKind, CardStatus, RunMode
from koven.tools.base import (
    ToolContext,
    ToolError,
    ToolSpec,
    activity_kind_for,
)

__all__ = ["MEMORY_CATEGORIES", "SPECS", "execute"]

_LOGGER = logging.getLogger("koven.tools.swarm_tools")

#: 模型可写的记忆分区；``evidence_ledger`` 由系统生命周期钩子追加。
MEMORY_CATEGORIES: tuple[str, ...] = ("pinned_fact", "decision", "open_question")
#: 交卡状态：本轮只认终态两值（``review`` 由 P3-09 Evidence Gate 决定）。
CARD_RESULT_STATUSES: tuple[str, ...] = ("done", "blocked")
#: 看板正文预算（06 §3.7：2000 字符）；留出 ``[交卡 done]`` 前缀空间。
_BOARD_BODY_LIMIT = 2000
_SUMMARY_LIMIT = 1800
_TITLE_LIMIT = 200
_CONTENT_LIMIT = 8_000

#: 编排器注入键（缺失 → ``ORCHESTRATOR_UNAVAILABLE``，绝不退化成空壳状态机）。
ORCHESTRATOR_KEY = "orchestrator"
#: 委派 runtime / spec 工厂注入键（chat 模式的 ``koven_delegate`` 用）。
DELEGATION_RUNTIME_KEY = "delegation_runtime"
DELEGATION_SPEC_FACTORY_KEY = "delegation_spec_factory"
#: 委派工具回填给模型的输出预算（完整输出已由 delegation 截到 4000）。
DELEGATE_OUTPUT_LIMIT = 1_500
#: ``runs.mode`` 合法值（与 ``schemas.RunMode`` 同源，禁止自由文本）。
RUN_MODES: tuple[str, ...] = tuple(mode.value for mode in RunMode)
#: ``cards.status`` 合法值（与 ``schemas.CardStatus`` 同源）。
CARD_STATUSES: tuple[str, ...] = tuple(status.value for status in CardStatus)
#: ``board_messages.kind`` 合法值（06 §2.1 固定枚举）。
BOARD_KINDS: tuple[str, ...] = tuple(kind.value for kind in BoardMessageKind)
#: ``koven_advance`` 目前只支持自动推进（verifier / 合并由编排层按策略决定）。
ADVANCE_ACTIONS: tuple[str, ...] = ("auto",)
#: 卡片状态机：只有这些目标状态被 ``koven_card_update`` 接受（其余 → ``BAD_TRANSITION``）。
#: 依据 02 §4.3：contract→developing→review→done；打回 review→contract；blocked 需人工解阻。
ALLOWED_CARD_TRANSITIONS: dict[str, frozenset[str]] = {
    "contract": frozenset({"developing", "blocked", "interrupted"}),
    "developing": frozenset({"review", "done", "blocked", "interrupted"}),
    "review": frozenset({"done", "blocked", "contract"}),
    "blocked": frozenset({"contract", "done", "interrupted"}),
    "interrupted": frozenset({"contract", "blocked"}),
    "done": frozenset({"contract"}),
}
#: 工具输出 JSON 预算：禁止把整张表 dump 给模型（卡片/消息/证据一律只回摘要）。
JSON_OUTPUT_LIMIT = 1900
#: 卡片摘要上限（``cards.summary`` 列能放 4000）。
_CARD_SUMMARY_LIMIT = 4_000

#: 7 个总控编排工具可见的 RunPolicy.mode 集合。
#: ``chat`` 是普通对话，不承载 Run/Wave/Card 编排，因此不下发这些工具；
#: ``audit``/``collab``/``goal``/``batch`` 都需要编排能力，保持原样。
#: 归属写在 ``ToolSpec.modes`` 上，由 ``harness.tools.select_tools`` 统一过滤，
#: 不在选择器里按名字前缀黑名单硬编码。
ORCHESTRATION_TOOL_MODES: tuple[str, ...] = ("audit", "collab", "goal", "batch")

SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="koven_pin_memory",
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
        name="koven_submit_card_result",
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
    ToolSpec(
        name="koven_delegate",
        description=(
            "把一个可独立执行的子任务派给子代理（按角色档案限定工具集，默认只读）。"
            "wait=true 等它跑完返回结论；wait=false 立即返回 child_session_id。"
            "子代理不能再派子代理。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "role": {
                    "type": "string",
                    "description": "子代理角色：researcher/security/docs/verifier/backend/frontend",
                },
                "task": {"type": "string", "description": "子任务描述（可独立执行、可验收）"},
                "ownership": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "允许写入的工作区相对 glob；留空=只读（推荐只读）",
                },
                "wait": {
                    "type": "boolean",
                    "description": "true=等子代理跑完；false=后台执行并立即返回 running",
                },
            },
            "required": ["role", "task"],
            "additionalProperties": False,
        },
        write=False,
        roles=(),
    ),
    ToolSpec(
        name="koven_init_run",
        modes=ORCHESTRATION_TOOL_MODES,
        description=(
            "建一个 Koven Run（可选同时落卡）。mode 只能取 audit/collab/goal/batch；"
            "返回 run_id、当前 wave 与卡片 id。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "goal": {"type": "string", "description": "本次 Run 的目标（可执行、可验收）"},
                "mode": {
                    "type": "string",
                    "enum": list(RUN_MODES),
                    "description": "audit=只读审查；collab=协作开发；goal=长目标；batch=批处理",
                },
                "title": {"type": "string", "description": "可选标题；缺省取 goal 前 60 字"},
                "repo_path": {"type": "string", "description": "可选工作仓库路径；缺省从 goal 提取或沿用配置"},
                "dod_commands": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "可选 DoD 命令列表；缺省沿用项目默认值",
                },
                "cards": {
                    "type": "array",
                    "description": "可选的初始卡片（role/title/goal/ownership/depends_on/wave/stage/ui_mode）",
                    "items": {"type": "object"},
                },
            },
            "required": ["goal"],
            "additionalProperties": False,
        },
        write=False,
        roles=(),
    ),
    ToolSpec(
        name="koven_lock_contract",
        modes=ORCHESTRATION_TOOL_MODES,
        description=(
            "锁定 Run 的契约文本与写入边界（ownership），返回 contract_sha256。"
            "cards 非空时落卡；省略 cards 但库里已有卡时只锁契约、不重复造卡。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "run_id": {"type": "string", "description": "目标 Run id"},
                "contract_md": {"type": "string", "description": "契约 Markdown（范围/接口/DoD/验收）"},
                "cards": {
                    "type": "array",
                    "description": "可选的卡片清单（role 必填；depends_on 支持标题或序号）",
                    "items": {"type": "object"},
                },
                "file_boundaries": {
                    "type": ["object", "array"],
                    "description": (
                        "写入边界：{role|title|card_id: [glob,...]} 精确绑定；"
                        "或 [glob,...] 绑定给所有未声明 ownership 的卡"
                    ),
                },
            },
            "required": ["run_id", "contract_md"],
            "additionalProperties": False,
        },
        write=False,
        roles=(),
    ),
    ToolSpec(
        name="koven_dispatch_wave",
        modes=ORCHESTRATION_TOOL_MODES,
        description=(
            "派发当前 wave 的 ready 卡（依赖未完成则进 blocked_by_deps），"
            "逐卡写 handoff 消息。写模式缺 ownership 的卡会被整体拒绝（MISSING_OWNERSHIP）。"
        ),
        parameters={
            "type": "object",
            "properties": {"run_id": {"type": "string", "description": "目标 Run id"}},
            "required": ["run_id"],
            "additionalProperties": False,
        },
        write=False,
        roles=(),
    ),
    ToolSpec(
        name="koven_advance",
        modes=ORCHESTRATION_TOOL_MODES,
        description=(
            "推进波形：wave 未结算则拒绝；已结算时按策略启动 verifier / 收口 review 卡 / "
            "在无剩余工作时把 Run 置 completed。返回 advanced 与新状态。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "run_id": {"type": "string", "description": "目标 Run id"},
                "action": {
                    "type": "string",
                    "enum": list(ADVANCE_ACTIONS),
                    "description": "auto=按模式策略自动推进（当前唯一取值）",
                },
            },
            "required": ["run_id"],
            "additionalProperties": False,
        },
        write=False,
        roles=(),
    ),
    ToolSpec(
        name="koven_card_update",
        modes=ORCHESTRATION_TOOL_MODES,
        description=(
            "人工/总控回写卡片状态；只允许状态机里的合法转换（否则 BAD_TRANSITION）。"
            "置 blocked 时必须给 summary 说明原因。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "card_id": {"type": "string", "description": "目标卡片 id"},
                "status": {
                    "type": "string",
                    "enum": list(CARD_STATUSES),
                    "description": "contract/developing/review/done/blocked/interrupted",
                },
                "summary": {"type": "string", "description": "可选变更说明（blocked 必填）"},
            },
            "required": ["card_id", "status"],
            "additionalProperties": False,
        },
        write=False,
        roles=(),
    ),
    ToolSpec(
        name="koven_post_message",
        modes=ORCHESTRATION_TOOL_MODES,
        description=(
            "向协作板写一条消息并返回 seq。kind 取 06 §2.1 枚举（默认 progress）；"
            "body ≤ 2000 字符。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "run_id": {"type": "string", "description": "所属 Run id"},
                "body": {"type": "string", "description": "消息正文（≤2000 字符）"},
                "kind": {
                    "type": "string",
                    "enum": list(BOARD_KINDS),
                    "description": "消息类型，默认 progress",
                },
                "to_roles": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "可选收件角色列表",
                },
                "card_id": {"type": "string", "description": "可选卡片线程；缺省落 thread_id='session'"},
            },
            "required": ["run_id", "body"],
            "additionalProperties": False,
        },
        write=False,
        roles=(),
    ),
    ToolSpec(
        name="koven_status",
        modes=ORCHESTRATION_TOOL_MODES,
        description=(
            "只读汇总：波形/卡计数/成本/活跃 worker。给 run_id 看单 Run，缺省看本会话最近 Run。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "run_id": {"type": "string", "description": "可选 Run id；缺省返回本会话最近 Run"}
            },
            "required": [],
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
# 编排工具助手（P3-06c）
# ---------------------------------------------------------------------------


def _dumps(payload: Mapping[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str)


def _json_ok(name: str, payload: Mapping[str, Any]) -> ToolExecutionResult:
    """成功结果统一为**紧凑 JSON**：绝不把整张表 dump 给模型。"""

    text = _dumps(payload)
    if len(text) > JSON_OUTPUT_LIMIT:
        _LOGGER.warning(
            "编排工具 %s 输出 %d 字符，超过紧凑预算 %d（检查是否 dump 了整表）",
            name,
            len(text),
            JSON_OUTPUT_LIMIT,
        )
    return ToolExecutionResult(
        tool_name=name,
        ok=True,
        content=text,
        activity_kind=activity_kind_for(name),
        meta=dict(payload),
    )


def _json_error(
    name: str,
    code: str,
    message: str,
    *,
    hint: str = "",
    extra: Mapping[str, Any] | None = None,
) -> ToolExecutionResult:
    """结构化错误：``content`` 也是 JSON，模型/UI 都无需解自然语言。"""

    body: dict[str, Any] = {"code": code, "message": message}
    if hint:
        body["hint"] = hint
    payload: dict[str, Any] = {"error": body}
    if extra:
        payload.update(dict(extra))
    return ToolExecutionResult(
        tool_name=name,
        ok=False,
        content=_dumps(payload),
        error_code=code,
        activity_kind=activity_kind_for(name),
        meta=payload,
    )


def _require_orchestrator(ctx: ToolContext) -> Any:
    """编排器是编排工具的唯一事实源；缺失绝不回落成本地假状态。"""

    orch = (ctx.extras or {}).get(ORCHESTRATOR_KEY)
    if orch is None:
        raise ToolError(
            "ORCHESTRATOR_UNAVAILABLE",
            "工具上下文缺少 orchestrator（ctx.extras['orchestrator']）",
            "组合根创建工具执行器时注入 KovenOrchestrator 实例。",
        )
    return orch


def _db_of(orch: Any) -> Any:
    db = getattr(orch, "db", None)
    if db is None:
        raise ToolError(
            "DB_UNAVAILABLE",
            "编排器缺少 db（orchestrator.db）",
            "用 KovenOrchestrator(db, ...) 组装编排器。",
        )
    return db


def _require_run(orch: Any, ctx: ToolContext, run_id: Any) -> tuple[str, dict[str, Any]]:
    """按 ``run_id`` 定位会话与 Run；跨会话访问一律拒绝。"""

    rid = str(run_id or "").strip()
    if not rid:
        raise ToolError("MISSING_RUN_ID", "run_id 不能为空", "先用 koven_init_run 建 Run。")
    db = _db_of(orch)
    sid = str(db.run_session_id(rid) or "")
    if not sid:
        raise ToolError("RUN_NOT_FOUND", f"run 不存在：{rid}", "核对 run_id，或先调 koven_status。")
    caller = str(ctx.session_id or "").strip()
    if caller and caller != sid:
        raise ToolError(
            "RUN_SESSION_MISMATCH",
            f"run {rid} 不属于当前会话",
            "编排工具只能操作本会话的 Run。",
        )
    run = db.get_run(sid, rid)
    if run is None:
        raise ToolError("RUN_NOT_FOUND", f"run 不存在：{rid}")
    return sid, run


def _card_pending(card: Mapping[str, Any]) -> bool:
    """wave 结算判据的单卡版本（与 ``orchestrator._wave_settled`` 同语义）。"""

    status = str(card.get("status") or "")
    if status in {"done", "blocked", "interrupted"}:
        return False
    if status == "review":
        # 已派 verifier 的 review 卡仍在途；未派的是 advance 的输入，不算未结算。
        return bool(str(card.get("verifier_subagent_id") or "").strip())
    return True


def _dispatch_plan(
    db: Any, sid: str, run_id: str, wave: int
) -> tuple[list[Mapping[str, Any]], list[tuple[Mapping[str, Any], list[str]]]]:
    """与编排层同口径预演派发：ready 卡 vs 依赖未完成的卡（只读，不落库）。"""

    cards = [
        card
        for card in db.list_cards(sid, run_id=run_id, wave=wave, limit=10_000)
        if str(card.get("status") or "") in {"contract", "interrupted"}
    ]
    if not cards:
        return [], []
    status_by_title = {
        str(card.get("title") or "").strip(): str(card.get("status") or "")
        for card in db.list_cards(sid, run_id=run_id, limit=10_000)
    }
    ready: list[Mapping[str, Any]] = []
    deferred: list[tuple[Mapping[str, Any], list[str]]] = []
    for card in cards:
        deps = [str(dep).strip() for dep in (card.get("depends_on") or []) if str(dep).strip()]
        pending = [dep for dep in deps if status_by_title.get(dep) != "done"]
        if pending:
            deferred.append((card, pending))
        else:
            ready.append(card)
    return ready, deferred


def _post_handoffs(
    db: Any, sid: str, run: Mapping[str, Any], launched: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """06 §3.1：派单必发 ``handoff``；同 ``(card_id, attempt)`` 幂等合并。"""

    contract = str(run.get("contract_md") or "").strip()
    contract_sha = hashlib.sha256(contract.encode("utf-8")).hexdigest() if contract else ""
    dod = [str(cmd) for cmd in (run.get("dod_commands") or []) if str(cmd).strip()]
    written: list[dict[str, Any]] = []
    for item in launched:
        card_id = str(item.get("card_id") or "")
        card = db.get_card(sid, card_id) or {}
        attempt = int(card.get("attempt") or 0)
        existing = [
            message
            for message in db.list_messages(sid, card_id=card_id, limit=200)
            if str(message.get("kind") or "") == "handoff"
            and int((message.get("meta") or {}).get("attempt") or 0) == attempt
        ]
        if existing:
            written.append({"card_id": card_id, "seq": int(existing[-1].get("seq") or 0), "deduped": True})
            continue
        ownership = [str(glob) for glob in (card.get("ownership") or []) if str(glob).strip()]
        lines = [f"[handoff] {card.get('title') or card_id}（{card.get('role') or '?'}）"]
        if contract:
            lines.append("契约：" + contract.replace("\n", " ")[:300])
        lines.append("边界：" + (", ".join(ownership) or "-"))
        if dod:
            lines.append("DoD：" + "; ".join(dod)[:300])
        body = "\n".join(lines)[: _BOARD_BODY_LIMIT - 10]
        role = str(card.get("role") or "")
        message = db.post_message(
            session_id=sid,
            author="architect",
            kind="handoff",
            body=body,
            run_id=str(run.get("id") or ""),
            card_id=card_id,
            thread_id=card_id,
            to_roles=[role] if role else [],
            meta={
                "attempt": attempt,
                "contract_sha256": contract_sha,
                "ownership": ownership,
            },
        )
        written.append({"card_id": card_id, "seq": int(message.get("seq") or 0), "deduped": False})
    return written


def _apply_boundaries(
    db: Any,
    sid: str,
    boundaries: Any,
    cards: Sequence[Mapping[str, Any]],
) -> dict[str, list[str]]:
    """把 ``file_boundaries`` 落成卡片 ownership（写权限的唯一来源）。"""

    if boundaries is None:
        return {}
    if isinstance(boundaries, Mapping):
        applied: dict[str, list[str]] = {}
        for raw_key, raw_globs in boundaries.items():
            key = str(raw_key or "").strip()
            globs = _str_list(raw_globs)
            if not key:
                raise ToolError("BAD_BOUNDARIES", "file_boundaries 的键不能为空")
            if not globs:
                raise ToolError("BAD_BOUNDARIES", f"file_boundaries[{key!r}] 不能是空列表")
            matched = [
                card
                for card in cards
                if key in {str(card.get("role") or ""), str(card.get("title") or ""), str(card.get("id") or "")}
            ]
            if not matched:
                raise ToolError(
                    "BAD_BOUNDARIES",
                    f"file_boundaries 引用了不存在的角色/卡片：{key!r}",
                    "键只能是卡片 role、title 或 card_id。",
                )
            for card in matched:
                card_id = str(card.get("id") or "")
                db.update_card(sid, card_id, ownership=globs)
                applied[card_id] = globs
        return applied
    if isinstance(boundaries, Sequence) and not isinstance(boundaries, (str, bytes, bytearray)):
        globs = _str_list(boundaries)
        if not globs:
            raise ToolError("BAD_BOUNDARIES", "file_boundaries 不能是空列表")
        applied = {}
        for card in cards:
            if card.get("ownership"):
                continue
            card_id = str(card.get("id") or "")
            db.update_card(sid, card_id, ownership=globs)
            applied[card_id] = globs
        return applied
    raise ToolError("BAD_BOUNDARIES", f"file_boundaries 类型非法：{type(boundaries).__name__}")


def _counts(cards: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    out = {status: 0 for status in CARD_STATUSES}
    for card in cards:
        status = str(card.get("status") or "")
        if status in out:
            out[status] += 1
    out["total"] = len(cards)
    return out


def _run_mode(run: Mapping[str, Any]) -> str:
    return str(run.get("mode") or RunMode.collab.value)


# ---------------------------------------------------------------------------
# koven_pin_memory
# ---------------------------------------------------------------------------


def _pin_memory(ctx: ToolContext, args: Mapping[str, Any]) -> ToolExecutionResult:
    name = "koven_pin_memory"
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
# koven_submit_card_result
# ---------------------------------------------------------------------------


def _submit_card_result(ctx: ToolContext, args: Mapping[str, Any]) -> ToolExecutionResult:
    name = "koven_submit_card_result"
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
# 7 个总控编排工具（P3-06c）
# ---------------------------------------------------------------------------


def _init_run(ctx: ToolContext, args: Mapping[str, Any]) -> ToolExecutionResult:
    name = "koven_init_run"
    orch = _require_orchestrator(ctx)
    db = _db_of(orch)
    session_id = _require_session(ctx)
    if db.get_session(session_id) is None:
        raise ToolError("SESSION_NOT_FOUND", f"会话不存在：{session_id}", "先创建 SwarmSession 再建 Run。")

    goal = _clean_text(args, "goal")
    if not goal:
        raise ToolError("BAD_GOAL", "goal 不能为空", "写清要交付什么、怎么验收。")
    if len(goal) > _CONTENT_LIMIT:
        raise ToolError("BAD_GOAL", f"goal 超过 {_CONTENT_LIMIT} 字符上限", "先收敛目标再建 Run。")
    mode = _clean_text(args, "mode").lower() or RunMode.collab.value
    if mode not in RUN_MODES:
        raise ToolError(
            "BAD_MODE",
            f"非法 RunMode {mode!r}",
            "只允许 " + " / ".join(RUN_MODES) + "。",
        )
    cards = args.get("cards")
    if cards is None:
        cards = []
    if not isinstance(cards, list):
        raise ToolError("BAD_CARDS", f"cards 必须是数组，收到 {type(cards).__name__}")

    payload: dict[str, Any] = {
        "session_id": session_id,
        "goal": goal,
        "mode": mode,
        "controller_session_key": session_id,
        "cards": cards,
    }
    for key in ("title", "repo_path"):
        value = _clean_text(args, key)
        if value:
            payload[key] = value
    dod_commands = _str_list(args.get("dod_commands"))
    if dod_commands:
        payload["dod_commands"] = dod_commands
    try:
        created = orch.init_run(payload)
    except ValueError as exc:
        raise ToolError("BAD_CARDS", str(exc), "检查 cards[].role/ownership 与 mode 是否匹配。") from exc
    run = dict(created.get("run") or {})
    if not run.get("id"):
        raise ToolError("RUN_CREATE_FAILED", "编排层未返回 run_id")
    card_rows = list(created.get("cards") or [])
    wave = int(run.get("current_wave") or 1)
    # "建 Run+Wave"：先落 wave 行（pending），dispatch 时再置 running。
    db.ensure_wave(session_id, str(run["id"]), wave, status="pending")
    out = {
        "run_id": str(run["id"]),
        "mode": _run_mode(run),
        "phase": str(run.get("phase") or ""),
        "wave": wave,
        "card_ids": [str(card.get("id") or "") for card in card_rows],
        "card_count": len(card_rows),
    }
    if mode != _run_mode(run):
        out["mode_overridden"] = True
    return _json_ok(name, out)


def _lock_contract(ctx: ToolContext, args: Mapping[str, Any]) -> ToolExecutionResult:
    name = "koven_lock_contract"
    orch = _require_orchestrator(ctx)
    db = _db_of(orch)
    sid, run = _require_run(orch, ctx, args.get("run_id"))
    run_id = str(run.get("id") or "")
    contract_md = _clean_text(args, "contract_md")
    if not contract_md:
        raise ToolError("BAD_CONTRACT", "contract_md 不能为空", "契约至少写清范围、接口、DoD 与验收方式。")
    if len(contract_md) > 200_000:
        raise ToolError("BAD_CONTRACT", "contract_md 过大（>200KB）", "把细节放仓库文档，契约只留摘要。")
    digest = hashlib.sha256(contract_md.encode("utf-8")).hexdigest()

    cards_arg = args.get("cards")
    if cards_arg is not None and not isinstance(cards_arg, list):
        raise ToolError("BAD_CARDS", f"cards 必须是数组，收到 {type(cards_arg).__name__}")
    existing = db.list_cards(sid, run_id=run_id, limit=10_000)
    created_count = 0
    if cards_arg:
        try:
            locked = orch.lock_contract(
                {"run_id": run_id, "contract_md": contract_md, "cards": cards_arg}
            )
        except ValueError as exc:
            raise ToolError("BAD_CARDS", str(exc), "检查 cards[].role 与 depends_on 引用。") from exc
        if not locked.get("ok"):
            raise ToolError("BAD_CARDS", str(locked.get("error") or "lock_contract 失败"))
        run = dict(locked.get("run") or run)
        cards = list(locked.get("cards") or [])
        created_count = len(locked.get("added_cards") or [])
    elif existing:
        # 已有卡片（init_run 时落的）：只锁契约与边界，不再造第二份卡。
        updates: dict[str, Any] = {"contract_md": contract_md, "plan_approved": 1}
        if str(run.get("phase") or "") == "planning":
            updates["phase"] = "running"
        run = dict(db.update_run(sid, run_id, **updates) or run)
        cards = existing
    else:
        raise ToolError(
            "BAD_CARDS",
            "cards 不能为空：Run 里还没有任何卡片",
            "传 cards=[{role: 'backend', title: ..., goal: ...}] 落卡后再锁契约。",
        )

    applied = _apply_boundaries(db, sid, args.get("file_boundaries"), cards)
    # 边界可能改写 ownership：以库内最新行为准。
    refreshed = db.list_cards(sid, run_id=run_id, limit=10_000)
    out = {
        "run_id": run_id,
        "contract_sha256": digest,
        "phase": str(run.get("phase") or ""),
        "cards": len(refreshed),
        "created": created_count,
        "boundaries": applied,
        "ownership": {str(c.get("id")): list(c.get("ownership") or []) for c in refreshed},
    }
    return _json_ok(name, out)


def _dispatch_wave(ctx: ToolContext, args: Mapping[str, Any]) -> ToolExecutionResult:
    name = "koven_dispatch_wave"
    orch = _require_orchestrator(ctx)
    db = _db_of(orch)
    sid, run = _require_run(orch, ctx, args.get("run_id"))
    run_id = str(run.get("id") or "")
    wave = int(run.get("current_wave") or 1)

    ready, deferred = _dispatch_plan(db, sid, run_id, wave)
    # P3-07 沙箱按 card.ownership 授权写入：写模式下没有边界的卡派出去也只能空转。
    if _mode_writes(str(run.get("mode") or "")) and ready:
        naked = [str(card.get("id") or "") for card in ready if not (card.get("ownership") or [])]
        if naked:
            raise ToolError(
                "MISSING_OWNERSHIP",
                f"{len(naked)} 张 ready 卡未声明 ownership，拒绝派发",
                "先用 koven_lock_contract(file_boundaries=...) 绑定写入边界；卡片：" + ", ".join(naked[:5]),
            )

    try:
        result = orch.dispatch_wave({"run_id": run_id})
    except RuntimeError as exc:
        raise ToolError("RUNTIME_UNAVAILABLE", str(exc), "编排器需要注入 runtime 与 spec_factory。") from exc
    if not result.get("ok"):
        raise ToolError("DISPATCH_FAILED", str(result.get("error") or "dispatch_wave 失败"))
    launched = list(result.get("launched") or [])
    handoffs = _post_handoffs(db, sid, run, launched)
    blocked = [
        {"card_id": str(card.get("id") or ""), "pending": pending}
        for card, pending in deferred
    ]
    for item in result.get("deferred_by_deps") or []:
        card_id = str(item.get("card_id") or "")
        if not any(entry["card_id"] == card_id for entry in blocked):
            blocked.append({"card_id": card_id, "pending": list(item.get("pending") or [])})
    refreshed = db.get_run(sid, run_id) or run
    out = {
        "run_id": run_id,
        "wave": int(result.get("wave") or wave),
        "dispatched": [str(item.get("card_id") or "") for item in launched],
        "blocked_by_deps": blocked,
        "handoffs": [entry["card_id"] for entry in handoffs],
        "phase": str(refreshed.get("phase") or ""),
    }
    return _json_ok(name, out)


def _advance(ctx: ToolContext, args: Mapping[str, Any]) -> ToolExecutionResult:
    name = "koven_advance"
    orch = _require_orchestrator(ctx)
    db = _db_of(orch)
    sid, run = _require_run(orch, ctx, args.get("run_id"))
    run_id = str(run.get("id") or "")
    action = _clean_text(args, "action").lower() or "auto"
    if action not in ADVANCE_ACTIONS:
        raise ToolError("BAD_ACTION", f"非法 action {action!r}", "当前只支持 auto。")
    wave = int(run.get("current_wave") or 1)
    cards = db.list_cards(sid, run_id=run_id, wave=wave, limit=10_000)
    active = int(getattr(orch, "active_workers", lambda _rid: 0)(run_id) or 0)
    pending = [str(card.get("id") or "") for card in cards if _card_pending(card)]
    phase = str(run.get("phase") or "")
    if not cards:
        return _json_ok(
            name,
            {"run_id": run_id, "wave": wave, "advanced": False, "reason": "no_cards", "phase": phase},
        )
    if active or pending:
        return _json_ok(
            name,
            {
                "run_id": run_id,
                "wave": wave,
                "advanced": False,
                "reason": "wave_not_settled",
                "phase": phase,
                "active_workers": active,
                "pending": pending[:8],
            },
        )
    if phase in {"completed", "cancelled"}:
        return _json_ok(
            name,
            {"run_id": run_id, "wave": wave, "advanced": False, "reason": "run_terminal", "phase": phase},
        )

    # CAS：同一 (run, wave) 的结算只登记一次；抢不到说明结算信号已由完成回调占用，
    # 但 review 卡仍需本工具启动 verifier，因此继续推进，只把结果回报给调用方。
    claimed = bool(db.try_claim_wave_advance(sid, run_id, wave))
    try:
        result = orch.advance({"run_id": run_id, "action": action})
    except RuntimeError as exc:
        raise ToolError("RUNTIME_UNAVAILABLE", str(exc), "编排器需要注入 runtime 与 spec_factory。") from exc
    run_after = db.get_run(sid, run_id) or run
    launched = [str(item.get("card_id") or "") for item in (result.get("launched_verifiers") or [])]
    completed_now = [str(card_id) for card_id in (result.get("completed_now") or [])]
    advanced = bool(launched or completed_now or str(run_after.get("phase") or "") != phase)
    out = {
        "run_id": run_id,
        "wave": wave,
        "advanced": advanced,
        "action": action,
        "phase": str(run_after.get("phase") or ""),
        "launched_verifiers": launched,
        "completed_now": completed_now,
        "settle_claimed": claimed,
    }
    # 当前 wave **真正收口**（无待办、无在途 worker）后才把游标推到下一个 wave；
    # 否则 verifier 还在跑就把游标挪走，会让 wave 2 的 advance 误判「未结算」。
    current_cards = db.list_cards(sid, run_id=run_id, wave=wave, limit=10_000)
    wave_closed = not any(_card_pending(card) for card in current_cards)
    if wave_closed and int(getattr(orch, "active_workers", lambda _rid: 0)(run_id) or 0) == 0:
        next_wave = _next_pending_wave(db, sid, run_id, wave)
        if next_wave is not None and str(run_after.get("phase") or "") not in {"completed", "paused"}:
            run_after = db.update_run(sid, run_id, current_wave=next_wave) or run_after
            out["next_wave"] = next_wave
            advanced = True
            out["advanced"] = True
    if not advanced:
        out["reason"] = "noop"
    return _json_ok(name, out)


def _next_pending_wave(db: Any, sid: str, run_id: str, current: int) -> int | None:
    """``current`` 之后第一个仍有待办卡的 wave（只读；用于推进游标）。"""

    later = [
        card
        for card in db.list_cards(sid, run_id=run_id, limit=10_000)
        if int(card.get("wave") or 1) > current and _card_pending(card)
    ]
    if not later:
        return None
    return min(int(card.get("wave") or 1) for card in later)


def _card_update(ctx: ToolContext, args: Mapping[str, Any]) -> ToolExecutionResult:
    name = "koven_card_update"
    orch = _require_orchestrator(ctx)
    db = _db_of(orch)
    session_id = _require_session(ctx)
    if db.get_session(session_id) is None:
        raise ToolError("SESSION_NOT_FOUND", f"会话不存在：{session_id}")
    card_id = _clean_text(args, "card_id")
    if not card_id:
        raise ToolError("MISSING_CARD_ID", "card_id 不能为空")
    status = _clean_text(args, "status").lower()
    if status not in CARD_STATUSES:
        raise ToolError("BAD_STATUS", f"非法卡片状态 {status!r}", "只允许 " + " / ".join(CARD_STATUSES) + "。")
    summary = _clean_text(args, "summary")
    if len(summary) > _CARD_SUMMARY_LIMIT:
        raise ToolError("BAD_SUMMARY", f"summary 超过 {_CARD_SUMMARY_LIMIT} 字符上限")
    if status == "blocked" and not summary:
        raise ToolError("BAD_SUMMARY", "置为 blocked 必须给 summary 说明原因", "禁止静默卡住（06 §3.2）。")

    card = db.get_card(session_id, card_id)
    if card is None:
        raise ToolError("CARD_NOT_FOUND", f"当前会话不存在卡片 {card_id}")
    previous = str(card.get("status") or "")
    if previous == status:
        return _json_ok(
            name,
            {"card_id": card_id, "status": status, "previous": previous, "changed": False},
        )
    if status not in ALLOWED_CARD_TRANSITIONS.get(previous, frozenset()):
        allowed = sorted(ALLOWED_CARD_TRANSITIONS.get(previous, frozenset()))
        raise ToolError(
            "BAD_TRANSITION",
            f"不允许的卡片状态转换：{previous} → {status}",
            f"{previous} 只允许转到：{' / '.join(allowed) or '（终态，无）'}。",
        )

    payload: dict[str, Any] = {
        "run_id": str(card.get("run_id") or ""),
        "card_id": card_id,
        "status": status,
    }
    if summary:
        payload["summary"] = summary
    if status == "blocked":
        payload["blocked_reason"] = summary[:2000]
    try:
        result = orch.card_update(payload)
    except ValueError as exc:
        raise ToolError("RUN_NOT_FOUND", str(exc)) from exc
    if not result.get("ok"):
        raise ToolError("CARD_UPDATE_FAILED", str(result.get("error") or "card_update 失败"))
    updated = dict(result.get("card") or {})
    return _json_ok(
        name,
        {
            "card_id": card_id,
            "previous": previous,
            "status": str(updated.get("status") or status),
            "changed": True,
            "circuit_breaker": bool(result.get("circuit_breaker")),
        },
    )


def _post_message(ctx: ToolContext, args: Mapping[str, Any]) -> ToolExecutionResult:
    name = "koven_post_message"
    orch = _require_orchestrator(ctx)
    db = _db_of(orch)
    _sid, run = _require_run(orch, ctx, args.get("run_id"))
    run_id = str(run.get("id") or "")
    sid = str(run.get("session_id") or _sid)
    body = _clean_text(args, "body")
    if not body:
        raise ToolError("BAD_BODY", "body 不能为空")
    if len(body) > _BOARD_BODY_LIMIT:
        raise ToolError(
            "BAD_BODY",
            f"body 超过 {_BOARD_BODY_LIMIT} 字符预算（06 §3.7）",
            "长内容走 evidence_refs / attachments，不塞整段日志。",
        )
    kind = _clean_text(args, "kind").lower() or "progress"
    if kind not in BOARD_KINDS:
        raise ToolError("BAD_KIND", f"非法消息类型 {kind!r}", "只允许 " + " / ".join(BOARD_KINDS) + "。")
    to_roles = _str_list(args.get("to_roles"))
    card_id = _clean_text(args, "card_id")
    if card_id and db.get_card(sid, card_id) is None:
        raise ToolError("CARD_NOT_FOUND", f"run {run_id} 下不存在卡片 {card_id}")
    author = str(ctx.role or "").strip() or "architect"
    thread_id = card_id or "session"
    # board_messages 的唯一写入者是 SwarmDB；编排层的 post_message 只支持单收件人，
    # 这里要保留 to_roles 列表，因此直接落库（同表同约束）。
    message = db.post_message(
        session_id=sid,
        author=author,
        kind=kind,
        body=body,
        run_id=run_id,
        card_id=card_id,
        thread_id=thread_id,
        to_roles=to_roles,
        meta={"source": "koven_post_message"},
    )
    out = {
        "seq": int(message.get("seq") or 0),
        "thread_id": thread_id,
        "kind": kind,
        "author": author,
        "to_roles": to_roles,
    }
    return _json_ok(name, out)


def _status(ctx: ToolContext, args: Mapping[str, Any]) -> ToolExecutionResult:
    name = "koven_status"
    orch = _require_orchestrator(ctx)
    db = _db_of(orch)
    run_id = _clean_text(args, "run_id")
    if run_id:
        sid, run = _require_run(orch, ctx, run_id)
        return _json_ok(name, _status_of_run(orch, db, sid, run))

    session_id = str(ctx.session_id or "").strip()
    if session_id and db.get_session(session_id) is not None:
        runs = db.list_runs(session_id, limit=5)
    else:
        runs = db.list_all_runs(limit=5)
    summary: list[dict[str, Any]] = []
    for run in runs:
        sid = str(run.get("session_id") or "")
        cards = db.list_cards(sid, run_id=str(run.get("id") or ""), limit=10_000) if sid else []
        summary.append(
            {
                "run_id": str(run.get("id") or ""),
                "mode": _run_mode(run),
                "phase": str(run.get("phase") or ""),
                "cards": _counts(cards),
            }
        )
    return _json_ok(name, {"runs": summary})


def _status_of_run(orch: Any, db: Any, sid: str, run: Mapping[str, Any]) -> dict[str, Any]:
    run_id = str(run.get("id") or "")
    cards = db.list_cards(sid, run_id=run_id, limit=10_000)
    waves = db.list_waves(sid, run_id)
    accounting_fn = getattr(orch, "run_accounting", None)
    accounting: Mapping[str, Any] = {}
    if callable(accounting_fn):
        raw = accounting_fn(sid, run_id)
        if isinstance(raw, Mapping):
            accounting = raw
    active_fn = getattr(orch, "active_workers", None)
    active = int(active_fn(run_id) or 0) if callable(active_fn) else 0
    tokens = int(accounting.get("input_tokens") or 0) + int(accounting.get("output_tokens") or 0)
    return {
        "run_id": run_id,
        "mode": _run_mode(run),
        "phase": str(run.get("phase") or ""),
        "wave": int(run.get("current_wave") or 1),
        "cards": _counts(cards),
        "waves": [
            {
                "wave": int(item.get("wave") or 0),
                "status": str(item.get("status") or ""),
                "claimed": int(item.get("advance_claimed") or 0),
            }
            for item in waves[:12]
        ],
        "cost": {
            "usd": round(float(accounting.get("estimated_cost_usd") or 0.0), 4),
            "requests": int(accounting.get("requests") or 0),
            "tokens": tokens,
        },
        "active_workers": active,
    }


async def _delegate(ctx: ToolContext, args: Mapping[str, Any]) -> ToolExecutionResult:
    """``koven_delegate``：把任务交给 ``harness.delegation.delegate``。

    依赖从 ``ctx.extras`` 注入（组合根 = ``SwarmService`` 的 chat 执行器）：
    ``delegation_runtime``（生产 = ``LocalAgentRuntime``）、``delegation_spec_factory``、
    ``db``。缺 runtime 时返回结构化 ``DELEGATION_UNAVAILABLE``，绝不假装跑过。
    """

    name = "koven_delegate"
    # 延迟 import：harness 包 __init__ 会 import 本模块，顶层 import 会成环。
    from koven.harness import delegation

    role = _clean_text(args, "role")
    task = _clean_text(args, "task")
    if not role:
        raise ToolError("MISSING_ROLE", "role 不能为空", "从 researcher/security/docs/verifier/backend/frontend 里选。")
    if not task:
        raise ToolError("MISSING_TASK", "task 不能为空", "写清子代理要独立完成什么、怎么验收。")
    ownership = _str_list(args.get("ownership"))
    wait_raw = args.get("wait", True)
    if isinstance(wait_raw, bool):
        wait = wait_raw
    elif wait_raw is None:
        wait = True
    else:
        wait = str(wait_raw).strip().lower() not in {"0", "false", "no", "off"}

    extras = dict(ctx.extras or {})
    result = await delegation.delegate(
        role,
        task,
        tuple(ownership),
        wait,
        runtime=extras.get(DELEGATION_RUNTIME_KEY) or extras.get("runtime"),
        spec_factory=extras.get(DELEGATION_SPEC_FACTORY_KEY),
        working_directory=str(ctx.worktree_path or ""),
        parent_session_id=str(ctx.session_id or ""),
        project_id=str(ctx.project_id or ""),
        db=extras.get("db"),
        config=extras.get("config"),
        paths=extras.get("paths"),
    )
    payload = result.as_dict()
    if len(payload["output"]) > DELEGATE_OUTPUT_LIMIT:
        payload["output"] = payload["output"][:DELEGATE_OUTPUT_LIMIT] + "\n[...truncated...]"
    if not result.ok:
        return _json_error(
            name,
            result.error_code or "DELEGATION_FAILED",
            payload["output"] or "委派失败",
            hint="检查 delegation runtime 是否注入、角色是否合法；不重试同一个失败调用。",
            extra={
                "child_session_id": payload["child_session_id"],
                "status": payload["status"],
                "role": payload["role"],
                "evidence_count": payload["evidence_count"],
            },
        )
    return _json_ok(name, payload)


def _mode_writes(mode: str) -> bool:
    """写模式才强制 ownership：audit 是只读审查，本就没有写入边界。"""

    if mode == RunMode.audit.value:
        return False
    try:
        return bool(policy_for(mode).isolated_worktree)
    except ValueError:
        return True


# ---------------------------------------------------------------------------
# 模块入口
# ---------------------------------------------------------------------------


#: 7 个总控编排工具 → 实现函数（名称与 ``SPECS`` 一一对应）。
_COORD_HANDLERS: dict[str, Callable[[ToolContext, Mapping[str, Any]], ToolExecutionResult]] = {
    "koven_init_run": _init_run,
    "koven_lock_contract": _lock_contract,
    "koven_dispatch_wave": _dispatch_wave,
    "koven_advance": _advance,
    "koven_card_update": _card_update,
    "koven_post_message": _post_message,
    "koven_status": _status,
}


async def execute(
    ctx: ToolContext, name: str, args: Mapping[str, Any]
) -> ToolExecutionResult:
    """只处理本模块 ``SPECS`` 里的工具名；失败只返回结构化错误。"""

    # 委派是唯一的异步工具（要 await 子代理 runtime），单独分发。
    if name == "koven_delegate":
        try:
            return await _delegate(ctx, args)
        except ToolError as exc:
            return _json_error(name, exc.code, exc.message, hint=exc.hint)
        except Exception as exc:  # noqa: BLE001 - 委派异常必须结构化
            _LOGGER.warning("委派工具 %s 未预期异常：%s", name, exc, exc_info=True)
            return _json_error(
                name, "DELEGATION_FAILED", f"委派内部错误：{type(exc).__name__}: {exc}"
            )

    handler = _COORD_HANDLERS.get(name)
    if handler is not None:
        try:
            return handler(ctx, args)
        except ToolError as exc:
            return _json_error(name, exc.code, exc.message, hint=exc.hint)
        except Exception as exc:  # 兜底：DB 的 ValueError 等也不能漏到循环层
            _LOGGER.warning("swarm 编排工具 %s 未预期异常：%s", name, exc, exc_info=True)
            return _json_error(
                name, "SWARM_TOOL_FAILED", f"工具内部错误：{type(exc).__name__}: {exc}"
            )

    try:
        if name == "koven_pin_memory":
            return _pin_memory(ctx, args)
        if name == "koven_submit_card_result":
            return _submit_card_result(ctx, args)
    except ToolError as exc:
        return _from_tool_error(name, exc)
    except Exception as exc:  # 兜底：DB 的 ValueError 等也不能漏到循环层
        _LOGGER.warning("swarm 工具 %s 未预期异常：%s", name, exc, exc_info=True)
        if name in ("koven_pin_memory", "koven_submit_card_result"):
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
