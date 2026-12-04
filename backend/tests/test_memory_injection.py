"""长期记忆注入：``<home>/memories`` → chat system prompt。

覆盖本卡的五类真实行为（都走生产分支，不 mock ``load_memory``）：

1. 总开关关闭 → 提示词里没有「长期记忆 / 用户画像」块；
2. 开关打开 → 两个文件的内容都进 system message；
3. 超过 ``memory_char_limit`` → 截断并带「…（已截断）」；
4. 只有首启模板（标题 + 空条目）→ 视为空，不往提示词里塞模板文本；
5. ``user_profile_enabled=False`` 而 ``memory.enabled=True`` → 只注入 facts；
6. 文件缺失 / 是目录 / 坏编码 → 不抛，降级为空。
"""

from __future__ import annotations

import copy
from collections.abc import AsyncIterator, Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from dev_swarm.api.swarm_service import SwarmService
from dev_swarm.core.db import SwarmDB
from dev_swarm.providers.types import NormalizedChunk, TokenUsage
from dev_swarm.runtime.memory_store import (
    TRUNCATION_MARKER,
    MemoryBundle,
    load_memory,
)
from dev_swarm.storage.app_config import AppConfig, MemoryConfig
from dev_swarm.storage.layout import MEMORY_TEMPLATE, USER_TEMPLATE
from dev_swarm.storage.paths import AppPaths

FACTS = "# Memory\n\n## Facts\n\n- 用户的项目叫 Koven，主要用 Windows。\n"
PROFILE = "# User\n\n## 基本信息\n\n- 称呼：老王；语言：中文。\n"

MEMORY_HEADER = "## 长期记忆（来自 MEMORY.md，仅当相关时使用）"
PROFILE_HEADER = "## 用户画像（来自 USER.md）"


def _home(tmp_path: Path) -> AppPaths:  # noqa: ANN001
    return AppPaths(str(tmp_path / "home"))


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _seed_memories(paths: AppPaths, *, facts: str | None = FACTS, profile: str | None = PROFILE) -> None:
    if facts is not None:
        _write(paths.root / "memories" / "MEMORY.md", facts)
    if profile is not None:
        _write(paths.root / "memories" / "USER.md", profile)


def _seed_session(paths: AppPaths) -> tuple[SwarmDB, dict[str, Any]]:
    workspace = paths.root / "ws"
    workspace.mkdir(parents=True, exist_ok=True)
    db = SwarmDB(paths.db_path)
    project = db.create_project(
        name="memory", root_path=str(workspace), vcs_type="plain", default_dod_commands=[]
    )
    session = db.create_session(
        project_id=str(project["id"]),
        title="memory",
        workspace_mode="plain",
        workspace_path=str(workspace),
        worktree_path=str(workspace),
    )
    return db, db.get_session(str(session["id"])) or {}


class _EchoGateway:
    """只记录请求并回一句正文，用来检查模型真正收到的 system message。"""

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


async def _chat_system(tmp_path: Path, memory: MemoryConfig) -> str:
    """跑一轮真实 chat，返回模型收到的 system message 正文。"""

    paths = _home(tmp_path)
    db, session = _seed_session(paths)
    gateway = _EchoGateway()
    service = SwarmService(paths, db=db, gateway=gateway)
    # 不写 config.yaml：直接替换启动后解析出的配置，等价于用户改完配置重启。
    service.config = AppConfig(memory=memory)
    body = await service.run_turn(str(session["id"]), "你好")
    db.close()
    assert body["ok"] is True, body
    assert body["mode"] == "chat"
    system = gateway.requests[0]["messages"][0]
    assert system["role"] == "system"
    return str(system["content"])


# ---------------------------------------------------------------------------
# 1. 总开关关闭 → 不注入（store 与生产 chat 路径都验）
# ---------------------------------------------------------------------------


def test_disabled_switch_returns_empty_bundle(tmp_path: Path) -> None:
    paths = _home(tmp_path)
    _seed_memories(paths)

    bundle = load_memory(paths, AppConfig(memory=MemoryConfig(enabled=False)))

    assert bundle == MemoryBundle()
    assert bundle.enabled is False
    assert bundle.as_prompt_payload() is None


async def test_disabled_switch_injects_no_memory_block(tmp_path: Path) -> None:
    paths = _home(tmp_path)
    _seed_memories(paths)

    system = await _chat_system(tmp_path, MemoryConfig(enabled=False))

    assert MEMORY_HEADER not in system
    assert PROFILE_HEADER not in system
    assert "用户的项目叫 Koven" not in system
    assert "称呼：老王" not in system


# ---------------------------------------------------------------------------
# 2. 开关打开 → facts + profile 都进 system message
# ---------------------------------------------------------------------------


async def test_enabled_switch_injects_facts_and_profile(tmp_path: Path) -> None:
    paths = _home(tmp_path)
    _seed_memories(paths)

    system = await _chat_system(tmp_path, MemoryConfig(enabled=True))

    assert MEMORY_HEADER in system
    assert PROFILE_HEADER in system
    assert "用户的项目叫 Koven" in system
    assert "称呼：老王" in system


def test_enabled_bundle_reports_real_char_counts(tmp_path: Path) -> None:
    paths = _home(tmp_path)
    _seed_memories(paths)

    bundle = load_memory(paths, AppConfig())

    assert bundle.enabled is True
    assert bundle.facts.startswith("# Memory")
    assert bundle.profile.startswith("# User")
    assert bundle.facts_chars == len(bundle.facts)
    assert bundle.profile_chars == len(bundle.profile)
    assert bundle.as_prompt_payload() == {"facts": bundle.facts, "profile": bundle.profile}


# ---------------------------------------------------------------------------
# 3. 超过配置上限 → 截断 + 「…（已截断）」，总长不超限
# ---------------------------------------------------------------------------


def test_over_limit_facts_are_truncated(tmp_path: Path) -> None:
    paths = _home(tmp_path)
    long_facts = "# Memory\n\n" + "\n".join(f"- 第 {i} 条记忆内容" for i in range(200))
    _seed_memories(paths, facts=long_facts)

    bundle = load_memory(
        paths, AppConfig(memory=MemoryConfig(memory_char_limit=120, user_char_limit=4000))
    )

    assert TRUNCATION_MARKER in bundle.facts
    assert len(bundle.facts) <= 120
    assert bundle.facts_chars == len(bundle.facts)
    # 用户画像没超限，保持完整。
    assert TRUNCATION_MARKER not in bundle.profile
    assert "称呼：老王" in bundle.profile


async def test_over_limit_memory_reaches_prompt_with_truncation_note(tmp_path: Path) -> None:
    paths = _home(tmp_path)
    long_facts = "# Memory\n\n" + "\n".join(f"- 第 {i} 条记忆内容" for i in range(200))
    _seed_memories(paths, facts=long_facts)

    system = await _chat_system(tmp_path, MemoryConfig(memory_char_limit=120))

    assert MEMORY_HEADER in system
    assert "已截断" in system
    # 最后一轮的长文本不应整段注入。
    assert "第 199 条记忆内容" not in system


def test_zero_limit_drops_that_section(tmp_path: Path) -> None:
    paths = _home(tmp_path)
    _seed_memories(paths)

    bundle = load_memory(
        paths, AppConfig(memory=MemoryConfig(memory_char_limit=0, user_char_limit=0))
    )

    assert bundle.facts == "" and bundle.profile == ""
    assert bundle.is_empty


# ---------------------------------------------------------------------------
# 4. 首启模板（只有标题/引用/空条目）→ 空，不注入模板文本
# ---------------------------------------------------------------------------


def test_seed_templates_are_treated_as_empty(tmp_path: Path) -> None:
    paths = _home(tmp_path)
    _write(paths.root / "memories" / "MEMORY.md", MEMORY_TEMPLATE)
    _write(paths.root / "memories" / "USER.md", USER_TEMPLATE)

    bundle = load_memory(paths, AppConfig())

    assert bundle.is_empty
    assert bundle.facts == "" and bundle.profile == ""
    assert bundle.enabled is True


def test_template_with_empty_bullets_is_still_empty(tmp_path: Path) -> None:
    paths = _home(tmp_path)
    _write(
        paths.root / "memories" / "MEMORY.md",
        "# Memory\n\n> 长期记忆\n\n## Facts\n\n- \n- \n\n## Decisions\n- \n",
    )

    bundle = load_memory(paths, AppConfig())

    assert bundle.facts == ""


async def test_template_only_home_injects_no_memory_block(tmp_path: Path) -> None:
    paths = _home(tmp_path)
    _write(paths.root / "memories" / "MEMORY.md", MEMORY_TEMPLATE)
    _write(paths.root / "memories" / "USER.md", USER_TEMPLATE)

    system = await _chat_system(tmp_path, MemoryConfig())

    assert MEMORY_HEADER not in system
    assert PROFILE_HEADER not in system
    assert "长期记忆：跨会话保留" not in system  # 模板引用行不能进提示词
    assert "只写用户明确表达过的信息" not in system


# ---------------------------------------------------------------------------
# 5. USER 关而 MEMORY 开 → 只有 facts
# ---------------------------------------------------------------------------


def test_user_profile_disabled_keeps_facts_only(tmp_path: Path) -> None:
    paths = _home(tmp_path)
    _seed_memories(paths)

    bundle = load_memory(
        paths, AppConfig(memory=MemoryConfig(user_profile_enabled=False))
    )

    assert "用户的项目叫 Koven" in bundle.facts
    assert bundle.profile == ""
    assert bundle.profile_chars == 0
    assert bundle.as_prompt_payload() == {"facts": bundle.facts, "profile": ""}


async def test_user_profile_disabled_prompt_has_no_profile_block(tmp_path: Path) -> None:
    paths = _home(tmp_path)
    _seed_memories(paths)

    system = await _chat_system(tmp_path, MemoryConfig(user_profile_enabled=False))

    assert MEMORY_HEADER in system
    assert "用户的项目叫 Koven" in system
    assert PROFILE_HEADER not in system
    assert "称呼：老王" not in system


# ---------------------------------------------------------------------------
# 6. 读取失败 → 不抛，降级为空
# ---------------------------------------------------------------------------


def test_missing_home_does_not_raise(tmp_path: Path) -> None:
    paths = _home(tmp_path)  # 连 memories/ 都不存在

    bundle = load_memory(str(paths.root / "no-such-home"), AppConfig())

    assert bundle.is_empty
    assert bundle.enabled is True


def test_directory_or_broken_encoding_does_not_raise(tmp_path: Path) -> None:
    paths = _home(tmp_path)
    (paths.root / "memories" / "MEMORY.md").mkdir(parents=True)
    user_file = paths.root / "memories" / "USER.md"
    user_file.parent.mkdir(parents=True, exist_ok=True)
    user_file.write_bytes(b"\xff\xfe\x00bad bytes, no valid utf-8")

    bundle = load_memory(paths, AppConfig())

    # 目录读不了 → 空；坏字节不是 UTF-8 文本 → 也按空处理，不注入乱码。
    assert bundle.facts == ""
    assert bundle.profile == ""
    assert bundle.is_empty


def test_unreadable_file_via_monkeypatch_degrades(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = _home(tmp_path)
    _seed_memories(paths)

    def _boom(self: Path, *args: Any, **kwargs: Any) -> Any:
        raise OSError("模拟权限拒绝")

    monkeypatch.setattr(Path, "open", _boom)

    bundle = load_memory(paths, AppConfig())

    assert bundle.is_empty
