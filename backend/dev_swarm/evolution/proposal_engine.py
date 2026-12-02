"""阈值触发的异步提案引擎（P4-07）。

- **只有**同一簇 open 信号积分（``occurrences`` 之和）达到阈值（默认 3）才调用
  一次轻量模型；低于阈值时零模型调用。
- 无可用模型（未注入 gateway / 未配置 provider）→ 记录日志并优雅跳过，
  **不写提案、不算失败**。
- 模型输出必须是 JSON，包含 ``target_path`` / ``unified_diff`` 等字段；目标路径先
  过 :func:`dev_swarm.evolution.targets.validate_target_path`，命中代码路径立即
  ``EVOLUTION_TARGET_FORBIDDEN`` 且绝不写库。
- 成功生成前再次校验 Diff 能精确应用到当前文件；写入 ``evolution_proposals`` 后
  把参与的信号标记为 ``proposed``，避免重复触发；最后发出
  ``evolution.proposal.ready`` 事件（由注入的 ``event_sink`` 投递，本层不依赖 runtime）。

模型调用只发生在 ``propose()`` 的 await 路径里；``schedule()`` 用当前事件循环
创建后台任务，做到“达阈值才异步提炼”，不阻塞用户对话。
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any

from dev_swarm.core.db import SwarmDB
from dev_swarm.storage.paths import AppPaths

from .diffs import DiffApplyError, apply_unified_diff
from .proposals import create_proposal
from .targets import AGENTS_TARGET, ROLE_PROFILES_TARGET, EvolutionError, TargetResolver

__all__ = ["DEFAULT_THRESHOLD", "ProposalEngine"]

DEFAULT_THRESHOLD = 3
_LOGGER = logging.getLogger("dev_swarm.evolution.proposal")

EventSink = Callable[[Mapping[str, Any]], Any]

_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


class ProposalEngine:
    """按信号簇阈值生成提案的引擎（同步 DB + 异步模型调用）。"""

    def __init__(
        self,
        db: SwarmDB,
        *,
        gateway: Any = None,
        paths: AppPaths | str | None = None,
        threshold: int = DEFAULT_THRESHOLD,
        event_sink: EventSink | None = None,
        logger: logging.Logger | None = None,
        provider_id: str = "",
        model: str = "",
        max_tokens: int = 1400,
    ) -> None:
        self.db = db
        self.gateway = gateway
        self.paths = paths if isinstance(paths, AppPaths) else AppPaths(paths)
        self.threshold = max(1, int(threshold))
        self.event_sink = event_sink
        self.logger = logger or _LOGGER
        self.provider_id = provider_id
        self.model = model
        self.max_tokens = max_tokens

    # ------------------------------------------------------------------
    # 调度
    # ------------------------------------------------------------------
    def schedule(self, session_id: str) -> asyncio.Task[Any] | None:
        """在运行中的事件循环里后台生成；无 loop 时返回 ``None``（不阻塞调用方）。"""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            self.logger.info("evolution proposal skipped: no running event loop")
            return None
        return loop.create_task(self.propose(session_id), name=f"evolution-propose-{session_id}")

    # ------------------------------------------------------------------
    # 主流程
    # ------------------------------------------------------------------
    async def propose(self, session_id: str) -> dict[str, Any]:
        """检查阈值并至多调用一次模型生成提案。"""
        session = self.db.get_session(session_id)
        if session is None:
            raise EvolutionError("SESSION_NOT_FOUND", f"会话不存在：{session_id}", status_code=404)
        project = self.db.get_project(str(session["project_id"]))
        if project is None:
            raise EvolutionError(
                "PROJECT_NOT_FOUND", f"项目不存在：{session['project_id']}", status_code=404
            )

        cluster = self._pick_cluster(session_id=str(session["project_id"]), session_key=session_id)
        if cluster is None:
            self.logger.debug("evolution proposal skipped: below threshold or no open signals")
            return {
                "status": "skipped",
                "reason": "below_threshold",
                "llm_calls": 0,
            }

        if not self._model_available():
            self.logger.info(
                "evolution proposal skipped: no available model (cluster=%s score=%s)",
                cluster["signal_type"],
                cluster["score"],
            )
            return {
                "status": "skipped",
                "reason": "no_model",
                "signal_type": cluster["signal_type"],
                "score": cluster["score"],
                "llm_calls": 0,
            }

        recommended_target = self._recommended_target(cluster["signal_type"])
        resolver = TargetResolver(self.db, self.paths)
        base_target = resolver.for_project(project, recommended_target)
        base_text = base_target.read_text()
        base_sha = base_target.sha256()
        if base_target.kind == "role_profiles" and not base_text:
            self.logger.info("evolution proposal skipped: role_profiles.json 基线不存在")
            return {
                "status": "skipped",
                "reason": "target_missing",
                "signal_type": cluster["signal_type"],
                "score": cluster["score"],
                "llm_calls": 0,
            }

        messages = self._build_messages(cluster, recommended_target, base_text)
        try:
            response_text = await self._call_model_once(messages, session_id=session_id)
        except Exception as exc:  # noqa: BLE001 - 模型故障不影响主流程
            self.logger.warning("evolution proposal skipped: model call failed: %s", exc)
            return {
                "status": "skipped",
                "reason": "llm_error",
                "signal_type": cluster["signal_type"],
                "score": cluster["score"],
                "llm_calls": 1,
            }

        payload = self._parse_payload(response_text)
        if payload is None:
            self.logger.warning("evolution proposal skipped: model output is not valid JSON")
            return {
                "status": "skipped",
                "reason": "invalid_model_output",
                "signal_type": cluster["signal_type"],
                "score": cluster["score"],
                "llm_calls": 1,
            }

        # 先做硬边界校验：越界目标在写库/应用之前直接抛错。
        try:
            target = resolver.for_project(project, str(payload.get("target_path") or ""))
        except EvolutionError:
            self.logger.warning(
                "evolution proposal rejected: forbidden target %r",
                payload.get("target_path"),
            )
            raise

        target_text = target.read_text()
        target_sha = target.sha256()
        if target.kind == "role_profiles" and not target_text:
            self.logger.info("evolution proposal skipped: target baseline missing")
            return {
                "status": "skipped",
                "reason": "target_missing",
                "target_path": target.target_path,
                "llm_calls": 1,
            }

        try:
            new_text = apply_unified_diff(target_text, str(payload.get("unified_diff") or ""))
            target.validate_new_text(new_text)
        except EvolutionError as exc:
            self.logger.warning(
                "evolution proposal skipped: diff rejected (%s): %s", exc.code, exc.message
            )
            return {
                "status": "skipped",
                "reason": "invalid_diff",
                "code": exc.code,
                "message": exc.message,
                "llm_calls": 1,
            }

        source_ids = [str(item["id"]) for item in cluster["signals"]]
        proposal = create_proposal(
            self.db,
            project_id=str(project["id"]),
            session_id=session_id,
            target_path=target.target_path,
            base_sha256=target_sha,
            unified_diff=str(payload.get("unified_diff") or ""),
            title=str(payload.get("title") or "团队规则更新"),
            summary=str(payload.get("summary") or ""),
            risk_note=str(payload.get("risk_note") or ""),
            source_signal_ids=source_ids,
        )
        with self.db.tx() as conn:
            placeholders = ",".join("?" for _ in source_ids) or "''"
            conn.execute(
                f"UPDATE friction_signals SET status = 'proposed' WHERE id IN ({placeholders})",
                source_ids,
            )

        event = {
            "type": "evolution.proposal.ready",
            "project_id": str(project["id"]),
            "session_id": session_id,
            "run_id": None,
            "card_id": None,
            "actor": "evolver",
            "payload": {
                "proposal_id": proposal["id"],
                "version": proposal["version"],
                "title": proposal["title"],
                "summary": proposal["summary"],
                "target_path": proposal["target_path"],
                "risk_note": proposal["risk_note"],
                "status": proposal["status"],
                "signal_fingerprints": [str(item["fingerprint"]) for item in cluster["signals"]],
                "score": cluster["score"],
            },
        }
        if self.event_sink is not None:
            try:
                self.event_sink(event)
            except Exception:  # noqa: BLE001 - 事件失败不影响提案落库
                self.logger.exception("failed to publish evolution.proposal.ready")

        return {
            "status": "created",
            "proposal": proposal,
            "signal_type": cluster["signal_type"],
            "score": cluster["score"],
            "llm_calls": 1,
        }

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------
    def _pick_cluster(self, *, session_id: str, session_key: str) -> dict[str, Any] | None:
        with self.db.tx() as conn:
            rows = conn.execute(
                "SELECT * FROM friction_signals WHERE project_id = ? AND status = 'open' "
                "AND (session_id = ? OR session_id = '') ORDER BY id ASC",
                (session_id, session_key),
            ).fetchall()

        clusters: dict[str, dict[str, Any]] = {}
        for row in rows:
            signal_type = str(row["signal_type"] or "unknown")
            cluster = clusters.setdefault(signal_type, {"signal_type": signal_type, "score": 0, "signals": []})
            cluster["score"] += int(row["occurrences"] or 0)
            cluster["signals"].append(dict(row))

        eligible = [item for item in clusters.values() if item["score"] >= self.threshold]
        if not eligible:
            return None
        eligible.sort(key=lambda item: (-item["score"], item["signal_type"]))
        return eligible[0]

    def _model_available(self) -> bool:
        if self.gateway is None:
            return False
        providers = getattr(self.gateway, "providers", None)
        if callable(providers):
            try:
                if not providers():
                    return False
            except Exception:  # noqa: BLE001 - 探测失败按“无模型”处理
                return False
        return True

    @staticmethod
    def _recommended_target(signal_type: str) -> str:
        if signal_type in {"verifier_rejection", "negative_feedback"}:
            return ROLE_PROFILES_TARGET
        return AGENTS_TARGET

    def _build_messages(
        self,
        cluster: Mapping[str, Any],
        recommended_target: str,
        base_text: str,
    ) -> list[dict[str, Any]]:
        signal_lines: list[str] = []
        for row in cluster["signals"]:
            try:
                detail = json.loads(row.get("detail_json") or "{}")
            except (TypeError, json.JSONDecodeError):
                detail = {}
            signal_lines.append(
                f"- type={row['signal_type']} occurrences={row['occurrences']} "
                f"detail={json.dumps(detail, ensure_ascii=False)[:700]}"
            )
        system = (
            "你是 Dev Swarm 的团队规则维护者。只允许修改规则文本，严禁修改任何源代码。\n"
            "允许的 target_path 只有：skills/**/*.md、role_profiles.json、AGENTS.md、"
            "project:default_dod_commands。\n"
            "role_profiles.json 的 Diff 只能修改 profiles.<role>.custom_instructions 字段，"
            "绝不能改模型、工具权限或其他字段。\n"
            "只输出一个 JSON 对象，不要代码围栏、不要解释。\n"
            '字段：{"title": str, "summary": str, "target_path": str, '
            '"unified_diff": str, "risk_note": str}\n'
            "unified_diff 必须是标准统一 Diff，上下文行逐字匹配当前文件。"
        )
        user = (
            f"当前规则簇：{cluster['signal_type']}，积分={cluster['score']}。\n"
            f"近期摩擦信号：\n" + "\n".join(signal_lines) + "\n\n"
            f"推荐目标：{recommended_target}\n"
            f"目标当前内容（用于生成精确 Diff）：\n---8<---\n{base_text[:24000]}\n---8<---\n"
            "请生成最小、可审查的规则改进提案。"
        )
        return [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]

    async def _call_model_once(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        session_id: str,
    ) -> str:
        text: list[str] = []
        kwargs: dict[str, Any] = {
            "purpose": "evolution_proposal",
            "session_id": session_id,
            "max_tokens": self.max_tokens,
            "temperature": 0.2,
        }
        if self.provider_id:
            kwargs["provider_id"] = self.provider_id
        if self.model:
            kwargs["model"] = self.model
        async for chunk in self.gateway.stream_chat(messages, None, **kwargs):
            if str(getattr(chunk, "kind", "")) == "text":
                text.append(str(getattr(chunk, "text", "") or ""))
        return "".join(text)

    @staticmethod
    def _parse_payload(response_text: str) -> dict[str, Any] | None:
        text = _CODE_FENCE_RE.sub("", str(response_text or "").strip()).strip()
        start = text.find("{")
        end = text.rfind("}")
        if start < 0 or end <= start:
            return None
        try:
            payload = json.loads(text[start : end + 1])
        except json.JSONDecodeError:
            return None
        return payload if isinstance(payload, dict) else None
