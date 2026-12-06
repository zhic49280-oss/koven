"""P3-04 总控编排状态机：Run / Wave / Card 的唯一事实源。

本模块从 ``docs/design/01`` §4 与旧插件 ``core/orchestrator.py`` 的**行为**迁移而来，
但彻底脱掉了宿主插件上下文（``ctx`` / ``subagent_lifecycle`` / Hermes 钩子）。三条边界：

1. **只通过 :class:`~koven.core.protocols.AgentDispatchRuntime` 驱动子成员**。
   本文件不出现 ``subprocess``、不直接调 LLM、不 import ``runtime`` 层；卡片的
   执行者由构造函数注入（生产 = ``LocalAgentRuntime``，测试 = ``FakeAgentRuntime``）。
2. **模式能力只读策略表**：是否建 worktree / 要不要 verifier / 要不要 merge / 能否
   并行，一律取 :func:`~koven.core.mode_policy.policy_for`。本文件禁止按模式名
   写死分支（``scripts/check_mode_policy.py`` 会 FAIL）。
3. **Wave 结算信号不丢**：子成员完成 → :meth:`KovenOrchestrator.on_worker_finished`
   → ``db.is_wave_terminal`` + ``db.try_claim_wave_advance``（CAS）→ **恰好一次**
   进会话唤醒队列。总控流即使正在等 LLM，信号也只是排队，不会被丢弃。

关键不变量（被 ``tests/test_orchestrator_legacy_parity.py`` 覆盖）：

- 同一 wave 的 ``advance`` 只能被 CAS 抢占一次；
- 一次 wave 结算只唤醒一次总控，文案带 ``done=`` / ``blocked=`` 计数与阻塞原因；
- 打回累计到 ``max_card_rejections`` → 卡片 ``blocked``（不无限循环）；
- 成本累计超过 ``max_run_cost_usd`` → Run ``paused``；
- Architect 只读上限 3 次（第 4 次硬拒），且完成/暂停的 Run 不再受该守卫约束；
- 依赖卡（``depends_on``）未完成时派发推迟，``lock_contract`` 会把依赖卡顶到后续 wave。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Deque, Iterable, Mapping, Optional

from koven.core import notifications as notifications_module
from koven.core.evidence_gate import EvidenceGate, extract_evidence_ids
from koven.core.guards import (
    check_cost_budget,
    check_rejection_limit,
    estimate_tokens_cost_usd,
    is_destructive_command,
)
from koven.core.mode_policy import ModePolicy, policy_for
from koven.core.skill_loader import build_worker_context
from koven.roles.profiles import profile_reasoning_effort
from koven.roles.registry import BUILT_IN_ROLES, role_toolsets
from koven.schemas import RunMode
from koven.storage.runtime_settings import model_reasoning_effort, resolve_reasoning_effort

__all__ = [
    "CARD_ROLES",
    "COORDINATOR_TOOLS",
    "DEFAULT_CONFIG",
    "KovenOrchestrator",
    "ROLE_ALIASES",
    "WakeSignal",
    "extract_repo_path",
    "is_readonly_audit_intent",
    "parse_shortcut",
]

#: 可出现在卡片上的角色（``architect`` 是 #1 档案，但不是子成员）。
CARD_ROLES: tuple[str, ...] = tuple(r for r in BUILT_IN_ROLES if r != "architect")

ROLE_ALIASES: dict[str, str] = {
    "analyst": "researcher",
    "research": "researcher",
    "ui": "frontend",
    "fe": "frontend",
    "be": "backend",
    "api": "backend",
    "sec": "security",
    "writer": "docs",
    "doc": "docs",
    "qa": "verifier",
    "test": "verifier",
}

#: 只有总控（architect）能调用的编排工具；子成员调用一律硬拒。
COORDINATOR_TOOLS: frozenset[str] = frozenset(
    {
        "koven_init_run",
        "koven_lock_contract",
        "koven_approve_run",
        "koven_dispatch_wave",
        "koven_advance",
        "koven_card_update",
    }
)
#: 子成员允许的协作工具（只读/发言，不改编排状态）。
WORKER_ALLOWED_TOOLS: frozenset[str] = frozenset({"koven_post_message", "koven_status"})

WRITE_TOOLS: frozenset[str] = frozenset(
    {"write_file", "edit_file", "delete_file", "apply_patch", "write", "str_replace_editor"}
)
EXEC_TOOLS: frozenset[str] = frozenset({"terminal", "run_command", "browser_exec", "browser"})

#: Architect 直读上限（旧仓 35 项回归里的 ``Read Cap <= 3``）。
ARCHITECT_READ_CAP = 3

#: 运行期可覆盖的默认配置（与 ``runs`` 列一一对应）。
DEFAULT_CONFIG: dict[str, Any] = {
    "default_mode": RunMode.collab.value,
    "max_concurrent_workers": 6,
    "max_card_rejections": 4,
    "max_run_cost_usd": 5.0,
    "watchdog_timeout_seconds": 180,
    #: fail-closed 兜底；组合根会按审批设置注入真实值。
    "block_destructive_commands": True,
    "default_provider": "",
    "default_model": "",
}

_SHORTCUTS: dict[str, RunMode] = {
    "swarm": RunMode.collab,
    "audit": RunMode.audit,
    "goal": RunMode.goal,
    "batch": RunMode.batch,
}

_READONLY_HINTS = (
    "先分析",
    "只分析",
    "只读",
    "不要修改",
    "不要去操作",
    "不要改",
    "审查",
    "审计",
    "read-only",
    "readonly",
    "audit",
    "analysis only",
)
_IMPLEMENT_HINTS = ("实现", "开发", "修复", "重构", "提交", "implement", "build", "fix", "refactor")

_PATH_RE = re.compile(r"[A-Za-z]:[\\/][^\s，。；;、'\"`]+|(?:\.{0,2}/|[\w.-]+/)[^\s，。；;、'\"`]+")
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


@dataclass(frozen=True)
class Shortcut:
    """一次快捷指令解析结果（``/swarm`` / ``/audit`` / ``/goal`` / ``/batch``）。"""

    command: str
    mode: Optional[RunMode]
    remainder: str
    explicit: bool  # 用户显式写了模式（含裸 ``goal xxx`` 写法）


def parse_shortcut(raw: Any) -> Shortcut:
    """把用户输入解析成 ``RunMode`` 快捷指令；不是指令时 ``mode=None``。

    支持 ``/swarm goal X``、``/audit X``、``/goal X``、``/batch X`` 以及旧仓的
    裸写法 ``goal X``（仅当首词恰为命令词且后面还有正文）。
    """

    text = str(raw or "").strip()
    if not text:
        return Shortcut(command="", mode=None, remainder="", explicit=False)
    head, _, rest = text.partition(" ")
    token = head.lower().lstrip("/")
    if token in _SHORTCUTS:
        # ``/swarm goal x``：二级词是模式名时继续下钻。
        second, _, tail = rest.strip().partition(" ")
        if second.lower().strip("/") in _SHORTCUTS and second.lower() != token:
            return Shortcut(command=second.lower(), mode=_SHORTCUTS[second.lower()], remainder=tail.strip(), explicit=True)
        return Shortcut(command=token, mode=_SHORTCUTS[token], remainder=rest.strip(), explicit=True)
    return Shortcut(command="", mode=None, remainder=text, explicit=False)


def is_readonly_audit_intent(text: Any) -> bool:
    """只读/审查意图判定：出现实现类词就判为「要动手」。"""

    body = str(text or "").lower()
    if not body.strip():
        return False
    if any(hint in body for hint in _IMPLEMENT_HINTS):
        return False
    return any(hint in body for hint in _READONLY_HINTS)


def extract_repo_path(text: Any, fallback: str = "") -> str:
    """从自然语言里提取第一个**真实存在**的目录/文件（文件取父目录）；否则回落。"""

    body = str(text or "")
    for match in _PATH_RE.finditer(body):
        candidate = match.group(0).strip().strip("`'\"()[]<>,，。；;")
        if not candidate:
            continue
        try:
            path = Path(candidate).expanduser()
        except OSError:  # pragma: no cover - 非法盘符/超长路径
            continue
        if path.is_file():
            return str(path.parent)
        if path.is_dir():
            return str(path)
    return str(fallback or "")


@dataclass
class WakeSignal:
    """一次「总控该醒来了」的结构化信号（进队列，不落盘、不丢弃）。"""

    session_key: str
    run_id: str
    text: str
    kind: str = "wave_settled"
    wave: int = 0
    payload: dict[str, Any] = field(default_factory=dict)
    created_at: float = 0.0


@dataclass
class _WaveState:
    run_id: str
    wave: int
    tasks: list[asyncio.Task[Any]] = field(default_factory=list)
    worker_ids: list[str] = field(default_factory=list)
    settled: bool = False
    #: 仍在跑的子成员数（任务自身在结束前递减，避免「自己还没 done」导致永不结算）。
    active: int = 0


@dataclass
class _ChildRef:
    session_id: str
    run_id: str
    card_id: str
    role: str
    worker_role: str
    worker_id: str
    #: 子成员所属的 SwarmSession（DB 主键，用于回写卡片状态）。
    swarm_session_id: str = ""


class KovenOrchestrator:
    """Run/Wave/Card 状态机 + Architect 守卫 + 断路器（无宿主 ctx）。"""

    def __init__(
        self,
        db: Any,
        *,
        runtime: Any = None,
        paths: Any = None,
        spec_factory: Optional[Callable[..., Any]] = None,
        config: Optional[Mapping[str, Any]] = None,
        role_routing: Optional[Mapping[str, Mapping[str, str]]] = None,
        repo_root: str = "",
        wake_sink: Optional[Callable[[WakeSignal], Any]] = None,
        event_sink: Optional[Callable[[str, Mapping[str, Any]], Any]] = None,
        clock: Optional[Callable[[], float]] = None,
        evidence_gate: Any = None,
        verifier_flow: Any = None,
    ) -> None:
        self.db = db
        self.paths = paths
        self.runtime = runtime
        self.spec_factory = spec_factory
        # P3-09：证据硬核验 + 白纸验收流都由组合根注入；core 不 import runtime。
        self.evidence_gate = evidence_gate if evidence_gate is not None else EvidenceGate(db)
        self.verifier_flow = verifier_flow
        self.config: dict[str, Any] = {**DEFAULT_CONFIG, **dict(config or {})}
        self.role_routing: dict[str, Mapping[str, str]] = {
            str(key): dict(value) for key, value in dict(role_routing or {}).items()
        }
        self.repo_root = str(repo_root or "")
        self._wake_sink = wake_sink
        self._event_sink = event_sink
        self._clock = clock or time.time

        self._run_index: dict[str, str] = {}  # run_id -> session_id
        self._waves: dict[tuple[str, int], _WaveState] = {}
        self._children: dict[str, _ChildRef] = {}
        self._architect_reads: dict[str, list[str]] = {}
        self._wakes: Deque[WakeSignal] = deque()
        self._wake_event = asyncio.Event()

    # ------------------------------------------------------------------ 基础
    def _now(self) -> float:
        return float(self._clock())

    def _emit(self, event: str, payload: Mapping[str, Any]) -> None:
        if self._event_sink is not None:
            try:
                self._event_sink(event, dict(payload))
            except Exception:  # noqa: BLE001 - 观测失败不得影响编排
                pass

    def session_of(self, run_id: str) -> str:
        rid = str(run_id or "").strip()
        if not rid:
            return ""
        cached = self._run_index.get(rid)
        if cached:
            return cached
        sid = str(self.db.run_session_id(rid) or "")
        if sid:
            self._run_index[rid] = sid
        return sid

    def bind_run(self, session_id: str, run_id: str) -> None:
        """登记 run→session，便于只拿 run_id 的调用（测试/CLI）少传参。"""
        self._run_index[str(run_id)] = str(session_id)

    def _run(self, run_id: str) -> Optional[dict[str, Any]]:
        sid = self.session_of(run_id)
        if not sid:
            return None
        return self.db.get_run(sid, run_id)

    def _require_run(self, run_id: str) -> tuple[str, dict[str, Any]]:
        sid = self.session_of(run_id)
        run = self.db.get_run(sid, run_id) if sid else None
        if run is None:
            raise ValueError(f"run 不存在：{run_id!r}")
        return sid, run

    def policy(self, run: Mapping[str, Any]) -> ModePolicy:
        return policy_for(str(run.get("mode") or DEFAULT_CONFIG["default_mode"]))

    # ------------------------------------------------------------ 快捷指令
    def handle_shortcut(
        self,
        raw_text: Any,
        *,
        session_id: str = "",
        session_key: str = "",
        title: str = "",
    ) -> dict[str, Any]:
        """``/swarm`` ``/audit`` ``/goal`` ``/batch`` → 建 Run 并投递 kickoff 唤醒。"""

        shortcut = parse_shortcut(raw_text)
        goal = shortcut.remainder or str(raw_text or "").strip()
        mode = shortcut.mode or RunMode(self.config["default_mode"])
        if shortcut.mode is None and is_readonly_audit_intent(goal):
            mode = RunMode.audit
        if not session_id:
            raise ValueError("handle_shortcut 需要 session_id（SwarmSession 内部驱动）")

        run = self.init_run(
            {
                "title": title or (goal[:60] or "Koven Run"),
                "goal": goal,
                "mode": mode.value,
                "controller_session_key": session_key or session_id,
                "session_id": session_id,
                "repo_path": extract_repo_path(goal, self.repo_root),
                "auto_shortcut": True,
            }
        )
        if not run.get("ok"):
            return run
        if run.get("reused"):
            # 幂等复用：Run 已存在，不再重复投递 kickoff 唤醒（否则总控被同一 goal 唤醒两次）。
            reused_run = run["run"]
            return {
                "ok": True,
                "run": reused_run,
                "shortcut": shortcut.command or "",
                "mode": reused_run["mode"],
                "text": (
                    f"复用已有 Run（run_id={reused_run['id']}，phase={reused_run.get('phase')}）："
                    "未新建 Run，也未重复投递 kickoff。"
                ),
                "reused": True,
            }
        policy = self.policy(run["run"])
        next_step = (
            "koven_lock_contract(run_id=..., contract_md=..., cards=[...])"
            if policy.allows_parallel_cards
            else "koven_lock_contract(run_id=..., contract_md=..., cards=[...])（单卡模式：一次一张）"
        )
        kickoff = (
            f"已启动 Koven（mode={run['run']['mode']}, run_id={run['run']['id']}）。\n"
            f"下一步：{next_step}。"
        )
        if policy.requires_verifier:
            kickoff += "\n流程：派发 wave → 子成员完成 → koven_advance → verifier 白纸验收 → 合并队列。"
        else:
            kickoff += "\n流程：派发 wave → 子成员完成 → koven_advance（该模式无 verifier / 无合并）。"
        self._enqueue_wake(
            run["run"],
            wave=0,
            text=kickoff,
            kind="kickoff",
        )
        return {"ok": True, "run": run["run"], "shortcut": shortcut.command or "", "mode": run["run"]["mode"], "text": kickoff}

    # ------------------------------------------------------------- Run CRUD
    def default_idempotency_key(self, session_id: str, goal: str) -> str:
        """缺省幂等键：``session_id`` 与 ``goal`` 拼串的 sha1 前 12 位。

        goal 为空也要稳定（空串参与拼接），否则「同会话空 goal 重试」会各建一个 Run。
        """

        raw = f"{str(session_id or '').strip()}\x00{str(goal or '').strip()}".encode("utf-8")
        return hashlib.sha1(raw).hexdigest()[:12]

    @staticmethod
    def _run_idempotency_key(run: Mapping[str, Any]) -> str:
        """从 ``runs.summary_json`` 读回幂等键（未收口的 Run 该列只承载这个键）。"""

        raw = run.get("summary_json")
        if isinstance(raw, Mapping):
            return str(raw.get("idempotency_key") or "").strip()
        if not isinstance(raw, str) or not raw.strip():
            return ""
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            return ""
        if not isinstance(parsed, Mapping):
            return ""
        return str(parsed.get("idempotency_key") or "").strip()

    def find_reusable_run(self, session_id: str, idempotency_key: str) -> Optional[dict[str, Any]]:
        """同会话内找「同幂等键且未收口」的 Run；多条取最近更新的一条。

        ``completed`` / ``paused`` 的 Run 一律不复用：前者已收口，后者等人处理，
        复用会让新请求静默挂在一个停住的 Run 上。
        """

        key = str(idempotency_key or "").strip()
        if not key:
            return None
        # list_runs 按 updated_at DESC 排序，命中第一条即最近建/最近动的 Run。
        for run in self.db.list_runs(session_id, limit=10_000):
            if str(run.get("phase") or "") in {"completed", "paused"}:
                continue
            if self._run_idempotency_key(run) != key:
                continue
            self.bind_run(session_id, str(run.get("id") or ""))
            return run
        return None

    def init_run(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """建 Run（**不再有批准开干门禁**：派发无需 approval）。

        幂等：``idempotency_key`` 可选，缺省取 :meth:`default_idempotency_key`
        （``session_id`` + ``goal`` 的 sha1 前 12 位）。同会话内已存在同 key 且
        phase **不在** ``completed`` / ``paused`` 的 Run 时，直接返回该 Run 与它
        现有的卡片（``reused=True``），不新建、不重复 emit、不重建卡片。
        """

        data = dict(payload or {})
        session_id = str(data.get("session_id") or self.session_of(str(data.get("run_id") or "")) or "")
        if not session_id:
            raise ValueError("init_run 需要 session_id")
        requested = str(data.get("mode") or "").strip()
        goal = str(data.get("goal") or "").strip()
        mode = requested or str(self.config["default_mode"])
        if not requested and is_readonly_audit_intent(goal):
            mode = RunMode.audit.value
        if requested and requested != RunMode.goal.value and is_readonly_audit_intent(goal):
            mode = RunMode.audit.value
        policy_for(mode)  # 未知模式立刻 ValueError，绝不静默回落

        # 幂等判定放在 mode 校验之后：非法 mode 仍然硬拒，不会因为「有旧 Run」被放过。
        idempotency_key = str(data.get("idempotency_key") or "").strip() or self.default_idempotency_key(
            session_id, goal
        )
        reusable = self.find_reusable_run(session_id, idempotency_key)
        if reusable is not None:
            return {
                "ok": True,
                "run": reusable,
                "cards": self.db.list_cards(session_id, run_id=str(reusable["id"]), limit=10_000),
                "reused": True,
                "idempotency_key": idempotency_key,
            }

        run = self.db.create_run(
            session_id=session_id,
            title=str(data.get("title") or goal[:60] or "Koven Run"),
            goal=goal,
            mode=mode,
            repo_path=str(data.get("repo_path") or extract_repo_path(goal, self.repo_root)),
            base_branch=str(data.get("base_branch") or "main"),
            contract_md=str(data.get("contract_md") or ""),
            dod_commands=list(data.get("dod_commands") or []),
            phase="planning",
        )
        self.bind_run(session_id, run["id"])
        run = self.db.update_run(
            session_id,
            run["id"],
            controller_session_key=str(data.get("controller_session_key") or session_id),
            controller_session_id=str(data.get("controller_session_id") or ""),
            max_concurrent_workers=int(data.get("max_concurrent_workers") or self.config["max_concurrent_workers"]),
            max_card_rejections=int(data.get("max_card_rejections") or self.config["max_card_rejections"]),
            max_run_cost_usd=float(data.get("max_run_cost_usd") or self.config["max_run_cost_usd"]),
            plan_approved=1,
        ) or run
        # 幂等键先落 summary_json：未收口的 Run 该列只承载 {"idempotency_key": ...}；
        # 收口时整体覆盖为摘要。已收口的 Run 不参与复用，所以覆盖不会丢信息。
        self._write_run_summary_json(
            session_id, str(run["id"]), {"idempotency_key": idempotency_key}
        )
        run = self.db.get_run(session_id, str(run["id"])) or run
        cards = [
            self._create_card_record(sid=session_id, run=run, raw=item, index=index)
            for index, item in enumerate(list(data.get("cards") or []))
        ]
        self._emit("run.created", {"run_id": run["id"], "session_id": session_id, "mode": mode})
        return {
            "ok": True,
            "run": run,
            "cards": cards,
            "reused": False,
            "idempotency_key": idempotency_key,
        }

    # ------------------------------------------------- Run 收口摘要（v8）
    def _write_run_summary_json(
        self, session_id: str, run_id: str, payload: Mapping[str, Any]
    ) -> dict[str, Any]:
        """直写 ``runs.summary_json``。

        ``SwarmDB.update_run`` 的列白名单不含 ``summary_json``（本步不动 db 层），
        因此这里用参数化 SQL 直写，只落调用方给的真实数据。
        """

        data = dict(payload)
        text = json.dumps(data, ensure_ascii=False, sort_keys=True)
        with self.db.tx() as conn:
            conn.execute(
                "UPDATE runs SET summary_json = ?, updated_at = ? WHERE id = ? AND session_id = ?",
                (text, self._now(), str(run_id), str(session_id)),
            )
        return data

    def collect_run_summary(
        self, session_id: str, cards: Iterable[Mapping[str, Any]], *, run_id: str = ""
    ) -> dict[str, Any]:
        """按库里的真实数据组装收口摘要（取不到就是空串/空列表，不编造）。

        - ``summary``：该 Run 最后一条有正文的 assistant turn（给了 ``run_id`` 就只认
          绑在这个 Run 上的 turn，绝不拿同会话别的 Run 的话冒充本轮结果）；没有则取
          最后一张卡的 ``summary``；都没有就是空串（不拿 goal 顶上，避免把「计划」
          谎报成「结果」）。
        - ``files``：各卡 ``handle_json.changed_files`` 去重（保插入序）。
        - ``error_code``：存在 ``blocked`` / ``interrupted`` 卡就是 ``BLOCKED``，否则空串。
        """

        rows = [card for card in (cards or []) if isinstance(card, Mapping)]
        want_run = str(run_id or "").strip()
        summary = ""
        for turn in reversed(self.db.list_turns(session_id, limit=10_000)):
            if str(turn.get("role") or "") != "assistant":
                continue
            if want_run and str(turn.get("run_id") or "") != want_run:
                continue
            text = str(turn.get("content") or "").strip()
            if text:
                summary = text
                break
        if not summary:
            for card in reversed(rows):
                text = str(card.get("summary") or "").strip()
                if text:
                    summary = text
                    break
        files: list[str] = []
        for card in rows:
            for path in self._card_changed_files(card):
                if path not in files:
                    files.append(path)
        blocked = any(
            str(card.get("status") or "") in {"blocked", "interrupted"} for card in rows
        )
        return {"summary": summary, "files": files, "error_code": "BLOCKED" if blocked else ""}

    @staticmethod
    def _card_changed_files(card: Mapping[str, Any]) -> list[str]:
        """读卡片 ``handle_json.changed_files``；``db`` 已把该列解成 ``handle`` 字典。"""

        handle: Any = card.get("handle")
        if not isinstance(handle, Mapping):
            raw = card.get("handle_json")
            if isinstance(raw, str) and raw.strip():
                try:
                    handle = json.loads(raw)
                except (TypeError, ValueError):
                    handle = {}
            else:
                handle = {}
        if not isinstance(handle, Mapping):
            return []
        return [str(path).strip() for path in (handle.get("changed_files") or []) if str(path).strip()]

    def record_run_summary(
        self, session_id: str, run_id: str, payload: Mapping[str, Any]
    ) -> dict[str, Any]:
        """把收口摘要写进 ``runs.summary_json``：只保留 summary / files / error_code。"""

        data = {
            "summary": str(payload.get("summary") or ""),
            "files": [str(item) for item in list(payload.get("files") or [])],
            "error_code": str(payload.get("error_code") or ""),
        }
        return self._write_run_summary_json(session_id, run_id, data)

    def _close_out_run(
        self, session_id: str, run_id: str, cards: Iterable[Mapping[str, Any]]
    ) -> dict[str, Any]:
        """Run 置 ``completed`` 后写收口摘要，并返回含最新 ``summary_json`` 的 Run。"""

        run = self.db.update_run(session_id, run_id, phase="completed") or {}
        self.record_run_summary(
            session_id, run_id, self.collect_run_summary(session_id, cards, run_id=run_id)
        )
        final = self.db.get_run(session_id, run_id) or run
        # 收口通知只写真实落库后的状态（含阻塞卡计数），不猜「大概完成了」。
        notifications_module.notify_run_completed(self.db, final, cards)
        return final

    def _create_card_record(self, *, sid: str, run: Mapping[str, Any], raw: Mapping[str, Any], index: int) -> dict[str, Any]:
        item = dict(raw or {})
        role = self._normalize_role(item.get("role"), mode=str(run.get("mode") or ""))
        title = str(item.get("title") or item.get("goal") or f"Card {index + 1}").strip()
        goal = str(item.get("goal") or item.get("description") or title).strip()
        card = self.db.create_card(
            session_id=sid,
            run_id=str(run["id"]),
            role=role,
            title=title,
            goal=goal,
            wave=int(item.get("wave") or 1),
            stage=str(item.get("stage") or "develop"),
            ui_mode=str(item.get("ui_mode") or ("prototype" if "prototype" in goal.lower() else "app")),
            ownership=list(item.get("ownership") or []),
            depends_on=list(item.get("depends_on") or []),
            status=str(item.get("status") or "contract"),
        )
        return card

    def _normalize_role(self, raw_role: Any, *, mode: str) -> str:
        text = str(raw_role or "").strip().lower()
        if not text:
            if RunMode(mode) is RunMode.audit:
                return "researcher"
            raise ValueError(
                "cards[].role 缺失：非 audit 模式必须显式指定角色（"
                + "|".join(CARD_ROLES)
                + "）"
            )
        text = ROLE_ALIASES.get(text, text)
        if text not in CARD_ROLES:
            raise ValueError(f"非法角色 {raw_role!r}；允许值：{'|'.join(CARD_ROLES)}")
        return text

    def lock_contract(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """锁契约 + 落卡片（依赖拓扑顶 wave）。``plan_approved`` 仅作展示位。"""

        data = dict(payload or {})
        run_id = str(data.get("run_id") or "")
        sid, run = self._require_run(run_id)
        cards_in = data.get("cards")
        if not isinstance(cards_in, list) or not cards_in:
            return {
                "ok": False,
                "error": (
                    "cards 不能为空：role 必须是 "
                    + "|".join(CARD_ROLES)
                    + " 之一（audit 模式可省略并推断 researcher）"
                ),
            }
        for item in cards_in:
            if not isinstance(item, Mapping):
                return {"ok": False, "error": f"非法卡片元素：{item!r}（必须是对象）"}
            try:
                self._normalize_role(item.get("role"), mode=str(run.get("mode") or ""))
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}

        planned: list[dict[str, Any]] = [dict(item) for item in cards_in]
        # 先按标题建索引，供 depends_on（标题或 1-based 序号）解析。
        titles: dict[str, int] = {}
        for index, item in enumerate(planned):
            titles[str(item.get("title") or "").strip()] = index
            titles.setdefault(str(item.get("goal") or "").strip(), index)
        for index, item in enumerate(planned):
            deps = [str(dep).strip() for dep in (item.get("depends_on") or []) if str(dep).strip()]
            for dep in deps:
                target_index = titles.get(dep)
                if target_index is None and dep.isdigit() and 1 <= int(dep) <= index:
                    target_index = int(dep) - 1
                if target_index is None:
                    raise ValueError(f"depends_on 引用了不存在的卡片：{dep!r}")
                target_wave = int(planned[target_index].get("wave") or 1)
                item["wave"] = max(int(item.get("wave") or 1), target_wave + 1)
            if deps:
                item["depends_on"] = deps

        contract_md = str(data.get("contract_md") or run.get("contract_md") or "")
        updates: dict[str, Any] = {"contract_md": contract_md, "plan_approved": 1}
        if str(run.get("phase") or "") == "planning":
            updates["phase"] = "running"
        if data.get("repo_path"):
            updates["repo_path"] = str(data["repo_path"])
        if not self.policy(run).allows_parallel_cards:
            updates["max_concurrent_workers"] = 1
        updated = self.db.update_run(sid, run_id, **updates) or run

        added = []
        for item in planned:
            raw_deps = [str(dep).strip() for dep in (item.get("depends_on") or [])]
            # 依赖在库内以标题保存（派发时按标题查 done），与旧仓语义一致。
            added.append(
                self.db.create_card(
                    session_id=sid,
                    run_id=run_id,
                    role=self._normalize_role(item.get("role"), mode=str(updated.get("mode") or "")),
                    title=str(item.get("title") or item.get("goal") or "Card").strip(),
                    goal=str(item.get("goal") or item.get("description") or item.get("title") or "Card").strip(),
                    wave=int(item.get("wave") or 1),
                    stage=str(item.get("stage") or "develop"),
                    ui_mode=str(item.get("ui_mode") or "app"),
                    ownership=list(item.get("ownership") or []),
                    depends_on=raw_deps,
                    status=str(item.get("status") or "contract"),
                )
            )
        self._emit("run.contract_locked", {"run_id": run_id, "cards": len(added)})
        return {"ok": True, "run": updated, "added_cards": added, "cards": added}

    def approve_run(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """切模式 / 显式批准（UI 用）。空卡且未绑会话 → 明确拒绝（不是批准开干门禁）。"""

        data = dict(payload or {})
        run_id = str(data.get("run_id") or "")
        sid, run = self._require_run(run_id)
        cards = self.db.list_cards(sid, run_id=run_id, limit=10_000)
        controller = str(run.get("controller_session_key") or run.get("controller_session_id") or "").strip()
        if not cards and not controller:
            return {
                "ok": False,
                "error": "还没有任何任务卡且未绑定架构师会话；请先 lock_contract 或绑定 controller session",
            }
        updates: dict[str, Any] = {"plan_approved": 1}
        if data.get("mode"):
            mode = str(data["mode"])
            policy_for(mode)
            updates["mode"] = mode
        if str(run.get("phase") or "") == "planning":
            updates["phase"] = "running"
        updated = self.db.update_run(sid, run_id, **updates) or run
        wake = (
            f"Run {run_id} 已进入 {updated.get('phase')}（mode={updated.get('mode')}）。"
            + (f"当前有 {len(cards)} 张卡。" if cards else "当前 has 0 cards yet；下一步调用 koven_lock_contract 落卡。")
        )
        if not cards:
            wake += " 提示：koven_lock_contract(run_id=..., cards=[...])。"
        self._enqueue_wake(updated, wave=0, text=wake, kind="approval")
        return {"ok": True, "run": updated, "card_count": len(cards), "woke_controller": True, "wake": wake}

    def pause_run(self, run_id: str) -> dict[str, Any]:
        sid, run = self._require_run(run_id)
        updated = self.db.update_run(sid, run_id, phase="paused") or run
        self._emit("run.updated", {"run_id": run_id, "phase": "paused"})
        notifications_module.notify_run_paused(
            self.db, updated, note="Run 被暂停，等待人工处理。"
        )
        return {"ok": True, "run": updated}

    def resume_run(self, run_id: str) -> dict[str, Any]:
        sid, run = self._require_run(run_id)
        updated = self.db.update_run(sid, run_id, phase="running") or run
        self._emit("run.updated", {"run_id": run_id, "phase": "running"})
        return {"ok": True, "run": updated}

    def reply_card(self, run_id: str, card_id: str, reply: str) -> dict[str, Any]:
        sid, _run = self._require_run(run_id)
        card = self.db.get_card(sid, card_id)
        if card is None:
            return {"ok": False, "error": f"card 不存在：{card_id}"}
        updated = self.db.update_card(sid, card_id, human_reply=str(reply), status="contract", stage="develop")
        self.post_message(
            session_id=sid,
            run_id=run_id,
            card_id=card_id,
            author="human",
            kind="answer",
            content=str(reply),
            to_role=str(card.get("role") or ""),
        )
        return {"ok": True, "card": updated}

    # --------------------------------------------------------- Wave / 派发
    def dispatch_wave(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """派发一个 wave；返回 ``launched`` / ``deferred_by_deps``（同步，异步任务在跑）。"""

        data = dict(payload or {})
        run_id = str(data.get("run_id") or "")
        sid, run = self._require_run(run_id)
        wave = int(data.get("wave") or run.get("current_wave") or 1)
        policy = self.policy(run)
        state = self._wave_state(run_id, wave)
        if state.settled:
            # 该 wave 上轮已结算（被打回/重试后重新派发）→ 释放 CAS 以便再次唤醒。
            self.db.ensure_wave(sid, run_id, wave, status="running", reset_claim=True)
            state.settled = False
        else:
            self.db.ensure_wave(sid, run_id, wave, status="running")
        cards = [
            card
            for card in self.db.list_cards(sid, run_id=run_id, wave=wave, limit=10_000)
            if str(card.get("status") or "") in {"contract", "interrupted", "develop"}
        ]
        deferred: list[dict[str, Any]] = []
        launchable: list[dict[str, Any]] = []
        for card in cards:
            pending = self._pending_dependencies(sid, run_id, card)
            if pending:
                deferred.append({"card_id": card["id"], "role": card["role"], "pending": pending})
            else:
                launchable.append(card)
        if not policy.allows_parallel_cards:
            launchable = launchable[: int(policy.max_cards_default or 1)]

        launched: list[dict[str, Any]] = []
        for card in launchable:
            launched.append(self._launch_card(sid, run, card, worker_role="developer"))

        if wave > int(run.get("current_wave") or 0):
            self.db.update_run(sid, run_id, current_wave=wave)
        if str(run.get("phase") or "") in {"planning", "contract_locked"}:
            self.db.update_run(sid, run_id, phase="running")
        self._emit("wave.dispatched", {"run_id": run_id, "wave": wave, "launched": len(launched)})
        return {"ok": True, "wave": wave, "launched": launched, "deferred_by_deps": deferred}

    def _pending_dependencies(self, sid: str, run_id: str, card: Mapping[str, Any]) -> list[str]:
        deps = [str(dep).strip() for dep in (card.get("depends_on") or []) if str(dep).strip()]
        if not deps:
            return []
        by_title = {
            str(item.get("title") or "").strip(): str(item.get("status") or "")
            for item in self.db.list_cards(sid, run_id=run_id, limit=10_000)
        }
        return [dep for dep in deps if by_title.get(dep) not in {"done"}]

    def _launch_card(self, sid: str, run: Mapping[str, Any], card: Mapping[str, Any], *, worker_role: str) -> dict[str, Any]:
        if self.runtime is None or self.spec_factory is None:
            raise RuntimeError("dispatch 需要注入 runtime 与 spec_factory（编排层不得自建 LLM/子进程）")
        run_id = str(run["id"])
        worker_id = f"wk_{uuid.uuid4().hex[:8]}"
        attempt = int(card.get("attempt") or 0) + 1
        updates: dict[str, Any] = {"attempt": attempt, "last_activity_at": self._now()}
        if worker_role == "verifier":
            updates.update({"status": "review", "verifier_subagent_id": worker_id})
        else:
            updates.update({"status": "developing", "subagent_id": worker_id})
        card = self.db.update_card(sid, str(card["id"]), **updates) or card

        working_directory = str(card.get("worktree_path") or run.get("repo_path") or self.repo_root or ".")
        stage = str(card.get("stage") or "develop")
        try:
            system_context = build_worker_context(
                role=str(card["role"]),
                stage=stage,
                ui_mode=str(card.get("ui_mode") or "app"),
                card=dict(card),
                contract_md=str(run.get("contract_md") or ""),
                repo_path=working_directory,
            )
        except Exception:  # noqa: BLE001 - 技能缺失不得阻断派发
            system_context = f"角色：{card['role']}\n阶段：{stage}\n目标：{card.get('goal')}"
        # 让成员知道命令跑在哪个 shell 里（pwsh / powershell 5.1 / cmd 语法不同）；
        # 必须按 config.terminal.shell 解析，否则用户设了 cmd 仍会收到 PowerShell 提示。
        from koven.storage.runtime_settings import runtime_shell
        from koven.storage.shell_env import shell_hint

        system_context = f"{system_context}\n\n{shell_hint(runtime_shell())}"
        provider_id, model = self.resolve_role_route(str(card["role"]))
        reasoning_effort, reasoning_source = self._resolve_reasoning_effort(str(card["role"]))
        session_row = self.db.get_session(sid) or {}
        spec = self.spec_factory(
            session_id=sid,
            run_id=run_id,
            card_id=str(card["id"]),
            role=str(card["role"]),
            worker_role=worker_role,
            stage=stage,
            goal=str(card.get("goal") or card.get("title") or ""),
            system_context=system_context,
            working_directory=working_directory,
            ownership_globs=tuple(card.get("ownership") or ()),
            provider_id=provider_id or str(self.config.get("default_provider") or ""),
            model=model or str(self.config.get("default_model") or ""),
            reasoning_effort=reasoning_effort,
            allowed_tools=role_toolsets(str(card["role"])),
            project_id=str(session_row.get("project_id") or ""),
            worker_id=worker_id,
        )
        state = self._wave_state(run_id, int(card.get("wave") or 1))
        if state.settled:
            # 上一轮已结算的 wave 再次派发（verifier 复审 / 打回重做）→ 释放 CAS。
            self.db.ensure_wave(sid, run_id, int(card.get("wave") or 1), status="running", reset_claim=True)
            state.settled = False
        state.worker_ids.append(worker_id)
        state.active += 1
        task = asyncio.ensure_future(self._drive_worker(sid, run, card, spec, worker_role, worker_id))
        state.tasks.append(task)
        self._children[worker_id] = _ChildRef(
            session_id="",  # 子成员 child_session 由运行时回调登记（register_child_session）
            run_id=run_id,
            card_id=str(card["id"]),
            role=str(card["role"]),
            worker_role=worker_role,
            worker_id=worker_id,
            swarm_session_id=sid,
        )
        self._emit(
            "worker.started",
            {
                "run_id": run_id,
                "card_id": card["id"],
                "worker_id": worker_id,
                "role": card["role"],
                "worker_role": worker_role,
                # 让「档位从哪来」可见：role_profile / config / unset。
                "reasoning_effort": reasoning_effort or "",
                "reasoning_effort_source": reasoning_source,
            },
        )
        return {
            "card_id": str(card["id"]),
            "role": str(card["role"]),
            "worker_id": worker_id,
            "subagent_id": worker_id,
            "worker_role": worker_role,
            "wave": int(card.get("wave") or 1),
        }

    async def _drive_worker(
        self,
        sid: str,
        run: Mapping[str, Any],
        card: Mapping[str, Any],
        spec: Any,
        worker_role: str,
        worker_id: str,
    ) -> Any:
        try:
            result = await self.runtime.run(spec)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - 子成员崩溃必须收敛成结构化终态
            result = _FailedResult(error_code=type(exc).__name__, output=str(exc))
        state = self._wave_state(str(run["id"]), int(card.get("wave") or 1))
        state.active = max(0, state.active - 1)
        info: dict[str, Any] = {
            "worker_id": worker_id,
            "session_id": sid,
            "run_id": str(run["id"]),
            "card_id": str(card["id"]),
            "worker_role": worker_role,
            "role": str(card.get("role") or ""),
            "wave": int(card.get("wave") or 1),
        }
        # P3-09：verifier 收口前先跑白纸独立验收（真 DoD 重跑），结果随终态一起交给
        # 同步结算函数；不能把同步 subprocess 塞进事件循环，故用线程池等待。
        if (
            worker_role == "verifier"
            and self.verifier_flow is not None
            and self.policy(run).requires_verifier
            and str(getattr(result, "status", "") or "") == "succeeded"
        ):
            try:
                info["verifier_report"] = await asyncio.to_thread(
                    self.verifier_flow.run,
                    str(card["id"]),
                    session_id=sid,
                )
            except Exception as exc:  # noqa: BLE001 - 验收异常必须在结算处显式驳回
                info["verifier_flow_error"] = f"{type(exc).__name__}: {exc}"
        self.on_worker_finished(result, info)
        return result

    def _wave_state(self, run_id: str, wave: int) -> _WaveState:
        key = (str(run_id), int(wave))
        state = self._waves.get(key)
        if state is None:
            state = _WaveState(run_id=str(run_id), wave=int(wave))
            self._waves[key] = state
        return state

    async def wait_wave(self, run_id: str, wave: int, *, timeout: Optional[float] = None) -> list[Any]:
        """等待该 wave 已派发的子成员全部返回（真实任务，不是轮询假等待）。"""

        state = self._waves.get((str(run_id), int(wave)))
        if state is None or not state.tasks:
            return []
        pending = [task for task in state.tasks if not task.done()]
        if not pending:
            return [task.result() for task in state.tasks]
        if timeout is None:
            return list(await asyncio.gather(*pending, return_exceptions=True))
        return list(await asyncio.wait_for(asyncio.gather(*pending, return_exceptions=True), timeout))

    def active_workers(self, run_id: str) -> int:
        total = 0
        for (rid, _wave), state in self._waves.items():
            if rid != str(run_id):
                continue
            total += sum(1 for task in state.tasks if not task.done())
        return total

    # ------------------------------------------------- 子成员完成 / 断路器
    def on_worker_finished(self, result: Any, info: Mapping[str, Any]) -> None:
        """子成员终态 → 卡片状态机 → wave 结算（CAS，恰好一次唤醒）。"""

        run_id = str(info.get("run_id") or "")
        card_id = str(info.get("card_id") or "")
        sid = str(info.get("session_id") or self.session_of(run_id))
        run = self.db.get_run(sid, run_id) if sid else None
        if run is None:
            return
        card = self.db.get_card(sid, card_id) if card_id else None
        if card is None:
            return
        status = str(getattr(result, "status", "failed") or "failed")
        output = str(getattr(result, "output", "") or "")
        turns = int(getattr(result, "turns", 0) or 0)
        tokens = int(getattr(result, "tokens", 0) or 0)
        worker_role = str(info.get("worker_role") or "developer")
        policy = self.policy(run)

        self.db.add_evidence(
            session_id=sid,
            run_id=run_id,
            card_id=card_id,
            actor_role=str(card.get("role") or ""),
            kind="worker_result",
            exit_code=0 if status == "succeeded" else 1,
            output_excerpt=output[:4000],
        )

        if worker_role == "verifier":
            self._settle_verifier(
                sid,
                run,
                card,
                status,
                output,
                verifier_report=info.get("verifier_report"),
                verifier_flow_error=str(info.get("verifier_flow_error") or ""),
            )
        else:
            self._settle_developer(sid, run, card, status, output, policy)
        updated = self.db.get_card(sid, card_id)
        self._emit(
            "worker.finished",
            {
                "run_id": run_id,
                "card_id": card_id,
                "status": status,
                "turns": turns,
                "tokens": tokens,
                "card_status": (updated or {}).get("status"),
            },
        )
        self._maybe_settle_wave(sid, run, int(card.get("wave") or info.get("wave") or 1))

    def _settle_developer(
        self,
        sid: str,
        run: Mapping[str, Any],
        card: Mapping[str, Any],
        status: str,
        output: str,
        policy: ModePolicy,
    ) -> None:
        if status != "succeeded":
            reason = output.strip() or f"worker {status}"
            self.db.update_card(
                sid,
                str(card["id"]),
                status="blocked",
                blocked_reason=reason[:2000],
                summary=output[:4000],
            )
            self.post_message(
                session_id=sid,
                run_id=str(run["id"]),
                card_id=str(card["id"]),
                author=str(card.get("role") or ""),
                kind="block",
                content=reason,
                to_role="architect",
            )
            return
        # P3-09 Evidence Gate：交卷声明（ev-* / 文件 / DoD）必须先过硬核验。
        # 失败时 enforce 已把卡片打回 blocked 并发出 [EVIDENCE_GAP] 看板消息。
        gate_report = None
        if self.evidence_gate is not None:
            gate_report = self.evidence_gate.enforce(str(card["id"]), session_id=sid)
            if not gate_report.ok:
                return
        current = self.db.get_card(sid, str(card["id"])) or card
        if str(current.get("status") or "") == "blocked":
            # 子成员显式交卷 blocked（未完成）：不能因为模型本轮「正常结束」就洗白。
            return
        if policy.requires_verifier:
            self.db.update_card(sid, str(card["id"]), status="review", summary=output[:4000])
            self.post_message(
                session_id=sid,
                run_id=str(run["id"]),
                card_id=str(card["id"]),
                author=str(card.get("role") or ""),
                kind="review_request",
                content=f"已认领并完成开发，请 @审查测试 验收。摘要：{output[:400] or '（无输出）'}",
                to_role="verifier",
            )
        else:
            self.db.update_card(sid, str(card["id"]), status="done", summary=output[:4000])
            self._maybe_enqueue_merge(sid, run, card, policy)

    def _settle_verifier(
        self,
        sid: str,
        run: Mapping[str, Any],
        card: Mapping[str, Any],
        status: str,
        output: str,
        *,
        verifier_report: Any = None,
        verifier_flow_error: str = "",
    ) -> None:
        """P3-09：白纸验收结算。

        - ``requires_verifier`` 的模式（collab/goal）先跑/接收 ``verifier_flow`` 的
          独立实测报告；报告不通过 → 打回 ``develop``。
        - 其余模式直接用 ``evidence_gate`` 对开发者交卷声明做终审。
        - Verifier 结论只能引用本次自产的 ``ev-*``；引用开发者 ev →
          ``VERIFIER_CITED_DEV_EVIDENCE`` 直接驳回。
        """

        policy = self.policy(run)
        card_id = str(card["id"])
        gate = self.evidence_gate
        gate_report = gate.verify(card_id, session_id=sid) if gate is not None else None

        if not policy.requires_verifier:
            if gate_report is not None and not gate_report.ok:
                # 无 verifier 模式：证据门禁就是终审，enforce 负责打回 + 发消息。
                if gate is not None:
                    gate.enforce(card_id, session_id=sid)
                return
            if _verdict_of(output) == "APPROVE" and status == "succeeded":
                self._approve_card(sid, run, card, output, verifier_report=None, policy=policy)
            else:
                self._reject_verifier_card(
                    sid, run, card, _strip_verdict(output) or "verifier rejected"
                )
            return

        report = verifier_report
        if report is None and self.verifier_flow is not None and status == "succeeded" and not verifier_flow_error:
            try:
                report = self.verifier_flow.run(card_id, session_id=sid)
            except Exception as exc:  # noqa: BLE001 - 验收流异常绝不放行
                verifier_flow_error = f"{type(exc).__name__}: {exc}"

        claim = gate.collect_claim(card_id, session_id=sid) if gate is not None else None
        developer_ids = tuple(claim.evidence_ids) if claim is not None else ()
        own_ids = tuple(str(item) for item in (getattr(report, "evidence_ids", ()) or ()))
        cited = set(extract_evidence_ids(output))
        illegal_citations = sorted((cited & set(developer_ids)) - set(own_ids))

        reasons: list[str] = []
        if status != "succeeded":
            reasons.append(_strip_verdict(output) or f"verifier {status}")
        if verifier_flow_error:
            reasons.append(f"VERIFIER_FLOW_ERROR: {verifier_flow_error}")
        if report is not None and not getattr(report, "ok", False):
            failures = tuple(getattr(report, "failures", ()) or ())
            reasons.extend([str(item) for item in failures] or [str(getattr(report, "summary", lambda: "")())])
        if gate_report is not None and not gate_report.ok:
            reasons.extend(v.detail for v in gate_report.violations)
        if illegal_citations:
            if own_ids:
                # 验收员自己已经白纸复跑出证据，提到开发者证据只是叙述，不构成放水。
                # 之前一律驳回会让真实模型每次都被打回（实测连续两轮）。
                self._emit(
                    "verifier.citation_notice",
                    {
                        "session_id": sid,
                        "run_id": str(run.get("id") or ""),
                        "card_id": str(card.get("id") or ""),
                        "cited_dev_evidence": list(illegal_citations),
                        "own_evidence": list(own_ids),
                    },
                )
            else:
                reasons.append(
                    "VERIFIER_CITED_DEV_EVIDENCE: Verifier 只引用了开发者证据 "
                    + "、".join(illegal_citations)
                    + "，本次验收没有自产 ev-*（白纸复跑未留下证据）"
                )

        if reasons:
            self._reject_verifier_card(
                sid,
                run,
                card,
                "\n".join(reason for reason in reasons if reason),
                report=report,
                rollback_develop=self.verifier_flow is not None,
            )
            return
        if _verdict_of(output) != "APPROVE":
            self._reject_verifier_card(
                sid,
                run,
                card,
                _strip_verdict(output) or "verifier rejected",
                report=report,
                rollback_develop=self.verifier_flow is not None,
            )
            return
        self._approve_card(sid, run, card, output, verifier_report=report, policy=policy)

    def _approve_card(
        self,
        sid: str,
        run: Mapping[str, Any],
        card: Mapping[str, Any],
        output: str,
        *,
        verifier_report: Any,
        policy: ModePolicy,
    ) -> None:
        own_ids = tuple(str(item) for item in (getattr(verifier_report, "evidence_ids", ()) or ()))
        summary = "VERDICT: APPROVE"
        if own_ids:
            summary += " 自产证据：" + "、".join(own_ids)
        if output and "VERDICT" not in output.upper():
            summary += f"。{output[:300]}"
        self.db.update_card(
            sid,
            str(card["id"]),
            status="done",
            verifier_subagent_id="",
            evidence_status="ok",
            summary=summary[:4000],
        )
        meta: dict[str, Any] = {}
        if verifier_report is not None:
            meta["verifier_report"] = verifier_report.to_dict()
        self.post_message(
            session_id=sid,
            run_id=str(run["id"]),
            card_id=str(card["id"]),
            author="verifier",
            kind="review_result",
            content=f"VERDICT: APPROVE。自产证据 {len(own_ids)} 条。",
            to_role="architect",
            evidence_refs=list(own_ids) or None,
            meta=meta or None,
        )
        self._maybe_enqueue_merge(sid, run, card, policy)

    def _reject_verifier_card(
        self,
        sid: str,
        run: Mapping[str, Any],
        card: Mapping[str, Any],
        reason: str,
        *,
        report: Any = None,
        rollback_develop: bool = False,
    ) -> None:
        """验收失败 → 回传开发者卡片（白纸流 ``status='develop'`` + ``review_result``）。"""

        rejections = int(card.get("rejections") or 0) + 1
        limit = int(run.get("max_card_rejections") or self.config["max_card_rejections"])
        breaker, _msg = check_rejection_limit(rejections, limit)
        reason_text = str(reason or "verifier rejected")
        updates: dict[str, Any] = {
            "status": "blocked" if breaker else ("develop" if rollback_develop else "contract"),
            "stage": "develop" if rollback_develop else "rejection",
            "rejections": rejections,
            "last_rejection_reason": reason_text[:2000],
            "verifier_subagent_id": "",
            "summary": reason_text[:4000],
        }
        if breaker:
            updates["blocked_reason"] = f"打回熔断：{rejections}/{limit} 次仍未通过；{reason_text[:400]}"
        self.db.update_card(sid, str(card["id"]), **updates)
        # B-A4：累计值之外再留事件（谁/何时/为何），快照据此渲染独立打回卡。
        self.db.record_rejection(
            session_id=sid,
            run_id=str(run["id"]),
            card_id=str(card["id"]),
            reason=reason_text,
            author="verifier",
        )
        own_ids = [str(item) for item in (getattr(report, "evidence_ids", ()) or ())]
        meta: dict[str, Any] = {}
        if report is not None:
            meta["verifier_report"] = report.to_dict()
        self.post_message(
            session_id=sid,
            run_id=str(run["id"]),
            card_id=str(card["id"]),
            author="verifier",
            kind="review_result",
            content=f"审查未通过（第 {rejections} 次，已退回 develop）：{reason_text[:900]}",
            to_role=str(card.get("role") or ""),
            evidence_refs=own_ids or None,
            meta=meta or None,
        )

    def _maybe_enqueue_merge(self, sid: str, run: Mapping[str, Any], card: Mapping[str, Any], policy: ModePolicy) -> None:
        if not policy.requires_merge:
            return
        session = self.db.get_session(sid) or {}
        branch = str(card.get("worktree_branch") or f"swarm/{sid[-8:]}/{str(card['id'])[-6:]}")
        target = str(session.get("session_branch") or run.get("base_branch") or "main")
        self.db.create_merge_item(
            project_id=str(run.get("project_id") or session.get("project_id") or ""),
            session_id=sid,
            run_id=str(run["id"]),
            card_id=str(card["id"]),
            branch=branch,
            target_branch=target,
            merge_level="card_to_session" if session.get("session_branch") else "session_to_base",
            base_commit_sha=str(session.get("base_commit_sha") or ""),
            head_commit_sha=str(card.get("head_commit_sha") or ""),
            status="queued",
            detail=f"queued: {branch} -> {target}",
        )
        self._emit("merge.enqueued", {"run_id": str(run["id"]), "card_id": str(card["id"])})

    def _wave_settled(self, sid: str, run_id: str, wave: int) -> bool:
        """Wave 结算判据：无在途任务，且每张卡都已落终态或已被打回待重派。

        ``contract`` 且 ``rejections == 0`` 表示该卡本 wave 尚未派发 → 不结算，
        避免并行策略下「先派一张就宣布整个 wave 完成」。
        """

        cards = self.db.list_cards(sid, run_id=run_id, wave=wave, limit=10_000)
        if not cards:
            return False
        for card in cards:
            status = str(card.get("status") or "")
            if status in {"done", "blocked", "interrupted"}:
                continue
            if status == "review":
                continue  # 开发者已完成，等 advance 决定 verifier / 直接收口
            if status == "develop":
                continue  # P3-09：verifier 打回后等总控重新派发开发者
            if status == "contract" and int(card.get("rejections") or 0) > 0:
                continue  # 被打回，等总控重新派发
            return False
        return True

    def _maybe_settle_wave(self, sid: str, run: Mapping[str, Any], wave: int) -> None:
        run_id = str(run["id"])
        state = self._waves.get((run_id, int(wave)))
        if state is not None and state.active > 0:
            return
        if not self._wave_settled(sid, run_id, wave):
            return
        if not self.db.try_claim_wave_advance(sid, run_id, wave):
            return  # CAS 已由另一条完成信号抢到 → 不重复唤醒
        if state is not None:
            state.settled = True
        cards = self.db.list_cards(sid, run_id=run_id, wave=wave, limit=10_000)
        done = sum(1 for c in cards if str(c.get("status")) == "done")
        blocked = [c for c in cards if str(c.get("status")) in {"blocked", "interrupted"}]
        pending_review = sum(
            1
            for c in cards
            if str(c.get("status")) == "review" and not str(c.get("verifier_subagent_id") or "").strip()
        )
        lines = [
            f"Wave {wave} settled（run {run_id}）：done={done} blocked={len(blocked)} pending_review={pending_review}。",
            "下一步：调用 koven_advance(run_id=...) 推进（需要时启动 verifier / 完成 Run）。",
        ]
        for card in blocked:
            reason = str(card.get("blocked_reason") or card.get("summary") or "blocked")
            lines.append(f"BLOCKED[{card.get('role')}:{card.get('title')}]: {reason[:300]}")
        self._enqueue_wake(run, wave=wave, text="\n".join(lines), kind="wave_settled", payload={"done": done, "blocked": len(blocked)})
        self._emit("wave.settled", {"run_id": run_id, "wave": wave, "done": done, "blocked": len(blocked)})

    def advance(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """推进：review 卡按策略启动 verifier 或直接完成；无在途卡时收口 Run。"""

        data = dict(payload or {})
        run_id = str(data.get("run_id") or "")
        sid, run = self._require_run(run_id)
        policy = self.policy(run)
        cards = self.db.list_cards(sid, run_id=run_id, limit=10_000)
        launched_verifiers: list[dict[str, Any]] = []
        completed_now: list[str] = []
        for card in cards:
            if str(card.get("status")) != "review":
                continue
            if str(card.get("verifier_subagent_id") or "").strip():
                continue
            if policy.requires_verifier:
                launched_verifiers.append(self._launch_card(sid, run, card, worker_role="verifier"))
            else:
                updated = self.db.update_card(sid, str(card["id"]), status="done")
                completed_now.append(str(card["id"]))
                self._maybe_enqueue_merge(sid, run, updated or card, policy)

        cards = self.db.list_cards(sid, run_id=run_id, limit=10_000)
        leftovers = [c for c in cards if str(c.get("status")) not in {"done", "blocked", "interrupted"}]
        phase = str(run.get("phase") or "")
        if not leftovers and not self.active_workers(run_id) and not launched_verifiers:
            if phase not in {"completed", "paused"} and cards:
                # 收口：置 completed 后写 runs.summary_json（v8），只落库里已有的真实数据。
                run = self._close_out_run(sid, run_id, cards)
        elif phase in {"planning", "contract_locked"}:
            run = self.db.update_run(sid, run_id, phase="running") or run
        return {
            "ok": True,
            "run": run,
            "launched_verifiers": launched_verifiers,
            "launched": [],
            "completed_now": completed_now,
        }

    def card_update(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """人工/verifier 回写：打回计数 + 熔断 + 人工回复。"""

        data = dict(payload or {})
        run_id = str(data.get("run_id") or "")
        sid, run = self._require_run(run_id)
        card_id = str(data.get("card_id") or "")
        card = self.db.get_card(sid, card_id)
        if card is None:
            return {"ok": False, "error": f"card 不存在：{card_id}"}
        updates: dict[str, Any] = {}
        breaker = False
        if data.get("rejection_reason"):
            rejections = int(card.get("rejections") or 0) + 1
            limit = int(run.get("max_card_rejections") or self.config["max_card_rejections"])
            breaker, _msg = check_rejection_limit(rejections, limit)
            updates.update(
                {
                    "rejections": rejections,
                    "last_rejection_reason": str(data["rejection_reason"])[:2000],
                    "stage": "rejection",
                    "status": "blocked" if breaker else "contract",
                    "verifier_subagent_id": "",
                }
            )
            if breaker:
                updates["blocked_reason"] = f"打回熔断：{rejections}/{limit}"
        for key in ("status", "stage", "human_reply", "blocked_reason", "summary", "wave"):
            if key in data and data[key] is not None:
                updates[key] = data[key]
        updated = self.db.update_card(sid, card_id, **updates) if updates else card
        if data.get("rejection_reason"):
            # B-A4：人工/总控打回也留事件；缺 ``by`` 时按调用方默认 human。
            self.db.record_rejection(
                session_id=sid,
                run_id=run_id,
                card_id=card_id,
                reason=str(data["rejection_reason"])[:2000],
                author=str(data.get("by") or data.get("author") or "human"),
            )
        return {"ok": True, "card": updated, "circuit_breaker": breaker}

    # ------------------------------------------------------------- 成本/水位
    def record_usage(
        self,
        *,
        session_id: str,
        run_id: str,
        model: str = "",
        input_tokens: int = 0,
        output_tokens: int = 0,
        cost_usd: Optional[float] = None,
    ) -> dict[str, Any]:
        """记一笔 LLM 成本并检查熔断（超预算 → Run paused）。"""

        run = self.db.get_run(session_id, run_id)
        if run is None:
            raise ValueError(f"run 不存在：{run_id!r}")
        amount = float(cost_usd) if cost_usd is not None else estimate_tokens_cost_usd(
            model, int(input_tokens), int(output_tokens)
        )
        total = self.db.add_cost_entry(
            session_id=session_id,
            run_id=run_id,
            actor_role="architect",
            model=model,
            input_tokens=int(input_tokens),
            output_tokens=int(output_tokens),
            cost_usd=amount,
        )
        limit = float(run.get("max_run_cost_usd") or self.config["max_run_cost_usd"])
        breaker, message = check_cost_budget(total, limit)
        if breaker:
            self.db.update_run(session_id, run_id, phase="paused")
            self.post_message(
                session_id=session_id,
                run_id=run_id,
                author="system",
                kind="block",
                content=message,
                to_role="architect",
            )
            self._emit("run.cost_breaker", {"run_id": run_id, "total_cost_usd": total, "limit": limit})
            notifications_module.notify_run_failed(
                self.db,
                run,
                reason=message,
                error_code="BUDGET_EXCEEDED",
            )
        return {"total_cost_usd": total, "breaker": breaker, "message": message}

    def token_watermark(self, session_id: str, run_id: str = "") -> int:
        """会话 token 水位：``chat_turns`` 水位 + 该 Run 的 ``llm_requests`` 用量。

        ``runs`` 表没有 token 列且本步禁止新增迁移，因此水位以「可重算的读模型」
        暴露；成本列 ``estimated_cost_usd`` 仍然写回 ``runs``。
        """

        turns = self.db.list_turns(session_id, limit=10_000)
        turn_watermark = max((int(t.get("token_count") or 0) for t in turns), default=0)
        requests = self.db.list_llm_requests(session_id, limit=10_000)
        if run_id:
            requests = [r for r in requests if str(r.get("run_id") or "") == str(run_id)]
        billed = sum(int(r.get("prompt_tokens") or 0) + int(r.get("completion_tokens") or 0) for r in requests)
        return max(turn_watermark, billed)

    def run_accounting(self, session_id: str, run_id: str) -> dict[str, Any]:
        run = self.db.get_run(session_id, run_id) or {}
        requests = [
            r
            for r in self.db.list_llm_requests(session_id, limit=10_000)
            if str(r.get("run_id") or "") == str(run_id)
        ]
        return {
            "run_id": run_id,
            "estimated_cost_usd": float(run.get("estimated_cost_usd") or 0.0),
            "input_tokens": sum(int(r.get("prompt_tokens") or 0) for r in requests),
            "output_tokens": sum(int(r.get("completion_tokens") or 0) for r in requests),
            "requests": len(requests),
            "token_watermark": self.token_watermark(session_id, run_id),
        }

    # -------------------------------------------------------------- 唤醒队列
    def _enqueue_wake(
        self,
        run: Mapping[str, Any],
        *,
        wave: int,
        text: str,
        kind: str = "wave_settled",
        payload: Optional[Mapping[str, Any]] = None,
    ) -> WakeSignal:
        key = str(run.get("controller_session_key") or run.get("controller_session_id") or run.get("session_id") or "")
        signal = WakeSignal(
            session_key=key,
            run_id=str(run.get("id") or ""),
            text=str(text),
            kind=kind,
            wave=int(wave),
            payload=dict(payload or {}),
            created_at=self._now(),
        )
        self._wakes.append(signal)
        self._wake_event.set()
        if self._wake_sink is not None:
            try:
                self._wake_sink(signal)
            except Exception:  # noqa: BLE001
                pass
        self._emit("controller.wake", {"run_id": signal.run_id, "kind": kind, "wave": wave})
        return signal

    def pending_wakes(self, session_key: str = "") -> list[WakeSignal]:
        return [w for w in self._wakes if not session_key or w.session_key == session_key]

    def pop_wake(self, session_key: str = "") -> Optional[WakeSignal]:
        return self._take_wake(session_key)

    async def next_wake(self, session_key: str = "", *, timeout: Optional[float] = None) -> Optional[WakeSignal]:
        """取下一个唤醒信号；信号只在真正被取走时出队，**永不丢弃**。"""

        deadline = None if timeout is None else time.monotonic() + float(timeout)
        while True:
            signal = self._take_wake(session_key)
            if signal is not None:
                if not any(True for _ in self._wakes):
                    self._wake_event.clear()
                return signal
            remaining: Optional[float] = None
            if deadline is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
            self._wake_event.clear()
            try:
                await asyncio.wait_for(self._wake_event.wait(), remaining)
            except asyncio.TimeoutError:
                return None

    def _take_wake(self, session_key: str = "") -> Optional[WakeSignal]:
        for index, signal in enumerate(self._wakes):
            if not session_key or signal.session_key == session_key:
                del self._wakes[index]
                return signal
        return None

    # --------------------------------------------------------- Architect 守卫
    def child_ref(self, worker_id: str) -> Optional[_ChildRef]:
        return self._children.get(str(worker_id))

    def register_child_session(
        self,
        *,
        session_id: str,
        run_id: str,
        card_id: str,
        role: str,
        worker_id: str = "",
        worker_role: str = "developer",
        swarm_session_id: str = "",
    ) -> None:
        """把子成员会话登记进守卫表（真实运行时注入 child_session 后调用）。"""

        self._children[str(worker_id or session_id)] = _ChildRef(
            session_id=str(session_id),
            run_id=str(run_id),
            card_id=str(card_id),
            role=str(role),
            worker_role=str(worker_role),
            worker_id=str(worker_id or ""),
            swarm_session_id=str(swarm_session_id or self.session_of(run_id) or ""),
        )

    def _child_by_session(self, session_id: str) -> Optional[_ChildRef]:
        for ref in self._children.values():
            if ref.session_id == session_id:
                return ref
        return None

    def controller_runs(self, session_id: str) -> list[dict[str, Any]]:
        """以「SwarmSession id / controller_session_key / controller_session_id」定位活跃 Run。"""

        key = str(session_id or "").strip()
        if not key:
            return []
        if self.db.get_session(key) is not None:
            return [r for r in self.db.list_runs(key, limit=50) if str(r.get("phase")) in {"planning", "contract_locked", "running", "verifying"}]
        run = self.db.find_active_run_by_controller(key)
        return [run] if run else []

    def pre_tool_call(self, *, session_id: str, tool_name: str, args: Optional[Mapping[str, Any]] = None) -> Optional[dict[str, Any]]:
        """工具前置守卫（子成员/architect/无关会话三分支；返回 None = 放行）。"""

        name = str(tool_name or "")
        arguments = dict(args or {})
        child = self._child_by_session(session_id)
        if child is not None:
            if name in COORDINATOR_TOOLS:
                return {
                    "action": "block",
                    "reason": f"{name} 仅总控可用；子成员请用 koven_post_message / koven_status",
                    "code": "WORKER_COORDINATOR_TOOL",
                }
            if name in {"terminal", "run_command"} and self.config.get("block_destructive_commands", True):
                command = str(arguments.get("command") or "")
                destructive, why = is_destructive_command(command)
                if destructive:
                    db_sid = str(child.swarm_session_id or self.session_of(child.run_id) or "")
                    if db_sid:
                        self.db.update_card(
                            db_sid,
                            child.card_id,
                            status="blocked",
                            blocked_reason=f"危险命令被拦截：{command}（{why}）",
                        )
                    return {
                        "action": "block",
                        "reason": f"危险命令被拦截：{why}",
                        "code": "DESTRUCTIVE_COMMAND",
                        # 审批来源：配置 allow 时根本走不到这里；ask 在无人值守
                        # 编排路径已降级为 deny，必须让事件能看出降级而非普通拒绝。
                        "approvals": str(
                            self.config.get("destructive_approvals") or "deny"
                        ),
                    }
            return None

        runs = self.controller_runs(session_id)
        if not runs:
            return None  # 无关/普通会话不受 koven 守卫约束
        run = runs[0]
        if name in WRITE_TOOLS or name in EXEC_TOOLS:
            return {
                "action": "block",
                "reason": f"Architect 只读：禁止直接 {name}；请派发子成员执行",
                "code": "ARCHITECT_READONLY",
            }
        if name in {"read_file", "search_code", "list_dir", "git_inspect"}:
            seen = self._architect_reads.setdefault(str(run["id"]), [])
            if len(seen) >= ARCHITECT_READ_CAP:
                return {
                    "action": "block",
                    "reason": f"Architect 直读上限 {ARCHITECT_READ_CAP} 次已用完；请派发 researcher",
                    "code": "ARCHITECT_READ_CAP",
                }
            seen.append(str(arguments.get("path") or arguments.get("query") or name))
        return None

    def pre_llm_call(self, *, session_id: str, user_message: str = "") -> Optional[dict[str, str]]:
        """给仍活跃的总控会话注入 Architect 上下文（子成员/无关/已完成会话不注入）。"""

        if self._child_by_session(session_id) is not None:
            return None
        runs = self.controller_runs(session_id)
        if not runs:
            return None
        run = runs[0]
        cards = self.db.list_cards(str(run["session_id"]), run_id=str(run["id"]), limit=10_000)
        counts = compute_counts(cards)
        context = (
            f"## Koven Architect Active\n"
            f"- run_id: {run['id']}（mode={run.get('mode')}, phase={run.get('phase')}）\n"
            f"- cards: total={counts['total']} done={counts['done']} blocked={counts['blocked']} "
            f"review={counts['review']}\n"
            f"- 下一步：koven_dispatch_wave / koven_advance / koven_card_update"
        )
        return {"context": context}

    # -------------------------------------------------------------- 协作板
    def post_message(
        self,
        *,
        session_id: str = "",
        run_id: str = "",
        author: str = "",
        kind: str = "progress",
        content: str = "",
        to_role: str = "",
        card_id: str = "",
        thread_id: str = "",
        evidence_refs: Optional[Iterable[str]] = None,
        meta: Optional[Mapping[str, Any]] = None,
    ) -> dict[str, Any]:
        """发协作板消息：推断 from_role / run_id / card_id，并对连续重复做去重。"""

        run = self._run(run_id) if run_id else None
        sid = str(session_id or (run or {}).get("session_id") or "")
        if not sid:
            raise ValueError("post_message 需要 session_id 或 run_id")
        body = str(content or "").strip()
        if not body:
            return {"ok": False, "error": "content 不能为空"}
        child = self._child_by_session(sid)
        role = "architect"
        if child is not None:
            role = child.role
            run_id = run_id or child.run_id
            card_id = card_id or child.card_id
            run = run or self._run(run_id)
            # 子成员用 child session 发言，但落库必须用 SwarmSession 主键（FK）。
            sid = str(child.swarm_session_id or (run or {}).get("session_id") or sid)
        elif run is not None:
            role = "architect"
        elif author:
            role = str(author)
        if str(author or "").strip():
            role = str(author).strip()
        target = str(to_role or "").strip()
        if target and target != "all" and not body.startswith(f"@{target}"):
            body = f"@{target} {body}"

        thread = str(thread_id or card_id or "session")
        # 去重：同 thread 最后一条 author/kind/body 完全相同 → 复用 seq（不写重复行）。
        messages = [
            m
            for m in self.db.list_messages(sid, limit=500)
            if str(m.get("thread_id") or "") == thread
        ]
        if messages:
            last = messages[-1]
            if (
                str(last.get("author") or "") == role
                and str(last.get("kind") or "") == str(kind)
                and str(last.get("body") or "").strip() == body
            ):
                return {"ok": True, "message": last, "from_role": role, "to_role": target, "deduplicated": True, "delivery": self._delivery_of(run)}

        message = self.db.post_message(
            session_id=sid,
            author=role,
            kind=str(kind),
            body=body,
            run_id=str((run or {}).get("id") or run_id or ""),
            card_id=str(card_id or ""),
            thread_id=thread,
            to_roles=[target] if target and target != "all" else [],
            evidence_refs=[str(item) for item in (evidence_refs or []) if str(item).strip()] or None,
            meta=dict(meta) if meta else None,
        )
        delivery = self._delivery_of(run)
        if run is not None and delivery == "woke_controller":
            self._enqueue_wake(run, wave=int(run.get("current_wave") or 0), text=body, kind="message", payload={"seq": message.get("seq")})
        return {"ok": True, "message": message, "from_role": role, "to_role": target, "deduplicated": False, "delivery": delivery}

    def _delivery_of(self, run: Optional[Mapping[str, Any]]) -> str:
        if run is None:
            return "saved"
        key = str(run.get("controller_session_key") or run.get("controller_session_id") or "").strip()
        return "woke_controller" if key else "saved"

    def post_card_comment(self, run_id: str, card_id: str, content: str, *, author: str = "user") -> dict[str, Any]:
        sid, run = self._require_run(run_id)
        card = self.db.get_card(sid, card_id)
        if card is None:
            return {"ok": False, "error": f"card 不存在：{card_id}"}
        result = self.post_message(
            session_id=sid,
            run_id=run_id,
            card_id=card_id,
            author=author,
            kind="note",
            content=content,
            to_role=str(card.get("role") or ""),
        )
        child_session = str(card.get("child_session_id") or "")
        delivery = "live_card_and_controller" if child_session else "woke_controller"
        return {
            "ok": True,
            "card_id": card_id,
            "child_session_id": child_session,
            "delivery": delivery,
            "message": result["message"],
        }

    # ------------------------------------------------------------- 查询视图
    def health_payload(self) -> dict[str, Any]:
        return {
            "ok": True,
            "plugin": "koven",
            "version": "1.0.0",
            "capabilities": [
                "batch_delete",
                "messages_post",
                "card_comments",
                "architect_guard",
                "worker_collab",
                "right_pane_swarm",
            ],
        }

    def runs_view(self, *, session_key: str = "", session_id: str = "") -> list[dict[str, Any]]:
        key = str(session_key or "").strip()
        sid = str(session_id or "").strip()
        runs = self.db.list_all_runs()
        if key:
            runs = [
                r
                for r in runs
                if str(r.get("controller_session_key") or "") == key
                or str(r.get("controller_session_id") or "") == key
                or str(r.get("session_id") or "") == key
            ]
        if sid:
            runs = [
                r
                for r in runs
                if str(r.get("controller_session_id") or "") == sid or str(r.get("session_id") or "") == sid
            ]
        out: list[dict[str, Any]] = []
        for run in runs:
            cards = self.db.list_cards(str(run["session_id"]), run_id=str(run["id"]), limit=10_000)
            out.append(enrich_run(run, cards, self.active_workers(str(run["id"])) > 0))
        return out

    def run_detail(self, run_id: str) -> Optional[dict[str, Any]]:
        run = self._run(run_id)
        if run is None:
            return None
        cards = self.db.list_cards(str(run["session_id"]), run_id=run_id, limit=10_000)
        detail = enrich_run(run, cards, self.active_workers(run_id) > 0)
        detail["cards"] = cards
        return detail

    def status_text(self, run_id: str = "") -> str:
        runs = [self._run(run_id)] if run_id else self.db.list_all_runs(limit=5)
        lines: list[str] = []
        for run in runs:
            if not run:
                continue
            cards = self.db.list_cards(str(run["session_id"]), run_id=str(run["id"]), limit=10_000)
            counts = compute_counts(cards)
            lines.append(
                f"{run['id']} mode={run.get('mode')} phase={run.get('phase')} "
                f"cards={counts['total']} done={counts['done']} blocked={counts['blocked']}"
            )
        return "\n".join(lines) or "（无 Run）"

    def delete_run(self, run_id: str) -> dict[str, Any]:
        sid = self.session_of(run_id)
        deleted = self.db.delete_run(sid, run_id) if sid else False
        return {"ok": bool(deleted), "deleted": run_id if deleted else ""}

    def delete_card(self, run_id: str, card_id: str) -> dict[str, Any]:
        sid = self.session_of(run_id)
        deleted = self.db.delete_card(sid, card_id) if sid else False
        return {"ok": bool(deleted), "deleted": card_id if deleted else ""}

    def batch_delete_runs(self, run_ids: Iterable[str]) -> dict[str, Any]:
        deleted: list[str] = []
        not_found: list[str] = []
        for run_id in run_ids:
            result = self.delete_run(str(run_id))
            (deleted if result["ok"] else not_found).append(str(run_id))
        return {"ok": True, "deleted": deleted, "not_found": not_found, "count": len(deleted)}

    def retry_merge_item(self, merge_id: int) -> dict[str, Any]:
        item = self.db.get_merge_item(int(merge_id))
        if item is None:
            return {"ok": False, "error": f"merge 不存在：{merge_id}"}
        if str(item.get("status")) not in {"conflict", "failed"}:
            return {"ok": False, "error": f"只有 conflict/failed 可重试，当前 {item.get('status')}"}
        updated = self.db.update_merge_item(
            int(merge_id), status="queued", retry_count=int(item.get("retry_count") or 0) + 1
        )
        return {"ok": True, "merge": updated}

    def _resolve_reasoning_effort(self, role: str) -> tuple[str | None, str]:
        """``reasoning_effort`` 优先级：**角色档案 > config.yaml > 不传**。

        返回 ``(effort, source)``；``source`` 只用于事件/日志，让「这次到底按哪
        一层取值」可见。两侧都取不到时返回 ``(None, "unset")``——不补 medium。
        """

        try:
            profile_value = profile_reasoning_effort(role, self.paths)
        except Exception:  # noqa: BLE001 - 档案读取异常不得阻断派发
            profile_value = None
        config_value: str | None = None
        if self.paths is not None:
            try:
                config_value = model_reasoning_effort(self.paths)
            except Exception:  # noqa: BLE001 - 配置读取异常按「未配置」处理
                config_value = None
        return resolve_reasoning_effort(profile_value, config_value)

    def resolve_role_route(self, role: str) -> tuple[Optional[str], Optional[str]]:
        """按配置给角色解析 (provider, model)；未配则回退全局默认。"""

        key = str(role or "").strip()
        for candidate in (key, f"koven_{key}"):
            route = self.role_routing.get(candidate)
            if route:
                provider = str(route.get("provider") or "").strip() or None
                model = str(route.get("model") or "").strip() or None
                if provider or model:
                    return provider, model
        fallback_provider = str(self.config.get("default_provider") or "").strip() or None
        fallback_model = str(self.config.get("default_model") or "").strip() or None
        if not fallback_provider and not fallback_model:
            return None, None
        return fallback_provider, fallback_model


class _FailedResult:
    """内部兜底结果（与 ``WorkerResult`` 同字段，避免 core import runtime）。"""

    __slots__ = ("status", "turns", "tokens", "error_code", "output")

    def __init__(self, *, error_code: str = "", output: str = "") -> None:
        self.status = "failed"
        self.turns = 0
        self.tokens = 0
        self.error_code = error_code
        self.output = output


def _verdict_of(output: str) -> str:
    text = _ANSI_RE.sub("", str(output or "")).upper()
    reject = text.find("REJECT")
    approve = text.find("APPROVE")
    if reject == -1 and approve == -1:
        return "APPROVE"
    if reject == -1:
        return "APPROVE"
    if approve == -1:
        return "REJECT"
    return "REJECT" if reject < approve else "APPROVE"


def _strip_verdict(output: str) -> str:
    text = _ANSI_RE.sub("", str(output or "")).strip()
    for marker in ("VERDICT: REJECT:", "VERDICT: REJECT", "REJECT:"):
        index = text.upper().find(marker)
        if index != -1:
            return text[index + len(marker) :].strip() or text
    return text


def compute_counts(cards: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    counts = {"total": 0, "done": 0, "blocked": 0, "review": 0, "developing": 0}
    for card in cards:
        status = str(card.get("status") or "")
        counts["total"] += 1
        if status in {"blocked", "interrupted"}:
            counts["blocked"] += 1
        elif status == "review":
            counts["review"] += 1
        elif status == "developing":
            counts["developing"] += 1
        elif status == "done":
            counts["done"] += 1
    return counts


def enrich_run(run: Mapping[str, Any], cards: Iterable[Mapping[str, Any]], orchestrator_active: bool) -> dict[str, Any]:
    """给 Run 附加真实 ``card_counts`` / ``is_live`` / ``status_state``（不伪造活跃度）。"""

    card_list = list(cards)
    counts = compute_counts(card_list)
    active_workers = counts["developing"]
    pending_review = sum(
        1 for c in card_list if str(c.get("status")) == "review" and not str(c.get("verifier_subagent_id") or "").strip()
    )
    phase = str(run.get("phase") or "planning")
    is_live = phase in {"running", "verifying"} and (active_workers > 0 or orchestrator_active)
    if phase == "completed":
        status_state = "completed"
    elif phase == "paused":
        status_state = "paused"
    elif is_live:
        status_state = "live"
    elif phase in {"planning", "contract_locked"} or counts["total"] == 0:
        status_state = "planning"
    else:
        status_state = "idle"
    return {
        **dict(run),
        "card_counts": counts,
        "active_workers": active_workers,
        "pending_review": pending_review,
        "is_live": is_live,
        "status_state": status_state,
    }
