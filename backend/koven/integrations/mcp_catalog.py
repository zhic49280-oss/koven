"""精选 MCP 一键安装目录（Curated Catalog，05 P4-01）。

条目全部是**可执行的真实命令**：``requires`` 声明运行时依赖（``npx`` / ``uvx`` /
``node`` / ``python``），安装前一律先探测运行时；缺失就返回结构化诊断，绝不静默
假成功。``risk_level=high``（电脑操控 / 命令执行）必须由调用方显式 ``confirm``。

``python`` 条目指向随产品分发的内置 stdio Server（纯标准库），保证干净 Windows
沙箱在没有任何全局 Node/Python 包时也能 100% 一键安装跑通。
"""

from __future__ import annotations

import os
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from .mcp_client import MCPConfirmRequired, RISK_LEVELS

__all__ = [
    "CATALOG",
    "CatalogEntry",
    "catalog_payload",
    "get_entry",
    "materialize",
    "require_confirm",
    "runtime_status",
]

#: ``command`` 里使用该字面量时，安装期替换为当前进程的 Python 解释器。
PYTHON_SENTINEL: Final[str] = "python"


@dataclass(frozen=True)
class CatalogEntry:
    """一条精选 MCP 条目（不可变，避免运行期被 UI 改坏）。"""

    id: str
    name: str
    description: str
    command: str
    args: tuple[str, ...]
    requires: str
    risk_level: str
    category: str = "general"
    env_required: tuple[str, ...] = ()
    homepage: str = ""
    note: str = ""
    tags: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if self.risk_level not in RISK_LEVELS:
            raise ValueError(f"非法 risk_level：{self.risk_level!r}（{self.id}）")

    def descriptor(self) -> dict[str, Any]:
        """REST 返回的静态描述（运行时可用性由 :func:`catalog_payload` 补充）。"""
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "command": self.command,
            "args": list(self.args),
            "requires": self.requires,
            "risk_level": self.risk_level,
            "category": self.category,
            "env_required": list(self.env_required),
            "homepage": self.homepage,
            "note": self.note,
            "tags": list(self.tags),
        }


CATALOG: Final[tuple[CatalogEntry, ...]] = (
    CatalogEntry(
        id="playwright",
        name="Playwright 浏览器自动化",
        description="微软官方 Playwright MCP：真实浏览器导航、点击、截图与可访问性快照。",
        command="npx",
        args=("-y", "@playwright/mcp@latest"),
        requires="npx",
        risk_level="medium",
        category="browser",
        homepage="https://github.com/microsoft/playwright-mcp",
        note="首次运行会由 npx 下载包，需要网络；无 Node 时请改用内置 Python 条目。",
        tags=("browser", "e2e"),
    ),
    CatalogEntry(
        id="chrome-devtools",
        name="Chrome DevTools 浏览器调试",
        description="Google 官方 Chrome DevTools MCP：基于 CDP 的页面操控、性能追踪、控制台与网络抓包。",
        command="npx",
        args=("-y", "chrome-devtools-mcp@latest"),
        requires="npx",
        risk_level="medium",
        category="browser",
        homepage="https://github.com/ChromeDevTools/chrome-devtools-mcp",
        note="首次运行由 npx 下载，需本机或托管 Node 运行时；适合前端深度调试与性能剖析。",
        tags=("browser", "cdp", "devtools"),
    ),
    CatalogEntry(
        id="windows-computer-use",
        name="Windows 电脑操控（UI Automation）",
        description="通过 Windows UIA 驱动本机鼠标键盘与窗口（第三方 windows-mcp）。",
        command="uvx",
        args=("windows-mcp", "serve"),
        requires="uvx",
        risk_level="high",
        category="computer-use",
        homepage="https://github.com/CursorTouch/Windows-MCP",
        note="高风险：可操控本机桌面。安装需 confirm=true，且仅应授权给 frontend / verifier。",
        tags=("desktop", "uia", "high-risk"),
    ),
    CatalogEntry(
        id="python-mcp",
        name="内置 Python MCP（零依赖）",
        description="随产品分发的 stdio MCP Server（echo / add / server_info），用于连通性自检。",
        command=PYTHON_SENTINEL,
        args=("-m", "koven.integrations.builtin_mcp.demo_server"),
        requires="python",
        risk_level="low",
        category="builtin",
        note="不依赖 Node/npx/uvx，干净 Windows 沙箱也能一键安装。",
        tags=("builtin", "smoke"),
    ),
    CatalogEntry(
        id="web-search",
        name="Web 搜索（内置）",
        description="随包内置的搜索 MCP：web_search 与正文抓取；需要在「工具与密钥」里配置一个搜索源（Firecrawl / Tavily / Brave / Exa）。",
        command=PYTHON_SENTINEL,
        args=("-m", "koven.integrations.builtin_mcp.web_search_server"),
        requires="python",
        risk_level="low",
        category="web",
        note="搜索本身需要网络；网络不可达时工具会如实返回错误，不伪造结果。",
        tags=("web", "search", "builtin"),
    ),
    CatalogEntry(
        id="browser-builtin",
        name="内置浏览器",
        description=(
            "随包内置的 Playwright 浏览器 MCP：导航、点击、输入、可访问性快照与截图；"
            "playwright 是可选依赖，未安装时工具返回 BROWSER_UNAVAILABLE 而非崩溃。"
        ),
        command=PYTHON_SENTINEL,
        args=("-m", "koven.integrations.builtin_mcp.browser_server"),
        requires="python",
        risk_level="low",
        category="browser",
        note=(
            "首次使用自动下载 Playwright 自带 Chromium（10 分钟上限，失败才回退系统 "
            "Chrome/Edge，实际引擎见 meta.engine）；也可手动执行 koven setup-browser。"
        ),
        tags=("browser", "builtin", "playwright"),
    ),
    CatalogEntry(
        id="filesystem",
        name="文件系统（只读根目录）",
        description="官方 filesystem MCP：在指定目录内读写文件，路径越界会被拒。",
        command="npx",
        args=("-y", "@modelcontextprotocol/server-filesystem", "{home}"),
        requires="npx",
        risk_level="medium",
        category="files",
        homepage="https://github.com/modelcontextprotocol/servers",
        note="默认作用域为当前用户主目录；建议在配置中心把 args 改成具体项目路径。",
        tags=("files",),
    ),
    CatalogEntry(
        id="git",
        name="Git 仓库操作",
        description="官方 git MCP：status / diff / log / commit 等只读优先的仓库操作。",
        command="uvx",
        args=("mcp-server-git",),
        requires="uvx",
        risk_level="medium",
        category="vcs",
        homepage="https://github.com/modelcontextprotocol/servers",
        tags=("git",),
    ),
    CatalogEntry(
        id="fetch",
        name="网页抓取（fetch）",
        description="官方 fetch MCP：抓取网页并转 markdown，供 researcher 做资料核对。",
        command="uvx",
        args=("mcp-server-fetch",),
        requires="uvx",
        risk_level="low",
        category="web",
        homepage="https://github.com/modelcontextprotocol/servers",
        tags=("web", "research"),
    ),
    CatalogEntry(
        id="sqlite-readonly",
        name="SQLite 只读查询",
        description="官方 sqlite MCP：对指定 .db 执行只读查询（安装后需在 args 补 --db-path）。",
        command="uvx",
        args=("mcp-server-sqlite",),
        requires="uvx",
        risk_level="low",
        category="database",
        homepage="https://github.com/modelcontextprotocol/servers",
        note="必须自行补齐 --db-path <绝对路径>，否则会在连接测试阶段失败。",
        tags=("sqlite", "readonly"),
    ),
    CatalogEntry(
        id="github",
        name="GitHub 仓库与 Issue",
        description="官方 GitHub MCP：读写仓库、Issue 与 PR（需要 Personal Access Token）。",
        command="npx",
        args=("-y", "@modelcontextprotocol/server-github"),
        requires="npx",
        risk_level="medium",
        category="vcs",
        env_required=("GITHUB_PERSONAL_ACCESS_TOKEN",),
        homepage="https://github.com/modelcontextprotocol/servers",
        note="Token 只写入 DPAPI 保险库，配置文件中仅存 cred:mcp:github:... 引用。",
        tags=("github", "issue"),
    ),
)

_BY_ID: Final[dict[str, CatalogEntry]] = {entry.id: entry for entry in CATALOG}


def get_entry(entry_id: str) -> CatalogEntry | None:
    """按 id 取条目；不存在返回 ``None``（由 API 映射 404）。"""
    if not isinstance(entry_id, str):
        return None
    return _BY_ID.get(entry_id)


class MCPRuntimeUnavailable(RuntimeError):
    """内置 MCP 需要的运行时不存在（安装缺少 runtime，或开发机没装 Python）。"""


def runtime_status(entry: CatalogEntry) -> dict[str, Any]:
    """探测该条目需要的运行时是否可用（真实查找，不做任何假成功）。

    npx / npm / node 走 ``node_runtime.which_node_tool``：先看应用托管的
    ``<home>/runtime/node``（``koven setup-node`` 装的），再看系统 PATH——与
    ``child_env()`` 给子进程的 PATH 顺序一致，界面说可用就一定跑得起来。
    """
    requires = entry.requires
    if requires == PYTHON_SENTINEL:
        from koven.storage.toolchain import is_frozen, resolve_python

        python = "bundled" if is_frozen() else resolve_python()
        return {
            "requires": requires,
            "available": bool(python),
            "path": python,
            "hint": "" if python else "当前环境没有可用的 Python 解释器",
        }
    if requires in ("npx", "npm", "node"):
        from koven.storage.node_runtime import which_node_tool

        found = which_node_tool(requires)
        return {
            "requires": requires,
            "available": bool(found),
            "path": found,
            "hint": (
                ""
                if found
                else f"未检测到 {requires}：自带 Node 运行时未安装；执行 koven setup-node 安装"
                "（下载到 <home>/runtime/node，不需要系统 Node.js）"
            ),
        }
    found = shutil.which(requires)
    return {
        "requires": requires,
        "available": bool(found),
        "path": found or "",
        "hint": (
            ""
            if found
            else f"未检测到 {requires}：请先安装 Node.js（npx）或 uv（uvx），"
            "或改用内置 Python 条目 python-mcp"
        ),
    }


def materialize(entry: CatalogEntry) -> tuple[str, list[str]]:
    """把目录条目落成可 spawn 的 (command, args)。

    ``python`` 占位替换成当前解释器；``{home}`` 替换成用户主目录（避免把路径写死在
    仓库里）。任何未替换成功的 ``{...}`` 都会保留原样，交给连接测试暴露问题。
    """
    home = str(Path.home())
    if entry.command == PYTHON_SENTINEL:
        # 冻结后 sys.executable 是 sidecar.exe，不能当解释器；改用 --mcp 子命令，
        # 由同一个 exe 跑内置 server，彻底不需要用户装 Python。
        from koven.storage.toolchain import is_frozen, resolve_python

        if is_frozen():
            return sys.executable, ["--mcp", entry.id, *entry.args]
        python = resolve_python()
        if not python:
            raise MCPRuntimeUnavailable("内置 MCP 需要 Python，但当前环境没有可用解释器")
        args = [arg.replace("{home}", home).replace("{cwd}", os.getcwd()) for arg in entry.args]
        return python, args
    args = [arg.replace("{home}", home).replace("{cwd}", os.getcwd()) for arg in entry.args]
    return entry.command, args


def require_confirm(entry: CatalogEntry, confirm: bool, *, action: str = "启用") -> None:
    """高风险条目未确认时抛 :class:`MCPConfirmRequired`（API → 403）。"""
    if entry.risk_level == "high" and not confirm:
        raise MCPConfirmRequired(
            f"「{entry.name}」属于高风险扩展，{action}需要二次确认",
            hint=f"电脑操控/命令执行可读写本机；确认后请以 confirm=true 重新提交（id={entry.id}）",
            server_id=entry.id,
            risk_level=entry.risk_level,
            action=action,
        )


def catalog_payload(installed_ids: set[str] | None = None) -> list[dict[str, Any]]:
    """目录 + 实时运行时状态 + 是否已安装（UI 一键安装列表直接消费）。"""
    installed = installed_ids or set()
    payload: list[dict[str, Any]] = []
    for entry in CATALOG:
        item = entry.descriptor()
        status = runtime_status(entry)
        item["runtime"] = status
        item["runtime_available"] = status["available"]
        item["installed"] = entry.id in installed
        item["requires_confirm"] = entry.risk_level == "high"
        payload.append(item)
    return payload
