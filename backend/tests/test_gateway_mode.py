"""网关模式（``koven serve``）验收：环境契约、state.json 落盘、真实服务鉴权。

对应用户架构决定「CLI/引擎是主产物，桌面只是壳」：Linux 只跑无握手网关，
桌面（含远程）通过 HTTP+Bearer 连它。本文件锁住三条安全/可观测契约：

1. **非回环监听必须有 token**：``DEV_SWARM_HOST=0.0.0.0`` 且无 token ⇒ ``SystemExit``，
   绝不裸奔；
2. ``gateway/state.json`` 供 ``koven status`` / 桌面读取运行态：pid/port/host/version
   正确，且**任何形式的 token 都不落盘**；
3. 真实 ``python -m dev_swarm.server_main`` 网关进程：health 免鉴权 200，
   不带 token 的 ``/api/v1/projects`` 必须 401（fail closed），带 token 才 200。

测试只新建本文件，不改产品代码；所有临时数据走 ``tmp_path``，子进程在 ``finally``
里 terminate/kill，不留残留。
"""

from __future__ import annotations

import ctypes
import json
import os
import queue
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest

from dev_swarm import server_main

BACKEND_ROOT = Path(__file__).resolve().parents[1]

#: 32 hex 字符（16 字节）token，与设计文档「32B hex 族」同形；网关模式不校验长度，
#: 但用真随机形态避免和断言文本撞车。
TOKEN = "9f2c7a1b" * 4
OTHER_TOKEN = "deadbeef" * 4

GATEWAY_ENV_KEYS = (
    "DEV_SWARM_GATEWAY",
    "DEV_SWARM_HOST",
    "DEV_SWARM_PORT",
    "DEV_SWARM_TOKEN",
    "DEV_SWARM_TOKEN_FILE",
)

STARTUP_TIMEOUT_S = 25.0
HTTP_TIMEOUT_S = 10.0


def _clear_gateway_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """把网关相关环境变量清空，避免宿主机/其他用例的取值渗进来。"""
    for key in GATEWAY_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


def _free_loopback_port() -> int:
    """向内核要一个当前空闲的 127.0.0.1 端口（bind 0 → getsockname → close）。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _child_env(home: Path, token: str, port: int) -> dict[str, str]:
    env = dict(os.environ)
    parts = [str(BACKEND_ROOT)]
    if env.get("PYTHONPATH"):
        parts.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(parts)
    env["PYTHONUNBUFFERED"] = "1"
    env["DEV_SWARM_HOME"] = str(home)
    env["DEV_SWARM_GATEWAY"] = "1"
    env["DEV_SWARM_HOST"] = "127.0.0.1"
    env["DEV_SWARM_PORT"] = str(port)
    env["DEV_SWARM_TOKEN"] = token
    env.pop("DEV_SWARM_TOKEN_FILE", None)
    return env


def _pid_alive(pid: int) -> bool:
    """判活：Windows 用 OpenProcess + STILL_ACTIVE，其他平台用 kill(pid, 0)。"""
    if sys.platform != "win32":  # pragma: no cover - 本仓验收机是 Windows
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True

    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    try:
        exit_code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
            return False
        return exit_code.value == 259  # STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


class _GatewayProcess:
    """带超时的网关子进程包装：后台泵 stdout/stderr，收尾必杀。

    注意：Windows venv 的 ``Scripts/python.exe`` 是 venvlauncher 重定向器，它会把
    真正的解释器作为**子进程**启动，所以 ``Popen.pid`` 不等于服务 reported pid。
    因此收尾必须按 ``GATEWAY`` 行里的 pid 杀进程树（taskkill /T /F），否则会留下
    一个仍在监听端口的孤儿进程。
    """

    def __init__(self, home: Path, token: str, port: int) -> None:
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "dev_swarm.server_main"],
            cwd=str(BACKEND_ROOT),
            env=_child_env(home, token, port),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.service_pid: int | None = None
        self._stdout: "queue.Queue[bytes | None]" = queue.Queue()
        self._stderr: list[bytes] = []
        self._threads = [
            threading.Thread(target=self._pump_stdout, name="gateway-stdout", daemon=True),
            threading.Thread(target=self._pump_stderr, name="gateway-stderr", daemon=True),
        ]
        for thread in self._threads:
            thread.start()

    def _pump_stdout(self) -> None:
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            self._stdout.put(line)
        self._stdout.put(None)

    def _pump_stderr(self) -> None:
        assert self.proc.stderr is not None
        for line in self.proc.stderr:
            self._stderr.append(line)

    def stderr_text(self) -> str:
        return b"".join(self._stderr).decode("utf-8", "replace")

    def read_gateway_line(self, timeout: float = STARTUP_TIMEOUT_S) -> dict[str, object]:
        """阻塞等待 ``GATEWAY {...}`` 启动回执；期间其他 stdout 行忽略。"""
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AssertionError(
                    f"网关在 {timeout:.0f}s 内没有输出 GATEWAY 行\nstderr:\n{self.stderr_text()}"
                )
            try:
                raw = self._stdout.get(timeout=remaining)
            except queue.Empty:
                raise AssertionError(
                    f"网关在 {timeout:.0f}s 内没有输出 GATEWAY 行\nstderr:\n{self.stderr_text()}"
                ) from None
            if raw is None:
                raise AssertionError(
                    f"网关进程在输出 GATEWAY 行前就退出了 (exit={self.proc.poll()})\n"
                    f"stderr:\n{self.stderr_text()}"
                )
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            if line.startswith("GATEWAY "):
                payload = json.loads(line[len("GATEWAY ") :])
                assert isinstance(payload, dict)
                self.service_pid = int(payload["pid"])
                return payload

    def kill_and_reap(self) -> None:
        """先 terminate 启动器，再按 GATEWAY pid 杀进程树，最后断言零残留。"""
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10.0)
            except subprocess.TimeoutExpired:  # pragma: no cover - 兜底路径
                pass

        if self.service_pid is not None and _pid_alive(self.service_pid):
            if sys.platform == "win32":
                subprocess.run(
                    ["taskkill", "/PID", str(self.service_pid), "/T", "/F"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
            else:  # pragma: no cover - 本仓验收机是 Windows
                try:
                    os.kill(self.service_pid, signal.SIGKILL)
                except OSError:
                    pass
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline and _pid_alive(self.service_pid):
                time.sleep(0.05)

        if self.proc.poll() is None:  # pragma: no cover - 兜底路径
            self.proc.kill()
            try:
                self.proc.wait(timeout=5.0)
            except subprocess.TimeoutExpired:  # pragma: no cover
                pass

        for thread in self._threads:
            thread.join(timeout=2.0)
        for stream in (self.proc.stdout, self.proc.stderr):
            if stream is not None and not stream.closed:
                try:
                    stream.close()
                except OSError:  # pragma: no cover
                    pass
        assert self.proc.poll() is not None, "网关启动器进程残留未退出"
        assert self.service_pid is None or not _pid_alive(self.service_pid), (
            f"网关真实进程 {self.service_pid} 残留未退出"
        )


# ---------------------------------------------------------------------------
# 1. _gateway_env()：环境契约（纯函数，不起进程）
# ---------------------------------------------------------------------------


def test_gateway_env_defaults_to_sidecar_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    """未设置 DEV_SWARM_GATEWAY ⇒ None，走原有 stdin 握手 sidecar 路径。"""
    _clear_gateway_env(monkeypatch)
    assert server_main._gateway_env() is None

    # 只有非真值也不算网关模式（避免 "0"/"false" 被误判）。
    monkeypatch.setenv("DEV_SWARM_GATEWAY", "0")
    assert server_main._gateway_env() is None


def test_gateway_env_non_loopback_without_token_refuses_to_start(monkeypatch: pytest.MonkeyPatch) -> None:
    """对外监听（0.0.0.0）且无 token ⇒ SystemExit，绝不裸奔。"""
    _clear_gateway_env(monkeypatch)
    monkeypatch.setenv("DEV_SWARM_GATEWAY", "1")
    monkeypatch.setenv("DEV_SWARM_HOST", "0.0.0.0")
    monkeypatch.setenv("DEV_SWARM_PORT", "8765")

    with pytest.raises(SystemExit) as excinfo:
        server_main._gateway_env()

    message = str(excinfo.value)
    assert "token" in message, f"拒启原因应提示缺 token，实际: {message!r}"


def test_gateway_env_loopback_without_token_returns_empty_token(monkeypatch: pytest.MonkeyPatch) -> None:
    """回环监听允许无 token：返回 (127.0.0.1, 0, '')，由鉴权中间件 fail closed。"""
    _clear_gateway_env(monkeypatch)
    monkeypatch.setenv("DEV_SWARM_GATEWAY", "1")
    monkeypatch.delenv("DEV_SWARM_HOST", raising=False)
    monkeypatch.delenv("DEV_SWARM_PORT", raising=False)

    assert server_main._gateway_env() == ("127.0.0.1", 0, "")

    monkeypatch.setenv("DEV_SWARM_HOST", "127.0.0.1")
    monkeypatch.setenv("DEV_SWARM_PORT", "0")
    assert server_main._gateway_env() == ("127.0.0.1", 0, "")


def test_gateway_env_reads_token_from_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """DEV_SWARM_TOKEN_FILE：读文件并 strip（文件常带换行），token 不落 argv/env 值。"""
    _clear_gateway_env(monkeypatch)
    token_file = tmp_path / "gateway-token"
    token_file.write_text(f"  {TOKEN}\n", encoding="utf-8")

    monkeypatch.setenv("DEV_SWARM_GATEWAY", "1")
    monkeypatch.setenv("DEV_SWARM_HOST", "0.0.0.0")
    monkeypatch.setenv("DEV_SWARM_TOKEN_FILE", str(token_file))

    assert server_main._gateway_env() == ("0.0.0.0", 0, TOKEN)

    # 显式 DEV_SWARM_TOKEN 优先于文件（容器里注入的密钥不被旧文件覆盖）。
    monkeypatch.setenv("DEV_SWARM_TOKEN", OTHER_TOKEN)
    assert server_main._gateway_env() == ("0.0.0.0", 0, OTHER_TOKEN)


# ---------------------------------------------------------------------------
# 2. state.json：落盘字段与「token 绝不落盘」
# ---------------------------------------------------------------------------


def test_write_gateway_state_records_runtime_without_token(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("DEV_SWARM_HOME", str(tmp_path))

    server_main._write_gateway_state("0.0.0.0", 4321, True)

    state_path = tmp_path / "gateway" / "state.json"
    assert state_path.is_file(), "网关模式启动后必须写 gateway/state.json"

    raw_text = state_path.read_text(encoding="utf-8")
    state = json.loads(raw_text)
    assert state["pid"] == os.getpid()
    assert state["port"] == 4321
    assert state["host"] == "0.0.0.0"
    assert state["kind"] == "koven-gateway"
    assert state["version"] == server_main.APP_VERSION
    assert isinstance(state["started_at"], (int, float))
    assert state["token_set"] is True

    # 密钥边界：没有名为 token 的字段，也没有 token 值（state.json 是明文可读文件）。
    assert "token" not in state
    assert TOKEN not in raw_text
    assert OTHER_TOKEN not in raw_text


def test_clear_gateway_state_removes_file_and_is_idempotent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("DEV_SWARM_HOME", str(tmp_path))
    state_path = tmp_path / "gateway" / "state.json"

    server_main._write_gateway_state("127.0.0.1", 4322, False)
    assert state_path.is_file()

    server_main._clear_gateway_state()
    assert not state_path.exists(), "网关退出后必须删除 state.json，避免残留假状态"

    # 再清一次不抛（退出路径可能重复调用）。
    server_main._clear_gateway_state()
    assert not state_path.exists()


# ---------------------------------------------------------------------------
# 3. 真实网关进程：health 免鉴权 200、无 token 401、带 token 200
# ---------------------------------------------------------------------------


def test_real_gateway_serves_health_and_enforces_bearer_token(tmp_path: Path) -> None:
    port = _free_loopback_port()
    gateway = _GatewayProcess(tmp_path, TOKEN, port)
    try:
        payload = gateway.read_gateway_line()
        reported_pid = gateway.service_pid
        assert reported_pid is not None
        assert payload["port"] == port
        assert payload["host"] == "127.0.0.1"
        assert payload["pid"] == reported_pid
        assert gateway.proc.poll() is None, f"网关启动后立即退出\nstderr:\n{gateway.stderr_text()}"

        # 启动即落盘运行态，且文件里没有 token。
        state_path = tmp_path / "gateway" / "state.json"
        assert state_path.is_file()
        state_text = state_path.read_text(encoding="utf-8")
        state = json.loads(state_text)
        assert state["pid"] == reported_pid
        assert state["port"] == port
        assert TOKEN not in state_text

        base = f"http://127.0.0.1:{port}"
        with httpx.Client(trust_env=False, timeout=HTTP_TIMEOUT_S) as client:
            health = client.get(f"{base}/api/v1/health")
            assert health.status_code == 200
            body = health.json()
            assert body["status"] == "ok"
            assert body["pid"] == reported_pid

            # 不带 token：鉴权中间件 fail closed。
            unauthenticated = client.get(f"{base}/api/v1/projects")
            assert unauthenticated.status_code == 401, (
                f"无 token 访问 /api/v1/projects 必须 401，实际 {unauthenticated.status_code}"
            )

            # 带正确 token：放行，证明 token 确实从 env 进了鉴权层。
            authorized = client.get(
                f"{base}/api/v1/projects",
                headers={"Authorization": f"Bearer {TOKEN}"},
            )
            assert authorized.status_code == 200, (
                f"带正确 Bearer token 必须 200，实际 {authorized.status_code}: {authorized.text[:200]}"
            )
            assert isinstance(authorized.json(), list)
    finally:
        gateway.kill_and_reap()
