"""MCP 运行时工具桥接、内置浏览器增强与目录项单测。"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from koven.harness import loop as harness_loop
from koven.harness import tools as harness_tools
from koven.harness.executor import ToolExecutor
from koven.harness.types import RunPolicy
from koven.integrations import mcp_catalog
from koven.integrations.builtin_mcp import browser_server
from koven.roles.profiles import default_profile
from koven.runtime.tool_sandbox import ToolSandbox
from koven.storage.layout import AppPaths
from koven.tools import builtin_tools
from koven.tools.base import ComposedExecutor, ToolContext, ToolSpec
from koven.tools.mcp_tools import McpToolManager, McpToolModule


def _write_mcp_servers(paths: AppPaths, servers: list[dict[str, Any]]) -> Path:
    cfg_dir = paths.config_dir
    cfg_dir.mkdir(parents=True, exist_ok=True)
    target = cfg_dir / "mcp_servers.json"
    target.write_text(
        json.dumps({"servers": servers}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return target


@pytest.mark.asyncio
async def test_mcp_tool_manager_real_demo_server_end_to_end(tmp_path: Path) -> None:
    """真实拉起内置 demo_server，挂进 ComposedExecutor 执行 echo / add 并热重载。"""
    paths = AppPaths(tmp_path)
    _write_mcp_servers(
        paths,
        [
            {
                "id": "demo-enabled",
                "name": "Demo MCP",
                "command": sys.executable,
                "args": ["-m", "koven.integrations.builtin_mcp.demo_server"],
                "enabled": True,
                "risk_level": "low",
            },
            {
                "id": "demo-disabled",
                "name": "Disabled MCP",
                "command": sys.executable,
                "args": ["-m", "koven.integrations.builtin_mcp.demo_server"],
                "enabled": False,
                "risk_level": "low",
            },
        ],
    )

    mgr = McpToolManager(paths=paths, timeout_s=15.0)
    try:
        mod = mgr.as_tool_module(reserved_names={"read_file"})
        names = {s.name for s in mod.SPECS}
        assert {"echo", "add", "server_info"}.issubset(names)

        executor = ComposedExecutor([builtin_tools, mod])
        ctx = ToolContext(session_id="s1", worktree_path=str(tmp_path))

        res_echo = await executor.execute(ctx, "echo", {"text": "hello-koven"})
        assert res_echo.ok is True
        assert "hello-koven" in res_echo.content

        res_add = await executor.execute(ctx, "add", {"a": 19, "b": 23})
        assert res_add.ok is True
        assert "42" in res_add.content

        # 修改 mcp_servers.json 禁用该服务器 -> mtime 变更自动热重载为空
        time.sleep(0.02)
        _write_mcp_servers(paths, [])
        mod_after = mgr.as_tool_module()
        assert mod_after.SPECS == ()
    finally:
        mgr.close_all()


def test_mcp_browser_tools_respect_role_sandbox(tmp_path: Path) -> None:
    """ToolSandbox 角色能力组红线：frontend/verifier 可见 browser_*，architect/security 被物理裁掉。"""
    mgr = McpToolManager(paths=AppPaths(tmp_path))
    fake_specs = (
        ToolSpec(
            name="browser_navigate",
            description="[MCP:playwright] navigate",
            parameters={"type": "object", "properties": {"url": {"type": "string"}}},
            write=True,
            dynamic=True,
        ),
        ToolSpec(
            name="browser_resize",
            description="[MCP:browser-builtin] resize",
            parameters={"type": "object", "properties": {}},
            write=True,
            dynamic=True,
        ),
        ToolSpec(
            name="browser_console",
            description="[MCP:browser-builtin] console",
            parameters={"type": "object", "properties": {}},
            write=False,
            dynamic=True,
        ),
    )
    fake_mod = McpToolModule(
        mgr,
        fake_specs,
        {s.name: "playwright" for s in fake_specs},
    )
    base_exec = ComposedExecutor([builtin_tools, fake_mod])

    fe_sandbox = ToolSandbox(
        base_exec,
        db=None,  # type: ignore[arg-type]
        workspace_root=str(tmp_path),
        role_profile=default_profile("frontend"),
        session_id="s1",
    )
    fe_names = {d["name"] for d in fe_sandbox.tool_definitions()}
    assert {"browser_navigate", "browser_resize", "browser_console"}.issubset(fe_names)

    arch_sandbox = ToolSandbox(
        base_exec,
        db=None,  # type: ignore[arg-type]
        workspace_root=str(tmp_path),
        role_profile=default_profile("architect"),
        session_id="s1",
    )
    arch_names = {d["name"] for d in arch_sandbox.tool_definitions()}
    assert "browser_navigate" not in arch_names
    assert "browser_resize" not in arch_names
    assert "browser_console" not in arch_names


def test_chat_executor_exposes_dynamic_mcp_schemas_and_respects_audit_mode() -> None:
    """Chat/Harness 路径：chat 模式暴露动态 MCP 工具，audit 只读模式自动过滤写/交互类 MCP 工具。"""
    read_spec = ToolSpec(
        name="browser_console",
        description="[MCP:browser] read console",
        parameters={"type": "object", "properties": {}},
        write=False,
        dynamic=True,
    )
    write_spec = ToolSpec(
        name="browser_click",
        description="[MCP:browser] click",
        parameters={"type": "object", "properties": {}},
        write=True,
        dynamic=True,
    )
    merged = dict(harness_tools.REGISTRY)
    for sp in (read_spec, write_spec):
        merged[sp.name] = harness_tools.ToolBinding(
            spec=sp,
            module="mcp_tools",
            handler=lambda ctx, args: None,
            write=sp.write,
            roles=(),
            modes=(),
            activity=sp.activity_kind,
        )

    executor = ToolExecutor(registry=merged)
    chat_policy = RunPolicy(role="architect", mode="chat")
    chat_names = {item["function"]["name"] for item in harness_loop._tool_schemas(chat_policy, executor)}
    assert "browser_console" in chat_names
    assert "browser_click" in chat_names

    audit_policy = RunPolicy(role="architect", mode="audit")
    audit_names = {item["function"]["name"] for item in harness_loop._tool_schemas(audit_policy, executor)}
    assert "browser_console" in audit_names
    assert "browser_click" not in audit_names


def test_browser_server_new_tools_and_diagnostics_buffer() -> None:
    """验证 browser_server 新增的 resize/console/wait_for 工具声明与控制台/网络错误缓冲。"""
    tool_names = {t.name for t in browser_server.build_tools()}
    assert {"browser_resize", "browser_console", "browser_wait_for"}.issubset(tool_names)

    session = browser_server._BrowserSession()
    handlers: dict[str, Any] = {}

    class _FakePage:
        def on(self, event: str, fn: Any) -> None:
            handlers[event] = fn

    session._attach_page_listeners(_FakePage())

    class _Msg:
        def __init__(self, level: str, text: str) -> None:
            self.type = level
            self.text = text

    class _Resp:
        def __init__(self, status: int, url: str) -> None:
            self.status = status
            self.url = url

    handlers["console"](_Msg("log", "ignored info"))
    handlers["console"](_Msg("warning", "minor warn"))
    handlers["console"](_Msg("error", "TypeError: boom"))
    handlers["pageerror"](RuntimeError("uncaught"))
    handlers["response"](_Resp(200, "http://127.0.0.1/ok"))
    handlers["response"](_Resp(500, "http://127.0.0.1/fail"))

    err_only = session.read_diagnostics(include_warnings=False, clear=False)
    assert err_only["console_error_count"] == 2
    assert err_only["network_error_count"] == 1

    with_warn = session.read_diagnostics(include_warnings=True, clear=True)
    assert with_warn["console_error_count"] == 3
    after_clear = session.read_diagnostics(include_warnings=True, clear=False)
    assert after_clear["console_error_count"] == 0
    assert after_clear["network_error_count"] == 0


def test_mcp_catalog_contains_browser_entries() -> None:
    ids = {e.id for e in mcp_catalog.CATALOG}
    assert {"playwright", "chrome-devtools", "browser-builtin"}.issubset(ids)
