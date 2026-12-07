"""``koven`` CLI：本地/远程引擎的命令行入口（CLI 优先，桌面只是壳）。

用法::

    koven status [--json]
    koven doctor
    koven config get model.default
    koven config set model.default gpt-5
    koven skills list
    koven sessions export --all --format jsonl --out ./sessions
    koven tools test web_search --query "python asyncio"
    koven setup                            # 一次装完：家目录 + 密钥 + 浏览器 + Node + 桌面壳
    koven update                           # 一条命令：CLI 自动升级 + 桌面壳换版 + 数据备份说明
    koven update --check                   # 只查版本/安装方式，不改任何东西
    koven setup-browser                    # 只装 Playwright/Chromium（别名）
    koven setup-node                       # 只装/重装自带 Node LTS（npx 型 MCP 用）
    koven serve --host 127.0.0.1 --port 8765 --token-file ~/.koven/token
    koven serve --stdio-handshake          # 桌面壳内部：stdin 握手 + stdout READY
    python -m koven.cli run --mode batch --project E:/repo --items items.json

行为约定：

- ``status`` 读 ``<home>/gateway/state.json``，再按 state 里的 host/port 探
  ``GET /api/v1/health``；没有 state 文件时**正常退出**并明确说「未运行」；
- ``doctor`` 逐项自检（目录可写、内置配置、``config.yaml``、``.env``、rg、git、端口），
  只输出 ``[OK]``/``[FAIL]``，任何异常都降级成一行 FAIL，不抛 traceback；
- ``config get/set`` 读写 ``<home>/config.yaml``（点路径，与引擎共用
  ``storage.app_config``）；**密钥类 key 一律拒绝**，``.env`` 内容永不打印；``get``
  保持零副作用（不建目录/不播种），``set`` 才落盘；
- ``serve`` / ``doctor`` 启动前统一走 ``storage.bootstrap.bootstrap``（家目录 →
  ``.env`` 白名单注入 → DPAPI 迁移 → ``AppConfig``），并从 ``SwarmService.configure``
  注入组合根；只有 ``config.yaml`` **语法**错才拒绝启动；
- ``skills list`` 同时列出用户 ``<home>/skills`` 与包内置 skills 的真实路径；
- ``tools test`` 直接用工具注册表（builtin/web/swarm 的 ``SPECS`` + ``execute``）跑
  单个工具并打印 ``ok/content/meta`` 的 JSON，**不经过模型**；未知工具 exit 2；
- ``setup`` 一次装完：``storage.layout.ensure_layout`` 建家目录（config.yaml /
  AGENTS.md / memories…）+ ``storage.migration.migrate_dpapi_to_env`` 迁移旧密钥
  （best-effort，失败只警告）+ 浏览器运行时 + 桌面壳（复用 ``desktop install/update``
  的全部逻辑，默认从 GitHub Release 拉最新；``--no-desktop`` 跳过、``--desktop-from
  <zip|win-unpacked 目录>`` 用本地产物）；桌面壳按版本幂等——同版本跳过并提示、旧版
  直接换新；桌面壳失败只告警并打印可重试命令，setup 仍 exit 0（家目录/.env/浏览器
  已完成，不回滚）；``setup-browser`` 是只装浏览器的别名；
- ``setup-browser`` 用当前解释器 ``pip install playwright`` 后把 Chromium 装进
  ``<home>/runtime/browser``（``PLAYWRIGHT_BROWSERS_PATH``），并写
  ``<home>/runtime/browser.json``；失败给出可复制命令并 exit 1；
- ``setup-node`` 把官方 Node LTS 便携版装进 ``<home>/runtime/node``（清单
  ``<home>/runtime/node.json`` 记版本/来源/sha256），解压后**真跑** ``node --version``
  才算成功；同版本已装直接跳过（``--force`` 重装、``--version`` 换版本），下载/校验
  失败不动已有运行时。``setup`` 默认就调用它，``--no-node`` 可跳过；
- ``update`` 是三段式统一入口：① CLI（报当前版本、按解释器路径识别 pipx / uv tool /
  源码安装；先取 Release 最新 wheel 并比较版本，**同版本直接跳过**，不执行 ``--force``；
  当前进程跑在受管环境（``sys.executable`` 位于 ``UV_TOOL_DIR`` / pipx venv 下）时
  **不就地安装**：wheel 落到 ``<home>/cache/cli-upgrade``，生成等待父进程 PID 退出的
  helper（Windows: ``cmd`` + ``tasklist`` 轮询 + ``start /b``；POSIX: ``setsid sh``），
  退出后由它跑 ``uv tool install --force`` / ``pipx install --force``，输出追到
  ``<home>/logs/cli-upgrade.log``，``update`` 只报「已排队」；外部环境仍就地安装；
  源码/普通 pip 只给提示不代跑；CLI 升级失败不阻断后续，最后汇总）；② 桌面壳
  （复用 ``desktop update``，失败只影响退出码，后面照常输出）；③ 数据与配置（数据根、
  ``config.yaml`` / ``config.yaml.bak`` / ``config/secrets.dpapi.bak`` 的真实路径）。
  ``--check`` 只读不执行，``--desktop-only`` 跳过 CLI 段；桌面壳未安装时提示先
  ``desktop install``；CLI 升级后当前进程继续用旧代码，新版本重启后生效；
- ``serve`` 现在只做「参数解析 + 安全校验 + 最小可运行监听」：非回环 host 必须
  带 ``--token-file``，否则 exit 2。完整的网关生命周期（自启、远程模式）后续卡片再做。
  ``--stdio-handshake`` 是桌面壳的私有入口：读 stdin 一行后启动、只打 READY，
  **不写 state.json**；不带该参数且没有 ``KOVEN_GATEWAY`` 时保持旧的 CLI serve 行为；
- ``run``（batch）保持原行为：``--dry-run`` 不需模型 Key，真实执行缺 provider 时
  ``BATCH_PROVIDER_MISSING`` + exit 2（**不伪造成功率**）。
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import csv
import hashlib
import ipaddress
import io
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import time
import sys
import tarfile
import tempfile
import threading
import urllib.error
import urllib.request
import zipfile
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

from koven import __version__
from koven.core.batch_runner import BatchRunner
from koven.core.db import SwarmDB
from koven.core.mode_policy import policy_for
from koven.core.orchestrator import KovenOrchestrator
from koven.runtime.console import StepConsole
from koven.schemas import RunMode
from koven.storage import node_runtime
from koven.storage.paths import AppPaths, default_home
from koven.storage.toolchain import (
    child_env,
    managed_uv_env,
    managed_uv_paths,
    uv_exe,
)

__all__ = ["build_parser", "main"]

#: 网关运行态快照（与 docs/cli-and-gateway.md §二保持一致）。
GATEWAY_STATE_REL = Path("gateway") / "state.json"
#: 用户可写的引擎配置文件（与 ``config/`` 下的只读 JSON 分开）。
CONFIG_YAML_NAME = "config.yaml"
#: ``doctor`` 检查的内置配置：首次启动由 sidecar 播种到 ``<home>/config``。
DOCTOR_CONFIG_FILES = ("provider_presets.json", "secrets_catalog.json", "mcp_catalog.json")
#: ``serve`` 默认端口（``status`` 端口占用探测也用它）。
DEFAULT_GATEWAY_PORT = 8765
#: ``serve`` 默认监听地址。
DEFAULT_GATEWAY_HOST = "127.0.0.1"
#: Playwright 浏览器运行时归属 CLI（split §6）：装进 ``<home>/runtime/browser``，
#: 清单写 ``<home>/runtime/browser.json``；桌面端不再打包浏览器。
RUNTIME_DIRNAME = "runtime"
BROWSER_DIRNAME = "browser"
BROWSER_MANIFEST_NAME = "browser.json"
#: 自装依赖必须带上界（与本仓 pyproject 的「禁止无上界」规则一致）。
PLAYWRIGHT_REQUIREMENT = "playwright>=1.40,<2"
#: 与 ``server_main`` 一致的 token 约束：>=16 字节的偶数长度 hex。
_MIN_TOKEN_HEX_LEN = 32
#: 桌面壳预构建产物的发布仓库：公开后匿名可下；private 时用本机 gh 登录或 GITHUB_TOKEN。
DESKTOP_REPO_OWNER = "zhic49280-oss"
DESKTOP_REPO_NAME = "koven"
#: ``<home>/desktop/``：``app/`` 存当前版本，``desktop.json`` 记版本与来源。
DESKTOP_DIR_NAME = "desktop"
DESKTOP_APP_DIR_NAME = "app"
DESKTOP_MANIFEST_NAME = "desktop.json"
#: ``scripts/build_installer.py`` 写进 ``win-unpacked`` 根的产物版本文件：
#: ``{"version", "build_time", "git_sha", ...}``，随 zip 一起发。装了旧产物
#: （没有这个文件）的机器上只能退回文件名/目录名，再没有就是「未知」。
DESKTOP_VERSION_FILE_NAME = "koven-version.json"
#: 版本无法确定时统一用这个字面量（不补 0、不假装某个版本）。
DESKTOP_VERSION_UNKNOWN = "未知"
#: Plan A: Electron shell >= this version loads the UI served by the local engine (`web_ui`),
#: so subsequent UI/backend updates only download the CLI wheel unless `--desktop` is requested.
MIN_DESKTOP_SHELL_VERSION = "0.2.30"
#: 主程序候选名：electron-builder 的 ``executableName`` 是 Koven，历史产物是 Hermes。
DESKTOP_EXE_NAMES = ("Koven.exe", "Hermes.exe")
#: 桌面快捷方式显示名（.lnk 文件名去掉后缀）。
DESKTOP_SHORTCUT_NAME = "Koven"
#: ``koven update`` 里 CLI 自身的发行版名（pipx / uv tool / pip 升级命令都用它）。
#: ``source``/``pip`` 安装只打印建议命令，不自动执行；``pipx``/``uv tool`` 才会自动升级。
CLI_DIST_NAME = "koven-agent"
#: wheel 文件名前缀（PEP 427 原文名，uv/pip 靠它识别安装包）。
_WHEEL_DIST_PREFIXES = ("koven_agent-",)
#: CLI 自升级的持久目录（**不能**用 TemporaryDirectory：helper 在父进程退出后才跑，
#: 临时目录那时可能已被回收）。wheel 与 helper 脚本都落在这里，下次升级覆盖同名文件。
CLI_UPGRADE_CACHE_REL = Path("cache") / "cli-upgrade"
#: helper 的输出日志（用户事后排查「后台到底装没装上」的唯一证据）。
CLI_UPGRADE_LOG_REL = Path("logs") / "cli-upgrade.log"
#: 排队升级的结果文件：成功/失败 + 原因 + 日志路径，供下次启动汇报。
CLI_UPGRADE_RESULT_REL = Path("cache") / "cli-upgrade" / "upgrade-result.json"
#: 排队升级的锁：防止连续两次 update 各排一个 helper。
CLI_UPGRADE_LOCK_REL = Path("cache") / "cli-upgrade" / "upgrade.lock"
#: helper 等父进程退出的上限（秒）。超时说明父进程卡住了，此时**放弃安装并写日志**，
#: 宁可这次不升级，也不要在环境仍被占用时强装出半残环境。
CLI_UPGRADE_WAIT_TIMEOUT = 600

#: ``gh release download`` 的超时上限：桌面包几十 MB，慢网也要留足余量。
DESKTOP_GH_TIMEOUT = 600


#: 只允许点路径里的普通标识符，避免 ``..`` / 分隔符注入。
_KEY_SEGMENT_RE = re.compile(r"^[A-Za-z0-9_-]+$")
#: 这些片段作为独立段或 ``*_xxx`` / ``xxx_*`` 出现时一律拒绝（不误伤 max_tokens 这类正常键）。
_SECRET_KEY_TOKENS = (
    "env",
    "api_key",
    "apikey",
    "access_key",
    "private_key",
    "secret",
    "secrets",
    "password",
    "passwd",
    "token",
    "credential",
    "credentials",
)


def _is_secret_segment(segment: str) -> bool:
    lowered = segment.lower().replace("-", "_")
    if lowered == "env" or lowered.endswith("_env"):
        return True
    for token in _SECRET_KEY_TOKENS:
        if lowered == token or lowered.startswith(f"{token}_") or lowered.endswith(f"_{token}"):
            return True
    return False


class CliUsageError(ValueError):
    """参数/用法错误：统一 exit 2（区别于运行期错误 exit 1）。"""


# ---------------------------------------------------------------------------
# 参数解析
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="koven", description="Koven 命令行入口（CLI 优先）")
    parser.add_argument("--version", action="version", version=f"koven {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="启动一次 Run（batch）")
    run.add_argument("--mode", default=RunMode.batch.value, choices=[m.value for m in RunMode])
    run.add_argument("--project", required=True, help="项目根目录（batch 直接读该目录，不建 worktree）")
    run.add_argument("--items", required=True, help="批处理条目 JSON 文件（list[{title,goal,role}]）")
    run.add_argument("--title", default="Batch Run")
    run.add_argument("--goal", default="")
    # argparse 会对 help 做 ``%`` 插值，所以字面量 % 必须写成 %%；否则
    # ``koven run --help`` 直接 ValueError: unsupported format character 'O'。
    run.add_argument("--home", default="", help="数据根（默认 %%LOCALAPPDATA%%\\Koven）")
    run.add_argument("--provider-id", default="")
    run.add_argument("--model", default="")
    run.add_argument("--dry-run", action="store_true", help="只建计划并打印，不调用模型")
    run.add_argument("--json", action="store_true", help="以 JSON 输出结果")

    status = sub.add_parser("status", help="查看引擎状态（pid/port/version/活跃 run）")
    status.add_argument("--json", action="store_true", help="以 JSON 输出")
    status.add_argument("--home", default="", help="数据根（默认 KOVEN_HOME / %%LOCALAPPDATA%%）")

    doctor = sub.add_parser("doctor", help="自检：目录、配置、家目录文件、rg、git、端口、浏览器")
    doctor.add_argument("--json", action="store_true", help="以 JSON 输出")
    doctor.add_argument("--home", default="", help="数据根（默认 KOVEN_HOME / %%LOCALAPPDATA%%）")

    config = sub.add_parser("config", help="读写 <home>/config.yaml（密钥永不打印）")
    config_sub = config.add_subparsers(dest="config_command", required=True)
    config_get = config_sub.add_parser("get", help="读取点路径，如 model.default")
    config_get.add_argument("key", help="点路径，如 model.default")
    config_get.add_argument("--home", default="", help="数据根（默认 KOVEN_HOME / %%LOCALAPPDATA%%）")
    config_set = config_sub.add_parser("set", help="写入点路径，如 model.default gpt-5")
    config_set.add_argument("key", help="点路径，如 model.default")
    config_set.add_argument("value", help="值（按 YAML 标量解析：数字/布尔/null 生效）")
    config_set.add_argument("--home", default="", help="数据根（默认 KOVEN_HOME / %%LOCALAPPDATA%%）")

    skills = sub.add_parser("skills", help="技能目录")
    skills_sub = skills.add_subparsers(dest="skills_command", required=True)
    skills_list = skills_sub.add_parser("list", help="列出用户与包内置技能")
    skills_list.add_argument("--json", action="store_true", help="以 JSON 输出")
    skills_list.add_argument("--home", default="", help="数据根（默认 KOVEN_HOME / %%LOCALAPPDATA%%）")

    models = sub.add_parser("models", help="模型窗口元数据：查看 / 刷新 context_window")
    models_sub = models.add_subparsers(dest="models_command", required=True)
    models_list = models_sub.add_parser("list", help="列出已缓存的模型窗口（未知不显示假数字）")
    models_list.add_argument("--json", action="store_true", help="以 JSON 输出")
    models_list.add_argument("--home", default="", help="数据根（默认 KOVEN_HOME / %%LOCALAPPDATA%%）")
    models_refresh = models_sub.add_parser(
        "refresh", help="从供应商端点 / models.dev 采集窗口并写入目录"
    )
    models_refresh.add_argument(
        "--source",
        choices=["endpoint", "models-dev", "all"],
        default="all",
        help="采集来源（默认 all：两者都跑）",
    )
    models_refresh.add_argument("--provider", default="", help="只刷新一个 provider id")
    models_refresh.add_argument("--json", action="store_true", help="以 JSON 输出")
    models_refresh.add_argument("--home", default="", help="数据根（默认 KOVEN_HOME / %%LOCALAPPDATA%%）")

    tools = sub.add_parser("tools", help="工具调试：直接跑注册表，不经过模型")
    tools_sub = tools.add_subparsers(dest="tools_command", required=True)
    tools_test = tools_sub.add_parser("test", help="跑单个工具并打印 ok/content/meta 的 JSON")
    tools_test.add_argument("name", help="工具名（如 web_search / web_extract / read_file）")
    tools_test.add_argument("--query", default="", help="搜索类工具的 query 参数")
    tools_test.add_argument("--url", default="", help="抓取类工具的 url 参数")
    tools_test.add_argument("--json", action="store_true", help="单行 JSON（便于脚本管道）")

    sessions = sub.add_parser("sessions", help="会话导出（jsonl / md）")
    sessions_sub = sessions.add_subparsers(dest="sessions_command", required=True)
    sessions_export = sessions_sub.add_parser(
        "export", help="把会话写成文件并打印真实路径与轮数"
    )
    sessions_export.add_argument("session_id", nargs="?", default="", help="要导出的会话 id")
    sessions_export.add_argument(
        "--all", action="store_true", help="导出全部会话（与 session id 二选一）"
    )
    sessions_export.add_argument(
        "--out", default="", help="输出目录（默认 <家目录>/exports/sessions-<时间戳>）"
    )
    sessions_export.add_argument(
        "--format", choices=["jsonl", "md"], default="jsonl", help="导出格式（默认 jsonl）"
    )
    sessions_export.add_argument(
        "--home", default="", help="数据根（默认 KOVEN_HOME / %%LOCALAPPDATA%%）"
    )

    setup = sub.add_parser(
        "setup",
        help="一次装完：家目录布局 + 密钥迁移 + 浏览器运行时 + Node 运行时 + 桌面壳",
    )
    setup.add_argument("--home", default="", help="数据根（默认 KOVEN_HOME / %%LOCALAPPDATA%%）")
    setup.add_argument(
        "--no-node",
        dest="no_node",
        action="store_true",
        help="跳过自带 Node 运行时安装（npx 型 MCP 将不可用；之后可用 koven setup-node 补装）",
    )
    setup.add_argument(
        "--no-desktop",
        action="store_true",
        help="跳过桌面壳安装（只装家目录 / .env / 浏览器 / Node）",
    )
    setup.add_argument(
        "--desktop-from",
        dest="desktop_from",
        default="",
        help="桌面壳来源：win-unpacked 目录或 zip；省略则从 GitHub Release 下载最新",
    )

    setup_browser = sub.add_parser(
        "setup-browser", help="只装浏览器：Playwright + Chromium 到 <home>/runtime/browser"
    )
    setup_browser.add_argument("--home", default="", help="数据根（默认 KOVEN_HOME / %%LOCALAPPDATA%%）")

    setup_node = sub.add_parser(
        "setup-node",
        help="只装 / 重装自带 Node LTS（供 npx 型 MCP）：解压到 <home>/runtime/node",
    )
    setup_node.add_argument("--home", default="", help="数据根（默认 KOVEN_HOME / %%LOCALAPPDATA%%）")
    setup_node.add_argument(
        "--version", default="", help="指定 Node 版本（如 22.11.0；省略 = 官方最新 LTS）"
    )
    setup_node.add_argument("--force", action="store_true", help="同版本也重新下载覆盖")
    setup_node.add_argument("--json", action="store_true", help="以 JSON 输出")

    serve = sub.add_parser("serve", help="起本地/远程引擎（HTTP+WS）")
    serve.add_argument(
        "--host",
        default=None,
        help="监听地址（省略 = 取 config.yaml gateway.host，再缺省 127.0.0.1；非回环必须带 --token-file）",
    )
    serve.add_argument(
        "--port",
        type=_port_number,
        default=None,
        help="监听端口（省略 = 取 config.yaml gateway.port，再缺省 8765；显式 0 = 内核分配）",
    )
    serve.add_argument("--token-file", default="", help="Bearer token 文件（>=32 位 hex）")
    serve.add_argument(
        "--stdio-handshake",
        action="store_true",
        help="桌面壳内部：读 stdin 一行 JSON/空行后启动，stdout 打 READY，不写 state.json",
    )
    serve.add_argument("--json", action="store_true", help="启动后以 JSON 输出地址")

    desktop = sub.add_parser("desktop", help="管理桌面壳（预构建 win-unpacked 的解包/换版）")
    desktop_sub = desktop.add_subparsers(dest="desktop_command", required=True)
    for name, summary in (
        ("install", "安装桌面壳（本地 zip / 本地目录 / GitHub Release）"),
        ("update", "把已安装的桌面壳换成新版本（失败保留旧版）"),
    ):
        item = desktop_sub.add_parser(name, help=summary)
        item.add_argument(
            "--from",
            dest="from_source",
            default="",
            help="本地来源：win-unpacked 目录或 zip；省略则匿名从 GitHub Release 下载（失败再降级 gh / GITHUB_TOKEN）",
        )
        item.add_argument("--version", default="", help="来源版本（默认从产物/Release tag 读取）")
        item.add_argument(
            "--build",
            action="store_true",
            help="用本机托管 Node 从源码构建桌面壳（不下载预构建 zip）",
        )
        item.add_argument("--force", action="store_true", help="覆盖同版本/不同版本，不做幂等跳过")
        item.add_argument("--no-shortcut", action="store_true", help="不创建桌面快捷方式")
        item.add_argument("--json", action="store_true", help="以 JSON 输出")
        item.add_argument("--home", default="", help="数据根（默认 KOVEN_HOME / %%LOCALAPPDATA%%）")
    desktop_status = desktop_sub.add_parser("status", help="查看已安装版本与路径")
    desktop_status.add_argument("--json", action="store_true", help="以 JSON 输出")
    desktop_status.add_argument("--home", default="", help="数据根（默认 KOVEN_HOME / %%LOCALAPPDATA%%）")
    desktop_path = desktop_sub.add_parser("path", help="打印桌面壳安装路径（脚本用）")
    desktop_path.add_argument("--json", action="store_true", help="以 JSON 输出")
    desktop_path.add_argument("--home", default="", help="数据根（默认 KOVEN_HOME / %%LOCALAPPDATA%%）")
    # 快捷方式单独管理：只改桌面上的 .lnk 与 manifest 里的意图，不换版。
    desktop_shortcut = desktop_sub.add_parser(
        "shortcut", help="创建/删除桌面快捷方式（不改动已安装版本）"
    )
    shortcut_mode = desktop_shortcut.add_mutually_exclusive_group()
    shortcut_mode.add_argument(
        "--create", action="store_true", help="创建/刷新桌面快捷方式，并记为「需要快捷方式」"
    )
    shortcut_mode.add_argument(
        "--remove", action="store_true", help="删除桌面快捷方式，并记为「不需要快捷方式」"
    )
    desktop_shortcut.add_argument("--json", action="store_true", help="以 JSON 输出")
    desktop_shortcut.add_argument(
        "--home", default="", help="数据根（默认 KOVEN_HOME / %%LOCALAPPDATA%%）"
    )

    update = sub.add_parser(
        "update", help="统一更新：CLI 自动升级（pipx/uv）+ 桌面壳换版 + 数据备份说明"
    )
    update.add_argument("--check", action="store_true", help="只检查版本与安装方式，不执行任何更新")
    update.add_argument(
        "--desktop",
        action="store_true",
        help="同时更新桌面壳（默认壳版本兼容时仅更新 CLI 与内置 UI）",
    )
    update.add_argument(
        "--desktop-only", action="store_true", help="跳过 CLI 升级，只处理桌面壳"
    )
    update.add_argument(
        "--build-from",
        dest="build_from",
        default="",
        help="从源码目录构建产物后再更新（需要 pyproject + apps/desktop；等价于先跑 scripts/build_installer.py）",
    )
    update.add_argument(
        "--cli-from",
        dest="cli_from",
        default="",
        help="CLI 来源：本地 wheel（省略则从 GitHub Release 取最新版）",
    )
    update.add_argument(
        "--from",
        dest="from_source",
        default="",
        help="桌面壳来源：win-unpacked 目录或 zip；省略则从 GitHub Release 下载",
    )
    update.add_argument("--version", default="", help="桌面壳版本（默认从产物/Release tag 读取）")
    update.add_argument("--force", action="store_true", help="覆盖同版本/不同版本，不做幂等跳过")
    update.add_argument("--no-shortcut", action="store_true", help="不创建桌面快捷方式")
    update.add_argument("--home", default="", help="数据根（默认 KOVEN_HOME / %%LOCALAPPDATA%%）")

    uninstall = sub.add_parser("uninstall", help="卸载 CLI / 桌面壳（默认保留数据）")
    uninstall.add_argument("--purge", action="store_true", help="连数据根一起删（配置、密钥、会话、日志）")
    uninstall.add_argument("--dry-run", action="store_true", help="只打印将要做的事")
    uninstall.add_argument("--yes", action="store_true", help="不再询问确认")
    uninstall.add_argument("--home", default="", help="数据根（默认 %%LOCALAPPDATA%%\\Koven）")
    return parser



def _port_number(text: str) -> int:
    try:
        value = int(text)
    except (TypeError, ValueError) as exc:
        raise argparse.ArgumentTypeError("port 必须是 0-65535 的整数") from exc
    if not 0 <= value <= 65535:
        raise argparse.ArgumentTypeError("port 必须在 0-65535 之间")
    return value




# ---------------------------------------------------------------------------
# 通用工具
# ---------------------------------------------------------------------------


def _home(args: argparse.Namespace) -> Path:
    raw = str(getattr(args, "home", "") or "").strip()
    return Path(raw).expanduser().resolve() if raw else default_home().expanduser().resolve()


# ---------------------------------------------------------------------------
# 开发/发布隔离守卫（docs/DEV-VS-RELEASE.md §2）
#
# 为什么需要：开发版不设 ``KOVEN_HOME`` 时 ``default_home()`` 就是安装版的
# ``%LOCALAPPDATA%\\Koven``，在仓库里跑一次 serve/doctor/setup 就会打开安装版的
# ``db/swarm.db`` 与 ``config.yaml``（实测会污染用户数据）。这里只拦**这一种组合**：
# 当前目录在仓库内 + 未设 ``KOVEN_HOME`` + 目标就是安装家目录；其余情况原样放行。
# ``KOVEN_ALLOW_SHARED_HOME=1`` 是逃生阀：只警告不退出（CI/打包验证要用）。
# ---------------------------------------------------------------------------

#: 关闭守卫的环境变量（只警告，不退出）。CI/打包测试可以被它豁免。
SHARED_HOME_ALLOW_ENV = "KOVEN_ALLOW_SHARED_HOME"
#: 判定「在仓库内」的标记：两个目录都存在才算（缺一个就不是本仓库）。
REPO_MARKERS = (Path("backend") / "koven", Path("apps") / "desktop")
#: 需要走守卫的命令。``status``/``config get`` 等只读命令不拦。
GUARDED_COMMANDS = frozenset({"serve", "doctor", "setup"})


def _allow_shared_home() -> bool:
    return os.environ.get(SHARED_HOME_ALLOW_ENV, "").strip().lower() in {"1", "true", "yes", "on"}


def find_repo_root(start: Path | None = None) -> Path | None:
    """从 ``start``（默认 cwd）向上找同时含 ``backend/koven`` 与 ``apps/desktop`` 的目录。

    必须向上找：开发态真实工作目录是 ``<repo>/backend``（桌面壳就是这么派生子进程的），
    只看 cwd 本身会漏掉最常见的踩坑路径。
    """

    try:
        current = (Path(start) if start is not None else Path.cwd()).resolve()
    except OSError:  # pragma: no cover - 路径不可解析时保守放行
        return None
    for candidate in (current, *current.parents):
        if all((candidate / marker).is_dir() for marker in REPO_MARKERS):
            return candidate
    return None


def platform_install_home() -> Path:
    """安装版的默认家目录；与 ``storage.paths.default_home`` 的平台默认分支同一规则。"""

    local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app_data:
        return (Path(local_app_data) / "Koven").expanduser()
    xdg = os.environ.get("XDG_DATA_HOME", "").strip()
    if xdg:
        return (Path(xdg) / "Koven").expanduser()
    if os.name == "nt":
        return (Path.home() / "AppData" / "Local" / "Koven").expanduser()
    return (Path.home() / ".koven").expanduser()


def shared_home_conflict(start: Path | None = None) -> tuple[Path, Path] | None:
    """命中守卫时返回 ``(repo_root, install_home)``，否则 ``None``（放行）。

    三个条件必须同时成立：仓库内启动、``KOVEN_HOME`` 为空、``default_home()``
    解析后等于安装版家目录。任一不满足都返回 ``None``，不改变原行为。
    """

    if os.environ.get("KOVEN_HOME", "").strip():
        return None
    repo_root = find_repo_root(start)
    if repo_root is None:
        return None
    home = default_home().expanduser()
    try:
        if home.resolve() != platform_install_home().resolve():
            return None
    except OSError:  # pragma: no cover - 不可解析时保守放行
        return None
    return repo_root, home


def shared_home_message(repo_root: Path, home: Path) -> str:
    """守卫文案：说清为什么拒绝、改成什么、怎么临时关闭，都能直接复制。"""

    dev_home = repo_root / ".tmp" / "dev-home"
    return "\n".join(
        [
            "开发版与安装版会共用同一个数据家目录：",
            f"  仓库：{repo_root}",
            f"  安装版家目录：{home}（未设 KOVEN_HOME 时的默认值）",
            f"  继续跑会打开 {home / 'db' / 'swarm.db'} 与 {home / 'config.yaml'}，污染安装版数据。",
            "改为隔离的开发家目录（推荐）：",
            f'  PowerShell：$env:KOVEN_HOME = "{dev_home}"',
            f'  bash：      export KOVEN_HOME="{dev_home}"',
            f"或在安装版目录（{home}）下运行安装版 koven。",
            f"确需共用安装家目录：设 {SHARED_HOME_ALLOW_ENV}=1（只警告，不退出）。",
        ]
    )


def enforce_shared_home_guard(
    start: Path | None = None, *, explicit_home: str = ""
) -> int | None:
    """执行守卫：命中返回退出码 ``2``；放行返回 ``None``。

    ``explicit_home`` 非空（命令带 ``--home``）时目标不是安装家目录，直接放行。
    设了 ``KOVEN_ALLOW_SHARED_HOME`` 时只往 stderr 打警告，仍然放行。
    """

    if str(explicit_home or "").strip():
        return None
    conflict = shared_home_conflict(start)
    if conflict is None:
        return None
    repo_root, home = conflict
    message = shared_home_message(repo_root, home)
    if _allow_shared_home():
        print(
            f"警告：{SHARED_HOME_ALLOW_ENV} 已设置，仅警告继续（共用安装版家目录）。\n{message}",
            file=sys.stderr,
        )
        return None
    print(f"错误：拒绝启动（exit 2），避免开发版污染安装版数据。\n{message}", file=sys.stderr)
    return 2


def _state_path(home: Path) -> Path:
    return home / GATEWAY_STATE_REL


def _load_yaml_module() -> Any:
    """延迟导入 PyYAML，缺依赖时给出可操作中文提示。"""

    try:
        import yaml  # noqa: PLC0415 - 延迟导入，避免 status/doctor 每次启动都付代价
    except ImportError as exc:  # pragma: no cover - 依赖缺失的极端环境
        raise CliUsageError("缺少 PyYAML：请先安装后端依赖（pip install -e backend）") from exc
    return yaml


def _config_file_data(home: Path) -> tuple[dict[str, Any], Path]:
    """只读解析 ``<home>/config.yaml``（与引擎共用 ``storage.app_config`` 的解析器）。

    **零副作用**：不建目录、不播种、不补默认值——``config get`` 必须反映用户真正写了
    什么，只读命令也不得改动家目录。
    """

    from koven.storage.app_config import config_path, parse_config_text  # noqa: PLC0415

    target = config_path(AppPaths(home, create=False))
    if not target.is_file():
        return {}, target
    text = target.read_text(encoding="utf-8")
    return parse_config_text(text, source=str(target)), target


def _write_config_value(home: Path, data: dict[str, Any]) -> Path:
    """校验后原子写回同一份 ``config.yaml``（``.bak`` 备份由 storage 层负责）。"""

    from koven.storage.app_config import write_config  # noqa: PLC0415

    return write_config(AppPaths(home), data)


def _split_key(key: str) -> list[str]:
    text = str(key or "").strip()
    if not text:
        raise CliUsageError("key 不能为空（示例：model.default）")
    lowered_full = text.lower().replace("\\", ".").lstrip("./")
    if lowered_full == "env" or lowered_full.startswith("env.") or lowered_full.startswith(".env"):
        raise CliUsageError(f"拒绝访问密钥相关配置：{key!r}（密钥只放 .env，CLI 永不读取/打印）")
    segments = text.split(".")
    for segment in segments:
        if not segment or not _KEY_SEGMENT_RE.match(segment):
            raise CliUsageError(f"非法 key：{key!r}（只允许用点分隔的字母/数字/下划线/短横线）")
        lowered = segment.lower().replace("-", "_")
        if _is_secret_segment(lowered):
            raise CliUsageError(
                f"拒绝访问密钥相关配置：{key!r}（密钥只放 .env，CLI 永不读取/打印）"
            )
    return segments


def _parse_cli_value(raw: str) -> Any:
    """把命令行字符串按 YAML 标量解析；解析失败按普通字符串处理。"""

    if raw == "":
        return ""
    yaml = _load_yaml_module()
    try:
        return yaml.safe_load(raw)
    except yaml.YAMLError:
        return raw


def _dump_yaml_value(value: Any) -> str:
    """把值渲染成 CLI 可读文本；标量不要 PyYAML 的文档结束符 ``...``。"""

    if isinstance(value, str):
        return value
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    yaml = _load_yaml_module()
    return yaml.safe_dump(value, allow_unicode=True, sort_keys=False, default_flow_style=False).rstrip()


# ---------------------------------------------------------------------------
# status
# ---------------------------------------------------------------------------


def _normalise_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    if isinstance(value, str):
        return [value]
    return [value]


def _probe_host(host: str) -> str:
    """把监听地址映射成可探测地址（``0.0.0.0`` → 回环）。"""

    if host in ("", "0.0.0.0"):
        return "127.0.0.1"
    if host in ("::", "::0"):
        return "::1"
    return host


def _read_state(state_path: Path) -> tuple[dict[str, Any] | None, str | None]:
    """返回 ``(state, error)``；文件不存在时两者都为 None。"""

    if not state_path.is_file():
        return None, None
    try:
        raw = state_path.read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return None, f"state.json 无法解析：{exc}"
    if not isinstance(data, dict):
        return None, "state.json 根节点不是 JSON 对象"
    return data, None


def _read_state_token(state: dict[str, Any], home: Path) -> str | None:
    """从 state 里取 token（仅内存使用，绝不进入输出）。"""

    token = state.get("token")
    if isinstance(token, str) and token:
        return token
    token_file = state.get("token_file")
    if isinstance(token_file, str) and token_file:
        try:
            candidate = Path(token_file).expanduser()
            if not candidate.is_absolute():
                candidate = home / candidate
            text = candidate.read_text(encoding="utf-8").strip()
        except OSError:
            return None
        return text or None
    return None


def _probe_health(host: str, port: int, token: str | None) -> dict[str, Any]:
    """``GET /api/v1/health``（health 本身免鉴权；有 token 时仍带上）。"""

    try:
        import httpx  # noqa: PLC0415 - 延迟导入
    except ImportError:  # pragma: no cover
        return {"status": "skipped", "error": "httpx 不可用"}
    target = _probe_host(host)
    if ":" in target and not target.startswith("["):
        target = f"[{target}]"
    url = f"http://{target}:{int(port)}/api/v1/health"
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        # trust_env=False：本机 HTTP_PROXY 不应把回环探活变成 502（P5-02 真机踩过）。
        with httpx.Client(timeout=1.5, trust_env=False) as client:
            response = client.get(url, headers=headers)
    except Exception as exc:  # noqa: BLE001 - 探活失败只降级，不抛栈
        return {"status": "unreachable", "error": str(exc)[:200]}
    if response.status_code != 200:
        return {"status": "error", "http_status": response.status_code}
    try:
        payload = response.json()
    except ValueError:
        return {"status": "error", "http_status": response.status_code, "error": "health 响应不是 JSON"}
    return {
        "status": "ok",
        "pid": payload.get("pid"),
        "version": payload.get("version"),
    }


def _status_payload(home: Path) -> tuple[dict[str, Any], int]:
    state_path = _state_path(home)
    state, error = _read_state(state_path)
    if state is None:
        expected_host, expected_port, expected_source = resolve_gateway_endpoint(home)
        payload: dict[str, Any] = {
            "running": False,
            "healthy": False,
            "home": str(home),
            "state_path": str(state_path),
            "pid": None,
            "host": None,
            "port": None,
            # 未运行也报告「按 cli/config/default 解析后应该监听在哪」，
            # 与 `koven serve` / `doctor` 共用同一个解析函数。
            "expected_host": expected_host,
            "expected_port": expected_port,
            "endpoint_source": expected_source,
            "version": __version__,
            "served_projects": [],
            "active_runs": [],
            "health": {"status": "skipped"},
        }
        if error:
            payload["error"] = error
            return payload, 1
        return payload, 0

    host = str(state.get("host") or "127.0.0.1")
    raw_port = state.get("port")
    port: int | None
    try:
        port = int(raw_port) if raw_port is not None else None
    except (TypeError, ValueError):
        port = None
    health: dict[str, Any] | None = None
    if port is not None and port > 0:
        health = _probe_health(host, port, _read_state_token(state, home))

    version = state.get("version")
    if health and health.get("status") == "ok" and health.get("version"):
        version = health["version"]
    payload = {
        "running": True,
        "healthy": bool(health and health.get("status") == "ok"),
        "home": str(home),
        "state_path": str(state_path),
        "pid": state.get("pid"),
        "host": host,
        "port": port,
        "version": version,
        "active_runs": _normalise_list(state.get("active_runs", state.get("active_agents"))),
        "served_projects": _normalise_list(state.get("served_projects", state.get("served_profiles"))),
        "health": health or {"status": "skipped"},
    }
    return payload, 0


def _format_status(payload: dict[str, Any]) -> str:
    if not payload.get("running"):
        reason = payload.get("error")
        expected = ""
        if payload.get("expected_port"):
            expected = (
                f"；预计监听 {payload.get('expected_host')}:{payload.get('expected_port')}"
                f"（source={payload.get('endpoint_source')}）"
            )
        if reason:
            return f"Koven 引擎未运行（{reason}；状态文件：{payload['state_path']}{expected}）"
        return f"Koven 引擎未运行（未找到状态文件：{payload['state_path']}{expected}）"

    host = payload.get("host") or "127.0.0.1"
    port = payload.get("port")
    address = f"http://{host}:{port}" if port else host
    health = payload.get("health") or {}
    if health.get("status") == "ok":
        health_text = f"ok（version={health.get('version')}）"
    elif health.get("status") == "skipped":
        health_text = "跳过（state 里没有 port）"
    else:
        health_text = f"异常（{health.get('status')}: {health.get('error') or health.get('http_status')}）"
    lines = [
        "Koven 引擎运行中",
        f"  pid: {payload.get('pid')}",
        f"  地址: {address}",
        f"  版本: {payload.get('version') or '未知'}",
        f"  健康: {health_text}",
        f"  活跃 run: {len(payload.get('active_runs') or [])}",
        f"  服务项目: {len(payload.get('served_projects') or [])}",
    ]
    for project in payload.get("served_projects") or []:
        lines.append(f"    - {project}")
    for run in payload.get("active_runs") or []:
        lines.append(f"    * run {run}")
    return "\n".join(lines)


def _cmd_status(args: argparse.Namespace) -> int:
    payload, code = _status_payload(_home(args))
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    else:
        print(_format_status(payload))
    return code


# ---------------------------------------------------------------------------
# doctor
# ---------------------------------------------------------------------------


def _check(checks: list[dict[str, Any]], name: str, ok: bool, detail: str) -> None:
    checks.append({"name": name, "status": "OK" if ok else "FAIL", "detail": detail})


def _run_check(checks: list[dict[str, Any]], name: str, func: Any) -> None:
    """跑单项检查；任何异常都变成该行 FAIL，绝不向外抛 traceback。"""

    try:
        ok, detail = func()
    except Exception as exc:  # noqa: BLE001 - doctor 的职责就是把异常变成可读的一行
        ok, detail = False, f"检查异常：{type(exc).__name__}: {exc}"
    _check(checks, name, bool(ok), str(detail))


def _bootstrap_cli(home: Path, *, label: str = "启动装配") -> Any | None:
    """CLI 侧启动链：家目录 → ``.env`` 白名单注入 → DPAPI 迁移 → ``AppConfig``。

    返回 :class:`BootstrapResult`；``config.yaml`` **语法**错返回 ``None``（调用方拒绝
    启动）。其余失败只往 stderr 打一行可读警告，不阻断命令。
    """

    from koven.storage.app_config import ConfigError  # noqa: PLC0415
    from koven.storage.bootstrap import bootstrap  # noqa: PLC0415

    def warn(text: str) -> None:
        print(f"警告（{label}）：{text}", file=sys.stderr)

    try:
        result = bootstrap(AppPaths(home), warn=warn)
    except ConfigError as exc:
        print(f"错误：config.yaml 语法错误，拒绝启动：{exc}", file=sys.stderr)
        return None
    for warning in result.env.get("warnings") or []:
        print(f"警告（.env）：{warning}", file=sys.stderr)
    if result.created:
        print(
            f"已初始化家目录：新建 {len(result.created)} 项（{', '.join(result.created)}）",
            file=sys.stderr,
        )
    return result


def _check_data_dir(home: Path) -> tuple[bool, str]:
    paths = AppPaths(home, create=True)
    probe = paths.cache_dir / ".doctor-write-probe"
    probe.write_text("ok", encoding="utf-8")
    probe.unlink(missing_ok=True)
    return True, f"{paths.root}（已创建受管目录，写入正常）"


def _check_config_files(home: Path) -> tuple[bool, str]:
    config_dir = home / "config"
    missing = [name for name in DOCTOR_CONFIG_FILES if not (config_dir / name).is_file()]
    if missing:
        return False, f"缺失 {', '.join(missing)}（启动一次桌面端/serve 会自动播种）"
    return True, f"{config_dir}（{len(DOCTOR_CONFIG_FILES)} 个内置 JSON 齐全）"


def _check_config_yaml(home: Path) -> tuple[bool, str]:
    """``config.yaml`` 是否能解析 + 几个最常被问到的生效字段（只读探查）。"""

    from koven.storage.bootstrap import inspect_config  # noqa: PLC0415

    info = inspect_config(AppPaths(home, create=False))
    if not info.get("ok"):
        return False, f"{info.get('path')}：{info.get('error')}"
    fields = info.get("fields") or {}
    detail = "、".join(f"{key}={value}" for key, value in fields.items())
    return True, f"{info.get('path')}（{detail}）"


def _check_env_file(home: Path) -> tuple[bool, str]:
    target = home / ".env"
    if target.is_file():
        return True, f"{target}（存在；内容不会被读取或打印）"
    return False, f"{target} 不存在（离线/本地模型可忽略；在线模型需要配置密钥）"


def _browser_paths(home: Path) -> tuple[Path, Path]:
    """浏览器落盘位置：``<home>/runtime/browser`` 与 ``<home>/runtime/browser.json``。"""

    runtime = home / RUNTIME_DIRNAME
    return runtime / BROWSER_DIRNAME, runtime / BROWSER_MANIFEST_NAME


def _check_home_files(home: Path) -> tuple[bool, str]:
    """家目录关键文件：config.yaml 必需；.env / AGENTS.md / memories 按需生成。

    为什么不把四项都判 FAIL：离线/本地模型不需要 ``.env``，家目录 ``AGENTS.md``
    与 ``memories`` 也在首次使用时才创建；把它们判红会让 doctor 永远红。
    """

    config_path = home / CONFIG_YAML_NAME
    optional = {
        ".env": home / ".env",
        "AGENTS.md": home / "AGENTS.md",
        "memories": home / "memories",
    }

    def mark(path: Path) -> str:
        return "有" if path.exists() else "缺"

    detail = f"config.yaml={mark(config_path)}" + "".join(
        f"、{name}={mark(path)}" for name, path in optional.items()
    )
    if not config_path.is_file():
        return False, f"{detail}（config.yaml 缺失：执行 `koven config set` 或启动一次桌面端会自动创建）"
    return True, f"{detail}（必需项齐全；可选文件按需生成）"


def _check_browser_runtime(home: Path) -> tuple[bool, str]:
    """浏览器运行时：``runtime/browser.json`` 存在且登记的目录仍然存在。"""

    browser_dir, manifest = _browser_paths(home)
    if not manifest.is_file():
        return False, f"{manifest} 不存在（浏览器工具不可用；执行 koven setup-browser 安装）"
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return False, f"{manifest} 无法解析：{exc}（可重新执行 koven setup-browser）"
    if not isinstance(data, dict):
        return False, f"{manifest} 根节点不是 JSON 对象（可重新执行 koven setup-browser）"
    installed = Path(str(data.get("path") or browser_dir)).expanduser()
    if not installed.is_dir():
        return False, f"{installed} 不存在（清单还在但浏览器被删了；重新执行 koven setup-browser）"
    version = str(data.get("version") or "未知版本")
    return True, f"{installed}（playwright {version}）"


def _check_ripgrep() -> tuple[bool, str]:
    from koven.tools.builtin_tools import find_ripgrep  # noqa: PLC0415 - 重模块延迟加载

    path, source = find_ripgrep()
    if path is None:
        return False, "未找到 rg（search_code 会降级为 Python 扫描，仍可用但更慢）"
    return True, f"{path}（来源：{source}）"


def _check_git() -> tuple[bool, str]:
    found = shutil.which("git")
    if not found:
        return False, "PATH 上找不到 git（worktree / merge 需要）"
    try:
        completed = subprocess.run(
            [found, "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"{found} 无法执行：{exc}"
    output = (completed.stdout or completed.stderr or "").strip().splitlines()
    version = output[0] if output else "未知版本"
    if completed.returncode != 0:
        return False, f"{found} 返回 {completed.returncode}：{version}"
    return True, f"{found}（{version}）"


def _configured_gateway_endpoint(home: Path) -> tuple[str | None, int | None]:
    """``config.yaml`` 的 ``gateway.host`` / ``gateway.port``（只认显式写下的键）。

    零副作用只读；文件缺失 / 语法错 / 非法值一律 ``None``，由
    :func:`resolve_gateway_endpoint` 决定回落默认值。
    """

    from koven.storage.app_config import ConfigError  # noqa: PLC0415 - 只在读配置分支需要

    try:
        data, _target = _config_file_data(home)
    except (OSError, UnicodeDecodeError, ValueError, ConfigError):
        return None, None
    gateway = data.get("gateway")
    if not isinstance(gateway, dict):
        return None, None
    host = str(gateway.get("host") or "").strip()
    try:
        port = int(gateway.get("port"))
    except (TypeError, ValueError):
        port = 0
    if not 0 < port <= 65535:
        port = 0
    return (host or None), (port or None)


def resolve_gateway_endpoint(
    home: Path,
    *,
    host: str | None = None,
    port: int | None = None,
) -> tuple[str, int, str]:
    """``serve`` / ``status`` / ``doctor`` **共用**的监听地址解析。

    优先级（逐字段）：显式 CLI 参数 > ``config.yaml`` 的 ``gateway.*`` > 默认值。

    返回 ``(host, port, source)``；``source`` 是「最弱那一项」的来源，取值
    ``cli`` / ``config`` / ``default``——只要有一项落回内置默认值就报
    ``default``，避免日志把混合来源说成单一来源。
    """

    config_host, config_port = _configured_gateway_endpoint(home)
    explicit_host = str(host or "").strip() or None
    used: list[str] = []

    if explicit_host is not None:
        resolved_host, host_source = explicit_host, "cli"
    elif config_host:
        resolved_host, host_source = config_host, "config"
    else:
        resolved_host, host_source = DEFAULT_GATEWAY_HOST, "default"
    used.append(host_source)

    if port is not None:
        resolved_port, port_source = int(port), "cli"
    elif config_port is not None:
        resolved_port, port_source = int(config_port), "config"
    else:
        resolved_port, port_source = DEFAULT_GATEWAY_PORT, "default"
    used.append(port_source)

    for level in ("default", "config", "cli"):
        if level in used:
            return resolved_host, resolved_port, level
    return resolved_host, resolved_port, "default"  # pragma: no cover - 永不触发


def _check_port(home: Path) -> tuple[bool, str]:
    state, _error = _read_state(_state_path(home))
    state_port = None
    if state:
        try:
            state_port = int(state.get("port"))
        except (TypeError, ValueError):
            state_port = None
    host, port, source = resolve_gateway_endpoint(home)
    if state_port and state_port > 0:
        return True, (
            f"{state_port} 由当前引擎（pid={state.get('pid')}）占用"
            f"；配置端口 {port}（source={source}）"
        )
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        probe.bind((_probe_host(host), port))
    except OSError as exc:
        return False, f"{host}:{port} 绑定失败（可能被占用）：{exc}"
    finally:
        probe.close()
    return True, f"{host}:{port} 可用（source={source}）"


def _check_uv_runtime(home: Path) -> tuple[bool, str]:
    """uv 本体：``<home>/runtime/uv/uv.exe``，能跑才算装好（不猜 PATH 上的 uv）。"""

    paths = managed_uv_paths(home)
    exe = uv_exe(home)
    if exe is None:
        return False, f"{paths['uv']}（未安装；重跑安装器或 `koven update` 会下载到该目录）"
    try:
        completed = subprocess.run(
            [str(exe), "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            env=child_env(),
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"{exe} 无法执行：{exc}"
    text = (completed.stdout or completed.stderr or "").strip().splitlines()
    version = text[0] if text else "版本未知"
    if completed.returncode != 0:
        return False, f"{exe} 返回 {completed.returncode}：{version}"
    return True, f"{exe}（{version}）"


def _managed_python_exe(home: Path) -> Path | None:
    """在 ``<home>/runtime/python`` 里找 uv 托管的解释器（布局随平台不同）。"""

    root = managed_uv_paths(home)["python"]
    if not root.is_dir():
        return None
    for pattern in ("*/bin/python3*", "*/python.exe", "*/install/bin/python3*"):
        for candidate in sorted(root.glob(pattern)):
            try:
                if candidate.is_file():
                    return candidate
            except OSError:  # pragma: no cover
                continue
    return None


def _check_python_runtime(home: Path) -> tuple[bool, str]:
    """uv 托管解释器目录：打印绝对路径，方便用户核验「Python 不在系统里」。"""

    root = managed_uv_paths(home)["python"]
    exe = _managed_python_exe(home)
    if exe is None:
        return False, f"{root}（没找到托管解释器；重跑安装器会 `uv python install`）"
    return True, f"{exe}（目录 {root}）"


def _check_uv_tool_env(home: Path) -> tuple[bool, str]:
    """uv tool 的 venv 目录：CLI 依赖装在这里，不在用户 ``%APPDATA%\\uv\\tools``。"""

    root = managed_uv_paths(home)["tools"]
    package = root / CLI_DIST_NAME
    if package.is_dir():
        return True, f"{package}"
    return False, f"{root}（{CLI_DIST_NAME} 未安装；重跑安装器）"


def _check_koven_bin(home: Path) -> tuple[bool, str]:
    """``koven`` 命令落点：``<home>/bin``（安装器会把它加进 HKCU 用户 PATH）。"""

    root = managed_uv_paths(home)["bin"]
    for name in ("koven.exe", "koven", "koven.cmd"):
        candidate = root / name
        try:
            if candidate.is_file():
                return True, f"{candidate}"
        except OSError:  # pragma: no cover
            continue
    return False, f"{root}（没有 koven 命令；重跑安装器）"


def _doctor_checks(home: Path) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    _run_check(checks, "数据目录可写", lambda: _check_data_dir(home))
    _run_check(checks, "内置配置文件", lambda: _check_config_files(home))
    _run_check(checks, "家目录文件", lambda: _check_home_files(home))
    _run_check(checks, "config.yaml", lambda: _check_config_yaml(home))
    _run_check(checks, ".env 密钥文件", lambda: _check_env_file(home))
    _run_check(checks, "ripgrep", _check_ripgrep)
    _run_check(checks, "git", _check_git)
    _run_check(checks, "端口", lambda: _check_port(home))
    _run_check(checks, "浏览器运行时", lambda: _check_browser_runtime(home))
    # 自管工具链四条路径：安装是否「全在 <home> 下」用这四行核验。
    _run_check(checks, "uv 运行时", lambda: _check_uv_runtime(home))
    _run_check(checks, "Python 运行时", lambda: _check_python_runtime(home))
    _run_check(checks, "uv 工具环境", lambda: _check_uv_tool_env(home))
    _run_check(checks, "koven 命令目录", lambda: _check_koven_bin(home))
    return checks


def _cmd_doctor(args: argparse.Namespace) -> int:
    home = _home(args)
    # doctor 不是只读命令：先按启动链补齐家目录 / .env / 迁移，再逐项自检。
    _bootstrap_cli(home, label="doctor")
    checks = _doctor_checks(home)
    failed = [row for row in checks if row["status"] != "OK"]
    payload = {
        "home": str(home),
        "ok": not failed,
        "checks": checks,
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    print(f"Koven 自检（home={home}，version={__version__}）")
    for row in checks:
        print(f"[{row['status']}] {row['name']}：{row['detail']}")
    print(f"结果：{len(checks) - len(failed)} 项通过，{len(failed)} 项失败")
    return 0


# ---------------------------------------------------------------------------
# config
# ---------------------------------------------------------------------------


def _cmd_config(args: argparse.Namespace) -> int:
    """读写 ``<home>/config.yaml`` 的点路径（与引擎同一份文件、同一个解析器）。"""

    from koven.storage.app_config import (  # noqa: PLC0415 - 只有 config 命令需要
        ConfigError,
        ConfigPathError,
        get_path,
        set_path,
    )

    home = _home(args)
    # 先做密钥类 key 拒绝与段格式校验；storage 层只负责点路径本身。
    _split_key(args.key)

    try:
        data, target = _config_file_data(home)
    except (OSError, UnicodeDecodeError, ConfigError) as exc:
        print(f"读取 {home / CONFIG_YAML_NAME} 失败：{exc}", file=sys.stderr)
        return 1

    if args.config_command == "get":
        try:
            value = get_path(data, args.key)
        except ConfigPathError:
            print(f"未设置：{args.key}", file=sys.stderr)
            print(f"配置文件：{target}", file=sys.stderr)
            return 1
        print(_dump_yaml_value(value))
        return 0

    value = _parse_cli_value(args.value)
    try:
        set_path(data, args.key, value)
        written = _write_config_value(home, data)
    except ConfigError as exc:  # 含 ConfigPathError / ConfigValidationError
        print(f"写入 config.yaml 失败：{exc}", file=sys.stderr)
        return 1
    print(f"已设置 {args.key} = {_dump_yaml_value(value)}（{written}）")
    return 0


# ---------------------------------------------------------------------------
# skills
# ---------------------------------------------------------------------------


def _bundled_skills_root() -> Path:
    import koven.skills as skills_package  # noqa: PLC0415 - 只在这里需要

    return Path(skills_package.__file__).resolve().parent


def _collect_skills(home: Path) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    seen: set[Path] = set()

    def add(root: Path, source: str) -> None:
        if not root.is_dir():
            return
        for child in sorted(root.iterdir(), key=lambda item: item.name.lower()):
            if not child.is_dir() or child.name.startswith((".", "__")):
                continue
            resolved = child.resolve()
            if resolved in seen:
                continue
            seen.add(resolved)
            rows.append({"name": child.name, "source": source, "path": str(resolved)})

    add(home / "skills", "user")
    add(_bundled_skills_root(), "bundled")
    return rows


def _cmd_skills(args: argparse.Namespace) -> int:
    home = _home(args)
    rows = _collect_skills(home)
    if args.json:
        print(json.dumps({"home": str(home), "skills": rows}, ensure_ascii=False, indent=2))
        return 0
    if not rows:
        print(f"没有找到任何技能（用户目录：{home / 'skills'}）")
        return 0
    print(f"{'名称':<24} {'来源':<10} 路径")
    for row in rows:
        print(f"{row['name']:<24} {row['source']:<10} {row['path']}")
    return 0


# ---------------------------------------------------------------------------
# models（模型窗口元数据：维护命令）
# ---------------------------------------------------------------------------


def _models_targets(home: Path) -> list[Any]:
    """读 providers.json，组装可采集目标；只读打开，不触发目录播种。"""

    from koven.providers.model_metadata import targets_from_configs
    from koven.providers.store import ProviderStore
    from koven.storage.paths import AppPaths

    store = ProviderStore(AppPaths(home, create=False))
    return targets_from_configs(store.configs(), store.vault)


def _cmd_sessions(args: argparse.Namespace) -> int:
    """``koven sessions export``：把会话写成 jsonl / md 并打印真实路径与条数。

    设计要点：

    * 数据库文件不存在 → 明确说「没有会话」，**不建库、不生成空文件**；
    * ``session_id`` 与 ``--all`` 二选一，都给/都不给 → exit 2（用法错误）；
    * 输出目录默认 ``<家目录>/exports/sessions-<时间戳>/``，``--out`` 覆盖；
    * 打印的是落盘后的真实路径（不是拼接字符串），条数是真实写入的会话数。
    """

    if getattr(args, "sessions_command", "") != "export":  # pragma: no cover - argparse 已限定
        raise CliUsageError(f"未知 sessions 子命令：{args.sessions_command}")

    from koven.core.db import SwarmDB
    from koven.core.session_export import (
        ExportError,
        collect_sessions,
        export_session,
        export_sessions,
    )

    session_id = str(getattr(args, "session_id", "") or "").strip()
    export_all = bool(getattr(args, "all", False))
    if bool(session_id) == export_all:
        raise CliUsageError(
            "用法：koven sessions export <session-id> | koven sessions export --all"
            "（二选一，不能同时给或都不给）"
        )

    home = _home(args)
    paths = AppPaths(home)
    db_path = paths.db_path
    if not Path(db_path).is_file():
        print(f"没有会话可导出：数据库尚未创建（{db_path}）")
        return 0

    out_dir = str(getattr(args, "out", "") or "").strip() or None
    fmt = str(getattr(args, "format", "jsonl") or "jsonl")
    try:
        with SwarmDB(db_path) as db:
            if session_id:
                # 单会话走 export_session：与 HTTP 导出共用同一份渲染/写盘逻辑。
                single = export_session(
                    db,
                    session_id,
                    format=fmt,
                    out_dir=out_dir,
                    base_dir=paths.root / "exports",
                )
                if single is None:
                    print(f"没有可导出的轮次：会话 {session_id} 还没有对话，未生成文件")
                    return 0
                print(f"✓ {single.session_id}（{single.turns} 轮）→ {single.path}")
                print(f"✓ 共导出 1 个会话（{single.turns} 轮）→ {single.path.parent}")
                return 0

            sessions = collect_sessions(db)
            if not sessions:
                print(f"没有会话可导出：{db_path} 里还没有任何会话")
                return 0
            result = export_sessions(
                db,
                sessions,
                out_dir=out_dir,
                base_dir=paths.root / "exports",
                format=fmt,
            )
    except ExportError as exc:
        print(f"✗ {exc.message}（{exc.code}）", file=sys.stderr)
        return 1

    for item in result.sessions:
        print(f"✓ {item.session_id}（{item.turns} 轮）→ {item.path}")
    print(f"✓ 共导出 {result.count} 个会话（{result.turns} 轮）→ {result.out_dir}")
    return 0


def _cmd_models(args: argparse.Namespace) -> int:
    if args.models_command == "list":
        return _cmd_models_list(args)
    if args.models_command == "refresh":
        return _cmd_models_refresh(args)
    raise CliUsageError(f"未知 models 子命令：{args.models_command}")  # pragma: no cover


def _cmd_models_list(args: argparse.Namespace) -> int:
    from koven.storage import model_catalog

    home = _home(args)
    rows = model_catalog.load(home)
    if args.json:
        payload = {
            "home": str(home),
            "path": str(model_catalog.catalog_path(home)),
            "models": rows,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    print(f"模型窗口目录：{model_catalog.catalog_path(home)}")
    if not rows:
        print("尚无模型元数据（先运行 koven models refresh；未知模型不会显示假数字）")
        return 0
    for key in sorted(rows):
        record = rows[key]
        output = record.get("max_output")
        output_text = str(output) if output else "未知"
        print(
            f"{key}  context={record['context_window']}  "
            f"output={output_text}  source={record['source']}  at={record['verified_at']}"
        )
    print(f"共 {len(rows)} 条")
    return 0


def _cmd_models_refresh(args: argparse.Namespace) -> int:
    from koven.providers.model_metadata import refresh
    from koven.storage import model_catalog

    home = _home(args)
    targets = _models_targets(home)
    provider_filter = str(getattr(args, "provider", "") or "").strip()
    if provider_filter:
        targets = [target for target in targets if target.id == provider_filter]
        if not targets:
            print(f"✗ 没有可刷新的供应商 {provider_filter}（未配置 base_url 或类型不支持）")
            return 1
    if not targets:
        print("→ 没有可刷新的供应商：先在设置里配置 base_url / API Key")
        return 0

    result = refresh(targets, args.source, paths=home)
    if args.json:
        print(json.dumps({"home": str(home), **result}, ensure_ascii=False, indent=2))
    else:
        print(f"→ 采集模型窗口（来源：{args.source}，供应商 {len(targets)} 个）")
        for report in result["providers"]:
            if report["updated"]:
                print(f"✓ {report['id']} 更新 {report['updated']} 条")
            elif report["errors"]:
                for reason in report["errors"]:
                    print(f"✗ {reason}")
            else:
                note = "；".join(report["notes"]) or "没有新增数据"
                print(f"→ {report['id']} {note}")
            for note in (report["notes"] if report["updated"] else ()):
                print(f"  ↳ {note}")
        for source in result["sources"]:
            if source["error"]:
                print(f"✗ {source['error']}")
            elif source["updated"]:
                cached = "，缓存" if source["cached"] else ""
                print(f"✓ models.dev 更新 {source['updated']} 条{cached}")
        print(f"合计：更新 {result['updated']} 条（目录：{model_catalog.catalog_path(home)}）")

    if result["updated"] == 0 and result["errors"]:
        return 1
    return 0



def _cmd_tools(args: argparse.Namespace) -> int:
    """``koven tools test``：工具能不能用，最短的验证路径就是真的跑它一次。"""

    from koven.tools import cli_probe  # noqa: PLC0415 - 只有该命令需要工具实现

    if args.tools_command != "test":  # pragma: no cover - argparse 已限定子命令
        raise CliUsageError(f"未知 tools 子命令：{args.tools_command}")
    name = str(args.name or "").strip()
    if not name:
        raise CliUsageError('工具名不能为空（示例：koven tools test web_search --query "python asyncio"）')
    available = cli_probe.available_tools()
    if name not in available:
        print(f"错误：未知工具 {name!r}", file=sys.stderr)
        print(f"可用工具：{', '.join(available)}", file=sys.stderr)
        return 2
    tool_args = cli_probe.build_args(query=str(args.query or ""), url=str(args.url or ""))
    result = asyncio.run(cli_probe.run_tool(name, tool_args, worktree=os.getcwd()))
    payload = {
        "tool": result.tool_name or name,
        "ok": bool(result.ok),
        "content": result.content,
        "meta": dict(result.meta or {}),
        "error_code": result.error_code,
        "activity_kind": result.activity_kind,
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, default=str))
    else:
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    # 工具自己报错（缺参数/网络失败）也必须是非零退出，否则 CI 无法据此守门。
    return 0 if result.ok else 1


# ---------------------------------------------------------------------------
# setup-browser
# ---------------------------------------------------------------------------


def _quote_command(parts: Sequence[str]) -> str:
    """把 argv 拼成**可直接复制**的命令。

    含空格/反斜杠的参数要加引号（Windows 路径常态）；含 shell 元字符（``<`` ``>``
    ``&`` ``|`` 等）的也要加引号——``playwright>=1.40,<2`` 直接粘进 bash/cmd 会被
    当成重定向，第一次真机执行就踩过。
    """

    quoted: list[str] = []
    for part in parts:
        text = str(part)
        needs_quote = any(ch in text for ch in ' \t\\<>&|;^"')
        quoted.append(f'"{text}"' if needs_quote else text)
    return " ".join(quoted)


def _playwright_install_plan(python: str) -> list[tuple[str, list[list[str]]]]:
    """playwright 的三条安装路径，顺序固定：pip → ensurepip+pip → uv。

    uv 建的解释器常常没有 pip（本机 ``.venv`` 就是），``python -m pip`` 只会返回
    ``No module named pip``；所以必须备好 ensurepip 与 ``uv pip`` 两条后路。
    每条路径由若干条命令组成，全部成功才算该路径成功。
    """

    pip_install = [python, "-m", "pip", "install", PLAYWRIGHT_REQUIREMENT]
    return [
        ("python -m pip", [pip_install]),
        (
            "python -m ensurepip --upgrade 后 pip",
            [[python, "-m", "ensurepip", "--upgrade"], pip_install],
        ),
        (
            "uv pip install --python",
            [["uv", "pip", "install", "--python", python, PLAYWRIGHT_REQUIREMENT]],
        ),
    ]


def _playwright_install_commands(python: str) -> list[str]:
    """与自动尝试顺序一一对应的三条可复制命令（全失败时一起打印给用户）。"""

    pip_install = _quote_command([python, "-m", "pip", "install", PLAYWRIGHT_REQUIREMENT])
    ensurepip = _quote_command([python, "-m", "ensurepip", "--upgrade"])
    uv_install = _quote_command(
        ["uv", "pip", "install", "--python", python, PLAYWRIGHT_REQUIREMENT]
    )
    return [pip_install, f"{ensurepip} && {pip_install}", uv_install]


def _browser_retry_commands(python: str, browser_dir: Path) -> list[str]:
    """失败时的可复制命令：三条装包路径 + 装 Chromium（带同一浏览器目录）。"""

    chromium = _quote_command([python, "-m", "playwright", "install", "chromium"])
    if os.name == "nt":
        chromium = f'set "PLAYWRIGHT_BROWSERS_PATH={browser_dir}" && {chromium}'
    else:
        chromium = f'export PLAYWRIGHT_BROWSERS_PATH="{browser_dir}" && {chromium}'
    return [*_playwright_install_commands(python), chromium]


def _print_browser_recovery(python: str, browser_dir: Path) -> None:
    print("请手动执行（可复制）：", file=sys.stderr)
    for line in _browser_retry_commands(python, browser_dir):
        print(f"  {line}", file=sys.stderr)


def _run_install_step(command: Sequence[str], env: dict[str, str]) -> tuple[int, str]:
    """执行一条安装命令：边跑边转发输出，返回 ``(退出码, 末尾错误摘要)``。

    安装可能持续几分钟，必须让用户看到实时进度；同时保留末尾若干行，失败时
    当作**真实错误原因**打印（例如无 pip 时的 ``No module named pip``），而不是
    只给一句「安装失败」。
    """

    try:
        process = subprocess.Popen(
            list(command),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, f"无法执行 {command[0]}：{type(exc).__name__}: {exc}"
    tail: deque[str] = deque(maxlen=12)
    assert process.stdout is not None  # noqa: S101 - PIPE 已显式指定
    try:
        for line in process.stdout:
            print(line.rstrip("\r\n"), flush=True)
            if line.strip():
                tail.append(line.strip())
        returncode = process.wait()
    except BaseException:
        process.kill()
        raise
    summary = " / ".join(tail)[-600:] or "（命令没有任何输出）"
    return returncode, summary


def _install_playwright(python: str, env: dict[str, str]) -> tuple[bool, list[str]]:
    """按 pip → ensurepip+pip → uv 顺序安装 playwright。

    返回 ``(是否装好, 每条失败路径的真实错误摘要)``。全部失败时调用方负责打印
    三条可复制命令；这里绝不把「命令跑过」当成「装好了」。
    """

    failures: list[str] = []
    for label, steps in _playwright_install_plan(python):
        print(f"==> 安装 playwright（{label}）", flush=True)
        for command in steps:
            print(f"    $ {_quote_command(command)}", flush=True)
            returncode, summary = _run_install_step(command, env)
            if returncode == 0:
                continue
            failures.append(f"{label}：{summary}")
            print(f"    失败（退出码 {returncode}）：{summary}", file=sys.stderr)
            break
        else:
            return True, failures
    return False, failures


def _playwright_version(python: str, env: dict[str, str]) -> str:
    """用 ``importlib.metadata`` 读真实安装版本；读不到返回空串（不猜）。"""

    probe = "import importlib.metadata as m; print(m.version('playwright'))"
    try:
        completed = subprocess.run(
            [python, "-c", probe],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            env=env,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if completed.returncode != 0:
        return ""
    return (completed.stdout or "").strip()


def _cmd_setup_browser(args: argparse.Namespace) -> int:
    """用**当前解释器**装 playwright，再把 Chromium 落到 ``<home>/runtime/browser``。

    playwright 包本身按「pip → ensurepip+pip → uv pip」三级兜底安装：uv 建的
    虚拟环境通常没有 pip，只试 ``python -m pip`` 会让用户永远装不上浏览器。
    已经装好 playwright 时直接跳过安装，只补浏览器二进制。
    """

    home = _home(args)
    browser_dir, manifest = _browser_paths(home)
    python = sys.executable or "python"
    try:
        browser_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        print(f"创建浏览器目录失败：{browser_dir}（{exc}）", file=sys.stderr)
        return 1

    env = child_env({"PLAYWRIGHT_BROWSERS_PATH": str(browser_dir)})
    print(f"浏览器目录：{browser_dir}（PLAYWRIGHT_BROWSERS_PATH）")

    version = _playwright_version(python, env)
    if version:
        print(f"-> playwright {version} already installed, skipped", flush=True)
    else:
        installed, failures = _install_playwright(python, env)
        if not installed:
            print(
                "失败：playwright 安装失败（pip / ensurepip / uv 三条路径都不可用）",
                file=sys.stderr,
            )
            for failure in failures:
                print(f"  - {failure}", file=sys.stderr)
            _print_browser_recovery(python, browser_dir)
            return 1
        version = _playwright_version(python, env)
        if version:
            print(f"==> playwright 已安装：{version}", flush=True)
        else:
            print(
                "警告：安装命令返回成功，但读不到 playwright 版本（继续安装 Chromium 验证）",
                file=sys.stderr,
            )

    chromium = [python, "-m", "playwright", "install", "chromium"]
    print(f"==> 安装 Chromium：{_quote_command(chromium)}", flush=True)
    returncode, summary = _run_install_step(chromium, env)
    if returncode != 0:
        print(f"失败：安装 Chromium 退出码 {returncode}：{summary}", file=sys.stderr)
        _print_browser_recovery(python, browser_dir)
        return 1

    # 真验证：PLAYWRIGHT_BROWSERS_PATH 下必须真的有东西，否则「装成功」是假的。
    if not browser_dir.is_dir() or not any(browser_dir.iterdir()):
        print(f"失败：{browser_dir} 仍是空目录（Chromium 没落到 PLAYWRIGHT_BROWSERS_PATH）", file=sys.stderr)
        _print_browser_recovery(python, browser_dir)
        return 1

    version = _playwright_version(python, env)
    payload = {
        "version": version,
        "path": str(browser_dir),
        "installed_at": datetime.now(timezone.utc).isoformat(),
    }
    try:
        manifest.parent.mkdir(parents=True, exist_ok=True)
        manifest.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except OSError as exc:
        print(f"写入 {manifest} 失败：{exc}", file=sys.stderr)
        return 1

    print(f"完成：Chromium 已安装到 {browser_dir}")
    print(f"清单：{manifest}")
    if version:
        print(f"playwright 版本：{version}")
    else:
        print("提示：读不到 playwright 版本，browser.json 的 version 为空（不伪造版本号）", file=sys.stderr)
    print(
        "提示：运行引擎/浏览器工具时也要带 PLAYWRIGHT_BROWSERS_PATH=" f"{browser_dir}",
        file=sys.stderr,
    )
    return 0


# ---------------------------------------------------------------------------
# setup-node / setup（自带 Node 运行时，供 npx 型 MCP 使用）
#
# 第三方 MCP 大量是 `npx -y <pkg>`：没有 Node 就装不上、跑不起来，而且以前连提示
# 都没有。现在 Node LTS 便携版由 Koven 自己下载到 <home>/runtime/node：
#
# - **不写系统目录、不改系统 PATH**：只有 child_env() 给子进程前插 PATH；
# - **幂等**：同版本已装就直接跳过，setup 每次重跑都不会重复下载 30MB；
# - **失败不破坏已有运行时**：下载/校验/解压在 staging 目录完成，只有
#   `node --version` 真跑通且版本一致才原子替换；任何一步失败旧目录一点没动。
# ---------------------------------------------------------------------------

#: Node 官方分发地址（只读 https，不做镜像猜测）。
NODE_DIST_BASE = "https://nodejs.org/dist"
#: LTS 版本索引（`[{"version": "v22.11.0", "lts": "Jod", "files": [...]}]`）。
NODE_INDEX_URL = f"{NODE_DIST_BASE}/index.json"
#: 下载超时：win-x64 zip 约 30MB，慢网也要留足余量。
NODE_DOWNLOAD_TIMEOUT = 300


def _node_platform_tag() -> tuple[str, str]:
    """当前平台在 nodejs.org 上的标识与包格式：``("win-x64", "zip")``。

    Windows 官方只发 zip（解压后 ``node.exe`` / ``npm.cmd`` / ``npx.cmd`` 都在根），
    Linux/macOS 发 tar.gz（``bin/node`` + ``lib/node_modules``）。架构名按 Node 的
    约定归一化，其余原样传给官方索引，让「没有这个包」在解析版本时就暴露。
    """
    machine = platform.machine().lower()
    arch = {
        "amd64": "x64",
        "x86_64": "x64",
        "arm64": "arm64",
        "aarch64": "arm64",
        "i386": "x86",
        "i686": "x86",
        "x86": "x86",
    }.get(machine, machine)
    if os.name == "nt":
        return f"win-{arch}", "zip"
    if sys.platform == "darwin":
        return f"darwin-{arch}", "tar.gz"
    return f"linux-{arch}", "tar.gz"


def _node_urlopen(url: str, timeout: int) -> Any:
    """打开一个 https 地址；网络/HTTP 错误统一转成 ``CliUsageError``。"""

    request = urllib.request.Request(url, headers={"User-Agent": "koven-cli"})
    try:
        return urllib.request.urlopen(request, timeout=timeout)  # noqa: S310 - 固定 https 域名
    except urllib.error.HTTPError as exc:
        raise CliUsageError(f"请求 {url} 失败（HTTP {exc.code}）") from exc
    except urllib.error.URLError as exc:
        raise CliUsageError(f"无法连接 {url}（{exc.reason}）；检查网络/代理后重试") from exc
    except OSError as exc:  # 读超时等
        raise CliUsageError(f"请求 {url} 中断：{exc}") from exc


def _node_index_key(tag: str, ext: str) -> str:
    """``index.json`` 的 ``files`` 里对应键名（与下载文件名并不相同）。

    官方 ``files`` 用的是发布物类型：Windows 为 ``win-x64-zip``，macOS 为
    ``osx-arm64-tar``，Linux 才是裸 ``linux-x64``。写死 ``tag`` 会永远匹配不到
    最新 LTS（实测第一次真机运行就撞上：索引里没有 ``win-x64``）。
    """
    if tag.startswith("darwin-"):
        return tag.replace("darwin-", "osx-", 1) + "-tar"
    if ext == "zip":
        return f"{tag}-zip"
    return tag


def _latest_node_lts(index_key: str) -> str:
    """从官方索引取**最新 LTS** 且该平台有包的版本号（去掉前导 ``v``）。"""

    try:
        with _node_urlopen(NODE_INDEX_URL, 30) as response:
            rows = json.load(response)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise CliUsageError(f"{NODE_INDEX_URL} 返回的不是 JSON：{exc}") from exc
    if not isinstance(rows, list):
        raise CliUsageError(f"{NODE_INDEX_URL} 响应格式异常（不是数组）")
    for row in rows:
        if not isinstance(row, dict) or not row.get("lts"):
            continue
        version = str(row.get("version") or "").strip().lstrip("v")
        files = row.get("files") or []
        if version and index_key in files:
            return version
    raise CliUsageError(
        f"nodejs.org 的版本索引里没有 {index_key} 的 LTS 包（网络可能被劫持，或官方格式变了）"
    )


def _download_node_archive(url: str, dest: Path) -> None:
    """下载 Node 分发包到 ``dest``；空文件视为失败（不把 0 字节当成功）。"""

    dest.parent.mkdir(parents=True, exist_ok=True)
    with _node_urlopen(url, NODE_DOWNLOAD_TIMEOUT) as response, open(dest, "wb") as sink:
        shutil.copyfileobj(response, sink, 1024 * 1024)
    size = dest.stat().st_size
    if size == 0:
        raise CliUsageError(f"下载 {url} 得到空文件：{dest}")


def _sha256_file(path: Path) -> str:
    """流式计算 sha256（Node 包几十 MB，不整体读进内存）。"""

    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _node_checksums(version: str) -> dict[str, str]:
    """官方 ``SHASUMS256.txt`` → ``{文件名: sha256}``；拿不到返回空字典。

    拿不到不算失败（CDN 偶尔抽风），但调用方必须把「未与官方比对」如实告诉用户，
    绝不假装校验过。
    """

    url = f"{NODE_DIST_BASE}/v{version}/SHASUMS256.txt"
    try:
        with _node_urlopen(url, 30) as response:
            text = response.read().decode("utf-8", "replace")
    except CliUsageError:
        return {}
    out: dict[str, str] = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 2:
            out[parts[1].lstrip("*")] = parts[0].strip().lower()
    return out


def _extract_tarball_safely(archive: Path, dest: Path) -> None:
    """解压 ``.tar.gz`` 到 ``dest``：拒绝越界路径/设备文件，符号链接物化。

    官方 Node tar.gz 的 ``bin/npm`` 是 ``../lib/node_modules/...`` 的符号链接；
    Windows 上建符号链接需要开发者模式/管理员，所以这里**按内容物化**（复制目标
    文件），既能用又不改变「不写系统目录」的约束。链接目标必须落在解压目录内。
    """

    dest.mkdir(parents=True, exist_ok=True)
    try:
        bundle = tarfile.open(archive, "r:gz")
    except tarfile.TarError as exc:
        raise CliUsageError(f"不是有效的 tar.gz：{archive}（{exc}）") from exc
    symlinks: list[tuple[tarfile.TarInfo, Path]] = []
    with bundle:
        for member in bundle.getmembers():
            raw_name = member.name.replace("\\", "/")
            parts = [part for part in raw_name.split("/") if part not in ("", ".")]
            if not parts:
                continue
            if raw_name.startswith("/") or ".." in parts or parts[0].endswith(":"):
                raise CliUsageError(f"tar.gz 内含有越界路径，拒绝解压：{member.name!r}（{archive}）")
            target = dest.joinpath(*parts)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            if member.issym() or member.islnk():
                symlinks.append((member, target))
                continue
            if not member.isfile():
                raise CliUsageError(
                    f"tar.gz 内含特殊文件（设备/FIFO），拒绝解压：{member.name!r}（{archive}）"
                )
            source = bundle.extractfile(member)
            if source is None:  # pragma: no cover - isfile() 已排除
                raise CliUsageError(f"tar.gz 条目无法读取：{member.name!r}（{archive}）")
            target.parent.mkdir(parents=True, exist_ok=True)
            with source, open(target, "wb") as sink:
                shutil.copyfileobj(source, sink, 1024 * 1024)
            # POSIX 上 node/npm 需要可执行位；Windows 忽略 chmod。
            if member.mode & 0o111:
                try:
                    os.chmod(target, 0o755)
                except OSError:  # pragma: no cover - 权限不足不影响读取
                    pass

    root = dest.resolve()
    for member, target in symlinks:
        link = member.linkname.replace("\\", "/")
        resolved = (target.parent / link).resolve() if not os.path.isabs(link) else Path(link).resolve()
        try:
            resolved.relative_to(root)
        except ValueError:
            raise CliUsageError(
                f"tar.gz 内符号链接指向解压目录之外，拒绝：{member.name!r} -> {member.linkname!r}"
            ) from None
        if not resolved.exists():
            raise CliUsageError(
                f"tar.gz 内符号链接目标不存在：{member.name!r} -> {member.linkname!r}（{archive}）"
            )
        target.parent.mkdir(parents=True, exist_ok=True)
        if resolved.is_dir():
            shutil.copytree(resolved, target, dirs_exist_ok=True)
        else:
            shutil.copy2(resolved, target)


def _node_exe_in(root: Path) -> Path | None:
    """在某层目录里找 Node 主程序（zip 根布局 / tar.gz 的 bin 布局都认）。"""

    for candidate in (root / node_runtime.node_exe_name(), root / "bin" / node_runtime.node_exe_name()):
        try:
            if candidate.is_file():
                return candidate
        except OSError:  # pragma: no cover
            continue
    return None


def _locate_node_root(base: Path) -> Path:
    """官方包都带一层 ``node-vX-<platform>/``；找出真正含 Node 主程序的那层。"""

    if _node_exe_in(base) is not None:
        return base
    depth_limit = 3
    for dirpath, dirnames, _filenames in os.walk(base):
        current = Path(dirpath)
        depth = len(current.relative_to(base).parts)
        if depth >= depth_limit:
            dirnames[:] = []
        if _node_exe_in(current) is not None:
            return current
    raise CliUsageError(
        f"解压后的目录里找不到 {node_runtime.node_exe_name()}（{base}）；这不是可用的 Node 分发包"
    )


def _node_version_output(exe: Path) -> str:
    """跑一次 ``node --version``：返回真实输出（失败返回空串）。

    这是安装的**唯一验收标准**——文件解压出来不算数，二进制必须真的能跑。
    """

    try:
        completed = subprocess.run(
            [str(exe), "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            env=child_env(),
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if completed.returncode != 0:
        return ""
    return (completed.stdout or "").strip()


def _print_node_recovery(home: Path) -> None:
    """失败时的可复制重试命令（不猜镜像、不静默降级）。"""

    print("请稍后重试（可复制）：", file=sys.stderr)
    print(f'  koven setup-node --home "{home}"', file=sys.stderr)
    print(
        f"  兜底：自行安装 Node.js LTS 后重跑；或把官方 zip 解压到 {node_runtime.node_dir(home)}",
        file=sys.stderr,
    )


def _cmd_setup_node(args: argparse.Namespace) -> int:
    """``koven setup-node``：下载 Node LTS 便携版到 ``<home>/runtime/node``。

    ``koven setup`` 默认就会调用它；单命令用于补装 / 换版本 / 修复被删的目录。
    幂等：同版本已装且主程序能跑时**不联网**（除非 ``--force`` 或指定了别的版本）。
    任何一步失败都不动已装好的运行时（staging 目录解压 + 校验通过才原子替换）。
    """

    home = _home(args)
    force = bool(getattr(args, "force", False))
    as_json = bool(getattr(args, "json", False))
    explicit = str(getattr(args, "version", "") or "").strip().lstrip("v")
    target_dir = node_runtime.node_dir(home)
    manifest_path = node_runtime.node_manifest_path(home)

    current = node_runtime.node_status(home)
    if current["available"] and not force:
        current_version = str(current["version"] or "")
        if not explicit or explicit == current_version:
            message = (
                f"Node 运行时：已安装 {current_version or '未知版本'}，跳过"
                "（幂等；换版本用 --version，强制重装用 --force）"
            )
            if as_json:
                print(
                    json.dumps(
                        {"ok": True, "skipped": True, "reason": "already_installed", "message": message, **current},
                        ensure_ascii=False,
                        indent=2,
                    )
                )
            else:
                print(message)
                print(f"  路径: {current['path']}")
            return 0

    tag, ext = _node_platform_tag()
    try:
        if explicit:
            version = explicit
        else:
            index_key = _node_index_key(tag, ext)
            print(f"Node 运行时：查询最新 LTS 版本（{index_key}）…", flush=True)
            version = _latest_node_lts(index_key)
    except CliUsageError as exc:
        print(f"失败：{exc}", file=sys.stderr)
        _print_node_recovery(home)
        return 1

    archive_name = f"node-v{version}-{tag}.{ext}"
    url = f"{NODE_DIST_BASE}/v{version}/{archive_name}"
    runtime_dir = target_dir.parent
    try:
        runtime_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        print(f"创建运行时目录失败：{runtime_dir}（{exc}）", file=sys.stderr)
        return 1

    work = Path(tempfile.mkdtemp(prefix=".node-staging-", dir=str(runtime_dir)))
    try:
        archive = work / archive_name
        print(f"Node 运行时：下载 {url}", flush=True)
        try:
            _download_node_archive(url, archive)
        except CliUsageError as exc:
            print(f"失败：{exc}", file=sys.stderr)
            _print_node_recovery(home)
            return 1

        digest = _sha256_file(archive)
        checksums = _node_checksums(version)
        expected = checksums.get(archive_name, "")
        if expected and digest != expected:
            print(
                f"失败：{archive_name} 的 sha256 与 nodejs.org 公布的不一致"
                f"（期望 {expected}，实际 {digest}）；下载被篡改或损坏则停止安装",
                file=sys.stderr,
            )
            return 1
        if not expected:
            print(
                "警告：拿不到官方 SHASUMS256.txt，只记录本地计算的 sha256（未与官方比对）",
                file=sys.stderr,
            )

        extracted = work / "extracted"
        print(f"Node 运行时：解压 {archive_name}", flush=True)
        try:
            if ext == "zip":
                _extract_zip_safely(archive, extracted)
            else:
                _extract_tarball_safely(archive, extracted)
            payload = _locate_node_root(extracted)
            staged_exe = _node_exe_in(payload)
            if staged_exe is None:  # pragma: no cover - _locate_node_root 已保证
                raise CliUsageError(f"解压结果里找不到 {node_runtime.node_exe_name()}")
            reported = _node_version_output(staged_exe)
            actual = reported.lstrip("v")
            if not reported:
                raise CliUsageError("解压出的 node 无法执行 --version（文件损坏或平台不匹配）")
            if actual != version:
                raise CliUsageError(f"解压出的 node 报 {reported}，与下载的 {version} 不一致")
        except CliUsageError as exc:
            print(f"失败：{exc}", file=sys.stderr)
            _print_node_recovery(home)
            return 1

        # 真校验通过后才替换：替换失败会自己回滚到旧目录（见 _swap_tree）。
        _swap_tree(payload, target_dir)
        exe = node_runtime.node_exe(home)
    finally:
        shutil.rmtree(work, ignore_errors=True)

    record = {
        "version": version,
        # 二进制自报的原始输出（v22.11.0），排查「清单写的和跑的不一样」用。
        "raw_version": reported,
        "exe": str(exe) if exe else "",
        "path": str(target_dir),
        "source": url,
        "archive": archive_name,
        "sha256": digest,
        "sha256_verified": bool(expected),
        "installed_at": datetime.now(timezone.utc).isoformat(),
    }
    try:
        _write_json_atomic(manifest_path, record)
    except OSError as exc:
        print(f"写入 {manifest_path} 失败：{exc}", file=sys.stderr)
        return 1

    if as_json:
        print(json.dumps({"ok": True, "skipped": False, **record}, ensure_ascii=False, indent=2))
        return 0
    print(f"完成：Node {reported} 已安装到 {target_dir}")
    print(f"  主程序: {exe}")
    print(f"  来源: {url}")
    print(f"  sha256: {digest}（{'已与官方 SHASUMS256.txt 比对' if expected else '未与官方比对'}）")
    print(f"  清单: {manifest_path}")
    print("提示：子进程的 PATH 由 child_env() 前插该目录，系统 PATH 不会被修改。")
    return 0


#: 迁移结果里 ``skipped`` 码的中文解释（不认识就原样打印，不编造）。
_MIGRATION_SKIP_REASONS = {
    "env_exists": ".env 已存在，不覆盖用户现有密钥",
    "no_dpapi": "没有旧 DPAPI 密钥库，无需迁移",
    "vault_unsupported": "当前平台/环境不支持 DPAPI",
    "no_secrets": "DPAPI 库里没有需要迁移的密钥",
    "vault_error": "读取 DPAPI 凭据库失败",
    "migration_incomplete": "部分密钥解密失败，本次未写入（保留旧库，下次可重试）",
}


def _setup_layout(home: Path) -> None:
    """第 1 步：幂等建家目录（config.yaml / AGENTS.md / memories…）。"""

    try:
        from koven.storage.layout import ensure_layout  # noqa: PLC0415 - 只有 setup 需要
    except ImportError:
        print(
            "警告：当前 CLI 不含 storage.layout，跳过家目录布局（升级到新版本后重新执行 koven setup）",
            file=sys.stderr,
        )
        return
    try:
        created = ensure_layout(AppPaths(home))
    except Exception as exc:  # noqa: BLE001 - 布局失败不能阻断浏览器安装
        print(f"警告：家目录布局创建失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        return
    if created:
        print(f"家目录：新建 {len(created)} 项（{', '.join(created)}）")
    else:
        print("家目录：已是最新（幂等，不覆盖用户改动）")
    print(f"家目录：{home}")


def _setup_migration(home: Path) -> None:
    """第 2 步：DPAPI → .env 一次性迁移（best-effort，任何失败都只警告）。"""

    try:
        from koven.storage.migration import migrate_dpapi_to_env  # noqa: PLC0415
    except ImportError:
        print("警告：当前 CLI 不含 storage.migration，跳过旧密钥迁移", file=sys.stderr)
        return
    try:
        result = migrate_dpapi_to_env(AppPaths(home))
    except Exception as exc:  # noqa: BLE001 - 迁移绝不能把安装流程搞挂
        print(f"警告：密钥迁移失败：{type(exc).__name__}: {exc}（稍后可重跑 koven setup）", file=sys.stderr)
        return
    if result.get("ok"):
        print(
            f"密钥迁移：{result.get('migrated')} 条已写入 {result.get('env_path')}"
            f"（旧库备份：{result.get('backup')}）"
        )
        return
    skipped = str(result.get("skipped") or "unknown")
    reason = _MIGRATION_SKIP_REASONS.get(skipped, skipped)
    print(f"密钥迁移：跳过（{reason}）")


def _setup_desktop_install_args(args: argparse.Namespace) -> argparse.Namespace:
    """把 ``setup`` 的参数翻译成 ``desktop install/update`` 认的参数集。

    桌面壳的安装逻辑（来源解析、暂存、原子换版、写 desktop.json、同版本跳过）
    只在 ``_install_or_update_desktop`` 里实现一份；setup 通过这里复用，**不复制代码**。
    桌面壳一律装进 ``<home>/desktop``（``home`` 单独传参），不会落到默认位置。
    """

    return argparse.Namespace(
        from_source=str(getattr(args, "desktop_from", "") or "").strip(),
        version="",
        force=False,
        no_shortcut=False,
        json=False,
    )


def _print_desktop_setup_failure(exc: Exception, *, home: Path, updating: bool) -> None:
    """Print actionable English retry commands when desktop setup fails."""

    retry = "koven desktop update" if updating else "koven desktop install"
    print(f"warn: desktop install failed: {type(exc).__name__}: {exc}", file=sys.stderr)
    print(
        "warn: workspace, secrets, and browser are kept intact (no rollback); retry desktop later:",
        file=sys.stderr,
    )
    print(f'  koven setup --home "{home}"', file=sys.stderr)
    print(f"  {retry}", file=sys.stderr)


def _setup_desktop(home: Path, args: argparse.Namespace) -> bool:
    """Install/update desktop shell; never aborts setup on failure."""

    desktop_args = _setup_desktop_install_args(args)
    root = _desktop_root(home)
    app_dir = _desktop_app_dir(home)
    updating = app_dir.is_dir()
    try:
        _install_or_update_desktop(desktop_args, home, updating=updating)
    except KeyboardInterrupt:
        raise
    except Exception as exc:  # noqa: BLE001 - desktop failures never roll back completed steps
        _print_desktop_setup_failure(exc, home=home, updating=updating)
        return False
    manifest, _error = _read_desktop_manifest(root)
    version = _installed_desktop_version(app_dir, manifest)
    print(f"  -> desktop {version} ready ({app_dir})")
    return True


def _cmd_setup(args: argparse.Namespace) -> int:
    """``koven setup``: idempotent environment provisioning in BuildKit console style."""

    home = _home(args)
    console = StepConsole(total=4)
    console.header(f"Koven setup (home={home})")

    t_home = console.start_timer()
    boot = _bootstrap_cli(home, label="setup")
    if boot is None:
        console.fail("home", "config.yaml syntax error; fix and rerun koven setup", started_at=t_home)
        return 1
    home_action = (
        f"created {len(boot.created)} entries" if boot.created else "workspace layout ready"
    )
    console.done("home", home_action, started_at=t_home)

    if getattr(args, "verbose", False):
        uv_paths = managed_uv_paths(home)
        console.detail(f"uv: {uv_paths['uv']}")
        console.detail(f"python: {uv_paths['python']}")
        console.detail(f"bin: {uv_paths['bin']}")

    injected = list(boot.env.get("injected") or [])
    kept = list(boot.env.get("kept") or [])
    if injected or kept:
        console.detail(f".env: {len(injected)} injected, {len(kept)} kept")
    if boot.config_error:
        console.detail(f"warn: config.yaml {boot.config_error}", err=True)

    t_browser = console.start_timer()
    code = _cmd_setup_browser(args)
    if code != 0:
        console.fail("runtime/browser", f"exit {code}", started_at=t_browser)
        console.finish_fail("Koven setup incomplete")
        return 1
    console.done("runtime/browser", "chromium runtime ready", started_at=t_browser)

    if getattr(args, "no_node", False):
        console.skip("runtime/node", "--no-node")
        node_state = "skipped"
    else:
        t_node = console.start_timer()
        node_ok = _cmd_setup_node(args) == 0
        node_state = "ok" if node_ok else "failed"
        if node_ok:
            console.done("runtime/node", "node LTS ready", started_at=t_node)
        else:
            console.fail("runtime/node", "install failed (run `koven setup-node` to retry)", started_at=t_node)

    if getattr(args, "no_desktop", False):
        console.skip("desktop", "--no-desktop")
        desktop_state = "skipped"
    elif sys.platform != "win32":
        console.skip("desktop", "Windows-only (use `koven serve` for Web UI)")
        desktop_state = "skipped"
    else:
        t_desk = console.start_timer()
        desk_ok = _setup_desktop(home, args)
        desktop_state = "ok" if desk_ok else "failed"
        if desk_ok:
            console.done("desktop", "desktop shell ready", started_at=t_desk)
        else:
            console.fail("desktop", "install skipped after warning", started_at=t_desk)

    if desktop_state == "failed" or node_state == "failed":
        console.finish_partial("Koven setup complete")
    else:
        console.finish_ok("Koven setup complete")
    return 0


# ---------------------------------------------------------------------------
# serve
# ---------------------------------------------------------------------------


def _is_loopback(host: str) -> bool:
    text = (host or "").strip().strip("[]")
    if text.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(text).is_loopback
    except ValueError:
        return False


def _read_token_file(path_text: str) -> str:
    path = Path(path_text).expanduser()
    try:
        token = path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise CliUsageError(f"读取 token 文件失败：{path}（{exc}）") from exc
    if len(token) < _MIN_TOKEN_HEX_LEN or len(token) % 2 or any(c not in "0123456789abcdefABCDEF" for c in token):
        raise CliUsageError(
            f"token 文件内容必须是 >= {_MIN_TOKEN_HEX_LEN} 位的偶数长度 hex：{path}"
        )
    return token


def _resolve_serve_target(
    args: argparse.Namespace, home: Path | None = None
) -> tuple[str, int, str]:
    """``serve`` 的实际监听目标：显式参数 > ``config.yaml gateway.*`` > 默认值。

    ``home is None`` 时跳过配置（参数解析单测 / 没有数据根的场景）：只看显式
    参数与内置默认值，绝不读真实用户家目录。
    """

    host_arg = getattr(args, "host", None)
    port_arg = getattr(args, "port", None)
    if host_arg is not None and not str(host_arg).strip():
        raise CliUsageError("--host 不能为空（本机用 127.0.0.1）")
    if home is None:
        host = str(host_arg or "").strip() or DEFAULT_GATEWAY_HOST
        port = 0 if port_arg is None else int(port_arg)
        source = "cli" if (host_arg is not None or port_arg is not None) else "default"
        return host, port, source
    return resolve_gateway_endpoint(home, host=host_arg, port=port_arg)


def _validate_serve(
    args: argparse.Namespace, home: Path | None = None
) -> tuple[str, int, str | None, Path | None]:
    host, port, _source = _resolve_serve_target(args, home)
    token_file = str(getattr(args, "token_file", "") or "").strip()
    token: str | None = None
    token_path: Path | None = None
    if token_file:
        token_path = Path(token_file).expanduser()
        token = _read_token_file(token_file)
    if not _is_loopback(host) and not token:
        raise CliUsageError(
            f"拒绝无 token 对外监听：--host {host} 不是回环地址，必须提供 --token-file"
            "（建议配合 Tailscale / SSH 隧道，不要裸公网 HTTP）"
        )
    if not 0 <= port <= 65535:
        raise CliUsageError("--port 必须在 0-65535 之间")
    return host, port, token, token_path


def _write_state(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    # 尽力收紧权限（Windows 上 os.chmod 只影响只读位，POSIX 上给出 0600）。
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _cmd_serve_stdio(args: argparse.Namespace) -> int:
    """``serve --stdio-handshake``：桌面壳的私有入口，委托 ``server_main``。

    这里刻意不调用 ``_validate_serve``：token 可以来自 stdin 的握手 JSON（父进程
    现场生成），所以「非回环必须带 token」无法在解析参数阶段先验；本模式也**只**
    允许回环地址，从根上避免裸公网。
    """

    host = str(args.host or "").strip() or DEFAULT_GATEWAY_HOST
    if not _is_loopback(host):
        raise CliUsageError("--stdio-handshake 只允许回环地址：桌面壳子进程不应对外监听")
    token_file = str(getattr(args, "token_file", "") or "").strip()
    token = _read_token_file(token_file) if token_file else None
    from koven import server_main  # noqa: PLC0415 - 只有该模式才需要 uvicorn 依赖图

    return server_main.run_stdio_handshake(host=host, port=int(args.port or 0), token=token)


def _cmd_serve(args: argparse.Namespace) -> int:
    if getattr(args, "stdio_handshake", False):
        return _cmd_serve_stdio(args)
    home = _home(args)
    host, port, token, token_path = _validate_serve(args, home)
    # 来源只用于启动日志：cli（显式） / config（config.yaml gateway.*） / default。
    _resolved_host, _resolved_port, source = _resolve_serve_target(args, home)

    # 启动链：家目录 → .env 白名单注入 → DPAPI 迁移 → AppConfig。
    # 只有 config.yaml 语法错才在绑定端口/写 state 之前拒绝启动。
    boot = _bootstrap_cli(home, label="serve")
    if boot is None:
        return 3

    try:
        import uvicorn  # noqa: PLC0415 - serve 才需要
    except ImportError as exc:  # pragma: no cover
        print(f"缺少 uvicorn：{exc}", file=sys.stderr)
        return 3

    from koven.api.app import create_app  # noqa: PLC0415
    from koven.api.swarm_service import SwarmService  # noqa: PLC0415
    from koven.runtime import handshake  # noqa: PLC0415

    # 把启动期配置交给进程级组合根（首次 instance() 消费）。
    SwarmService.configure(boot.config)

    if token is None:
        # 回环且未指定 token：生成一次性 token 并写入 state（仅本机用户可读），
        # 否则中间件 fail-closed，除 health 外全部 401。
        import secrets  # noqa: PLC0415

        token = secrets.token_hex(32)
        generated_token = True
    else:
        generated_token = False
    handshake.set_handshake_token(token)

    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    listener = socket.socket(family, socket.SOCK_STREAM)
    try:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind((host, port))
        listener.listen(128)
        actual_port = int(listener.getsockname()[1])
    except OSError as exc:
        listener.close()
        print(f"端口绑定失败：{host}:{port}（{exc}）", file=sys.stderr)
        return 4

    state_path = _state_path(home)
    state_payload = {
        "pid": os.getpid(),
        "host": host,
        "port": actual_port,
        "version": __version__,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "active_runs": [],
        "served_projects": [],
        "argv": list(sys.argv),
        # 监听值来源：cli / config / default（排障时不用猜配置有没有生效）。
        "source": source,
    }
    if generated_token:
        # 仅本机一键启动时生成的一次性 token 才落到 state（用户无权指定时否则无人可用）。
        state_payload["token"] = token
    if token_path is not None:
        state_payload["token_file"] = str(token_path)
    try:
        _write_state(state_path, state_payload)
    except OSError as exc:
        listener.close()
        print(f"写入状态文件失败：{state_path}（{exc}）", file=sys.stderr)
        return 3

    address = f"http://{host}:{actual_port}"
    if args.json:
        print(json.dumps({
            "pid": os.getpid(),
            "host": host,
            "port": actual_port,
            "url": address,
            "source": source,
        }, ensure_ascii=False))
    else:
        print(
            f"Koven 引擎已启动：{address}（pid={os.getpid()}，"
            f"host={host} port={actual_port} source={source}，Ctrl-C 停止）",
            flush=True,
        )

    config = uvicorn.Config(
        create_app(),
        host=host,
        port=actual_port,
        workers=1,
        access_log=False,
        log_level="warning",
        timeout_graceful_shutdown=2,
    )
    server = uvicorn.Server(config)
    try:
        server.run(sockets=[listener])
    except OSError as exc:
        print(f"引擎启动失败：{exc}", file=sys.stderr)
        return 3
    finally:
        try:
            listener.close()
        except OSError:
            pass
        # 只删除本进程写下的 state，避免误删后来启动的实例。
        current, _error = _read_state(state_path)
        if current and current.get("pid") == state_payload["pid"]:
            try:
                state_path.unlink(missing_ok=True)
            except OSError:
                pass
        handshake.clear_handshake_token()
    return 0


# ---------------------------------------------------------------------------
# batch run（保持 A-006 行为）
# ---------------------------------------------------------------------------


def _load_items(path: str) -> list[Any]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(raw, dict) and "items" in raw:
        raw = raw["items"]
    if not isinstance(raw, list) or not raw:
        raise ValueError("items 文件必须是非空 JSON 数组（或 {\"items\": [...]})")
    return raw


def _ensure_project(db: SwarmDB, root: Path) -> dict[str, Any]:
    for project in db.list_projects():
        if Path(str(project["root_path"])).resolve() == root.resolve():
            return project
    return db.create_project(name=root.name or "batch", root_path=str(root))


def _spec_factory(**kwargs: Any) -> Any:
    from koven.runtime.interfaces import WorkerTaskSpec

    allowed = {
        "session_id",
        "run_id",
        "card_id",
        "role",
        "goal",
        "system_context",
        "working_directory",
        "provider_id",
        "model",
        "worker_role",
        "stage",
        "ownership_globs",
        "allowed_tools",
        "project_id",
        "worker_id",
    }
    return WorkerTaskSpec(**{key: value for key, value in kwargs.items() if key in allowed})


def _build_runtime(db: SwarmDB, paths: AppPaths, provider_id: str, model: str) -> Any:
    """按已保存的 provider 配置构建真实运行时；缺配置时抛结构化错误。"""

    from koven.providers.gateway import LLMGateway
    from koven.providers.native_search import native_search_backend
    from koven.providers.store import ProviderStore
    from koven.providers.vault import DpapiVault
    from koven.runtime.agent_runtime import LocalAgentRuntime

    store = ProviderStore(paths, vault=DpapiVault(paths))
    providers = [cfg for cfg in store.configs() if cfg.id]
    if not providers:
        raise RuntimeError("BATCH_PROVIDER_MISSING：尚未配置任何模型供应商（先用桌面端或 API 配置 provider）")
    # 压缩阈值/保留轮数/context_window 与桌面端同源：读 config.yaml；读坏时回落默认。
    # 先读配置再建网关：``web.search_backend=openai-native`` 要传进网关才能生效。
    try:
        from koven.storage.app_config import load_config  # noqa: PLC0415

        config: Any = load_config(paths)
    except Exception:  # noqa: BLE001 - 配置损坏不能阻断批量运行
        config = None
    gateway = LLMGateway(
        providers,
        vault=DpapiVault(paths),
        recorder=lambda **row: db.add_llm_request(**{k: v for k, v in row.items() if k in _LLM_ROW_FIELDS}),
        web_search_backend=native_search_backend(config),
    )
    if provider_id:
        gateway.provider(provider_id)  # 未知 provider 立刻失败
    return LocalAgentRuntime(gateway, db=db, config=config)


_LLM_ROW_FIELDS = {
    "session_id",
    "run_id",
    "card_id",
    "provider",
    "model",
    "purpose",
    "prompt_tokens",
    "completion_tokens",
    "cached_tokens",
    "latency_ms",
    "error_code",
    "attempt_no",
}


async def _run_batch(args: argparse.Namespace) -> dict[str, Any]:
    root = Path(args.project).expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f"项目目录不存在：{root}")
    policy_for(args.mode)  # 未知/非法模式立刻报错
    paths = AppPaths(args.home or None)
    db = SwarmDB(paths.db_path)
    try:
        project = _ensure_project(db, root)
        session = db.create_session(
            project_id=str(project["id"]),
            title=f"batch:{args.title}"[:80],
            workspace_mode="plain",  # batch 无 worktree
            base_branch=str(project.get("default_base_branch") or "main"),
        )
        runtime = None
        if not args.dry_run:
            runtime = _build_runtime(db, paths, args.provider_id, args.model)
        orchestrator = KovenOrchestrator(
            db,
            runtime=runtime,
            paths=paths,
            spec_factory=_spec_factory if runtime is not None else None,
            repo_root=str(root),
            config={"default_provider": args.provider_id, "default_model": args.model},
        )
        runner = BatchRunner(
            orchestrator,
            db,
            session_id=str(session["id"]),
            title=args.title,
            goal=args.goal,
            repo_root=str(root),
        )
        items = _load_items(args.items)
        if args.dry_run:
            planned = runner.plan(items)
            return {
                "ok": True,
                "dry_run": True,
                "mode": args.mode,
                "run_id": (planned.get("run") or {}).get("id"),
                "cards": [(c.get("wave"), c.get("role"), c.get("title")) for c in planned.get("cards") or []],
                "policy": planned.get("policy"),
                "worktree_required": policy_for(args.mode).isolated_worktree,
            }
        return await runner.run(items)
    finally:
        db.close()


def _cmd_run(args: argparse.Namespace) -> int:
    result = asyncio.run(_run_batch(args))
    print(json.dumps(result, ensure_ascii=False, indent=2 if not args.json else None, default=str))
    return 0 if result.get("ok") else 1


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------


def _force_utf8_output() -> None:
    """把 stdout/stderr 钉成 UTF-8：Windows 控制台默认 cp936，管道捕获会变乱码。"""

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except Exception:  # pragma: no cover - 非常规流
            pass



# ---------------------------------------------------------------------------
# desktop（CLI 管理桌面壳）
# ---------------------------------------------------------------------------
#
# 方向：不再发 NSIS 安装器。桌面壳是预构建的 electron ``win-unpacked`` 目录，
# 由 CLI 解到 ``<home>/desktop/app``：``install`` 首次装、``update`` 换版、
# ``status`` 看版本、``path`` 给脚本取路径。版本记录在同目录 ``desktop.json``。
#
# 换版是「先解到同目录的临时目录，再目录改名原子替换」：旧目录先改名成
# ``.app.old-<ts>``，新目录改名到位后才删旧目录；中途任何一步失败都回滚，
# 因此失败不会留下半个新版本，也不会弄丢旧版本。


def _desktop_root(home: Path) -> Path:
    return home / DESKTOP_DIR_NAME


def _desktop_app_dir(home: Path) -> Path:
    return _desktop_root(home) / DESKTOP_APP_DIR_NAME


def _read_desktop_manifest(root: Path) -> tuple[dict[str, Any] | None, str | None]:
    """读 ``<home>/desktop/desktop.json``；不存在返回 ``(None, None)``。"""

    target = root / DESKTOP_MANIFEST_NAME
    if not target.is_file():
        return None, None
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return None, f"desktop.json 无法解析：{exc}（文件：{target}）"
    if not isinstance(data, dict):
        return None, f"desktop.json 根节点不是 JSON 对象（文件：{target}）"
    return data, None


def _find_desktop_exe(root: Path) -> Path | None:
    """在解包目录里找主程序；认不出就返回 None（不猜、不补默认值）。"""

    if not root.is_dir():
        return None
    for name in DESKTOP_EXE_NAMES:
        candidate = root / name
        if candidate.is_file():
            return candidate
    try:
        others = [
            path
            for path in root.glob("*.exe")
            if path.is_file() and not path.name.lower().startswith(("unins", "elevate", "squirrel"))
        ]
    except OSError:
        return None
    # 只有唯一候选时才敢认：多 exe 的目录（sidecar/helper）无法可靠判断主程序。
    return others[0] if len(others) == 1 else None


def _desktop_shortcut_path() -> Path:
    profile = os.environ.get("USERPROFILE", "").strip() or str(Path.home())
    return Path(profile) / "Desktop" / f"{DESKTOP_SHORTCUT_NAME}.lnk"


def _desktop_manifest_shortcut(manifest: dict[str, Any] | None) -> dict[str, Any] | None:
    """读 ``desktop.json`` 里记录的快捷方式意图。

    新格式：``{"requested": bool, "path": str|null}``；``requested`` 是**用户意图**，
    ``path`` 只有真的建成后才写（绝不把「想建的路径」当「已存在」）。

    返回 ``None`` 表示旧版 manifest 没有记录意图（旧版 update 无条件建 lnk），
    由调用方按历史行为兜底，不能假装用户说过「不要」。
    """

    data = manifest or {}
    raw = data.get("shortcut")
    if isinstance(raw, dict):
        return {
            "requested": bool(raw.get("requested")),
            "path": str(raw["path"]) if raw.get("path") else None,
        }
    return None


#: 从文件名/目录名里抠 semver：``koven-desktop-0.1.0-win-x64-unpacked.zip`` → 0.1.0。
_DESKTOP_SEMVER_RE = re.compile(r"(?<![\w.])v?(\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.]+)?)")
#: 版本后面紧跟的平台/产物词不是 prerelease：``2.0.0-x64`` 的版本是 ``2.0.0``。
_DESKTOP_PLATFORM_TOKENS = frozenset(
    {
        "x64",
        "x86",
        "arm64",
        "ia32",
        "win",
        "windows",
        "linux",
        "mac",
        "unpacked",
        "portable",
        "setup",
        "installer",
    }
)


def _read_desktop_version_file(root: Path) -> dict[str, Any]:
    """读产物根/``resources`` 下的 ``koven-version.json``；读不到或坏了返回空 dict。

    build_installer 把它写在 ``win-unpacked`` 根，解包后就在 ``app/`` 根；老产物
    没有这个文件，此时返回空 dict，由调用方继续退到文件名解析。
    """

    for rel in (DESKTOP_VERSION_FILE_NAME, f"resources/{DESKTOP_VERSION_FILE_NAME}"):
        candidate = root / rel
        if not candidate.is_file():
            continue
        try:
            data = json.loads(candidate.read_text(encoding="utf-8", errors="replace"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(data, dict):
            return data
    return {}


def _version_from_name(name: str) -> str:
    """从来源名里取 semver（``koven-desktop-<ver>-...zip`` / 目录名）；取不到返回空串。"""

    match = _DESKTOP_SEMVER_RE.search(Path(str(name)).name)
    if not match:
        return ""
    value = match.group(1)
    core, _, suffix = value.partition("-")
    if suffix and suffix.split(".")[0].lower() in _DESKTOP_PLATFORM_TOKENS:
        return core  # ``2.0.0-x64`` / ``2.0.0-win`` 是平台后缀，不是 prerelease
    return value


def _desktop_version_hint(root: Path, explicit: str, *, source_name: str = "") -> str:
    """版本来源顺序：``--version`` → 产物 ``koven-version.json`` → 来源文件名/目录名 →
    旧版 ``version`` / ``version.json`` 文件 → 「未知」。

    ``source_name`` 是 ``--from`` 指向的 zip（或目录）名：zip 里没有版本文件时，
    ``koven-desktop-<ver>-win-x64-unpacked.zip`` 这个名字本身就是版本证据。
    """

    text = str(explicit or "").strip()
    if text:
        return text
    if root.is_dir():
        value = _read_desktop_version_file(root).get("version")
        if isinstance(value, str) and value.strip():
            return value.strip()
    for candidate_name in (source_name, root.name):
        found = _version_from_name(candidate_name)
        if found:
            return found
    for rel in ("version", "resources/version.json", "version.json"):
        candidate = root / rel
        if not candidate.is_file():
            continue
        try:
            raw = candidate.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            continue
        if not raw:
            continue
        if candidate.suffix.lower() == ".json":
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                continue
            value = data.get("version") if isinstance(data, dict) else None
            if isinstance(value, str) and value.strip():
                return value.strip()
            continue
        if "\n" not in raw and len(raw) <= 64:
            return raw
    return DESKTOP_VERSION_UNKNOWN


def _versions_equal(left: str, right: str) -> bool:
    def norm(value: str) -> str:
        return str(value or "").strip().lower().lstrip("v")

    left_norm, right_norm = norm(left), norm(right)
    if not left_norm or not right_norm or DESKTOP_VERSION_UNKNOWN in (left_norm, right_norm):
        return False
    return left_norm == right_norm


def _version_is_known(value: str) -> bool:
    """版本是否可用于比较：空串与「未知」都不算（不拿未知硬比成同版本）。"""

    text = str(value or "").strip()
    return bool(text) and text != DESKTOP_VERSION_UNKNOWN


def _installed_desktop_version(app_dir: Path, manifest: dict[str, Any] | None) -> str:
    """已安装版本：``desktop.json`` 优先；记的是「未知」时读产物里的 ``koven-version.json``。

    老版本 CLI 装出来的 ``desktop.json`` 里版本就是「未知」（zip 当时没带版本
    文件），升级后的 ``status`` / ``update`` 靠这一步读出真实版本，不用重装。
    """

    recorded = str((manifest or {}).get("version") or "").strip()
    if _version_is_known(recorded):
        return recorded
    if app_dir.is_dir():
        hinted = _desktop_version_hint(app_dir, "")
        if _version_is_known(hinted):
            return hinted
    return DESKTOP_VERSION_UNKNOWN


def _locate_unpacked_root(base: Path, *, label: str) -> Path:
    """zip 常带一层 ``win-unpacked/``；找出真正含主程序的那层目录。"""

    if _find_desktop_exe(base) is not None:
        return base
    found: list[tuple[int, Path]] = []
    base_depth = len(base.resolve().parts)
    for dirpath, dirnames, _filenames in os.walk(base):
        current = Path(dirpath)
        depth = len(current.resolve().parts) - base_depth
        if depth >= 3:
            dirnames[:] = []
        if _find_desktop_exe(current) is not None:
            found.append((depth, current))
    if not found:
        raise CliUsageError(
            f"missing desktop executable in {label} ({' / '.join(DESKTOP_EXE_NAMES)}); expected Electron win-unpacked output"
        )
    found.sort(key=lambda item: item[0])
    shallowest = found[0][0]
    candidates = [path for depth, path in found if depth == shallowest]
    preferred = [path for path in candidates if path.name.lower() in ("win-unpacked", "unpacked")]
    return (preferred or candidates)[0]


def _extract_zip_safely(archive: Path, dest: Path) -> None:
    """解压 zip 到 ``dest``；拒绝 zip-slip 路径、盘符与符号链接。"""

    dest.mkdir(parents=True, exist_ok=True)
    try:
        bundle = zipfile.ZipFile(archive)
    except zipfile.BadZipFile as exc:
        raise CliUsageError(f"不是有效的 zip：{archive}（{exc}）") from exc
    with bundle:
        for info in bundle.infolist():
            raw_name = info.filename.replace("\\", "/")
            parts = [part for part in raw_name.split("/") if part not in ("", ".")]
            if not parts:
                continue
            if raw_name.startswith("/") or ".." in parts or parts[0].endswith(":"):
                raise CliUsageError(f"zip 内含有越界路径，拒绝解压：{info.filename!r}（{archive}）")
            if info.flag_bits & 0x1:
                raise CliUsageError(f"zip 内含加密条目，无法解压：{info.filename!r}（{archive}）")
            unix_mode = (info.external_attr >> 16) & 0o170000
            if unix_mode == 0o120000:
                raise CliUsageError(f"zip 内含符号链接，拒绝解压：{info.filename!r}（{archive}）")
            target = dest.joinpath(*parts)
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with bundle.open(info) as source, open(target, "wb") as sink:
                shutil.copyfileobj(source, sink, 1024 * 1024)


def _github_token() -> str:
    """``GITHUB_TOKEN`` 必须有值；缺失时报可读错误（不猜、不静默降级）。"""

    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not token:
        raise CliUsageError(
            "未设置 GITHUB_TOKEN（GitHub Release 下载需要它；本机 `gh auth login` 也可替代）"
        )
    return token


def _github_json(token: Optional[str], url: str) -> Any:
    """GET GitHub API；``token`` 为空时走匿名请求（不带 Authorization）。"""

    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "koven-cli",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 - 固定 https 域名
            return json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            if token:
                raise CliUsageError(
                    f"GitHub API 拒绝访问（HTTP {exc.code}）：GITHUB_TOKEN 无效或没有 {DESKTOP_REPO_OWNER}/{DESKTOP_REPO_NAME} 的读权限"
                ) from exc
            raise CliUsageError(
                f"匿名访问 GitHub API 被拒绝（HTTP {exc.code}）：仓库尚未公开、或匿名额度已用尽；"
                "可用本机 gh 登录下载"
            ) from exc
        if exc.code == 404:
            if token:
                raise CliUsageError(
                    f"GitHub 上找不到 {DESKTOP_REPO_OWNER}/{DESKTOP_REPO_NAME} 的 Release（HTTP 404）；确认仓库名/版本号与 token 权限"
                ) from exc
            raise CliUsageError(
                f"匿名访问找不到 {DESKTOP_REPO_OWNER}/{DESKTOP_REPO_NAME} 的 Release（HTTP 404）："
                "仓库可能还是 private，或该版本尚未发布"
            ) from exc
        raise CliUsageError(f"GitHub API 返回 HTTP {exc.code}：{url}") from exc
    except urllib.error.URLError as exc:
        raise CliUsageError(f"无法连接 GitHub API（{exc.reason}）；检查网络/代理，或改用 --from 本地产物") from exc
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise CliUsageError(f"GitHub API 返回的不是 JSON：{exc}") from exc


def _pick_desktop_asset(release: dict[str, Any]) -> dict[str, Any]:
    """从 Release 的 assets 里挑 win-unpacked 的 zip；挑不出就列出真实候选。"""

    tag = str(release.get("tag_name") or "未知")
    assets = [item for item in (release.get("assets") or []) if str(item.get("name") or "").lower().endswith(".zip")]
    if not assets:
        names = ", ".join(str(item.get("name") or "?") for item in (release.get("assets") or [])) or "（没有任何 asset）"
        raise CliUsageError(f"Release {tag} 没有 .zip 资产；现有：{names}")

    def rank(item: dict[str, Any]) -> int:
        name = str(item.get("name") or "").lower()
        score = 0
        if "win" in name or "windows" in name:
            score += 2
        if "unpacked" in name:
            score += 2
        if "x64" in name or "amd64" in name:
            score += 1
        if any(bad in name for bad in ("setup", "installer", "portable")):
            score -= 4
        return score

    assets.sort(key=rank, reverse=True)
    best = assets[0]
    if rank(best) < 0:
        names = ", ".join(str(item.get("name") or "?") for item in assets)
        raise CliUsageError(f"Release {tag} 里只有安装器/便携版，找不到 win-unpacked 的 zip；现有：{names}")
    return best


def _resolve_github_desktop_release(token: Optional[str], requested: str) -> tuple[str, dict[str, Any]]:
    """取 latest 或按版本匹配的 Release，返回 ``(tag, asset)``；``token`` 为空即匿名。"""

    base = f"https://api.github.com/repos/{DESKTOP_REPO_OWNER}/{DESKTOP_REPO_NAME}"
    wanted = str(requested or "").strip()
    if not wanted:
        release = _github_json(token, f"{base}/releases/latest")
        if not isinstance(release, dict):
            raise CliUsageError("GitHub latest release 响应格式异常（不是对象）")
    else:
        releases = _github_json(token, f"{base}/releases?per_page=30")
        if not isinstance(releases, list):
            raise CliUsageError("GitHub releases 响应格式异常（不是数组）")
        matched = [
            item
            for item in releases
            if isinstance(item, dict)
            and _versions_equal(str(item.get("tag_name") or ""), wanted)
        ]
        if not matched:
            tags = ", ".join(str(item.get("tag_name") or "?") for item in releases if isinstance(item, dict)) or "（空）"
            raise CliUsageError(f"找不到版本 {wanted} 的 Release；最近可用 tag：{tags}")
        release = matched[0]
    tag = str(release.get("tag_name") or "").strip()
    if not tag:
        raise CliUsageError("Release 缺少 tag_name，无法确定版本")
    return tag, _pick_desktop_asset(release)


def _download_release_asset(token: Optional[str], asset: dict[str, Any], dest: Path) -> None:
    url = str(asset.get("browser_download_url") or "")
    name = str(asset.get("name") or "asset.zip")
    if not url:
        raise CliUsageError(f"Release asset {name} 缺少 browser_download_url，无法下载")
    headers = {
        "Accept": "application/octet-stream",
        "User-Agent": "koven-cli",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers)
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        with urllib.request.urlopen(request, timeout=300) as response:  # noqa: S310 - 上面校验过 asset URL
            with open(dest, "wb") as sink:
                shutil.copyfileobj(response, sink, 1024 * 1024)
    except urllib.error.HTTPError as exc:
        if token:
            raise CliUsageError(f"下载 {name} 失败（HTTP {exc.code}）；asset 链接可能过期，重试或改用 --from") from exc
        raise CliUsageError(
            f"匿名下载 {name} 失败（HTTP {exc.code}）：仓库未公开或 asset 链接过期；可用本机 gh 登录下载"
        ) from exc
    except urllib.error.URLError as exc:
        raise CliUsageError(f"下载 {name} 失败（{exc.reason}）；检查网络/代理，或改用 --from") from exc

    size = dest.stat().st_size
    expected = asset.get("size")
    if size == 0:
        raise CliUsageError(f"下载 {name} 得到空文件：{dest}")
    if isinstance(expected, int) and expected > 0 and expected != size:
        raise CliUsageError(f"下载 {name} 不完整：期望 {expected} 字节，实际 {size} 字节")


def _run_gh(args: Sequence[str], *, timeout: int, what: str) -> subprocess.CompletedProcess[str]:
    """跑一条 gh 命令；gh 缺失/超时统一转成 ``CliUsageError``。"""

    gh = shutil.which("gh")
    if not gh:
        raise CliUsageError("PATH 上找不到 gh")
    try:
        return subprocess.run(
            [gh, *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise CliUsageError(f"{what} 超时（{timeout}s）") from exc
    except OSError as exc:
        raise CliUsageError(f"{what} 无法执行：{exc}") from exc


def _gh_failure_detail(completed: subprocess.CompletedProcess[str]) -> str:
    """取 gh 真实报错的最后一行（不吞原因，也不打印环境变量）。"""

    text = (completed.stderr or completed.stdout or "").strip()
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1] if lines else f"exit {completed.returncode}"


def _gh_login_state() -> tuple[bool, str]:
    """``gh auth status`` 通过 == 可复用本机登录；不通时给真实原因。"""

    if not shutil.which("gh"):
        return False, "PATH 上找不到 gh"
    try:
        completed = _run_gh(["auth", "status"], timeout=20, what="gh auth status")
    except CliUsageError as exc:
        return False, str(exc)
    if completed.returncode != 0:
        return False, f"gh 未登录：{_gh_failure_detail(completed)}"
    return True, ""


def _gh_release_payload(requested: str) -> tuple[str, dict[str, Any]]:
    """用 gh 取 Release 元数据，返回 ``(tag, {"tag_name", "assets"})``。

    结构化查询走 ``gh release view/list --json``，资产挑选复用
    ``_pick_desktop_asset``——gh 与 token 两条路对「哪个 zip 是桌面包」的判断一致。
    """

    wanted = str(requested or "").strip()
    repo = f"{DESKTOP_REPO_OWNER}/{DESKTOP_REPO_NAME}"
    view_args = ["release", "view"]
    if wanted:
        listed = _run_gh(
            ["release", "list", "-R", repo, "--json", "tagName", "--limit", "100"],
            timeout=60,
            what="gh release list",
        )
        if listed.returncode != 0:
            raise CliUsageError(f"gh release list 失败：{_gh_failure_detail(listed)}")
        try:
            rows = json.loads(listed.stdout or "[]")
        except json.JSONDecodeError as exc:
            raise CliUsageError(f"gh release list 返回的不是 JSON：{exc}") from exc
        if not isinstance(rows, list):
            raise CliUsageError("gh release list 响应格式异常（不是数组）")
        tags = [str(row.get("tagName") or "").strip() for row in rows if isinstance(row, dict)]
        matched = [tag for tag in tags if tag and _versions_equal(tag, wanted)]
        if not matched:
            available = ", ".join(tag for tag in tags if tag) or "（空）"
            raise CliUsageError(f"找不到版本 {wanted} 的 Release；最近可用 tag：{available}")
        view_args.append(matched[0])

    viewed = _run_gh(
        [*view_args, "-R", repo, "--json", "tagName,assets"],
        timeout=60,
        what="gh release view",
    )
    if viewed.returncode != 0:
        raise CliUsageError(f"gh release view 失败：{_gh_failure_detail(viewed)}")
    try:
        data = json.loads(viewed.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise CliUsageError(f"gh release view 返回的不是 JSON：{exc}") from exc
    if not isinstance(data, dict):
        raise CliUsageError("gh release view 响应格式异常（不是对象）")
    tag = str(data.get("tagName") or "").strip() or wanted
    if not tag:
        raise CliUsageError("Release 缺少 tagName，无法确定版本")
    assets = [item for item in (data.get("assets") or []) if isinstance(item, dict)]
    return tag, {"tag_name": tag, "assets": assets}


def _download_desktop_with_gh(requested: str, work: Path) -> tuple[Path, str, str]:
    """用本机 gh 登录下载桌面壳 zip，返回 ``(archive, tag, asset_name)``。"""

    tag, release = _gh_release_payload(requested)
    asset = _pick_desktop_asset(release)
    name = str(asset.get("name") or "desktop.zip")
    dest = work / "gh-download"
    dest.mkdir(parents=True, exist_ok=True)
    completed = _run_gh(
        [
            "release",
            "download",
            tag,
            "-R",
            f"{DESKTOP_REPO_OWNER}/{DESKTOP_REPO_NAME}",
            "-p",
            name,
            "-D",
            str(dest),
            "--clobber",
        ],
        timeout=DESKTOP_GH_TIMEOUT,
        what=f"gh release download {tag}",
    )
    if completed.returncode != 0:
        raise CliUsageError(f"gh release download {tag} 失败：{_gh_failure_detail(completed)}")
    archive = dest / name
    if not archive.is_file():
        raise CliUsageError(f"gh release download 未产出 {name}（目录：{dest}）")
    size = archive.stat().st_size
    if size == 0:
        raise CliUsageError(f"gh release download 得到空文件：{archive}")
    expected = asset.get("size")
    if isinstance(expected, int) and expected > 0 and expected != size:
        raise CliUsageError(f"gh 下载 {name} 不完整：期望 {expected} 字节，实际 {size} 字节")
    return archive, tag, name


def _download_desktop_with_token(requested: str, work: Path) -> tuple[Path, str, str]:
    """走 GitHub API + ``GITHUB_TOKEN`` 下载，返回 ``(archive, tag, asset_name)``。"""

    token = _github_token()
    tag, asset = _resolve_github_desktop_release(token, requested)
    name = str(asset.get("name") or "desktop.zip")
    archive = work / "desktop-token.zip"
    _download_release_asset(token, asset, archive)
    return archive, tag, name


def _desktop_download_failure_message(
    anonymous_error: str,
    gh_error: str,
    token_error: str,
    known_asset: Optional[dict[str, Any]] = None,
) -> str:
    """三条下载路都失败：给真实原因 + 三条可直接复制的命令。"""

    repo = f"{DESKTOP_REPO_OWNER}/{DESKTOP_REPO_NAME}"
    asset = known_asset or {}
    asset_name = str(asset.get("name") or "").strip()
    asset_url = str(asset.get("browser_download_url") or "").strip()
    if asset_url:
        anonymous_recipe = (
            f"     curl -fL -o desktop.zip {asset_url}\n"
            "     koven desktop install --from ./desktop.zip"
        )
    else:
        anonymous_recipe = (
            f"     curl -fL https://api.github.com/repos/{repo}/releases/latest\n"
            f"     # 确认仓库已公开且 Release 已发布，再跑 koven desktop install"
        )
    gh_pattern = f" -p {asset_name}" if asset_name else ""
    gh_from = f"./{asset_name}" if asset_name else "./<asset.zip>"
    return (
        f"无法从 GitHub Release 下载桌面壳（{repo}）——三条路都失败了：\n"
        f"  · 匿名：{anonymous_error or '未尝试'}\n"
        f"  · gh：{gh_error or '不可用'}\n"
        f"  · GITHUB_TOKEN：{token_error or '未设置'}\n"
        "任选一条修好后重试：\n"
        f"  1) 公开仓库匿名下载\n{anonymous_recipe}\n"
        "  2) 复用本机 GitHub 登录\n"
        f"     gh auth login\n"
        f"     gh release download -R {repo}{gh_pattern} -D .\n"
        f"     koven desktop install --from {gh_from}\n"
        "  3) 设置 GITHUB_TOKEN（有仓库读权限）\n"
        '     set GITHUB_TOKEN=<token>   # PowerShell: $env:GITHUB_TOKEN="<token>"\n'
        "     koven desktop install"
    )


def _download_desktop_archive(requested: str, work: Path) -> tuple[Path, str, str]:
    """探测顺序：匿名 API（无 Authorization）→ ``gh``（本机登录）→ ``GITHUB_TOKEN``。

    返回 ``(archive, tag, method)``，``method`` 为 ``anonymous`` / ``gh`` / ``token``。
    任一路失败都降级到下一路；三条都不通才报错，并保留每一条的真实原因。
    """

    anonymous_error = ""
    known_asset: dict[str, Any] = {}
    try:
        tag, asset = _resolve_github_desktop_release(None, requested)
        known_asset = asset
        archive = work / "desktop-anonymous.zip"
        _download_release_asset(None, asset, archive)
        return archive, tag, "anonymous"
    except CliUsageError as exc:
        anonymous_error = str(exc)

    gh_reason = ""
    gh_ready, gh_login_reason = _gh_login_state()
    if gh_ready:
        try:
            archive, tag, _name = _download_desktop_with_gh(requested, work)
            return archive, tag, "gh"
        except CliUsageError as exc:
            gh_reason = str(exc)
    else:
        gh_reason = gh_login_reason

    if gh_reason:
        print(f"提示：gh 下载不可用（{gh_reason}），改用 GITHUB_TOKEN 下载", file=sys.stderr)
    try:
        archive, tag, _name = _download_desktop_with_token(requested, work)
        return archive, tag, "token"
    except CliUsageError as exc:
        token_error = str(exc)
    raise CliUsageError(
        _desktop_download_failure_message(anonymous_error, gh_reason, token_error, known_asset)
    ) from None


#: 桌面壳本机构建：源码包下载地址（公开仓库 tag 归档）。
SOURCE_ARCHIVE_URL = "https://github.com/{slug}/archive/refs/tags/v{version}.tar.gz"


def _ensure_managed_node(home: Path) -> tuple[Optional[Path], str]:
    """确保 <home>/runtime/node 有可用 Node，返回 (目录, 版本)。已装就复用，不联网。"""

    status = node_runtime.node_status(home)
    if status.get("available"):
        path = Path(str(status.get("path") or ""))
        return (path.parent if path.suffix.lower() == ".exe" else path), str(status.get("version") or "")
    args = argparse.Namespace(home=str(home), force=False, json=False, version="")
    if _cmd_setup_node(args) != 0:
        return None, "安装 Node 运行时失败"
    status = node_runtime.node_status(home)
    if not status.get("available"):
        return None, "装完 Node 仍然不可用"
    path = Path(str(status.get("path") or ""))
    return (path.parent if path.suffix.lower() == ".exe" else path), str(status.get("version") or "")


def _download_source_tree(home: Path, version: str) -> tuple[Optional[Path], str]:
    """下载并解压 v<version> 源码包到 <home>/cache/src，返回源码根目录。"""

    import tarfile
    import urllib.request

    slug = f"{DESKTOP_REPO_OWNER}/{DESKTOP_REPO_NAME}"
    cache = Path(home) / "cache" / "src"
    target = cache / f"koven-{version}"
    if (target / "apps" / "desktop").is_dir():
        return target, ""
    cache.mkdir(parents=True, exist_ok=True)
    url = SOURCE_ARCHIVE_URL.format(slug=slug, version=version)
    archive = cache / f"koven-{version}.tar.gz"
    try:
        print(f"  下载源码: {url}")
        urllib.request.urlretrieve(url, archive)
        with tarfile.open(archive, "r:gz") as bundle:
            bundle.extractall(cache)
    except (OSError, tarfile.TarError) as exc:
        return None, f"下载/解压源码包失败：{exc}"
    # GitHub 归档的根目录名可能是 koven-0.2.11（正好等于 target），也可能带别的前缀；
    # 一律按「含 apps/desktop 的那层」认，别按名字猜。
    roots = [p for p in cache.iterdir() if p.is_dir() and (p / "apps" / "desktop").is_dir()]
    roots.sort(key=lambda p: p.name)
    if not roots:
        return None, "源码包里没有 apps/desktop（不是 Koven 源码包？）"
    root = roots[0]
    if root != target:
        try:
            if target.exists():
                shutil.rmtree(target)
            root.rename(target)
        except OSError as exc:
            return None, f"整理源码目录失败：{exc}"
    archive.unlink(missing_ok=True)
    return target, ""


def _build_desktop_from_source(home: Path, requested: str) -> tuple[Optional[Path], str, str]:
    """用托管 Node 在本地构建桌面壳，返回 (win-unpacked, version, 失败原因)。"""

    version = str(requested or "").strip().lstrip("v")
    if not version:
        try:
            tag, _asset = _latest_cli_wheel_asset()
        except CliUsageError as exc:
            return None, "", f"没拿到最新版本号：{exc}"
        version = str(tag or "").lstrip("v")
    if not version:
        return None, "", "版本号为空，无法定位源码包"

    source, reason = _download_source_tree(home, version)
    if source is None:
        return None, version, reason
    node_dir, node_note = _ensure_managed_node(home)
    if node_dir is None:
        return None, version, node_note
    script = source / "scripts" / "build_installer.py"
    if not script.is_file():
        return None, version, f"源码包缺少 {script}"

    env = dict(os.environ)
    env["PATH"] = f"{node_dir}{os.pathsep}{env.get('PATH', '')}"
    env.update(managed_uv_env(home))
    print(f"  构建: 源码 {source} / Node {node_note or '已装'}")
    sys.stdout.flush()
    code = subprocess.run(
        [sys.executable, str(script)],
        cwd=str(source),
        env=env,
    ).returncode
    if code != 0:
        return None, version, f"构建失败（exit {code}）"
    unpacked = source / ".tmp" / "release" / "win-unpacked"
    if not (unpacked / "Koven.exe").is_file():
        return None, version, f"构建产物里没有 Koven.exe（{unpacked}）"
    return unpacked, version, ""


def _prepare_desktop_payload(args: argparse.Namespace, work: Path) -> tuple[Path, str, str, str, str]:
    """把来源整理成 ``work/payload``（完整 win-unpacked 树）。

    返回 ``(payload, version, source_kind, source_label, download_method)``；
    ``download_method`` 是 ``local`` / ``anonymous`` / ``gh`` / ``token``。所有校验都在替换
    之前完成——校验失败时磁盘上的旧版本一点没动。
    """

    payload = work / "payload"
    raw_source = str(getattr(args, "from_source", "") or "").strip()
    explicit = str(getattr(args, "version", "") or "").strip()

    if bool(getattr(args, "build", False)) and not raw_source:
        home = _home(args)
        unpacked, version, reason = _build_desktop_from_source(home, explicit)
        if unpacked is None:
            raise CliUsageError(f"本机构建桌面壳失败：{reason}")
        shutil.copytree(unpacked, payload)
        return payload, version, "dir", f"build:{version}", "build"

    if raw_source:
        source = Path(raw_source).expanduser()
        if not source.exists():
            raise CliUsageError(f"--from 指向的路径不存在：{source}")
        if source.is_dir():
            unpacked = _locate_unpacked_root(source, label=str(source))
            shutil.copytree(unpacked, payload)
            kind, label = "dir", f"dir:{source}"
        elif source.is_file() and source.suffix.lower() == ".zip":
            extracted = work / "extracted"
            _extract_zip_safely(source, extracted)
            unpacked = _locate_unpacked_root(extracted, label=str(source))
            shutil.copytree(unpacked, payload)
            kind, label = "zip", f"zip:{source}"
        else:
            raise CliUsageError(f"--from 只接受 win-unpacked 目录或 .zip 文件：{source}")
        # 版本证据顺序：产物 koven-version.json → 来源名（zip 文件名/目录名）。
        version = _desktop_version_hint(payload, explicit, source_name=source.name)
        method = "local"
    else:
        archive, tag, method = _download_desktop_archive(explicit, work)
        extracted = work / "extracted"
        _extract_zip_safely(archive, extracted)
        unpacked = _locate_unpacked_root(extracted, label=archive.name)
        shutil.copytree(unpacked, payload)
        version = explicit or _desktop_version_hint(payload, "", source_name=archive.name)
        if not _version_is_known(version):
            # 产物/文件名都没版本时才用 Release tag（tag 至少是发布侧的事实）。
            version = str(tag or "").strip().lstrip("v") or DESKTOP_VERSION_UNKNOWN
        kind, label = "github", f"github:{DESKTOP_REPO_OWNER}/{DESKTOP_REPO_NAME}@{tag}"

    exe = _find_desktop_exe(payload)
    if exe is None:
        raise CliUsageError(
            f"missing desktop executable ({' / '.join(DESKTOP_EXE_NAMES)}) in {label}"
        )
    return payload, version, kind, label, method


def _swap_tree(payload: Path, target: Path) -> None:
    """把 ``payload`` 目录原子换到 ``target``；失败回滚到旧目录。

    用于桌面壳 ``desktop/app`` 与 Node 运行时 ``runtime/node``：两者都是
    「整目录替换、失败必须保留旧版」的语义。
    """

    target.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S%f")
    backup = target.with_name(f".{target.name}.old-{stamp}")
    had_old = target.is_dir()
    if had_old:
        os.replace(target, backup)
    try:
        os.replace(payload, target)
    except BaseException:
        # 新目录没换上去：把旧目录改回来（尽力而为，失败也让原始异常继续抛）。
        if had_old and not target.exists():
            try:
                os.replace(backup, target)
            except OSError:
                pass
        raise
    if had_old:
        shutil.rmtree(backup, ignore_errors=True)


def _swap_desktop_payload(payload: Path, app_dir: Path) -> None:
    """把 ``payload`` 目录原子换到 ``app_dir``；失败回滚到旧版本。"""

    _swap_tree(payload, app_dir)


def _write_json_atomic(target: Path, payload: dict[str, Any]) -> Path:
    """原子写 JSON 清单（临时文件 + ``fsync`` + ``os.replace``）。

    清单是「装了什么」的唯一证据：写到一半断电不能留下半个 JSON。
    """

    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return target


def _write_desktop_manifest(root: Path, payload: dict[str, Any]) -> Path:
    """原子写 ``desktop.json``（写临时文件 + ``os.replace``）。"""

    return _write_json_atomic(root / DESKTOP_MANIFEST_NAME, payload)


def _create_desktop_shortcut(exe: Path) -> Path:
    """用 powershell 建 ``桌面\\Koven.lnk``；路径经环境变量传入，避免拼接注入。"""

    if os.name != "nt":
        raise RuntimeError("当前系统不是 Windows，无法创建 .lnk 快捷方式")
    powershell = shutil.which("powershell") or shutil.which("pwsh")
    if not powershell:
        raise RuntimeError("PATH 上找不到 powershell，无法创建桌面快捷方式")
    lnk = _desktop_shortcut_path()
    lnk.parent.mkdir(parents=True, exist_ok=True)
    script = (
        "$ErrorActionPreference='Stop';"
        "$shell=New-Object -ComObject WScript.Shell;"
        "$sc=$shell.CreateShortcut($env:KOVEN_LNK);"
        "$sc.TargetPath=$env:KOVEN_EXE;"
        "$sc.WorkingDirectory=$env:KOVEN_WORKDIR;"
        "$sc.IconLocation=$env:KOVEN_EXE;"
        "$sc.Description='Koven';"
        "$sc.Save();"
        "try{"
        "Add-Type -TypeDefinition 'using System;using System.Runtime.InteropServices;"
        "public static class KovenSh{[DllImport(\"shell32.dll\")]public static extern void SHChangeNotify(int wEventId,int uFlags,IntPtr dwItem1,IntPtr dwItem2);}' "
        "-ErrorAction SilentlyContinue;"
        "[KovenSh]::SHChangeNotify(0x08000000,0,[IntPtr]::Zero,[IntPtr]::Zero);"
        "$ie=Join-Path $env:SystemRoot 'System32\\ie4uinit.exe';"
        "if(Test-Path $ie){& $ie -show 2>$null}"
        "}catch{}"
    )
    env = dict(
        os.environ,
        KOVEN_LNK=str(lnk),
        KOVEN_EXE=str(exe),
        KOVEN_WORKDIR=str(exe.parent),
    )
    completed = subprocess.run(
        [powershell, "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        check=False,
        env=env,
    )
    if completed.returncode != 0 or not lnk.is_file():
        detail = (completed.stderr or completed.stdout or "").strip().splitlines()
        raise RuntimeError(
            f"创建桌面快捷方式失败（exit {completed.returncode}）：{detail[-1] if detail else '未生成 .lnk'}"
        )
    return lnk


def _desktop_status_payload(home: Path) -> dict[str, Any]:
    """只读状态：不创建目录、不联网。"""

    root = _desktop_root(home)
    app_dir = _desktop_app_dir(home)
    manifest, error = _read_desktop_manifest(root)
    data = manifest or {}
    exe = _find_desktop_exe(app_dir)
    installed = app_dir.is_dir() and exe is not None
    artifact = _read_desktop_version_file(app_dir) if installed else {}
    # 只把**真实存在**的 .lnk 报成快捷方式：manifest 里记的路径先看，再看默认桌面。
    # 路径写进 manifest 不代表文件还在（用户可能手动删了）。
    intent = _desktop_manifest_shortcut(manifest)
    candidates: list[Path] = []
    if intent and intent.get("path"):
        candidates.append(Path(str(intent["path"])))
    default_lnk = _desktop_shortcut_path()
    if not any(str(path) == str(default_lnk) for path in candidates):
        candidates.append(default_lnk)
    real_shortcut = next((path for path in candidates if path.is_file()), None)
    payload: dict[str, Any] = {
        "installed": installed,
        "root": str(root),
        "path": str(app_dir),
        # 版本以「装着的产物」为准：desktop.json 记成「未知」时读 app/koven-version.json。
        "version": (_installed_desktop_version(app_dir, manifest) if installed else None),
        "build_time": (artifact.get("build_time") or data.get("build_time")),
        "git_sha": (artifact.get("git_sha") or data.get("git_sha")),
        "source": data.get("source"),
        "source_kind": data.get("source_kind"),
        "download_method": data.get("download_method"),
        "installed_at": data.get("installed_at"),
        "previous_version": data.get("previous_version"),
        "exe": str(exe) if exe else None,
        "shortcut": str(real_shortcut) if real_shortcut else None,
        # None = 旧版 manifest 没记录过意图（未知），不是「用户不要」。
        "shortcut_requested": (bool(intent["requested"]) if intent is not None else None),
    }
    if error:
        payload["error"] = error
    return payload


def _format_desktop_status(payload: dict[str, Any]) -> str:
    if not payload.get("installed"):
        lines = [
            f"Koven desktop not installed (dir: {payload.get('path')})",
            "  install: koven desktop install",
        ]
    else:
        lines = [
            f"Koven desktop {payload.get('version') or DESKTOP_VERSION_UNKNOWN}",
            f"  path: {payload.get('path')}",
            f"  exe: {payload.get('exe') or DESKTOP_VERSION_UNKNOWN}",
            f"  source: {payload.get('source') or DESKTOP_VERSION_UNKNOWN}",
            f"  installed_at: {payload.get('installed_at') or DESKTOP_VERSION_UNKNOWN}",
        ]
        build_detail = " · ".join(
            part
            for part in (
                str(payload.get("build_time") or ""),
                f"git {str(payload.get('git_sha'))[:8]}" if payload.get("git_sha") else "",
            )
            if part
        )
        if build_detail:
            lines.append(f"  build: {build_detail}")
        if payload.get("download_method"):
            lines.append(f"  method: {_desktop_method_label(str(payload['download_method']))}")
        if payload.get("previous_version"):
            lines.append(f"  previous: {payload['previous_version']}")
        lines.append(f"  shortcut: {payload.get('shortcut') or 'none'}")
    if payload.get("error"):
        lines.append(f"  note: {payload['error']}")
    return "\n".join(lines)


#: Human-readable download method labels (JSON preserves raw code).
_DESKTOP_METHOD_LABELS = {
    "local": "local (--from local artifact)",
    "anonymous": "anonymous (public GitHub Release)",
    "gh": "gh (gh release download)",
    "token": "token (GITHUB_TOKEN / GitHub API)",
}


def _desktop_method_label(method: str) -> str:
    return _DESKTOP_METHOD_LABELS.get(method, method or "unknown")


def _install_or_update_desktop(args: argparse.Namespace, home: Path, *, updating: bool) -> int:
    if sys.platform != "win32":
        raise CliUsageError(
            "Koven desktop shell is currently Windows-only; on Linux/macOS run `koven serve` to open the built-in Web UI"
        )
    root = _desktop_root(home)
    app_dir = _desktop_app_dir(home)
    manifest, manifest_error = _read_desktop_manifest(root)
    # 已安装版本以产物为准：desktop.json 记成「未知」的旧安装也能读出真实版本。
    current_version = _installed_desktop_version(app_dir, manifest) if app_dir.is_dir() else ""
    if manifest_error:
        print(f"警告：{manifest_error}；按版本未知处理", file=sys.stderr)
    if updating and not current_version:
        raise CliUsageError(f"尚未安装桌面壳（{app_dir}），请先运行 koven desktop install")

    # 幂等前置检查：先只问 Release 的目标版本，已同版本就不去下那 150MB。
    # 真机反馈（2026-12-05）：桌面已是 0.2.21，`koven update` 还是重新下载了一遍——
    # 因为版本比较发生在「下载并解包之后」。这里把比较提前到下载之前。
    if (
        updating
        and not bool(getattr(args, "force", False))
        and not str(getattr(args, "from_source", "") or "").strip()
        and not bool(getattr(args, "build", False))
        and _version_is_known(current_version)
    ):
        requested = str(getattr(args, "version", "") or "").strip()
        target_tag = ""
        try:
            target_tag, _asset = _resolve_github_desktop_release(None, requested)
        except (CliUsageError, OSError, RuntimeError, ValueError):
            target_tag = ""
        if target_tag and _versions_equal(current_version, target_tag):
            print(f"✓ Desktop {current_version} up to date, skipped (--force to reinstall)")
            print(f"  path: {app_dir}")
            return 0

    root_existed = root.is_dir()
    root.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=".desktop-staging-", dir=str(root)))
    try:
        payload, version, kind, source_label, method = _prepare_desktop_payload(args, work)
        force = bool(getattr(args, "force", False))
        artifact = _read_desktop_version_file(payload)
        same_version = _versions_equal(current_version, version)
        if same_version and not force:
            skip_payload = {
                "ok": True,
                "skipped": True,
                "reason": "same_version",
                "message": f"already at {version}, skipped (--force to reinstall)",
                "version": version,
                "download_method": method,
                "path": str(app_dir),
                "status": _desktop_status_payload(home),
            }
            if getattr(args, "json", False):
                print(json.dumps(skip_payload, ensure_ascii=False, indent=2))
            else:
                print(skip_payload["message"])
                print(f"  path: {app_dir}")
                print(f"  method: {_desktop_method_label(method)}")
            return 0
        if current_version and not force and method != "local":
            order = _compare_versions(version, current_version)
            if order is not None and order < 0:
                print(
                    f"already installed {current_version}, GitHub Release only has {version} (no downgrade, skipped)"
                )
                print(f"  path: {app_dir}")
                return 0
        if current_version and not force and not _version_is_known(version):
            # 版本不可比时绝不当作「同版本」跳过，也不静默覆盖：让用户显式 --force。
            raise CliUsageError(
                f"新产物缺少版本信息（没有 {DESKTOP_VERSION_FILE_NAME}，来源名里也没有版本），"
                f"无法与已安装的 {current_version} 比较；确认覆盖请加 --force"
            )
        if current_version and not force and not _version_is_known(current_version):
            raise CliUsageError(
                f"当前安装版本未知（desktop.json 与 {DESKTOP_VERSION_FILE_NAME} 都没有版本），"
                f"无法判断是否与 {version} 同版本；确认覆盖请加 --force"
            )
        if not updating and current_version and not force:
            current_label = current_version if _version_is_known(current_version) else "未知版本"
            raise CliUsageError(
                f"已安装 {current_label}，拒绝用 install 覆盖为 {version}；"
                "请用 koven desktop update（或加 --force 强制重装）"
            )

        _swap_desktop_payload(payload, app_dir)
        exe = _find_desktop_exe(app_dir)
        # 快捷方式只服从用户意图：update 默认沿用 manifest 里记录的意图
        # （``--no-shortcut`` 装过一次，后续 update / setup 都不许偷偷补建）；
        # 只有显式传 ``--no-shortcut`` 才把意图改成 false。旧版 manifest 没有该字段，
        # 按历史行为默认「要快捷方式」。
        previous_intent = _desktop_manifest_shortcut(manifest)
        wants_shortcut = not getattr(args, "no_shortcut", False)
        if updating and previous_intent is not None and not getattr(args, "no_shortcut", False):
            wants_shortcut = bool(previous_intent["requested"])
        shortcut_path: str | None = None
        if wants_shortcut:
            if exe is None:  # 理论上安装校验已拦住；这里不猜路径，如实告警
                print("警告：找不到主程序，未创建桌面快捷方式", file=sys.stderr)
            else:
                try:
                    shortcut_path = str(_create_desktop_shortcut(exe))
                except (RuntimeError, OSError) as exc:
                    print(f"警告：桌面快捷方式未创建：{exc}", file=sys.stderr)
        record = {
            "version": version,
            "source": source_label,
            "source_kind": kind,
            "download_method": method,
            "installed_at": datetime.now(timezone.utc).isoformat(),
            "install_dir": str(app_dir),
            "exe": str(exe) if exe else "",
            "previous_version": current_version or None,
            # requested 记用户意图，path 只在真的建成时才有值。
            "shortcut": {"requested": wants_shortcut, "path": shortcut_path},
        }
        # 产物带了构建信息就一起记下来（status / 排查用），没有就不写空字段。
        for key in ("build_time", "git_sha", "git_short"):
            value = artifact.get(key)
            if isinstance(value, str) and value.strip():
                record[key] = value.strip()
        manifest_path = _write_desktop_manifest(root, record)
        if not _version_is_known(version):
            print(
                f"警告：产物没有版本信息（{DESKTOP_VERSION_FILE_NAME} 与来源名都没有版本），"
                f"desktop.json 记为「{DESKTOP_VERSION_UNKNOWN}」；之后 update 需要 --force",
                file=sys.stderr,
            )
    finally:
        shutil.rmtree(work, ignore_errors=True)
        if not root_existed:
            # 首次安装失败时别留下半个 ``desktop/``：只有空目录才删得掉。
            try:
                root.rmdir()
            except OSError:
                pass

    if getattr(args, "json", False):
        print(
            json.dumps(
                {
                    "ok": True,
                    "skipped": False,
                    **record,
                    # 兼容旧消费者：顶层 shortcut 仍是「真实建成路径或 null」。
                    # 意图看 shortcut_requested / manifest 里的 shortcut.requested。
                    "shortcut": shortcut_path,
                    "shortcut_requested": wants_shortcut,
                    "manifest": str(manifest_path),
                    "status": _desktop_status_payload(home),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    verb = "updated" if updating else "installed"
    print(f"✓ Desktop {verb}: {version}")
    print(f"  path: {app_dir}")
    print(f"  exe: {exe}")
    print(f"  source: {source_label}")
    print(f"  method: {method}")
    print(f"  manifest: {manifest_path}")
    if shortcut_path:
        print(f"  shortcut: {shortcut_path}")
    elif wants_shortcut:
        print("  shortcut: not created (see warning above)")
    else:
        print("  shortcut: none (--no-shortcut; run `koven desktop shortcut --create` to add)")
    return 0


def _cmd_desktop_shortcut(
    home: Path, *, create: bool, remove: bool, as_json: bool
) -> int:
    """``koven desktop shortcut``：只动桌面上的 .lnk 与 manifest 里的意图，不换版。"""

    root = _desktop_root(home)
    app_dir = _desktop_app_dir(home)
    manifest, manifest_error = _read_desktop_manifest(root)
    if manifest_error:
        print(f"警告：{manifest_error}；按意图未知处理", file=sys.stderr)
    intent = _desktop_manifest_shortcut(manifest)
    default_lnk = _desktop_shortcut_path()
    # manifest 记的路径优先，再补默认桌面路径：两处都可能是真实的 .lnk。
    candidates: list[Path] = []
    if intent and intent.get("path"):
        candidates.append(Path(str(intent["path"])))
    if not any(str(path) == str(default_lnk) for path in candidates):
        candidates.append(default_lnk)
    existing = [path for path in candidates if path.is_file()]

    if create:
        exe = _find_desktop_exe(app_dir)
        if exe is None:
            raise CliUsageError(
                f"尚未安装桌面壳（{app_dir}），无法创建快捷方式；请先运行 koven desktop install"
            )
        created = _create_desktop_shortcut(exe)
        # 有 manifest 才回写意图；没有就只建文件，不凭空造一份缺版本的 manifest。
        if manifest is not None:
            manifest["shortcut"] = {"requested": True, "path": str(created)}
            _write_desktop_manifest(root, manifest)
        payload = {
            "ok": True,
            "action": "create",
            "shortcut": str(created),
            "shortcut_requested": True,
            "manifest_updated": manifest is not None,
        }
        message = f"已创建桌面快捷方式: {created}"
    elif remove:
        removed: list[str] = []
        for path in existing:
            path.unlink()
            removed.append(str(path))
        if manifest is not None:
            manifest["shortcut"] = {"requested": False, "path": None}
            _write_desktop_manifest(root, manifest)
        payload = {
            "ok": True,
            "action": "remove",
            "removed": removed,
            "shortcut": None,
            "shortcut_requested": False,
            "manifest_updated": manifest is not None,
        }
        message = f"已删除桌面快捷方式: {', '.join(removed)}" if removed else "无桌面快捷方式可删"
    else:
        real = str(existing[0]) if existing else None
        payload = {
            "ok": True,
            "action": "status",
            "shortcut": real,
            "shortcut_requested": (
                bool(intent["requested"]) if intent is not None else None
            ),
        }
        message = f"快捷方式: {real or '无'}"

    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(message)
    return 0


def _cmd_desktop(args: argparse.Namespace) -> int:
    command = args.desktop_command
    home = _home(args)
    if command == "status":
        payload = _desktop_status_payload(home)
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(_format_desktop_status(payload))
        return 0
    if command == "path":
        payload = _desktop_status_payload(home)
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            # 单行纯路径：可直接 $env:KOVEN_DESKTOP = koven desktop path
            print(payload["path"])
        return 0
    if command == "shortcut":
        return _cmd_desktop_shortcut(
            home,
            create=bool(getattr(args, "create", False)),
            remove=bool(getattr(args, "remove", False)),
            as_json=bool(getattr(args, "json", False)),
        )
    return _install_or_update_desktop(args, home, updating=(command == "update"))


# ---------------------------------------------------------------------------
# update（一条命令：CLI 提示 + 桌面壳 + 数据与配置）
# ---------------------------------------------------------------------------


def _managed_uv_tool_root(environ: Optional[Mapping[str, str]] = None) -> Path:
    """自管 uv tool 环境根：``<home>/runtime/uv-tools``（不读用户 %APPDATA%）。"""

    env = os.environ if environ is None else environ
    raw = str(env.get("KOVEN_HOME", "") or "").strip()
    home = Path(raw).expanduser() if raw else default_home()
    return home / "runtime" / "uv-tools"


def _detect_cli_install(
    executable: Optional[str] = None, environ: Optional[dict[str, str]] = None
) -> tuple[str, str]:
    """识别当前解释器里 ``koven`` 的安装方式，返回 ``(kind, 中文说明)``。

    只读解释器路径与环境变量，**不跑子进程、不联网**——``koven update --check``
    必须零副作用。``kind`` 取值：``pipx`` / ``uv`` / ``source`` / ``pip``。
    """

    exe = Path(executable or sys.executable)
    env = os.environ if environ is None else environ
    try:
        resolved = exe.resolve()
    except OSError:  # pragma: no cover - 解释器路径异常时退回未解析版本
        resolved = exe
    lowered = [part.lower() for part in resolved.parts]

    def _under(root_text: str) -> bool:
        text = str(root_text or "").strip()
        if not text:
            return False
        try:
            return resolved.is_relative_to(Path(text).expanduser().resolve())
        except (OSError, ValueError):
            return False

    # pipx：解释器在 ``~/.local/pipx/venvs/<pkg>/Scripts`` 下；PIPX_HOME 可自定义根。
    if ("pipx" in lowered and "venvs" in lowered) or _under(
        str(Path(env.get("PIPX_HOME", "") or "") / "venvs") if env.get("PIPX_HOME") else ""
    ):
        return "pipx", f"pipx（解释器：{resolved}）"
    # uv tool：默认 ``~/.local/share/uv/tools/<pkg>``（Windows 在 %APPDATA%\\uv\\tools）。
    if ("uv" in lowered and "tools" in lowered) or _under(env.get("UV_TOOL_DIR", "")):
        return "uv", f"uv tool（解释器：{resolved}）"
    # 我们自己的 uv tool 环境：``<home>/runtime/uv-tools/<pkg>``（目录名带连字符，
    # 不会被上面的 ``uv`` + ``tools`` 两段特征命中，所以单独认一次）。
    if _under(str(_managed_uv_tool_root(env))):
        return "uv", f"uv tool（解释器：{resolved}）"
    # 源码树里直接跑（仓库 venv / python -m koven.cli）：升级靠 git pull + 重装。
    module_root = Path(__file__).resolve().parent
    if (module_root.parent / "pyproject.toml").is_file() and "site-packages" not in lowered:
        return "source", f"源码/可编辑安装（模块目录：{module_root}）"
    return "pip", f"pip（解释器：{resolved}）"


def _cli_upgrade_hint(kind: str) -> str:
    """按安装方式给出升级命令文本；pipx/uv 同时用于失败后的手动重试提示。"""

    if kind == "pipx":
        return f"pipx upgrade {CLI_DIST_NAME}"
    if kind == "uv":
        return f"uv tool upgrade {CLI_DIST_NAME}"
    if kind == "source":
        return "git pull && python -m pip install -e backend"
    return f"python -m pip install --upgrade {CLI_DIST_NAME}"


#: CLI 自动升级的超时（秒）与最多回显的行数（防止解析依赖时刷屏）。
CLI_UPGRADE_TIMEOUT = 600
CLI_UPGRADE_MAX_LINES = 60


def _cli_upgrade_argv(kind: str) -> Optional[list[str]]:
    """真正执行的升级命令；``source``/``pip`` 返回 None——这两种安装不自动升。"""

    if kind == "pipx":
        return ["pipx", "upgrade", CLI_DIST_NAME]
    if kind == "uv":
        return ["uv", "tool", "upgrade", CLI_DIST_NAME]
    return None


def _installed_cli_version() -> str:
    """读磁盘上 dist-info 的版本（升级后就是新值）；读不到返回空串。"""

    try:
        from importlib.metadata import version

        return version(CLI_DIST_NAME)
    except Exception:  # noqa: BLE001 - 只用于展示，读不到就不显示
        return ""


def _release_tag_via_http(timeout: float = 5.0) -> tuple[str, str]:
    """``--check`` 专用：只用 HTTP 读 latest Release，返回 ``(version, tag)``。

    不调 ``gh``、不起子进程——``update --check`` 的约定是「零副作用」，
    一旦借道 gh 就会在测试/受限环境里被当成违规调用。失败抛 ``CliUsageError``。
    """

    base = f"https://api.github.com/repos/{DESKTOP_REPO_OWNER}/{DESKTOP_REPO_NAME}"
    try:
        release = _github_json(None, f"{base}/releases/latest", timeout=timeout)
    except TypeError:  # 兼容没有 timeout 参数的旧签名
        release = _github_json(None, f"{base}/releases/latest")
    if not isinstance(release, dict):
        raise CliUsageError("GitHub latest release 响应格式异常")
    tag = str(release.get("tag_name") or "").strip()
    if not tag:
        raise CliUsageError("GitHub latest release 没有 tag")
    version = tag.lstrip("v")
    for asset in release.get("assets") or []:
        name = str((asset or {}).get("name") or "")
        parsed = _wheel_version_from_filename(name)
        if parsed:
            version = parsed
            break
    return version, tag


def _latest_cli_wheel_asset() -> tuple[str, dict[str, Any]]:
    """取 latest Release 里的 CLI wheel（``(tag, asset)``）。

    优先级：``gh release view --json``（本机登录，private 仓库可用）→ 匿名 API。
    两条都不通就抛 ``CliUsageError``，调用方退回 `pipx/uv upgrade`。
    """

    base = f"https://api.github.com/repos/{DESKTOP_REPO_OWNER}/{DESKTOP_REPO_NAME}"
    release: Any = None
    if shutil.which("gh"):
        try:
            completed = _run_gh(
                ["release", "view", "--json", "tagName,assets"],
                timeout=30,
                what="gh release view",
            )
        except CliUsageError:
            completed = None  # type: ignore[assignment]
        if completed is not None and completed.returncode == 0 and completed.stdout.strip():
            try:
                release = json.loads(completed.stdout)
            except ValueError:
                release = None
    if not isinstance(release, dict):
        release = _github_json(None, f"{base}/releases/latest")
    if not isinstance(release, dict):
        raise CliUsageError("GitHub latest release 响应格式异常（不是对象）")

    tag = str(release.get("tag_name") or release.get("tagName") or "").strip()
    assets = release.get("assets") or []
    if not isinstance(assets, list):
        raise CliUsageError("Release assets 响应格式异常（不是数组）")
    for asset in assets:
        if isinstance(asset, dict) and str(asset.get("name") or "").endswith(".whl"):
            return tag, asset
    raise CliUsageError(f"Release {tag or '(latest)'} 里没有 .whl 资产")


def _download_latest_cli_wheel(work: Path) -> Optional[Path]:
    """下载 latest Release 的 CLI wheel 到 ``work``；任何一步失败返回 None（不阻断更新）。"""

    try:
        tag, asset = _latest_cli_wheel_asset()
    except CliUsageError:
        return None
    name = str(asset.get("name") or "koven_agent-latest-py3-none-any.whl")
    dest = work / name
    # ① 本机 gh 登录（private 仓库最可靠）
    if shutil.which("gh"):
        try:
            completed = _run_gh(
                ["release", "download", tag, "--pattern", name, "--dir", str(work), "--clobber"],
                timeout=300,
                what=f"gh release download {tag}",
            )
            if completed.returncode == 0 and dest.is_file():
                return dest
        except CliUsageError:
            pass
    # ② 匿名 / GITHUB_TOKEN
    for token in (None, os.environ.get("GITHUB_TOKEN", "").strip() or None):
        try:
            _download_release_asset(token, asset, dest)
        except CliUsageError:
            continue
        if dest.is_file():
            return dest
    return None


def _wheel_version_from_filename(name: str) -> str:
    """从 wheel 文件名取版本（PEP 427：``dist-version(-build)?-py-abi-plat.whl``）。

    取不到返回空串——空串表示「无法比较」，调用方不能据此判断同版本。
    """

    base = Path(str(name or "")).name
    if not base.lower().endswith(".whl"):
        return ""
    parts = base[: -len(".whl")].split("-")
    if len(parts) < 5:
        return ""
    return parts[1].strip()


def _parse_version_tuple(text: object) -> Optional[tuple[int, ...]]:
    """把 ``0.2.10`` / ``v0.2.10`` / ``0.2.10-rc1`` 解析成可比较的整数元组。

    只取开头的数字段；解析不出来返回 ``None``（调用方必须当作「无法比较」，
    既不跳过也不覆盖）。发布版与本地版的比较全走这里，避免 ``0.2.9 < 0.2.10``
    被字符串相等判断成「不同版本」而把用户降级。
    """

    raw = str(text or "").strip().lower()
    if raw.startswith("v"):
        raw = raw[1:]
    if not raw:
        return None
    match = re.match(r"^(\d+(?:\.\d+)*)", raw)
    if match is None:
        return None
    return tuple(int(part) for part in match.group(1).split("."))


def _compare_versions(latest: object, current: object) -> Optional[int]:
    """返回 ``1``（latest 更新）/ ``0``（相同）/ ``-1``（latest 更旧）/ ``None``（无法比较）。"""

    left = _parse_version_tuple(latest)
    right = _parse_version_tuple(current)
    if left is None or right is None:
        return None
    width = max(len(left), len(right))
    left = left + (0,) * (width - len(left))
    right = right + (0,) * (width - len(right))
    if left > right:
        return 1
    if left < right:
        return -1
    return 0


def _desktop_shell_needs_update(installed_version: object) -> bool:
    """Return True if the installed desktop shell is missing, unknown, or older than Plan A minimum."""

    order = _compare_versions(installed_version, MIN_DESKTOP_SHELL_VERSION)
    return order is None or order < 0


def _same_cli_version(left: str, right: str) -> bool:
    """版本比较：忽略大小写与 ``v`` 前缀；任一侧为空/「未知」都不算相同（不硬比）。"""

    def norm(value: object) -> str:
        text = str(value or "").strip().lower()
        return text[1:] if text.startswith("v") else text

    left_norm, right_norm = norm(left), norm(right)
    if not left_norm or not right_norm or DESKTOP_VERSION_UNKNOWN == left_norm:
        return False
    return left_norm == right_norm


def _managed_env_roots(kind: str, environ: Optional[Mapping[str, str]] = None) -> list[Path]:
    """受管工具环境的根目录（uv tool / pipx venvs），用于判断「当前进程是否跑在里面」。

    同时认环境变量覆盖（``UV_TOOL_DIR`` / ``PIPX_HOME``）与平台默认位置；
    ``_detect_cli_install`` 只按路径特征分类，这里进一步确认是不是**被管理的**环境。
    自管 uv 的 ``<home>/runtime/uv-tools`` 也在这里（不是用户级默认位置）。
    """

    env = os.environ if environ is None else environ
    roots: list[Path] = []
    if kind == "uv":
        raw = str(env.get("UV_TOOL_DIR", "") or "").strip()
        if raw:
            roots.append(Path(raw).expanduser())
        roots.append(_managed_uv_tool_root(env))
        appdata = str(env.get("APPDATA", "") or "").strip() or str(Path.home() / "AppData" / "Roaming")
        roots.append(Path(appdata) / "uv" / "tools")
        xdg = str(env.get("XDG_DATA_HOME", "") or "").strip() or str(Path.home() / ".local" / "share")
        roots.append(Path(xdg) / "uv" / "tools")
    elif kind == "pipx":
        raw = str(env.get("PIPX_HOME", "") or "").strip()
        roots.append(Path(raw).expanduser() / "venvs" if raw else Path.home() / ".local" / "pipx" / "venvs")
    return roots


def _in_managed_cli_env(
    kind: str,
    executable: Optional[str] = None,
    environ: Optional[dict[str, str]] = None,
) -> bool:
    """当前解释器是否就在 uv tool / pipx 的受管 venv 里。

    是的话**绝不能**就地 ``--force`` 覆盖：Windows 上正在运行的 ``.exe`` / ``.pyd``
    被占用，安装到一半会得到「ModuleNotFoundError: No module named 'koven'」
    的半残环境（真机踩过）。
    """

    if kind not in ("uv", "pipx"):
        return False
    exe = Path(executable or sys.executable)
    try:
        resolved = exe.resolve()
    except OSError:  # pragma: no cover - 解释器路径异常时退回未解析版本
        resolved = exe
    for root in _managed_env_roots(kind, environ):
        try:
            if resolved.is_relative_to(root.expanduser().resolve()):
                return True
        except (OSError, ValueError):
            continue
    # 兜底：路径里有 ``uv/tools`` 或 ``pipx/venvs`` 目录段（自定义根已被删/不可解析）。
    parts = [part.lower() for part in resolved.parts]
    marker = ("uv", "tools") if kind == "uv" else ("pipx", "venvs")
    return all(token in parts for token in marker)


def _forced_cli_install_argv(kind: str, wheel: Path, tool: str) -> list[str]:
    """按安装方式生成「用本地 wheel 强制安装」的 argv（就地与 helper 共用）。"""

    if kind == "uv":
        return [tool, "tool", "install", "--force", "--from", str(wheel), CLI_DIST_NAME]
    return [tool, "install", "--force", str(wheel)]


def _current_cli_version() -> str:
    """当前 CLI 的「真实版本」：dist-info 元数据与代码里的 ``__version__`` 取大者。

    开发环境（editable/旧 dist-info）里元数据会停在旧值（实测本机是 0.1.0，
    代码已经是 0.2.10）；只用元数据会把它当成「比 Release 旧」，于是把用户降级。
    两侧都能解析时取大者；任一侧解析失败就优先非空的元数据，再退回代码版本。
    """

    installed = _installed_cli_version()
    code = str(__version__ or "")
    order = _compare_versions(installed, code) if installed else None
    if order is None:
        return installed or code
    return installed if order >= 0 else code


def _cli_upgrade_cache_dir(home: Path) -> Path:
    return Path(home) / CLI_UPGRADE_CACHE_REL


def _cli_upgrade_log_path(home: Path) -> Path:
    return Path(home) / CLI_UPGRADE_LOG_REL


def _cli_upgrade_result_path(home: Path) -> Path:
    return Path(home) / CLI_UPGRADE_RESULT_REL


def _cli_upgrade_lock_path(home: Path) -> Path:
    return Path(home) / CLI_UPGRADE_LOCK_REL


#: 旧版本 CLI（<=0.2.13）留下的升级 helper 文件名：cmd + ``tasklist|find`` 轮询，
#: 带可见控制台，升级完成后没人回收。
LEGACY_UPGRADE_HELPERS = ("koven-cli-upgrade.cmd", "koven-cli-upgrade.sh")


def _process_alive(pid: int) -> bool:
    """``pid`` 还活着？只问操作系统，不起子进程、不弹窗。"""

    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.OpenProcess(0x00100000, False, int(pid))  # SYNCHRONIZE
        if not handle:
            return False
        try:
            return kernel32.WaitForSingleObject(handle, 0) == 0x102  # WAIT_TIMEOUT
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _read_upgrade_lock(home: Path) -> Optional[int]:
    """锁里记的是后台升级 worker 的 PID；进程已不在就当残锁清掉。

    只写不读的锁等于没锁。这里给 ``koven update`` 一个「已经在升级中、别排第二个」
    的判断依据，同时顺手清掉崩溃 worker 留下的残锁。
    """

    lock = _cli_upgrade_lock_path(home)
    try:
        raw = lock.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    try:
        pid = int(raw)
    except ValueError:
        pid = 0
    if pid > 0 and _process_alive(pid):
        return pid
    try:
        lock.unlink()
    except OSError:
        pass
    return None


def _kill_windows_processes_matching(commandline_needle: str) -> bool:
    """按命令行片段结束 Windows 进程；返回是否真的执行了收尸。

    只用于收拾旧版本 helper：``cmd.exe /d /c call <…>\\koven-cli-upgrade.cmd``。
    """

    powershell = shutil.which("powershell") or shutil.which("pwsh")
    if powershell is None:
        return False
    script = (
        "Get-CimInstance Win32_Process -Filter \"Name='cmd.exe'\" | "
        f"Where-Object {{ $_.CommandLine -like '*{commandline_needle}*' }} | "
        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
    )
    try:
        subprocess.run(
            [powershell, "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            text=True,
            timeout=30,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return True


def _reap_legacy_upgrade_helper(home: Path) -> None:
    """收拾旧版本 CLI 留下的升级 helper：杀进程 + 删脚本。

    0.2.14 之前 ``koven update`` 用 ``cmd.exe`` + ``tasklist|find`` 轮询父进程，会开一个
    **可见**控制台；升级完成后这些进程没人回收，用户会看到一个关不掉的终端窗口
    （0.2.15 真机事故：20:23 排队的 helper 到 22:30 还挂在 `find.exe` 上）。
    残留文件不存在时只做两次 ``stat``，正常启动零成本。
    """

    work = _cli_upgrade_cache_dir(home)
    present = [work / name for name in LEGACY_UPGRADE_HELPERS if (work / name).exists()]
    if not present:
        return
    if os.name == "nt" and any(path.suffix.lower() == ".cmd" for path in present):
        _kill_windows_processes_matching("koven-cli-upgrade.cmd")
    for path in present:
        try:
            path.unlink()
        except OSError:
            pass



def _resolve_cli_tool(name: str, home: Path) -> Optional[str]:
    """升级工具可执行文件：``<home>/runtime/uv/uv.exe`` 优先，其次才退 PATH。

    自管 uv 是唯一保证「安装器装完就能升级」的那份；用户级 `~/.local/bin/uv`
    可能根本不存在（干净机器），所以不能只靠 PATH。
    """

    if name == "uv":
        local = uv_exe(home)
        if local is not None:
            return str(local)
    return shutil.which(name)


#: uv 官方独立包（与 apps/bootstrap-installer/koven_release.py、scripts/install.* 一致）。
UV_STANDALONE_WIN_URL = (
    "https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip"
)


def _uv_standalone_url() -> str:
    """当前平台的 uv 官方独立包地址（Windows zip / 其它 tar.gz）。"""

    if os.name == "nt":
        return UV_STANDALONE_WIN_URL
    machine = platform.machine().lower()
    arch = "aarch64" if machine in ("arm64", "aarch64") else "x86_64"
    if sys.platform == "darwin":
        return (
            "https://github.com/astral-sh/uv/releases/latest/download/"
            f"uv-{arch}-apple-darwin.tar.gz"
        )
    return (
        "https://github.com/astral-sh/uv/releases/latest/download/"
        f"uv-{arch}-unknown-linux-gnu.tar.gz"
    )


def _uv_binary_in(root: Path) -> Optional[Path]:
    """在解压目录里找 uv 可执行文件（zip 根布局 / tar.gz 的 bin 布局都认）。"""

    names = ("uv.exe", "uv") if os.name == "nt" else ("uv",)
    for name in names:
        direct = root / name
        if direct.is_file():
            return direct
        for candidate in sorted(root.rglob(name)):
            if candidate.is_file():
                return candidate
    return None


def _probe_uv(exe: Path) -> str:
    """跑一次 ``uv --version``：返回真实版本行，跑不起来返回空串。"""

    try:
        completed = subprocess.run(
            [str(exe), "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            env=child_env(),
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if completed.returncode != 0:
        return ""
    return (completed.stdout or "").strip()


def _install_managed_uv(home: Path) -> str:
    """把 uv 收进 ``<home>/runtime/uv``，返回可执行文件路径（失败返回空串）。

    迁移顺序（**绝不破坏现有安装**，也不写用户目录）：
    1. ``<home>/runtime/uv`` 已有 → 直接用；
    2. 用户机器上已有 uv（PATH / ``~/.local/bin``）→ 复制一份进 home（单文件二进制）；
    3. 都没有 → 下载官方独立包解压到 home。
    每一步都先落到暂存文件、``uv --version`` 验过才 ``os.replace`` 到正式位置。
    """

    existing = uv_exe(home)
    if existing is not None and _probe_uv(existing):
        return str(existing)

    target_dir = managed_uv_paths(home)["uv"]
    target = target_dir / ("uv.exe" if os.name == "nt" else "uv")

    def _adopt(source: Path) -> str:
        """把 source 复制/移动到 target（先写 .staging，验过再换）。"""

        try:
            target_dir.mkdir(parents=True, exist_ok=True)
            staging = target.with_name(target.name + ".staging")
            shutil.copy2(source, staging)
            if not _probe_uv(staging):
                staging.unlink(missing_ok=True)
                return ""
            os.replace(staging, target)
        except OSError:
            return ""
        return str(target) if _probe_uv(target) else ""

    # 2) 搬本机已有的 uv（不联网、最快）。
    candidates: list[Path] = []
    found = shutil.which("uv")
    if found:
        candidates.append(Path(found))
    candidates.append(Path.home() / ".local" / "bin" / ("uv.exe" if os.name == "nt" else "uv"))
    cargo_home = os.environ.get("CARGO_HOME", "").strip()
    if cargo_home:
        candidates.append(Path(cargo_home) / "bin" / ("uv.exe" if os.name == "nt" else "uv"))
    for candidate in candidates:
        try:
            if candidate.is_file():
                adopted = _adopt(candidate)
                if adopted:
                    print(f"  uv：已从 {candidate} 收进 {adopted}")
                    return adopted
        except OSError:  # pragma: no cover - 权限异常继续尝试下一个
            continue

    # 3) 下载官方独立包（与安装器同一个 URL）。
    url = _uv_standalone_url()
    cache_dir = home / "cache"
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        work = Path(tempfile.mkdtemp(prefix=".uv-staging-", dir=str(cache_dir)))
    except OSError as exc:
        print(f"  uv：创建暂存目录失败（{exc}）", file=sys.stderr)
        return ""
    try:
        archive = work / Path(url).name
        print(f"  uv：下载 {url}", flush=True)
        try:
            with _node_urlopen(url, DESKTOP_GH_TIMEOUT) as response, open(archive, "wb") as sink:
                shutil.copyfileobj(response, sink, 1024 * 1024)
        except (CliUsageError, OSError) as exc:
            print(f"  uv：下载失败（{exc}）", file=sys.stderr)
            return ""
        try:
            if archive.suffix == ".zip":
                _extract_zip_safely(archive, work / "unpacked")
            else:
                _extract_tarball_safely(archive, work / "unpacked")
        except (CliUsageError, OSError, zipfile.BadZipFile, tarfile.TarError) as exc:
            print(f"  uv：解压失败（{exc}）", file=sys.stderr)
            return ""
        binary = _uv_binary_in(work / "unpacked")
        if binary is None:
            print(f"  uv：解压后找不到 uv 可执行文件（{work / 'unpacked'}）", file=sys.stderr)
            return ""
        adopted = _adopt(binary)
        if adopted:
            print(f"  uv：已安装到 {adopted}")
        return adopted
    finally:
        shutil.rmtree(work, ignore_errors=True)


_STANDALONE_WORKER_SOURCE = r'''import argparse
import csv
import json
import os
import shutil
import subprocess
import time
from pathlib import Path


def _wait_parent(pid: int, timeout_s: int) -> bool:
    if pid <= 0:
        return True
    if os.name == "nt":
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x00100000, False, int(pid))
        if not handle:
            return True
        try:
            return kernel32.WaitForSingleObject(handle, int(timeout_s) * 1000) == 0
        finally:
            kernel32.CloseHandle(handle)
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            os.kill(pid, 0)
        except OSError:
            return True
        time.sleep(0.5)
    return False


def _desktop_running() -> bool:
    if os.name != "nt":
        return False
    root = os.environ.get("SystemRoot") or r"C:\Windows"
    tl = shutil.which("tasklist") or str(Path(root) / "System32" / "tasklist.exe")
    try:
        proc = subprocess.run(
            [tl, "/FI", "IMAGENAME eq Koven.exe", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return False
    own_pid = os.getpid()
    for row in csv.reader((proc.stdout or "").splitlines()):
        if len(row) < 2:
            continue
        if row[0].strip().lower() != "koven.exe":
            continue
        try:
            pid = int(row[1].strip())
        except ValueError:
            return True
        if pid != own_pid:
            return True
    return False


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--parent-pid", type=int, default=0)
    parser.add_argument("--wait-seconds", type=int, default=45)
    parser.add_argument("--desktop-wait", type=int, default=180)
    parser.add_argument("--log", required=True)
    parser.add_argument("--result", required=True)
    parser.add_argument("--lock", required=True)
    parser.add_argument("cmd", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    cmd = list(args.cmd)
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]

    log_path = Path(args.log)
    result_path = Path(args.result)
    lock_path = Path(args.lock)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    result_path.parent.mkdir(parents=True, exist_ok=True)

    def note(msg: str) -> None:
        line = f"[koven] {time.strftime('%H:%M:%S')} {msg}"
        try:
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except OSError:
            pass

    def unlink_lock() -> None:
        try:
            lock_path.unlink()
        except OSError:
            pass

    note(f"worker started (waiting for pid {args.parent_pid})")
    if not _wait_parent(args.parent_pid, args.wait_seconds):
        note("parent process still running; abort")
        result_path.write_text(
            json.dumps({"ok": False, "reason": "parent process still running", "log": str(log_path)}, ensure_ascii=False),
            encoding="utf-8",
        )
        unlink_lock()
        return 1

    # Give the parent uv shim launcher a moment to release Scripts/koven.exe on Windows.
    time.sleep(0.5)

    waited = 0
    while _desktop_running() and waited < args.desktop_wait:
        if waited == 0:
            note("desktop is running; waiting for it to exit before touching the venv")
        time.sleep(5)
        waited += 5
    if _desktop_running():
        note(f"desktop still running after {waited}s; abort without touching the venv")
        result_path.write_text(
            json.dumps(
                {"ok": False, "reason": "Koven desktop is running; close Koven and retry koven update", "log": str(log_path)},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        unlink_lock()
        return 1

    if not cmd:
        note("missing install command; abort")
        unlink_lock()
        return 1

    note("running: " + " ".join(cmd))
    try:
        with log_path.open("a", encoding="utf-8") as fh:
            completed = subprocess.run(
                cmd,
                stdout=fh,
                stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        code = int(completed.returncode)
    except OSError as exc:
        note(f"failed to start installer: {exc}")
        code = 1
    note(f"install exit={code}")
    result_path.write_text(
        json.dumps(
            {
                "ok": code == 0,
                "reason": ""
                if code == 0
                else (
                    f"uv exit {code} (venv locked; close Koven desktop and retry)" if code == 2 else f"uv exit {code}"
                ),
                "log": str(log_path),
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    unlink_lock()
    return code


if __name__ == "__main__":
    raise SystemExit(main())
'''


def _resolve_upgrade_worker_python(home: Path) -> str:
    """Resolve a Python interpreter outside `<home>/runtime/uv-tools` so Windows never locks Scripts/python.exe."""

    tools_root = (Path(home).expanduser() / "runtime" / "uv-tools").resolve()

    def _outside_tools(candidate_text: str) -> bool:
        if not candidate_text:
            return False
        cand = Path(candidate_text)
        if not cand.is_file():
            return False
        try:
            resolved = cand.resolve()
        except OSError:
            resolved = cand
        return not resolved.is_relative_to(tools_root)

    base = str(getattr(sys, "_base_executable", "") or "")
    if _outside_tools(base):
        return base

    python_root = managed_uv_paths(home).get("python")
    if python_root and Path(python_root).is_dir():
        patterns = ["python.exe"] if os.name == "nt" else ["bin/python3*"]
        for pattern in patterns:
            for match in sorted(Path(python_root).rglob(pattern)):
                if match.is_file() and _outside_tools(str(match)):
                    return str(match)

    return sys.executable


def _write_standalone_upgrade_worker(work: Path) -> Path:
    work.mkdir(parents=True, exist_ok=True)
    target = work / "worker.py"
    target.write_text(_STANDALONE_WORKER_SOURCE, encoding="utf-8")
    return target


def _queue_cli_upgrade_after_exit(
    kind: str,
    wheel: Path,
    home: Path,
    *,
    parent_pid: Optional[int] = None,
) -> tuple[bool, str]:
    """把强制安装排到「父进程退出后」由分离进程执行，返回 ``(是否已排队, 失败原因)``。

    为什么不在当前进程里装：在 Windows 上覆盖正在运行的 uv tool / pipx 环境会命中
    文件占用（退出码 2），并且会把已装好的环境写成半残（``ModuleNotFoundError``）。
    wheel 与独立 worker 脚本都放在 ``<home>/cache/cli-upgrade``，且使用不处于
    ``runtime/uv-tools`` 内的基础解释器启动，避免 worker 自身锁住 ``Scripts/python.exe``。
    """

    home = Path(home).expanduser()
    work = _cli_upgrade_cache_dir(home)
    log = _cli_upgrade_log_path(home)
    result = _cli_upgrade_result_path(home)
    try:
        work.mkdir(parents=True, exist_ok=True)
        log.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return False, f"创建升级目录失败：{exc}"

    # 已经排过一个还活着的 worker：再排第二个就是自己踩自己（两个 uv 同时改同一个 venv）。
    pending = _read_upgrade_lock(home)
    if pending is not None:
        print(f"  = upgrade already in progress (pid {pending})")
        print(f"  log: {log}")
        return True, ""

    tool_name = "uv" if kind == "uv" else "pipx"
    tool = _resolve_cli_tool(tool_name, home)
    if tool is None:
        return False, f"PATH 里找不到 {tool_name}，无法排队升级"
    pid = int(parent_pid if parent_pid is not None else os.getpid())
    argv = _forced_cli_install_argv(kind, Path(wheel), tool)
    lock = _cli_upgrade_lock_path(home)

    # 旧版本留下的 .cmd helper：cmd.exe + tasklist|find 轮询、带可见控制台，而且升级
    # 完成后没人回收（0.2.15 真机：窗口关不掉）。先杀进程再删文件，不再生成。
    _reap_legacy_upgrade_helper(home)

    env = dict(os.environ)
    if kind == "uv":
        env.update(managed_uv_env(home))
    worker_python = _resolve_upgrade_worker_python(home)
    worker_script = _write_standalone_upgrade_worker(work)
    worker_argv = [
        worker_python,
        str(worker_script),
        "--parent-pid",
        str(pid),
        "--wait-seconds",
        "45",
        "--desktop-wait",
        str(_UPGRADE_DESKTOP_WAIT_SECONDS),
        "--log",
        str(log),
        "--result",
        str(result),
        "--lock",
        str(lock),
        "--",
        *argv,
    ]
    if os.name == "nt":
        flags = (
            getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        )
        popen_kwargs: dict[str, object] = {"creationflags": flags}
    else:
        popen_kwargs = {"start_new_session": True}
    try:
        worker = subprocess.Popen(
            worker_argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
            close_fds=True,
            cwd=str(home),
            **popen_kwargs,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"启动后台升级失败：{type(exc).__name__}: {exc}"

    # 锁里写 **worker** 的 PID（不是自己的）：本进程马上要退出，写自己等于写个死 PID，
    # 下次 update 就分不清「还在装」和「上次崩了」。
    try:
        lock.write_text(str(int(getattr(worker, "pid", 0) or 0)), encoding="utf-8")
    except OSError:
        pass

    print("  CLI 升级已安排：本进程退出后自动完成")
    print(f"  日志: {log}")
    return True, ""



#: worker 等桌面退出的上限（秒）：等不到就不动 venv，写结果让用户重跑。
_UPGRADE_DESKTOP_WAIT_SECONDS = 180

#: 隐藏子命令名：只由 ``koven update`` 自己拉起，不写进帮助。
_UPGRADE_WORKER_COMMAND = "_upgrade-worker"


def _wait_for_process_exit(pid: int, timeout_seconds: int) -> bool:
    """等 ``pid`` 退出；超时返回 ``False``。不启动任何子进程（无窗口）。"""

    if pid <= 0:
        return True
    if os.name == "nt":
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.OpenProcess(0x00100000, False, int(pid))  # SYNCHRONIZE
        if not handle:
            return True  # 进程已不存在
        try:
            return kernel32.WaitForSingleObject(handle, int(timeout_seconds) * 1000) == 0
        finally:
            kernel32.CloseHandle(handle)
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        try:
            os.kill(pid, 0)
        except OSError:
            return True
        time.sleep(0.5)
    return False


def _run_upgrade_worker(args: argparse.Namespace) -> int:
    """后台升级 worker：等父进程退出 → 强制安装 wheel → 写结果文件。

    由 ``koven update`` 以分离进程拉起（``DETACHED_PROCESS``），自身没有控制台，
    也不经过 ``cmd.exe`` 批处理，所以不会弹窗；日志与结果都落盘。
    """

    home = _home(args)
    kind = str(args.kind)
    wheel = Path(args.wheel).expanduser()
    log = _cli_upgrade_log_path(home)
    result = _cli_upgrade_result_path(home)
    lock = _cli_upgrade_lock_path(home)
    log.parent.mkdir(parents=True, exist_ok=True)
    result.parent.mkdir(parents=True, exist_ok=True)

    def note(message: str) -> None:
        line = f"[koven] {time.strftime('%H:%M:%S')} {message}"
        try:
            with log.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        except OSError:
            pass

    note(f"worker started (waiting for pid {args.parent_pid}, wheel={wheel.name})")
    if not _wait_for_process_exit(int(args.parent_pid or 0), int(args.wait_seconds)):
        note("parent process still running; abort")
        result.write_text(
            json.dumps({"ok": False, "reason": "parent process still running", "log": str(log)}, ensure_ascii=False),
            encoding="utf-8",
        )
        return 1

    tool = _resolve_cli_tool("uv" if kind == "uv" else "pipx", home)
    if tool is None:
        note("uv/pipx not found; cannot install")
        result.write_text(
            json.dumps({"ok": False, "reason": "uv/pipx not found", "log": str(log)}, ensure_ascii=False),
            encoding="utf-8",
        )
        return 1
    argv = _forced_cli_install_argv(kind, wheel, tool)
    env = dict(os.environ)
    if kind == "uv":
        env.update(managed_uv_env(home))
    # 桌面壳在跑就**绝不能动这个 venv**：uv 删不掉 Scripts，装到一半 koven.exe 变残废。
    # 调度时已经拦过一次（_run_cli_upgrade_flow），但 worker 是父进程退出后才执行的——
    # 用户完全可能在这几十秒里重新打开桌面，所以这里再等一次。
    waited = 0
    while _desktop_app_running() and waited < _UPGRADE_DESKTOP_WAIT_SECONDS:
        if waited == 0:
            note("desktop is running; waiting for it to exit before touching the venv")
        time.sleep(5)
        waited += 5
    if _desktop_app_running():
        note(f"desktop still running after {waited}s; abort without touching the venv")
        result.write_text(
            json.dumps(
                {
                    "ok": False,
                    "reason": "Koven 桌面正在运行；先退出桌面再重跑 koven update",
                    "log": str(log),
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        try:
            lock.unlink()
        except OSError:
            pass
        return 1

    note("running: " + " ".join(argv))
    try:
        with log.open("a", encoding="utf-8") as handle:
            completed = subprocess.run(
                argv,
                stdout=handle,
                stderr=subprocess.STDOUT,
                env=env,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        code = int(completed.returncode)
    except OSError as exc:
        note(f"failed to start installer: {exc}")
        code = 1
    note(f"install exit={code}")
    result.write_text(
        json.dumps(
            {
                "ok": code == 0,
                "reason": (
                    ""
                    if code == 0
                    else (
                        f"uv exit {code}（环境被占用：先退出 Koven 桌面再更新）"
                        if code == 2
                        else f"uv exit {code}"
                    )
                ),
                "log": str(log),
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    try:
        lock.unlink()
    except OSError:
        pass
    return code


def _desktop_app_running() -> bool:
    """桌面壳或另一实例 koven.exe 是否在运行。

    桌面壳拉起的引擎与 CLI 共用**同一个** venv；`uv tool install --force` 要删这个
    venv 的 ``Scripts``，任意 ``Koven.exe`` 或其他 ``koven.exe``（如 ``koven serve``）
    进程在跑就报 ``os error 5 拒绝访问``（真机事故：升级失败后 ``koven.exe`` 变成
    ``ModuleNotFoundError: No module named 'koven'``，桌面就再也连不上本地服务）。
    """

    if os.name != "nt":
        return False
    system_root = os.environ.get("SystemRoot") or r"C:\Windows"
    tasklist = shutil.which("tasklist") or str(Path(system_root) / "System32" / "tasklist.exe")
    try:
        proc = subprocess.run(
            [tasklist, "/FI", "IMAGENAME eq Koven.exe", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return False
    own_pid = os.getpid()
    parent_pid = os.getppid()
    for row in csv.reader((proc.stdout or "").splitlines()):
        if len(row) < 2:
            continue
        raw_name = row[0].strip()
        if raw_name.lower() != "koven.exe":
            continue
        try:
            pid = int(row[1].strip())
        except ValueError:
            if raw_name == "Koven.exe":
                return True
            continue
        if raw_name == "Koven.exe":
            if pid != own_pid:
                return True
        elif pid not in {own_pid, parent_pid}:
            return True
    return False


#: Windows 上文件被占用时 pip/uv 的典型输出（用户正开着 koven 或桌面壳）。
_WINDOWS_LOCK_PATTERN = re.compile(
    r"WinError 32|另一个程序正在使用此文件|being used by another process|"
    r"拒绝访问|Access is denied|Permission denied",
    re.IGNORECASE,
)


def _run_cli_upgrade_flow(
    kind: str, home: Path, *, wheel_path: Optional[Path] = None
) -> tuple[str, str]:
    """CLI 自升级主流程，返回 ``(status, 失败原因)``。

    ``status`` 取值：``done``（就地升级成功）/ ``up-to-date``（同版本跳过）/
    ``queued``（受管环境：已排到父进程退出后安装）/ ``failed``。
    绝不抛异常——``update`` 要继续跑桌面壳并汇总。
    """

    # 桌面壳在跑时不能动这个 venv：uv 删不掉 Scripts，装到一半会让 koven.exe 变残废。
    if _desktop_app_running():
        return (
            "failed",
            "Koven 桌面正在运行（它用同一个 venv 启动引擎）；先退出 Koven 再更新 CLI",
        )

    argv = _cli_upgrade_argv(kind)
    if argv is None:
        return "done", ""
    if kind not in ("uv", "pipx"):  # pragma: no cover - _cli_upgrade_argv 已限定
        return "done", ""

    # 老版本把 uv 本体和 tool venv 装在用户级（~/.local/bin、%APPDATA%\uv\tools）：
    # 先收进 <home>，再按新的 UV_TOOL_DIR 重装。失败只降级，本次仍按现有 uv 升级，
    # 绝不破坏已经能用的安装。
    if kind == "uv" and uv_exe(home) is None:
        print("  uv: <home> 里还没有自管 uv，开始迁移（失败不破坏现有安装）")
        managed = _install_managed_uv(home)
        if managed:
            print(f"  uv: 已就位 {managed}")
        else:
            print("  uv: 迁移失败，本次仍用现有 uv 升级；可重跑安装器补齐")

    # wheel 落到持久目录：受管环境下 helper 要在本进程退出后才读它，临时目录会被回收。
    work = _cli_upgrade_cache_dir(home)
    wheel: Optional[Path] = None
    try:
        work.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        print(f"  警告: 升级缓存目录不可用（{exc}），本次不下载最新 wheel")
    else:
        if wheel_path is not None:
            wheel = Path(wheel_path).expanduser()
            if wheel.suffix.lower() != ".whl" or not wheel.is_file():
                return "failed", f"--cli-from needs an existing .whl: {wheel_path}"
        else:
            wheel = _download_latest_cli_wheel(work)

    if wheel is None:
        # 取不到 Release：保持旧的 ``pipx/uv upgrade`` 行为（仍可能只是没有新版本）。
        print("  提示: 取不到 Release 最新 wheel，回退为普通升级")
    elif wheel_path is not None:
        # 显式指定本地 wheel = 明确的安装意图：不做 Release 版本比较，也不因同版本跳过。
        print(f"  source: {wheel.name} (local wheel)")
        if _in_managed_cli_env(kind):
            ok, reason = _queue_cli_upgrade_after_exit(kind, wheel, home)
            return ("queued", "") if ok else ("failed", reason)
        argv = _forced_cli_install_argv(kind, wheel, argv[0])
    else:
        print(f"  source: {wheel.name} (latest release)")
        latest = _wheel_version_from_filename(wheel.name)
        current = _current_cli_version()
        if _same_cli_version(current, latest):
            # 同版本绝不 --force：重装正在使用的环境没有任何收益，只会命中文件占用。
            print(f"  = up to date: {current}")
            return "up-to-date", ""
        order = _compare_versions(latest, current)
        if order is not None and order < 0:
            # 本地版本比 Release 新（例如刚打了未发布的包）：降级是纯粹的破坏。
            print(f"  = up to date: {current} > release {latest}; not downgrading")
            return "up-to-date", ""
        if _in_managed_cli_env(kind):
            ok, reason = _queue_cli_upgrade_after_exit(kind, wheel, home)
            return ("queued", "") if ok else ("failed", reason)
        # 外部环境（非受管 venv）：保持原有就地升级。
        argv = _forced_cli_install_argv(kind, wheel, argv[0])

    exe = _resolve_cli_tool(argv[0], home)
    if exe is None:
        return "failed", f"cannot find {argv[0]} on PATH"
    ok, reason = _spawn_cli_upgrade(exe, argv, home)
    return ("done", "") if ok else ("failed", reason)


def _run_cli_upgrade(kind: str, home: Optional[Path] = None) -> tuple[bool, str]:
    """兼容入口：``(是否算成功, 失败原因)``；``queued``/``up-to-date`` 也算成功。"""

    status, reason = _run_cli_upgrade_flow(kind, Path(home).expanduser() if home else default_home())
    return status != "failed", reason


def _spawn_cli_upgrade(exe: str, argv: Sequence[str], home: Optional[Path] = None) -> tuple[bool, str]:
    """真正跑升级子进程（流式回显 + 超时 + Windows 占用提示）。

    ``home`` 给了就带上自管 uv 的四个目录变量：升级不能写回用户级 ``%APPDATA%\\uv``。
    """
    # 子进程统一按 UTF-8 输出，避免中文 Windows 上 cp936 与 utf-8 混用导致乱码。
    env = dict(os.environ)
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    if home is not None:
        env.update(managed_uv_env(home))

    print(f"  run: {' '.join([exe, *list(argv)[1:]])}")
    sys.stdout.flush()
    try:
        process = subprocess.Popen(
            [exe, *argv[1:]],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            env=env,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"启动失败：{type(exc).__name__}: {exc}"

    tail: list[str] = []

    def _pump() -> None:
        stream = process.stdout
        if stream is None:  # pragma: no cover - PIPE 模式下不会发生
            return
        for raw in stream:
            line = raw.rstrip()
            if not line:
                continue
            tail.append(line)
            if len(tail) <= CLI_UPGRADE_MAX_LINES:
                print(f"  | {line}")
        sys.stdout.flush()

    pump = threading.Thread(target=_pump, name="koven-cli-upgrade", daemon=True)
    pump.start()
    try:
        code = process.wait(timeout=CLI_UPGRADE_TIMEOUT)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
        pump.join(timeout=5)
        return False, f"超时（>{CLI_UPGRADE_TIMEOUT}s），已终止升级进程"
    except BaseException:
        # Ctrl+C 等：先收掉子进程再按原样抛出，别留下孤儿 pip/pipx。
        try:
            process.kill()
        except OSError:  # pragma: no cover - 子进程已退出
            pass
        raise
    pump.join(timeout=5)
    if code != 0:
        detail = f"exit {code}"
        output = "\n".join(tail[-5:])
        if _WINDOWS_LOCK_PATTERN.search(output):
            detail += " (files locked; quit koven / desktop app and retry)"
        elif os.name == "nt":
            detail += " (if files are locked, quit the running koven / desktop app)"
        return False, detail
    return True, ""


def _cli_upgrade_result_lines(before_version: str) -> list[str]:
    """升级命令成功后的说明：当前进程仍跑旧代码，新版本重启后生效。"""

    after = _installed_cli_version()
    if after and after != before_version:
        return [
            f"  已升级: {before_version} → {after}",
            f"  说明: 当前进程仍运行 {before_version}，后续段用当前进程继续；重启后生效。",
        ]
    if after == before_version:
        return [f"  已是 {before_version}（没有可升级的新版本）"]
    return [f"  升级命令已执行；当前进程继续用 {before_version}，重启后生效。"]


def _format_desktop_check_section(home: Path) -> list[str]:
    """``--check`` 的桌面壳段：只读状态 + 下一步命令，不发起更新/下载。"""

    payload = _desktop_status_payload(home)
    if payload.get("installed"):
        return [
            "桌面壳",
            f"  已安装版本: {payload.get('version') or '未知'}",
            f"  路径: {payload.get('path')}",
            "  更新: koven update（或 koven desktop update --from <zip|win-unpacked 目录>）",
        ]
    return [
        "桌面壳",
        f"  未安装（{payload.get('path')}）",
        "  安装: koven desktop install --from <zip|win-unpacked 目录>",
    ]


#: `koven update` 无参数时的本地更新源目录（相对数据根）；可用 ``KOVEN_UPDATE_DIR`` 覆盖。
LOCAL_UPDATE_DIR_REL = "updates"


def _local_update_dir(home: Path) -> Path:
    raw = str(os.environ.get("KOVEN_UPDATE_DIR", "") or "").strip()
    return Path(raw).expanduser() if raw else Path(home) / LOCAL_UPDATE_DIR_REL


def _latest_local_update_artifacts(home: Path) -> tuple[Optional[Path], Optional[Path], str]:
    """在本地更新目录里挑最新的一对产物，返回 ``(wheel, desktop_zip, 说明)``。

    目录约定（也接受子目录）：

        <home>/updates/
          koven_agent-0.2.12-py3-none-any.whl
          koven-desktop-0.2.12-win-x64-unpacked.zip

    择新规则：分别取 wheel 与桌面 zip 里版本号最高的那个；版本号解析不出来的
    产物忽略（宁可报「没有可用产物」，也不装一个版本不明的包）。
    """

    root = _local_update_dir(home)
    if not root.is_dir():
        return None, None, f"未找到本地更新目录 {root}"
    wheel: Optional[tuple[tuple[int, ...], Path]] = None
    desktop: Optional[tuple[tuple[int, ...], Path]] = None
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        name = path.name
        if name.endswith(".whl") and name.startswith(_WHEEL_DIST_PREFIXES):
            version = _parse_version_tuple(_wheel_version_from_filename(name))
            if version is not None and (wheel is None or version > wheel[0]):
                wheel = (version, path)
        elif name.endswith(".zip") and name.startswith("koven-desktop-"):
            match = re.match(r"^koven-desktop-(\d+(?:\.\d+)*)", name)
            version = tuple(int(part) for part in match.group(1).split(".")) if match else None
            if version is not None and (desktop is None or version > desktop[0]):
                desktop = (version, path)
    if wheel is None and desktop is None:
        return None, None, f"{root} 里没有可用的 wheel / 桌面 zip"
    desc = "、".join(
        part
        for part in (
            f"CLI {'.'.join(map(str, wheel[0]))}" if wheel else "",
            f"桌面 {'.'.join(map(str, desktop[0]))}" if desktop else "",
        )
        if part
    )
    return (wheel[1] if wheel else None), (desktop[1] if desktop else None), f"{desc}（来自 {root}）"


def _build_release_from_source(repo: Path, home: Path) -> tuple[Optional[Path], Optional[Path], str]:
    """在源码目录里打一次包，返回 ``(wheel, zip, 说明)``；失败返回空并给原因。

    依赖 ``scripts/build_installer.py``（uv + electron-builder）。用户机器上要求
    该目录已装好前端依赖——脚本自己会跑 ``npm ci``（可用 ``--skip-node-install`` 跳过）。
    """

    script = repo / "scripts" / "build_installer.py"
    if not script.is_file():
        return None, None, f"{repo} 里没有 scripts/build_installer.py，不是 Koven 源码目录"
    print(f"  构建: {script}（源码 {repo}）")
    sys.stdout.flush()
    try:
        completed = subprocess.run(
            [sys.executable, str(script)],
            cwd=str(repo),
            capture_output=False,
            text=True,
        )
    except OSError as exc:
        return None, None, f"启动构建失败: {exc}"
    if completed.returncode != 0:
        return None, None, f"构建失败（exit {completed.returncode}）"
    return _local_update_artifacts_in(repo / ".tmp" / "release", home, label=str(repo / ".tmp" / "release"))


def _local_update_artifacts_in(
    root: Path, home: Path, *, label: str = ""
) -> tuple[Optional[Path], Optional[Path], str]:
    """在指定目录（构建产物目录）里挑最新 wheel / 桌面 zip。"""

    if not root.is_dir():
        return None, None, f"{root} 不存在"
    wheel: Optional[tuple[tuple[int, ...], Path]] = None
    desktop: Optional[tuple[tuple[int, ...], Path]] = None
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        name = path.name
        if name.endswith(".whl") and name.startswith(_WHEEL_DIST_PREFIXES):
            version = _parse_version_tuple(_wheel_version_from_filename(name))
            if version is not None and (wheel is None or version > wheel[0]):
                wheel = (version, path)
        elif name.endswith(".zip") and name.startswith("koven-desktop-"):
            match = re.match(r"^koven-desktop-(\d+(?:\.\d+)*)", name)
            version = tuple(int(part) for part in match.group(1).split(".")) if match else None
            if version is not None and (desktop is None or version > desktop[0]):
                desktop = (version, path)
    if wheel is None and desktop is None:
        return None, None, f"{root} 里没有构建产物"
    desc = "、".join(
        part
        for part in (
            f"CLI {'.'.join(map(str, wheel[0]))}" if wheel else "",
            f"桌面 {'.'.join(map(str, desktop[0]))}" if desktop else "",
        )
        if part
    )
    return (wheel[1] if wheel else None), (desktop[1] if desktop else None), f"{desc}（{label or root}）"


def _format_data_update_section(home: Path) -> list[str]:
    """第 3 段：数据根与备份位置——更新前后都能照着找回现场。"""

    config = home / CONFIG_YAML_NAME
    return [
        "数据与配置",
        f"  数据根: {home}",
        f"  配置文件: {config}",
        f"  配置备份: {config}.bak（koven config set 覆盖前自动生成）",
        f"  旧密钥备份: {home / 'config' / 'secrets.dpapi.bak'}（DPAPI 迁移成功后留下）",
        "  更新不改动数据根；回滚配置时把 .bak 复制回 config.yaml 即可。",
    ]


def _report_upgrade_outcome(home: Path) -> None:
    """启动时收拾旧 helper + 汇报上一次排队升级的结果（读一次就删，避免每次刷屏）。

    排队 upgrade 的失败以前只在 ``logs/cli-upgrade.log`` 里，用户根本不会去看；
    现在结果落在 ``upgrade-result.json``，任何 ``koven`` 命令启动都会提示一句。

    顺手调用 :func:`_reap_legacy_upgrade_helper`：旧版本 helper 卡住时留下的可见终端
    窗口，只有在用户下次跑 ``koven`` 时才有人收拾。
    """

    _reap_legacy_upgrade_helper(home)

    result_path = _cli_upgrade_result_path(home)
    try:
        raw = result_path.read_text(encoding="utf-8").strip()
    except OSError:
        return
    try:
        payload = json.loads(raw)
    except ValueError:
        payload = {}
    try:
        result_path.unlink()
    except OSError:
        pass
    ok = bool(payload.get("ok"))
    log = str(payload.get("log") or _cli_upgrade_log_path(home))
    if ok:
        print(f"CLI 已升级到 {__version__}（来自上次 koven update）")
    else:
        reason = str(payload.get("reason") or "未知原因")
        print(f"上次 CLI 升级没成功：{reason}", file=sys.stderr)
        print(f"  日志：{log}", file=sys.stderr)
        print("  重试：koven update", file=sys.stderr)


def _version_from_artifact(path: Path) -> tuple[int, ...] | None:
    """从 wheel / zip 文件名里取版本号。"""

    name = path.name
    if name.endswith(".whl"):
        return _parse_version_tuple(_wheel_version_from_filename(name))
    match = re.search(r"-(\d+(?:\.\d+)*)[-.](?:win|linux|mac|py)", name)
    if match is None:
        match = re.search(r"-(\d+(?:\.\d+)*)", name)
    return _parse_version_tuple(match.group(1)) if match else None


def _apply_local_update_source(home: Path, args: argparse.Namespace) -> None:
    """无参数 ``koven update`` 时，只有本地包**比已装版本新**才采用。

    历史坑：``<home>/updates`` 留着旧产物时，旧逻辑无条件优先本地，于是桌面壳被
    「更新」成更旧的版本、CLI 又被排队装旧 wheel（实测 0.2.13 被装成 0.2.11）。
    这里按版本比较，本地旧包直接忽略，让后续流程去取 Release。
    """

    local_wheel, local_zip, _desc = _latest_local_update_artifacts(home)
    if local_wheel is None and local_zip is None:
        return
    installed_cli = _parse_version_tuple(_current_cli_version())
    manifest, _error = _read_desktop_manifest(_desktop_root(home))
    installed_desktop = _parse_version_tuple(
        _installed_desktop_version(_desktop_app_dir(home), manifest)
    )
    adopted: list[str] = []
    stale: list[str] = []
    for path, installed, label, attr in (
        (local_wheel, installed_cli, "CLI", "cli_from"),
        (local_zip, installed_desktop, "桌面", "from_source"),
    ):
        if path is None:
            continue
        version = _version_from_artifact(path)
        if version is None:
            continue
        # 桌面壳没装时本地 zip 不算「更新源」：update 不会顺手安装它，别提示“using it”。
        if installed is None and label == "桌面":
            continue
        text = ".".join(map(str, version))
        if installed is not None and version <= installed:
            stale.append(f"{label} {text}")
            continue
        setattr(args, attr, str(path))
        adopted.append(f"{label} {text}")
    if adopted:
        print(f"→ Local package: {', '.join(adopted)} (newer than installed, using it)")
    if stale:
        print(f"→ Local package ignored: {', '.join(stale)} (not newer than installed)")


def _path_cli_mismatch(home: Path) -> Optional[tuple[str, str]]:
    """PATH 上解析到的 ``koven`` 与受管那份不是同一个可执行文件？

    真实事故（2026-12-05）：用户 PATH 里残留三份 e2e 沙箱（`E:\\tmp\\koven-e2e-0217\\bin`
    等）排在 `<home>\\bin` 之前，导致 `koven update` 跑的是 0.2.17 的测试副本，
    装法被判成 external、升级被拒，用户以为"升级坏了"。这里只负责**发现并说出来**，
    不擅自改 PATH。
    """

    found = shutil.which("koven")
    if not found:
        return None
    try:
        on_path = Path(found).resolve()
    except OSError:  # pragma: no cover - 解析失败按无冲突处理
        return None
    managed = Path(home) / "bin" / ("koven.exe" if os.name == "nt" else "koven")
    if not managed.is_file():
        # 没有受管 shim（pipx / 源码装法）：PATH 命中的就是正主，不报冲突。
        return None
    try:
        if on_path == managed.resolve():
            return None
    except OSError:  # pragma: no cover
        pass
    return str(on_path), str(managed)


def _cmd_update(args: argparse.Namespace) -> int:
    """``koven update``：CLI 自升级 + 桌面壳换版，输出保持英文、单行一件事。

    输出风格对齐 Hermes：``→`` 表示阶段，``✓`` / ``✗`` 表示结果，失败不影响其余段，
    末尾一行汇总并给出退出码。子流程自己的详细输出被收起来，只在失败时回放尾部。
    """

    home = _home(args)
    check = bool(getattr(args, "check", False))
    desktop_only = bool(getattr(args, "desktop_only", False))

    if check:
        print("☤ Koven update check")
    else:
        print("☤ Updating Koven...")

    # 上下文头：安装方式、当前版本、目标版本——用户一眼知道这次在动什么。
    current_cli = _current_cli_version()
    kind, _detail = _detect_cli_install()
    where = "uv tool" if kind == "uv" else ("pipx" if kind == "pipx" else "external")
    app_dir_ctx = _desktop_app_dir(home)
    desktop_ctx = "not installed"
    if app_dir_ctx.is_dir():
        manifest_ctx, _ = _read_desktop_manifest(_desktop_root(home))
        desktop_ctx = _installed_desktop_version(app_dir_ctx, manifest_ctx)
    print(f"→ Channel: GitHub Release (latest)")
    print(f"→ Installed: CLI {current_cli} ({where}) · Desktop {desktop_ctx}")

    # PATH 上若是另一份 koven（e2e 沙箱 / 旧安装），升级会落到错误的解释器上：说清楚。
    mismatch = _path_cli_mismatch(home)
    if mismatch is not None:
        on_path, managed_path = mismatch
        print(f"  ! PATH resolves to {on_path}")
        print(f"    this run uses the managed CLI at {managed_path}; open a new terminal or drop the stale entry")

    # 来源解析放在上下文之后：先告诉用户「现在是什么」，再说「这次用哪个包」，
    # 否则那行 "Local 0.2.11" 会被误读成「已装版本是 0.2.11」。
    if not check:
        build_from = str(getattr(args, "build_from", "") or "").strip()
        if build_from:
            wheel, zip_path, desc = _build_release_from_source(Path(build_from).expanduser(), home)
            if wheel is None and zip_path is None:
                print(f"✗ build produced no installable artifact: {desc}")
                return 1
            args.cli_from = str(wheel) if wheel is not None else ""
            args.from_source = str(zip_path) if zip_path is not None else ""
        elif not str(getattr(args, "cli_from", "") or "").strip():
            if not str(getattr(args, "from_source", "") or "").strip():
                _apply_local_update_source(home, args)
    failures: list[str] = []

    # ---- CLI ----
    if desktop_only:
        print("→ CLI: skipped (--desktop-only)")
    else:
        print("→ CLI")
        if check:
            try:
                _tag, asset = _latest_cli_wheel_asset()
                latest = _wheel_version_from_filename(str(asset.get("name") or "")) or _release_tag_via_http()[0]
            except (CliUsageError, OSError, ValueError) as exc:
                print(f"  ! release: {exc}")
            else:
                order = _compare_versions(latest, current_cli)
                if order is not None and order > 0:
                    print(f"  ↑ {latest} available")
                else:
                    print("  ✓ up to date")
        elif _cli_upgrade_argv(kind) is None:
            print(f"  ! not managed here; run: {_cli_upgrade_hint(kind)}")
        else:
            cli_from = str(getattr(args, "cli_from", "") or "").strip()
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                status, reason = _run_cli_upgrade_flow(
                    kind, home, wheel_path=Path(cli_from) if cli_from else None
                )
            if status == "done":
                if "= up to date" in buffer.getvalue():
                    print("  ✓ up to date")
                else:
                    after = _installed_cli_version()
                    print(f"  ✓ installed {after or 'latest'} (restart koven to use)")
            elif status == "up-to-date":
                print("  ✓ up to date")
            elif status == "queued":
                print("  ✓ upgrade scheduled after this process exits")
                print(f"    log: {_cli_upgrade_log_path(home)}")
            else:
                print(f"  ✗ {reason}")
                failures.append(f"CLI: {reason}")

    # ---- Desktop ----
    desktop_code = 0
    app_dir = _desktop_app_dir(home)
    if check:
        if app_dir.is_dir():
            manifest, _ = _read_desktop_manifest(_desktop_root(home))
            print(f"→ Desktop: {_installed_desktop_version(app_dir, manifest)}")
        else:
            print("→ Desktop: not installed")
    elif not app_dir.is_dir():
        print("→ Desktop: not installed (koven desktop install)")
    else:
        manifest, _ = _read_desktop_manifest(_desktop_root(home))
        before = _installed_desktop_version(app_dir, manifest)
        print(f"→ Desktop: {before}")
        explicit_desktop = bool(
            getattr(args, "desktop", False)
            or desktop_only
            or getattr(args, "force", False)
            or str(getattr(args, "from_source", "") or "").strip()
            or str(getattr(args, "build_from", "") or "").strip()
        )
        if not explicit_desktop and not _desktop_shell_needs_update(before):
            print("  ✓ shell compatible (UI served from engine; pass --desktop to reinstall shell)")
        else:
            buffer = io.StringIO()
            try:
                with contextlib.redirect_stdout(buffer):
                    desktop_code = _install_or_update_desktop(args, home, updating=True)
            except CliUsageError as exc:
                print(f"  ✗ {exc}")
                failures.append(f"Desktop: {exc}")
                desktop_code = 2
            except KeyboardInterrupt:
                raise
            except (OSError, RuntimeError, ValueError) as exc:
                print(f"  ✗ {type(exc).__name__}: {exc}")
                failures.append(f"Desktop: {type(exc).__name__}")
                desktop_code = 1
            else:
                manifest, _ = _read_desktop_manifest(_desktop_root(home))
                after = _installed_desktop_version(app_dir, manifest)
                if desktop_code != 0:
                    tail = buffer.getvalue().strip().splitlines()[-3:]
                    for line in tail:
                        print(f"  {line}")
                    failures.append(f"Desktop: exit {desktop_code}")
                elif after and after != before:
                    print(f"  ✓ updated {before} → {after}")
                else:
                    print("  ✓ up to date")

    if check:
        return 0

    if failures:
        print(f"✗ Update finished with {len(failures)} problem(s)")
        for item in failures:
            print(f"  - {item}")
        return (desktop_code or 1)
    print("✓ Update complete")
    return 0


def _remove_user_path_entry(entry: Path) -> bool:
    """从 HKCU\\Environment 的 PATH 里删掉 ``entry``（安装器写进去的那条）。"""

    if os.name != "nt":
        return False
    import winreg

    target = str(entry).rstrip("\\").lower()
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ | winreg.KEY_WRITE
        ) as key:
            try:
                current, kind = winreg.QueryValueEx(key, "Path")
            except FileNotFoundError:
                return False
            parts = [part for part in str(current).split(";") if part.strip()]
            kept = [part for part in parts if str(part).rstrip("\\").lower() != target]
            if len(kept) == len(parts):
                return False
            winreg.SetValueEx(key, "Path", 0, kind, ";".join(kept))
            return True
    except OSError:
        return False


def _powershell_quote(value: object) -> str:
    """PowerShell 单引号字面量（内部 ``'`` 写成两个 ``'``）。"""

    return "'" + str(value).replace("'", "''") + "'"


def _queue_cli_uninstall_after_exit(
    kind: str,
    home: Path,
    *,
    desktop_root: Path,
    purge: bool,
) -> Optional[Path]:
    """Windows 受管环境：把卸载排到本进程退出后执行，返回日志路径（失败返回 None）。

    为什么不能就地卸：``uv tool uninstall`` / ``pipx uninstall`` 要删的正是**正在运行的
    venv**，Windows 直接报 ``os error 5 拒绝访问``（2026-12-04 实测：工具里的 python.exe
    还在跑，uninstall 立刻失败）；``--purge`` 还要删 ``<home>``，里面同样有活的解释器。
    做法：交给系统 PowerShell（它不在 <home> 里跑）等本进程退出后一次做完，隐藏窗口。
    """

    powershell = shutil.which("powershell") or shutil.which("pwsh")
    if powershell is None:
        return None
    tool = _resolve_cli_tool("uv" if kind == "uv" else "pipx", home)
    if tool is None:
        return None
    if kind == "uv":
        remove_cli = f"& {_powershell_quote(tool)} tool uninstall {_powershell_quote(CLI_DIST_NAME)}"
    else:
        remove_cli = f"& {_powershell_quote(tool)} uninstall {_powershell_quote(CLI_DIST_NAME)}"
    log = Path(home) / "logs" / "cli-uninstall.log"
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    steps = [
        f"Wait-Process -Id {int(os.getpid())} -Timeout 180 -ErrorAction SilentlyContinue",
        "Start-Sleep -Milliseconds 500",
        remove_cli + " 2>&1 | Out-File -Append -Encoding utf8 " + _powershell_quote(log),
    ]
    if Path(desktop_root).is_dir():
        steps.append(
            "Remove-Item -LiteralPath "
            + _powershell_quote(desktop_root)
            + " -Recurse -Force -ErrorAction SilentlyContinue"
        )
    if purge:
        steps.append(
            "Remove-Item -LiteralPath "
            + _powershell_quote(home)
            + " -Recurse -Force -ErrorAction SilentlyContinue"
        )
    # 只用 CREATE_NO_WINDOW：PowerShell 5.1 加 DETACHED_PROCESS 时（stdio 全 DEVNULL）
    # 子进程会立刻退出、什么都不做（实测 marker 不落盘）；CREATE_NO_WINDOW 自带独立
    # 隐藏控制台，本进程退出后它照常跑完。
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
        subprocess, "CREATE_NEW_PROCESS_GROUP", 0
    )
    try:
        subprocess.Popen(
            [powershell, "-NoProfile", "-NonInteractive", "-Command", "; ".join(steps)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=flags,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return log


def _defer_managed_uninstall() -> bool:
    """受管环境的卸载要不要排到进程退出之后。

    Windows 上要删的 venv 正被本进程占用，就地删必失败；POSIX 上没这个问题，
    就地删立刻生效（用户马上就能看到 ``koven`` 没了）。
    """

    return os.name == "nt"


def _cmd_uninstall(args: argparse.Namespace) -> int:
    """``koven uninstall``：卸 CLI / 桌面壳 / PATH / 快捷方式；``--purge`` 连数据。

    默认**保留** ``<home>``（配置、密钥、会话都在里面），要清干净加 ``--purge``。
    ``--dry-run`` 只打印将要做什么。
    """

    home = _home(args)
    purge = bool(getattr(args, "purge", False))
    dry = bool(getattr(args, "dry_run", False))
    yes = bool(getattr(args, "yes", False))
    print("☤ Uninstalling Koven...")
    print(f"→ Home: {home}")

    kind, _detail = _detect_cli_install()
    where = "uv tool" if kind == "uv" else ("pipx" if kind == "pipx" else "external")
    print(f"→ CLI: {__version__} ({where})")
    plan: list[str] = []

    tool = _resolve_cli_tool(kind, home) if kind in ("uv", "pipx") else None
    if tool is not None:
        plan.append(
            " ".join([tool, "tool", "uninstall", CLI_DIST_NAME])
            if kind == "uv"
            else " ".join([tool, "uninstall", CLI_DIST_NAME])
        )
    desktop_root = _desktop_root(home)
    if desktop_root.is_dir():
        plan.append(f"remove {desktop_root}")
    manifest, _err = _read_desktop_manifest(desktop_root)
    # ``Path("")`` 就是 ``.``：没记快捷方式时用 ``Path("")`` 会去 unlink 当前目录，
    # Windows 报 ``[WinError 5] 拒绝访问。: '.'``，卸载以失败收场（0.2.18 实测）。
    shortcut_text = str(((manifest or {}).get("shortcut") or {}).get("path") or "").strip()
    shortcut = Path(shortcut_text).expanduser() if shortcut_text else None
    if shortcut is not None and shortcut.exists():
        plan.append(f"remove {shortcut}")
    plan.append(f"remove PATH entry {home / 'bin'}")
    if purge:
        plan.append(f"remove home {home}（配置、密钥、会话、日志）")

    if not plan:
        print("  ✓ nothing to remove")
        return 0
    for item in plan:
        print(f"  → {item}")
    if dry:
        print("✓ Dry run (nothing changed)")
        return 0
    if not yes:
        try:
            answer = input("继续？[y/N] ").strip().lower()
        except EOFError:
            answer = ""
        if answer not in ("y", "yes"):
            print("已取消")
            return 1

    failures: list[str] = []
    deferred_log: Optional[Path] = None
    if tool is not None and _defer_managed_uninstall():
        # 受管环境（uv tool / pipx）：要删的 venv 正被本进程占用，就地删必失败
        # （`uv tool uninstall` 报 os error 5，2026-12-04 实测）。
        deferred_log = _queue_cli_uninstall_after_exit(
            kind, home, desktop_root=desktop_root, purge=purge
        )
        if deferred_log is None:
            print("  ! 无法安排后台卸载（powershell/uv 缺失），改为就地尝试")

    if tool is not None and deferred_log is None:
        argv = (
            [tool, "tool", "uninstall", CLI_DIST_NAME]
            if kind == "uv"
            else [tool, "uninstall", CLI_DIST_NAME]
        )
        try:
            proc = subprocess.run(
                argv,
                capture_output=True,
                text=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if proc.returncode == 0:
                print("  ✓ CLI removed")
            else:
                failures.append(f"CLI: exit {proc.returncode}")
                print(f"  ✗ CLI: exit {proc.returncode}")
        except OSError as exc:
            failures.append(f"CLI: {exc}")
            print(f"  ✗ CLI: {exc}")

    if desktop_root.is_dir() and deferred_log is None:
        try:
            shutil.rmtree(desktop_root)
            print("  ✓ Desktop app removed")
        except OSError as exc:
            failures.append(f"desktop: {exc}")
            print(f"  ✗ desktop: {exc}")
    if shortcut and shortcut.exists():
        try:
            shortcut.unlink()
            print("  ✓ shortcut removed")
        except OSError as exc:
            failures.append(f"shortcut: {exc}")
            print(f"  ✗ shortcut: {exc}")
    if _remove_user_path_entry(home / "bin"):
        print("  ✓ PATH entry removed (new terminals)")

    if purge and deferred_log is None:
        try:
            shutil.rmtree(home)
            print("  ✓ home removed")
        except OSError as exc:
            failures.append(f"home: {exc}")
            print(f"  ✗ home: {exc}")

    if deferred_log is not None:
        print("  ✓ Uninstall queued: finishes after this process exits")
        print(f"  → log: {deferred_log}")

    if failures:
        print("✗ Uninstall finished with problems")
        for item in failures:
            print(f"  - {item}")
        return 1
    print("✓ Uninstall complete" + ("（数据已清空）" if purge else "（数据保留）"))
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    _force_utf8_output()
    try:
        _report_upgrade_outcome(default_home())
    except Exception:  # noqa: BLE001 - 汇报失败绝不能影响正常命令
        pass
    parser = build_parser()

    # 未知子命令：argparse 默认把 usage 打到 stderr、stdout 为空，脚本/CI 里很难判断。
    # 这里显式在 stdout 打一行用法并以 2 退出（不静默成功）。
    known = {
        "run",
        "status",
        "doctor",
        "config",
        "skills",
        "models",
        "tools",
        "sessions",
        "setup",
        "setup-browser",
        "setup-node",
        "serve",
        "desktop",
        "update",
        "uninstall",
    }
    probe = list(argv) if argv is not None else sys.argv[1:]
    # 隐藏的升级 worker：由 `koven update` 以分离进程拉起，不走守卫/播种，也不进帮助。
    if probe and probe[0] == _UPGRADE_WORKER_COMMAND:
        worker_parser = argparse.ArgumentParser(prog="koven _upgrade-worker")
        worker_parser.add_argument("--kind", default="uv")
        worker_parser.add_argument("--wheel", required=True)
        worker_parser.add_argument("--home", default="")
        worker_parser.add_argument("--parent-pid", type=int, default=0)
        worker_parser.add_argument("--wait-seconds", type=int, default=CLI_UPGRADE_WAIT_TIMEOUT)
        return _run_upgrade_worker(worker_parser.parse_args(probe[1:]))
    if probe and not probe[0].startswith("-") and probe[0] not in known:
        sys.stdout.write(f"[koven] 未知命令：{probe[0]}\n用法：koven <{'|'.join(sorted(known))}>\n")
        sys.stdout.flush()
        return 2
    args = parser.parse_args(list(argv) if argv is not None else None)

    # 开发/发布隔离守卫：必须在播种（会写家目录）与任何启动装配之前。
    # 只拦 serve/doctor/setup 这一组会写/读数据家目录的命令；--home 显式指定则放行。
    if getattr(args, "command", "") in GUARDED_COMMANDS:
        blocked = enforce_shared_home_guard(
            explicit_home=str(getattr(args, "home", "") or "")
        )
        if blocked is not None:
            return blocked

    # 只在需要配置的命令上播种：`status` / `config get` 必须保持只读。
    # `config` 不播种：get 零副作用，set 由 storage.app_config.write_config 自己建文件。
    if getattr(args, "command", "") in {"doctor", "serve", "run"}:
        try:
            from koven.storage.seed import seed_user_config

            seed_user_config()
        except Exception:  # noqa: BLE001 - 播种失败不阻断命令本身
            pass
    handlers = {
        "run": _cmd_run,
        "status": _cmd_status,
        "doctor": _cmd_doctor,
        "config": _cmd_config,
        "skills": _cmd_skills,
        "models": _cmd_models,
        "tools": _cmd_tools,
        "sessions": _cmd_sessions,
        "setup": _cmd_setup,
        "setup-browser": _cmd_setup_browser,
        "setup-node": _cmd_setup_node,
        "serve": _cmd_serve,
        "desktop": _cmd_desktop,
        "update": _cmd_update,
        "uninstall": _cmd_uninstall,
    }
    try:
        return handlers[args.command](args)
    except KeyboardInterrupt:
        print("已中断", file=sys.stderr)
        return 130
    except CliUsageError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    except RuntimeError as exc:
        # batch 的 BATCH_PROVIDER_MISSING 等结构化错误保持 exit 2。
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    except (ValueError, FileNotFoundError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover - 进程入口
    raise SystemExit(main())
