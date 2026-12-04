"""Dev Swarm Desktop Sidecar 进程入口（P1-01）。

两种模式（按显式程度排序）：

1. **stdio 握手模式**（``koven serve --stdio-handshake`` / ``python -m
   dev_swarm.server_main --stdio-handshake``）：桌面壳的私有入口。从 ``stdin``
   读**一行**触发（空行，或带可选 ``token`` / ``parent_pid`` 的 JSON 对象），
   起服务后在 ``stdout`` 打一行 ``READY {"port":..., "token":..., "version":...,
   "api":1, "capabilities":[...]}``；**不写** ``gateway/state.json``。
2. **兼容模式**（无参数）：老安装包里的冻结 sidecar 走这里，行为保持不变——
   从 ``stdin`` 阻塞读一行 JSON 握手 ``{"token": "<hex>", "parent_pid": <int>}``，
   10s 未收到即 exit 2。密钥只走 stdin——**绝不经环境变量/命令行参数**，也绝不落盘。
3. ``DEV_SWARM_GATEWAY`` 环境变量存在时进入常驻网关模式（``koven serve`` 用），
   显式 host/port + 固定 token，并维护 ``gateway/state.json``。

启动序列（顺序即安全边界，任何一步失败都必须**明确退出码**退出）：

1. 握手（见上）；密钥只走内存。
2. Windows 下创建带 ``JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`` 的 Job Object 并把自身
   assign 进去；父进程被强杀时内核连带清掉本进程及全部子进程（git/pytest/MCP）。
3. ``socket.bind((HOST, 0))`` 拿到内核分配的真实空闲端口，**同一个监听 socket
   直接交给 uvicorn**（``server.run(sockets=[sock])``），不存在“探测-关闭-重启”的
   TOCTOU 竞态窗口。
4. uvicorn 报告 started 后向 stdout 刷出单行 ``READY {...}``。
5. 守护线程持续监测 ``stdin`` EOF 与 ``parent_pid`` 退出，任一发生即置
   ``server.should_exit`` 优雅停机。

退出码：``0`` 自监护正常停机；``2`` 握手失败/超时，或开发态在仓库内共用安装家目录被拒；
``3`` uvicorn 启动失败；``4`` 端口绑定失败。
"""

from __future__ import annotations

import asyncio
import ctypes
import json
import os
import secrets
import socket
import string
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

import uvicorn


from dev_swarm.api.app import APP_VERSION, create_app
from dev_swarm.runtime import handshake as handshake_state
from dev_swarm.runtime import win32_job

HOST = "127.0.0.1"

#: stdio 握手模式的 API 契约版本（壳据此判断「引擎过旧/桌面过旧」，split §3.3）。
STDIO_API_VERSION = 1

#: 握手超时（秒）。超时即 exit 2，绝不无限等待一个已经死掉的父进程。
HANDSHAKE_TIMEOUT_S = 10.0
#: uvicorn 启动完成的等待上限（导入 FastAPI/uvicorn 后正常 < 1s）。
STARTUP_TIMEOUT_S = 15.0
#: 优雅停机等待在途请求的上限（秒），保证 EOF 后进程能在 2s 量级退出。
GRACEFUL_SHUTDOWN_TIMEOUT_S = 2
#: 守护线程轮询 stdin/parent 的间隔（秒）。
WATCH_INTERVAL_S = 0.2

EXIT_OK = 0
EXIT_HANDSHAKE_FAILED = 2
EXIT_STARTUP_FAILED = 3
EXIT_BIND_FAILED = 4
#: ``config.yaml`` 语法错误：继续跑只会得到莫名其妙的行为，明确拒绝启动。
EXIT_CONFIG_FAILED = 5
#: 开发态在仓库内共用安装版家目录被拒（与握手失败同码 2：都是「启动被拒绝」）。
EXIT_SHARED_HOME = 2

#: 握手 token 的兼容镜像；**权威值**在 ``runtime.handshake``（P1-04 鉴权读它）。
HANDSHAKE_TOKEN: str | None = None

#: token 至少 16 字节（32 hex），与 01 §4.7 “32B hex” 契约一致。
_MIN_TOKEN_HEX_LEN = 32


def get_handshake_token() -> str | None:
    """返回本次进程握手得到的 Bearer token；未完成握手时为 ``None``。"""
    return handshake_state.get_handshake_token()


def _warn(message: str) -> None:
    print(f"[sidecar] {message}", file=sys.stderr, flush=True)


# ---------------------------------------------------------------------------
# 开发/发布隔离守卫（docs/DEV-VS-RELEASE.md §2）
#
# 判定与文案必须和 ``cli.shared_home_conflict`` / ``cli.shared_home_message`` 一致；
# 这里刻意重复实现而不是 import cli：sidecar 不能为了一个守卫把整条 CLI 依赖链
# （BatchRunner / orchestrator …）拖进进程，反向 import server_main 又会让 CLI
# 每次启动都加载 uvicorn+FastAPI。两边都只依赖标准库 + ``storage.paths``。
# ---------------------------------------------------------------------------

#: 关闭守卫的环境变量（只警告，不退出）。CI/打包验证用。
SHARED_HOME_ALLOW_ENV = "DEV_SWARM_ALLOW_SHARED_HOME"
#: 判定「在仓库内」的标记：两个目录都存在才算本仓库。
_REPO_MARKERS = (Path("backend") / "dev_swarm", Path("apps") / "desktop")


def _allow_shared_home() -> bool:
    return os.environ.get(SHARED_HOME_ALLOW_ENV, "").strip().lower() in {"1", "true", "yes", "on"}


def _find_repo_root(start: Path | None = None) -> Path | None:
    """从 ``start``（默认 cwd）向上找同时含两个仓库标记的目录。"""
    try:
        current = (Path(start) if start is not None else Path.cwd()).resolve()
    except OSError:  # pragma: no cover
        return None
    for candidate in (current, *current.parents):
        if all((candidate / marker).is_dir() for marker in _REPO_MARKERS):
            return candidate
    return None


def _platform_install_home() -> Path:
    """安装版默认家目录；与 ``storage.paths.default_home`` 的平台默认分支同一规则。"""
    local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app_data:
        return (Path(local_app_data) / "Koven").expanduser()
    xdg = os.environ.get("XDG_DATA_HOME", "").strip()
    if xdg:
        return (Path(xdg) / "Koven").expanduser()
    return (Path.home() / "AppData" / "Local" / "Koven").expanduser()


def shared_home_conflict(start: Path | None = None) -> tuple[Path, Path] | None:
    """命中守卫时返回 ``(repo_root, install_home)``；其它组合返回 ``None``。"""
    if os.environ.get("DEV_SWARM_HOME", "").strip():
        return None
    repo_root = _find_repo_root(start)
    if repo_root is None:
        return None
    from dev_swarm.storage.paths import default_home  # noqa: PLC0415 - 只有守卫需要

    home = default_home().expanduser()
    try:
        if home.resolve() != _platform_install_home().resolve():
            return None
    except OSError:  # pragma: no cover
        return None
    return repo_root, home


def shared_home_message(repo_root: Path, home: Path) -> str:
    """拒绝/警告文案（与 ``cli.shared_home_message`` 同一份措辞）。"""
    dev_home = repo_root / ".tmp" / "dev-home"
    return "\n".join(
        [
            "开发版与安装版会共用同一个数据家目录：",
            f"  仓库：{repo_root}",
            f"  安装版家目录：{home}（未设 DEV_SWARM_HOME 时的默认值）",
            f"  继续跑会打开 {home / 'db' / 'swarm.db'} 与 {home / 'config.yaml'}，污染安装版数据。",
            "改为隔离的开发家目录（推荐）：",
            f'  PowerShell：$env:DEV_SWARM_HOME = "{dev_home}"',
            f'  bash：      export DEV_SWARM_HOME="{dev_home}"',
            f"或在安装版目录（{home}）下运行安装版 koven。",
            f"确需共用安装家目录：设 {SHARED_HOME_ALLOW_ENV}=1（只警告，不退出）。",
        ]
    )


def enforce_shared_home_guard(start: Path | None = None) -> int | None:
    """命中返回 :data:`EXIT_SHARED_HOME`；放行返回 ``None``（允许变量下只警告）。"""
    conflict = shared_home_conflict(start)
    if conflict is None:
        return None
    repo_root, home = conflict
    message = shared_home_message(repo_root, home)
    if _allow_shared_home():
        _warn(
            f"警告：{SHARED_HOME_ALLOW_ENV} 已设置，仅警告继续（共用安装版家目录）。\n{message}"
        )
        return None
    _warn(f"错误：拒绝启动（exit 2），避免开发版污染安装版数据。\n{message}")
    return EXIT_SHARED_HOME



class HandshakeError(ValueError):
    """握手行格式/取值不合法。"""


def _is_valid_token(token: str) -> bool:
    """token 必须是 >= 16 字节的偶数长度 hex（32 hex 起）。"""

    return (
        len(token) >= _MIN_TOKEN_HEX_LEN
        and len(token) % 2 == 0
        and all(c in string.hexdigits for c in token)
    )


def parse_handshake(raw: bytes) -> tuple[str, int]:
    """解析并校验兼容模式的握手行，返回 ``(token, parent_pid)``。"""
    try:
        payload: Any = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HandshakeError(f"handshake is not valid UTF-8 JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise HandshakeError("handshake must be a JSON object")
    token = payload.get("token")
    parent_pid = payload.get("parent_pid")
    if not isinstance(token, str) or not token:
        raise HandshakeError("handshake.token must be a non-empty string")
    if not _is_valid_token(token):
        raise HandshakeError("handshake.token must be an even-length hex string of >= 16 bytes")
    # bool 是 int 的子类，必须显式排除，避免 True 被当成 pid=1。
    if isinstance(parent_pid, bool) or not isinstance(parent_pid, int) or parent_pid <= 0:
        raise HandshakeError("handshake.parent_pid must be a positive integer")
    return token, parent_pid


def parse_stdio_request(raw: bytes) -> tuple[str | None, int | None]:
    """解析 ``serve --stdio-handshake`` 的触发行，返回 ``(token, parent_pid)``。

    与兼容模式的 ``parse_handshake`` 区别：触发行可以是**空行**（壳不提供任何
    东西，token 由子进程生成），JSON 里的 ``token`` / ``parent_pid`` 也都是可选的
    （壳可以选择用一次性 token、也可以不托管父进程）。

    但「给了就必须合法」：半截 token / 负数 pid 一律拒绝，避免壳把格式错误当成
    「引擎没起来」反复重启。
    """

    text = raw.decode("utf-8", errors="replace").strip()
    if not text:
        return None, None
    try:
        payload: Any = json.loads(text)
    except json.JSONDecodeError as exc:
        raise HandshakeError(f"stdio handshake 不是合法 JSON：{exc}") from exc
    if not isinstance(payload, dict):
        raise HandshakeError("stdio handshake 必须是 JSON 对象")
    token = payload.get("token")
    if token is not None:
        if not isinstance(token, str) or not token:
            raise HandshakeError("stdio handshake.token 必须是非空字符串")
        if not _is_valid_token(token):
            raise HandshakeError("stdio handshake.token 必须是 >= 16 字节的偶数长度 hex")
    parent_pid = payload.get("parent_pid")
    if parent_pid is not None:
        if isinstance(parent_pid, bool) or not isinstance(parent_pid, int) or parent_pid <= 0:
            raise HandshakeError("stdio handshake.parent_pid 必须是正整数")
    return token, parent_pid


class _StdinWatcher(threading.Thread):
    """后台线程：首行交给握手，之后一直阻塞到 stdin EOF。

    为什么用线程：Windows 的匿名管道不支持 ``select``，而 ``readline()`` 没有超时
    参数。线程 + ``Event`` 是唯一既能做 10s 超时、又能随后持续侦测 EOF 的方式。

    为什么用裸 ``os.read`` 而不是 ``sys.stdin.buffer``：CPython 解释器退出时会去
    关闭/刷新 ``BufferedReader``；若守护线程正阻塞在该对象的 ``readline()`` 里，
    就会持锁并与 finalizer 互死锁，触发 ``_enter_buffered_busy`` 致命错误。直接读
    fd 不持有任何 Python 侧缓冲锁，父进程关管道时安全返回 ``b""``。

    ``parser`` 是首行解析器：兼容模式用 ``parse_handshake``（token+pid 必填），
    stdio 模式用 ``parse_stdio_request``（都可选）；其余读/超时/EOF 逻辑共用。
    """

    def __init__(self, parser: Callable[[bytes], Any] = parse_handshake) -> None:
        super().__init__(name="sidecar-stdin-watcher", daemon=True)
        self._parser = parser
        try:
            self._fd: int | None = sys.stdin.fileno()
        except (AttributeError, OSError, ValueError):  # pragma: no cover - 无 stdin 的极端环境
            self._fd = None
        self.handshake_ready = threading.Event()
        self.eof = threading.Event()
        self.handshake: Any = None
        self.error: str | None = None

    def _read(self, size: int) -> bytes:
        assert self._fd is not None
        return os.read(self._fd, size)

    def run(self) -> None:  # pragma: no cover - 线程体，由集成测试覆盖
        if self._fd is None:
            self.error = "stdin is not available"
            self.handshake_ready.set()
            self.eof.set()
            return
        buf = b""
        try:
            while b"\n" not in buf:
                chunk = self._read(4096)
                if not chunk:
                    break
                buf += chunk
        except OSError as exc:
            self.error = f"failed to read handshake from stdin: {exc}"
            self.handshake_ready.set()
            self.eof.set()
            return
        line, newline, _tail = buf.partition(b"\n")
        if not newline:
            self.error = "stdin closed before handshake"
            self.handshake_ready.set()
            self.eof.set()
            return
        try:
            self.handshake = self._parser(line)
        except HandshakeError as exc:
            self.error = str(exc)
            self.handshake_ready.set()
            self.eof.set()
            return
        self.handshake_ready.set()
        # 父进程不会在握手后再写 stdin：这里阻塞直到管道被关闭/父进程死亡。
        try:
            while self._read(4096):
                pass
        except OSError:
            pass
        self.eof.set()


def _load_kernel32() -> "ctypes.WinDLL":
    from ctypes import wintypes

    dll = ctypes.WinDLL("kernel32", use_last_error=True)
    dll.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    dll.OpenProcess.restype = wintypes.HANDLE
    dll.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    dll.WaitForSingleObject.restype = wintypes.DWORD
    return dll


class _ParentMonitor:
    """父进程存活探测。

    Windows 上持有父进程的 ``SYNCHRONIZE`` 句柄：句柄指向进程对象本身，父进程退出
    后一定进入 signaled 状态，即使 pid 被系统复用也不会误判。非 Windows 退回
    ``os.kill(pid, 0)`` 轮询。
    """

    _PROCESS_SYNCHRONIZE = 0x00100000
    _WAIT_OBJECT_0 = 0x00000000
    _WAIT_TIMEOUT = 0x00000102
    _ERROR_ACCESS_DENIED = 5

    def __init__(self, pid: int) -> None:
        self._pid = pid
        self._handle: int | None = None
        self._open_error = 0
        self._kernel32 = None
        if sys.platform == "win32":
            self._kernel32 = _load_kernel32()
            self._try_open()

    @property
    def pid(self) -> int:
        return self._pid

    def _try_open(self) -> None:
        assert self._kernel32 is not None
        handle = self._kernel32.OpenProcess(self._PROCESS_SYNCHRONIZE, False, self._pid)
        if handle:
            self._handle = int(handle)
            self._open_error = 0
        else:
            self._open_error = ctypes.get_last_error()

    def alive(self) -> bool:
        if sys.platform != "win32":
            try:
                os.kill(self._pid, 0)
            except ProcessLookupError:
                return False
            except PermissionError:
                return True
            return True

        if self._handle is None:
            self._try_open()
            if self._handle is None:
                # 打不开且不是权限问题（ERROR_INVALID_PARAMETER=87 等）⇒ 进程已不存在。
                return self._open_error == self._ERROR_ACCESS_DENIED
        assert self._kernel32 is not None
        rc = int(self._kernel32.WaitForSingleObject(self._handle, 0))
        if rc == self._WAIT_TIMEOUT:
            return True
        if rc == self._WAIT_OBJECT_0:
            return False
        # WAIT_FAILED 等异常：丢弃句柄，下一轮重新 OpenProcess。
        self._handle = None
        self._open_error = 0
        return True


def _emit_ready(port: int, extra: dict[str, Any] | None = None) -> None:
    """向 stdout 刷出单行 READY 握手回执；``extra`` 追加版本/能力等字段。"""

    payload: dict[str, Any] = {"port": port, "pid": os.getpid()}
    if extra:
        payload.update(extra)
    sys.stdout.write(f"READY {json.dumps(payload, ensure_ascii=False)}\n")
    sys.stdout.flush()


class _Supervisor(threading.Thread):
    """等待 uvicorn started → 报 READY → 监测 stdin EOF / 父进程退出 → 优雅停机。"""

    def __init__(
        self,
        server: uvicorn.Server,
        port: int,
        stdin_watcher: _StdinWatcher,
        parent_pid: int | None,
        ready_extra: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(name="sidecar-supervisor", daemon=True)
        self._server = server
        self._port = port
        self._stdin = stdin_watcher
        # stdio 模式的 parent_pid 是可选的：没给就只靠 stdin EOF 判断父进程死亡。
        self._parent = _ParentMonitor(parent_pid) if parent_pid is not None else None
        self._ready_extra = dict(ready_extra or {})
        self._stop_event = threading.Event()
        self.ready_emitted = False
        self.startup_failed = False
        self.stop_reason: str | None = None

    def run(self) -> None:  # pragma: no cover - 线程体，由集成测试覆盖
        if not self._wait_started():
            self.startup_failed = True
            self._server.should_exit = True
            return
        _emit_ready(self._port, self._ready_extra)
        self.ready_emitted = True
        self.stop_reason = self._watch()
        self._server.should_exit = True

    def _wait_started(self) -> bool:
        deadline = time.monotonic() + STARTUP_TIMEOUT_S
        while time.monotonic() < deadline:
            if self._stop_event.is_set():
                return False
            if getattr(self._server, "started", False):
                return True
            time.sleep(0.01)
        _warn(f"uvicorn did not report started within {STARTUP_TIMEOUT_S:.0f}s")
        return False

    def _watch(self) -> str:
        while not self._stop_event.is_set():
            if self._stdin.eof.wait(WATCH_INTERVAL_S):
                _warn("stdin EOF detected, shutting down")
                return "stdin-eof"
            if self._parent is not None and not self._parent.alive():
                _warn(f"parent pid {self._parent.pid} exited, shutting down")
                return "parent-exit"
        return "supervisor-stop"

    def request_stop(self) -> None:
        """请求守护线程退出（幂等）。"""
        self._stop_event.set()


def _seed_user_config() -> None:
    """真实进程启动时把内置配置播种到用户目录（测试里 create_app 保持无副作用）。"""

    try:
        from dev_swarm.storage.seed import seed_user_config

        wrote = seed_user_config()
        if wrote:
            _warn(f"seeded user config: {', '.join(wrote)}")
    except Exception as exc:  # noqa: BLE001 - 播种失败不阻断启动
        _warn(f"seed user config failed: {exc}")


def _sidecar_app() -> Any:
    """构造 Sidecar 应用，并按需挂上协作板超时扫描。

    扫描默认开启（``DEV_SWARM_BOARD_TICK=0`` 可关）：不挂它的话 ``scan_overdue``
    就是死代码，超时消息永远不会升级给人。只在真实进程入口挂，测试里
    ``create_app`` 保持零副作用。
    """

    app = create_app()
    raw = str(os.environ.get("DEV_SWARM_BOARD_TICK", "1")).strip().lower()
    if raw in {"0", "false", "off", "no"}:
        _warn("board tick disabled by DEV_SWARM_BOARD_TICK")
        return app

    from dev_swarm.api.swarm_service import SwarmService
    from dev_swarm.runtime.board_tick import BoardTickLoop

    holder: dict[str, Any] = {}

    @app.on_event("startup")
    async def _start_board_tick() -> None:
        try:
            loop = BoardTickLoop(SwarmService.instance().db)
        except Exception as exc:  # noqa: BLE001 - 扫描起不来不能拖垮引擎
            _warn(f"board tick 未启动：{type(exc).__name__}: {exc}")
            return
        holder["task"] = asyncio.create_task(loop.run_forever(), name="board-tick")
        app.state.board_tick_task = holder["task"]

    @app.on_event("shutdown")
    async def _stop_board_tick() -> None:
        task = holder.get("task")
        if task is not None:
            task.cancel()

    return app


def _install_job_object() -> None:
    """Windows 自监护：父进程被强杀时连带清掉本进程树；失败只降级不阻断。"""

    if not win32_job.is_supported():
        _warn("win32 job object unsupported on this platform, continuing without it")
        return
    try:
        job = win32_job.create_kill_on_close_job()
        if job is None or not win32_job.assign_current_process(job):
            _warn("job object self-assign failed, process-tree cleanup degraded")
    except OSError as exc:
        _warn(f"job object unavailable ({exc}), process-tree cleanup degraded")


def _stdio_capabilities() -> list[str]:
    """READY 里报告的能力清单（壳按它隐藏不可用的 UI）。

    只报**真的存在**的东西：内置工具注册表、web 工具，以及装好并仍在盘上的
    浏览器运行时（``runtime/browser.json``）。探测失败就少报，不做乐观声明。
    """

    capabilities: list[str] = ["stdio-handshake", "http", "ws", "tools"]
    try:
        from dev_swarm.tools import web_tools  # noqa: PLC0415 - 只有该模式需要

        capabilities.extend(spec.name for spec in web_tools.SPECS)
    except Exception:  # noqa: BLE001 - 能力探测失败不能拖垮启动
        pass
    try:
        from dev_swarm.storage.paths import AppPaths  # noqa: PLC0415

        manifest = AppPaths(create=False).root / "runtime" / "browser.json"
        data = json.loads(manifest.read_text(encoding="utf-8"))
        if isinstance(data, dict) and Path(str(data.get("path") or "")).is_dir():
            capabilities.append("browser")
    except (OSError, UnicodeDecodeError, ValueError):
        pass
    return capabilities


def run_stdio_handshake(
    *, host: str = HOST, port: int = 0, token: str | None = None
) -> int:
    """``koven serve --stdio-handshake``：读一行触发 → 启服务 → 打一行 READY。

    与兼容模式（无参数）的差异：

    - 触发行可以是空行；JSON 里的 ``token`` / ``parent_pid`` 都是可选的；
    - READY 额外带 ``token`` / ``version`` / ``api`` / ``capabilities``，壳据此做
      版本漂移检查与能力开关；token 只走内存与这根管道，不落盘；
    - **不写** ``gateway/state.json``：这是壳的私有子进程，`koven status` 不应把它
      当成用户自己的网关。
    """

    if host not in {"127.0.0.1", "localhost", "::1"}:
        _warn(f"stdio handshake 只允许回环地址，拒绝 host={host!r}")
        return EXIT_HANDSHAKE_FAILED

    # 守卫必须在 ``_seed_user_config`` 之前：播种会往家目录写 config。
    blocked = enforce_shared_home_guard()
    if blocked is not None:
        return blocked

    _seed_user_config()

    watcher = _StdinWatcher(parser=parse_stdio_request)
    watcher.start()
    if not watcher.handshake_ready.wait(HANDSHAKE_TIMEOUT_S):
        _warn(f"stdio handshake 超时：{HANDSHAKE_TIMEOUT_S:.0f}s 内 stdin 没有触发行")
        return EXIT_HANDSHAKE_FAILED
    if watcher.error is not None or watcher.handshake is None:
        _warn(f"stdio handshake 被拒绝：{watcher.error}")
        return EXIT_HANDSHAKE_FAILED

    request_token, parent_pid = watcher.handshake
    # 优先级：stdin JSON 给的 token > CLI --token-file > 子进程生成的一次性 token。
    effective_token = request_token or token or secrets.token_hex(32)
    global HANDSHAKE_TOKEN
    HANDSHAKE_TOKEN = effective_token
    handshake_state.set_handshake_token(effective_token)

    _install_job_object()

    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    listener = socket.socket(family, socket.SOCK_STREAM)
    try:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind((host, port))
        listener.listen(128)
        bound_port = int(listener.getsockname()[1])
    except OSError as exc:
        listener.close()
        _warn(f"failed to bind {host}:{port}: {exc}")
        return EXIT_BIND_FAILED

    config = uvicorn.Config(
        _sidecar_app(),
        host=host,
        port=bound_port,
        workers=1,
        access_log=False,
        log_level="warning",
        timeout_graceful_shutdown=GRACEFUL_SHUTDOWN_TIMEOUT_S,
    )
    server = uvicorn.Server(config)
    supervisor = _Supervisor(
        server,
        bound_port,
        watcher,
        parent_pid,
        ready_extra={
            "token": effective_token,
            "version": APP_VERSION,
            "api": STDIO_API_VERSION,
            "capabilities": _stdio_capabilities(),
        },
    )
    supervisor.start()

    try:
        server.run(sockets=[listener])
    except OSError as exc:  # pragma: no cover - 端口已被占用等极端情况
        _warn(f"uvicorn failed to serve: {exc}")
        return EXIT_STARTUP_FAILED
    finally:
        supervisor.request_stop()
        supervisor.join(timeout=1.0)
        try:
            listener.close()
        except OSError:
            pass
        handshake_state.clear_handshake_token()

    if supervisor.startup_failed:
        return EXIT_STARTUP_FAILED
    _warn(f"stopped ({supervisor.stop_reason})")
    return EXIT_OK

def _bootstrap_runtime() -> Any | None:
    """按启动链装配 ``config.yaml`` / ``.env``：返回 :class:`AppConfig`，语法错返回 None。

    顺序（Koven 启动链卡片的契约）：家目录布局 → ``.env`` 白名单注入 → DPAPI 迁移
    （best-effort）→ ``config.yaml`` → ``AppConfig``。除 ``config.yaml`` 语法错外，
    任何一步失败都只打 warning，不阻断启动。
    """

    from dev_swarm.storage.app_config import ConfigError
    from dev_swarm.storage.bootstrap import bootstrap

    try:
        result = bootstrap(warn=lambda text: _warn(f"启动装配：{text}"))
    except ConfigError as exc:
        _warn(f"config.yaml 语法错误，拒绝启动（修正后重试）：{exc}")
        return None

    if result.created:
        _warn(f"初始化家目录：新建 {len(result.created)} 项（{', '.join(result.created)}）")
    env = result.env or {}
    if env.get("injected"):
        _warn(f"从 .env 注入 {len(env['injected'])} 个密钥环境变量")
    for warning in env.get("warnings") or []:
        _warn(f".env：{warning}")
    migration = result.migration or {}
    if migration.get("ok"):
        _warn(f"DPAPI 密钥迁移完成：{migration.get('migrated')} 条 → {migration.get('env_path')}")
    elif migration.get("skipped") not in (None, "env_exists", "no_dpapi"):
        _warn(f"DPAPI 密钥迁移跳过：{migration.get('skipped')}")
    return result.config


def _prime_service(config: Any) -> None:
    """把启动期 ``AppConfig`` 交给组合根（首次 ``instance()`` 消费），失败只告警。"""

    if config is None:
        return
    try:
        from dev_swarm.api.swarm_service import SwarmService

        SwarmService.configure(config)
    except Exception as exc:  # noqa: BLE001 - 配置注入失败不应阻断引擎
        _warn(f"注入 AppConfig 到组合根失败：{type(exc).__name__}: {exc}")


def _gateway_env() -> tuple[str, int, str] | None:
    """网关模式的环境契约（``koven serve`` 用）。返回 ``(host, port, token)`` 或 None。"""

    if os.environ.get("DEV_SWARM_GATEWAY", "").strip().lower() not in {"1", "true", "yes"}:
        return None
    host = os.environ.get("DEV_SWARM_HOST", "127.0.0.1").strip() or "127.0.0.1"
    raw_port = os.environ.get("DEV_SWARM_PORT", "0").strip() or "0"
    try:
        port = int(raw_port)
    except ValueError as exc:
        raise SystemExit(f"DEV_SWARM_PORT 不是整数：{raw_port}") from exc
    token = os.environ.get("DEV_SWARM_TOKEN", "").strip()
    if not token:
        token_file = os.environ.get("DEV_SWARM_TOKEN_FILE", "").strip()
        if token_file:
            try:
                token = Path(token_file).expanduser().read_text(encoding="utf-8").strip()
            except OSError as exc:
                raise SystemExit(f"读不到 token 文件：{exc}") from exc
    loopback = host in {"127.0.0.1", "localhost", "::1"}
    if not loopback and not token:
        # 对外监听必须带 token：宁可拒绝启动，也不裸奔。
        raise SystemExit("拒绝无 token 对外监听：请提供 --token-file 或 DEV_SWARM_TOKEN")
    return host, port, token


def _gateway_state_path() -> Path:
    from dev_swarm.storage.paths import AppPaths

    return AppPaths().root / "gateway" / "state.json"


def _write_gateway_state(host: str, port: int, token_set: bool) -> None:
    path = _gateway_state_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(
                {
                    "pid": os.getpid(),
                    "kind": "koven-gateway",
                    "host": host,
                    "port": port,
                    "token_set": token_set,
                    "started_at": time.time(),
                    "version": APP_VERSION,
                    "argv": sys.argv[:4],
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
    except OSError as exc:  # pragma: no cover - 状态文件写不了不影响服务
        _warn(f"gateway state 写入失败：{exc}")


def _clear_gateway_state() -> None:
    try:
        _gateway_state_path().unlink(missing_ok=True)
    except OSError:  # pragma: no cover
        pass


def _run_gateway(host: str, port: int, token: str, config: Any = None) -> int:
    """无 stdin 握手的常驻服务：显式 host/port + 固定 token，并维护 gateway/state.json。"""

    global HANDSHAKE_TOKEN
    HANDSHAKE_TOKEN = token
    if token:
        handshake_state.set_handshake_token(token)

    _prime_service(config)

    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind((host, port))
        listener.listen(128)
        bound_port = int(listener.getsockname()[1])
    except OSError as exc:
        listener.close()
        _warn(f"failed to bind {host}:{port}: {exc}")
        return EXIT_BIND_FAILED

    config = uvicorn.Config(
        _sidecar_app(),
        host=host,
        port=bound_port,
        workers=1,
        access_log=False,
        log_level="warning",
        timeout_graceful_shutdown=GRACEFUL_SHUTDOWN_TIMEOUT_S,
    )
    server = uvicorn.Server(config)
    _write_gateway_state(host, bound_port, bool(token))
    sys.stdout.write(f"GATEWAY {json.dumps({'host': host, 'port': bound_port, 'pid': os.getpid()})}\n")
    sys.stdout.flush()
    try:
        server.run(sockets=[listener])
    except OSError as exc:  # pragma: no cover
        _warn(f"uvicorn failed to serve: {exc}")
        return EXIT_STARTUP_FAILED
    finally:
        _clear_gateway_state()
        try:
            listener.close()
        except OSError:
            pass
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    """Sidecar 主入口；返回进程退出码。"""
    candidates = list(argv) if argv is not None else sys.argv
    # 显式开关优先于环境变量：壳用 `koven serve --stdio-handshake` 时不能再被
    # 用户 shell 里残留的 DEV_SWARM_GATEWAY 抢走。
    if "--stdio-handshake" in candidates:
        return run_stdio_handshake()

    # 开发/发布隔离守卫：在播种与启动装配之前拒绝「仓库内 + 未设 DEV_SWARM_HOME
    # + 目标是安装家目录」的组合（stdio 模式已在上面的入口里自己守过）。
    blocked = enforce_shared_home_guard()
    if blocked is not None:
        return blocked

    if argv and len(argv) > 1:
        _warn(f"ignoring unsupported argv: {argv[1:]} (secrets must come from stdin)")

    _seed_user_config()
    # 启动链：家目录 → .env → DPAPI 迁移 → config.yaml；语法错才拒绝启动。
    app_config = _bootstrap_runtime()
    if app_config is None:
        return EXIT_CONFIG_FAILED

    gateway_env = _gateway_env()
    if gateway_env is not None:
        return _run_gateway(*gateway_env, config=app_config)

    watcher = _StdinWatcher()
    watcher.start()
    if not watcher.handshake_ready.wait(HANDSHAKE_TIMEOUT_S):
        _warn(f"handshake timeout: no JSON line on stdin within {HANDSHAKE_TIMEOUT_S:.0f}s")
        return EXIT_HANDSHAKE_FAILED
    if watcher.error is not None or watcher.handshake is None:
        _warn(f"handshake rejected: {watcher.error}")
        return EXIT_HANDSHAKE_FAILED

    global HANDSHAKE_TOKEN
    HANDSHAKE_TOKEN, parent_pid = watcher.handshake
    # 写入 runtime 层唯一存放点，供 api 中间件做常量时间比对（仅内存）。
    handshake_state.set_handshake_token(HANDSHAKE_TOKEN)

    # ---- Win32 Job Object 自监护（失败降级但不阻断启动）----
    _install_job_object()

    # ---- 无竞态端口绑定：bind(port=0) 后把同一个监听 socket 交给 uvicorn ----
    _prime_service(app_config)
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        listener.bind((HOST, 0))
        listener.listen(128)
        port = int(listener.getsockname()[1])
    except OSError as exc:
        listener.close()
        _warn(f"failed to bind {HOST}:0: {exc}")
        return EXIT_BIND_FAILED

    config = uvicorn.Config(
        _sidecar_app(),
        host=HOST,
        port=port,
        workers=1,
        access_log=False,
        log_level="warning",
        timeout_graceful_shutdown=GRACEFUL_SHUTDOWN_TIMEOUT_S,
    )
    server = uvicorn.Server(config)
    supervisor = _Supervisor(server, port, watcher, parent_pid)
    supervisor.start()

    try:
        server.run(sockets=[listener])
    except OSError as exc:  # pragma: no cover - 端口已被占用等极端情况
        _warn(f"uvicorn failed to serve: {exc}")
        return EXIT_STARTUP_FAILED
    finally:
        supervisor.request_stop()
        supervisor.join(timeout=1.0)
        try:
            listener.close()
        except OSError:
            pass

    if supervisor.startup_failed:
        return EXIT_STARTUP_FAILED
    _warn(f"stopped ({supervisor.stop_reason})")
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
