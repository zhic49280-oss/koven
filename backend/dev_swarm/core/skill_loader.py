"""按 (role, stage, ui_mode) 路由私有角色技能，并组装 worker 上下文。

worker 只加载 ``roles/role_skills/`` 下 1–2 个互斥技能，绝不继承全局技能集；
本模块额外注入仓库 ``AGENTS.md``（或 ``CLAUDE.md``）的裁剪摘录，并强制
``len(context) <= max_chars``。字符预算按角色可配（:attr:`RoleSpec.max_context_chars`
或注入的 :class:`~dev_swarm.core.protocols.ContextBudget`），未配置时退回
:data:`DEFAULT_MAX_CHARS`（48,000）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping, Optional

from ..roles.registry import BUILT_IN_ROLES, get_role
from .protocols import ContextBudget, SkillSource

PACKAGE_ROOT = Path(__file__).resolve().parent.parent
ROLE_SKILLS_DIR = PACKAGE_ROOT / "roles" / "role_skills"
# 旧常量名保留：任何角色未声明自身预算时的兜底上限（48k 字符）。
DEFAULT_MAX_CHARS = 48_000


def select_skill_files(
    role_id: str,
    stage: str = "develop",
    ui_mode: str = "app",
) -> list[str]:
    """Select 1–2 non-conflicting private skill files for ``(role_id, stage, ui_mode)``."""
    role = str(role_id or "").strip().lower()
    st = str(stage or "develop").strip().lower()
    ui = str(ui_mode or "app").strip().lower()

    if role == "architect":
        return ["architect/writing-plans.md"]
    if role == "researcher":
        return ["researcher/repo-recon.md"]
    if role == "frontend":
        if st in ("rejection", "debug", "fix"):
            return ["shared/systematic-debugging.md", "shared/receiving-code-review.md"]
        if ui == "prototype":
            return ["frontend/claude-design.md"]
        return ["frontend/frontend-design.md"]
    if role == "backend":
        if st in ("rejection", "debug", "fix"):
            return ["shared/systematic-debugging.md", "shared/receiving-code-review.md"]
        return ["backend/tdd.md"]
    if role == "security":
        return ["security/security-audit.md"]
    if role == "docs":
        if st in ("rejection", "debug", "fix"):
            return ["shared/receiving-code-review.md", "docs/technical-docs.md"]
        return ["docs/technical-docs.md"]
    if role == "verifier":
        if st in ("ui", "fullstack", "ui_or_fullstack") or ui in ("app", "prototype", "ui", "fullstack"):
            return ["verifier/verification-before-completion.md", "verifier/dogfood-qa.md"]
        return ["verifier/verification-before-completion.md"]
    raise ValueError(f"Unsupported role for skill routing: {role_id!r}")


def _clip(text: str, max_len: int, note: str = "\n\n[...truncated to fit context budget...]") -> str:
    if max_len <= 0:
        return ""
    if len(text) <= max_len:
        return text
    if max_len <= len(note):
        return text[:max_len]
    return text[: max_len - len(note)].rstrip() + note


def read_agents_md_excerpt(repo_path: Optional[str], budget_chars: int = 2800) -> str:
    """Read an excerpt of ``AGENTS.md`` (or ``CLAUDE.md``) from *repo_path* if present."""
    if not repo_path:
        return ""
    base = Path(repo_path)
    if not base.is_dir():
        return ""
    for candidate in ("AGENTS.md", "CLAUDE.md"):
        target = base / candidate
        if target.is_file():
            try:
                raw = target.read_text(encoding="utf-8", errors="replace").strip()
            except OSError:
                return ""
            if raw:
                return _clip(raw, budget_chars)
    return ""


def resolve_max_chars(
    role_id: str,
    override: Optional[int] = None,
    *,
    budget: Optional[ContextBudget] = None,
    default: int = DEFAULT_MAX_CHARS,
) -> int:
    """Resolve the context character budget for *role_id*.

    优先级：显式 *override* → 注入的 *budget* 策略 → 角色声明
    （:attr:`RoleSpec.max_context_chars`）→ *default*（:data:`DEFAULT_MAX_CHARS`）。
    """
    if override is not None:
        try:
            val = int(override)
        except (TypeError, ValueError):
            val = 0
        if val > 0:
            return val

    if budget is not None:
        try:
            val = int(budget.max_chars(str(role_id or "")))
        except (TypeError, ValueError, AttributeError):
            val = 0
        if val > 0:
            return val

    spec = BUILT_IN_ROLES.get(str(role_id or "").strip().lower())
    if spec is not None and spec.max_context_chars:
        return int(spec.max_context_chars)
    return max(1, int(default))


def _read_skill_text(rel_path: str, source: Optional[SkillSource] = None) -> str:
    if source is not None:
        return str(source.read_text(rel_path) or "").strip()
    full = ROLE_SKILLS_DIR / rel_path
    if not full.is_file():
        return ""
    return full.read_text(encoding="utf-8", errors="replace").strip()


def build_worker_context(
    role: str,
    stage: str = "develop",
    ui_mode: str = "app",
    card: Optional[Mapping[str, Any]] = None,
    contract_md: str = "",
    repo_path: Optional[str] = None,
    max_chars: Optional[int] = None,
    recent_messages: Optional[list[Mapping[str, Any]]] = None,
    skill_source: Optional[SkillSource] = None,
    budget: Optional[ContextBudget] = None,
) -> str:
    """Assemble the complete worker ``context`` payload within the resolved char budget."""
    spec = get_role(role)
    card_dict = dict(card or {})
    ownership = card_dict.get("ownership") or []
    if isinstance(ownership, str):
        ownership_str = ownership
    else:
        ownership_str = ", ".join(str(p) for p in ownership) or "(explicitly scoped by architect)"

    rejection_note = str(card_dict.get("last_rejection_reason") or "").strip()
    header_lines = [
        f"## Dev Swarm Assignment — [{spec.badge}] {spec.title} ({spec.id})",
            f"- **Card ID**: {card_dict.get('id', 'N/A')}",
            f"- **Title**: {card_dict.get('title', 'N/A')}",
            f"- **Wave**: {card_dict.get('wave', 1)} | **Stage**: {stage} | **Attempt**: {card_dict.get('attempt', 1)}",
            f"- **Owned Paths (ONLY modify these files)**: {ownership_str}",
            f"- **Role Boundary**: {spec.boundaries}",
            "- **Team Collaboration Protocol**: Use `devswarm_post_message(to_role=..., kind=..., content=...)` to post real-time findings, interface questions, handoffs, or review feedback to `@architect`, `@frontend`, `@backend`, `@researcher`, `@security`, `@docs`, `@verifier`, or `@all` on the shared team board. You may also call `devswarm_status` to inspect current board messages and card states. Never call coordinator-only `devswarm_*` orchestration tools.",
                        "- **Environment Protocol**: 禁止自行安装依赖、探测包管理器或改写 DoD 命令；DoD 命令按卡片原文逐字执行。若命令本身不可用，直接回复 `BLOCKED: <原因>`，不要尝试 `pip install` / `py -0p` 这类环境试探。",
            "- **Blocker Protocol**: You have NO `clarify` tool. If blocked by missing info/secrets or an unresolvable contract gap, stop immediately and state `BLOCKED: <concrete reason>` in your final response.",
            (
                "- **Delivery Protocol (evidence gate)**: always `read_file` a target before "
                "`write_file`/`edit_file` (an unread write is rejected). Run every DoD command "
                "with `run_command` (each success returns an `ev-*` id). Finish by calling "
                "`devswarm_submit_card_result(status=..., summary=..., evidence_ids=[...])`; a "
                "`done` claim without real `ev-*` ids is bounced back to `blocked`."
            ),
            (
                "- **Verifier Protocol**: you are read-only; re-run the DoD commands yourself "
                "to produce your own `ev-*` ids, never cite the developer's ids, and answer with "
                "`APPROVE` or `REJECT: <reason>` before submitting your card result."
                if spec.id == "verifier"
                else ""
            ),
            (f"- **Previous Rejection Feedback (MUST verify and fix)**:\n{rejection_note}" if rejection_note else ""),
    ]
    card_header = "\n".join(line for line in header_lines if line).strip()

    # Reserve priority budget for Card Header, Contract, and AGENTS.md before loading skills.
    hard_cap = max(1000, int(resolve_max_chars(spec.id, max_chars, budget=budget)))
    # 打回反馈（Previous Rejection Feedback）在 header 末尾，按比例裁剪会先把它切掉——
    # 而那正是成员必须修的东西。所以把它从 header 里拆出来，单独保留、绝不裁剪。
    rejection_block = (
        f"- **Previous Rejection Feedback (MUST verify and fix)**:\n{rejection_note}"
        if rejection_note
        else ""
    )
    header_core = card_header
    if rejection_block and rejection_block in header_core:
        header_core = header_core.replace(rejection_block, "").strip()
    header_budget = max(400, hard_cap // 3 - len(rejection_block))
    header_text = _clip(header_core, min(len(header_core), header_budget))
    if rejection_block:
        header_text = f"{header_text}\n\n{rejection_block}"
    sections: list[str] = [header_text]
    used = len(sections[0]) + 4

    contract_clean = str(contract_md or "").strip()
    if contract_clean and used < hard_cap - 400:
        contract_budget = min(6500, max(1200, (hard_cap - used) // 3))
        contract_block = "## Locked Interface Contract & Ownership\n\n" + _clip(contract_clean, contract_budget)
        sections.append(contract_block)
        used += len(contract_block) + 4

    agents_excerpt = read_agents_md_excerpt(repo_path, budget_chars=min(2500, max(0, (hard_cap - used) // 4)))
    if agents_excerpt and used < hard_cap - 400:
        agents_block = "## Repository Rules (AGENTS.md Excerpt)\n\n" + agents_excerpt
        sections.append(agents_block)
        used += len(agents_block) + 4

    if recent_messages and used < hard_cap - 400:
        lines: list[str] = []
        for msg in recent_messages[-8:]:
            if not isinstance(msg, Mapping):
                continue
            author = str(msg.get("author") or "team").strip()
            body = str(msg.get("body") or "").strip().replace("\n", " ")
            if not body:
                continue
            lines.append(f"- **@{author}**: {_clip(body, 200, '...')}")
        if lines:
            team_budget = min(1500, max(300, (hard_cap - used) // 5))
            team_block = "## Team Discussion Context (Recent Handoffs & Decisions)\n\n" + _clip("\n".join(lines), team_budget)
            sections.append(team_block)
            used += len(team_block) + 4

    skill_files = select_skill_files(spec.id, stage=stage, ui_mode=ui_mode)
    remaining = hard_cap - used - 64
    if skill_files and remaining > 300:
        per_skill = max(300, remaining // len(skill_files))
        skill_parts: list[str] = []
        for idx, rel in enumerate(skill_files):
            body = _read_skill_text(rel, skill_source)
            if not body:
                continue
            # Give any leftover budget from earlier shorter skills to subsequent skills
            skills_left = len(skill_files) - idx
            current_budget = max(per_skill, (remaining - sum(len(p) + 12 for p in skill_parts)) // max(1, skills_left))
            clipped = _clip(body, current_budget - 40)
            skill_parts.append(f"### Private Role Skill: `{rel}`\n\n{clipped}")
        if skill_parts:
            sections.append("## Loaded Role Skills (Private — 0 Global Skills Inherited)\n\n" + "\n\n".join(skill_parts))

    combined = "\n\n".join(sections)
    return _clip(combined, hard_cap)
