"""B-D8b：CLI 作卡片执行器（worker 兜底）。

定位（``docs/BACKLOG.md`` B-D8b / B-D9）：

- **只借「会写代码的 CLI」**：把卡片目标、契约、ownership 与 DoD 命令拼成一段
  prompt，交给本机已安装/已登录的 CLI，在卡片工作区里执行。工作区解析顺序：
  ``card.worktree_path`` → 会话隔离 worktree → ``run.repo_path``；都没有时才用
  :class:`~dev_swarm.core.worktree.WorktreeManager` 新建**卡片专属** worktree
  （新建结果回写 ``cards.worktree_path``，供 Verifier/合并队列继续使用）；
- **验收权在 Koven**：CLI 退出后由本模块逐条重跑 DoD 命令、落
  ``evidence_records(actor_role='cli_worker', kind='command')``，再用
  :class:`~dev_swarm.core.evidence_gate.EvidenceGate` 判定。CLI 的 stdout（包括
  「ALL TESTS PASSED」「VERDICT: APPROVE」「ev-xxxx」）**不参与判定**，只留作诊断；
- **失败必须说清原因**：CLI 未安装 / worktree 建不出来 / worktree 不可写 /
  CLI 非零退出 / 超时 / DoD 未配置 / DoD 失败 / 证据门禁违规，各自有独立错误码；
- **超时杀进程树**：复用 :func:`dev_swarm.providers.cli_agent.kill_process_tree`
  （Windows ``taskkill /T /F``，POSIX ``killpg``），不留孤儿进程继续烧配额。

分层：``runtime``（第 3 层），可 import ``core`` / ``providers`` / ``storage``，
不被 ``core`` 反向 import；编排层通过构造函数注入本类实例。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence

from dev_swarm.core.evidence_gate import EvidenceGate, GateReport
from dev_swarm.core.worktree import WorktreeError, WorktreeManager
from dev_swarm.providers.cli_agent import (
    CliAgent,
    CliSpec,
    CliTurnResult,
    find_spec,
    kill_process_tree,
    resolve_executable,
)
from dev_swarm.storage.shell_env import build_argv as build_shell_argv
from dev_swarm.storage.shell_env import resolve_shell

__all__ = [
    "CLI_NOT_INSTALLED",
    "CLI_EXIT_NONZERO",
    "CLI_TIMEOUT",
    "CliWorkerReport",
    "CliWorkerRunner",
    "CommandRun",
    "DOD_FAILED",
    "DOD_NOT_CONFIGURED",
    "WORKTREE_UNWRITABLE",
    "build_worker_prompt",
]

#: 默认给 CLI 的执行时间（秒）；调用方可按卡片覆盖。
DEFAULT_CLI_TIMEOUT_S = 900
#: 单条 DoD 命令的超时上限（与 run_command 工具的上限一致）。
DEFAULT_DOD_TIMEOUT_S = 600
#: 诊断用输出尾部长度。
ERROR_TAIL = 800

CLI_NOT_INSTALLED = "CLI_NOT_INSTALLED"
CLI_EXIT_NONZERO = "CLI_EXIT_NONZERO"
CLI_TIMEOUT = "CLI_TIMEOUT"
CLI_SPAWN_FAILED = "CLI_SPAWN_FAILED"
CLI_UNKNOWN = "CLI_UNKNOWN"
CARD_NOT_FOUND = "CARD_NOT_FOUND"
DOD_NOT_CONFIGURED = "DOD_NOT_CONFIGURED"
DOD_FAILED = "DOD_FAILED"
DOD_TIMEOUT = "DOD_TIMEOUT"
WORKTREE_CREATE_FAILED = "WORKTREE_CREATE_FAILED"
WORKTREE_UNAVAILABLE = "WORKTREE_UNAVAILABLE"
WORKTREE_UNWRITABLE = "WORKTREE_UNWRITABLE"
EVIDENCE_GATE_FAILED = "EVIDENCE_GATE_FAILED"


@dataclass(frozen=True)
class CommandRun:
    """一条由**我们**执行的 DoD 命令结果（``evidence_id`` 是真实落库编号）。"""

    command: str
    exit_code: int
    evidence_id: str
    cwd: str = ""
    duration_ms: int = 0
    timed_out: bool = False
    output_tail: str = ""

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
class CliWorkerReport:
    """一次 CLI 卡片执行的完整审计结果。"""

    ok: bool
    card_id: str
    session_id: str
    run_id: str
    cli_id: str = ""
    worktree: str = ""
    branch: str = ""
    evidence_ids: tuple[str, ...] = ()
    dod_runs: tuple[CommandRun, ...] = ()
    failures: tuple[str, ...] = ()
    gate: Optional[GateReport] = None
    cli_result: Optional[CliTurnResult] = None
    #: CLI 自述正文尾部：**仅供诊断**，验收判定从不读取它。
    cli_text_tail: str = ""
    duration_ms: int = 0

    @property
    def verdict(self) -> str:
        return "PASS" if self.ok else "FAIL"

    def failure_codes(self) -> tuple[str, ...]:
        codes: list[str] = []
        for item in self.failures:
            code = str(item).split(":", 1)[0].strip()
            if code and code not in codes:
                codes.append(code)
        return tuple(codes)

    def summary(self, limit: int = 2000) -> str:
        head = f"CLI_WORKER {self.verdict} · {self.cli_id or '?'} · {self.worktree or '（无工作区）'}"
        if self.ok:
            return head[:limit]
        lines = [head]
        lines.extend(f"- {item}" for item in self.failures)
        if self.gate is not None and not self.gate.ok:
            lines.extend(f"- {v.code}: {v.detail}" for v in self.gate.violations)
        return "\n".join(lines)[:limit]

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "verdict": self.verdict,
            "card_id": self.card_id,
            "session_id": self.session_id,
            "run_id": self.run_id,
            "cli_id": self.cli_id,
            "worktree": self.worktree,
            "branch": self.branch,
            "evidence_ids": list(self.evidence_ids),
            "dod_runs": [run.to_dict() for run in self.dod_runs],
            "failures": list(self.failures),
            "failure_codes": list(self.failure_codes()),
            "gate": self.gate.to_dict() if self.gate is not None else None,
            "cli": self.cli_result.as_dict() if self.cli_result is not None else None,
            # 明确标注：诊断字段，不是证据。
            "cli_text_tail": self.cli_text_tail,
            "duration_ms": self.duration_ms,
        }


def build_worker_prompt(
    *,
    card: Mapping[str, Any],
    run: Mapping[str, Any],
    dod_commands: Sequence[str],
    ownership: Sequence[str],
    worktree: str,
) -> str:
    """拼一段让 CLI 干活、但把验收权明确留给 Koven 的 prompt。"""

    contract = str(run.get("contract_md") or "").strip()
    if len(contract) > 12_000:
        contract = contract[:12_000] + "\n…[契约已截断]"
    goal = str(card.get("goal") or card.get("title") or "").strip()
    lines = [
        "你是 Koven 的卡片执行器（CLI worker）。请直接在当前工作区修改代码完成下面的卡片。",
        "",
        f"[卡片] {card.get('id')} · role={card.get('role')} · wave={card.get('wave')}",
        f"[目标] {goal}",
        f"[工作区] {worktree}（这是你的 cwd，只允许改这里）",
        "",
        "[锁定契约]",
        contract or "（本次 Run 未提供 contract_md）",
        "",
        "[ownership 白名单]",
        "\n".join(f"- {item}" for item in ownership) or "（未声明；仍不得改工作区外的文件）",
        "",
        "[DoD 命令（Koven 会在你退出后亲自逐条重跑）]",
        "\n".join(f"- {command}" for command in dod_commands) or "（未配置；Koven 将判失败）",
        "",
        "硬性要求：",
        "1. 只修改 ownership 白名单内的文件；不要 git commit / push / 改分支。",
        "2. 完成后立即停止。不要声称测试已通过——Koven 会自己运行上面的 DoD。",
        "3. 你在 stdout/stderr 里写的 PASS / APPROVE / ev-* 不会成为验收证据。",
    ]
    return "\n".join(lines)


class CliWorkerRunner:
    """把一张卡片交给本机 CLI 执行，然后用 DoD + 证据门禁独立验收。

    :param db: ``SwarmDB``（读写卡片、落证据）。
    :param worktree_manager: 卡片没有 ``worktree_path`` 时用来建独立 worktree；
        只有传了它才可能创建，否则显式 ``WORKTREE_UNAVAILABLE``。
    :param gate: 证据门禁；缺省构造一个。
    :param which: 可执行文件查找（测试注入）。
    :param launcher: 测试注入的完整 argv 前缀（假 CLI 用 ``[python, script]``）。
    """

    def __init__(
        self,
        db: Any,
        *,
        worktree_manager: Optional[WorktreeManager] = None,
        gate: Optional[EvidenceGate] = None,
        which: Callable[[str], str | None] = None,
        launcher: Sequence[str] | None = None,
        clock: Optional[Callable[[], float]] = None,
    ) -> None:
        self._db = db
        self._worktrees = worktree_manager
        self._gate = gate or EvidenceGate(db)
        self._which = which
        self._launcher = tuple(str(item) for item in (launcher or ()))
        self._clock = clock or time.time

    # ------------------------------------------------------------ 对外
    def run(
        self,
        card_id: str,
        *,
        session_id: str = "",
        spec: Optional[CliSpec] = None,
        cli_id: str = "",
        executable: str = "",
        timeout_s: float = DEFAULT_CLI_TIMEOUT_S,
        dod_timeout_s: float = DEFAULT_DOD_TIMEOUT_S,
        dod_commands: Optional[Sequence[str]] = None,
    ) -> CliWorkerReport:
        started = float(self._clock())
        card = self._db.get_card(session_id, card_id) if session_id else None
        if card is None:
            return CliWorkerReport(
                ok=False,
                card_id=str(card_id),
                session_id=str(session_id),
                run_id="",
                failures=(f"{CARD_NOT_FOUND}: 卡片 {card_id} 不在会话 {session_id} 中",),
                duration_ms=int((float(self._clock()) - started) * 1000),
            )
        sid = str(card.get("session_id") or session_id)
        run = self._db.get_run(sid, str(card.get("run_id") or "")) or {}
        project = self._project(run, sid)

        chosen_spec = spec or find_spec(cli_id or self._cli_id_of(run))
        failures: list[str] = []
        if chosen_spec is None:
            return self._fail_early(
                card, sid, started, failures=(f"{CLI_UNKNOWN}: 未知本机 CLI {cli_id!r}",)
            )

        worktree, branch, wt_error = self._ensure_worktree(card, run, project)
        if wt_error:
            return self._fail_early(card, sid, started, failures=(wt_error,), spec=chosen_spec)
        probe_error = self._probe_writable(worktree)
        if probe_error:
            return self._fail_early(
                card, sid, started, failures=(probe_error,), spec=chosen_spec, worktree=worktree
            )

        resolved = executable
        if not resolved and not self._launcher:
            finder = self._which or shutil.which
            resolved = resolve_executable(chosen_spec, finder)
            if not resolved:
                return self._fail_early(
                    card,
                    sid,
                    started,
                    failures=(
                        f"{CLI_NOT_INSTALLED}: 未在 PATH 找到 {chosen_spec.label} 可执行文件"
                        f"（{', '.join(chosen_spec.executables)}）",
                    ),
                    spec=chosen_spec,
                    worktree=worktree,
                )

        commands = self._dod_commands(run, project, dod_commands)
        prompt = build_worker_prompt(
            card=card,
            run=run,
            dod_commands=commands,
            ownership=tuple(str(item) for item in (card.get("ownership") or [])),
            worktree=worktree,
        )
        cli_result = self._run_cli(
            chosen_spec,
            prompt,
            worktree=worktree,
            timeout_s=timeout_s,
            executable=resolved,
        )
        self._record_cli_evidence(card, run, cli_result, worktree)

        if cli_result.timed_out:
            failures.append(
                f"{CLI_TIMEOUT}: {chosen_spec.label} 超过 {float(timeout_s):.0f}s 未完成，已杀掉进程树"
            )
        elif not cli_result.ok:
            code = str(cli_result.error or "EXIT_NONZERO")
            failures.append(
                f"{CLI_EXIT_NONZERO if code == 'EXIT_NONZERO' else code}: "
                f"{chosen_spec.label} 退出码 {cli_result.exit_code}"
                + (f"；stderr 尾部：{cli_result.stderr_tail}" if cli_result.stderr_tail else "")
            )

        evidence_ids: tuple[str, ...] = ()
        dod_runs: tuple[CommandRun, ...] = ()
        if not commands:
            failures.append(
                f"{DOD_NOT_CONFIGURED}: Run/项目未配置 dod_commands，无法独立验收（拒绝仅凭 CLI 自述放行）"
            )
            gate = None
        else:
            gate, dod_runs = self._run_dod_and_gate(
                card,
                run,
                worktree=worktree,
                commands=commands,
                timeout_s=dod_timeout_s,
                failures=failures,
            )
        if gate is not None and gate.ok:
            evidence_ids = tuple(gate.evidence_ids)
        elif gate is not None:
            failures.append(
                f"{EVIDENCE_GATE_FAILED}: " + "、".join(gate.codes())
            )

        ok = not failures and gate is not None and gate.ok
        return CliWorkerReport(
            ok=ok,
            card_id=str(card["id"]),
            session_id=sid,
            run_id=str(card.get("run_id") or ""),
            cli_id=chosen_spec.id,
            worktree=worktree,
            branch=branch,
            evidence_ids=evidence_ids if ok else (),
            dod_runs=dod_runs,
            failures=tuple(failures),
            gate=gate,
            cli_result=cli_result,
            cli_text_tail=self._tail(cli_result.text) if not cli_result.timed_out else "",
            duration_ms=int((float(self._clock()) - started) * 1000),
        )

    # ------------------------------------------------------------ worktree
    def _ensure_worktree(
        self,
        card: Mapping[str, Any],
        run: Mapping[str, Any],
        project: Optional[Mapping[str, Any]],
    ) -> tuple[str, str, str]:
        """返回 ``(worktree, branch, error)``；只有 error 为空才可继续。"""

        session = self._db.get_session(str(card.get("session_id") or "")) or {}
        existing = str(
            card.get("worktree_path")
            or session.get("worktree_path")
            or run.get("repo_path")
            or ""
        ).strip()
        if existing:
            path = Path(existing)
            if path.is_dir():
                branch = str(
                    card.get("worktree_branch") or session.get("session_branch") or ""
                )
                return str(path), branch, ""
            return "", "", f"{WORKTREE_UNWRITABLE}: 卡片工作区不是目录：{existing}"
        if self._worktrees is None:
            return (
                "",
                "",
                f"{WORKTREE_UNAVAILABLE}: 卡片没有 worktree_path，且未注入 WorktreeManager，无法建独立工作区",
            )
        if project is None:
            return "", "", f"{WORKTREE_CREATE_FAILED}: 找不到卡片所属项目，无法创建 worktree"

        sid = str(card.get("session_id") or "")
        card_key = _slug(str(card.get("id") or "card"))
        pseudo_session = f"{sid}-{card_key}"
        branch = f"cli-worker/{card_key[:24]}"
        session = self._db.get_session(sid) or {}
        base_branch = str(
            session.get("base_branch")
            or run.get("base_branch")
            or (project or {}).get("default_base_branch")
            or ""
        )
        try:
            info = self._worktrees.create(
                project,
                pseudo_session,
                base_branch=base_branch,
                session_branch=branch,
            )
        except WorktreeError as exc:
            return "", "", f"{WORKTREE_CREATE_FAILED}: {exc}"
        except Exception as exc:  # noqa: BLE001 - 任何建树失败都要显式报出
            return "", "", f"{WORKTREE_CREATE_FAILED}: {type(exc).__name__}: {exc}"
        worktree = str(info.get("worktree_path") or "")
        try:
            self._worktrees.link_deps(str(project.get("root_path") or ""), worktree)
        except Exception:  # noqa: BLE001 - 依赖链接失败不阻断（CLI 自己装依赖不在本卡范围）
            pass
        try:
            self._db.update_card(
                sid,
                str(card["id"]),
                worktree_path=worktree,
                worktree_branch=str(info.get("branch") or branch),
            )
        except Exception:  # noqa: BLE001 - 回写失败不伪造工作区
            pass
        return worktree, str(info.get("branch") or branch), ""

    @staticmethod
    def _probe_writable(worktree: str) -> str:
        probe = Path(worktree) / f".koven_cli_worker_probe_{uuid.uuid4().hex[:8]}"
        try:
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
        except OSError as exc:
            return f"{WORKTREE_UNWRITABLE}: 无法写入工作区 {worktree}（{exc}）"
        return ""

    # ------------------------------------------------------------ CLI
    def _run_cli(
        self,
        spec: CliSpec,
        prompt: str,
        *,
        worktree: str,
        timeout_s: float,
        executable: str,
    ) -> CliTurnResult:
        agent = CliAgent(
            spec,
            executable=executable,
            timeout_s=timeout_s,
            launcher=self._launcher or None,
            agent_mode="worker",
        )
        return agent.run(prompt, cwd=worktree, timeout_s=timeout_s)

    def _record_cli_evidence(
        self,
        card: Mapping[str, Any],
        run: Mapping[str, Any],
        result: CliTurnResult,
        worktree: str,
    ) -> None:
        """CLI 进程本身也落一条 ``cli_run`` 证据（审计用，不作为 DoD 通过依据）。"""

        try:
            self._db.add_evidence(
                session_id=str(card.get("session_id") or ""),
                run_id=str(card.get("run_id") or run.get("id") or ""),
                card_id=str(card["id"]),
                actor_role="cli_worker",
                kind="cli_run",
                command=f"cli:{result.cli_id}",
                cwd=worktree,
                exit_code=0 if result.ok else 1,
                output_excerpt=(
                    f"timed_out={result.timed_out} error={result.error}\n"
                    f"{self._tail(result.stderr_tail, 600)}"
                ),
                output_sha256=_sha256({"cli": result.as_dict()}),
                files_touched=[],
                attempt=max(1, int(card.get("attempt") or 1)),
            )
        except Exception:  # noqa: BLE001 - 审计证据失败不改变 CLI 判定
            pass

    # ------------------------------------------------------------ DoD
    def _dod_commands(
        self,
        run: Mapping[str, Any],
        project: Optional[Mapping[str, Any]],
        override: Optional[Sequence[str]],
    ) -> list[str]:
        if override is not None:
            source = list(override)
        elif run.get("dod_commands"):
            source = list(run.get("dod_commands") or [])
        else:
            source = list((project or {}).get("default_dod_commands") or [])
        return [str(item).strip() for item in source if str(item).strip()]

    def _run_dod_and_gate(
        self,
        card: Mapping[str, Any],
        run: Mapping[str, Any],
        *,
        worktree: str,
        commands: Sequence[str],
        timeout_s: float,
        failures: list[str],
    ) -> tuple[GateReport, tuple[CommandRun, ...]]:
        runs: list[CommandRun] = []
        for command in commands:
            run_result = self._run_command(
                card, run, command, worktree=worktree, timeout_s=timeout_s
            )
            runs.append(run_result)
            if run_result.timed_out:
                failures.append(f"{DOD_TIMEOUT}: `{command}` 超时未完成（已杀进程树）")
            elif run_result.exit_code != 0:
                failures.append(
                    f"{DOD_FAILED}: `{command}` exit_code={run_result.exit_code}"
                    + (f"\n{run_result.output_tail[:400]}" if run_result.output_tail else "")
                )

        changed = _git_changed_files(worktree)
        gate = self._gate.verify(
            str(card["id"]),
            session_id=str(card.get("session_id") or ""),
            evidence_ids=tuple(result.evidence_id for result in runs if result.evidence_id),
            files_changed=tuple(changed),
            dod_commands=tuple(commands),
            worktree=worktree,
        )
        return gate, tuple(runs)

    def _run_command(
        self,
        card: Mapping[str, Any],
        run: Mapping[str, Any],
        command: str,
        *,
        worktree: str,
        timeout_s: float,
    ) -> CommandRun:
        shell = resolve_shell()
        argv, _note = build_shell_argv(command, shell)
        creationflags = 0
        start_new_session = False
        if os.name == "nt":
            creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(
                subprocess, "CREATE_NO_WINDOW", 0
            )
        else:  # pragma: no cover - 非 Windows
            start_new_session = True
        started = time.monotonic()
        timed_out = False
        try:
            proc = subprocess.Popen(
                argv,
                shell=False,
                cwd=worktree,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=creationflags,
                start_new_session=start_new_session,
            )
        except OSError as exc:
            return CommandRun(
                command=command,
                exit_code=-1,
                evidence_id="",
                cwd=worktree,
                duration_ms=0,
                output_tail=f"COMMAND_START_FAILED: {exc}",
            )
        try:
            stdout, stderr = proc.communicate(timeout=max(1.0, float(timeout_s)))
        except subprocess.TimeoutExpired:
            timed_out = True
            kill_process_tree(proc)
            try:
                stdout, stderr = proc.communicate(timeout=10)
            except (subprocess.SubprocessError, OSError, ValueError):  # pragma: no cover
                stdout, stderr = "", ""
        exit_code = int(proc.returncode if proc.returncode is not None else -1)
        duration_ms = int((time.monotonic() - started) * 1000)
        output = f"{stdout or ''}\n{stderr or ''}".strip()
        evidence_id = ""
        try:
            row = self._db.add_evidence(
                session_id=str(card.get("session_id") or ""),
                run_id=str(card.get("run_id") or run.get("id") or ""),
                card_id=str(card["id"]),
                actor_role="cli_worker",
                kind="command",
                command=command,
                cwd=worktree,
                exit_code=exit_code,
                output_excerpt=output[-4000:],
                output_sha256=_sha256(
                    {
                        "command": command,
                        "cwd": worktree,
                        "exit_code": exit_code,
                        "timed_out": timed_out,
                        "output": output[-4000:],
                    }
                ),
                files_touched=[],
                attempt=max(1, int(card.get("attempt") or 1)),
            )
            evidence_id = str(row.get("id") or "")
        except Exception:  # noqa: BLE001 - 落库失败由 gate 的 DOD_NOT_RUN 暴露
            evidence_id = ""
        return CommandRun(
            command=command,
            exit_code=exit_code,
            evidence_id=evidence_id,
            cwd=worktree,
            duration_ms=duration_ms,
            timed_out=timed_out,
            output_tail=self._tail(output),
        )

    # ------------------------------------------------------------ 内部
    def _project(self, run: Mapping[str, Any], session_id: str) -> Optional[Mapping[str, Any]]:
        session = self._db.get_session(session_id) or {}
        project_id = str(session.get("project_id") or "")
        if not project_id:
            return None
        return self._db.get_project(project_id)

    def _cli_id_of(self, run: Mapping[str, Any]) -> str:
        return str(run.get("cli_id") or "").strip().lower()

    def _fail_early(
        self,
        card: Mapping[str, Any],
        session_id: str,
        started: float,
        *,
        failures: Sequence[str],
        spec: Optional[CliSpec] = None,
        worktree: str = "",
    ) -> CliWorkerReport:
        return CliWorkerReport(
            ok=False,
            card_id=str(card.get("id") or ""),
            session_id=session_id,
            run_id=str(card.get("run_id") or ""),
            cli_id=spec.id if spec is not None else "",
            worktree=worktree,
            failures=tuple(str(item) for item in failures),
            duration_ms=int((float(self._clock()) - started) * 1000),
        )

    @staticmethod
    def _tail(text: str, limit: int = ERROR_TAIL) -> str:
        cleaned = str(text or "").strip()
        return cleaned[-limit:] if cleaned else ""


# ---------------------------------------------------------------------------
# 工具函数
# ---------------------------------------------------------------------------


def _sha256(payload: Mapping[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()


def _slug(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "-", str(value or "").strip()).strip("-_.")
    return cleaned[-40:] or "card"


def _git_changed_files(worktree: str) -> list[str]:
    """``git status --porcelain -uall`` 的真实变更集；非 Git 工作区返回空。"""

    if not worktree:
        return []
    try:
        completed = subprocess.run(
            ["git", "status", "--porcelain=v1", "-uall"],
            cwd=worktree,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if completed.returncode != 0:
        return []
    paths: list[str] = []
    for line in (completed.stdout or "").splitlines():
        text = line.rstrip()
        if len(text) < 4:
            continue
        payload = text[3:].strip()
        if not payload:
            continue
        items = payload.split(" -> ", 1) if " -> " in payload else [payload]
        for item in items:
            rel = item.strip().strip('"').replace("\\", "/")
            if rel and rel not in paths:
                paths.append(rel)
    return paths
