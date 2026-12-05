"""四道防线下沉验收：harness 与 ToolSandbox 共用 core 实现且结论一致。

覆盖卡片要求的四类：

(a) 越界路径（``..`` 与 symlink/junction）被 ``PATH_ESCAPE`` 拒绝；
(b) 未先读就写已存在文件 → ``WRITE_UNREAD_FILE``；
(c) 正常写成功，``run_command`` 后置重扫能发现外部改动，且再次被外部篡改时
    写入报 ``WRITE_STALE_ANCHOR``；
(d) 同一输入分别跑 ``ToolSandbox`` 与 ``harness.executor.ToolExecutor``，结论一致。

全部使用真 ``SwarmDB`` + 真工具实现 + 真文件系统，不 mock 路径/锚点判定。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import uuid
from collections.abc import Iterator, Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from koven.core.db import SwarmDB
from koven.api.swarm_service import SwarmService
from koven.harness.executor import ToolExecutor
from koven.harness.types import RunPolicy, ToolCall, ToolOutcome
from koven.roles.profiles import default_profile
from koven.runtime.interfaces import ToolExecutionResult, ToolInvocation
from koven.runtime.tool_sandbox import ToolSandbox
from koven.storage.paths import AppPaths
from koven.tools import builtin_tools
from koven.tools.base import ComposedExecutor

IMPLS = ("sandbox", "harness")


class _ResultSink:
    """最小事件出口：只收 ``tool_result``，用于从 run_all 取回 ToolOutcome。"""

    def __init__(self) -> None:
        self.outcomes: list[ToolOutcome] = []

    def tool_result(self, session_id: str, outcome: ToolOutcome) -> None:  # noqa: ARG002
        self.outcomes.append(outcome)


def _make_env(tmp_path: Path, impl: str, *, ownership: tuple[str, ...]) -> SimpleNamespace:
    base = tmp_path / f"{impl}-{uuid.uuid4().hex[:8]}"
    home = base / "home"
    home.mkdir(parents=True)
    workspace = base / "ws"
    workspace.mkdir(parents=True)
    outside = base / "outside"
    outside.mkdir()
    db = SwarmDB(AppPaths(str(home)).db_path)
    project = db.create_project(name="guard", root_path=str(workspace))
    session = db.create_session(
        project_id=str(project["id"]),
        title="guard",
        workspace_mode="plain",
        worktree_path=str(workspace),
        base_branch="main",
    )
    return SimpleNamespace(
        impl=impl,
        base=base,
        db=db,
        workspace=workspace,
        outside=outside,
        session=str(session["id"]),
        ownership=ownership,
    )


async def _call_sandbox(
    env: SimpleNamespace, name: str, args: Mapping[str, Any]
) -> ToolExecutionResult:
    sandbox = ToolSandbox(
        ComposedExecutor([builtin_tools]),
        env.db,
        workspace_root=str(env.workspace),
        role_profile=default_profile("frontend"),
        ownership=env.ownership,
        session_id=env.session,
        run_id="run-test",
    )
    return await sandbox.execute(
        ToolInvocation(tool_name=name, arguments=dict(args)),
        worker_id="wk-test",
        working_directory=str(env.workspace),
    )


async def _call_harness(
    env: SimpleNamespace, name: str, args: Mapping[str, Any]
) -> ToolOutcome:
    executor = ToolExecutor(
        worktree_path=str(env.workspace),
        max_chars=0,
        context_extras={"db": env.db, "run_id": "run-test"},
    )
    policy = RunPolicy(
        role="frontend", mode="chat", allow_writes=True, ownership=env.ownership
    )
    sink = _ResultSink()
    await executor.run_all(
        env.session,
        [ToolCall(id=f"call-{name}", name=name, args=dict(args))],
        policy,
        events=sink,
    )
    assert sink.outcomes, f"{env.impl} 没有回传 tool_result"
    return sink.outcomes[-1]


async def _call(
    env: SimpleNamespace, name: str, args: Mapping[str, Any]
) -> ToolExecutionResult | ToolOutcome:
    if env.impl == "sandbox":
        return await _call_sandbox(env, name, args)
    return await _call_harness(env, name, args)


def _code(result: ToolExecutionResult | ToolOutcome) -> str:
    return str(result.error_code or "")


def _meta(result: ToolExecutionResult | ToolOutcome) -> Mapping[str, Any]:
    return result.meta or {}


@pytest.fixture(params=IMPLS)
def env(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[SimpleNamespace]:
    namespace = _make_env(tmp_path, request.param, ownership=("backend/**",))
    try:
        yield namespace
    finally:
        namespace.db.close()
        shutil.rmtree(namespace.base, ignore_errors=True)


# ---------------------------------------------------------------------------
# (a) 路径围禁：.. / symlink(junction) / 绝对路径
# ---------------------------------------------------------------------------


async def test_relative_escape_is_path_escape(env: SimpleNamespace) -> None:
    outside = env.base / "outside.txt"
    result = await _call(
        env, "write_file", {"path": "../../outside.txt", "content": "pwn"}
    )
    assert result.ok is False
    assert _code(result) == "PATH_ESCAPE"
    assert "../../outside.txt" in result.content
    assert not outside.exists()


async def test_read_escape_is_path_escape(env: SimpleNamespace) -> None:
    result = await _call(env, "read_file", {"path": "../../../etc/passwd"})
    assert result.ok is False
    assert _code(result) == "PATH_ESCAPE"


def _link_outside(link: Path, target: Path) -> bool:
    if os.name == "nt":
        created = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)],
            capture_output=True,
            text=True,
            errors="replace",
        )
        return created.returncode == 0 and link.exists()
    try:
        os.symlink(target, link, target_is_directory=True)
    except OSError:
        return False
    return link.exists()


async def test_symlink_escape_is_path_escape(env: SimpleNamespace) -> None:
    link = env.workspace / "link"
    if not _link_outside(link, env.outside):
        pytest.skip("无法创建 symlink/junction")
    try:
        result = await _call(
            env, "write_file", {"path": "link/evil.txt", "content": "pwn"}
        )
        assert result.ok is False
        assert _code(result) == "PATH_ESCAPE"
        assert not (env.outside / "evil.txt").exists()
    finally:
        try:
            os.rmdir(link)
        except OSError:
            pass


# ---------------------------------------------------------------------------
# (b) Write-Before-Fresh-Read
# ---------------------------------------------------------------------------


async def test_write_existing_without_read_is_blocked(env: SimpleNamespace) -> None:
    target = env.workspace / "backend" / "app.py"
    target.parent.mkdir(parents=True)
    target.write_text("original\n", encoding="utf-8")

    result = await _call(
        env, "write_file", {"path": "backend/app.py", "content": "hijack\n"}
    )
    assert result.ok is False
    assert _code(result) == "WRITE_UNREAD_FILE"
    assert "backend/app.py" in result.content
    assert target.read_text(encoding="utf-8") == "original\n"


async def test_external_tamper_after_read_blocks_write(env: SimpleNamespace) -> None:
    target = env.workspace / "backend" / "app.py"
    target.parent.mkdir(parents=True)
    target.write_text("v1\n", encoding="utf-8")

    read = await _call(env, "read_file", {"path": "backend/app.py"})
    assert read.ok is True, read.content

    target.write_text("v2-external\n", encoding="utf-8")

    blocked = await _call(
        env, "write_file", {"path": "backend/app.py", "content": "v3\n"}
    )
    assert blocked.ok is False
    assert _code(blocked) == "WRITE_STALE_ANCHOR"
    assert "backend/app.py" in blocked.content
    assert target.read_text(encoding="utf-8") == "v2-external\n"


# ---------------------------------------------------------------------------
# (c) 正常写成功 + 后置重扫发现外部改动
# ---------------------------------------------------------------------------


async def test_write_then_post_scan_detects_command_changes(env: SimpleNamespace) -> None:
    target = env.workspace / "backend" / "file.py"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("old = 1\n", encoding="utf-8")

    read = await _call(env, "read_file", {"path": "backend/file.py"})
    assert read.ok is True, read.content

    written = await _call(
        env, "write_file", {"path": "backend/file.py", "content": "new = 2\n"}
    )
    assert written.ok is True, written.content

    scanned = await _call(
        env, "run_command", {"command": "echo tampered > backend/file.py"}
    )
    assert scanned.ok is True, scanned.content
    changes = _meta(scanned).get("workspace_changes") or {}
    assert "backend/file.py" in (changes.get("modified") or []), changes

    # 后置重扫把锚点刷到新内容；再次被外部篡改后写入必须报 stale。
    target.write_text("evil\n", encoding="utf-8")
    blocked = await _call(
        env, "write_file", {"path": "backend/file.py", "content": "final\n"}
    )
    assert blocked.ok is False
    assert _code(blocked) == "WRITE_STALE_ANCHOR"


# ---------------------------------------------------------------------------
# (d) 两套实现对同一输入结论一致
# ---------------------------------------------------------------------------

_CONSISTENCY_CASES: tuple[tuple[str, str, dict[str, Any]], ...] = (
    ("read escape", "read_file", {"path": "../../../etc/passwd"}),
    ("write escape", "write_file", {"path": "../../x.txt", "content": "x"}),
    (
        "write outside ownership",
        "write_file",
        {"path": "docs/guide.md", "content": "x"},
    ),
    ("write inside ownership", "write_file", {"path": "backend/new.py", "content": "x"}),
    ("write existing unread", "write_file", {"path": "backend/app.py", "content": "x"}),
    ("read existing", "read_file", {"path": "backend/app.py"}),
)


async def _prepare_case_files(env: SimpleNamespace) -> None:
    target = env.workspace / "backend" / "app.py"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("original\n", encoding="utf-8")


async def test_sandbox_and_harness_agree_on_same_inputs(tmp_path: Path) -> None:
    sandbox_env = _make_env(tmp_path, "sandbox", ownership=("backend/**",))
    harness_env = _make_env(tmp_path, "harness", ownership=("backend/**",))
    try:
        for label, name, args in _CONSISTENCY_CASES:
            await _prepare_case_files(sandbox_env)
            await _prepare_case_files(harness_env)
            sandbox_result = await _call_sandbox(sandbox_env, name, args)
            harness_result = await _call_harness(harness_env, name, args)
            left = (bool(sandbox_result.ok), _code(sandbox_result))
            right = (bool(harness_result.ok), _code(harness_result))
            assert left == right, f"{label}: sandbox={left} harness={right}"
    finally:
        sandbox_env.db.close()
        harness_env.db.close()
        shutil.rmtree(sandbox_env.base, ignore_errors=True)
        shutil.rmtree(harness_env.base, ignore_errors=True)


async def test_empty_ownership_is_read_only_in_both(tmp_path: Path) -> None:
    sandbox_env = _make_env(tmp_path, "sandbox", ownership=())
    harness_env = _make_env(tmp_path, "harness", ownership=())
    try:
        sandbox_result = await _call_sandbox(
            sandbox_env, "write_file", {"path": "new.py", "content": "x = 1\n"}
        )
        harness_result = await _call_harness(
            harness_env, "write_file", {"path": "new.py", "content": "x = 1\n"}
        )
        assert _code(sandbox_result) == "NOT_OWNED"
        assert _code(harness_result) == "NOT_OWNED"
        assert not (sandbox_env.workspace / "new.py").exists()
        assert not (harness_env.workspace / "new.py").exists()
    finally:
        sandbox_env.db.close()
        harness_env.db.close()
        shutil.rmtree(sandbox_env.base, ignore_errors=True)
        shutil.rmtree(harness_env.base, ignore_errors=True)


# ---------------------------------------------------------------------------
# chat 策略：ownership 来自会话真实值；取不到就不许写
# ---------------------------------------------------------------------------


def test_chat_ownership_comes_from_session_not_default(tmp_path: Path) -> None:
    env = _make_env(tmp_path, "chat", ownership=())
    try:
        service = SwarmService(AppPaths(str(env.base / "home")), db=env.db)
        session = dict(env.db.get_session(env.session) or {})

        # 会话有真实工作区目录 → 写范围就是该工作区。
        assert service._chat_ownership(session) == ("**",)
        policy = service._chat_policy(session)
        assert policy.allow_writes is True and policy.ownership == ("**",)

        # readonly_head 会话 → 空 ownership，写权限关闭。
        readonly = dict(session, workspace_mode="readonly_head")
        assert service._chat_ownership(readonly) == ()
        assert service._chat_policy(readonly).allow_writes is False

        # 工作区路径与项目根都取不到 → 不许写。
        missing = dict(session, worktree_path="", project_id="")
        assert service._chat_ownership(missing) == ()

        # 显式声明的 ownership 优先（不做默认全放行）。
        declared = dict(session, ownership=["src/**"])
        assert service._chat_ownership(declared) == ("src/**",)
    finally:
        env.db.close()
        shutil.rmtree(env.base, ignore_errors=True)
