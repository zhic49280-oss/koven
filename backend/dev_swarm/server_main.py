"""Dev Swarm Desktop Sidecar 进程入口（P1-01）。

启动序列（顺序即安全边界，任何一步失败都必须**明确退出码**退出）：

1. 从 ``stdin`` 阻塞读一行 JSON 握手 ``{"token": "<hex>", "parent_pid": <int>}``，
   10s 未收到即 exit 2。密钥只走 stdin——**绝不经环境变量/命令行参数**，也绝不落盘。
2. Windows 下创建带 ``JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`` 的 Job Object 并把自身
   assign 进去；父进程被强杀时内核连带清掉本进程及全部子进程（git/pytest/MCP）。
3. ``socket.bind(("127.0.0.1", 0))`` 拿到内核分配的真实空闲端口，**同一个监听 socket
   直接交给 uvicorn**（``server.run(sockets=[sock])``），不存在“探测-关闭-重启”的
   TOCTOU 竞态窗口。
4. uvicorn 报告 started 后向 stdout 刷出单行 ``READY {"port": <port>, "pid": <pid>}``。
5. 守护线程持续监测 ``stdin`` EOF 与 ``parent_pid`` 退出，任一发生即置
   ``server.should_exit`` 优雅停机。

退出码：``0`` 自监护正常停机；``2`` 握手失败/超时；``3`` uvicorn 启动失败；
``4`` 端口绑定失败。
"""

from __future__ import annotations

import ctypes
import json
import os
import socket
import string
import sys
import threading
import time
from pathlib import Path
from typing import Any

import uvicorn


from dev_swarm.api.app import APP_VERSION, create_app
from dev_swarm.runtime import handshake as handshake_state
from dev_swarm.runtime import win32_job

HOST = "127.0.0.1"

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

#: 握手 token 的兼容镜像；**权威值**在 ``runtime.handshake``（P1-04 鉴权读它）。
HANDSHAKE_TOKEN: str | None = None

#: token 至少 16 字节（32 hex），与 01 §4.7 “32B hex” 契约一致。
_MIN_TOKEN_HEX_LEN = 32


def get_handshake_token() -> str | None:
    """返回本次进程握手得到的 Bearer token；未完成握手时为 ``None``。"""
    return handshake_state.get_handshake_token()


def _warn(message: str) -> None:
    print(f"[sidecar] {message}", file=sys.stderr, flush=True)


class HandshakeError(ValueError):
    """握手行格式/取值不合法。"""


def parse_handshake(raw: bytes) -> tuple[str, int]:
    """解析并校验握手行，返回 ``(token, parent_pid)``。"""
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
    if len(token) < _MIN_TOKEN_HEX_LEN or len(token) % 2 or any(c not in string.hexdigits for c in token):
        raise HandshakeError("handshake.token must be an even-length hex string of >= 16 bytes")
    # bool 是 int 的子类，必须显式排除，避免 True 被当成 pid=1。
    if isinstance(parent_pid, bool) or not isinstance(parent_pid, int) or parent_pid <= 0:
        raise HandshakeError("handshake.parent_pid must be a positive integer")
    return token, parent_pid


class _StdinWatcher(threading.Thread):
    """后台线程：首行交给握手，之后一直阻塞到 stdin EOF。

    为什么用线程：Windows 的匿名管道不支持 ``select``，而 ``readline()`` 没有超时
    参数。线程 + ``Event`` 是唯一既能做 10s 超时、又能随后持续侦测 EOF 的方式。

    为什么用裸 ``os.read`` 而不是 ``sys.stdin.buffer``：CPython 解释器退出时会去
    关闭/刷新 ``BufferedReader``；若守护线程正阻塞在该对象的 ``readline()`` 里，
    就会持锁并与 finalizer 互死锁，触发 ``_enter_buffered_busy`` 致命错误。直接读
    fd 不持有任何 Python 侧缓冲锁，父进程关管道时安全返回 ``b""``。
    """

    def __init__(self) -> None:
        super().__init__(name="sidecar-stdin-watcher", daemon=True)
        try:
            self._fd: int | None = sys.stdin.fileno()
        except (AttributeError, OSError, ValueError):  # pragma: no cover - 无 stdin 的极端环境
            self._fd = None
        self.handshake_ready = threading.Event()
        self.eof = threading.Event()
        self.handshake: tuple[str, int] | None = None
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
            self.handshake = parse_handshake(line)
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


def _emit_ready(port: int) -> None:
    """向 stdout 刷出单行 READY 握手回执。"""
    payload = json.dumps({"port": port, "pid": os.getpid()})
    sys.stdout.write(f"READY {payload}\n")
    sys.stdout.flush()


class _Supervisor(threading.Thread):
    """等待 uvicorn started → 报 READY → 监测 stdin EOF / 父进程退出 → 优雅停机。"""

    def __init__(
        self,
        server: uvicorn.Server,
        port: int,
        stdin_watcher: _StdinWatcher,
        parent_pid: int,
    ) -> None:
        super().__init__(name="sidecar-supervisor", daemon=True)
        self._server = server
        self._port = port
        self._stdin = stdin_watcher
        self._parent = _ParentMonitor(parent_pid)
        self._stop_event = threading.Event()
        self.ready_emitted = False
        self.startup_failed = False
        self.stop_reason: str | None = None

    def run(self) -> None:  # pragma: no cover - 线程体，由集成测试覆盖
        if not self._wait_started():
            self.startup_failed = True
            self._server.should_exit = True
            return
        _emit_ready(self._port)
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
            if not self._parent.alive():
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


def _run_gateway(host: str, port: int, token: str) -> int:
    """无 stdin 握手的常驻服务：显式 host/port + 固定 token，并维护 gateway/state.json。"""

    global HANDSHAKE_TOKEN
    HANDSHAKE_TOKEN = token
    if token:
        handshake_state.set_handshake_token(token)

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
        create_app(),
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
    if argv and len(argv) > 1:
        _warn(f"ignoring unsupported argv: {argv[1:]} (secrets must come from stdin)")

    _seed_user_config()

    gateway_env = _gateway_env()
    if gateway_env is not None:
        return _run_gateway(*gateway_env)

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
    if win32_job.is_supported():
        try:
            job = win32_job.create_kill_on_close_job()
            if job is None or not win32_job.assign_current_process(job):
                _warn("job object self-assign failed, process-tree cleanup degraded")
        except OSError as exc:
            _warn(f"job object unavailable ({exc}), process-tree cleanup degraded")
    else:
        _warn("win32 job object unsupported on this platform, continuing without it")

    # ---- 无竞态端口绑定：bind(port=0) 后把同一个监听 socket 交给 uvicorn ----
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
        create_app(),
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
