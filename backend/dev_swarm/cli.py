"""``koven`` CLI：本地/远程引擎的命令行入口（CLI 优先，桌面只是壳）。

用法::

    koven status [--json]
    koven doctor
    koven config get model.default
    koven config set model.default gpt-5
    koven skills list
    koven serve --host 127.0.0.1 --port 8765 --token-file ~/.koven/token
    python -m dev_swarm.cli run --mode batch --project E:/repo --items items.json

行为约定：

- ``status`` 读 ``<home>/gateway/state.json``，再按 state 里的 host/port 探
  ``GET /api/v1/health``；没有 state 文件时**正常退出**并明确说「未运行」；
- ``doctor`` 逐项自检（目录可写、内置配置、``.env``、rg、git、端口），
  只输出 ``[OK]``/``[FAIL]``，任何异常都降级成一行 FAIL，不抛 traceback；
- ``config get/set`` 读写 ``<home>/config.yaml``（点路径）；**密钥类 key 一律拒绝**，
  ``.env`` 内容永不打印；
- ``skills list`` 同时列出用户 ``<home>/skills`` 与包内置 skills 的真实路径；
- ``serve`` 现在只做「参数解析 + 安全校验 + 最小可运行监听」：非回环 host 必须
  带 ``--token-file``，否则 exit 2。完整的网关生命周期（自启、远程模式）后续卡片再做，
  因此这里刻意复用 ``create_app`` 而不改 ``server_main`` 的 stdin 握手逻辑；
- ``run``（batch）保持原行为：``--dry-run`` 不需模型 Key，真实执行缺 provider 时
  ``BATCH_PROVIDER_MISSING`` + exit 2（**不伪造成功率**）。
"""

from __future__ import annotations

import argparse
import asyncio
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, Sequence

from dev_swarm import __version__
from dev_swarm.core.batch_runner import BatchRunner
from dev_swarm.core.db import SwarmDB
from dev_swarm.core.mode_policy import policy_for
from dev_swarm.core.orchestrator import DevSwarmOrchestrator
from dev_swarm.schemas import RunMode
from dev_swarm.storage.paths import AppPaths, default_home

__all__ = ["build_parser", "main"]

#: 网关运行态快照（与 docs/cli-and-gateway.md §二保持一致）。
GATEWAY_STATE_REL = Path("gateway") / "state.json"
#: 用户可写的引擎配置文件（与 ``config/`` 下的只读 JSON 分开）。
CONFIG_YAML_NAME = "config.yaml"
#: ``doctor`` 检查的内置配置：首次启动由 sidecar 播种到 ``<home>/config``。
DOCTOR_CONFIG_FILES = ("provider_presets.json", "secrets_catalog.json", "mcp_catalog.json")
#: ``serve`` 默认端口（``status`` 端口占用探测也用它）。
DEFAULT_GATEWAY_PORT = 8765
#: 与 ``server_main`` 一致的 token 约束：>=16 字节的偶数长度 hex。
_MIN_TOKEN_HEX_LEN = 32

_CONFIG_SKELETON = """\
# Koven 引擎配置（`koven config get/set` 读写；密钥请放 .env，不要写这里）
model:
  default: ""
gateway:
  host: 127.0.0.1
  port: 8765
logging:
  level: info
"""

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
    status.add_argument("--home", default="", help="数据根（默认 DEV_SWARM_HOME / %%LOCALAPPDATA%%）")

    doctor = sub.add_parser("doctor", help="自检：目录、配置、.env、rg、git、端口")
    doctor.add_argument("--json", action="store_true", help="以 JSON 输出")
    doctor.add_argument("--home", default="", help="数据根（默认 DEV_SWARM_HOME / %%LOCALAPPDATA%%）")

    config = sub.add_parser("config", help="读写 <home>/config.yaml（密钥永不打印）")
    config_sub = config.add_subparsers(dest="config_command", required=True)
    config_get = config_sub.add_parser("get", help="读取点路径，如 model.default")
    config_get.add_argument("key", help="点路径，如 model.default")
    config_get.add_argument("--home", default="", help="数据根（默认 DEV_SWARM_HOME / %%LOCALAPPDATA%%）")
    config_set = config_sub.add_parser("set", help="写入点路径，如 model.default gpt-5")
    config_set.add_argument("key", help="点路径，如 model.default")
    config_set.add_argument("value", help="值（按 YAML 标量解析：数字/布尔/null 生效）")
    config_set.add_argument("--home", default="", help="数据根（默认 DEV_SWARM_HOME / %%LOCALAPPDATA%%）")

    skills = sub.add_parser("skills", help="技能目录")
    skills_sub = skills.add_subparsers(dest="skills_command", required=True)
    skills_list = skills_sub.add_parser("list", help="列出用户与包内置技能")
    skills_list.add_argument("--json", action="store_true", help="以 JSON 输出")
    skills_list.add_argument("--home", default="", help="数据根（默认 DEV_SWARM_HOME / %%LOCALAPPDATA%%）")

    serve = sub.add_parser("serve", help="起本地/远程引擎（HTTP+WS）")
    serve.add_argument("--host", default="127.0.0.1", help="监听地址（非回环时必须带 --token-file）")
    serve.add_argument("--port", type=_port_number, default=0, help="监听端口（0 = 内核分配）")
    serve.add_argument("--token-file", default="", help="Bearer token 文件（>=32 位 hex）")
    serve.add_argument("--json", action="store_true", help="启动后以 JSON 输出地址")
    serve.add_argument("--home", default="", help="数据根（默认 DEV_SWARM_HOME / %%LOCALAPPDATA%%）")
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


def _state_path(home: Path) -> Path:
    return home / GATEWAY_STATE_REL


def _load_yaml_module() -> Any:
    """延迟导入 PyYAML，缺依赖时给出可操作中文提示。"""

    try:
        import yaml  # noqa: PLC0415 - 延迟导入，避免 status/doctor 每次启动都付代价
    except ImportError as exc:  # pragma: no cover - 依赖缺失的极端环境
        raise CliUsageError("缺少 PyYAML：请先安装后端依赖（pip install -e backend）") from exc
    return yaml


def _load_config(home: Path, *, create: bool = True) -> tuple[dict[str, Any], Path]:
    """读 ``<home>/config.yaml``；``create=True`` 时没有文件就用默认骨架创建。"""

    yaml = _load_yaml_module()
    target = home / CONFIG_YAML_NAME
    if not target.is_file():
        if not create:
            return {}, target
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(_CONFIG_SKELETON, encoding="utf-8")
    try:
        data = yaml.safe_load(target.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        raise ValueError(f"读取 {target} 失败：{exc}") from exc
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise ValueError(f"{target} 的根节点必须是映射（YAML mapping），实际是 {type(data).__name__}")
    return data, target


def _write_config(home: Path, data: dict[str, Any]) -> Path:
    """原子写回 ``config.yaml``（同目录临时文件 + ``os.replace``）。"""

    yaml = _load_yaml_module()
    target = home / CONFIG_YAML_NAME
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
    fd, tmp_name = tempfile.mkstemp(prefix=".config.", suffix=".tmp", dir=str(target.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return target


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


def _get_nested(data: dict[str, Any], segments: Sequence[str]) -> Any:
    current: Any = data
    for segment in segments:
        if not isinstance(current, dict) or segment not in current:
            raise KeyError(segment)
        current = current[segment]
    return current


def _set_nested(data: dict[str, Any], segments: Sequence[str], value: Any) -> None:
    current: dict[str, Any] = data
    for segment in segments[:-1]:
        child = current.get(segment)
        if child is None:
            child = {}
            current[segment] = child
        elif not isinstance(child, dict):
            raise ValueError(f"无法写入：{segment} 当前不是映射（值是 {type(child).__name__}）")
        current = child
    current[segments[-1]] = value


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
        payload: dict[str, Any] = {
            "running": False,
            "healthy": False,
            "home": str(home),
            "state_path": str(state_path),
            "pid": None,
            "host": None,
            "port": None,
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
        if reason:
            return f"Koven 引擎未运行（{reason}；状态文件：{payload['state_path']}）"
        return f"Koven 引擎未运行（未找到状态文件：{payload['state_path']}）"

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


def _check_env_file(home: Path) -> tuple[bool, str]:
    target = home / ".env"
    if target.is_file():
        return True, f"{target}（存在；内容不会被读取或打印）"
    return False, f"{target} 不存在（离线/本地模型可忽略；在线模型需要配置密钥）"


def _check_ripgrep() -> tuple[bool, str]:
    from dev_swarm.tools.builtin_tools import find_ripgrep  # noqa: PLC0415 - 重模块延迟加载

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


def _configured_gateway_port(home: Path) -> int:
    config_path = home / CONFIG_YAML_NAME
    if not config_path.is_file():
        return DEFAULT_GATEWAY_PORT
    try:
        data, _ = _load_config(home, create=False)
    except (ValueError, CliUsageError):
        return DEFAULT_GATEWAY_PORT
    gateway = data.get("gateway")
    if isinstance(gateway, dict):
        try:
            port = int(gateway.get("port"))
        except (TypeError, ValueError):
            return DEFAULT_GATEWAY_PORT
        if 0 < port <= 65535:
            return port
    return DEFAULT_GATEWAY_PORT


def _check_port(home: Path) -> tuple[bool, str]:
    state, _error = _read_state(_state_path(home))
    state_port = None
    if state:
        try:
            state_port = int(state.get("port"))
        except (TypeError, ValueError):
            state_port = None
    port = state_port if state_port and state_port > 0 else _configured_gateway_port(home)
    if state_port and state_port == port:
        return True, f"{port} 由当前引擎（pid={state.get('pid')}）占用"
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        probe.bind(("127.0.0.1", port))
    except OSError as exc:
        return False, f"127.0.0.1:{port} 绑定失败（可能被占用）：{exc}"
    finally:
        probe.close()
    return True, f"127.0.0.1:{port} 可用"


def _doctor_checks(home: Path) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    _run_check(checks, "数据目录可写", lambda: _check_data_dir(home))
    _run_check(checks, "内置配置文件", lambda: _check_config_files(home))
    _run_check(checks, ".env 密钥文件", lambda: _check_env_file(home))
    _run_check(checks, "ripgrep", _check_ripgrep)
    _run_check(checks, "git", _check_git)
    _run_check(checks, "端口", lambda: _check_port(home))
    return checks


def _cmd_doctor(args: argparse.Namespace) -> int:
    home = _home(args)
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
    home = _home(args)
    segments = _split_key(args.key)
    data, target = _load_config(home)
    if args.config_command == "get":
        try:
            value = _get_nested(data, segments)
        except KeyError as exc:
            print(f"未设置：{args.key}", file=sys.stderr)
            print(f"配置文件：{target}", file=sys.stderr)
            return 1
        print(_dump_yaml_value(value))
        return 0

    value = _parse_cli_value(args.value)
    _set_nested(data, segments, value)
    written = _write_config(home, data)
    print(f"已设置 {args.key} = {_dump_yaml_value(value)}（{written}）")
    return 0


# ---------------------------------------------------------------------------
# skills
# ---------------------------------------------------------------------------


def _bundled_skills_root() -> Path:
    import dev_swarm.skills as skills_package  # noqa: PLC0415 - 只在这里需要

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


def _validate_serve(args: argparse.Namespace) -> tuple[str, int, str | None, Path | None]:
    host = str(args.host or "").strip()
    if not host:
        raise CliUsageError("--host 不能为空（本机用 127.0.0.1）")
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
    port = int(args.port)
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


def _cmd_serve(args: argparse.Namespace) -> int:
    host, port, token, token_path = _validate_serve(args)
    home = _home(args)

    try:
        import uvicorn  # noqa: PLC0415 - serve 才需要
    except ImportError as exc:  # pragma: no cover
        print(f"缺少 uvicorn：{exc}", file=sys.stderr)
        return 3

    from dev_swarm.api.app import create_app  # noqa: PLC0415
    from dev_swarm.runtime import handshake  # noqa: PLC0415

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
        print(json.dumps({"pid": os.getpid(), "host": host, "port": actual_port, "url": address}, ensure_ascii=False))
    else:
        print(f"Koven 引擎已启动：{address}（pid={os.getpid()}，Ctrl-C 停止）", flush=True)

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
    from dev_swarm.runtime.interfaces import WorkerTaskSpec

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

    from dev_swarm.providers.gateway import LLMGateway
    from dev_swarm.providers.store import ProviderStore
    from dev_swarm.providers.vault import DpapiVault
    from dev_swarm.runtime.agent_runtime import LocalAgentRuntime

    store = ProviderStore(paths, vault=DpapiVault(paths))
    providers = [cfg for cfg in store.configs() if cfg.id]
    if not providers:
        raise RuntimeError("BATCH_PROVIDER_MISSING：尚未配置任何模型供应商（先用桌面端或 API 配置 provider）")
    gateway = LLMGateway(
        providers,
        vault=DpapiVault(paths),
        recorder=lambda **row: db.add_llm_request(**{k: v for k, v in row.items() if k in _LLM_ROW_FIELDS}),
    )
    if provider_id:
        gateway.provider(provider_id)  # 未知 provider 立刻失败
    return LocalAgentRuntime(gateway, db=db)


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
        orchestrator = DevSwarmOrchestrator(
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


def main(argv: Optional[Sequence[str]] = None) -> int:
    _force_utf8_output()
    parser = build_parser()

    # 未知子命令：argparse 默认把 usage 打到 stderr、stdout 为空，脚本/CI 里很难判断。
    # 这里显式在 stdout 打一行用法并以 2 退出（不静默成功）。
    known = {"run", "status", "doctor", "config", "skills", "serve"}
    probe = list(argv) if argv is not None else sys.argv[1:]
    if probe and not probe[0].startswith("-") and probe[0] not in known:
        sys.stdout.write(f"[koven] 未知命令：{probe[0]}\n用法：koven <{'|'.join(sorted(known))}>\n")
        sys.stdout.flush()
        return 2
    args = parser.parse_args(list(argv) if argv is not None else None)

    # 只在需要配置的命令上播种：`status` / `config get` 必须保持只读（提前创建数据目录会让用户意外）。
    if getattr(args, "command", "") in {"doctor", "serve", "run", "config"}:
        try:
            from dev_swarm.storage.seed import seed_user_config

            seed_user_config()
        except Exception:  # noqa: BLE001 - 播种失败不阻断命令本身
            pass
    handlers = {
        "run": _cmd_run,
        "status": _cmd_status,
        "doctor": _cmd_doctor,
        "config": _cmd_config,
        "skills": _cmd_skills,
        "serve": _cmd_serve,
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
