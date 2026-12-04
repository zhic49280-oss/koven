"""chat 系统提示词：家目录 AGENTS.md + 会话工作区 AGENTS.md。

覆盖四条硬约束：

1. ``<home>/AGENTS.md`` 存在且非空 → 内容成为「全局身份」段；
2. 缺失/为空 → 退回内置最小提示词（不写死角色人格）；
3. 会话 ``workspace_path`` 下有 AGENTS.md → 追加「项目约定」段，且在行为约束之前；
4. 任何读取失败（目录、权限、编码坏、超大）都不抛异常，只少一段。
"""

from __future__ import annotations

import copy
from collections.abc import AsyncIterator, Mapping, Sequence
from typing import Any

import pytest

from dev_swarm.api.swarm_service import (
    CHAT_BEHAVIOR_RULES,
    CHAT_IDENTITY_MAX_CHARS,
    CHAT_MINIMAL_PROMPT,
    SwarmService,
    build_chat_system_prompt,
    compose_chat_system_prompt,
    read_agents_md,
)
from dev_swarm.core.db import SwarmDB
from dev_swarm.providers.types import NormalizedChunk, TokenUsage
from dev_swarm.storage.paths import AppPaths

IDENTITY = "# 我的规矩\n\n- 先查证再回答。\n- 别用英文糊弄我。\n"
PROJECT = "# 项目约定\n\n- 测试用 pytest。\n"


def _home(tmp_path) -> AppPaths:  # noqa: ANN001 - pytest fixture 类型
    return AppPaths(str(tmp_path / "home"))


def _write(path, text: str, encoding: str = "utf-8") -> None:  # noqa: ANN001
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding=encoding)


# ---------------------------------------------------------------------------
# 1. 家目录 AGENTS.md → 全局身份
# ---------------------------------------------------------------------------


def test_home_agents_md_becomes_identity(tmp_path) -> None:  # noqa: ANN001
    paths = _home(tmp_path)
    _write(paths.root / "AGENTS.md", IDENTITY)

    prompt = build_chat_system_prompt(home_root=paths.root)

    assert "先查证再回答" in prompt
    assert "别用英文糊弄我" in prompt
    assert "## 全局身份（来自家目录 AGENTS.md）" in prompt
    assert CHAT_MINIMAL_PROMPT not in prompt
    # 固定行为约束始终在尾部
    assert prompt.startswith(CHAT_BEHAVIOR_RULES)


# ---------------------------------------------------------------------------
# 2. 没有家目录文件 → 最小提示词
# ---------------------------------------------------------------------------


def test_missing_home_agents_md_falls_back_to_minimal_prompt(tmp_path) -> None:  # noqa: ANN001
    paths = _home(tmp_path)  # 不写 AGENTS.md

    prompt = build_chat_system_prompt(home_root=paths.root)

    assert CHAT_MINIMAL_PROMPT in prompt
    assert "## 全局身份（来自家目录 AGENTS.md）" not in prompt
    assert "## 项目约定" not in prompt
    assert prompt.startswith(CHAT_BEHAVIOR_RULES)


def test_empty_home_agents_md_falls_back_to_minimal_prompt(tmp_path) -> None:  # noqa: ANN001
    paths = _home(tmp_path)
    _write(paths.root / "AGENTS.md", "   \n\n  ")

    prompt = build_chat_system_prompt(home_root=paths.root)

    assert CHAT_MINIMAL_PROMPT in prompt


# ---------------------------------------------------------------------------
# 3. 工作区 AGENTS.md → 项目约定（顺序：身份 → 项目 → 行为）
# ---------------------------------------------------------------------------


def test_workspace_agents_md_is_appended_after_identity(tmp_path) -> None:  # noqa: ANN001
    paths = _home(tmp_path)
    _write(paths.root / "AGENTS.md", IDENTITY)
    workspace = tmp_path / "ws"
    _write(workspace / "AGENTS.md", PROJECT)

    prompt = build_chat_system_prompt(home_root=paths.root, workspace_path=str(workspace))

    assert "先查证再回答" in prompt  # 身份
    assert "测试用 pytest" in prompt  # 项目
    assert "## 项目约定（来自会话工作区 AGENTS.md）" in prompt
    assert prompt.index("## 行为约束") < prompt.index("先查证再回答") < prompt.index("测试用 pytest")

    # 工作区没文件时不多出空段，也不报错
    plain_prompt = build_chat_system_prompt(
        home_root=paths.root, workspace_path=str(tmp_path / "no-such-ws")
    )
    assert "## 项目约定" not in plain_prompt


def test_workspace_only_still_has_minimal_identity(tmp_path) -> None:  # noqa: ANN001
    workspace = tmp_path / "ws"
    _write(workspace / "AGENTS.md", PROJECT)

    prompt = build_chat_system_prompt(home_root=None, workspace_path=str(workspace))

    assert CHAT_MINIMAL_PROMPT in prompt
    assert "测试用 pytest" in prompt


# ---------------------------------------------------------------------------
# 4. 读取失败 / 编码坏 / 超大 → 降级，不抛异常
# ---------------------------------------------------------------------------


def test_agents_md_directory_does_not_raise(tmp_path) -> None:  # noqa: ANN001
    paths = _home(tmp_path)
    (paths.root / "AGENTS.md").mkdir()

    prompt = build_chat_system_prompt(home_root=paths.root)

    assert CHAT_MINIMAL_PROMPT in prompt


def test_unreadable_file_degrades(
    tmp_path, monkeypatch: pytest.MonkeyPatch  # noqa: ANN001
) -> None:
    paths = _home(tmp_path)
    _write(paths.root / "AGENTS.md", IDENTITY)

    from pathlib import Path

    def _boom(self: Path, *args: Any, **kwargs: Any) -> bytes:
        raise OSError("模拟权限拒绝")

    monkeypatch.setattr(Path, "read_bytes", _boom)

    prompt = build_chat_system_prompt(home_root=paths.root)

    assert CHAT_MINIMAL_PROMPT in prompt
    assert prompt.startswith(CHAT_BEHAVIOR_RULES)


def test_broken_encoding_does_not_raise(tmp_path) -> None:  # noqa: ANN001
    paths = _home(tmp_path)
    (paths.root / "AGENTS.md").write_bytes(b"\xff\xfe\x00bad bytes here")

    prompt = build_chat_system_prompt(home_root=paths.root)

    assert "## 全局身份（来自家目录 AGENTS.md）" in prompt
    assert prompt.startswith(CHAT_BEHAVIOR_RULES)


def test_oversized_home_agents_md_is_truncated(tmp_path) -> None:  # noqa: ANN001
    paths = _home(tmp_path)
    _write(paths.root / "AGENTS.md", "A" * (CHAT_IDENTITY_MAX_CHARS + 500))

    prompt = build_chat_system_prompt(home_root=paths.root)

    # 2026-12-04：行为约束前置后，身份段按 harness 剩余预算（约 3k）截断。
    assert "已截断" in prompt
    assert len(prompt) <= 4200, len(prompt)
    assert CHAT_BEHAVIOR_RULES.rstrip() in prompt


def test_read_agents_md_rejects_none_and_directory(tmp_path) -> None:  # noqa: ANN001
    assert read_agents_md(None, 100) == ""
    assert read_agents_md(tmp_path, 100) == ""


def test_compose_is_pure_and_ordered() -> None:
    prompt = compose_chat_system_prompt("身份正文", "项目正文")

    assert prompt.index("## 行为约束") < prompt.index("身份正文") < prompt.index("项目正文")
    assert compose_chat_system_prompt("") == compose_chat_system_prompt("  ")


# ---------------------------------------------------------------------------
# 5. SwarmService._chat_policy 真的用上新拼装（含 e2e：模型看到 system message）
# ---------------------------------------------------------------------------


def _seed(paths: AppPaths, workspace: Any) -> tuple[SwarmDB, dict[str, Any]]:  # noqa: ANN001
    db = SwarmDB(paths.db_path)
    project = db.create_project(
        name="prompt", root_path=str(workspace), vcs_type="plain", default_dod_commands=[]
    )
    session = db.create_session(
        project_id=str(project["id"]),
        title="prompt",
        workspace_mode="plain",
        workspace_path=str(workspace),
        worktree_path=str(workspace),
    )
    return db, db.get_session(str(session["id"])) or {}


def test_chat_policy_uses_home_and_workspace_agents_md(tmp_path) -> None:  # noqa: ANN001
    paths = _home(tmp_path)
    _write(paths.root / "AGENTS.md", IDENTITY)
    workspace = tmp_path / "ws"
    _write(workspace / "AGENTS.md", PROJECT)
    db, session = _seed(paths, workspace)

    service = SwarmService(paths, db=db)
    policy = service._chat_policy(session)

    assert "先查证再回答" in policy.system_prompt
    assert "测试用 pytest" in policy.system_prompt
    assert policy.mode == "chat" and policy.allow_writes is True


class _EchoGateway:
    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []

    def provider(self, provider_id: str = "") -> Any:  # pragma: no cover - 协议占位
        return object()

    async def stream_chat(
        self,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]] | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[NormalizedChunk]:
        self.requests.append({"messages": copy.deepcopy([dict(m) for m in messages])})
        yield NormalizedChunk(kind="text", text="收到")
        yield NormalizedChunk(kind="usage", usage=TokenUsage(prompt_tokens=1, completion_tokens=1))
        yield NormalizedChunk(kind="done", finish_reason="stop")

    async def aclose(self) -> None:  # pragma: no cover
        return None


async def test_chat_turn_system_message_contains_agents_md(tmp_path) -> None:  # noqa: ANN001
    paths = _home(tmp_path)
    _write(paths.root / "AGENTS.md", IDENTITY)
    workspace = tmp_path / "ws"
    _write(workspace / "AGENTS.md", PROJECT)
    db, session = _seed(paths, workspace)
    gateway = _EchoGateway()
    service = SwarmService(paths, db=db, gateway=gateway)

    body = await service.run_turn(str(session["id"]), "你好")

    assert body["ok"] is True, body
    assert body["mode"] == "chat"
    system = gateway.requests[0]["messages"][0]
    assert system["role"] == "system"
    assert "先查证再回答" in system["content"]
    assert "测试用 pytest" in system["content"]
