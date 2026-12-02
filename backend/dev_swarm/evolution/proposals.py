"""提案持久化与 apply / dismiss / rollback 状态机（P4-07）。

核心安全语义：

- **apply 前**校验目标文件当前 SHA256 == 提案 ``base_sha256``；不符返回
  ``409 BASE_SHA_MISMATCH``（前端应刷新 Diff），绝不静默覆盖用户手工修改；
- **rollback 前**校验当前文件 SHA256 == 快照 ``applied_sha256``；用户手工改过
  应用后的文件同样 ``409``，绝不把手工修改一起回滚掉；
- apply **先写 ``evolution_snapshots`` 再落盘**，快照保存原始文本与原始哈希，
  未篡改时 rollback 可逐字节还原；
- 所有状态转换在进程内全局锁内完成，避免两个请求交错。

本模块不 import api / runtime，事件由 API 层在事务成功后发布。
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
import uuid
from typing import Any, Mapping

from dev_swarm.core.db import SwarmDB
from dev_swarm.storage.paths import AppPaths

from .diffs import DiffApplyError, apply_unified_diff
from .targets import EvolutionError, TargetResolver, validate_target_path

__all__ = [
    "apply_proposal",
    "create_proposal",
    "dismiss_proposal",
    "get_proposal",
    "list_proposals",
    "rollback_proposal",
]

_PROPOSAL_STATUSES = frozenset({"pending", "applied", "dismissed", "rolled_back"})
_STATE_LOCK = threading.RLock()


def _now() -> float:
    return time.time()


def _new_proposal_id() -> str:
    return f"evo_{uuid.uuid4().hex[:16]}"


def _decode(row: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    data = dict(row)
    raw = data.pop("source_signal_ids_json", "[]")
    try:
        parsed = json.loads(raw or "[]")
    except (TypeError, json.JSONDecodeError):
        parsed = []
    data["source_signal_ids"] = [str(item) for item in parsed] if isinstance(parsed, list) else []
    return data


def get_proposal(db: SwarmDB, proposal_id: str) -> dict[str, Any] | None:
    with db.tx() as conn:
        row = conn.execute(
            "SELECT * FROM evolution_proposals WHERE id = ?", (str(proposal_id),)
        ).fetchone()
    return _decode(row)


def list_proposals(db: SwarmDB, *, status: str = "pending", limit: int = 200) -> list[dict[str, Any]]:
    """默认只返回 ``pending``；``status='all'`` 返回全部（按创建时间倒序）。"""
    value = str(status or "pending").strip().lower()
    if value == "all":
        sql = "SELECT * FROM evolution_proposals ORDER BY created_at DESC LIMIT ?"
        params: list[Any] = [int(limit)]
    else:
        if value not in _PROPOSAL_STATUSES:
            raise EvolutionError(
                "INVALID_STATUS",
                f"未知提案状态：{status!r}",
                hint="允许 pending / applied / dismissed / rolled_back / all。",
                status_code=422,
            )
        sql = "SELECT * FROM evolution_proposals WHERE status = ? ORDER BY created_at DESC LIMIT ?"
        params = [value, int(limit)]
    with db.tx() as conn:
        rows = conn.execute(sql, params).fetchall()
    result: list[dict[str, Any]] = []
    for row in rows:
        decoded = _decode(row)
        if decoded is not None:
            result.append(decoded)
    return result


def create_proposal(
    db: SwarmDB,
    *,
    project_id: str,
    session_id: str,
    target_path: str,
    base_sha256: str,
    unified_diff: str,
    title: str,
    summary: str = "",
    risk_note: str = "",
    source_signal_ids: list[str] | None = None,
    version: int | None = None,
) -> dict[str, Any]:
    """写入一条待审批提案；目标不在白名单时直接 ``EVOLUTION_TARGET_FORBIDDEN``。"""
    normalized = validate_target_path(target_path)
    clean_title = str(title or "").strip() or "团队规则更新"
    clean_diff = str(unified_diff or "")
    if not clean_diff.strip():
        raise EvolutionError("INVALID_PROPOSAL_CONTENT", "提案 Diff 不能为空")
    pid = _new_proposal_id()
    now = _now()
    with db.tx() as conn:
        if version is None:
            row = conn.execute(
                "SELECT COALESCE(MAX(version), 0) + 1 AS next FROM evolution_proposals "
                "WHERE project_id = ? AND target_path = ?",
                (project_id, normalized),
            ).fetchone()
            resolved_version = int(row["next"] if row else 1)
        else:
            resolved_version = int(version)
        conn.execute(
            """
            INSERT INTO evolution_proposals (
                id, project_id, session_id, version, status, title, summary,
                target_path, base_sha256, unified_diff, risk_note,
                source_signal_ids_json, created_at, applied_at, rolled_back_at
            ) VALUES (?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL)
            """,
            (
                pid,
                project_id,
                session_id,
                resolved_version,
                clean_title,
                str(summary or ""),
                normalized,
                str(base_sha256 or ""),
                clean_diff,
                str(risk_note or ""),
                json.dumps([str(item) for item in (source_signal_ids or [])], ensure_ascii=False),
                now,
            ),
        )
        row = conn.execute("SELECT * FROM evolution_proposals WHERE id = ?", (pid,)).fetchone()
    return _decode(row) or {}


def _mismatch(expected: str, current: str, *, target_path: str, phase: str) -> EvolutionError:
    return EvolutionError(
        "BASE_SHA_MISMATCH",
        f"{phase} 前目标文件已被修改，SHA256 与预期不一致",
        hint="请刷新 Diff 后重新生成/应用，系统不会静默覆盖你手工改过的规则文件。",
        status_code=409,
        extra={
            "target_path": target_path,
            "expected_sha256": expected,
            "current_sha256": current,
        },
    )


def _require_proposal(db: SwarmDB, proposal_id: str) -> dict[str, Any]:
    proposal = get_proposal(db, proposal_id)
    if proposal is None:
        raise EvolutionError(
            "PROPOSAL_NOT_FOUND",
            f"提案不存在：{proposal_id}",
            status_code=404,
        )
    return proposal


def _require_project(db: SwarmDB, proposal: Mapping[str, Any]) -> dict[str, Any]:
    project = db.get_project(str(proposal["project_id"]))
    if project is None:
        raise EvolutionError(
            "PROJECT_NOT_FOUND",
            f"提案所属项目不存在：{proposal['project_id']}",
            status_code=404,
        )
    return project


def apply_proposal(
    db: SwarmDB,
    proposal_id: str,
    *,
    paths: AppPaths | str | None = None,
) -> dict[str, Any]:
    """应用 pending 提案；返回 ``{proposal, snapshot}``。"""
    with _STATE_LOCK:
        proposal = _require_proposal(db, proposal_id)
        if proposal["status"] != "pending":
            raise EvolutionError(
                "PROPOSAL_NOT_PENDING",
                f"提案状态为 {proposal['status']}，不能再应用",
                hint="只有 pending 提案可以应用。",
                status_code=409,
            )
        project = _require_project(db, proposal)
        resolver = TargetResolver(db, paths)
        try:
            target = resolver.for_project(project, str(proposal["target_path"]))
        except EvolutionError:
            # 历史脏数据（例如旧版本写入的代码路径）也必须拒绝。
            raise

        current_sha = target.sha256()
        expected_sha = str(proposal.get("base_sha256") or "")
        if current_sha != expected_sha:
            raise _mismatch(
                expected_sha,
                current_sha,
                target_path=str(proposal["target_path"]),
                phase="apply",
            )

        original_text = target.read_text()
        original_sha = target.sha256_of_text(original_text)
        if original_sha != expected_sha:
            # 同一份文本按目标类型重算哈希仍不一致，说明提案基线不可信。
            raise _mismatch(
                expected_sha,
                original_sha,
                target_path=str(proposal["target_path"]),
                phase="apply",
            )
        try:
            new_text = apply_unified_diff(original_text, str(proposal.get("unified_diff") or ""))
        except DiffApplyError:
            raise
        target.validate_new_text(new_text)
        applied_sha = target.sha256_of_text(new_text)
        if not applied_sha:
            raise EvolutionError(
                "INVALID_PROPOSAL_CONTENT",
                "Diff 结果无法计算有效 SHA256",
            )

        now = _now()
        with db.tx() as conn:
            cur = conn.execute(
                """
                INSERT INTO evolution_snapshots (
                    proposal_id, project_id, target_path, expected_sha256,
                    original_sha256, original_content, applied_sha256, created_at,
                    rolled_back_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL)
                """,
                (
                    str(proposal["id"]),
                    str(proposal["project_id"]),
                    str(proposal["target_path"]),
                    expected_sha,
                    original_sha,
                    original_text,
                    applied_sha,
                    now,
                ),
            )
            snapshot_id = int(cur.lastrowid or 0)
            if snapshot_id <= 0:  # pragma: no cover - sqlite 必然返回 rowid
                raise EvolutionError("SNAPSHOT_WRITE_FAILED", "快照写入失败", status_code=500)

        try:
            target.write_text(new_text)
            if target.sha256() != applied_sha:
                raise EvolutionError(
                    "WRITE_VERIFY_FAILED",
                    "目标写入后的 SHA256 与预期不一致",
                    status_code=500,
                )
        except BaseException:
            # 补偿：尽力恢复原文，避免留下半应用状态。
            try:
                target.write_text(original_text)
            except Exception:  # noqa: BLE001 - 补偿失败时保留快照供人工恢复
                pass
            with db.tx() as conn:
                conn.execute("DELETE FROM evolution_snapshots WHERE id = ?", (snapshot_id,))
            raise

        with db.tx() as conn:
            conn.execute(
                "UPDATE evolution_proposals SET status = 'applied', applied_at = ? WHERE id = ?",
                (now, str(proposal["id"])),
            )
            proposal_row = conn.execute(
                "SELECT * FROM evolution_proposals WHERE id = ?", (str(proposal["id"]),)
            ).fetchone()
            snapshot_row = conn.execute(
                "SELECT * FROM evolution_snapshots WHERE id = ?", (snapshot_id,)
            ).fetchone()

    return {
        "proposal": _decode(proposal_row) or {},
        "snapshot": dict(snapshot_row) if snapshot_row is not None else {},
    }


def rollback_proposal(
    db: SwarmDB,
    proposal_id: str,
    *,
    paths: AppPaths | str | None = None,
) -> dict[str, Any]:
    """回滚已应用提案；当前文件被手工改动时返回 409，不覆盖手工修改。"""
    with _STATE_LOCK:
        proposal = _require_proposal(db, proposal_id)
        if proposal["status"] != "applied":
            raise EvolutionError(
                "PROPOSAL_NOT_APPLIED",
                f"提案状态为 {proposal['status']}，不能回滚",
                hint="只有 applied 提案可以回滚。",
                status_code=409,
            )
        project = _require_project(db, proposal)
        resolver = TargetResolver(db, paths)
        target = resolver.for_project(project, str(proposal["target_path"]))

        with db.tx() as conn:
            snapshot = conn.execute(
                "SELECT * FROM evolution_snapshots WHERE proposal_id = ? "
                "AND rolled_back_at IS NULL ORDER BY id DESC LIMIT 1",
                (str(proposal["id"]),),
            ).fetchone()
        if snapshot is None:
            raise EvolutionError(
                "SNAPSHOT_NOT_FOUND",
                "找不到可回滚的快照",
                hint="该提案没有应用前快照，无法安全回滚。",
                status_code=409,
            )

        expected_sha = str(snapshot["applied_sha256"] or "")
        current_sha = target.sha256()
        if current_sha != expected_sha:
            raise _mismatch(
                expected_sha,
                current_sha,
                target_path=str(proposal["target_path"]),
                phase="rollback",
            )

        original_text = str(snapshot["original_content"] or "")
        original_sha = str(snapshot["original_sha256"] or "")
        if target.kind == "default_dod":
            target.write_text(original_text)
        elif original_sha == "" and original_text == "":
            assert target.path is not None
            target.path.unlink(missing_ok=True)
        else:
            target.write_text(original_text)

        restored_sha = target.sha256()
        if restored_sha != original_sha:
            raise EvolutionError(
                "ROLLBACK_VERIFY_FAILED",
                "回滚后的 SHA256 与原始快照不一致",
                status_code=500,
                extra={"expected_sha256": original_sha, "current_sha256": restored_sha},
            )

        now = _now()
        with db.tx() as conn:
            conn.execute(
                "UPDATE evolution_snapshots SET rolled_back_at = ? WHERE id = ?",
                (now, int(snapshot["id"])),
            )
            conn.execute(
                "UPDATE evolution_proposals SET status = 'rolled_back', rolled_back_at = ? "
                "WHERE id = ?",
                (now, str(proposal["id"])),
            )
            proposal_row = conn.execute(
                "SELECT * FROM evolution_proposals WHERE id = ?", (str(proposal["id"]),)
            ).fetchone()

    return {
        "proposal": _decode(proposal_row) or {},
        "snapshot": {**dict(snapshot), "rolled_back_at": now},
        "restored_sha256": restored_sha,
    }


def dismiss_proposal(db: SwarmDB, proposal_id: str) -> dict[str, Any]:
    """把 pending 提案标记为 dismissed；重复 dismiss 返回 409。"""
    with _STATE_LOCK:
        proposal = _require_proposal(db, proposal_id)
        if proposal["status"] != "pending":
            raise EvolutionError(
                "PROPOSAL_NOT_PENDING",
                f"提案状态为 {proposal['status']}，不能忽略",
                status_code=409,
            )
        with db.tx() as conn:
            conn.execute(
                "UPDATE evolution_proposals SET status = 'dismissed' WHERE id = ?",
                (str(proposal["id"]),),
            )
            row = conn.execute(
                "SELECT * FROM evolution_proposals WHERE id = ?", (str(proposal["id"]),)
            ).fetchone()
    return _decode(row) or {}


def _sha256(text: str) -> str:  # pragma: no cover - 兼容旧导入，不建议新代码使用
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
