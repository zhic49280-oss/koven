"""Swarm 专属 stdio MCP 客户端（05 P4-01 / 01 §4.4）。

刻意只做 **tools**（不实现 resources / prompts）：MCP 生态里真正影响开发工作流的是
工具调用，resources/prompts 会把无关 schema 灌进每个角色的上下文。协议实现同样是
手写 JSON-RPC，不引入任何第三方 SDK：

- **stdio 传输**：``spawn`` 子进程，``stdin`` 写一行一个 JSON 对象，``stdout`` 逐行读；
  ``stderr`` 由独立线程持续排空（否则管道写满会把子进程卡死），只保留尾部若干行用于
  诊断；
- **握手链**：``initialize`` → ``notifications/initialized`` → ``tools/list`` →
  ``tools/call``；``tools/list`` 支持 ``cursor`` 分页并**缓存带 inputSchema 的结果**；
- **超时**：每个请求独立超时；超时后连接被标记为 broken（MCP 无取消语义，继续复用
  会读错响应），异常携带结构化 ``code/message/hint`` 供 REST 直接映射；
- **零僵尸**：``close()`` 先关 stdin 等优雅退出，再 ``terminate`` → ``kill`` →
  Windows ``taskkill /T`` 兜底，最后 ``wait()`` 回收句柄；``__exit__`` 必然调用；
- **环境变量只存引用**：``config/mcp_servers.json`` 里 ``env_secret_refs`` 只有
  ``cred:mcp:<server>:<ENV>``，明文只存在于 DPAPI 保险库与子进程内存。

分层约束：本模块只 import 标准库与 ``storage``（``AppPaths`` / ``ConfigStore``）；
凭据访问通过 :class:`SecretResolver` 协议注入，避免依赖 ``providers``。
"""

from __future__ import annotations

import copy
import json
import os
import queue
import re
import shutil
import subprocess
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any, Final, Protocol, runtime_checkable

from ..storage.config_store import ConfigStore
from ..storage.node_runtime import which_node_tool
from ..storage.paths import AppPaths

__all__ = [
    "DEFAULT_PROTOCOL_VERSION",
    "MCP_SERVERS_FILENAME",
    "MCPClient",
    "MCPClientError",
    "MCPConfigError",
    "MCPConfirmRequired",
    "MCPProcessError",
    "MCPProcessExited",
    "MCPProtocolError",
    "MCPRPCError",
    "MCPSecretMissing",
    "MCPTimeoutError",
    "MCPToolError",
    "RISK_LEVELS",
    "SecretResolver",
    "delete_server",
    "get_server",
    "list_tools_via_subprocess",
    "load_servers",
    "probe_server",
    "public_record",
    "resolve_env",
    "spawn_argv",
    "upsert_server",
    "validate_server_id",
]

#: 我们实现的 MCP 协议版本（2024-11-05 是工具生态兼容面最广的一版）。
DEFAULT_PROTOCOL_VERSION: Final[str] = "2024-11-05"
#: MCP Server 配置文件（ConfigStore 白名单内，原子写）。
MCP_SERVERS_FILENAME: Final[str] = "mcp_servers.json"
#: 合法的风险等级；``high`` 必须二次确认才允许启用。
RISK_LEVELS: Final[tuple[str, ...]] = ("low", "medium", "high")

#: Windows 上不能直接 ``CreateProcess`` 的启动器后缀（批处理 shim）。
WINDOWS_SCRIPT_SUFFIXES: Final[tuple[str, ...]] = (".cmd", ".bat")

_SERVER_ID_PATTERN: Final = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_ENV_KEY_PATTERN: Final = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")
#: 记录里允许出现的键（白名单，杜绝 ``env`` 明文随随便便写进配置）。
_RECORD_KEYS: Final[tuple[str, ...]] = (
    "id",
    "name",
    "description",
    "command",
    "args",
    "cwd",
    "env_secret_refs",
    "enabled",
    "risk_level",
    "source",
    "catalog_id",
    "created_at",
    "updated_at",
)
#: 单次请求默认超时（秒）。
DEFAULT_TIMEOUT_S: Final[float] = 30.0
#: 子进程优雅退出等待；超时后升级为 terminate / kill。
_CLOSE_GRACE_S: Final[float] = 2.0
#: stderr 只保留最后 N 行用于诊断（防内存膨胀）。
_STDERR_TAIL_LINES: Final[int] = 60
#: 读取一段响应的最大字节数，防止恶意 server 吐出无限长单行。
_MAX_LINE_BYTES: Final[int] = 8 * 1024 * 1024


# ---------------------------------------------------------------------------
# 错误：全部带结构化 code / hint，REST 层可直接透传
# ---------------------------------------------------------------------------


class MCPClientError(Exception):
    """MCP 相关错误基类；``to_dict()`` 是 REST 错误体的唯一事实源。"""

    #: 机器可读错误码（前端据此分支）。
    code: str = "MCP_ERROR"
    #: 建议的 HTTP 状态（api 层映射用）。
    status_code: int = 400

    def __init__(self, message: str, *, hint: str = "", **extra: Any) -> None:
        super().__init__(message)
        self.message = str(message)
        self.hint = hint
        self.extra = extra

    def to_dict(self) -> dict[str, Any]:
        body: dict[str, Any] = {"code": self.code, "message": self.message, "hint": self.hint}
        if self.extra:
            body["details"] = copy.deepcopy(self.extra)
        return body


class MCPConfigError(MCPClientError):
    """配置文件或调用参数不合法（含明文 env 试图落盘）。"""

    code = "MCP_CONFIG_INVALID"
    status_code = 400


class MCPConfirmRequired(MCPClientError):
    """高风险（电脑操控 / 命令行）Server 未经二次确认。"""

    code = "MCP_CONFIRM_REQUIRED"
    status_code = 403


class MCPProtocolError(MCPClientError):
    """协议层异常：响应不是 JSON、缺少 result、连接已被污染。"""

    code = "MCP_PROTOCOL_ERROR"
    status_code = 502


class MCPProcessError(MCPClientError):
    """子进程无法启动 / 提前退出。"""

    code = "MCP_PROCESS_ERROR"
    status_code = 502


class MCPProcessExited(MCPProcessError):
    """子进程在响应前退出（stderr 尾部随错误带回，便于诊断）。"""

    code = "MCP_PROCESS_EXITED"


class MCPTimeoutError(MCPClientError):
    """请求超时；连接随即被标记 broken。"""

    code = "MCP_TIMEOUT"
    status_code = 504


class MCPRPCError(MCPClientError):
    """Server 返回 JSON-RPC ``error`` 对象。"""

    code = "MCP_RPC_ERROR"
    status_code = 502


class MCPToolError(MCPClientError):
    """工具执行返回 ``isError=true``（这是业务失败，不是连接失败）。"""

    code = "MCP_TOOL_ERROR"
    status_code = 422


class MCPSecretMissing(MCPConfigError):
    """配置引用了保险库里不存在的凭据。"""

    code = "MCP_SECRET_MISSING"


# ---------------------------------------------------------------------------
# 凭据协议（由 api 层注入 providers.vault 实例，integrations 不 import providers）
# ---------------------------------------------------------------------------


@runtime_checkable
class SecretResolver(Protocol):
    """最小保险库接口（``DpapiVault`` / ``MemoryVault`` 均已满足）。"""

    def get(self, ref: str) -> str: ...

    def set(self, ref: str, value: str) -> None: ...

    def delete(self, ref: str) -> bool: ...


# ---------------------------------------------------------------------------
# 配置读写
# ---------------------------------------------------------------------------


def _store(paths: AppPaths | str | os.PathLike[str] | None) -> ConfigStore:
    return ConfigStore(paths)


def validate_server_id(server_id: object) -> str:
    """校验 server id：小写字母/数字/``_``/``-``，1~64 字符。"""
    if not isinstance(server_id, str) or not _SERVER_ID_PATTERN.match(server_id):
        raise MCPConfigError(
            f"非法 MCP Server id：{server_id!r}",
            hint="只允许小写字母、数字、下划线与连字符，且以字母/数字开头（≤64）",
        )
    return server_id


def _validate_env_key(key: object) -> str:
    if not isinstance(key, str) or not _ENV_KEY_PATTERN.match(key):
        raise MCPConfigError(
            f"非法环境变量名：{key!r}",
            hint="环境变量名必须匹配 [A-Za-z_][A-Za-z0-9_]*",
        )
    return key


def _normalize_str_list(values: object, label: str) -> list[str]:
    if values is None:
        return []
    if isinstance(values, str) or not isinstance(values, Iterable):
        raise MCPConfigError(f"{label} 必须是字符串数组")
    items = list(values)
    for item in items:
        if not isinstance(item, str):
            raise MCPConfigError(f"{label} 只能包含字符串，收到 {type(item).__name__}")
        if "\x00" in item:
            raise MCPConfigError(f"{label} 不能包含 NUL")
    return items


def _clean_record(raw: Mapping[str, Any]) -> dict[str, Any]:
    """把磁盘上的记录收敛到白名单键；坏条目直接丢弃（不信任手改文件）。"""
    record_id = raw.get("id")
    if not isinstance(record_id, str) or not _SERVER_ID_PATTERN.match(record_id):
        return {}
    command = raw.get("command")
    if not isinstance(command, str) or not command.strip():
        return {}
    refs = raw.get("env_secret_refs")
    clean_refs: dict[str, str] = {}
    if isinstance(refs, Mapping):
        for key, ref in refs.items():
            if isinstance(key, str) and isinstance(ref, str) and _ENV_KEY_PATTERN.match(key):
                clean_refs[key] = ref
    risk = raw.get("risk_level")
    return {
        "id": record_id,
        "name": str(raw.get("name") or record_id),
        "description": str(raw.get("description") or ""),
        "command": command.strip(),
        "args": [str(item) for item in raw.get("args", []) if isinstance(item, str)],
        "cwd": str(raw.get("cwd") or ""),
        "env_secret_refs": clean_refs,
        "enabled": bool(raw.get("enabled", True)),
        "risk_level": risk if risk in RISK_LEVELS else "medium",
        "source": str(raw.get("source") or "manual"),
        "catalog_id": str(raw.get("catalog_id") or ""),
        "created_at": str(raw.get("created_at") or ""),
        "updated_at": str(raw.get("updated_at") or ""),
    }


def load_servers(paths: AppPaths | str | os.PathLike[str] | None = None) -> list[dict[str, Any]]:
    """读取全部 Server 记录（缺失/损坏返回空列表，绝不抛给 UI）。"""
    data = _store(paths).read(MCP_SERVERS_FILENAME)
    raw_servers = data.get("servers")
    if not isinstance(raw_servers, list):
        return []
    records: list[dict[str, Any]] = []
    for item in raw_servers:
        if isinstance(item, Mapping):
            cleaned = _clean_record(item)
            if cleaned:
                records.append(cleaned)
    return records


def get_server(
    server_id: str, paths: AppPaths | str | os.PathLike[str] | None = None
) -> dict[str, Any] | None:
    """按 id 取记录；不存在返回 ``None``。"""
    wanted = validate_server_id(server_id)
    for record in load_servers(paths):
        if record["id"] == wanted:
            return record
    return None


def public_record(record: Mapping[str, Any]) -> dict[str, Any]:
    """前端可见视图：只有 env 的**键名**与引用，永远没有明文。"""
    refs = record.get("env_secret_refs") or {}
    return {
        "id": record.get("id", ""),
        "name": record.get("name", ""),
        "description": record.get("description", ""),
        "command": record.get("command", ""),
        "args": list(record.get("args") or []),
        "cwd": record.get("cwd", ""),
        "enabled": bool(record.get("enabled", True)),
        "risk_level": record.get("risk_level", "medium"),
        "source": record.get("source", "manual"),
        "catalog_id": record.get("catalog_id", ""),
        "env_keys": sorted(refs),
        "env_secret_refs": dict(refs),
        "has_secret": bool(refs),
    }


def _mutate_servers(
    paths: AppPaths | str | os.PathLike[str] | None,
    transform: Callable[[list[dict[str, Any]]], list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    """在 ``ConfigStore`` 的同一把文件锁内完成“读-改-写”，避免并发丢更新。"""

    def apply(current: dict[str, Any]) -> dict[str, Any]:
        raw = current.get("servers")
        servers: list[dict[str, Any]] = []
        if isinstance(raw, list):
            for item in raw:
                if isinstance(item, Mapping):
                    cleaned = _clean_record(item)
                    if cleaned:
                        servers.append(cleaned)
        updated = transform(servers)
        cleaned_out: list[dict[str, Any]] = []
        for record in updated:
            item = _clean_record(record)
            if item:
                cleaned_out.append(item)
        return {"version": 1, "servers": cleaned_out}

    result = _store(paths).update(MCP_SERVERS_FILENAME, apply)
    raw_out = result.get("servers")
    if not isinstance(raw_out, list):
        return []
    return [item for item in raw_out if isinstance(item, dict)]


def upsert_server(
    server_id: str,
    *,
    command: str,
    args: Iterable[str] | None = None,
    name: str | None = None,
    description: str = "",
    cwd: str = "",
    enabled: bool = True,
    risk_level: str = "medium",
    source: str = "manual",
    catalog_id: str = "",
    env_values: Mapping[str, str] | None = None,
    remove_env: Iterable[str] | None = None,
    vault: SecretResolver | None = None,
    paths: AppPaths | str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """新增或覆盖一条 Server 配置；env 明文只进保险库，配置里只留引用。

    ``env_values`` 的每个值写入 ``cred:mcp:<server>:<ENV>`` 并把引用存进记录；
    ``remove_env`` 指定的键会从记录与保险库一并删除。记录存在任何非白名单键
    （尤其明文字段 ``env``）都会在落盘前被丢弃。
    """
    clean_id = validate_server_id(server_id)
    if not isinstance(command, str) or not command.strip():
        raise MCPConfigError("command 不能为空", hint="stdio MCP Server 需要可执行命令")
    risk = risk_level if risk_level in RISK_LEVELS else None
    if risk is None:
        raise MCPConfigError(
            f"非法 risk_level：{risk_level!r}", hint=f"允许值：{', '.join(RISK_LEVELS)}"
        )
    clean_args = _normalize_str_list(args, "args")

    records = load_servers(paths)
    existing = next((item for item in records if item["id"] == clean_id), None)
    refs: dict[str, str] = dict(existing["env_secret_refs"]) if existing else {}

    if env_values:
        if vault is None:
            raise MCPConfigError(
                "保存环境变量需要凭据保险库",
                hint="当前进程未注入 SecretResolver，请通过配置中心重试",
            )
        for key, value in env_values.items():
            env_key = _validate_env_key(key)
            if not isinstance(value, str) or not value:
                raise MCPConfigError(
                    f"环境变量 {env_key} 的值必须是非空字符串",
                    hint="空值会被子进程当成“已设置但为空”，请改用 remove_env 删除",
                )
            # ref 的 server 段必须与记录 id 一致，避免把 A 的密钥挂到 B 上。
            env_ref = f"cred:mcp:{clean_id}:{env_key}"
            vault.set(env_ref, value)
            refs[env_key] = env_ref

    for key in remove_env or ():
        env_key = _validate_env_key(key)
        if refs.pop(env_key, None) and vault is None:
            raise MCPConfigError(
                f"删除环境变量 {env_key} 需要凭据保险库来同步清理密文",
                hint="当前进程未注入 SecretResolver",
            )

    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    record = _clean_record(
        {
            "id": clean_id,
            "name": name or (existing or {}).get("name") or clean_id,
            "description": description or (existing or {}).get("description") or "",
            "command": command.strip(),
            "args": clean_args,
            "cwd": cwd or (existing or {}).get("cwd") or "",
            "env_secret_refs": refs,
            "enabled": bool(enabled),
            "risk_level": risk,
            "source": source or (existing or {}).get("source") or "manual",
            "catalog_id": catalog_id or (existing or {}).get("catalog_id") or "",
            "created_at": (existing or {}).get("created_at") or now,
            "updated_at": now,
        }
    )
    if not record:  # pragma: no cover - 上面已逐项校验
        raise MCPConfigError("生成的记录不合法")

    def replace_or_append(servers: list[dict[str, Any]]) -> list[dict[str, Any]]:
        for index, item in enumerate(servers):
            if item["id"] == clean_id:
                servers[index] = record
                return servers
        servers.append(record)
        return servers

    _mutate_servers(paths, replace_or_append)

    # 配置里已经不再引用这些键 → 再清保险库副本（顺序保证配置永不悬空）。
    for key in remove_env or ():
        env_ref = f"cred:mcp:{clean_id}:{_validate_env_key(key)}"
        if vault is not None:
            try:
                vault.delete(env_ref)
            except (KeyError, ValueError):
                pass
    return public_record(record)


def delete_server(
    server_id: str,
    *,
    vault: SecretResolver | None = None,
    paths: AppPaths | str | os.PathLike[str] | None = None,
) -> bool:
    """删除记录并清掉它的全部 ``cred:mcp:<id>:*`` 凭据引用。"""
    clean_id = validate_server_id(server_id)
    records = load_servers(paths)
    target = next((item for item in records if item["id"] == clean_id), None)
    if target is None:
        return False

    removed = {"ok": False}

    def drop(servers: list[dict[str, Any]]) -> list[dict[str, Any]]:
        kept = [item for item in servers if item["id"] != clean_id]
        removed["ok"] = len(kept) != len(servers)
        return kept

    _mutate_servers(paths, drop)
    if not removed["ok"]:
        return False
    # 配置已不再引用 → 再清密文，避免出现“配置还在、密文已删”的半截状态。
    if vault is not None:
        for ref in target["env_secret_refs"].values():
            try:
                vault.delete(ref)
            except (KeyError, ValueError):
                pass
    return True


def resolve_env(
    record: Mapping[str, Any], vault: SecretResolver | None = None
) -> dict[str, str]:
    """把 ``env_secret_refs`` 解成明文 env（只用于 spawn，绝不回写配置）。"""
    refs = record.get("env_secret_refs") or {}
    if not isinstance(refs, Mapping) or not refs:
        return {}
    if vault is None:
        raise MCPSecretMissing(
            "该 Server 配置了环境变量，但当前进程没有凭据保险库",
            hint="请通过配置中心重新保存或检查 DPAPI 是否可用",
        )
    server_id = str(record.get("id") or "")
    resolved: dict[str, str] = {}
    for env_key, ref in refs.items():
        expected_prefix = f"cred:mcp:{server_id}:{env_key}"
        if ref != expected_prefix:
            raise MCPConfigError(
                f"环境变量 {env_key} 的凭据引用与 Server 不匹配",
                hint=f"期望 {expected_prefix}",
            )
        try:
            resolved[env_key] = vault.get(ref)
        except KeyError as exc:
            raise MCPSecretMissing(
                f"缺少环境变量 {env_key} 对应的凭据",
                hint="请在配置中心重新填写该值",
            ) from exc
    return resolved


# ---------------------------------------------------------------------------
# stdio 客户端
# ---------------------------------------------------------------------------

_STREAM_CLOSED = object()


def _resolve_spawn_command(command: str) -> str:
    """解析裸命令：自带 Node 目录（``koven setup-node``）优先，其次系统 PATH。

    ``shutil.which`` 只看**父进程**的 PATH，而托管 Node 只在 ``child_env()`` 里前插。
    不在启动前补这一步，npx 型 MCP 就会出现「child_env 里有 npx、spawn 时 WinError 2」
    的假可用（界面说可用，实际起不来）。

    复用 :func:`node_runtime.which_node_tool`：它按 ``.exe`` → ``.cmd`` → 无扩展名
    的顺序找（官方 zip 里同时有 Unix 版 ``npx`` 和 ``npx.cmd``，先拿到前者会执行失败），
    与 ``/capabilities`` 展示的「可用」是同一份判断。
    """
    return which_node_tool(command)


def spawn_argv(command: str, args: Iterable[str] | None = None) -> list[str]:
    """把 (command, args) 规范成可交给 ``subprocess.Popen`` 的 argv。

    **Windows 批处理 shim**：``npx`` / ``pnpm`` / scoop 安装的 ``uvx.cmd`` 只是
    ``.cmd`` 脚本，``CreateProcess`` 无法直接执行（``WinError 2`` 系统找不到指定的
    文件）。这类命令必须经 ``%COMSPEC% /d /c`` 启动，参数原样透传；真实 ``.exe``
    与脚本路径本身不做任何包装，保持零额外进程。

    裸命令用 :func:`_resolve_spawn_command` 解析：自带 Node（``npx.cmd``）排在系统
    PATH 之前，与 ``child_env()`` 给子进程的 PATH 顺序保持一致。
    """
    argv = [command, *(args or ())]
    if os.name != "nt":
        return argv
    resolved = command
    if Path(command).suffix.lower() not in WINDOWS_SCRIPT_SUFFIXES:
        found = _resolve_spawn_command(command)
        if not found or Path(found).suffix.lower() not in WINDOWS_SCRIPT_SUFFIXES:
            return argv
        resolved = found
    comspec = os.environ.get("COMSPEC") or "cmd.exe"
    return [comspec, "/d", "/c", resolved, *argv[1:]]


class MCPClient:
    """单个 stdio MCP Server 的同步客户端（每次连接一对进程）。

    用法::

        with MCPClient("echo", sys.executable, ["-m", "..."]) as client:
            tools = client.tools_list()
            result = client.call_tool("echo", {"text": "hi"})
    """

    def __init__(
        self,
        name: str,
        command: str,
        args: Iterable[str] | None = None,
        *,
        env: Mapping[str, str] | None = None,
        cwd: str | os.PathLike[str] | None = None,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        protocol_version: str = DEFAULT_PROTOCOL_VERSION,
        client_name: str = "dev-swarm-desktop",
        client_version: str = "0.1.0-dev",
    ) -> None:
        if timeout_s <= 0:
            raise MCPConfigError("timeout_s 必须为正数")
        self.name = str(name)
        self.command = str(command)
        self.args = [str(item) for item in (args or ())]
        self._extra_env = {str(k): str(v) for k, v in (env or {}).items()}
        self.cwd = str(cwd) if cwd else None
        self.timeout_s = float(timeout_s)
        self.protocol_version = protocol_version
        self.client_name = client_name
        self.client_version = client_version

        self._proc: subprocess.Popen[bytes] | None = None
        self._write_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._pending: dict[int, queue.Queue[Any]] = {}
        self._next_id = 0
        self._broken = False
        self._started = False
        self._closed = False
        self._reader: threading.Thread | None = None
        self._stderr_reader: threading.Thread | None = None
        self._stderr_tail: deque[str] = deque(maxlen=_STDERR_TAIL_LINES)
        self._server_info: dict[str, Any] = {}
        self._negotiated_version = ""
        self._tools_cache: list[dict[str, Any]] | None = None
        self._list_calls = 0

    # ---- 构造 ---------------------------------------------------------
    @classmethod
    def from_record(
        cls,
        record: Mapping[str, Any],
        *,
        vault: SecretResolver | None = None,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        extra_env: Mapping[str, str] | None = None,
    ) -> "MCPClient":
        """按配置记录构造；env 引用在 spawn 前才解密到内存。"""
        # 子进程只看见随包运行时：清 PYTHONHOME/PYTHONPATH、前插自带 python/node，
        # 缓存写到应用数据目录（对标 Hermes 的 tools/ 布局）。
        from dev_swarm.storage.toolchain import child_env

        env = child_env(resolve_env(record, vault))
        if extra_env:
            env.update({str(k): str(v) for k, v in extra_env.items()})
        return cls(
            str(record.get("id") or "mcp"),
            str(record.get("command") or ""),
            list(record.get("args") or []),
            env=env,
            cwd=record.get("cwd") or None,
            timeout_s=timeout_s,
        )

    # ---- 状态 ---------------------------------------------------------
    @property
    def process(self) -> subprocess.Popen[bytes] | None:
        """底层进程句柄（测试用它断言 ``pid`` 已回收）。"""
        return self._proc

    @property
    def pid(self) -> int | None:
        return self._proc.pid if self._proc is not None else None

    @property
    def server_info(self) -> dict[str, Any]:
        return copy.deepcopy(self._server_info)

    @property
    def negotiated_version(self) -> str:
        return self._negotiated_version

    @property
    def stderr_tail(self) -> str:
        with self._state_lock:
            return "\n".join(self._stderr_tail)

    def is_running(self) -> bool:
        if self._closed or self._proc is None:
            return False
        # poll() 在 Windows 上可能比 OS 的进程存活判定晚一拍：
        # 子进程已退出但 poll() 仍返回 None 时，这里做一次显式回收再判定。
        if self._proc.poll() is not None:
            return False
        return self._proc.poll() is None

    def __enter__(self) -> "MCPClient":
        self.start()
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    # ---- 生命周期 -----------------------------------------------------
    def start(self, *, timeout_s: float | None = None) -> dict[str, Any]:
        """spawn 子进程并完成 ``initialize`` 握手；返回 server 的 initialize 结果。"""
        if self._started:
            return {"serverInfo": self.server_info, "protocolVersion": self._negotiated_version}
        if self._closed:
            raise MCPProcessError(
                f"MCP Server「{self.name}」客户端已关闭，不能重新启动",
                hint="请新建一个 MCPClient 实例",
            )
        if not self.command:
            raise MCPProcessError("command 为空，无法启动 MCP Server")
        env = os.environ.copy()
        env.update(self._extra_env)
        env.setdefault("PYTHONUNBUFFERED", "1")
        creationflags = 0
        if os.name == "nt":  # pragma: no cover - 平台分支
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

        try:
            self._proc = subprocess.Popen(
                spawn_argv(self.command, self.args),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=self.cwd,
                env=env,
                bufsize=0,
                close_fds=True,
                creationflags=creationflags,
            )
        except (OSError, ValueError) as exc:
            raise MCPProcessError(
                f"无法启动 MCP Server「{self.name}」：{exc}",
                hint=f"请确认命令存在且可执行：{self.command}",
            ) from exc

        self._started = True
        self._reader = threading.Thread(
            target=self._read_loop, name=f"mcp-read-{self.name}", daemon=True
        )
        self._stderr_reader = threading.Thread(
            target=self._stderr_loop, name=f"mcp-err-{self.name}", daemon=True
        )
        self._reader.start()
        self._stderr_reader.start()

        init_timeout = timeout_s if timeout_s is not None else self.timeout_s
        return self._initialize(init_timeout)

    def _initialize(self, timeout_s: float) -> dict[str, Any]:
        result = self._request(
            "initialize",
            {
                "protocolVersion": self.protocol_version,
                "capabilities": {"tools": {}},
                "clientInfo": {"name": self.client_name, "version": self.client_version},
            },
            timeout_s=timeout_s,
        )
        self._server_info = dict(result.get("serverInfo") or {})
        self._negotiated_version = str(result.get("protocolVersion") or "")
        self._notify("notifications/initialized", {})
        return result

    def close(self) -> None:
        """幂等关闭：关 stdin → terminate → kill → 回收句柄；绝不留下僵尸进程。"""
        with self._state_lock:
            if self._closed:
                return
            self._closed = True
            proc = self._proc
        if proc is None:
            return

        # 1) 关 stdin，让 server 读到 EOF 自行退出。
        try:
            if proc.stdin is not None:
                proc.stdin.close()
        except (OSError, ValueError):
            pass

        if not self._wait_quiet(proc, _CLOSE_GRACE_S):
            try:
                proc.terminate()
            except OSError:
                pass
            if not self._wait_quiet(proc, _CLOSE_GRACE_S):
                try:
                    proc.kill()
                except OSError:
                    pass
                if not self._wait_quiet(proc, 5.0):
                    self._kill_tree(proc.pid)
                    self._wait_quiet(proc, 5.0)

        # 2) 打开着的 stdout/stderr 句柄会让 Windows 僵尸句柄计数上升，显式关闭。
        for stream in (proc.stdout, proc.stderr):
            try:
                if stream is not None:
                    stream.close()
            except (OSError, ValueError):
                pass

        for thread in (self._reader, self._stderr_reader):
            if thread is not None and thread.is_alive():
                thread.join(timeout=2.0)

    @staticmethod
    def _wait_quiet(proc: subprocess.Popen[bytes], timeout: float) -> bool:
        try:
            proc.wait(timeout=timeout)
            return True
        except subprocess.TimeoutExpired:
            return False

    @staticmethod
    def _kill_tree(pid: int) -> None:  # pragma: no cover - 只在极端情况触发
        """最后一道兜底：Windows 用 taskkill /T 干掉整棵进程树。"""
        if os.name != "nt":
            return
        taskkill = shutil.which("taskkill")
        if not taskkill:
            return
        try:
            subprocess.run(
                [taskkill, "/F", "/T", "/PID", str(pid)],
                capture_output=True,
                timeout=10,
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.SubprocessError):
            pass

    # ---- 后台读线程 ---------------------------------------------------
    def _read_loop(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:  # pragma: no cover - start 已保证
            return
        stream = proc.stdout
        while True:
            try:
                line = stream.readline()
            except (OSError, ValueError):
                break
            if not line:
                break
            if len(line) > _MAX_LINE_BYTES:
                self._remember_stderr("[mcp] 单行响应超过 8MB，已丢弃")
                continue
            text = line.decode("utf-8", "replace").strip()
            if not text:
                continue
            try:
                message = json.loads(text)
            except json.JSONDecodeError:
                # 有些 server 会把日志打到 stdout；不当协议错误，只留诊断。
                self._remember_stderr(f"[stdout-noise] {text[:400]}")
                continue
            if isinstance(message, dict):
                self._dispatch(message)
        self._fail_pending(self._process_exited_error())

    def _stderr_loop(self) -> None:
        proc = self._proc
        if proc is None or proc.stderr is None:  # pragma: no cover
            return
        stream = proc.stderr
        while True:
            try:
                line = stream.readline()
            except (OSError, ValueError):
                break
            if not line:
                break
            self._remember_stderr(line.decode("utf-8", "replace").rstrip())

    def _remember_stderr(self, text: str) -> None:
        with self._state_lock:
            self._stderr_tail.append(text)

    def _mark_dead(self) -> None:
        """把客户端标记为不可用并确保子进程被回收（可在 reader 线程里安全调用）。"""
        with self._state_lock:
            self._closed = True
        proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except OSError:  # pragma: no cover - 进程可能刚好自己退了
                pass
            try:
                proc.wait(timeout=2.0)
            except Exception:  # pragma: no cover
                pass

    def _process_exited_error(self) -> MCPProcessExited:
        tail = self.stderr_tail.strip()
        code = self._proc.returncode if self._proc is not None else None
        message = f"MCP Server「{self.name}」在响应前退出（exit={code}）"
        # 进程已经没了：立刻标记关闭，否则 is_running() 会在回收前返回 True
        # （CI 上比本机快，实测会偶发「进程已死但 is_running 仍为真」）。
        # 注意不能直接调 close()：本函数可能在 reader 线程里被调用，close() 会 join 自己。
        self._mark_dead()
        return MCPProcessExited(
            message,
            hint=(tail[-800:] if tail else "server 未输出 stderr；可用配置中心查看诊断"),
        )

    def _dispatch(self, message: dict[str, Any]) -> None:
        if "id" in message and "method" in message:
            # server → client 请求（如 sampling / roots）：明确拒绝，避免对方干等。
            self._write_message(
                {
                    "jsonrpc": "2.0",
                    "id": message["id"],
                    "error": {"code": -32601, "message": "Method not supported by Dev Swarm"},
                }
            )
            return
        if "id" not in message:
            return  # 通知（logging 等）直接忽略
        with self._state_lock:
            waiter = self._pending.get(message["id"])
        if waiter is not None:
            waiter.put(message)

    def _fail_pending(self, error: MCPClientError) -> None:
        with self._state_lock:
            waiters = list(self._pending.values())
        for waiter in waiters:
            waiter.put(error)

    # ---- 请求 / 通知 ---------------------------------------------------
    def _write_message(self, payload: Mapping[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None:
            raise self._process_exited_error() if proc is not None else MCPProcessError(
                f"MCP Server「{self.name}」尚未启动"
            )
        data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"
        with self._write_lock:
            try:
                proc.stdin.write(data)
                proc.stdin.flush()
            except (BrokenPipeError, OSError, ValueError) as exc:
                raise self._process_exited_error() from exc

    def _notify(self, method: str, params: Mapping[str, Any] | None = None) -> None:
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = dict(params)
        self._write_message(payload)

    def _request(
        self, method: str, params: Mapping[str, Any] | None, *, timeout_s: float | None = None
    ) -> dict[str, Any]:
        if self._proc is None:
            raise MCPProcessError(f"MCP Server「{self.name}」尚未启动")
        if self._broken:
            raise MCPProtocolError(
                f"MCP Server「{self.name}」连接已在超时后失效",
                hint="请重新建立连接（重新连接测试）",
            )
        with self._state_lock:
            self._next_id += 1
            request_id = self._next_id
            waiter: queue.Queue[Any] = queue.Queue(maxsize=1)
            self._pending[request_id] = waiter

        payload: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            payload["params"] = dict(params)

        wait_s = timeout_s if timeout_s is not None else self.timeout_s
        try:
            self._write_message(payload)
            try:
                message = waiter.get(timeout=wait_s)
            except queue.Empty:
                with self._state_lock:
                    self._broken = True
                raise MCPTimeoutError(
                    f"MCP 请求超时（{method}，{wait_s:.1f}s）",
                    hint=f"server={self.name}；可调大超时或检查该 server 是否卡死",
                ) from None
        finally:
            with self._state_lock:
                self._pending.pop(request_id, None)

        if isinstance(message, MCPClientError):
            raise message
        if "error" in message:
            error = message.get("error")
            if isinstance(error, Mapping):
                raise MCPRPCError(
                    f"MCP Server 返回错误：{error.get('message') or '未知错误'}",
                    hint=f"code={error.get('code')}；server={self.name}",
                    rpc_code=error.get("code"),
                )
            raise MCPProtocolError(f"MCP 错误响应格式非法：{error!r}")
        result = message.get("result")
        if not isinstance(result, Mapping):
            raise MCPProtocolError(
                f"MCP 响应缺少 result 对象（{method}）",
                hint=f"server={self.name}；响应={str(message)[:300]}",
            )
        return dict(result)

    # ---- 业务 API ------------------------------------------------------
    def tools_list(self, *, refresh: bool = False) -> list[dict[str, Any]]:
        """``tools/list``（自动翻页）并缓存；缓存项保留完整 ``inputSchema``。"""
        if not refresh and self._tools_cache is not None:
            return copy.deepcopy(self._tools_cache)
        if not self._started:
            self.start()
        tools: list[dict[str, Any]] = []
        cursor: str | None = None
        seen_cursors: set[str] = set()
        while True:
            params: dict[str, Any] = {"cursor": cursor} if cursor else {}
            result = self._request("tools/list", params)
            self._list_calls += 1
            page = result.get("tools")
            if page is None:
                page = []
            if not isinstance(page, list):
                raise MCPProtocolError(
                    "tools/list 的 tools 字段必须是数组",
                    hint=f"server={self.name}",
                )
            for tool in page:
                if not isinstance(tool, Mapping):
                    continue
                item = dict(tool)
                item.setdefault("inputSchema", {"type": "object", "properties": {}})
                tools.append(item)
            next_cursor = result.get("nextCursor")
            if not isinstance(next_cursor, str) or not next_cursor:
                break
            if next_cursor in seen_cursors:
                break
            seen_cursors.add(next_cursor)
            cursor = next_cursor
        self._tools_cache = tools
        return copy.deepcopy(tools)

    def call_tool(
        self,
        tool_name: str,
        arguments: Mapping[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        """``tools/call``；``isError=true`` 抛 :class:`MCPToolError`（业务失败）。"""
        if not isinstance(tool_name, str) or not tool_name:
            raise MCPConfigError("tool_name 不能为空")
        if not self._started:
            self.start()
        result = self._request(
            "tools/call",
            {"name": tool_name, "arguments": dict(arguments or {})},
            timeout_s=timeout_s,
        )
        if result.get("isError"):
            content = result.get("content")
            text = _content_to_text(content)
            raise MCPToolError(
                f"MCP 工具「{tool_name}」返回错误：{text[:300]}",
                hint=f"server={self.name}",
                tool=tool_name,
                content=content,
            )
        return result

    def ping(self, *, timeout_s: float | None = None) -> dict[str, Any]:
        """MCP ``ping``（保活/延迟探测）。"""
        if not self._started:
            self.start()
        return self._request("ping", {}, timeout_s=timeout_s)


def _content_to_text(content: Any) -> str:
    """把 MCP content 数组压成单行文本（仅用于错误消息与 UI 摘要）。"""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return str(content)
    parts: list[str] = []
    for block in content:
        if isinstance(block, Mapping) and block.get("type") == "text":
            parts.append(str(block.get("text") or ""))
        else:
            parts.append(json.dumps(block, ensure_ascii=False) if isinstance(block, Mapping) else str(block))
    return " ".join(parts).strip()


# ---------------------------------------------------------------------------
# 连接测试（REST / 一键安装共用）
# ---------------------------------------------------------------------------


def probe_server(
    record: Mapping[str, Any],
    *,
    vault: SecretResolver | None = None,
    timeout_s: float = 20.0,
    env_override: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """真实拉起子进程跑 ``initialize + tools/list``，返回工具数与延迟。

    永不抛异常：失败结果同样是结构化字典（REST 直接返回给 UI 做诊断）。
    ``env_override`` 只用于“保存前试跑”（安装向导填了还没入库的明文 env）。
    """
    server_id = str(record.get("id") or "")
    started = time.perf_counter()
    client: MCPClient | None = None
    try:
        client = MCPClient.from_record(
            record, vault=vault, timeout_s=timeout_s, extra_env=env_override
        )
        client.start()
        tools = client.tools_list()
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        return {
            "ok": True,
            "server_id": server_id,
            "tool_count": len(tools),
            "tools": tools,
            "tool_names": [str(tool.get("name") or "") for tool in tools],
            "latency_ms": elapsed_ms,
            "protocol_version": client.negotiated_version,
            "server_info": client.server_info,
            "error_code": "",
            "message": "",
            "hint": "",
        }
    except MCPClientError as exc:
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        return {
            "ok": False,
            "server_id": server_id,
            "tool_count": 0,
            "tools": [],
            "tool_names": [],
            "latency_ms": elapsed_ms,
            "protocol_version": "",
            "server_info": {},
            "error_code": exc.code,
            "message": exc.message,
            "hint": exc.hint,
        }
    except Exception as exc:  # noqa: BLE001 - 探测接口绝不把 500 抛给 UI
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        return {
            "ok": False,
            "server_id": server_id,
            "tool_count": 0,
            "tools": [],
            "tool_names": [],
            "latency_ms": elapsed_ms,
            "protocol_version": "",
            "server_info": {},
            "error_code": "MCP_PROBE_FAILED",
            "message": f"{type(exc).__name__}: {exc}",
            "hint": (client.stderr_tail[-800:] if client is not None else ""),
        }
    finally:
        if client is not None:
            client.close()


def list_tools_via_subprocess(
    command: str,
    args: Iterable[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    name: str = "probe",
) -> list[dict[str, Any]]:
    """便捷入口：起一个临时 server 拿工具列表（调用方负责捕获异常）。"""
    with MCPClient(name, command, args, env=env, timeout_s=timeout_s) as client:
        return client.tools_list()
