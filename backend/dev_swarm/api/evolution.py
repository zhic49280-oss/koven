"""自进化提案 REST 适配层（P4-07）。

路由（全部挂在 ``/api/v1``）：

- ``GET  /evolution/proposals?status=pending``  默认只列待审批；``status=all`` 全部
- ``POST /evolution/proposals/{id}/apply``      校验 ``base_sha256`` → 存快照 → 应用
- ``POST /evolution/proposals/{id}/dismiss``    忽略 pending 提案
- ``POST /evolution/proposals/{id}/rollback``   校验当前 SHA == 快照 applied_sha → 还原

关键 HTTP 语义：

- 目标文件在提案生成后被手工改动 → **409** ``BASE_SHA_MISMATCH``，回传
  ``expected_sha256`` / ``current_sha256``，提示刷新 Diff；
- 应用后的文件被手工改动再 rollback → 同样 **409**，绝不覆盖手工修改；
- 未知提案 → **404** ``PROPOSAL_NOT_FOUND``；状态不允许 → **409**；
- 提案目标命中代码路径的历史脏数据 → **400** ``EVOLUTION_TARGET_FORBIDDEN``。

分层：本层只做 HTTP 映射与事件投递，禁止 SQL / 文件读写；全部安全逻辑在
:mod:`dev_swarm.evolution.proposals` 与 :mod:`dev_swarm.evolution.targets`。
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any, TypeVar

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from dev_swarm.core.db import SwarmDB
from dev_swarm.evolution.proposals import (
    apply_proposal,
    dismiss_proposal,
    get_proposal,
    list_proposals,
    rollback_proposal,
)
from dev_swarm.evolution.targets import EvolutionError
from dev_swarm.runtime.event_bus import EVENT_BUS
from dev_swarm.storage.paths import AppPaths

__all__ = ["router"]

router = APIRouter(prefix="/api/v1", tags=["evolution"])

T = TypeVar("T")


class ProposalOut(BaseModel):
    """``evolution_proposals`` 行（``source_signal_ids_json`` 已解析为数组）。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    project_id: str
    session_id: str
    version: int
    status: str
    title: str
    summary: str = ""
    target_path: str
    base_sha256: str
    unified_diff: str
    risk_note: str = ""
    source_signal_ids: list[str] = Field(default_factory=list)
    created_at: float
    applied_at: float | None = None
    rolled_back_at: float | None = None

    @classmethod
    def from_record(cls, record: dict[str, Any]) -> "ProposalOut":
        return cls(
            id=str(record["id"]),
            project_id=str(record["project_id"]),
            session_id=str(record["session_id"]),
            version=int(record.get("version") or 1),
            status=str(record.get("status") or "pending"),
            title=str(record.get("title") or ""),
            summary=str(record.get("summary") or ""),
            target_path=str(record.get("target_path") or ""),
            base_sha256=str(record.get("base_sha256") or ""),
            unified_diff=str(record.get("unified_diff") or ""),
            risk_note=str(record.get("risk_note") or ""),
            source_signal_ids=[str(item) for item in (record.get("source_signal_ids") or [])],
            created_at=float(record.get("created_at") or 0.0),
            applied_at=(
                float(record["applied_at"]) if record.get("applied_at") is not None else None
            ),
            rolled_back_at=(
                float(record["rolled_back_at"])
                if record.get("rolled_back_at") is not None
                else None
            ),
        )


class ProposalActionOut(BaseModel):
    """apply / dismiss / rollback 的统一响应。"""

    model_config = ConfigDict(extra="forbid")

    proposal: ProposalOut
    snapshot_id: int | None = None
    restored_sha256: str = ""


def _http_error(exc: EvolutionError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.to_detail())


async def _run(call: Callable[[SwarmDB], T]) -> T:
    """在 worker 线程用独立 DB 连接执行同步状态机。"""

    def work() -> T:
        db = SwarmDB(AppPaths().db_path)
        try:
            return call(db)
        finally:
            db.close()

    return await asyncio.to_thread(work)


def _publish(event_type: str, proposal: dict[str, Any], **extra: Any) -> None:
    try:
        EVENT_BUS.publish(
            {
                "type": event_type,
                "project_id": str(proposal["project_id"]),
                "session_id": str(proposal["session_id"]),
                "run_id": None,
                "card_id": None,
                "actor": "evolver",
                "payload": {
                    "proposal_id": str(proposal["id"]),
                    "version": int(proposal.get("version") or 1),
                    "target_path": str(proposal.get("target_path") or ""),
                    "status": str(proposal.get("status") or ""),
                    **extra,
                },
            }
        )
    except Exception:  # noqa: BLE001 - 事件失败不能让已成功的写操作变成 500
        return


@router.get("/evolution/proposals", response_model=list[ProposalOut])
async def list_evolution_proposals(
    status: str = Query(default="pending", max_length=32),
    limit: int = Query(default=200, ge=1, le=1000),
) -> list[ProposalOut]:
    """列出提案；默认只返回 pending（dismissed 不再出现在默认列表）。"""
    try:
        records = await _run(lambda db: list_proposals(db, status=status, limit=limit))
    except EvolutionError as exc:
        raise _http_error(exc) from exc
    return [ProposalOut.from_record(record) for record in records]


@router.get("/evolution/proposals/{proposal_id}", response_model=ProposalOut)
async def get_evolution_proposal(proposal_id: str) -> ProposalOut:
    record = await _run(lambda db: get_proposal(db, proposal_id))
    if record is None:
        raise _http_error(
            EvolutionError("PROPOSAL_NOT_FOUND", f"提案不存在：{proposal_id}", status_code=404)
        )
    return ProposalOut.from_record(record)


@router.post("/evolution/proposals/{proposal_id}/apply", response_model=ProposalActionOut)
async def apply_evolution_proposal(proposal_id: str) -> ProposalActionOut:
    """应用提案；目标文件已被改过时返回 409 ``BASE_SHA_MISMATCH``。"""
    try:
        result = await _run(lambda db: apply_proposal(db, proposal_id))
    except EvolutionError as exc:
        raise _http_error(exc) from exc
    proposal = result["proposal"]
    _publish("evolution.proposal.applied", proposal)
    return ProposalActionOut(
        proposal=ProposalOut.from_record(proposal),
        snapshot_id=int(result["snapshot"].get("id") or 0) or None,
    )


@router.post("/evolution/proposals/{proposal_id}/dismiss", response_model=ProposalActionOut)
async def dismiss_evolution_proposal(proposal_id: str) -> ProposalActionOut:
    """忽略 pending 提案；重复忽略返回 409。"""
    try:
        proposal = await _run(lambda db: dismiss_proposal(db, proposal_id))
    except EvolutionError as exc:
        raise _http_error(exc) from exc
    return ProposalActionOut(proposal=ProposalOut.from_record(proposal))


@router.post("/evolution/proposals/{proposal_id}/rollback", response_model=ProposalActionOut)
async def rollback_evolution_proposal(proposal_id: str) -> ProposalActionOut:
    """回滚已应用提案；应用后文件被手工改动时返回 409，未篡改时逐字节还原。"""
    try:
        result = await _run(lambda db: rollback_proposal(db, proposal_id))
    except EvolutionError as exc:
        raise _http_error(exc) from exc
    proposal = result["proposal"]
    restored = str(result.get("restored_sha256") or "")
    _publish("evolution.proposal.rolled_back", proposal, restored_sha256=restored)
    snapshot = result.get("snapshot") or {}
    return ProposalActionOut(
        proposal=ProposalOut.from_record(proposal),
        snapshot_id=int(snapshot.get("id") or 0) or None,
        restored_sha256=restored,
    )
