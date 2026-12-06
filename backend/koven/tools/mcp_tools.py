"""运行时 MCP 工具桥接（把已启用的 stdio MCP Server 接进智能体工具执行链）。

分层位置：第 3 层（``tools``），只依赖第 1 层 ``integrations.mcp_client``、
``storage.layout`` 与同层 ``tools.base`` / ``runtime.interfaces``，不反向依赖
``api`` 或 ``harness``。

核心设计：
1. 读取 ``<home>/config/mcp_servers.json`` 中 ``enabled=True`` 的服务器记录，
   按文件 mtime 自动感知启停/增删变化，无需重启服务；
2. 维护 ``server_id -> MCPClient`` 常驻连接池（避免每次工具调用重复拉起浏览器/Node
   子进程），``close_all()`` 在服务退出或配置失效时干净关闭子进程；
3. 单个 MCP 服务器拉起失败只打 warning 跳过，绝不拖垮整个会话；
4. 自动跳过与内置工具重名的声明，保证内置工具优先不被覆盖；
5. ``execute()`` 通过 ``asyncio.to_thread`` 调用同步 ``MCPClient.call_tool``，
   不阻塞 FastAPI / uvicorn 事件循环，断连时自动重连重试一次。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from koven.integrations.mcp_client import (
    MCPClient,
    MCPClientError,
    MCPToolError,
    SecretResolver,
    load_servers,
)
from koven.runtime.interfaces import ToolExecutionResult
from koven.storage.layout import AppPaths
from koven.tools.base import ToolContext, ToolSpec

__all__ = [
    "McpToolManager",
    "McpToolModule",
]

_LOGGER = logging.getLogger(__name__)
_DEFAULT_MCP_TIMEOUT_S = 60.0


def _infer_write(tool_name: str, server_record: Mapping[str, Any]) -> bool:
    """保守推断 MCP 工具是否属于写/执行类，供只读模式与审批策略参考。"""
    lowered = tool_name.lower()
    if lowered.startswith("browser_"):
        # 浏览器交互（含导航/点击/输入）归入执行类，由 roles/registry.py 的 browser 能力组控制
        return lowered not in {
            "browser_snapshot",
            "browser_screenshot",
            "browser_take_screenshot",
            "browser_console",
            "browser_eval",
        }
    write_hints = (
        "write",
        "edit",
        "delete",
        "remove",
        "create",
        "update",
        "exec",
        "run",
        "click",
        "type",
        "press",
        "install",
        "apply",
    )
    if any(token in lowered for token in write_hints):
        return True
    return str(server_record.get("risk_level") or "").lower() == "high"


def _normalize_parameters(raw: Any) -> dict[str, Any]:
    if isinstance(raw, Mapping):
        params = dict(raw)
        params.setdefault("type", "object")
        params.setdefault("properties", {})
        return params
    return {"type": "object", "properties": {}}


def _format_mcp_content(result: Mapping[str, Any]) -> str:
    """把 MCP tools/call 返回的 content 数组格式化为模型可读文本。"""
    content = result.get("content")
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return json.dumps(result, ensure_ascii=False, default=str)
    parts: list[str] = []
    for block in content:
        if not isinstance(block, Mapping):
            parts.append(str(block))
            continue
        btype = str(block.get("type") or "")
        if btype == "text":
            parts.append(str(block.get("text") or ""))
        elif btype == "image":
            mime = str(block.get("mimeType") or "image/png")
            data = str(block.get("data") or "")
            parts.append(f"[image {mime}, base64_len={len(data)}]")
        elif btype == "resource":
            res = block.get("resource")
            parts.append(json.dumps(res, ensure_ascii=False, default=str))
        else:
            parts.append(json.dumps(dict(block), ensure_ascii=False, default=str))
    return "\n".join(p for p in parts if p).strip() or "(empty)"


class McpToolModule:
    """满足 :class:`ToolModule` 协议的快照视图，供 :class:`ComposedExecutor` 挂载。"""

    def __init__(
        self,
        manager: "McpToolManager",
        specs: Sequence[ToolSpec],
        routing: Mapping[str, str],
    ) -> None:
        self._manager = manager
        self.SPECS: tuple[ToolSpec, ...] = tuple(specs)
        self._routing: dict[str, str] = dict(routing)

    async def execute(
        self,
        ctx: ToolContext,
        name: str,
        args: Mapping[str, Any],
    ) -> ToolExecutionResult:
        server_id = self._routing.get(name)
        if not server_id:
            return ToolExecutionResult(
                tool_name=name,
                ok=False,
                content=f"[MCP_TOOL_NOT_FOUND] 未找到 MCP 工具 {name!r}",
                error_code="MCP_TOOL_NOT_FOUND",
            )
        return await self._manager.call_tool(server_id, name, args)


class McpToolManager:
    """已启用 MCP Server 的连接池与工具注册快照管理器。"""

    def __init__(
        self,
        *,
        paths: AppPaths | str | os.PathLike[str] | None = None,
        vault: SecretResolver | None = None,
        timeout_s: float = _DEFAULT_MCP_TIMEOUT_S,
        reserved_names: Iterable[str] = (),
    ) -> None:
        self._paths = paths
        self._vault = vault
        self._timeout_s = float(timeout_s)
        self._reserved: frozenset[str] = frozenset(reserved_names)

        self._lock = threading.RLock()
        self._clients: dict[str, MCPClient] = {}
        self._records: dict[str, dict[str, Any]] = {}
        self._specs: tuple[ToolSpec, ...] = ()
        self._routing: dict[str, str] = {}
        self._config_mtime_ns: int = -1

    def _current_mtime_ns(self) -> int:
        try:
            if isinstance(self._paths, AppPaths):
                path = self._paths.config_dir / "mcp_servers.json"
            elif self._paths is not None:
                path = Path(self._paths) / "config" / "mcp_servers.json"
            else:
                path = AppPaths().config_dir / "mcp_servers.json"
            return path.stat().st_mtime_ns
        except OSError:
            return 0

    def invalidate(self) -> None:
        """显式失效缓存并关闭旧连接（MCP 安装/启停/卸载后调用）。"""
        with self._lock:
            self._config_mtime_ns = -1
            self._close_clients_locked()
            self._records.clear()
            self._specs = ()
            self._routing.clear()

    def close_all(self) -> None:
        """关闭所有常驻 MCP 子进程。"""
        with self._lock:
            self._close_clients_locked()
            self._specs = ()
            self._routing.clear()

    def _close_clients_locked(self) -> None:
        for sid, client in list(self._clients.items()):
            try:
                client.close()
            except Exception as exc:  # noqa: BLE001
                _LOGGER.debug("关闭 MCP 客户端 %s 时出错：%s", sid, exc)
        self._clients.clear()

    def _ensure_loaded_locked(self) -> None:
        mtime = self._current_mtime_ns()
        if mtime == self._config_mtime_ns:
            return

        # 配置文件变更：关闭旧连接并重新发现
        self._close_clients_locked()
        self._records.clear()
        self._specs = ()
        self._routing.clear()
        self._config_mtime_ns = mtime

        try:
            records = load_servers(self._paths)
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning("读取 mcp_servers.json 失败，跳过 MCP 工具加载：%s", exc)
            return

        specs: list[ToolSpec] = []
        routing: dict[str, str] = {}
        seen: set[str] = set(self._reserved)

        for rec in records:
            if not isinstance(rec, Mapping) or not rec.get("enabled"):
                continue
            sid = str(rec.get("id") or "").strip()
            cmd = str(rec.get("command") or "").strip()
            if not sid or not cmd:
                continue
            record_copy = dict(rec)
            self._records[sid] = record_copy

            try:
                client = MCPClient.from_record(
                    record_copy,
                    vault=self._vault,
                    timeout_s=self._timeout_s,
                )
                client.start()
                raw_tools = client.tools_list()
                self._clients[sid] = client
            except Exception as exc:  # noqa: BLE001
                _LOGGER.warning("启动 MCP 服务器 %s 失败，已跳过：%s", sid, exc)
                try:
                    client.close()  # type: ignore[possibly-undefined]
                except Exception:  # noqa: BLE001
                    pass
                continue

            for item in raw_tools or ():
                if not isinstance(item, Mapping):
                    continue
                tname = str(item.get("name") or "").strip()
                if not tname or tname in seen:
                    continue
                seen.add(tname)
                desc = str(item.get("description") or f"MCP tool {tname} ({sid})").strip()
                params = _normalize_parameters(item.get("inputSchema"))
                spec = ToolSpec(
                    name=tname,
                    description=f"[MCP:{sid}] {desc}",
                    parameters=params,
                    write=_infer_write(tname, record_copy),
                    roles=(),
                    modes=(),
                    dynamic=True,
                )
                specs.append(spec)
                routing[tname] = sid

        self._specs = tuple(specs)
        self._routing = routing

    def as_tool_module(self, *, reserved_names: Iterable[str] = ()) -> McpToolModule:
        """返回一个快照 :class:`McpToolModule` 供 ``ComposedExecutor`` 挂载。"""
        with self._lock:
            self._ensure_loaded_locked()
            extra_reserved = frozenset(reserved_names)
            if not extra_reserved:
                return McpToolModule(self, self._specs, self._routing)
            filtered_specs = tuple(s for s in self._specs if s.name not in extra_reserved)
            filtered_routing = {
                k: v for k, v in self._routing.items() if k not in extra_reserved
            }
            return McpToolModule(self, filtered_specs, filtered_routing)

    def _call_tool_sync(
        self, server_id: str, tool_name: str, arguments: Mapping[str, Any]
    ) -> dict[str, Any]:
        with self._lock:
            client = self._clients.get(server_id)
            record = self._records.get(server_id)
            if client is None and record is not None:
                client = MCPClient.from_record(
                    record, vault=self._vault, timeout_s=self._timeout_s
                )
                client.start()
                self._clients[server_id] = client
        if client is None:
            raise MCPClientError(f"MCP 服务器 {server_id!r} 未启动或已禁用")
        try:
            return client.call_tool(tool_name, dict(arguments or {}))
        except MCPToolError:
            raise
        except MCPClientError:
            # 进程意外退出时自动重连重试一次
            with self._lock:
                record = self._records.get(server_id)
                old = self._clients.pop(server_id, None)
                if old is not None:
                    try:
                        old.close()
                    except Exception:  # noqa: BLE001
                        pass
                if record is None:
                    raise
                fresh = MCPClient.from_record(
                    record, vault=self._vault, timeout_s=self._timeout_s
                )
                fresh.start()
                self._clients[server_id] = fresh
            return fresh.call_tool(tool_name, dict(arguments or {}))

    async def call_tool(
        self,
        server_id: str,
        tool_name: str,
        arguments: Mapping[str, Any] | None = None,
    ) -> ToolExecutionResult:
        """异步调用 MCP 工具（在线程池执行阻塞 stdio I/O），返回结构化结果。"""
        activity = "searching" if tool_name.lower().startswith(("browser_", "web_")) else "thinking"
        try:
            raw = await asyncio.to_thread(
                self._call_tool_sync, server_id, tool_name, dict(arguments or {})
            )
            return ToolExecutionResult(
                tool_name=tool_name,
                ok=True,
                content=_format_mcp_content(raw),
                activity_kind=activity,
            )
        except MCPToolError as exc:
            return ToolExecutionResult(
                tool_name=tool_name,
                ok=False,
                content=f"[MCP_TOOL_ERROR] {exc}",
                error_code="MCP_TOOL_ERROR",
                activity_kind=activity,
            )
        except Exception as exc:  # noqa: BLE001
            return ToolExecutionResult(
                tool_name=tool_name,
                ok=False,
                content=f"[MCP_CALL_FAILED] {type(exc).__name__}: {exc}",
                error_code="MCP_CALL_FAILED",
                activity_kind=activity,
            )
