"""静态 7 角色注册表：角色身份、边界、能力组与阶段技能路由。

这是「角色」的唯一事实源（docs/ARCHITECTURE.md §5.1）：工具权限矩阵由
``runtime/tool_sandbox.py`` 依据 :attr:`RoleSpec.desired_toolsets` 与运行时可用
能力组求交后硬裁切；本模块只声明角色期望，不持有任何宿主工具集词典。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Optional

from ..core.protocols import ToolsetProvider


@dataclass(frozen=True)
class RoleSpec:
    id: str
    title: str
    badge: str
    aux_task_key: str
    description: str
    desired_toolsets: tuple[str, ...]
    stateless: bool
    default_skills: tuple[str, ...]
    rejection_skills: tuple[str, ...]
    boundaries: str
    # 该角色 worker 上下文字符预算；None 表示使用 skill_loader.DEFAULT_MAX_CHARS 兜底。
    max_context_chars: Optional[int] = None


BUILT_IN_ROLES: dict[str, RoleSpec] = {
    "architect": RoleSpec(
        id="architect",
        title="架构师 / 大脑",
        badge="A",
        aux_task_key="koven_architect",
        description="负责需求对齐、任务拆解、接口契约锁定、目录分工与最终验收。",
        desired_toolsets=("file", "web"),
        stateless=False,
        default_skills=("architect/writing-plans.md",),
        rejection_skills=(),
        boundaries=(
            "You are the tech lead and coordinator. Focus on architecture, contracts, "
            "explicit file ownership, and acceptance criteria rather than writing bulk feature code."
        ),
    ),
    "researcher": RoleSpec(
        id="researcher",
        title="代码侦察员",
        badge="R",
        aux_task_key="koven_researcher",
        description="只读权限，负责摸清现有仓库结构、调用链路、依赖与迁移风险。",
        desired_toolsets=("file", "web", "koven"),
        stateless=True,
        default_skills=("researcher/repo-recon.md",),
        rejection_skills=(),
        boundaries=(
            "READ-ONLY RECONNAISSANCE ONLY. Do NOT modify source files, create branches, "
            "or propose unverified paths. Cite exact file paths and line numbers."
        ),
    ),
    "frontend": RoleSpec(
        id="frontend",
        title="UI / 前端工程师",
        badge="F",
        aux_task_key="koven_frontend",
        description="按锁定契约开发界面组件与可交互原型，兼顾视觉质感与响应式布局。",
        desired_toolsets=("file", "terminal", "browser", "web", "koven"),
        stateless=True,
        default_skills=("frontend/frontend-design.md",),
        rejection_skills=("shared/systematic-debugging.md", "shared/receiving-code-review.md"),
        boundaries=(
            "Modify ONLY files within your assigned frontend ownership paths. Follow the locked API "
            "contract strictly; if a contract gap blocks you, stop and report it instead of guessing backend fields."
        ),
    ),
    "backend": RoleSpec(
        id="backend",
        title="后端 / 数据工程师",
        badge="B",
        aux_task_key="koven_backend",
        description="按测试驱动开发纪律实现服务端接口、数据逻辑与单元验证。",
        desired_toolsets=("file", "terminal", "web", "koven"),
        stateless=True,
        default_skills=("backend/tdd.md",),
        rejection_skills=("shared/systematic-debugging.md", "shared/receiving-code-review.md"),
        boundaries=(
            "Modify ONLY files within your assigned backend ownership paths. Implement the locked API "
            "contract verbatim (fields, status codes, errors) and prove behavior with tests."
        ),
    ),
    "security": RoleSpec(
        id="security",
        title="安全审计员",
        badge="S",
        aux_task_key="koven_security",
        description="只读权限，负责密钥/PIN/签名安全、鉴权边界、注入/XSS/SSRF、依赖与配置风险审计（P0–P3 分级）。",
        desired_toolsets=("file", "web", "koven"),
        stateless=True,
        default_skills=("security/security-audit.md",),
        rejection_skills=(),
        boundaries=(
            "READ-ONLY SECURITY AUDIT ONLY. Do NOT modify source files, run destructive commands, "
            "or fabricate findings. Cite exact file:line evidence, attack path, and P0–P3 severity."
        ),
    ),
    "docs": RoleSpec(
        id="docs",
        title="文档工程师",
        badge="D",
        aux_task_key="koven_docs",
        description="负责 README、API 文档、架构说明、变更日志与交接文档编写，严格核验路径、符号与命令。",
        desired_toolsets=("file", "web", "koven"),
        stateless=True,
        default_skills=("docs/technical-docs.md",),
        rejection_skills=("shared/receiving-code-review.md",),
        boundaries=(
            "Modify ONLY documentation files within your assigned ownership paths (Markdown/docs). "
            "Do NOT alter application source code; verify every file path, symbol name, and command before documenting."
        ),
    ),
    "verifier": RoleSpec(
        id="verifier",
        title="对抗式审查测试",
        badge="V",
        aux_task_key="koven_verifier",
        description="以独立白纸视角执行代码审查与真实运行测试，不通过则带证据打回原任务重修。",
        desired_toolsets=("file", "terminal", "browser", "web", "koven"),
        stateless=True,
        default_skills=("verifier/verification-before-completion.md",),
        rejection_skills=(),
        boundaries=(
            "ADVERSARIAL QA MODE: assume bugs or contract drift exist until disproved by fresh command "
            "output or browser evidence. Do NOT silently fix code yourself—list exact reproduction steps, "
            "file paths, and failing checks so the owning developer card fixes them."
        ),
    ),
}

AUXILIARY_TASK_SPECS: tuple[dict[str, object], ...] = tuple(
    {
        "key": role.aux_task_key,
        "display_name": f"Koven · {role.title}",
        "description": role.description,
        "defaults": {"provider": "auto", "model": "", "timeout": 180},
    }
    for role in BUILT_IN_ROLES.values()
)

# 静态安全红线（不可被用户 RoleProfile 覆写）：这三个角色物理上不得持有写/删/执行类工具。
# P3-06 的 ToolSandbox 与 P2 的 RoleProfile 合并器必须读取本常量做硬裁切；
# 注册表层同时保证它们不获得 terminal / browser 能力组。
WRITE_FORBIDDEN_ROLE_IDS: tuple[str, ...] = ("architect", "researcher", "security")
# 写/删/执行能力所在的运行时能力组；只读角色永远拿不到。
_EXEC_TOOLSETS = frozenset({"terminal", "browser"})

# ---------------------------------------------------------------------------
# 能力组 → 具体工具名（ToolSandbox 的补充白名单）
# ---------------------------------------------------------------------------
#: ``web`` 能力组的模型可见工具名。
#: 只有 ``web_extract`` 这一个抓取工具；历史名 ``web_fetch`` 不再登记（它只在
#: ``tools.web_tools.execute`` 的入参分派里兼容，旧调用仍会经 ``web_`` 前缀
#: 兜底归入本能力组，不会被放给只读角色）。
WEB_TOOLSET_TOOLS: tuple[str, ...] = (
    "web_search",
    "web_extract",  # 1..5 URL 正文提取（format / char_limit）
)

#: ``browser`` 能力组的模型可见工具名。
#: 这些工具来自内置 browser MCP，工具声明本身是 ``roles=()``（全员可见），
#: 因此必须由本表 + :func:`role_toolsets` 二次裁切，否则 architect 也能直达。
BROWSER_TOOLSET_TOOLS: tuple[str, ...] = (
    "browser_navigate",
    "browser_snapshot",
    "browser_click",
    "browser_type",
    "browser_press",
    "browser_scroll",
    "browser_screenshot",
    "browser_eval",
    "browser_resize",
    "browser_console",
    "browser_wait_for",
    # 兼容 Playwright MCP 的实际命名（与 browser_screenshot 等价）
    "browser_take_screenshot",
    # 旧单入口保留：仍归 browser 能力组，只读角色拿不到
    "browser_exec",
)

#: 能力组 → 工具名。新增能力组时只需在这里登记，ToolSandbox 自动生效。
TOOLSET_TOOL_NAMES: dict[str, tuple[str, ...]] = {
    "web": WEB_TOOLSET_TOOLS,
    "browser": BROWSER_TOOLSET_TOOLS,
}

#: 反向索引：工具名 → 所属能力组（同一工具只允许归属一个能力组）。
TOOL_TOOLSET: dict[str, str] = {
    name: toolset
    for toolset, names in TOOLSET_TOOL_NAMES.items()
    for name in names
}

#: 前缀兜底：MCP 工具可能新增版本（如 browser_hover / browser_wait_for），
#: 未逐一登记时仍按前缀归入能力组，避免 ``browser_*`` 绕过只读红线。
TOOLSET_TOOL_PREFIXES: tuple[tuple[str, str], ...] = (
    ("browser_", "browser"),
    ("web_", "web"),
)


def toolset_for_tool(tool_name: str) -> str:
    """返回工具名所属的能力组；未登记的工具返回空串（不受能力组白名单约束）。"""

    lowered = str(tool_name or "").strip().lower()
    explicit = TOOL_TOOLSET.get(lowered)
    if explicit:
        return explicit
    for prefix, toolset in TOOLSET_TOOL_PREFIXES:
        if lowered.startswith(prefix):
            return toolset
    return ""


def tool_allowed_by_toolsets(tool_name: str, toolsets: Iterable[str]) -> bool:
    """判断 *tool_name* 是否被 *toolsets* 允许。

    - 未登记能力组的工具一律放行，保持既有工具（file / koven 等）行为不变；
    - 已登记的工具必须命中对应能力组，例如 ``browser_*`` 只给声明了 ``browser``
      的角色（frontend / verifier），architect / researcher / security 被
      :func:`role_toolsets` 剥掉 ``browser`` 后自然拿不到。
    """

    required = toolset_for_tool(tool_name)
    if not required:
        return True
    granted = {str(item or "").strip().lower() for item in toolsets}
    return required in granted


def get_role(role_id: str) -> RoleSpec:
    key = str(role_id or "").strip().lower()
    if key not in BUILT_IN_ROLES:
        raise ValueError(f"Unknown koven role: {role_id!r}. Valid: {', '.join(BUILT_IN_ROLES)}")
    return BUILT_IN_ROLES[key]


def role_toolsets(
    role_id: str,
    provider: Optional[ToolsetProvider] = None,
) -> tuple[str, ...]:
    """Return the capability groups *role_id* may use, given a runtime catalog.

    - 排序与取值完全来自 :attr:`RoleSpec.desired_toolsets`，本函数不做任何宿主
      词典展开，也不做「父会话权限」推断；能力组枚举由 *provider*
      （``runtime/tool_sandbox.py``）作为入参提供。
    - :data:`WRITE_FORBIDDEN_ROLE_IDS` 中的角色（architect / researcher / security）
      在此处硬删除 ``terminal`` / ``browser`` 执行能力组：即使 RoleSpec 或用户配置
      误加了它们，也不会下发给模型。
    - *provider* 为 ``None`` 时返回角色声明的完整能力组；提供了 provider 但返回
      空集合时返回 ``()``（显式降级，绝不静默放宽权限）。
    - 永不包含 ``"skills"``：worker 一律不继承全局技能，只用阶段路由的私有技能。
    """
    spec = get_role(role_id)
    desired = tuple(t for t in spec.desired_toolsets if t != "skills")
    if spec.id in WRITE_FORBIDDEN_ROLE_IDS:
        desired = tuple(t for t in desired if t not in _EXEC_TOOLSETS)
    if provider is None:
        return desired

    available = {str(t).strip() for t in provider.available_toolsets(spec.id) if str(t).strip()}
    return tuple(t for t in desired if t in available)


def list_roles_payload(configured_aux: Optional[dict[str, dict]] = None) -> list[dict]:
    """Return UI-friendly description of the 7 built-in roles and stage skill routing."""
    cfg = configured_aux or {}
    out: list[dict] = []
    for role in BUILT_IN_ROLES.values():
        slot = cfg.get(role.aux_task_key) or {}
        if role.id == "frontend":
            routing = {
                "app": ["frontend/frontend-design.md"],
                "prototype": ["frontend/claude-design.md"],
                "rejection": ["shared/systematic-debugging.md", "shared/receiving-code-review.md"],
            }
        elif role.id == "backend":
            routing = {
                "develop": ["backend/tdd.md"],
                "rejection": ["shared/systematic-debugging.md", "shared/receiving-code-review.md"],
            }
        elif role.id == "docs":
            routing = {
                "develop": ["docs/technical-docs.md"],
                "rejection": ["shared/receiving-code-review.md", "docs/technical-docs.md"],
            }
        elif role.id == "verifier":
            routing = {
                "default": ["verifier/verification-before-completion.md"],
                "ui_or_fullstack": [
                    "verifier/verification-before-completion.md",
                    "verifier/dogfood-qa.md",
                ],
            }
        else:
            routing = {"default": list(role.default_skills)}

        out.append(
            {
                "id": role.id,
                "title": role.title,
                "badge": role.badge,
                "aux_task_key": role.aux_task_key,
                "description": role.description,
                "desired_toolsets": list(role.desired_toolsets),
                "stateless": role.stateless,
                "provider": str(slot.get("provider") or ""),
                "model": str(slot.get("model") or ""),
                "skill_routing": routing,
            }
        )
    return out
