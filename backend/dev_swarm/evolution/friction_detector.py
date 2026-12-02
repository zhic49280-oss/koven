"""零 LLM 的摩擦信号捕捉器（P4-07）。

设计红线：**本模块绝不 import 任何模型网关、绝不发网络请求、绝不弹窗**。
它只在 ``scan_session`` / ``scan_project`` 被本地调用时，聚合已有 SQLite 数据：

1. 用户负面/纠偏关键词（``chat_turns`` 的 user 轮 + 用户 board 消息/steer 文本）；
2. ``tool_execution_logs.status in ('blocked','error')`` 的连续失败（按工具/卡片）；
3. Verifier 同因打回 ≥2（``cards.rejections`` + ``last_rejection_reason`` 归一化分组）；
4. 同项目重复失败的 ``run_command`` 命令。

写入 ``friction_signals`` 时按 ``(project_id, fingerprint)`` 唯一键去重；``occurrences``
只按“本次观测总量 - 上次已记录总量”累加，因此重复扫描不会虚增分数。
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence

from dev_swarm.core.db import SwarmDB

__all__ = ["FRICTION_KEYWORDS", "FrictionDetector", "normalize_reason"]

#: 负面/纠偏关键词表（中英混合）。命中一条消息只记一次，避免长文刷分。
#: 这是**本地规则**，不是 LLM 分类器；宁少勿滥，避免把正常讨论当吐槽。
FRICTION_KEYWORDS: tuple[tuple[str, str], ...] = (
    ("不对", "不对"),
    ("错了", "错了"),
    ("又错", "又错"),
    ("不是这样", "不是这样"),
    ("不是我要的", "不是我要的"),
    ("别再", "别再"),
    ("不要这样", "不要这样"),
    ("说了多少遍", "说了多少遍"),
    ("我说过", "我说过"),
    ("你搞错", "你搞错"),
    ("搞错了", "搞错了"),
    ("跑偏", "跑偏"),
    ("重做", "重做"),
    ("重新做", "重新做"),
    ("纠正", "纠正"),
    ("有问题", "有问题"),
    ("无语", "无语"),
    ("垃圾", "垃圾"),
    ("智障", "智障"),
    ("wrong", "wrong"),
    ("incorrect", "incorrect"),
    ("not what i", "not what i"),
    ("i said", "i said"),
    ("again", "again"),
    ("stop doing", "stop doing"),
    ("that's not", "that's not"),
    ("dont do", "dont do"),
    ("don't do", "don't do"),
    ("redo", "redo"),
)

_NEGATIVE_MATCHERS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (
        label,
        re.compile(rf"\b{re.escape(keyword)}\b", re.IGNORECASE)
        if keyword.isascii()
        else re.compile(re.escape(keyword)),
    )
    for label, keyword in FRICTION_KEYWORDS
)

_TOOL_FAILURE_STATUSES = frozenset({"blocked", "error"})


def _fingerprint(kind: str, key: str) -> str:
    return hashlib.sha256(f"{kind}:{key}".encode("utf-8")).hexdigest()


def normalize_reason(reason: str) -> str:
    """把打回原因归一化成稳定指纹素材（小写、去标点、压空白、截断）。"""
    text = str(reason or "").strip().lower()
    text = re.sub(r"[^0-9a-z\u4e00-\u9fff]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:200]


@dataclass(frozen=True)
class _Signal:
    signal_type: str
    source: str
    fingerprint: str
    observed: int
    severity: int
    detail: Mapping[str, Any]


class FrictionDetector:
    """纯本地摩擦聚合器。

    参数只影响规则阈值，不改变“零 LLM”边界：

    - ``failure_streak_threshold``：同一工具/卡片连续失败多少次算一条信号（默认 3）；
    - ``verifier_reject_threshold``：同一归一化原因的打回总数阈值（默认 2）；
    - ``repeat_command_threshold``：同项目同一失败命令出现多少次（默认 2）。
    """

    def __init__(
        self,
        db: SwarmDB,
        *,
        failure_streak_threshold: int = 3,
        verifier_reject_threshold: int = 2,
        repeat_command_threshold: int = 2,
    ) -> None:
        self.db = db
        self.failure_streak_threshold = max(2, int(failure_streak_threshold))
        self.verifier_reject_threshold = max(2, int(verifier_reject_threshold))
        self.repeat_command_threshold = max(2, int(repeat_command_threshold))

    # ------------------------------------------------------------------
    # 对外入口
    # ------------------------------------------------------------------
    def scan_session(self, session_id: str) -> dict[str, Any]:
        """聚合单个会话并写 ``friction_signals``；返回本次产生的信号摘要。"""
        session = self.db.get_session(session_id)
        if session is None:
            raise ValueError(f"会话不存在：{session_id}")
        project_id = str(session["project_id"])
        with self.db.tx() as conn:
            signals = self._collect_session(conn, project_id, session_id)
            results = self._persist(conn, project_id, session_id, signals)
        return self._summary(project_id, session_id, results)

    def scan_project(self, project_id: str) -> dict[str, Any]:
        """聚合项目下全部会话；跨会话同因信号合并到同一 fingerprint。"""
        project = self.db.get_project(project_id)
        if project is None:
            raise ValueError(f"项目不存在：{project_id}")
        with self.db.tx() as conn:
            signals = self._collect_project(conn, project_id)
            results = self._persist(conn, project_id, "", signals)
        return self._summary(project_id, "", results)

    # ------------------------------------------------------------------
    # 采集
    # ------------------------------------------------------------------
    def _collect_session(self, conn: Any, project_id: str, session_id: str) -> list[_Signal]:
        signals: list[_Signal] = []
        signals.extend(self._negative_signals(conn, session_id=session_id))
        signals.extend(self._verifier_signals(conn, session_id=session_id))
        signals.extend(self._tool_streak_signals(conn, session_id=session_id))
        signals.extend(self._command_signals(conn, project_id=project_id, session_id=session_id))
        return signals

    def _collect_project(self, conn: Any, project_id: str) -> list[_Signal]:
        signals: list[_Signal] = []
        signals.extend(self._negative_signals(conn, project_id=project_id))
        signals.extend(self._verifier_signals(conn, project_id=project_id))
        signals.extend(self._tool_streak_signals(conn, project_id=project_id))
        signals.extend(self._command_signals(conn, project_id=project_id))
        return signals

    def _negative_signals(
        self,
        conn: Any,
        *,
        session_id: str = "",
        project_id: str = "",
    ) -> list[_Signal]:
        texts = self._user_texts(conn, session_id=session_id, project_id=project_id)
        counts: dict[str, int] = {}
        examples: dict[str, list[str]] = {}
        for text in texts:
            matched: set[str] = set()
            for label, matcher in _NEGATIVE_MATCHERS:
                if matcher.search(text):
                    matched.add(label)
            for label in matched:
                counts[label] = counts.get(label, 0) + 1
                bucket = examples.setdefault(label, [])
                if len(bucket) < 3:
                    bucket.append(str(text)[:240])

        signals: list[_Signal] = []
        for label, observed in counts.items():
            signals.append(
                _Signal(
                    signal_type="negative_feedback",
                    source="chat_turns+board_messages",
                    fingerprint=_fingerprint("negative", label),
                    observed=observed,
                    severity=1 if observed < 3 else 2,
                    detail={
                        "keyword": label,
                        "observed_count": observed,
                        "examples": examples[label],
                        "scope": "session" if session_id else "project",
                    },
                )
            )
        return signals

    def _user_texts(self, conn: Any, *, session_id: str = "", project_id: str = "") -> list[str]:
        out: list[str] = []
        if session_id:
            rows = conn.execute(
                "SELECT content FROM chat_turns WHERE session_id = ? "
                "AND lower(role) IN ('user','human') ORDER BY seq ASC LIMIT 2000",
                (session_id,),
            ).fetchall()
            out.extend(str(row["content"] or "") for row in rows)
            rows = conn.execute(
                "SELECT body FROM board_messages WHERE session_id = ? "
                "AND lower(author) = 'user' ORDER BY seq ASC LIMIT 1000",
                (session_id,),
            ).fetchall()
            out.extend(str(row["body"] or "") for row in rows)
            return out

        rows = conn.execute(
            """
            SELECT ct.content AS content
            FROM chat_turns ct JOIN swarm_sessions s ON s.id = ct.session_id
            WHERE s.project_id = ? AND lower(ct.role) IN ('user','human')
            ORDER BY ct.session_id, ct.seq ASC LIMIT 4000
            """,
            (project_id,),
        ).fetchall()
        out.extend(str(row["content"] or "") for row in rows)
        rows = conn.execute(
            """
            SELECT bm.body AS body
            FROM board_messages bm JOIN swarm_sessions s ON s.id = bm.session_id
            WHERE s.project_id = ? AND lower(bm.author) = 'user'
            ORDER BY bm.session_id, bm.seq ASC LIMIT 2000
            """,
            (project_id,),
        ).fetchall()
        out.extend(str(row["body"] or "") for row in rows)
        return out

    def _verifier_signals(
        self,
        conn: Any,
        *,
        session_id: str = "",
        project_id: str = "",
    ) -> list[_Signal]:
        if session_id:
            rows = conn.execute(
                "SELECT id, role, rejections, last_rejection_reason FROM cards "
                "WHERE session_id = ? AND rejections > 0",
                (session_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT c.id AS id, c.role AS role, c.rejections AS rejections,
                       c.last_rejection_reason AS last_rejection_reason
                FROM cards c JOIN swarm_sessions s ON s.id = c.session_id
                WHERE s.project_id = ? AND c.rejections > 0
                """,
                (project_id,),
            ).fetchall()

        grouped: dict[str, dict[str, Any]] = {}
        for row in rows:
            reason = str(row["last_rejection_reason"] or "").strip()
            canonical = normalize_reason(reason)
            if not canonical:
                continue
            bucket = grouped.setdefault(
                canonical,
                {"observed": 0, "cards": [], "roles": [], "reason": reason[:400]},
            )
            bucket["observed"] += int(row["rejections"] or 0)
            bucket["cards"].append(str(row["id"]))
            bucket["roles"].append(str(row["role"] or ""))

        signals: list[_Signal] = []
        for canonical, bucket in grouped.items():
            observed = int(bucket["observed"])
            if observed < self.verifier_reject_threshold:
                continue
            signals.append(
                _Signal(
                    signal_type="verifier_rejection",
                    source="cards.rejections",
                    fingerprint=_fingerprint("verifier", canonical),
                    observed=observed,
                    severity=3 if observed >= 3 else 2,
                    detail={
                        "canonical_reason": canonical,
                        "reason": bucket["reason"],
                        "cards": bucket["cards"][:20],
                        "roles": sorted(set(bucket["roles"])),
                        "observed_count": observed,
                    },
                )
            )
        return signals

    def _tool_streak_signals(
        self,
        conn: Any,
        *,
        session_id: str = "",
        project_id: str = "",
    ) -> list[_Signal]:
        if session_id:
            rows = conn.execute(
                "SELECT session_id, card_id, tool_name, status FROM tool_execution_logs "
                "WHERE session_id = ? ORDER BY id ASC",
                (session_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT l.session_id AS session_id, l.card_id AS card_id,
                       l.tool_name AS tool_name, l.status AS status
                FROM tool_execution_logs l JOIN swarm_sessions s ON s.id = l.session_id
                WHERE s.project_id = ? ORDER BY l.session_id, l.id ASC
                """,
                (project_id,),
            ).fetchall()

        streaks: dict[tuple[str, str, str], int] = {}
        max_streak: dict[tuple[str, str, str], int] = {}
        for row in rows:
            key = (str(row["session_id"]), str(row["tool_name"]), str(row["card_id"] or ""))
            if str(row["status"] or "") in _TOOL_FAILURE_STATUSES:
                streaks[key] = streaks.get(key, 0) + 1
                if streaks[key] > max_streak.get(key, 0):
                    max_streak[key] = streaks[key]
            else:
                streaks[key] = 0

        signals: list[_Signal] = []
        for (sid, tool_name, card_id), observed in max_streak.items():
            if observed < self.failure_streak_threshold:
                continue
            signals.append(
                _Signal(
                    signal_type="tool_failure_streak",
                    source="tool_execution_logs",
                    fingerprint=_fingerprint("tool_streak", f"{sid}|{tool_name}|{card_id}"),
                    observed=observed,
                    severity=3,
                    detail={
                        "session_id": sid,
                        "tool_name": tool_name,
                        "card_id": card_id,
                        "observed_count": observed,
                        "threshold": self.failure_streak_threshold,
                    },
                )
            )
        return signals

    def _command_signals(
        self,
        conn: Any,
        *,
        project_id: str,
        session_id: str = "",
    ) -> list[_Signal]:
        sql = (
            "SELECT id, args_json, result_summary FROM tool_execution_logs "
            "WHERE tool_name = 'run_command' AND status IN ('blocked','error')"
        )
        params: list[Any] = []
        if session_id:
            sql += " AND session_id = ?"
            params.append(session_id)
        else:
            sql += " AND session_id IN (SELECT id FROM swarm_sessions WHERE project_id = ?)"
            params.append(project_id)
        sql += " ORDER BY id ASC"
        rows = conn.execute(sql, params).fetchall()

        grouped: dict[str, dict[str, Any]] = {}
        for row in rows:
            try:
                args = json.loads(row["args_json"] or "{}")
            except (TypeError, json.JSONDecodeError):
                args = {}
            command = ""
            if isinstance(args, Mapping):
                for key in ("command", "cmd", "script", "argv"):
                    value = args.get(key)
                    if isinstance(value, (list, tuple)):
                        value = " ".join(str(part) for part in value)
                    if isinstance(value, str) and value.strip():
                        command = value.strip()
                        break
            canonical = re.sub(r"\s+", " ", command).strip()[:500]
            if not canonical:
                continue
            bucket = grouped.setdefault(
                canonical, {"observed": 0, "summary": str(row["result_summary"] or "")[:240]}
            )
            bucket["observed"] += 1

        signals: list[_Signal] = []
        for canonical, bucket in grouped.items():
            observed = int(bucket["observed"])
            if observed < self.repeat_command_threshold:
                continue
            signals.append(
                _Signal(
                    signal_type="command_repeat_failure",
                    source="tool_execution_logs.run_command",
                    fingerprint=_fingerprint("cmd_fail", canonical),
                    observed=observed,
                    severity=2,
                    detail={
                        "command": canonical,
                        "observed_count": observed,
                        "last_summary": bucket["summary"],
                        "threshold": self.repeat_command_threshold,
                    },
                )
            )
        return signals

    # ------------------------------------------------------------------
    # 落库：fingerprint 去重 + occurrences 增量累加
    # ------------------------------------------------------------------
    def _persist(
        self,
        conn: Any,
        project_id: str,
        session_id: str,
        signals: Iterable[_Signal],
    ) -> list[dict[str, Any]]:
        now = time.time()
        results: list[dict[str, Any]] = []
        fallback_session = session_id
        if not fallback_session:
            row = conn.execute(
                "SELECT id FROM swarm_sessions WHERE project_id = ? ORDER BY created_at ASC LIMIT 1",
                (project_id,),
            ).fetchone()
            fallback_session = str(row["id"]) if row is not None else ""
        for signal in signals:
            observed = max(1, int(signal.observed))
            detail = dict(signal.detail)
            detail["observed_count"] = observed
            row = conn.execute(
                "SELECT id, occurrences, detail_json FROM friction_signals "
                "WHERE project_id = ? AND fingerprint = ?",
                (project_id, signal.fingerprint),
            ).fetchone()
            if row is None:
                conn.execute(
                    """
                    INSERT INTO friction_signals (
                        project_id, session_id, run_id, card_id, signal_type, source,
                        detail_json, fingerprint, occurrences, severity, status,
                        first_seen_at, last_seen_at
                    ) VALUES (?, ?, '', ?, ?, ?, ?, ?, ?, ?, 'open', ?, ?)
                    """,
                    (
                        project_id,
                        session_id or str(detail.get("session_id") or "") or fallback_session,
                        str(detail.get("card_id") or ""),
                        signal.signal_type,
                        signal.source,
                        json.dumps(detail, ensure_ascii=False),
                        signal.fingerprint,
                        observed,
                        int(signal.severity),
                        now,
                        now,
                    ),
                )
                action = "created"
                occurrences = observed
            else:
                previous_detail: Mapping[str, Any] = {}
                try:
                    parsed = json.loads(row["detail_json"] or "{}")
                    if isinstance(parsed, Mapping):
                        previous_detail = parsed
                except (TypeError, json.JSONDecodeError):
                    previous_detail = {}
                previous_observed = int(previous_detail.get("observed_count", row["occurrences"]) or 0)
                delta = max(0, observed - previous_observed)
                occurrences = int(row["occurrences"] or 0) + delta
                # 保留首次 samples / 原因，只刷新总量与最新观测。
                merged = dict(previous_detail)
                merged.update(detail)
                merged["observed_count"] = max(previous_observed, observed)
                conn.execute(
                    "UPDATE friction_signals SET occurrences = ?, severity = ?, "
                    "detail_json = ?, last_seen_at = ? WHERE id = ?",
                    (
                        occurrences,
                        max(int(signal.severity), 1),
                        json.dumps(merged, ensure_ascii=False),
                        now,
                        int(row["id"]),
                    ),
                )
                action = "updated" if delta else "unchanged"

            results.append(
                {
                    "fingerprint": signal.fingerprint,
                    "signal_type": signal.signal_type,
                    "occurrences": occurrences,
                    "observed_count": observed,
                    "action": action,
                }
            )
        return results

    @staticmethod
    def _summary(project_id: str, session_id: str, results: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        return {
            "project_id": project_id,
            "session_id": session_id,
            "signal_count": len(results),
            "created": sum(1 for item in results if item.get("action") == "created"),
            "updated": sum(1 for item in results if item.get("action") == "updated"),
            "signals": [dict(item) for item in results],
        }
