"""回归审计：工具注册表 + chat 上下文预算 + 压缩保留窗口。

本文件只做**只读回归**，不修改任何生产行为；针对三处容易在近期改动中
被悄悄弄坏的接缝：

1. chat 会话下发给模型的工具集（旧别名 ``web_fetch`` 必须已不在注册表）；
2. ``build_system_prompt`` 的 system prompt 预算：AGENTS.md 超长时必须带
   截断标记，且总长度不得超过 ``DEFAULT_PROMPT_MAX_CHARS``；
3. 记忆折叠（``MemoryCompactor``）触发后，最近 N 轮必须保持未压缩。

测试使用真实 ``SwarmDB`` / 真实 ``chat_turns``，唯一替身是临时目录。
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest

from koven.api.swarm_service import (
    CHAT_BEHAVIOR_RULES,
    CHAT_HISTORY_TURNS,
    CHAT_PROJECT_MAX_CHARS,
    compose_chat_system_prompt,
    CHAT_IDENTITY_MAX_CHARS,
    SwarmService,
    build_chat_system_prompt,
)
from koven.core.db import SwarmDB
from koven.core.memory_compactor import MemoryCompactor
from koven.harness import tools as harness_tools
from koven.harness.loop import DEFAULT_PROMPT_MAX_CHARS, build_system_prompt
from koven.harness.types import RunPolicy
from koven.schemas import ACTIVITY_KIND_BY_TOOL
from koven.storage.paths import AppPaths
from koven.tools.base import TOOL_ACTIVITY

#: ``build_system_prompt`` 的截断标记（行为契约，不从私有常量导入）。
BUDGET_MARKER = "truncated to fit prompt budget"
#: ``read_agents_md`` 单文件截断标记。
FILE_MARKER = "（已截断）"


# ---------------------------------------------------------------------------
# 真实 DB fixture：home / workspace / project / session
# ---------------------------------------------------------------------------


@pytest.fixture()
def chat_env(tmp_path: Path) -> Iterator[SimpleNamespace]:
    home = tmp_path / "home"
    home.mkdir()
    workspace = tmp_path / "ws"
    workspace.mkdir()
    paths = AppPaths(str(home))
    db = SwarmDB(paths.db_path)
    project = db.create_project(
        name="context-regression",
        root_path=str(workspace),
        vcs_type="plain",
        default_dod_commands=[],
    )
    session = db.create_session(
        project_id=str(project["id"]),
        title="context-regression",
        workspace_mode="plain",
        workspace_path=str(workspace),
        worktree_path=str(workspace),
    )
    try:
        yield SimpleNamespace(
            paths=paths,
            db=db,
            workspace=workspace,
            session=db.get_session(str(session["id"])) or {},
        )
    finally:
        db.close()


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _seed_turns(env: SimpleNamespace, count: int) -> None:
    for index in range(count):
        env.db.add_chat_turn(
            session_id=str(env.session["id"]),
            role="user" if index % 2 == 0 else "assistant",
            content=f"turn-{index:02d} " + ("payload " * 8),
        )


# ---------------------------------------------------------------------------
# 1. 工具注册表：chat 工具集非空 + web_fetch 已下线
# ---------------------------------------------------------------------------


def test_registry_has_no_web_fetch_alias_and_chat_tools_are_complete() -> None:
    names = set(harness_tools.REGISTRY)
    # 21 → 22：新增 image_generate（只在 collab/goal/batch 下发，不进 chat 预算）。
    assert len(names) == 22, f"注册表数量变了：{len(names)}"
    assert "image_generate" in names
    assert "web_fetch" not in names
    assert all(spec.name != "web_fetch" for spec in harness_tools.all_specs())
    # 旧别名只在 web_tools.execute 的入参分派里兼容，不进任何映射表。
    assert "web_fetch" not in TOOL_ACTIVITY
    assert "web_fetch" not in ACTIVITY_KIND_BY_TOOL

    chat_names = set(harness_tools.select_tool_names("main", "chat"))
    assert chat_names, "chat 策略下发工具集为空"
    assert {"read_file", "list_dir", "search_code", "run_command"} <= chat_names
    assert {"web_search", "web_extract"} <= chat_names
    assert "memory" in chat_names
    assert "koven_delegate" in chat_names

    # 每个下发工具都能生成 OpenAI schema，且动画类型来自唯一映射表。
    for name in sorted(chat_names):
        schema = harness_tools.to_openai_schema(name)
        assert schema["type"] == "function"
        assert schema["function"]["name"] == name
        binding = harness_tools.require_tool(name)
        assert binding.activity == TOOL_ACTIVITY[name]

    # delete_file 仍按 spec.roles 只给 frontend/backend；chat(main) 拿不到。
    assert "delete_file" not in chat_names


def test_chat_policy_selects_read_file_and_run_command(chat_env: SimpleNamespace) -> None:
    service = SwarmService(chat_env.paths, db=chat_env.db)
    policy = service._chat_policy(chat_env.session)

    assert isinstance(policy, RunPolicy)
    assert policy.role == "main" and policy.mode == "chat"
    assert policy.tools == frozenset()  # 空 = 不额外收窄，由角色/模式规则决定

    selected = set(
        harness_tools.select_tool_names(
            policy.role, policy.mode, allowed=policy.tools or None
        )
    )
    assert selected, "chat RunPolicy 选出的工具集为空"
    assert {"read_file", "run_command", "web_extract"} <= selected


# ---------------------------------------------------------------------------
# 2. system prompt 预算：AGENTS.md 超长 → 截断标记 + 不超总预算
# ---------------------------------------------------------------------------


def test_oversized_agents_md_is_truncated_with_budget_marker(chat_env: SimpleNamespace) -> None:
    identity = "A" * (CHAT_IDENTITY_MAX_CHARS + 500)
    project = "B" * (CHAT_PROJECT_MAX_CHARS + 500)
    _write(Path(chat_env.paths.root) / "AGENTS.md", identity)
    _write(Path(chat_env.workspace) / "AGENTS.md", project)

    composed = build_chat_system_prompt(
        home_root=chat_env.paths.root, workspace_path=str(chat_env.workspace)
    )
    # 第一层：单文件读取上限截断，两份都带标记。
    assert composed.count(FILE_MARKER) == 2
    # 2026-12-04 起 compose 会把身份/项目裁到 harness 角色段预算内（约 4k），
    # 因此这里不再要求「超过 1/3 总预算」；关键是行为约束不能被裁掉。
    assert len(composed) <= 4200

    policy = RunPolicy(role="main", mode="chat", system_prompt=composed)
    built = build_system_prompt(policy)

    # 总预算硬上限，且固定行为约束必须完整保留（P1 回归）。
    assert len(built) <= DEFAULT_PROMPT_MAX_CHARS
    assert "## 行为约束" in built
    assert "不伪造未实际执行的结果" in built
    # 身份段被截到预算内，原始 8.5k 个 A 不可能整段进入 prompt。
    assert built.count("A") < len(identity)


def test_short_agents_md_prompt_fits_without_budget_marker(chat_env: SimpleNamespace) -> None:
    _write(Path(chat_env.paths.root) / "AGENTS.md", "# identity\n\n- be concise\n")
    _write(Path(chat_env.workspace) / "AGENTS.md", "# project\n\n- pytest only\n")

    composed = build_chat_system_prompt(
        home_root=chat_env.paths.root, workspace_path=str(chat_env.workspace)
    )
    built = build_system_prompt(RunPolicy(role="main", mode="chat", system_prompt=composed))

    assert len(built) <= DEFAULT_PROMPT_MAX_CHARS
    assert BUDGET_MARKER not in built
    assert CHAT_BEHAVIOR_RULES in built
    assert "be concise" in built and "pytest only" in built


def test_build_system_prompt_respects_explicit_max_chars() -> None:
    policy = RunPolicy(
        role="main", mode="chat", system_prompt="X" * 50_000
    )
    built = build_system_prompt(policy, max_chars=1_500)

    assert len(built) <= 1_500
    assert BUDGET_MARKER in built


# ---------------------------------------------------------------------------
# 3. 历史预算：chat 只回填最近 CHAT_HISTORY_TURNS 轮（按条数，不按 token）
# ---------------------------------------------------------------------------


def test_chat_history_keeps_only_recent_turns(chat_env: SimpleNamespace) -> None:
    _seed_turns(chat_env, CHAT_HISTORY_TURNS + 5)
    service = SwarmService(chat_env.paths, db=chat_env.db)

    messages = service._chat_history(str(chat_env.session["id"]))

    assert len(messages) == CHAT_HISTORY_TURNS
    assert messages[-1]["content"].startswith(f"turn-{CHAT_HISTORY_TURNS + 4:02d}")
    assert all("turn-00 " not in item["content"] for item in messages)
    assert all(item["role"] in {"user", "assistant"} for item in messages)


# ---------------------------------------------------------------------------
# 4. 压缩触发后最近 N 轮不被压（MemoryCompactor 确定性折叠）
# ---------------------------------------------------------------------------


def test_compaction_trigger_keeps_recent_turns_uncompacted(chat_env: SimpleNamespace) -> None:
    keep_recent = 3
    protect_head = 2
    total_turns = 12
    _seed_turns(chat_env, total_turns)

    result = MemoryCompactor(chat_env.db).fold(
        str(chat_env.session["id"]),
        turn_trigger=total_turns,
        keep_recent_turns=keep_recent,
        protect_head_turns=protect_head,
    )

    assert result.folded is True
    assert result.folded_count == total_turns - protect_head - keep_recent
    assert result.llm_calls == 0

    rows = chat_env.db.list_turns(str(chat_env.session["id"]), limit=100)
    flags = [int(row.get("is_compacted") or 0) for row in rows]
    assert len(flags) == total_turns
    # 头部（system/契约）与最近 N 轮都保持未压缩。
    assert flags[:protect_head] == [0, 0]
    assert flags[-keep_recent:] == [0] * keep_recent
    assert all(flag == 1 for flag in flags[protect_head:-keep_recent])
    # 最近轮正文原样保留，没有半截占位。
    assert "turn-11 " in rows[-1]["content"]
    assert "turn-10 " in rows[-2]["content"]


def test_compaction_does_not_run_below_trigger(chat_env: SimpleNamespace) -> None:
    _seed_turns(chat_env, 5)

    result = MemoryCompactor(chat_env.db).fold(
        str(chat_env.session["id"]), turn_trigger=40
    )

    assert result.folded is False
    assert result.reason == "below_budget"
    rows = chat_env.db.list_turns(str(chat_env.session["id"]), limit=100)
    assert all(int(row.get("is_compacted") or 0) == 0 for row in rows)
