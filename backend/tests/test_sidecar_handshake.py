"""P1-01 集成测试：真实子进程验证 Sidecar 握手、READY、自退出与零残留。

**不使用 mock**：每条用例都通过 ``python -m koven.server_main`` 拉起真进程，
经 ``stdin`` 写握手，再走真实 TCP 请求 ``/api/v1/health``。

覆盖的四条验收场景：

1. 握手 → ``READY`` 行 → ``GET /api/v1/health`` 200 且 pid 与子进程一致；
2. 不写 stdin → 10s 握手超时后以非零码退出（exit 2）；
3. 关闭 stdin（EOF）→ 2s 内优雅退出（exit 0）；
4. 握手传一个已退出进程的 pid（模拟父进程被强杀）→ 进程自行退出。

所有用例结束后由 fixture 断言 ``subprocess.poll() is not None``，确保没有残留
Python 子进程。
"""

from __future__ import annotations

from koven import __version__

import ctypes
import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest

BACKEND_ROOT = Path(__file__).resolve().parents[1]

#: 32 字节随机 token 的十六进制形态（64 hex）。
TOKEN = "9f2c" * 16

HEALTH_URL = "http://127.0.0.1:{port}/api/v1/health"

_STILL_ACTIVE = 259


def _child_env() -> dict[str, str]:
    """子进程环境：显式把本 worktree 的 backend 放到 sys.path 最前。"""
    env = dict(os.environ)
    parts = [str(BACKEND_ROOT)]
    if env.get("PYTHONPATH"):
        parts.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(parts)
    env["PYTHONUNBUFFERED"] = "1"
    return env


def _pid_alive(pid: int) -> bool:
    """按 pid 判断进程是否仍在运行（Windows 用 OpenProcess + STILL_ACTIVE）。"""
    if sys.platform != "win32":  # pragma: no cover - 本仓只在 Windows 验收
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
        return exit_code.value == _STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


class SidecarProcess:
    """真 Sidecar 子进程包装：非阻塞收集 stdout/stderr，带超时读取 READY。"""

    def __init__(self) -> None:
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "koven.server_main"],
            cwd=str(BACKEND_ROOT),
            env=_child_env(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.service_pid: int | None = None
        self._stdout: "queue.Queue[bytes | None]" = queue.Queue()
        self._stderr: list[bytes] = []
        self._lines: list[bytes] = []
        self._stdout_thread = threading.Thread(target=self._pump_stdout, name="sidecar-stdout", daemon=True)
        self._stderr_thread = threading.Thread(target=self._pump_stderr, name="sidecar-stderr", daemon=True)
        self._stdout_thread.start()
        self._stderr_thread.start()

    # ---- IO helpers -------------------------------------------------
    def _pump_stdout(self) -> None:
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            self._lines.append(line)
            self._stdout.put(line)
        self._stdout.put(None)

    def _pump_stderr(self) -> None:
        assert self.proc.stderr is not None
        for line in self.proc.stderr:
            self._stderr.append(line)

    def send_handshake(self, *, token: str = TOKEN, parent_pid: int | None = None, raw: bytes | None = None) -> None:
        assert self.proc.stdin is not None
        if raw is None:
            payload = {"token": token, "parent_pid": os.getpid() if parent_pid is None else parent_pid}
            raw = (json.dumps(payload) + "\n").encode("utf-8")
        self.proc.stdin.write(raw)
        self.proc.stdin.flush()

    def read_line(self, timeout: float = 20.0) -> str:
        try:
            raw = self._stdout.get(timeout=timeout)
        except queue.Empty:  # pragma: no cover - 失败路径
            raise AssertionError(f"sidecar 在 {timeout}s 内没有输出任何 stdout\nstderr:\n{self.stderr_text()}")
        if raw is None:  # pragma: no cover - 失败路径
            raise AssertionError(f"sidecar 在 READY 之前就关闭了 stdout\nstderr:\n{self.stderr_text()}")
        return raw.decode("utf-8", "replace").rstrip("\r\n")

    def read_ready(self, timeout: float = 20.0) -> dict[str, int]:
        line = self.read_line(timeout=timeout)
        assert line.startswith("READY "), f"期望 READY 行，实际: {line!r}\nstderr:\n{self.stderr_text()}"
        payload = json.loads(line[len("READY ") :])
        assert isinstance(payload, dict)
        self.service_pid = int(payload["pid"])
        return payload

    def stderr_text(self) -> str:
        return b"".join(self._stderr).decode("utf-8", "replace")

    def stdout_text(self) -> str:
        return b"".join(self._lines).decode("utf-8", "replace")

    # ---- lifecycle --------------------------------------------------
    def wait_exit(self, timeout: float) -> int:
        code = self.proc.wait(timeout=timeout)
        # 进程退出后等泵线程排空管道，避免断言读到半截输出。
        self._stdout_thread.join(timeout=2.0)
        self._stderr_thread.join(timeout=2.0)
        return code

    def _force_kill_tree(self) -> None:
        """兜底：先杀启动器，再按 READY pid 杀真实解释器（含其子进程树）。"""
        if self.proc.poll() is None:
            self.proc.kill()
            try:
                self.proc.wait(timeout=5.0)
            except subprocess.TimeoutExpired:  # pragma: no cover
                pass
        if self.service_pid is not None and _pid_alive(self.service_pid):
            subprocess.run(
                ["taskkill", "/PID", str(self.service_pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline and _pid_alive(self.service_pid):
                time.sleep(0.05)

    def kill_and_reap(self) -> None:
        # 先给优雅退出机会（关 stdin = EOF），再兜底杀进程树。
        if self.proc.stdin is not None and not self.proc.stdin.closed:
            try:
                self.proc.stdin.close()
            except OSError:  # pragma: no cover - 关闭已断开管道
                pass
        try:
            self.proc.wait(timeout=5.0)
        except subprocess.TimeoutExpired:
            pass
        self._force_kill_tree()

        for stream in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
            if stream is not None and not stream.closed:
                try:
                    stream.close()
                except OSError:  # pragma: no cover
                    pass

        # 零残留硬断言：启动器已回收，且真实解释器进程已消失。
        assert self.proc.poll() is not None, "Sidecar 启动器进程残留未退出"
        assert self.service_pid is None or not _pid_alive(self.service_pid), (
            f"Sidecar 真实进程 {self.service_pid} 残留未退出"
        )


@pytest.fixture
def sidecar_factory():
    created: list[SidecarProcess] = []

    def _make() -> SidecarProcess:
        sidecar = SidecarProcess()
        created.append(sidecar)
        return sidecar

    yield _make
    for sidecar in created:
        sidecar.kill_and_reap()


def test_handshake_ready_then_health_matches_pid(sidecar_factory) -> None:
    """场景 1：握手 → READY → 真实 HTTP 健康检查，READY pid == 健康检查 pid。"""
    sidecar = sidecar_factory()
    sidecar.send_handshake()

    ready = sidecar.read_ready()
    assert set(ready) == {"port", "pid"}, ready
    assert isinstance(ready["port"], int) and 0 < ready["port"] < 65536
    assert _pid_alive(ready["pid"]), f"READY 报告的 pid {ready['pid']} 不是存活进程"

    response = httpx.get(HEALTH_URL.format(port=ready["port"]), timeout=5.0)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok" and body["pid"] == ready["pid"] and body["version"] == __version__
    assert isinstance(body["web_ui"], bool)

    # 服务仍在运行（没有因为健康检查而误停）。
    assert sidecar.proc.poll() is None


def test_missing_handshake_times_out_with_nonzero_exit(sidecar_factory) -> None:
    """场景 2：不写 stdin，10s 握手超时后非零退出。"""
    sidecar = sidecar_factory()
    started = time.monotonic()
    code = sidecar.wait_exit(timeout=25.0)
    elapsed = time.monotonic() - started

    assert code == 2, f"握手超时应 exit 2，实际 {code}\nstderr:\n{sidecar.stderr_text()}"
    assert elapsed < 22.0, f"握手超时耗时 {elapsed:.2f}s，超出预算"
    assert "handshake timeout" in sidecar.stderr_text()
    assert sidecar.proc.poll() is not None


def test_stdin_eof_exits_within_two_seconds(sidecar_factory) -> None:
    """场景 3：父进程关闭 stdin → 2s 内优雅停机（exit 0）。"""
    sidecar = sidecar_factory()
    sidecar.send_handshake()
    ready = sidecar.read_ready()
    assert httpx.get(HEALTH_URL.format(port=ready["port"]), timeout=5.0).status_code == 200

    assert sidecar.proc.stdin is not None
    started = time.monotonic()
    sidecar.proc.stdin.close()  # EOF
    code = sidecar.wait_exit(timeout=2.0)
    elapsed = time.monotonic() - started

    assert code == 0, f"EOF 自退出应 exit 0，实际 {code}\nstderr:\n{sidecar.stderr_text()}"
    assert elapsed < 2.0, f"EOF 后耗时 {elapsed:.2f}s，应 < 2s"
    assert sidecar.proc.poll() is not None
    assert not _pid_alive(ready["pid"]), "EOF 后真实解释器进程仍在运行"


def test_dead_parent_pid_triggers_self_exit(sidecar_factory) -> None:
    """场景 4：父进程已被强杀（传已退出进程的 pid）→ Sidecar 自行退出。"""
    dead_parent = subprocess.Popen([sys.executable, "-c", "raise SystemExit(0)"])
    dead_parent.wait(timeout=10.0)
    assert dead_parent.poll() is not None

    sidecar = sidecar_factory()
    if dead_parent.pid == sidecar.proc.pid:  # pragma: no cover - 理论上的 pid 复用
        pytest.skip("pid 被 Sidecar 复用，无法构造“父进程已死”场景")

    sidecar.send_handshake(parent_pid=dead_parent.pid)
    code = sidecar.wait_exit(timeout=5.0)

    assert code == 0, f"父进程消失后应 exit 0，实际 {code}\nstderr:\n{sidecar.stderr_text()}"
    assert "exited" in sidecar.stderr_text()
    assert sidecar.proc.poll() is not None


def test_invalid_handshake_is_rejected(sidecar_factory) -> None:
    """握手校验：空 token / 非正 parent_pid 一律 exit 2，且绝不输出 READY。"""
    sidecar = sidecar_factory()
    sidecar.send_handshake(raw=b'{"token": "", "parent_pid": 123}\n')

    code = sidecar.wait_exit(timeout=10.0)
    assert code == 2, f"非法握手应 exit 2，实际 {code}\nstderr:\n{sidecar.stderr_text()}"
    assert "handshake rejected" in sidecar.stderr_text()
    assert "READY" not in sidecar.stdout_text(), "非法握手不得输出 READY"
    assert sidecar.proc.poll() is not None


#: 子进程脚本：建 Job → 把自己 assign 进 Job → 派生一个长睡子进程 → 立刻硬退出。
#: 进程消亡时 Job 句柄随之关闭，KILL_ON_JOB_CLOSE 应让长睡子进程一起被杀。
_JOB_PROBE_SCRIPT = """
import os
import subprocess
import sys
import time

sys.path.insert(0, {backend!r})
from koven.runtime import win32_job

assert win32_job.is_supported() is True, "is_supported() 应为 True"
assert win32_job.create_kill_on_close_job() is not None, "CreateJobObjectW 失败"
assert win32_job.assign_current_process() is True, "AssignProcessToJobObject 失败"
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
print("CHILD", child.pid, flush=True)
time.sleep(0.3)
os._exit(0)
"""


@pytest.mark.skipif(sys.platform != "win32", reason="Win32 Job Object 仅 Windows 可用")
def test_win32_job_kills_child_processes_when_owner_dies() -> None:
    """Job Object 实证：持有者进程死亡 → Job 内子进程被内核终止（零孤儿）。"""
    script = _JOB_PROBE_SCRIPT.format(backend=str(BACKEND_ROOT))
    probe = subprocess.Popen(
        [sys.executable, "-c", script],
        cwd=str(BACKEND_ROOT),
        env=_child_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    child_pid = -1
    try:
        line = (probe.stdout.readline() if probe.stdout else "").strip()
        assert line.startswith("CHILD "), f"探针未报告子进程 pid: {line!r}"
        child_pid = int(line.split()[1])
        assert _pid_alive(child_pid), "长睡子进程应处于存活状态"

        probe.wait(timeout=10.0)
    finally:
        if probe.poll() is None:  # pragma: no cover - 探针异常
            probe.kill()
            probe.wait(timeout=10.0)
        if child_pid > 0 and _pid_alive(child_pid):  # pragma: no cover - 兜底清理
            subprocess.run(
                ["taskkill", "/PID", str(child_pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and _pid_alive(child_pid):
        time.sleep(0.05)
    assert not _pid_alive(child_pid), f"Job 关闭后子进程 {child_pid} 仍在运行（孤儿进程）"

