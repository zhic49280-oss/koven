"""7 个内置角色、角色能力组声明与阶段技能路由（归 core 层，见 ARCHITECTURE §2）。

对外只暴露声明式数据与纯函数；工具权限硬裁切由 ``runtime/tool_sandbox.py`` 完成。
"""

from .registry import (
    AUXILIARY_TASK_SPECS,
    BUILT_IN_ROLES,
    WRITE_FORBIDDEN_ROLE_IDS,
    RoleSpec,
    get_role,
    list_roles_payload,
    role_toolsets,
)

__all__ = [
    "AUXILIARY_TASK_SPECS",
    "BUILT_IN_ROLES",
    "WRITE_FORBIDDEN_ROLE_IDS",
    "RoleSpec",
    "get_role",
    "list_roles_payload",
    "role_toolsets",
]
