"""测试环境隔离（全局 autouse，无需每个用例自己设置）。

**为什么需要**：`AppPaths` 在未设置 `DEV_SWARM_HOME` 时会落到真实的
`%LOCALAPPDATA%\\DevSwarmDesktop`。并发跑多个 worktree 的测试时，它们会
命中**同一个真实库**，于是出现"分支 A 把库迁到 v7、分支 B 代码只认 v6 →
`SchemaVersionError`"这种**与环境有关的假失败**（2026-12-02 实际发生过）。

本文件在收集阶段就把 `DEV_SWARM_HOME` 指到仓库内的 `.tmp/pytest-home-<pid>`，
并保证与生产目录零接触；用例自己用 monkeypatch 覆盖仍然优先。
"""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SCRATCH = _REPO_ROOT / ".tmp"
_SCRATCH.mkdir(parents=True, exist_ok=True)

if not os.environ.get("DEV_SWARM_HOME"):
    os.environ["DEV_SWARM_HOME"] = tempfile.mkdtemp(prefix="pytest-home-", dir=str(_SCRATCH))


def pytest_sessionfinish(session, exitstatus):  # noqa: ARG001 - pytest hook signature
    """收尾清掉本进程的隔离目录，避免 `.tmp` 越积越多。"""
    root = os.environ.get("DEV_SWARM_HOME", "")
    if root and str(_SCRATCH) in root and os.path.isdir(root):
        shutil.rmtree(root, ignore_errors=True)
