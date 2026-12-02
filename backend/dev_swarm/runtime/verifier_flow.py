"""05 P3-09：Verifier 白纸独立验收流（Clean-Slate Adversarial Verification）。

设计要点（``docs/design/02`` §4.4-3、``07`` 角色目录）：

- **上下文刻意隔离**：Verifier 的 system prompt 只由「目标 + 锁定契约 + ownership
  + DoD 命令 + 开发者提交的证据编号 + 工作区真实变更集」拼装。**绝不**传入开发者
  的 ``card.summary``、看板对话、``chat_turns`` 或任何自我辩解文本——本模块的
  :meth:`VerifierFlow.build_prompt` 是唯一入口，结构上就拿不到这些字段。
- **独立只读会话**：每次验收新建一条 ``workspace_mode='readonly_head'`` 的
  SwarmSession（``parent_session_id`` 指向原会话），工具面用 ``ToolSandbox`` +
  verifier 档案的 ``write_file/edit_file/delete_file = False`` 硬裁切，写工具在
  schema 里就不存在（调用 → ``TOOL_FORBIDDEN``）。
- **自己重跑 DoD**：逐条在卡片 worktree 里用 ``run_command`` 实测，每条结果经
  ``evidence_sink`` 落 ``evidence_records(actor_role='verifier')``，得到**本次验收
  新产生**的 ``ev-*``。报告只承认这些自产证据；引用开发者的 ev 直接判无效
  （:data:`VERIFIER_CITED_DEV_EVIDENCE`，由 :func:`validate_verifier_citations`
  与 orchestrator 结算共同执行）。
- **只读、失败即驳回**：任一条 DoD 非 0、没有任何自产证据、越界修改 ownership 外
  文件、或 fixture 没配 DoD，都判 ``REJECT`` 并把失败项写进报告；orchestrator 收
  到 ``ok=False`` 后把卡打回 ``develop`` 并发 ``review_result`` 给开发者。

本模块属于 ``runtime`` 层（可 import ``core``/``roles``/``tools``），不反向被
``core`` import：``DevSwarmOrchestrator`` 通过构造函数注入本类实例。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence

from dev_swarm.core.evidence_gate import (
    EvidenceGate,
    _glob_match,
    _posix,
    extract_evidence_ids,
)
from dev_swarm.roles.profiles import WRITE_TOOL_NAMES, default_profile
from dev_swarm.runtime.interfaces import ToolInvocation
from dev_swarm.runtime.tool_sandbox import ToolSandbox
from dev_swarm.tools import builtin_tools
from dev_swarm.tools.base import ComposedExecutor

__all__ = [
    "DodRun",
    "VERIFIER_CITED_DEV_EVIDENCE",
    "VERIFIER_EVIDENCE_MISSING",
    "VERIFIER_NO_DOD",
    "VERIFIER_OWNERSHIP_VIOLATION",
    "VerifierFlow",
    "VerifierReport",
    "validate_verifier_citations",
]

VERIFIER_CITED_DEV_EVIDENCE = "VERIFIER_CITED_DEV_EVIDENCE"
VERIFIER_EVIDENCE_MISSING = "VERIFIER_EVIDENCE_MISSING"
VERIFIER_OWNERSHIP_VIOLATION = "VERIFIER_OWNERSHIP_VIOLATION"
VERIFIER_NO_DOD = "VERIFIER_NO_DOD"

#: run_command 超时上限（与 builtin_tools 的上限一致；超出会被工具层拒绝）。
_MAX_COMMAND_TIMEOUT = 600

#: white-paper prompt 里契约正文的字符预算（防止 48k 技能预算被契约挤爆）。
_CONTRACT_BUDGET = 12_000

#: 只读验收要关掉的文件写工具（``run_command`` 必须保留：Verifier 要亲自重跑 DoD）。
_READONLY_DISABLED_TOOLS = tuple(
    name
    for name in WRITE_TOOL_NAMES
    if name not in {"run_command", "run_shell", "shell", "exec", "execute", "subprocess"}
)


# ---------------------------------------------------------------------------
# 报告结构
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DodRun:
    """一条 DoD 命令的真实执行结果（``evidence_id`` 是本次验收自产的 ev）。"""

    command: str
    exit_code: int
    evidence_id: str
    cwd: str = ""
    duration_ms: int = 0
    timed_out: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "command": self.command,
            "exit_code": self.exit_code,
            "evidence_id": self.evidence_id,
            "cwd": self.cwd,
            "duration_ms": self.duration_ms,
            "timed_out": self.timed_out,
        }


@dataclass(frozen=True)
class VerifierReport:
    ok: bool
    card_id: str
    session_id: str
    readonly_session_id: str
    attempt: int
    verdict: str  # "APPROVE" | "REJECT"
    evidence_ids: tuple[str, ...] = ()
    dod_runs: tuple[DodRun, ...] = ()
    failures: tuple[str, ...] = ()
    prompt: str = ""
    changed_files: tuple[str, ...] = ()
    started_at: float = 0.0
    duration_ms: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "card_id": self.card_id,
            "session_id": self.session_id,
            "readonly_session_id": self.readonly_session_id,
            "attempt": self.attempt,
            "verdict": self.verdict,
            "evidence_ids": list(self.evidence_ids),
            "dod_runs": [run.to_dict() for run in self.dod_runs],
            "failures": list(self.failures),
            "changed_files": list(self.changed_files),
            "duration_ms": self.duration_ms,
        }

    def summary(self, limit: int = 1200) -> str:
        head = f"VERDICT: {self.verdict}"
        if self.evidence_ids:
            head += " 自产证据：" + "、".join(self.evidence_ids)
        if self.ok:
            return head[:limit]
        lines = [head]
        for failure in self.failures:
            lines.append(f"- {failure}")
        return "\n".join(lines)[:limit]


# ---------------------------------------------------------------------------
# 引用核验
# ---------------------------------------------------------------------------


def validate_verifier_citations(
    text: Any,
    *,
    developer_evidence_ids: Sequence[str],
    verifier_evidence_ids: Sequence[str] = (),
) -> tuple[str, ...]:
    """返回「Verifier 引用了开发者证据」的非法编号（空 = 合法）。

    规则：Verifier 的结论只能引用本次验收**自己新产生**的 ``ev-*``。开发者提交过
    的编号即使真实存在也不算数；只有同时也在 ``verifier_evidence_ids`` 里（例如
    同一条命令被 verifier 重跑）才放行。
    """

    cited = set(extract_evidence_ids(text))
    own = {str(item).strip() for item in verifier_evidence_ids if str(item).strip()}
    dev = {str(item).strip() for item in developer_evidence_ids if str(item).strip()}
    illegal = sorted((cited & dev) - own)
    return tuple(illegal)


# ---------------------------------------------------------------------------
# 白纸验收流
# ---------------------------------------------------------------------------


class VerifierFlow:
    """为卡片跑一遍白纸验收；``run()`` 是同步门面（可在编排线程/线程池调用）。"""

    def __init__(
        self,
        db: Any,
        *,
        executor: Any = None,
        gate: Optional[EvidenceGate] = None,
        sandbox_factory: Optional[Callable[..., ToolSandbox]] = None,
        git_runner: Optional[Callable[[Sequence[str], str], Any]] = None,
        timeout_sec: int = 300,
        clock: Optional[Callable[[], float]] = None,
    ) -> None:
        self._db = db
        self._executor = executor
        self._gate = gate or EvidenceGate(db, git_runner=git_runner)
        self._sandbox_factory = sandbox_factory
        self._git_runner = git_runner
        self._timeout_sec = max(1, min(int(timeout_sec), _MAX_COMMAND_TIMEOUT))
        self._clock = clock or time.time

    # ------------------------------------------------------------ 对外门面
    def run(self, card_id: str, *, session_id: str = "") -> VerifierReport:
        """同步执行白纸验收（内部用独立事件循环跑 ``ToolSandbox``）。"""

        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(self.run_async(card_id, session_id=session_id))
        # 已在事件循环里：扔到独立线程 + 独立 loop，绝不复用/嵌套当前 loop。
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(asyncio.run, self.run_async(card_id, session_id=session_id)).result()

    async def run_async(self, card_id: str, *, session_id: str = "") -> VerifierReport:
        started = float(self._clock())
        card = self._card(card_id, session_id=session_id)
        if card is None:
            return VerifierReport(
                ok=False,
                card_id=str(card_id),
                session_id=str(session_id),
                readonly_session_id="",
                attempt=0,
                verdict="REJECT",
                failures=(f"CARD_NOT_FOUND: 卡片 {card_id} 不存在",),
                started_at=started,
            )
        sid = str(card.get("session_id") or session_id)
        run = self._db.get_run(sid, str(card.get("run_id") or "")) or {}
        attempt = max(1, int(card.get("attempt") or 1))
        claim = self._gate.collect_claim(card_id, session_id=sid)
        worktree = str(card.get("worktree_path") or run.get("repo_path") or "")
        dod_commands = list(getattr(claim, "dod_commands", ()) or [])

        readonly_session = self.create_readonly_session(card, run)
        changed_files = self._git_changed_files(worktree)
        prompt = self.build_prompt(
            card=card,
            run=run,
            readonly_session_id=str(readonly_session.get("id") or ""),
            developer_evidence_ids=list(getattr(claim, "evidence_ids", ()) or []),
            dod_commands=dod_commands,
            changed_files=changed_files,
            worktree=worktree,
        )

        failures: list[str] = []
        dod_runs: list[DodRun] = []

        if not dod_commands:
            failures.append(f"{VERIFIER_NO_DOD}: 该 Run 未配置 dod_commands，Verifier 无法独立实测验收")

        sandbox = self.readonly_sandbox(card=card, run=run, worktree=worktree)
        for command in dod_commands:
            result = await sandbox.execute(
                ToolInvocation(
                    tool_name="run_command",
                    arguments={"command": command, "timeout_sec": self._timeout_sec},
                ),
                worker_id=f"verifier:{card_id}",
                working_directory=worktree,
            )
            meta = dict(getattr(result, "meta", {}) or {})
            exit_code = meta.get("exit_code")
            exit_value = int(exit_code) if exit_code is not None else (0 if result.ok else 1)
            evidence_id = str(meta.get("evidence_id") or "")
            run_result = DodRun(
                command=command,
                exit_code=exit_value,
                evidence_id=evidence_id,
                cwd=str(meta.get("cwd") or worktree),
                duration_ms=int(meta.get("duration_ms") or 0),
                timed_out=bool(meta.get("timed_out")),
            )
            dod_runs.append(run_result)
            if not evidence_id:
                failures.append(
                    f"{VERIFIER_EVIDENCE_MISSING}: `{command}` 未落 evidence_records"
                    f"（{result.error_code or 'EVIDENCE_SINK_MISSING'}）"
                )
            if run_result.timed_out:
                failures.append(f"COMMAND_TIMEOUT: `{command}` 超时未完成")
            elif exit_value != 0:
                tail = str(result.content or "")[:400]
                failures.append(f"COMMAND_FAILED: `{command}` exit_code={exit_value}\n{tail}")

        for rel in self._ownership_violations(changed_files, card):
            failures.append(f"{VERIFIER_OWNERSHIP_VIOLATION}: {rel} 不在 ownership 内")

        evidence_ids = tuple(dict.fromkeys(run.evidence_id for run in dod_runs if run.evidence_id))
        if dod_commands and not evidence_ids:
            failures.append(f"{VERIFIER_EVIDENCE_MISSING}: 本次验收没有产生任何自产 ev-*")

        ok = not failures and bool(evidence_ids)
        report = VerifierReport(
            ok=ok,
            card_id=str(card["id"]),
            session_id=sid,
            readonly_session_id=str(readonly_session.get("id") or ""),
            attempt=attempt,
            verdict="APPROVE" if ok else "REJECT",
            evidence_ids=evidence_ids,
            dod_runs=tuple(dod_runs),
            failures=tuple(failures),
            prompt=prompt,
            changed_files=tuple(changed_files),
            started_at=started,
            duration_ms=int((float(self._clock()) - started) * 1000),
        )
        self._mark_readonly_session(readonly_session, report)
        return report

    # ------------------------------------------------------------ 白纸上下文
    def build_prompt(
        self,
        *,
        card: Mapping[str, Any],
        run: Mapping[str, Any],
        readonly_session_id: str,
        developer_evidence_ids: Sequence[str],
        dod_commands: Sequence[str],
        changed_files: Sequence[str],
        worktree: str,
    ) -> str:
        """只拼「契约事实」的白纸 system prompt（结构上不含开发者历史）。"""

        contract = str(run.get("contract_md") or "")
        if len(contract) > _CONTRACT_BUDGET:
            contract = contract[:_CONTRACT_BUDGET] + "\n…[契约已截断]"
        ownership = [str(item) for item in (card.get("ownership") or []) if str(item).strip()]
        lines = [
            "你是 verifier，本次任务是对一张开发卡片做**白纸独立验收**。",
            "你看不到开发者的对话、思考过程或自我总结；只能依据下面的契约事实与你自己",
            "刚跑出来的工具证据下结论。任何「开发者说通过了」都不构成证据。",
            "",
            f"[卡片] {card.get('id')} · role={card.get('role')} · attempt={card.get('attempt')}",
            f"[验收目标] {card.get('goal') or card.get('title') or ''}",
            f"[工作区] {worktree}",
            f"[只读会话] {readonly_session_id}（readonly_head，写工具被硬裁切）",
            "",
            "[锁定契约]",
            contract or "（本 Run 未提供 contract_md）",
            "",
            "[ownership 白名单]",
            "\n".join(f"- {item}" for item in ownership) or "（未声明，跳过越界检查）",
            "",
            "[DoD 命令（必须逐条亲自重跑）]",
            "\n".join(f"- {command}" for command in dod_commands) or "（未配置 DoD，按失败处理）",
            "",
            "[开发者提交的证据编号（仅供对照，引用它们一律无效）]",
            ", ".join(developer_evidence_ids) or "（无）",
            "",
            "[工作区真实变更集]",
            "\n".join(f"- {path}" for path in changed_files) or "（git status 为空或非 Git 工作区）",
            "",
            "验收规则：",
            "1. 亲手在 worktree 里重跑每一条 DoD，结论只能引用本次新产生的 ev-*。",
            "2. 核对变更文件是否都在 ownership 内，越界即 REJECT。",
            "3. 最终只输出 `VERDICT: APPROVE` 或 `VERDICT: REJECT: <具体证据>`。",
        ]
        return "\n".join(lines)

    # ------------------------------------------------------------ 只读会话/沙箱
    def create_readonly_session(
        self, card: Mapping[str, Any], run: Mapping[str, Any]
    ) -> dict[str, Any]:
        """为验收新建独立 ``readonly_head`` 会话（父会话 = 开发所在 SwarmSession）。"""

        sid = str(card.get("session_id") or "")
        session = self._db.get_session(sid) or {}
        return self._db.create_session(
            project_id=str(session.get("project_id") or ""),
            title=f"verifier:{card.get('id')}",
            workspace_mode="readonly_head",
            worktree_path=str(card.get("worktree_path") or run.get("repo_path") or ""),
            session_branch="",
            base_branch=str(run.get("base_branch") or session.get("base_branch") or "main"),
            base_commit_sha=str(card.get("base_commit_sha") or run.get("base_commit_sha") or ""),
            parent_session_id=sid,
        )

    def readonly_sandbox(
        self,
        *,
        card: Mapping[str, Any],
        run: Mapping[str, Any],
        worktree: str,
    ) -> ToolSandbox:
        """构造 verifier 只读沙箱；写工具被 ``tool_overrides`` 物理裁切。"""

        profile = default_profile("verifier")
        overrides = dict(getattr(profile, "tool_overrides", {}) or {})
        for name in _READONLY_DISABLED_TOOLS:
            overrides[name] = False
        profile.tool_overrides = overrides

        executor = self._executor
        if executor is None:
            executor = ComposedExecutor([builtin_tools])
        factory = self._sandbox_factory
        kwargs = dict(
            workspace_root=worktree,
            role_profile=profile,
            ownership=(),
            session_id=str(card.get("session_id") or ""),
            workspace_key="verifier",
            run_id=str(card.get("run_id") or ""),
            card_id=str(card["id"]),
            subagent_id=f"verifier:{card['id']}",
            evidence_sink=self._evidence_sink(card, run),
        )
        if factory is not None:
            return factory(executor, self._db, **kwargs)
        return ToolSandbox(executor, self._db, **kwargs)

    def _evidence_sink(
        self, card: Mapping[str, Any], run: Mapping[str, Any]
    ) -> Callable[[Mapping[str, Any]], dict[str, Any]]:
        """把 verifier 的 run_command 结果落成 ``evidence_records``（自产证据）。"""

        sid = str(card.get("session_id") or "")
        run_id = str(card.get("run_id") or run.get("id") or "")
        card_id = str(card["id"])
        attempt = max(1, int(card.get("attempt") or 1))

        def sink(payload: Mapping[str, Any]) -> dict[str, Any]:
            data = dict(payload or {})
            output = f"{data.get('stdout_tail') or ''}\n{data.get('stderr_tail') or ''}".strip()
            return self._db.add_evidence(
                session_id=sid,
                run_id=run_id,
                card_id=card_id,
                actor_role="verifier",
                kind=str(data.get("kind") or "command"),
                command=str(data.get("command") or ""),
                cwd=str(data.get("cwd") or ""),
                exit_code=int(data.get("exit_code")) if data.get("exit_code") is not None else None,
                output_excerpt=output[-4000:],
                output_sha256=hashlib.sha256(
                    json.dumps(data, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
                ).hexdigest(),
                files_touched=[],
                attempt=attempt,
            )

        return sink

    def _mark_readonly_session(
        self, session: Mapping[str, Any], report: VerifierReport
    ) -> None:
        """把验收结论挂到只读会话标题后缀，便于 UI 追踪（不改报告内容）。"""

        sid = str(session.get("id") or "")
        if not sid:
            return
        try:
            title = f"verifier:{report.card_id} [{report.verdict}]"
            self._db.update_session(sid, title=title[:200])
        except Exception:  # noqa: BLE001 - 标题回写失败不影响验收
            return

    # ------------------------------------------------------------ 内部
    def _card(self, card_id: str, *, session_id: str = "") -> Optional[dict[str, Any]]:
        if session_id:
            return self._db.get_card(session_id, card_id)
        return None

    def _git_changed_files(self, worktree: str) -> list[str]:
        if not str(worktree or "").strip():
            return []
        root = Path(worktree)
        if not root.is_dir():
            return []
        runner = self._git_runner or self._default_git
        try:
            probe = runner(["rev-parse", "--is-inside-work-tree"], str(root))
        except Exception:  # noqa: BLE001
            return []
        if getattr(probe, "returncode", 1) != 0:
            return []
        try:
            status = runner(["status", "--porcelain=v1", "-uall"], str(root))
        except Exception:  # noqa: BLE001
            return []
        if getattr(status, "returncode", 1) != 0:
            return []
        return _parse_status_paths(getattr(status, "stdout", "") or "")

    def _ownership_violations(
        self, changed_files: Sequence[str], card: Mapping[str, Any]
    ) -> list[str]:
        ownership = [str(item) for item in (card.get("ownership") or []) if str(item).strip()]
        if not ownership:
            return []  # 没有白名单就没有「越界」判据，交给 DoD 测实测结果
        out: list[str] = []
        for path in changed_files:
            target = _posix(path).strip("/")
            if not any(_glob_match(target, glob) for glob in ownership):
                out.append(target)
        return out

    @staticmethod
    def _default_git(args: Sequence[str], cwd: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
        )


def _parse_status_paths(stdout: str) -> list[str]:
    out: list[str] = []
    for line in str(stdout or "").splitlines():
        text = line.rstrip()
        if len(text) < 4:
            continue
        payload = text[3:].strip()
        if not payload:
            continue
        if " -> " in payload:
            left, right = payload.split(" -> ", 1)
            out.extend([left.strip().strip('"'), right.strip().strip('"')])
        else:
            out.append(payload.strip('"'))
    return [item for item in (_posix(p) for p in out) if item]
