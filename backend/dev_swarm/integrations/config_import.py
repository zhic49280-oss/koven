"""从本机 Hermes / Claude / Cursor 配置只读导入 MCP 扩展。

约束（P4-06）：

- **只读**：扫描阶段只 ``read_text`` + ``json.loads``，绝不写回源文件；
- 找不到已知路径时如实返回 ``detected=false``，不猜路径、不伪造条目；
- 导入是显式两步：先 ``scan_sources()`` 让 UI 展示条目数，确认后才调
  ``apply_import()`` 写入 Swarm 自己的 ``config/mcp_servers.json``；
- 只导入 MCP Server 的 command/args 元数据，环境变量明文不进入响应，也不搬移。

分层：本模块属于 ``integrations``（第 1 层），可依赖 ``storage`` 与同层
``mcp_client``；``api/imports.py`` 只做 HTTP 映射。
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from .mcp_client import MCPClientError, MCPConfigError, upsert_server, validate_server_id

__all__ = [
    "ImportItem",
    "ImportSource",
    "apply_import",
    "scan_sources",
    "source_payload",
]

_MAX_CONFIG_BYTES: Final = 2 * 1024 * 1024


@dataclass(frozen=True)
class ImportItem:
    """一条可导入的 MCP Server 元数据（不含 env 明文）。"""

    id: str
    name: str
    command: str
    args: tuple[str, ...]
    source_id: str
    source_path: str

    def payload(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "command": self.command,
            "args": list(self.args),
            "source_id": self.source_id,
            "source_path": self.source_path,
        }


@dataclass(frozen=True)
class ImportSource:
    id: str
    label: str
    paths: tuple[Path, ...]
    detected_paths: tuple[Path, ...] = field(default_factory=tuple)
    items: tuple[ImportItem, ...] = field(default_factory=tuple)

    @property
    def detected(self) -> bool:
        return len(self.detected_paths) > 0


def _env_path(name: str) -> Path | None:
    raw = os.environ.get(name, "").strip()
    return Path(raw) if raw else None


def _candidate_paths(source_id: str) -> tuple[Path, ...]:
    home = Path.home()
    local = _env_path("LOCALAPPDATA")
    roaming = _env_path("APPDATA")
    if source_id == "hermes":
        bases = [home / ".hermes", local / "hermes" if local else None]
        names = ("config.json", "mcp.json", "settings.json", "mcp_servers.json")
        out: list[Path] = []
        for base in bases:
            if base is None:
                continue
            out.extend(base / name for name in names)
            profiles = base / "profiles"
            if profiles.is_dir():
                out.extend(sorted(profiles.glob("*/config.json")))
        return tuple(out)
    if source_id == "claude":
        out = [home / ".claude.json", home / ".claude" / "settings.json"]
        if roaming:
            out.append(roaming / "Claude" / "claude_desktop_config.json")
        if local:
            out.append(local / "Claude" / "claude_desktop_config.json")
        return tuple(out)
    if source_id == "cursor":
        out = [home / ".cursor" / "mcp.json"]
        if roaming:
            out.extend(
                [
                    roaming / "Cursor" / "User" / "mcp.json",
                    roaming / "Cursor" / "User" / "settings.json",
                ]
            )
        return tuple(out)
    return ()


def _load_json(path: Path) -> dict[str, Any] | None:
    """只读解析；文件过大/损坏/非对象一律跳过，不影响其他来源。"""
    try:
        if path.stat().st_size > _MAX_CONFIG_BYTES:
            return None
        payload = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def _server_map(payload: dict[str, Any]) -> dict[str, Any]:
    for key in ("mcpServers", "mcp_servers"):
        value = payload.get(key)
        if isinstance(value, dict):
            return value
    mcp = payload.get("mcp")
    if isinstance(mcp, dict):
        servers = mcp.get("servers") or mcp.get("mcpServers")
        if isinstance(servers, dict):
            return servers
    return {}


def _items_from(path: Path, source_id: str, payload: dict[str, Any]) -> list[ImportItem]:
    items: list[ImportItem] = []
    for raw_id, raw in _server_map(payload).items():
        if not isinstance(raw, dict):
            continue
        server_id = str(raw_id).strip()
        command = str(raw.get("command") or "").strip()
        if not server_id or not command:
            continue
        try:
            validate_server_id(server_id)
        except MCPClientError:
            continue
        args_raw = raw.get("args")
        args: tuple[str, ...] = ()
        if isinstance(args_raw, list):
            args = tuple(str(value) for value in args_raw)
        items.append(
            ImportItem(
                id=server_id,
                name=str(raw.get("name") or server_id),
                command=command,
                args=args,
                source_id=source_id,
                source_path=str(path),
            )
        )
    return items


def scan_sources() -> list[ImportSource]:
    """扫描三个已知来源；同一 server 以首个出现路径为准（去重）。"""
    sources: list[ImportSource] = []
    seen: set[tuple[str, str, tuple[str, ...]]] = set()
    for source_id, label in (
        ("hermes", "Hermes"),
        ("claude", "Claude"),
        ("cursor", "Cursor"),
    ):
        detected: list[Path] = []
        items: list[ImportItem] = []
        for path in _candidate_paths(source_id):
            if not path.is_file():
                continue
            payload = _load_json(path)
            if payload is None:
                continue
            detected.append(path)
            for item in _items_from(path, source_id, payload):
                key = (item.id, item.command, item.args)
                if key in seen:
                    continue
                seen.add(key)
                items.append(item)
        sources.append(
            ImportSource(
                id=source_id,
                label=label,
                paths=_candidate_paths(source_id),
                detected_paths=tuple(detected),
                items=tuple(items),
            )
        )
    return sources


def source_payload(source: ImportSource) -> dict[str, Any]:
    """UI 契约：路径只给检测到的文件；条目不含任何 env/密钥。"""
    return {
        "id": source.id,
        "label": source.label,
        "detected": source.detected,
        "paths": [str(path) for path in source.detected_paths],
        "count": len(source.items),
        "items": [item.payload() for item in source.items],
    }


def apply_import(source_id: str, item_ids: list[str]) -> list[dict[str, Any]]:
    """把用户确认过的条目写入 Swarm 自己的 MCP 配置（不触碰源文件）。"""
    source = next((item for item in scan_sources() if item.id == source_id), None)
    if source is None or not source.detected:
        raise MCPConfigError(
            f"未检测到 {source_id} 配置，无法导入",
            hint="请确认对应工具已在本机安装并存在已知配置文件。",
        )
    wanted = {str(item).strip() for item in item_ids if str(item).strip()}
    selected = [item for item in source.items if item.id in wanted]
    if not selected:
        raise MCPConfigError(
            "没有可导入的条目",
            hint="请先刷新并勾选至少一个条目。",
        )
    imported: list[dict[str, Any]] = []
    for item in selected:
        record = upsert_server(
            item.id,
            command=item.command,
            args=item.args,
            name=item.name,
            description=f"从 {source.label} 配置只读导入",
            enabled=True,
            risk_level="medium",
            source="import",
        )
        imported.append({"id": record["id"], "name": record["name"]})
    return imported
