"""扩展中心聚合接口（P3 / T3.1）：一次拉齐 builtin / mcp / skills / plugins。

路由（挂在 ``/api/v1``）：

- ``GET /capabilities``  扩展页四个 tab 的统一数据源

关键语义：

- 内置能力来自应用本体，除 ``computer_use`` 外一律 ``disableable=false``（ADR-4）；
- ``computer_use`` 默认关闭且可关，风险等级 ``high``；
- ``mcp`` 返回精选目录全部 9 条并附实时运行时探测结果；用户手动安装的非目录 Server
  追加在列表尾部（``custom=true``）；
- ``skills`` 复用 :class:`~koven.core.plugins.PluginSkillsManager`，同时包含用户技能、
  内置角色技能与已启用插件的技能；
- ``plugins`` 返回已安装插件的 manifest 摘要与启用状态。

分层（ARCHITECTURE §2.2）：本层只做 HTTP 映射与线程隔离，**禁止** SQL / 文件读写；
全部扫描、运行时探测与落盘在 ``core`` / ``integrations``。
"""

from __future__ import annotations

import asyncio
import importlib.util
import os
import shutil
import sys
from pathlib import Path
from typing import Any, Final

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from koven.core.plugins import PluginManager, create_skills_manager
from koven.integrations.mcp_catalog import CATALOG, catalog_payload
from koven.integrations.mcp_client import load_servers, public_record
from koven.storage import node_runtime
from koven.storage.app_config import AppConfig, load_config
from koven.storage.paths import default_home

__all__ = ["router", "builtin_probe_snapshot"]

router = APIRouter(prefix="/api/v1", tags=["capabilities"])


class BuiltinCapability(BaseModel):
    """一个应用内置能力：``disableable=false`` 表示开关置灰、不可关闭。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    tools: list[str]
    enabled: bool
    disableable: bool
    risk: str | None = None
    #: 运行时是否真的可用（轻量探测；``False`` 时前端应提示“降级”而不是假装可用）。
    available: bool = True
    #: 运行时缺失导致能力降级；``reason`` 给出人话原因（未降级时为空串）。
    degraded: bool = False
    reason: str = ""
    #: 稳定降级码（前端据此查 i18n）；未降级为空串，前端此时不应显示任何原因。
    #: 这些值是**对外契约**：改名等于破坏前端文案映射，只能新增不能重命名。
    code: str = ""
    #: 一次探测命中的全部降级码，``code`` 是其中的第一项（主因）。
    #: 保留全部是为了不丢信息：playwright 与浏览器内核同时缺失时要两条都展示。
    codes: list[str] = Field(default_factory=list)


class NodeRuntimeOut(BaseModel):
    """自带 Node 运行时（``koven setup-node``）的可用状态。

    三态：可用（``available=true`` + 真实版本）/ 未装 / 装了但主程序丢了。前端在
    ``available=false`` 时显示 ``reason``（未装时指向 ``koven setup-node``）。
    """

    model_config = ConfigDict(extra="forbid")

    available: bool
    #: 清单里记录的真实版本（如 ``22.11.0``）；读不到就是空串（未知），绝不补 0。
    version: str = ""
    #: 不可用的人话原因；可用时为空串。
    reason: str = ""


class CapabilitiesOut(BaseModel):
    """扩展中心聚合结果；四个列表都允许空（尚未安装/尚未扫描到条目）。"""

    model_config = ConfigDict(extra="forbid")

    builtin: list[BuiltinCapability]
    mcp: list[dict[str, Any]]
    skills: list[dict[str, Any]]
    plugins: list[dict[str, Any]]
    #: npx 型 MCP 依赖的 Node 运行时（应用托管，不用系统 Node）。
    node: NodeRuntimeOut


#: 内置能力清单（impl-spec §6.1）。前五项属于应用本体，不可关闭。
#: ``computer_use`` 受 ``tools.computer_use`` 控制：True 只翻能力标记（以及这套
#: 开关在界面上暴露的工具可见性），**不安装任何依赖**；真实后端仍由
#: :func:`_probe_computer_use` 决定 ``available``。
BUILTIN_CAPABILITIES: Final[tuple[BuiltinCapability, ...]] = (
    BuiltinCapability(
        id="files",
        name="文件读写",
        tools=["read_file", "write_file", "edit_file", "delete_file", "list_dir"],
        enabled=True,
        disableable=False,
    ),
    BuiltinCapability(
        id="terminal",
        name="终端命令",
        tools=["run_command", "git_inspect"],
        enabled=True,
        disableable=False,
    ),
    BuiltinCapability(
        id="search",
        name="代码搜索",
        tools=["search_code"],
        enabled=True,
        disableable=False,
    ),
    BuiltinCapability(
        id="web_extract",
        name="网页提取",
        tools=["web_extract"],
        enabled=True,
        disableable=False,
    ),
    BuiltinCapability(
        id="browser",
        name="浏览器",
        tools=[
            "browser_navigate",
            "browser_snapshot",
            "browser_click",
            "browser_type",
            "browser_screenshot",
        ],
        enabled=True,
        disableable=False,
    ),
    BuiltinCapability(
        id="computer_use",
        name="电脑操控",
        tools=[],
        enabled=False,
        disableable=True,
        risk="high",
    ),
)


# ---------------------------------------------------------------------------
# 内置能力运行时探测（轻量、只读）
#
# 约定：这里只做「能/不能」的事实探测 —— 模块是否可导入、浏览器可执行文件是否
# 存在、桌面自动化后端是否可用。**绝不启动浏览器、绝不 spawn 子进程**，避免
# /capabilities 这种高频聚合接口拖慢事件循环。真正的启动/连接仍在 integrations。
# 任何探测异常都收敛成 ``degraded + reason``，不允许把 500 抛给界面。
# ---------------------------------------------------------------------------

#: 内置能力降级码（稳定枚举，**对外契约**）。前端按码查 i18n；未知码回退 ``reason``。
CODE_PLAYWRIGHT_MISSING: Final[str] = "PLAYWRIGHT_MISSING"
CODE_BROWSER_BINARY_MISSING: Final[str] = "BROWSER_BINARY_MISSING"
CODE_PLATFORM_UNSUPPORTED: Final[str] = "PLATFORM_UNSUPPORTED"
CODE_COMPUTER_USE_BACKEND_MISSING: Final[str] = "COMPUTER_USE_BACKEND_MISSING"
CODE_PROBE_FAILED: Final[str] = "PROBE_FAILED"

#: Playwright 自管浏览器的可执行文件相对路径（不同平台/版本各取其一即可）。
_PLAYWRIGHT_BROWSER_EXES: Final[tuple[str, ...]] = (
    "chrome-win/chrome.exe",
    "chrome-win/chrome-headless-shell.exe",
    "chrome-win64/chrome.exe",
    "chrome-win64/chrome-headless-shell.exe",
    "chrome-headless-shell-win64/chrome-headless-shell.exe",
    "chrome-linux/chrome",
    "chrome-linux/headless_shell",
    "chrome-mac/Chromium.app/Contents/MacOS/Chromium",
    "chrome-mac/Chromium.app/Contents/MacOS/chrome",
)
#: 系统浏览器的命令名（``shutil.which`` 走 PATH，不启动进程）。
_SYSTEM_BROWSER_COMMANDS: Final[tuple[str, ...]] = (
    "chrome",
    "chrome.exe",
    "google-chrome",
    "google-chrome-stable",
    "chromium",
    "chromium-browser",
    "msedge",
    "msedge.exe",
    "microsoft-edge",
    "microsoft-edge-stable",
)
#: Windows 上浏览器的常见安装位置（PATH 里通常没有，需按固定路径补探）。
_SYSTEM_BROWSER_PATHS: Final[tuple[str, ...]] = (
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
)


def _module_available(name: str) -> bool:
    """模块可导入探测（不执行模块代码，不触发网络）。"""
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, AttributeError, ValueError):
        return False


def _playwright_browsers_root() -> list[Path]:
    """Playwright 浏览器缓存目录候选，按优先级返回（存在性交给扫描方判断）。"""
    roots: list[Path] = []
    env = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "").strip()
    # Playwright 约定 "0"/"1" 表示「用默认位置」，不是真实路径。
    if env and env not in {"0", "1"}:
        roots.append(Path(env))
    # 应用托管的浏览器：`koven setup-browser` 把 Chromium 装进
    # ``<home>/runtime/browser``（见 ``cli._browser_paths``），不在 Playwright
    # 默认缓存里。不把这个根算进来，界面就会把已装好的浏览器报成缺失。
    try:
        roots.append(default_home() / "runtime" / "browser")
    except (OSError, RuntimeError):  # pragma: no cover - 家目录解析失败按未安装处理
        pass
    local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app_data:
        roots.append(Path(local_app_data) / "ms-playwright")
    home = Path.home()
    roots.extend(
        [
            home / ".cache" / "ms-playwright",
            home / "Library" / "Caches" / "ms-playwright",
        ]
    )
    seen: set[str] = set()
    unique: list[Path] = []
    for root in roots:
        key = str(root).lower()
        if key not in seen:
            seen.add(key)
            unique.append(root)
    return unique


def _find_playwright_browser() -> str:
    """返回 Playwright 已下载的 chromium/chrome 可执行文件路径；没有返回空串。"""
    for root in _playwright_browsers_root():
        try:
            if not root.is_dir():
                continue
            entries = sorted(root.iterdir(), key=lambda item: item.name.lower())
        except OSError:
            continue
        for entry in entries:
            if not entry.is_dir() or not entry.name.startswith(
                ("chromium-", "chromium_headless_shell-", "chrome-", "msedge-")
            ):
                continue
            for relative in _PLAYWRIGHT_BROWSER_EXES:
                candidate = entry / Path(*relative.split("/"))
                try:
                    if candidate.is_file():
                        return str(candidate)
                except OSError:  # pragma: no cover - 权限异常按缺失处理
                    continue
    return ""


def _find_system_browser() -> str:
    """返回系统安装的 chrome/msedge 可执行文件路径；没有返回空串。"""
    for command in _SYSTEM_BROWSER_COMMANDS:
        found = shutil.which(command)
        if found:
            return found
    if sys.platform == "win32":
        for raw in _SYSTEM_BROWSER_PATHS:
            try:
                if Path(raw).is_file():
                    return raw
            except OSError:  # pragma: no cover
                continue
    return ""


def _degradation(problems: list[tuple[str, str]]) -> dict[str, Any]:
    """把 ``(code, 人话原因)`` 列表收敛成能力运行状态字段。

    ``reason`` 永远保留原始中文原因（老前端/未知码的回退来源）；``code`` 取主因，
    ``codes`` 保留全部，供新前端逐条本地化。
    """
    if not problems:
        return {"available": True, "degraded": False, "code": "", "codes": [], "reason": ""}
    codes = [code for code, _ in problems]
    return {
        "available": False,
        "degraded": True,
        "code": codes[0],
        "codes": codes,
        "reason": "；".join(reason for _, reason in problems),
    }


def _probe_browser() -> dict[str, Any]:
    """浏览器能力探测：playwright 可导入 + 至少一个 chromium/chrome/msedge 可用。

    Playwright 包与浏览器内核缺一不可：只有包没有内核时启动会失败，只有内核
    没有包时驱动层不存在。两者任一缺失都标记 ``degraded`` 并给出原因。
    """
    problems: list[tuple[str, str]] = []
    if not _module_available("playwright"):
        problems.append((CODE_PLAYWRIGHT_MISSING, "playwright 模块不可导入"))
    browser_path = _find_playwright_browser() or _find_system_browser()
    if not browser_path:
        problems.append((CODE_BROWSER_BINARY_MISSING, "未检测到 chromium / chrome / msedge 可执行文件"))
    return _degradation(problems)


def _probe_computer_use() -> dict[str, Any]:
    """电脑操控探测：Windows UI Automation 平台 + 任一可用后端。

    后端二选一：进程内 ``uiautomation`` / ``comtypes``（直接驱动 UIA），或
    ``uvx``（精选目录里的 ``windows-mcp`` 通过它按需启动）。非 Windows 直接降级。
    """
    problems: list[tuple[str, str]] = []
    if sys.platform != "win32":
        problems.append((CODE_PLATFORM_UNSUPPORTED, "电脑操控仅支持 Windows（当前平台无 UI Automation）"))
    backend = next(
        (name for name in ("uiautomation", "comtypes") if _module_available(name)), ""
    )
    launcher = shutil.which("uvx") or ""
    if sys.platform == "win32" and not backend and not launcher:
        problems.append(
            (CODE_COMPUTER_USE_BACKEND_MISSING, "未检测到 uiautomation / comtypes 后端，也未安装 uvx（无法启动 windows-mcp）")
        )
    return _degradation(problems)


#: 需要真实探测的内置能力；未列出的能力视为应用本体、恒可用。
_BUILTIN_PROBES: Final[dict[str, Any]] = {
    "browser": _probe_browser,
    "computer_use": _probe_computer_use,
}


def _load_settings() -> AppConfig:
    """读取 ``<home>/config.yaml``；坏文件回退默认值（扩展页不能因此 500）。

    只在聚合接口调用一次；真实探测仍是能力的权威来源，配置只决定开关标记。
    """

    try:
        return load_config(default_home())
    except Exception:  # noqa: BLE001 - 配置损坏不能拖垮扩展中心
        return AppConfig()


def _builtin_payload(config: Any = None) -> list[dict[str, Any]]:
    """内置能力清单 + 每次请求重新探测的运行状态（不在 import 期缓存）。

    ``tools.computer_use`` 为 True 时只把 ``enabled`` 标记置真；是否真的可用仍由
    探针决定（缺后端时照样 ``available=false, degraded=true`` + 可读原因），
    这里**绝不安装依赖、也不假装可用**。
    """

    settings = _load_settings() if config is None else config
    computer_use_enabled = bool(
        getattr(getattr(settings, "tools", None), "computer_use", False)
    )
    payload: list[dict[str, Any]] = []
    for capability in BUILTIN_CAPABILITIES:
        item = capability.model_dump()
        if capability.id == "computer_use":
            item["enabled"] = computer_use_enabled
        probe = _BUILTIN_PROBES.get(capability.id)
        if probe is not None:
            try:
                item.update(probe())
            except Exception as exc:  # noqa: BLE001 - 探测异常不能拖垮聚合接口
                item.update(
                    {
                        "available": False,
                        "degraded": True,
                        "code": CODE_PROBE_FAILED,
                        "codes": [CODE_PROBE_FAILED],
                        "reason": f"能力探测失败：{exc}",
                    }
                )
        payload.append(item)
    return payload


def _mcp_payload() -> list[dict[str, Any]]:
    """精选目录 9 条 + 实时运行时状态；非目录来源的已安装 Server 追加在后。"""
    installed = load_servers()
    installed_ids = {str(record.get("id")) for record in installed}
    catalog_ids = {entry.id for entry in CATALOG}

    items = catalog_payload(installed_ids)
    for record in installed:
        record_id = str(record.get("id") or "")
        if not record_id or record_id in catalog_ids:
            continue
        item = public_record(record)
        item.update(
            {
                "runtime": None,
                "runtime_available": None,
                "installed": True,
                "requires_confirm": record.get("risk_level") == "high",
                "custom": True,
            }
        )
        items.append(item)
    return items


def _probe_node() -> dict[str, Any]:
    """自带 Node 运行时状态（只看清单 + 主程序是否存在，不 spawn 子进程）。

    只报**应用托管**的那份（``<home>/runtime/node``）：npx 型 MCP 的子进程 PATH 由
    ``child_env()`` 前插该目录。系统里另装的 Node 不算「可用」，否则界面说可用、
    实际跑到别的版本，比诚实地报不可用更糟。
    """
    try:
        status = node_runtime.node_status()
    except Exception as exc:  # noqa: BLE001 - 探测异常不能拖垮聚合接口
        return {"available": False, "version": "", "reason": f"Node 运行时探测失败：{exc}"}
    return {
        "available": bool(status.get("available")),
        "version": str(status.get("version") or ""),
        "reason": str(status.get("reason") or ""),
    }


def _collect() -> dict[str, Any]:
    """同步聚合（在线程池执行，避免 ``which`` / 文件扫描阻塞事件循环）。"""
    manager = PluginManager()
    skills_manager = create_skills_manager(manager.paths)
    settings = _load_settings()
    return {
        "builtin": _builtin_payload(settings),
        "mcp": _mcp_payload(),
        "skills": skills_manager.list_skills(),
        "plugins": manager.list_plugins(),
        "node": _probe_node(),
    }


@router.get("/capabilities", response_model=CapabilitiesOut)
async def get_capabilities() -> dict[str, Any]:
    """扩展中心统一数据源：内置能力、MCP、技能、插件。"""
    return await asyncio.to_thread(_collect)


def builtin_probe_snapshot() -> list[dict[str, Any]]:
    """给诊断包复用的内置能力探测结果（同一套 ``_builtin_payload``，不另写一份）。"""
    return _builtin_payload()
