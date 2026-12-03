"""ControllerLoop 工具路由的回归用例（P0 T0.1/T0.2）。

历史事故：``dispatch_controller_tool("devswarm_post_message")`` 把模型给的
``body/to_roles`` 直接 ``**data`` 塞进 ``orchestrator.post_message()``，
既重复传了 ``run_id``，又用了不存在的参数名 → 每次调用都 TypeError，
architect 永远发不出 handoff，卡永远停在 contract（用户侧表现：发一条消息就看到任务失败）。

本文件锁三件事：

1. 工具 schema 键（``body``/``to_roles``）能正确映射到编排层（``content``/``to_role``）；
2. 旧键（``content``/``to_role``）也兼容，不允许为了修新键弄坏旧键；
3. 调用成功时 ``board_messages`` 真的多一行（不是返回 ok 却没落库）。
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Iterator

import pytest

from dev_swarm.runtime.controller_loop import ControllerLoop

from fakes import FakeAgentRuntime
from orchestrator_support import make_orchestrator, make_project_session, open_db


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    home = tmp_path / "home"
    monkeypatch.setenv("DEV_SWARM_HOME", str(home))
    db = open_db(home)
    runtime = FakeAgentRuntime(project_id="proj-msg")
    root = tmp_path / "repo"
    root.mkdir()
    ctx = make_project_session(db, root)
    orch = make_orchestrator(db, runtime, home=home, repo_root=str(root))
    session = str(ctx["session"]["id"])
    try:
        yield SimpleNamespace(
            db=db, runtime=runtime, orch=orch, session=session, project=ctx["project"], root=root
        )
    finally:
        db.close()


def _seed_run(env: SimpleNamespace) -> dict:
    created = env.orch.init_run(
        {
            "session_id": env.session,
            "title": "Messaging Run",
            "goal": "verify handoff",
            "mode": "collab",
            "cards": [{"role": "researcher", "title": "scan", "goal": "scan repo", "wave": 1}],
        }
    )
    return created["run"]


def _loop(env: SimpleNamespace) -> ControllerLoop:
    # brain 只用于 run_turn；dispatch_controller_tool 不需要。
    return ControllerLoop(env.orch, env.runtime, env.db, brain=None)


def test_post_message_maps_body_and_to_roles(env: SimpleNamespace) -> None:
    run = _seed_run(env)
    loop = _loop(env)

    result = loop.dispatch_controller_tool(
        "devswarm_post_message",
        {"run_id": run["id"], "kind": "handoff", "body": "请执行只读扫描", "to_roles": ["researcher"]},
        session_id=env.session,
    )

    assert result["ok"] is True, result
    messages = env.db.list_messages(env.session, limit=10)
    assert len(messages) == 1
    message = messages[0]
    # 编排层会给指定收件人加 `@role ` 前缀（路由提示），正文保留在后。
    assert message["body"] == "@researcher 请执行只读扫描"
    assert message["kind"] == "handoff"
    assert message["run_id"] == run["id"]
    assert message["to_roles"] == ["researcher"]


def test_post_message_accepts_legacy_content_and_to_role(env: SimpleNamespace) -> None:
    run = _seed_run(env)
    loop = _loop(env)

    result = loop.dispatch_controller_tool(
        "devswarm_post_message",
        {"run_id": run["id"], "content": "旧键调用", "to_role": "verifier"},
        session_id=env.session,
    )

    assert result["ok"] is True, result
    message = env.db.list_messages(env.session, limit=10)[0]
    assert message["body"] == "@verifier 旧键调用"
    assert message["to_roles"] == ["verifier"]


def test_post_message_empty_body_is_structured_error(env: SimpleNamespace) -> None:
    run = _seed_run(env)
    loop = _loop(env)

    result = loop.dispatch_controller_tool(
        "devswarm_post_message",
        {"run_id": run["id"], "body": "   "},
        session_id=env.session,
    )

    # 编排层对空正文返回结构化 {ok: False, error}，不允许静默成功。
    assert result["ok"] is False
    assert "content" in str(result.get("error") or "").lower() or result.get("error")
    assert env.db.list_messages(env.session, limit=10) == []
