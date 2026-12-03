"""05 P3-09：Evidence Gate 硬核验（卡片进 ``done`` 前的最后一道硬门）。

背景：子成员最容易在交卷时「顺手编一点」——伪造 ``ev-*`` 编号、把没改的文件写成
已改、或者改完代码后根本没重跑 DoD 就宣称通过。``anti_fabrication``（P3-04）只核
**总控回复**里的引用，本模块核的是**开发卡片的交卷声明**，两者职责不重叠。

四项硬核验（全部只读比对，不改工具实现）：

1. **证据真实性**：``evidence_ids`` 每一条都必须真实存在于当前
   ``(card_id, attempt)`` 的 ``evidence_records``；命令类证据 ``exit_code`` 必须
   为 ``0``。编造编号 → ``EVIDENCE_NOT_FOUND``；跑挂了还引用 → ``EVIDENCE_EXIT_NONZERO``。
2. **真实变更集**：声明的 ``files_changed`` 必须出现在 ``files_touched`` 或工作区
   真实 ``git status --porcelain`` 里（``FILE_NOT_CHANGED``）；真实变更若落在
   ``ownership`` 之外 → ``FILE_OUTSIDE_OWNERSHIP``。
3. **DoD 覆盖率 + 工作目录**：Run 配置了 ``dod_commands`` 时，每条命令都必须有一
   条**本卡 worktree 内**、``exit_code == 0`` 的实测证据（``DOD_NOT_RUN`` /
   ``DOD_FAILED`` / ``DOD_CWD_MISMATCH``）。命令文本按包含关系匹配，避免
   ``pytest -q`` 与 ``pytest -q tests/x.py`` 被误判成两条不同命令。
4. **时序新鲜度（Modified-After-Test）**：声明文件的最新 mtime 若晚于本卡最近一
   条成功命令证据，说明「改完没重跑」，``MODIFIED_AFTER_TEST``。

失败时 :meth:`EvidenceGate.enforce` 直接把卡片打回 ``blocked``、写
``evidence_status='missing'|'stale'``，并往协作板发 ``[EVIDENCE_GAP]`` 阻断消息——
调用方**不需要**再补状态机逻辑。成功时返回的 ``evidence_ids`` 是已核验的审计清单。

兼容边界（显式、可测）：旧 ``FakeAgentRuntime`` 路径上子成员**从未调用**
``devswarm_submit_card_result`` 时没有「交卷声明」可核，本模块返回
``skipped=True`` 的通过报告；但 Run 一旦配置 ``dod_commands``，DoD 硬检查照常
执行——「没交卷」不能成为跳过验收的理由。生产路径的 worker 必须交卷，因此不受
此兼容分支影响。
"""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

__all__ = [
    "CardClaim",
    "DOD_CWD_MISMATCH",
    "DOD_FAILED",
    "DOD_NOT_RUN",
    "EVIDENCE_ATTEMPT_MISMATCH",
    "EVIDENCE_EXIT_NONZERO",
    "EVIDENCE_MISSING",
    "EVIDENCE_NOT_FOUND",
    "EvidenceGate",
    "FILE_NOT_CHANGED",
    "FILE_OUTSIDE_OWNERSHIP",
    "GateReport",
    "GateViolation",
    "MODIFIED_AFTER_TEST",
]

EVIDENCE_MISSING = "EVIDENCE_MISSING"
EVIDENCE_NOT_FOUND = "EVIDENCE_NOT_FOUND"
EVIDENCE_EXIT_NONZERO = "EVIDENCE_EXIT_NONZERO"
EVIDENCE_ATTEMPT_MISMATCH = "EVIDENCE_ATTEMPT_MISMATCH"
FILE_NOT_CHANGED = "FILE_NOT_CHANGED"
FILE_OUTSIDE_OWNERSHIP = "FILE_OUTSIDE_OWNERSHIP"
DOD_NOT_RUN = "DOD_NOT_RUN"
DOD_FAILED = "DOD_FAILED"
DOD_CWD_MISMATCH = "DOD_CWD_MISMATCH"
MODIFIED_AFTER_TEST = "MODIFIED_AFTER_TEST"

#: 时序比较的容差（秒）：文件系统 mtime 精度与命令落库时间可能相差毫秒级。
_MTIME_EPSILON = 0.05

#: ``git status`` 超时；工作区异常大时宁可报错也不拖死编排线程。
_GIT_TIMEOUT_SEC = 20


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GateViolation:
    code: str
    detail: str

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "detail": self.detail}


@dataclass(frozen=True)
class CardClaim:
    """一张卡「声称自己完成了什么」的结构化快照（来自交卷工具/DB）。"""

    card_id: str
    session_id: str
    run_id: str
    role: str
    attempt: int
    evidence_ids: tuple[str, ...] = ()
    files_changed: tuple[str, ...] = ()
    dod_commands: tuple[str, ...] = ()
    ownership: tuple[str, ...] = ()
    worktree: str = ""
    submitted: bool = False
    summary: str = ""


@dataclass(frozen=True)
class GateReport:
    ok: bool
    card_id: str
    session_id: str
    attempt: int
    evidence_ids: tuple[str, ...] = ()
    violations: tuple[GateViolation, ...] = ()
    checked_evidence: int = 0
    checked_files: int = 0
    checked_commands: int = 0
    skipped: bool = False
    actual_files: tuple[str, ...] = ()

    @property
    def evidence_status(self) -> str:
        if self.ok:
            return "ok"
        codes = {v.code for v in self.violations}
        stale_codes = {
            EVIDENCE_EXIT_NONZERO,
            MODIFIED_AFTER_TEST,
            EVIDENCE_ATTEMPT_MISMATCH,
        }
        return "stale" if codes & stale_codes else "missing"

    def codes(self) -> tuple[str, ...]:
        seen: dict[str, None] = {}
        for violation in self.violations:
            seen.setdefault(violation.code, None)
        return tuple(seen)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "card_id": self.card_id,
            "session_id": self.session_id,
            "attempt": self.attempt,
            "evidence_ids": list(self.evidence_ids),
            "violations": [v.to_dict() for v in self.violations],
            "evidence_status": self.evidence_status,
            "checked_evidence": self.checked_evidence,
            "checked_files": self.checked_files,
            "checked_commands": self.checked_commands,
            "skipped": self.skipped,
            "actual_files": list(self.actual_files),
        }

    def summary(self, limit: int = 1200) -> str:
        if self.ok:
            head = "证据硬核验通过" + ("（旧路径无交卷声明，已按 DoD 校验）" if self.skipped else "")
            if self.evidence_ids:
                head += "：" + "、".join(self.evidence_ids)
            return head[:limit]
        lines = ["[EVIDENCE_GAP] 证据硬核验未通过，退回补交实测证据："]
        for violation in self.violations:
            lines.append(f"- {violation.code}: {violation.detail}")
        text = "\n".join(lines)
        return text[:limit]


# ---------------------------------------------------------------------------
# 路径 / glob / git 小工具
# ---------------------------------------------------------------------------


def _posix(path: str) -> str:
    return str(path or "").replace("\\", "/").strip()


def _rel_to(path: Any, root: Path) -> str:
    """把任意路径归一化成相对 ``root`` 的 POSIX 形式（不在 root 下则原样归一）。"""

    raw = str(path or "").strip()
    if not raw:
        return ""
    candidate = Path(raw)
    if candidate.is_absolute():
        try:
            return candidate.resolve(strict=False).relative_to(root.resolve(strict=False)).as_posix()
        except (OSError, ValueError):
            return _posix(raw).lstrip("/")
    text = _posix(raw)
    while text.startswith("./"):
        text = text[2:]
    return text


def _glob_match(path: str, pattern: str) -> bool:
    """段感知 glob（``**`` 跨目录）；与 ``ToolSandbox`` 语义一致，故在本层复刻。

    放在 core 层是为了让门禁不反向 import ``runtime``（ARCHITECTURE §2）。
    """

    path_parts = [part for part in _posix(path).split("/") if part]
    pat_parts = [part for part in _posix(pattern).split("/") if part]
    if not pat_parts:
        return False
    import fnmatch

    def match(i: int, j: int) -> bool:
        if j == len(pat_parts):
            return i == len(path_parts)
        segment = pat_parts[j]
        if segment == "**":
            if j == len(pat_parts) - 1:
                return True
            return any(match(k, j + 1) for k in range(i, len(path_parts) + 1))
        if i >= len(path_parts):
            return False
        if not fnmatch.fnmatchcase(path_parts[i], segment):
            return False
        return match(i + 1, j + 1)

    return match(0, 0)


def _matches_ownership(path: str, ownership: Sequence[str]) -> bool:
    if not ownership:
        return False
    target = _posix(path).strip("/")
    for raw in ownership:
        glob = _posix(raw).strip()
        if not glob:
            continue
        if glob in {"*", "**", ".", "/"}:
            return True
        if glob.endswith("/"):
            glob += "**"
        if _glob_match(target, glob):
            return True
    return False


def _same_dir(left: str, right: str) -> bool:
    if not str(left or "").strip() or not str(right or "").strip():
        return False
    a = os.path.normcase(os.path.abspath(str(left)))
    b = os.path.normcase(os.path.abspath(str(right)))
    return a.rstrip("\\/") == b.rstrip("\\/")


def _command_signature(command: str) -> str:
    """命令签名：忽略解释器绝对路径与外壳引号，用于 DoD 覆盖匹配。

    ``E:/venv/Scripts/python.exe -m pytest -q`` 与 ``python -m pytest -q``
    必须视为同一条命令；否则真实成员用绝对路径跑 DoD 时，门禁会误报 DOD_NOT_RUN。
    """
    tokens = []
    for raw in str(command or "").replace("&", " ").split():
        token = raw.strip().strip('"').strip("'")
        if not token:
            continue
        if "/" in token or "\\" in token:
            token = token.replace("\\", "/").rsplit("/", 1)[-1]
        token = token.lower()
        if token in ("python.exe", "python3.exe", "py.exe"):
            token = "python"
        tokens.append(token)
    return " ".join(tokens)


def _normalize_command(command: str) -> str:
    """把命令归一化成可比较的键：去前导 ``&``、外层引号、压缩空白、统一斜杠。"""
    text = " ".join(str(command or "").split())
    if text.startswith("&"):
        text = text[1:].strip()
    text = text.strip().strip('"').strip("'")
    return text.replace("\\", "/").lower()


def _normalize_cwd(value: str) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    return os.path.normcase(os.path.abspath(text)).rstrip("\\/")


def _default_git(args: Sequence[str], cwd: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=_GIT_TIMEOUT_SEC,
    )


def _parse_status_paths(stdout: str) -> list[str]:
    """解析 ``git status --porcelain=v1 -uall`` 的文件路径（含重命名两侧）。"""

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


# ---------------------------------------------------------------------------
# Evidence Gate
# ---------------------------------------------------------------------------


class EvidenceGate:
    """卡片交卷声明的四项硬核验（见模块 docstring）。"""

    def __init__(
        self,
        db: Any,
        *,
        git_runner: Optional[Callable[[Sequence[str], str], Any]] = None,
    ) -> None:
        self._db = db
        self._git_runner = git_runner or _default_git

    # ------------------------------------------------------------ 声明采集
    def collect_claim(
        self,
        card_id: str,
        *,
        session_id: str = "",
        evidence_ids: Optional[Sequence[str]] = None,
        files_changed: Optional[Sequence[str]] = None,
        dod_commands: Optional[Sequence[str]] = None,
        worktree: Optional[str] = None,
    ) -> Optional[CardClaim]:
        """从 DB 采集卡片声明；显式入参优先（测试/上层重放时使用）。"""

        card = self._card(card_id, session_id=session_id)
        if card is None:
            return None
        sid = str(card.get("session_id") or session_id)
        run = self._db.get_run(sid, str(card.get("run_id") or "")) or {}
        attempt = max(1, int(card.get("attempt") or 1))

        message = self._latest_done_submission(sid, str(card["id"]))
        message_ids: tuple[str, ...] = ()
        if message is not None:
            meta_ids = (message.get("meta") or {}).get("evidence_ids")
            if isinstance(meta_ids, list):
                message_ids = tuple(str(item).strip() for item in meta_ids if str(item).strip())
            if not message_ids:
                message_ids = tuple(
                    str(item).strip() for item in (message.get("evidence_refs") or []) if str(item).strip()
                )
        submitted = message is not None or evidence_ids is not None
        claim_ids = tuple(dict.fromkeys(str(item).strip() for item in (evidence_ids or message_ids) if str(item).strip()))

        rows = self._evidence_rows(sid, str(card["id"]))
        touched: list[str] = []
        for row in rows:
            if int(row.get("attempt") or 0) != attempt:
                continue
            for path in row.get("files_touched") or []:
                text = str(path or "").strip()
                if text and text not in touched:
                    touched.append(text)

        run_dod = [str(item) for item in (run.get("dod_commands") or []) if str(item).strip()]
        claim_files = tuple(
            dict.fromkeys(
                str(item).strip()
                for item in (files_changed if files_changed is not None else touched)
                if str(item).strip()
            )
        )
        claim_dod = tuple(
            dict.fromkeys(
                str(item).strip()
                for item in (dod_commands if dod_commands is not None else run_dod)
                if str(item).strip()
            )
        )
        root = (
            str(worktree)
            if worktree is not None
            else str(card.get("worktree_path") or run.get("repo_path") or "")
        )
        return CardClaim(
            card_id=str(card["id"]),
            session_id=sid,
            run_id=str(card.get("run_id") or ""),
            role=str(card.get("role") or ""),
            attempt=attempt,
            evidence_ids=claim_ids,
            files_changed=claim_files,
            dod_commands=claim_dod,
            ownership=tuple(str(item) for item in (card.get("ownership") or []) if str(item).strip()),
            worktree=root,
            submitted=submitted,
            summary=str(card.get("summary") or ""),
        )

    # ------------------------------------------------------------ 核验入口
    def verify(
        self,
        card_id: str,
        *,
        session_id: str = "",
        evidence_ids: Optional[Sequence[str]] = None,
        files_changed: Optional[Sequence[str]] = None,
        dod_commands: Optional[Sequence[str]] = None,
        worktree: Optional[str] = None,
    ) -> GateReport:
        claim = self.collect_claim(
            card_id,
            session_id=session_id,
            evidence_ids=evidence_ids,
            files_changed=files_changed,
            dod_commands=dod_commands,
            worktree=worktree,
        )
        if claim is None:
            return GateReport(
                ok=False,
                card_id=str(card_id),
                session_id=str(session_id),
                attempt=0,
                violations=(GateViolation(EVIDENCE_NOT_FOUND, f"卡片 {card_id} 不存在"),),
            )

        rows = self._evidence_rows(claim.session_id, claim.card_id)
        by_id = {str(row.get("id")): row for row in rows}
        attempt_rows = [row for row in rows if int(row.get("attempt") or 0) == claim.attempt]

        violations: list[GateViolation] = []
        validated: list[str] = []

        # ① 证据 id 真实性 + exit_code
        seen_commands: dict[str, list[tuple[int, str, dict]]] = {}
        if claim.submitted and not claim.evidence_ids:
            violations.append(
                GateViolation(EVIDENCE_MISSING, "交卷声明未附任何 ev-* 证据编号")
            )
        for eid in claim.evidence_ids:
            row = by_id.get(eid)
            if row is None:
                violations.append(
                    GateViolation(EVIDENCE_NOT_FOUND, f"{eid} 不在本会话 evidence_records 中（疑似编造）")
                )
                continue
            if int(row.get("attempt") or 0) != claim.attempt:
                violations.append(
                    GateViolation(
                        EVIDENCE_ATTEMPT_MISMATCH,
                        f"{eid} 属于 attempt={int(row.get('attempt') or 0)}，不是本次 attempt={claim.attempt}",
                    )
                )
                continue
            if str(row.get("kind") or "") == "command":
                # TDD 的 RED 证据是合法中间状态：同一条命令只要最后一次是 0 就算通过，
                # 早先非 0 的记录视为「已被后续成功复跑取代」，不再单独判失败。
                command_key = _normalize_command(str(row.get("command") or ""))
                seen_commands.setdefault(command_key, []).append((len(seen_commands[command_key]), eid, row))
                continue
            validated.append(eid)

        for _key, rows in seen_commands.items():
            rows.sort(key=lambda item: item[0])
            _rid, last_eid, last_row = rows[-1]
            exit_code = last_row.get("exit_code")
            if exit_code is None or int(exit_code) != 0:
                violations.append(
                    GateViolation(
                        EVIDENCE_EXIT_NONZERO,
                        f"{last_eid} 的命令 `{str(last_row.get('command') or '')[:120]}` exit_code={exit_code}",
                    )
                )
                continue
            validated.extend(eid for _rid, eid, row in rows if int(row.get("exit_code") or 0) == 0)

        # ② 文件真实变更集 + ownership
        root = Path(claim.worktree) if claim.worktree else None
        git_files = self._git_changed_files(claim.worktree)
        evidence_files = {
            _rel_to(path, root) if root is not None else _posix(path)
            for row in attempt_rows
            for path in (row.get("files_touched") or [])
            if str(path or "").strip()
        }
        actual_files = set(evidence_files)
        if git_files is not None:
            actual_files |= set(git_files)
        actual_norm = {item.casefold() for item in actual_files}
        checked_files = 0
        for claimed in claim.files_changed:
            rel = _rel_to(claimed, root) if root is not None else _posix(claimed)
            checked_files += 1
            if rel.casefold() not in actual_norm:
                violations.append(
                    GateViolation(
                        FILE_NOT_CHANGED,
                        f"声明修改 {rel}，但 files_touched 与 git status 都没有该文件",
                    )
                )
        if claim.submitted and claim.ownership:
            changed = git_files if git_files is not None else list(evidence_files)
            for rel in changed:
                if not _matches_ownership(rel, claim.ownership):
                    violations.append(
                        GateViolation(
                            FILE_OUTSIDE_OWNERSHIP,
                            f"真实变更 {rel} 不在 ownership {list(claim.ownership)} 范围内",
                        )
                    )

        # ③ DoD 覆盖率（命令文本包含匹配 + cwd 对齐 + exit_code == 0）
        checked_commands = 0
        command_rows = [row for row in attempt_rows if str(row.get("kind") or "") == "command"]
        success_rows = [
            row
            for row in command_rows
            if row.get("exit_code") is not None and int(row.get("exit_code") or 0) == 0
        ]
        worktree_norm = _normalize_cwd(claim.worktree) if claim.worktree else ""
        for command in claim.dod_commands:
            checked_commands += 1
            needle = _command_signature(command)
            containing = [
                row
                for row in command_rows
                if needle and needle in _command_signature(str(row.get("command") or ""))
            ]
            if not containing:
                violations.append(
                    GateViolation(DOD_NOT_RUN, f"DoD 命令 `{command}` 在本卡没有任何实测证据")
                )
                continue
            passed = [
                row
                for row in containing
                if row.get("exit_code") is not None and int(row.get("exit_code") or 0) == 0
            ]
            if not passed:
                violations.append(
                    GateViolation(
                        DOD_FAILED,
                        f"DoD 命令 `{command}` 有实测记录但全部 exit_code != 0",
                    )
                )
                continue
            aligned = [
                row
                for row in passed
                if not worktree_norm or not str(row.get("cwd") or "").strip()
                or _normalize_cwd(str(row.get("cwd") or "")) == worktree_norm
            ]
            if not aligned:
                actual_cwd = str(passed[0].get("cwd") or "")
                violations.append(
                    GateViolation(
                        DOD_CWD_MISMATCH,
                        f"DoD 命令 `{command}` 在 {actual_cwd or '未知 cwd'} 跑过，不是本卡 worktree {claim.worktree}",
                    )
                )
                continue
            for row in aligned:
                eid = str(row.get("id") or "")
                if eid and eid not in validated:
                    validated.append(eid)

        # ④ Modified-After-Test：声明文件 mtime 必须早于最近一次成功命令证据
        if claim.files_changed and success_rows:
            latest_success = max(float(row.get("created_at") or 0.0) for row in success_rows)
            for claimed in claim.files_changed:
                if root is None:
                    break
                rel = _rel_to(claimed, root)
                target = root / rel
                try:
                    mtime = float(target.stat().st_mtime)
                except OSError:
                    continue
                if mtime > latest_success + _MTIME_EPSILON:
                    violations.append(
                        GateViolation(
                            MODIFIED_AFTER_TEST,
                            f"{rel} 在最近一次成功实测之后又被修改（mtime 晚于证据 {_fmt_ts(latest_success)}）",
                        )
                    )

        # 旧路径没有交卷声明：无声明可核 → 跳过「声明类」违规，但 DoD 照查。
        skipped = not claim.submitted
        ok = not violations

        # 失败报告不带 evidence_ids（避免审计误把未核验 id 当已核验）。
        report_ids = tuple(dict.fromkeys(validated)) if ok else ()
        return GateReport(
            ok=ok,
            card_id=claim.card_id,
            session_id=claim.session_id,
            attempt=claim.attempt,
            evidence_ids=report_ids,
            violations=tuple(violations),
            checked_evidence=len(claim.evidence_ids),
            checked_files=checked_files,
            checked_commands=checked_commands,
            skipped=skipped,
            actual_files=tuple(sorted(actual_files)),
        )

    def enforce(self, card_id: str, *, session_id: str = "", **overrides: Any) -> GateReport:
        """核验并在失败时把卡片打回 ``blocked`` + 发 ``[EVIDENCE_GAP]`` 看板消息。"""

        report = self.verify(card_id, session_id=session_id, **overrides)
        if report.ok:
            try:
                self._db.update_card(report.session_id, report.card_id, evidence_status="ok")
            except Exception:  # noqa: BLE001 - 状态回写失败不改变核验结论
                pass
            return report
        card = self._card(report.card_id, session_id=report.session_id) or {}
        reason = report.summary(limit=1800)
        try:
            self._db.update_card(
                report.session_id,
                report.card_id,
                status="blocked",
                evidence_status=report.evidence_status,
                blocked_reason=reason[:2000],
            )
        except Exception:  # noqa: BLE001 - 旧卡/已删卡不得让门禁抛错
            pass
        try:
            self._db.post_message(
                session_id=report.session_id,
                run_id=str(card.get("run_id") or ""),
                card_id=report.card_id,
                author="evidence_gate",
                kind="block",
                body=report.summary(limit=1900),
                to_roles=[str(card.get("role") or "")] if str(card.get("role") or "") else [],
                meta={"evidence_gate": report.to_dict()},
            )
        except Exception:  # noqa: BLE001 - 看板失败不改变「已拒绝」
            pass
        return report

    # ------------------------------------------------------------ 内部
    def _card(self, card_id: str, *, session_id: str = "") -> Optional[dict[str, Any]]:
        if session_id:
            return self._db.get_card(session_id, card_id)
        # 没有 session：用 run_session 反查（DB 无「按 card 查会话」接口时兜底扫描）
        finder = getattr(self._db, "find_card", None)
        if callable(finder):
            try:
                found = finder(str(card_id))
            except Exception:  # noqa: BLE001
                found = None
            if found:
                return found
        return None

    def _evidence_rows(self, session_id: str, card_id: str) -> list[dict[str, Any]]:
        try:
            return list(self._db.list_evidence(session_id, card_id=card_id, limit=5_000))
        except Exception:  # noqa: BLE001 - 查询失败按「无证据」处理（fail closed）
            return []

    def _latest_done_submission(self, session_id: str, card_id: str) -> Optional[dict[str, Any]]:
        try:
            messages = self._db.list_messages(session_id, card_id=card_id, limit=2_000)
        except Exception:  # noqa: BLE001
            return None
        latest: Optional[dict[str, Any]] = None
        for message in messages:
            meta = message.get("meta") or {}
            if str(message.get("kind") or "") != "handoff":
                continue
            if str(meta.get("result_status") or "") != "done":
                continue
            if latest is None or int(message.get("seq") or 0) > int(latest.get("seq") or 0):
                latest = message
        return latest

    def _git_changed_files(self, worktree: str) -> Optional[list[str]]:
        """真实 ``git status --porcelain`` 变更集；非 Git 工作区返回 ``None``。"""

        if not str(worktree or "").strip():
            return None
        root = Path(worktree)
        if not root.is_dir():
            return None
        try:
            probe = self._git_runner(["rev-parse", "--is-inside-work-tree"], str(root))
        except Exception:  # noqa: BLE001 - git 不存在/超时 → 非 Git 语义
            return None
        if getattr(probe, "returncode", 1) != 0:
            return None
        try:
            status = self._git_runner(["status", "--porcelain=v1", "-uall"], str(root))
        except Exception:  # noqa: BLE001
            return None
        if getattr(status, "returncode", 1) != 0:
            return None
        return _parse_status_paths(getattr(status, "stdout", "") or "")


def _fmt_ts(value: float) -> str:
    import datetime

    try:
        return datetime.datetime.fromtimestamp(value).isoformat(timespec="seconds")
    except (OSError, OverflowError, ValueError):  # pragma: no cover
        return str(value)


def extract_evidence_ids(text: Any) -> tuple[str, ...]:
    """抽取文本中的 ``ev-*``（保序去重），供 verifier 引用检查复用。"""

    pattern = re.compile(r"\bev-[0-9A-Za-z][0-9A-Za-z_-]{3,}\b")
    seen: dict[str, None] = {}
    for match in pattern.finditer(str(text or "")):
        seen.setdefault(match.group(0), None)
    return tuple(seen)
