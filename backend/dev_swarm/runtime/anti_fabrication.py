"""Anti-Fabrication Gate：总控最终回复的证据核验（05 P3-04）。

总控（Architect）最容易犯的两类幻觉：

1. **编造证据编号**——回复里写「实测通过（ev-fake999）」，而 ``evidence_records``
   里根本没有这行；
2. **引用没读过的文件**——回复里写「已确认 ``backend/api/orders.py`` 的 500 分支」，
   但本会话从未 ``read_file`` 过它（``context_anchors`` 无记录）。

本模块只做**只读比对**，不改库、不改回复：命中第 1 类 → ``blocked`` +
``FABRICATED_EVIDENCE`` 与可重试提示；第 2 类 → 警告（仍放行，避免误伤「用户
贴给我的路径」）。无任何引用 → 直接通过（普通闲聊不该被门禁挡住）。

门禁返回的 :class:`GateResult` 由 ``ControllerLoop`` 消费：失败时把
``retry_prompt`` 注回对话让总控补调工具后重提，**绝不把编造内容写进 chat_turns**。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Optional, Sequence

__all__ = [
    "AntiFabricationGate",
    "FABRICATED_EVIDENCE",
    "GateResult",
    "GateViolation",
    "extract_evidence_refs",
    "extract_path_refs",
]

FABRICATED_EVIDENCE = "FABRICATED_EVIDENCE"
MISSING_CITATIONS = "MISSING_CITATIONS"
UNREAD_PATH = "UNREAD_PATH"
STALE_PATH = "STALE_PATH"

_EVIDENCE_RE = re.compile(r"\bev-[0-9A-Za-z][0-9A-Za-z_-]{3,}\b")
_BACKTICK_RE = re.compile(r"`([^`\n]{1,240})`")
#: 裸路径：``dir/sub/file.py``、``E:\repo\file.ts``（拒绝 http:// 与带空格的句子）。
_BARE_PATH_RE = re.compile(
    r"(?<![\w/])(?:[A-Za-z]:[\\/][^\s，。；;'\"`()\[\]]+|(?:[\w.-]+/)+[\w.-]+\.[A-Za-z0-9]{1,8})"
)
_CODE_LIKE = re.compile(r"^(?:\(?[a-zA-Z_][\w.]*\s*=|<\w|--\w|\+{2}|-{2})")
_UNVERIFIED_CLAIM_HINTS = (
    "全部通过",
    "测试通过",
    "实测通过",
    "all tests pass",
    "all green",
    "tests pass",
    "已合并",
    "已修复",
)


def extract_evidence_refs(text: Any) -> tuple[str, ...]:
    """抽取回复里出现的全部 ``ev-*`` 编号（保序去重）。"""

    seen: dict[str, None] = {}
    for match in _EVIDENCE_RE.finditer(str(text or "")):
        seen.setdefault(match.group(0), None)
    return tuple(seen)


def extract_path_refs(text: Any) -> tuple[str, ...]:
    """抽取反引号片段与裸路径（保序去重），并过滤代码/URL/占位符。"""

    body = str(text or "")
    candidates: list[str] = []
    for match in _BACKTICK_RE.finditer(body):
        candidates.append(match.group(1))
    candidates.extend(match.group(0) for match in _BARE_PATH_RE.finditer(body))

    out: dict[str, None] = {}
    for raw in candidates:
        token = raw.strip().strip("`'\"()[]<>,，。；;")
        if not token or len(token) > 240:
            continue
        if _normalize_path_candidate(token):
            out.setdefault(token, None)
    return tuple(out)


_PATH_LINE_SUFFIX = re.compile(r":\d+(?:-\d+)?$")


def _normalize_path_candidate(token: str) -> Optional[str]:
    """判断一个 token 是否像仓库相对路径；是则返回归一化形式。"""

    text = _PATH_LINE_SUFFIX.sub("", token.strip())
    if not text or " " in text:
        return None
    lowered = text.lower()
    if lowered.startswith(("http://", "https://", "ws://", "wss://", "file://")):
        return None
    if lowered.startswith(("ev-", "run-", "card-", "sess-", "wk_")):
        return None
    if _CODE_LIKE.match(text):
        return None
    if "=" in text or text.startswith(("-", "+", "@")) or text.endswith(("(", ")", ":", ",")):
        return None
    if "\\" not in text and "/" not in text:
        return None
    normalized = text.replace("\\", "/").lstrip("./")
    if normalized in {"", ".", ".."}:
        return None
    return normalized


def _matches_known(ref: str, known: Iterable[str]) -> bool:
    target = ref.replace("\\", "/").lstrip("./")
    for raw in known:
        candidate = str(raw or "").replace("\\", "/").lstrip("./")
        if not candidate:
            continue
        if target == candidate or target.endswith("/" + candidate) or candidate.endswith("/" + target):
            return True
    return False


@dataclass(frozen=True)
class GateViolation:
    code: str
    ref: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "ref": self.ref, "message": self.message}


@dataclass(frozen=True)
class GateResult:
    ok: bool
    code: str = ""
    evidence_refs: tuple[str, ...] = ()
    path_refs: tuple[str, ...] = ()
    violations: tuple[GateViolation, ...] = ()
    warnings: tuple[GateViolation, ...] = ()
    retry_prompt: str = ""
    checked_evidence: int = 0
    checked_paths: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "code": self.code,
            "evidence_refs": list(self.evidence_refs),
            "path_refs": list(self.path_refs),
            "violations": [v.to_dict() for v in self.violations],
            "warnings": [w.to_dict() for w in self.warnings],
            "retry_prompt": self.retry_prompt,
            "checked_evidence": self.checked_evidence,
            "checked_paths": self.checked_paths,
        }


class AntiFabricationGate:
    """对总控回复做 ``ev-*`` 与文件路径的真实性核验（只读）。"""

    def __init__(self, db: Any) -> None:
        self._db = db

    # ------------------------------------------------------------------ 核验
    def check(
        self,
        *,
        session_id: str,
        text: Any,
        run_id: str = "",
        require_citations: bool = False,
        known_paths: Optional[Sequence[str]] = None,
    ) -> GateResult:
        body = str(text or "")
        evidence_refs = extract_evidence_refs(body)
        path_refs = extract_path_refs(body)

        evidence_rows = self._db.list_evidence(session_id, limit=5_000) if session_id else []
        known_evidence = {str(row.get("id") or "") for row in evidence_rows if row.get("id")}
        evidence_paths = {
            str(path)
            for row in evidence_rows
            for path in (row.get("files_touched") or [])
            if str(path).strip()
        }
        anchors = self._db.list_anchors(session_id, limit=5_000) if session_id else []
        anchor_status = {
            str(anchor.get("target_path") or ""): str(anchor.get("status") or "")
            for anchor in anchors
            if str(anchor.get("target_path") or "").strip()
        }
        read_paths = set(anchor_status) | evidence_paths | {str(p) for p in (known_paths or []) if str(p).strip()}

        violations: list[GateViolation] = []
        warnings: list[GateViolation] = []
        unknown_evidence: list[str] = []
        for ref in evidence_refs:
            if ref not in known_evidence:
                unknown_evidence.append(ref)
                violations.append(
                    GateViolation(
                        code=FABRICATED_EVIDENCE,
                        ref=ref,
                        message=f"证据编号 {ref} 不在本会话 evidence_records 中（未实测）",
                    )
                )
        if require_citations and not evidence_refs and not violations:
            violations.append(
                GateViolation(
                    code=MISSING_CITATIONS,
                    ref="",
                    message="本模式要求给出实测证据编号（ev-*），当前回复没有任何引用",
                )
            )

        for ref in path_refs:
            normalized = _normalize_path_candidate(ref)
            if normalized is None:
                continue
            if not _matches_known(normalized, read_paths):
                warnings.append(
                    GateViolation(
                        code=UNREAD_PATH,
                        ref=ref,
                        message=f"路径 {ref} 本会话未读过（context_anchors 无记录），请核实后再断言",
                    )
                )
                continue
            for known, status in anchor_status.items():
                if _matches_known(normalized, [known]) and status and status != "fresh":
                    warnings.append(
                        GateViolation(
                            code=STALE_PATH,
                            ref=ref,
                            message=f"路径 {ref} 的锚点状态为 {status}，引用前需重新读取",
                        )
                    )
                    break

        if not evidence_refs and any(hint in body.lower() for hint in _UNVERIFIED_CLAIM_HINTS):
            warnings.append(
                GateViolation(
                    code="UNVERIFIED_CLAIM",
                    ref="",
                    message="回复含「通过/已完成」类断言但没有 ev-* 证据编号",
                )
            )

        code = FABRICATED_EVIDENCE if unknown_evidence else (violations[0].code if violations else "")
        retry_prompt = self._retry_prompt(unknown_evidence, violations) if violations else ""
        return GateResult(
            ok=not violations,
            code=code,
            evidence_refs=evidence_refs,
            path_refs=path_refs,
            violations=tuple(violations),
            warnings=tuple(warnings),
            retry_prompt=retry_prompt,
            checked_evidence=len(evidence_refs),
            checked_paths=len(path_refs),
        )

    @staticmethod
    def _retry_prompt(unknown_evidence: Sequence[str], violations: Sequence[GateViolation]) -> str:
        lines = ["[anti-fabrication gate] 你的回复未通过证据核验，不能直接发出。"]
        if unknown_evidence:
            lines.append("不存在的证据编号：" + "、".join(unknown_evidence) + "。")
            lines.append(
                "ev-* 必须来自本会话真实执行落库的 evidence_records。"
                "请先补调工具（run_command / read_file / devswarm_status / researcher）产出真实证据，"
                "或删除这些引用后重新提交。禁止编造编号、通过数或测试输出。"
            )
        for violation in violations:
            if violation.code == MISSING_CITATIONS:
                lines.append(violation.message + "。请补充真实命令输出对应的 ev-* 编号。")
        return "\n".join(lines)
