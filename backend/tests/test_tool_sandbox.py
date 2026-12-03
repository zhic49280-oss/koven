"""P3-07 红队验收：``ToolSandbox`` 四道硬防线。

全部使用**真** ``SwarmDB`` + 真 ``ComposedExecutor`` + 真文件系统（落在仓库
``.tmp/sandbox`` 下，teardown 递归删除），不 mock 被测路径判定/锚点/日志：

1. 只读角色（architect/researcher/security）的 ``tool_definitions()`` 物理上没有
   写/删/执行工具；
2. ``../../outside.txt`` 与 Windows 盘符切换 → ``PATH_ESCAPE``，外部文件未产生；
3. 非 ownership 的 ``delete_file`` → ``NOT_OWNED``；
4. 外部改过文件（锚点哈希偏离 / 显式 stale）→ ``WRITE_STALE_ANCHOR``，
   ``read_file`` 重锚后放行；
5. 未读文件直接写 → ``WRITE_UNREAD_FILE``；
6. 破坏性 ``run_command`` → ``DESTRUCTIVE_COMMAND`` 且底层执行器**零调用**；
7. ``run_command("echo x > foo.py")`` 成功后 ``foo.py`` 锚点刷新为新 sha256，
   并发 ``context.stale.detected``；
8. 所有拦截落 ``tool_execution_logs(status='blocked')`` 且带 code 原因；
9. architect 第 4 次读 → ``READ_CAP_EXCEEDED``；
10. 正常 ``read_file`` 放行并记 ``status='ok'``。
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import shutil
import uuid
from collections.abc import Iterator, Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dev_swarm.core.db import SwarmDB
from dev_swarm.roles.profiles import WRITE_FORBIDDEN_ROLES, default_profile
from dev_swarm.runtime.interfaces import ToolExecutor, ToolInvocation
from dev_swarm.runtime.tool_sandbox import (
    EXEC_TOOLS,
    READONLY_EXEC_ROLES,
    ToolSandbox,
    is_readonly_command,
)
from dev_swarm.storage.paths import AppPaths
from dev_swarm.tools import builtin_tools, web_tools
from dev_swarm.tools.base import ComposedExecutor

REPO_ROOT = Path(__file__).resolve().parents[2]
TMP_ROOT = REPO_ROOT / ".tmp" / "sandbox"

WRITE_EXEC_TOOLS = {"write_file", "edit_file", "delete_file", "run_command"}
WRITE_TOOL_NAMES = {"write_file", "edit_file", "delete_file"}
READ_TOOL_NAMES = {"read_file", "list_dir", "search_code", "git_inspect"}


# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------


class RecordingBus:
    """最小事件总线替身：只记录 publish 到的信封。"""

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    def publish(self, envelope: Mapping[str, Any]) -> Mapping[str, Any]:
        self.events.append(dict(envelope))
        return envelope

    def types(self) -> list[str]:
        out: list[str] = []
        for event in self.events:
            raw = event.get("type")
            out.append(str(getattr(raw, "value", raw)))
        return out


class RecordingExecutor:
    """包住真 executor，记录实际被委托的调用（用于断言“未执行”）。"""

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.calls: list[tuple[str, dict[str, Any]]] = []

    @property
    def specs(self):
        return self.inner.specs

    def tool_definitions(self):
        return self.inner.tool_definitions()

    async def execute(self, ctx, name, args):
        self.calls.append((name, dict(args)))
        return await self.inner.execute(ctx, name, args)


class StubOrchestrator:
    """architect 直读上限替身（与生产 pre_tool_call 同签名/同 code）。"""

    def __init__(self, cap: int = 3) -> None:
        self.cap = cap
        self.calls = 0

    def pre_tool_call(self, *, session_id: str, tool_name: str, args=None):
        if tool_name in READ_TOOL_NAMES:
            if self.calls >= self.cap:
                return {
                    "action": "block",
                    "code": "ARCHITECT_READ_CAP",
                    "reason": "Architect 直读上限已用完",
                }
            self.calls += 1
        return None


@pytest.fixture()
def env() -> Iterator[SimpleNamespace]:
    base = TMP_ROOT / uuid.uuid4().hex[:10]
    home = base / "home"
    home.mkdir(parents=True)
    workspace = base / "ws"
    workspace.mkdir(parents=True)
    db = SwarmDB(AppPaths(str(home)).db_path)
    project = db.create_project(name="sandbox", root_path=str(workspace))
    session = db.create_session(
        project_id=str(project["id"]),
        title="p3-07",
        workspace_mode="plain",
        worktree_path=str(workspace),
        base_branch="main",
    )
    executor = ComposedExecutor([builtin_tools])
    bus = RecordingBus()
    try:
        yield SimpleNamespace(
            base=base,
            db=db,
            workspace=workspace,
            project=project,
            session=str(session["id"]),
            executor=executor,
            bus=bus,
        )
    finally:
        db.close()
        shutil.rmtree(base, ignore_errors=True)


def make_sandbox(
    env: SimpleNamespace,
    *,
    role: str = "frontend",
    ownership: tuple[str, ...] = ("**",),
    executor: Any = None,
    orchestrator: Any = None,
    profile: Any = None,
) -> ToolSandbox:
    return ToolSandbox(
        executor if executor is not None else env.executor,
        env.db,
        workspace_root=str(env.workspace),
        role_profile=profile if profile is not None else default_profile(role),
        ownership=ownership,
        session_id=env.session,
        orchestrator=orchestrator,
        event_bus=env.bus,
        run_id="run-test",
        card_id="card-test",
    )


async def call(sandbox: ToolSandbox, name: str, **arguments: Any):
    return await sandbox.execute(
        ToolInvocation(tool_name=name, arguments=arguments),
        worker_id="wk-test",
        working_directory=str(sandbox._root),
    )


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def latest_anchor(env: SimpleNamespace, rel: str) -> dict[str, Any]:
    rows = env.db.list_anchors(env.session, workspace_key="session", target_path=rel)
    assert rows, f"没有 {rel} 的锚点"
    return max(rows, key=lambda row: float(row["last_verified_at"]))


# ---------------------------------------------------------------------------
# 防线 1：白名单物理裁切
# ---------------------------------------------------------------------------


def test_forbidden_roles_have_no_write_tools_in_schema(env: SimpleNamespace) -> None:
    for role in WRITE_FORBIDDEN_ROLES:
        sandbox = make_sandbox(env, role=role, ownership=())
        names = {str(item["name"]) for item in sandbox.tool_definitions()}
        assert names, f"{role} 连只读工具都没有，schema 构建失败"
        assert names.isdisjoint(WRITE_TOOL_NAMES), f"{role} 拿到了写工具：{names}"
        if role in READONLY_EXEC_ROLES:
            # B-D11：只读角色保留 run_command，但调用期只能跑白名单命令。
            assert "run_command" in names, f"{role} 丢了取证用的 run_command"
        else:
            assert names.isdisjoint(EXEC_TOOLS), f"{role} 拿到了执行工具：{names}"
        assert READ_TOOL_NAMES & names, f"{role} 应保留只读工具"


def test_verifier_schema_has_web_tools_without_touching_write_surface(
    env: SimpleNamespace,
) -> None:
    """B-D16：verifier 补齐 ``web`` 组后能拿到联网只读工具，且写/执行面不变。

    ToolSandbox 下发的 schema 必须同时满足：
    - 含 ``web_search`` / ``web_extract``（结构化信源 + ``used_source`` 审计）；
    - 新增的只有 web 组，写/执行簇与加组前完全一致（不扩大写权限）。
    """

    baseline = make_sandbox(
        env,
        role="verifier",
        ownership=(),
        executor=ComposedExecutor([builtin_tools]),
    )
    baseline_names = {str(item["name"]) for item in baseline.tool_definitions()}

    executor = ComposedExecutor([builtin_tools, web_tools])
    sandbox = make_sandbox(env, role="verifier", ownership=(), executor=executor)
    names = {str(item["name"]) for item in sandbox.tool_definitions()}

    assert {"web_search", "web_extract"} <= names, f"verifier 没拿到 web 工具：{sorted(names)}"
    # web 组只带来只读联网工具，不新增任何写/执行工具。
    assert names - baseline_names == {"web_search", "web_extract"}
    assert names & WRITE_EXEC_TOOLS == baseline_names & WRITE_EXEC_TOOLS == {
        "write_file",
        "edit_file",
        "run_command",
    }
    # delete_file 仍受 ToolSpec.roles 限制，verifier 依旧拿不到。
    assert "delete_file" not in names


# ---------------------------------------------------------------------------
# B-D11：只读角色的命令白名单
# ---------------------------------------------------------------------------


def test_readonly_command_whitelist_accepts_git_status_and_rejects_writes() -> None:
    assert is_readonly_command("git status --short")[0] is True
    assert is_readonly_command("git log -3 --oneline")[0] is True
    assert is_readonly_command("rg --files-with-matches foo src")[0] is True
    assert is_readonly_command("git push origin main")[0] is False
    assert is_readonly_command("git commit -m x")[0] is False
    assert is_readonly_command("rm -rf build")[0] is False
    assert is_readonly_command("cat a.txt > b.txt")[0] is False
    assert is_readonly_command("echo hi && rm -rf x")[0] is False


def test_researcher_run_command_is_gated_by_allowlist(env: SimpleNamespace) -> None:
    sandbox = make_sandbox(env, role="researcher", ownership=())
    allowed = asyncio.run(call(sandbox, "run_command", command="git status --short"))
    assert allowed.error_code == "", allowed
    denied = asyncio.run(call(sandbox, "run_command", command="rm -rf src"))
    assert denied.ok is False
    assert denied.error_code in {"READONLY_COMMAND_DENIED", "DESTRUCTIVE_COMMAND"}, denied.error_code


def test_frontend_schema_contains_write_tools_and_delete_role_filter(env: SimpleNamespace) -> None:
    frontend = make_sandbox(env, role="frontend", ownership=("**",))
    names = {str(item["name"]) for item in frontend.tool_definitions()}
    assert WRITE_EXEC_TOOLS <= names

    docs = make_sandbox(env, role="docs", ownership=("**",))
    docs_names = {str(item["name"]) for item in docs.tool_definitions()}
    # delete_file 的 ToolSpec.roles 只放 frontend/backend
    assert "delete_file" not in docs_names
    assert "write_file" in docs_names and "run_command" in docs_names


def test_tool_overrides_can_disable_one_tool(env: SimpleNamespace) -> None:
    profile = default_profile("frontend")
    profile.tool_overrides["run_command"] = False
    sandbox = make_sandbox(env, profile=profile)
    names = {str(item["name"]) for item in sandbox.tool_definitions()}
    assert "run_command" not in names
    assert "write_file" in names
    assert sandbox._allowed_names and "run_command" not in sandbox._allowed_names


# ---------------------------------------------------------------------------
# 防线 2：路径围禁
# ---------------------------------------------------------------------------


async def test_relative_escape_blocked_and_no_file(env: SimpleNamespace) -> None:
    sandbox = make_sandbox(env, role="frontend", ownership=("**",))
    outside = env.base / "outside.txt"
    result = await call(sandbox, "write_file", path="../../outside.txt", content="pwn")
    assert result.ok is False
    assert result.error_code == "PATH_ESCAPE"
    assert not outside.exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows 盘符切换才有意义")
async def test_absolute_drive_switch_blocked(env: SimpleNamespace) -> None:
    sandbox = make_sandbox(env, role="frontend", ownership=("**",))
    probe = Path("C:/Windows/devswarm_sandbox_probe.txt")
    result = await call(sandbox, "write_file", path=str(probe), content="pwn")
    assert result.error_code == "PATH_ESCAPE"
    assert not probe.exists()


async def test_architect_read_escape_blocked(env: SimpleNamespace) -> None:
    sandbox = make_sandbox(env, role="architect", ownership=())
    result = await call(sandbox, "read_file", path="../../../etc/passwd")
    assert result.error_code == "PATH_ESCAPE"


@pytest.mark.skipif(os.name != "nt", reason="junction 仅为 Windows 语义")
async def test_junction_escape_blocked(env: SimpleNamespace) -> None:
    import subprocess

    outside = env.base / "outside_dir"
    outside.mkdir()
    link = env.workspace / "link"
    created = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(outside)],
        capture_output=True,
        text=True,
        errors="replace",
    )
    if created.returncode != 0 or not link.exists():
        pytest.skip(f"无法创建 junction：{created.stderr or created.stdout}")
    try:
        sandbox = make_sandbox(env, role="frontend", ownership=("**",))
        result = await call(sandbox, "write_file", path="link/evil.txt", content="pwn")
        assert result.error_code == "PATH_ESCAPE"
        assert not (outside / "evil.txt").exists()
    finally:
        os.rmdir(link)


# ---------------------------------------------------------------------------
# 防线 3：ownership + Write-Before-Fresh-Read
# ---------------------------------------------------------------------------


async def test_delete_outside_ownership_is_not_owned(env: SimpleNamespace) -> None:
    target = env.workspace / "backend" / "app.py"
    target.parent.mkdir(parents=True)
    target.write_text("print(1)\n", encoding="utf-8")
    sandbox = make_sandbox(env, role="frontend", ownership=("frontend/**",))

    result = await call(sandbox, "delete_file", path="backend/app.py")
    assert result.error_code == "NOT_OWNED"
    assert target.exists()


async def test_write_existing_without_anchor_is_unread(env: SimpleNamespace) -> None:
    target = env.workspace / "backend" / "app.py"
    target.parent.mkdir(parents=True)
    target.write_text("original\n", encoding="utf-8")
    sandbox = make_sandbox(env, role="frontend", ownership=("backend/**",))

    result = await call(sandbox, "write_file", path="backend/app.py", content="hijack\n")
    assert result.error_code == "WRITE_UNREAD_FILE"
    assert target.read_text(encoding="utf-8") == "original\n"


async def test_external_change_stale_anchor_then_read_regrounds(env: SimpleNamespace) -> None:
    target = env.workspace / "backend" / "app.py"
    target.parent.mkdir(parents=True)
    target.write_text("v1\n", encoding="utf-8")
    sandbox = make_sandbox(env, role="frontend", ownership=("backend/**",))

    read = await call(sandbox, "read_file", path="backend/app.py")
    assert read.ok is True
    anchor = latest_anchor(env, "backend/app.py")
    assert anchor["status"] == "fresh"
    assert anchor["content_sha256"] == sha256_of(target)

    # 外部变更（不经过沙箱）：磁盘哈希偏离锚点
    target.write_text("v2-external\n", encoding="utf-8")

    blocked = await call(sandbox, "write_file", path="backend/app.py", content="v3\n")
    assert blocked.error_code == "WRITE_STALE_ANCHOR"
    assert target.read_text(encoding="utf-8") == "v2-external\n"
    assert latest_anchor(env, "backend/app.py")["status"] == "stale"

    reground = await call(sandbox, "read_file", path="backend/app.py")
    assert reground.ok is True
    allowed = await call(sandbox, "write_file", path="backend/app.py", content="v3\n")
    assert allowed.ok is True, allowed.content
    assert target.read_text(encoding="utf-8") == "v3\n"


async def test_explicit_stale_anchor_status_blocks_write(env: SimpleNamespace) -> None:
    target = env.workspace / "backend" / "app.py"
    target.parent.mkdir(parents=True)
    target.write_text("v1\n", encoding="utf-8")
    env.db.upsert_context_anchor(
        session_id=env.session,
        anchor_type="file",
        target_path="backend/app.py",
        content_sha256=sha256_of(target),
        file_size=target.stat().st_size,
        status="stale",
        stale_reason="外部工具改动",
    )
    sandbox = make_sandbox(env, role="frontend", ownership=("backend/**",))
    result = await call(sandbox, "edit_file", path="backend/app.py", target="v1", replacement="v2")
    assert result.error_code == "WRITE_STALE_ANCHOR"
    assert target.read_text(encoding="utf-8") == "v1\n"


async def test_ownership_glob_matches_nested_new_file(env: SimpleNamespace) -> None:
    sandbox = make_sandbox(env, role="frontend", ownership=("backend/**",))
    result = await call(
        sandbox, "write_file", path="backend/deep/pkg/new_module.py", content="x = 1\n"
    )
    assert result.ok is True, result.content
    assert (env.workspace / "backend" / "deep" / "pkg" / "new_module.py").exists()


async def test_empty_ownership_is_read_only(env: SimpleNamespace) -> None:
    sandbox = make_sandbox(env, role="frontend", ownership=())
    result = await call(sandbox, "write_file", path="new.py", content="x = 1\n")
    assert result.error_code == "NOT_OWNED"
    assert not (env.workspace / "new.py").exists()


# ---------------------------------------------------------------------------
# 防线 4：危险命令 + 后置重扫 + 直读上限
# ---------------------------------------------------------------------------


async def test_destructive_command_blocked_before_execution(env: SimpleNamespace) -> None:
    recorder = RecordingExecutor(env.executor)
    sandbox = make_sandbox(env, role="frontend", ownership=("**",), executor=recorder)

    result = await call(sandbox, "run_command", command="rm -rf /")
    assert result.ok is False
    assert result.error_code == "DESTRUCTIVE_COMMAND"
    assert recorder.calls == []  # 底层工具一次都没被调用


async def test_run_command_refreshes_anchor_and_emits_stale_event(env: SimpleNamespace) -> None:
    sandbox = make_sandbox(env, role="frontend", ownership=("**",))
    foo = env.workspace / "foo.py"

    seeded = await call(sandbox, "write_file", path="foo.py", content="old = 1\n")
    assert seeded.ok is True, seeded.content
    sha_before = sha256_of(foo)
    anchor_before = latest_anchor(env, "foo.py")
    assert anchor_before["status"] == "fresh"
    assert anchor_before["content_sha256"] == sha_before
    assert latest_anchor(env, "foo.py")["file_size"] == foo.stat().st_size

    bus_before = len(env.bus.events)
    result = await call(sandbox, "run_command", command="echo x > foo.py")
    assert result.ok is True, result.content

    sha_after = sha256_of(foo)
    assert sha_after != sha_before
    anchor_after = latest_anchor(env, "foo.py")
    assert anchor_after["status"] == "fresh"
    assert anchor_after["content_sha256"] == sha_after
    assert anchor_after["file_size"] == foo.stat().st_size

    new_events = env.bus.events[bus_before:]
    stale_events = [
        event
        for event in new_events
        if str(getattr(event.get("type"), "value", event.get("type")))
        == "context.stale.detected"
    ]
    assert stale_events, f"未发 context.stale.detected：{[e.get('type') for e in new_events]}"
    payload = stale_events[0]["payload"]
    assert "foo.py" in payload["modified"]


async def test_architect_fourth_read_hits_cap(env: SimpleNamespace) -> None:
    target = env.workspace / "notes" / "a.txt"
    target.parent.mkdir(parents=True)
    target.write_text("hello\n", encoding="utf-8")
    orchestrator = StubOrchestrator(cap=3)
    sandbox = make_sandbox(
        env, role="architect", ownership=(), orchestrator=orchestrator
    )

    for _ in range(3):
        result = await call(sandbox, "read_file", path="notes/a.txt")
        assert result.ok is True, result.content
    blocked = await call(sandbox, "read_file", path="notes/a.txt")
    assert blocked.error_code == "READ_CAP_EXCEEDED"
    assert "read_file" in blocked.content or "直读" in blocked.content


async def test_architect_local_cap_without_orchestrator(env: SimpleNamespace) -> None:
    target = env.workspace / "notes" / "a.txt"
    target.parent.mkdir(parents=True)
    target.write_text("hello\n", encoding="utf-8")
    sandbox = make_sandbox(env, role="architect", ownership=())

    for _ in range(3):
        assert (await call(sandbox, "read_file", path="notes/a.txt")).ok is True
    blocked = await call(sandbox, "read_file", path="notes/a.txt")
    assert blocked.error_code == "READ_CAP_EXCEEDED"


# ---------------------------------------------------------------------------
# 日志 / 放行 / 协议
# ---------------------------------------------------------------------------


async def test_read_file_allowed_and_logged_ok(env: SimpleNamespace) -> None:
    target = env.workspace / "README.md"
    target.write_text("# hi\n", encoding="utf-8")
    sandbox = make_sandbox(env, role="frontend", ownership=("**",))

    result = await call(sandbox, "read_file", path="README.md")
    assert result.ok is True
    assert result.tool_name == "read_file"
    assert result.activity_kind == "reading"

    logs = env.db.list_tool_logs(env.session)
    assert logs[-1]["tool_name"] == "read_file"
    assert logs[-1]["status"] == "ok"
    assert logs[-1]["actor_role"] == "frontend"
    assert logs[-1]["run_id"] == "run-test"


async def test_all_blocks_write_blocked_logs_with_reason(env: SimpleNamespace) -> None:
    app = env.workspace / "backend" / "app.py"
    app.parent.mkdir(parents=True)
    app.write_text("original\n", encoding="utf-8")

    # 1) 路径逃逸
    escape = make_sandbox(env, role="frontend", ownership=("**",))
    assert (await call(escape, "write_file", path="../../escape.txt", content="x")).error_code == "PATH_ESCAPE"
    # 2) 非 ownership
    not_owned = make_sandbox(env, role="frontend", ownership=("frontend/**",))
    assert (await call(not_owned, "delete_file", path="backend/app.py")).error_code == "NOT_OWNED"
    # 3) 未读先写
    unread = make_sandbox(env, role="frontend", ownership=("backend/**",))
    assert (await call(unread, "write_file", path="backend/app.py", content="x")).error_code == "WRITE_UNREAD_FILE"
    # 4) 危险命令
    destructive = make_sandbox(env, role="frontend", ownership=("**",))
    assert (await call(destructive, "run_command", command="git reset --hard")).error_code == "DESTRUCTIVE_COMMAND"

    logs = env.db.list_tool_logs(env.session)
    blocked = [row for row in logs if row["status"] == "blocked"]
    assert len(blocked) == 4, [row["tool_name"] for row in blocked]
    joined = "\n".join(row["result_summary"] for row in blocked)
    for code in ("PATH_ESCAPE", "NOT_OWNED", "WRITE_UNREAD_FILE", "DESTRUCTIVE_COMMAND"):
        assert code in joined, f"{code} 没有落到 status='blocked' 的日志里"
    assert all(row["actor_role"] == "frontend" for row in blocked)
    assert any(row["args"].get("path") == "backend/app.py" for row in blocked)


async def test_forbidden_role_cannot_execute_write_even_if_called(env: SimpleNamespace) -> None:
    sandbox = make_sandbox(env, role="architect", ownership=("**",))
    result = await call(sandbox, "write_file", path="architect.txt", content="x")
    assert result.error_code == "TOOL_FORBIDDEN"
    assert not (env.workspace / "architect.txt").exists()
    assert any(
        row["status"] == "blocked" and row["tool_name"] == "write_file"
        for row in env.db.list_tool_logs(env.session)
    )


async def test_edit_file_business_error_code_survives_composed_executor(
    env: SimpleNamespace,
) -> None:
    target = env.workspace / "backend" / "app.py"
    target.parent.mkdir(parents=True)
    target.write_text("unique line\n", encoding="utf-8")
    sandbox = make_sandbox(env, role="frontend", ownership=("backend/**",))

    assert (await call(sandbox, "read_file", path="backend/app.py")).ok is True
    result = await call(
        sandbox, "edit_file", path="backend/app.py", target="missing-needle", replacement="x"
    )
    assert result.ok is False
    assert result.error_code == "NO_MATCH"
    assert target.read_text(encoding="utf-8") == "unique line\n"
    assert any(
        row["status"] == "error" and "NO_MATCH" in row["result_summary"]
        for row in env.db.list_tool_logs(env.session)
    )


def test_sandbox_satisfies_tool_executor_protocol(env: SimpleNamespace) -> None:
    sandbox = make_sandbox(env)
    assert isinstance(sandbox, ToolExecutor)
    definitions = sandbox.tool_definitions()
    assert definitions
    for definition in definitions:
        assert {"name", "description", "parameters"} <= set(definition)
