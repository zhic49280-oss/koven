"""API 层兼容薄层：所有类型权威定义在 ``dev_swarm/schemas.py``。

为什么不是权威定义：``docs/ARCHITECTURE.md`` §2.1 规定 ``core`` 等下层不得
import ``api``；若把 Pydantic 模型放在本文件，任何需要类型契约的 core/runtime
模块都会触发 ``check_import_layers.py`` 的反向依赖失败。路径调整见
``docs/design/AMENDMENTS.md`` A-003。

本文件只做**显式 re-export**（不使用 ``import *``），供 ``api/routes`` 与
``api/ws`` 使用；新增类型时先改 ``dev_swarm/schemas.py``，再在此登记。
"""

from ..schemas import (
    ACTIVITY_KIND_BY_TOOL,
    ATOMIC_TOOL_NAMES,
    ENUM_NAMES,
    MODEL_NAMES,
    ActivityKind,
    BoardMessage,
    BoardMessageKind,
    Card,
    CardStatus,
    ChatTurn,
    ContextAnchor,
    EvidenceRecord,
    EvolutionProposal,
    MergeQueueItem,
    Project,
    RoleId,
    RoleProfile,
    Run,
    RunMode,
    SessionReference,
    SwarmSession,
    TeamPreset,
    ToolExecutionLog,
    Wave,
    WorkingMemoryItem,
    WorkspaceMode,
    WsEventEnvelope,
    WsEventType,
)

__all__ = [
    "ACTIVITY_KIND_BY_TOOL",
    "ATOMIC_TOOL_NAMES",
    "ENUM_NAMES",
    "MODEL_NAMES",
    "ActivityKind",
    "BoardMessage",
    "BoardMessageKind",
    "Card",
    "CardStatus",
    "ChatTurn",
    "ContextAnchor",
    "EvidenceRecord",
    "EvolutionProposal",
    "MergeQueueItem",
    "Project",
    "RoleId",
    "RoleProfile",
    "Run",
    "RunMode",
    "SessionReference",
    "SwarmSession",
    "TeamPreset",
    "ToolExecutionLog",
    "Wave",
    "WorkingMemoryItem",
    "WorkspaceMode",
    "WsEventEnvelope",
    "WsEventType",
]
