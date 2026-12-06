#!/usr/bin/env python3
"""导出后端能力面（HTTP + WS + CLI + 桌面 IPC）到 docs/API-SURFACE.md。

用途：换 UI（浏览器 / CLI / 桌面）时先看这一份，知道有哪些能力、走哪条通道、
哪些是桌面专属。HTTP 部分直接读 FastAPI 的 OpenAPI，避免手抄漂移。

    cd backend && .venv/Scripts/python.exe ../scripts/export_api_surface.py
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))
os.environ.setdefault("KOVEN_HOME", str(ROOT / ".tmp" / "dev-home"))

from koven.api.app import create_app  # noqa: E402

OUT = ROOT / "docs" / "API-SURFACE.md"


def http_rows() -> dict[str, list[tuple[str, str, str]]]:
    spec = create_app().openapi()
    groups: dict[str, list[tuple[str, str, str]]] = {}
    for path, operations in sorted(spec.get("paths", {}).items()):
        for method, op in operations.items():
            if method.lower() not in {"get", "post", "put", "patch", "delete"}:
                continue
            tags = op.get("tags") or ["other"]
            tag = tags[0]
            summary = (op.get("summary") or "").strip()
            groups.setdefault(tag, []).append((method.upper(), path, summary))
    return groups


def cli_commands() -> list[str]:
    text = (BACKEND / "koven" / "cli.py").read_text(encoding="utf-8")
    return sorted(set(re.findall(r'add_parser\(\s*"([a-z][a-z0-9_-]*)"', text)))


def ipc_channels() -> list[tuple[str, str]]:
    text = (ROOT / "apps" / "desktop" / "shared" / "ipc.ts").read_text(encoding="utf-8")
    pairs = re.findall(r"^\s*(\w+):\s*'([^']+)'", text, re.M)
    return [(name, channel) for name, channel in pairs if channel.startswith(("ds:", "dialog:", "shell:", "clipboard:", "engine:", "diagnostics:", "theme:"))]


def main() -> int:
    groups = http_rows()
    commands = cli_commands()
    ipc = ipc_channels()
    total = sum(len(rows) for rows in groups.values())
    lines: list[str] = [
        "# 后端能力面（API surface）",
        "",
        "> 这份文件由 `scripts/export_api_surface.py` 从 FastAPI OpenAPI、`cli.py`、`shared/ipc.ts` 生成；",
        "> 换 UI 时先看这里。它不替代各模块的语义说明，但保证“有哪些入口”不会漏。",
        "",
        "## 三层通道",
        "",
        "| 通道 | 适用 UI | 入口 |",
        "|---|---|---|",
        "| HTTP `/api/v1/*` | 桌面 / 浏览器 / 任何客户端 | 本文件 §HTTP |",
        "| WebSocket `/ws/events` | 桌面 / 浏览器 | 先用 `POST /auth/ws-ticket` 换 ticket，再带 ticket 连接 |",
        "| CLI `koven ...` | 终端 | 本文件 §CLI |",
        "| Electron IPC | 仅桌面壳 | 本文件 §桌面 IPC（浏览器 UI 必须用 HTTP 或浏览器原生能力替代） |",
        "",
        "浏览器 UI 注意：后端已有 CORS（`null` / localhost 源）、所有 `/api/v1/*` 需要 `Authorization` 头（token）；",
        "文件选择/保存、打开资源管理器、原生主题这些 IPC 能力在浏览器里没有等价物，需要单独做 Web 版。",
        "",
        f"## HTTP（{total} 个操作，{len(groups)} 组）",
        "",
    ]
    for tag in sorted(groups):
        lines.append(f"### {tag}")
        lines.append("")
        lines.append("| 方法 | 路径 | 说明 |")
        lines.append("|---|---|---|")
        for method, path, summary in groups[tag]:
            lines.append(f"| {method} | `{path}` | {summary.replace('|', '/')} |")
        lines.append("")
    lines += [
        "## WebSocket",
        "",
        "- `GET /api/v1/auth/ws-ticket` → `{ticket}`（一次性，短时有效）",
        "- `WS /ws/events?ticket=...&since_seq=...`：服务端推送事件；收到 `sync.snapshot_required` 后重拉 snapshot。",
        "",
        "## CLI",
        "",
        "| 命令 |",
        "|---|",
        *[f"| `koven {command}` |" for command in commands],
        "",
        "## 桌面 IPC（浏览器 UI 不可用）",
        "",
        "| 名称 | 通道 |",
        "|---|---|",
        *[f"| {name} | `{channel}` |" for name, channel in ipc],
        "",
    ]
    OUT.write_text("\n".join(lines), encoding="utf-8")
    print(f"OK {OUT.relative_to(ROOT)} · {total} HTTP ops · {len(commands)} CLI · {len(ipc)} IPC")
    return 0


if __name__ == "__main__":
    sys.exit(main())
