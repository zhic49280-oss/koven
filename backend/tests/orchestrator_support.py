"""P3-04 编排测试共用夹具（不是测试模块，pytest 不会收集）。

提供：

- :func:`open_db`：在 caller 指定的短路径下打开真 ``SwarmDB``（绝不写用户目录）；
- :func:`make_project_session`：建项目 + SwarmSession；
- :func:`make_orchestrator`：用**生产** ``WorkerTaskSpec`` 组装 spec 的编排器；
- :class:`ScriptedBrain`：总控模型流的脚本替身（按轮次返回 chunk 列表）；
- :func:`build_partial_db`：构造旧版本 schema（用于迁移回归）。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, Optional, Sequence

from dev_swarm.core.db import SwarmDB
from dev_swarm.core.migrations import MIGRATIONS, split_sql_statements
from dev_swarm.core.orchestrator import DevSwarmOrchestrator
from dev_swarm.runtime.controller_loop import ControllerChunk
from dev_swarm.runtime.interfaces import WorkerTaskSpec
from dev_swarm.storage.paths import AppPaths


def open_db(home: Path) -> SwarmDB:
    home.mkdir(parents=True, exist_ok=True)
    return SwarmDB(AppPaths(str(home)).db_path)


def make_project_session(db: SwarmDB, root: Path, *, title: str = "p3-04", workspace_mode: str = "plain") -> dict[str, Any]:
    root.mkdir(parents=True, exist_ok=True)
    project = db.create_project(name=root.name or "p304", root_path=str(root))
    session = db.create_session(
        project_id=str(project["id"]),
        title=title,
        workspace_mode=workspace_mode,
        base_branch="main",
    )
    return {"project": project, "session": session}


def make_orchestrator(
    db: SwarmDB,
    runtime: Any,
    *,
    home: Path,
    repo_root: str = "",
    config: Optional[Mapping[str, Any]] = None,
    role_routing: Optional[Mapping[str, Mapping[str, str]]] = None,
    **kwargs: Any,
) -> DevSwarmOrchestrator:
    """生产协议 spec 工厂：所有关键字都直接落进 :class:`WorkerTaskSpec`。"""

    def spec_factory(**spec_kwargs: Any) -> WorkerTaskSpec:
        return WorkerTaskSpec(**spec_kwargs)

    return DevSwarmOrchestrator(
        db,
        runtime=runtime,
        paths=AppPaths(str(home), create=False),
        spec_factory=spec_factory,
        config=config,
        role_routing=role_routing,
        repo_root=repo_root,
        **kwargs,
    )


class ScriptedBrain:
    """按轮次返回脚本化 chunk 的总控模型流（记录真实入参）。"""

    def __init__(self, rounds: Sequence[Sequence[Any]]) -> None:
        self.rounds = [list(round_chunks) for round_chunks in rounds]
        self.calls: list[dict[str, Any]] = []

    async def stream(self, *, session_id: str, messages: Sequence[Mapping[str, Any]], tools: Sequence[Mapping[str, Any]]):
        index = len(self.calls)
        self.calls.append(
            {
                "session_id": session_id,
                "messages": [dict(m) for m in messages],
                "tools": [dict(t) for t in tools],
            }
        )
        chunks = self.rounds[index] if index < len(self.rounds) else [ControllerChunk(text="（脚本已耗尽）")]
        for chunk in chunks:
            yield chunk if isinstance(chunk, ControllerChunk) else ControllerChunk(**dict(chunk))


def build_partial_db(path: Path, *, up_to: int = 5) -> None:
    """把库建到 ``up_to`` 版本（模拟旧库），并写入版本记录。"""

    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            "version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at REAL NOT NULL)"
        )
        for version, sql, description in MIGRATIONS:
            if version > up_to:
                break
            for statement in split_sql_statements(sql):
                conn.execute(statement)
            conn.execute(
                "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                (version, description, 0.0),
            )
        conn.execute("COMMIT")
    finally:
        conn.close()
