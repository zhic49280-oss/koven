"""无感自进化后台引擎（P4-07）。

三个子模块：

- :mod:`.friction_detector`：零 LLM 本地摩擦信号聚合；
- :mod:`.proposal_engine`：达阈值才异步调用一次轻量模型生成提案；
- :mod:`.proposals` / :mod:`.targets` / :mod:`.diffs`：硬边界、Diff 应用与
  ``base_sha256`` 乐观锁 apply / rollback。
"""

from __future__ import annotations

from .friction_detector import FrictionDetector
from .proposal_engine import DEFAULT_THRESHOLD, ProposalEngine
from .proposals import (
    apply_proposal,
    create_proposal,
    dismiss_proposal,
    get_proposal,
    list_proposals,
    rollback_proposal,
)
from .targets import EvolutionError, validate_target_path

__all__ = [
    "DEFAULT_THRESHOLD",
    "EvolutionError",
    "FrictionDetector",
    "ProposalEngine",
    "apply_proposal",
    "create_proposal",
    "dismiss_proposal",
    "get_proposal",
    "list_proposals",
    "rollback_proposal",
    "validate_target_path",
]
