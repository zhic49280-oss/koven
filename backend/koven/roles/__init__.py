"""7 个内置角色、角色能力组声明与阶段技能路由（归 core 层，见 ARCHITECTURE §2）。

对外只暴露声明式数据与纯函数；工具权限硬裁切由 ``runtime/tool_sandbox.py`` 完成。
P3-01 起，运行期的模型/预算配置由 :mod:`koven.roles.profiles` 统一管理
（``architect`` 与其余 6 个角色同构、同存储、同校验）。
"""

from .profiles import (
    CONFIG_FILENAME,
    ROLE_ORDER,
    WRITE_FORBIDDEN_ROLES,
    RolePolicyError,
    RoleProfile,
    RoleProfileStore,
    all_default_profiles,
    default_profile,
    validate_tool_overrides,
)
from .registry import (
    AUXILIARY_TASK_SPECS,
    BUILT_IN_ROLES,
    WRITE_FORBIDDEN_ROLE_IDS,
    RoleSpec,
    get_role,
    list_roles_payload,
    role_toolsets,
)
from .team_presets import BUILT_IN_TEAM_PRESETS, TeamPreset, apply as apply_team_preset
from .team import RUNTIME_NOTE, TeamMemberStore

__all__ = [
    "AUXILIARY_TASK_SPECS",
    "BUILT_IN_ROLES",
    "BUILT_IN_TEAM_PRESETS",
    "CONFIG_FILENAME",
    "ROLE_ORDER",
    "RUNTIME_NOTE",
    "TeamMemberStore",
    "WRITE_FORBIDDEN_ROLES",
    "WRITE_FORBIDDEN_ROLE_IDS",
    "RolePolicyError",
    "RoleProfile",
    "RoleProfileStore",
    "RoleSpec",
    "TeamPreset",
    "all_default_profiles",
    "apply_team_preset",
    "default_profile",
    "get_role",
    "list_roles_payload",
    "role_toolsets",
    "validate_tool_overrides",
]
