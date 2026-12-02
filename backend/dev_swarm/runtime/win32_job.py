"""Win32 Job Object 自监护封装（``JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE``）。

为什么需要：Electron 主进程若被任务管理器强杀或崩溃，Python Sidecar 以及它派生
的所有子进程（``git`` / ``pytest`` / stdio MCP）必须一起消失，否则端口被占、
worktree 文件被锁。做法是把 Sidecar 自身 assign 进一个带
``JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`` 的 Job Object：Job 句柄随进程句柄表关闭
（即进程死亡）时，内核负责终止 Job 内所有进程。

非 Windows 平台（CI / 单测）降级为 no-op：``is_supported()`` 返回 ``False``，
``create_kill_on_close_job()`` 返回 ``None``，``assign_current_process()`` 返回
``False``，不抛异常、不改变进程行为。

实现只用 stdlib ``ctypes``，不引入 ``pywin32`` / ``win32-job`` 等原生扩展。

分层：``runtime`` 层（见 docs/ARCHITECTURE.md §2），只依赖 stdlib。
"""

from __future__ import annotations

import ctypes
import sys
from typing import Optional

_IS_WINDOWS = sys.platform == "win32"

# Win32 常量（winnt.h）
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JobObjectExtendedLimitInformation = 9

_JOB_HANDLE: Optional[int] = None
_kernel32: Optional["ctypes.WinDLL"] = None

if _IS_WINDOWS:  # pragma: no cover - 平台分支，仅 Windows 解释
    from ctypes import wintypes

    class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", wintypes.LARGE_INTEGER),
            ("PerJobUserTimeLimit", wintypes.LARGE_INTEGER),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),  # ULONG_PTR
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _IO_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_ulonglong),
            ("WriteOperationCount", ctypes.c_ulonglong),
            ("OtherOperationCount", ctypes.c_ulonglong),
            ("ReadTransferCount", ctypes.c_ulonglong),
            ("WriteTransferCount", ctypes.c_ulonglong),
            ("OtherTransferCount", ctypes.c_ulonglong),
        ]

    class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
            ("IoInfo", _IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]


def _kernel32_dll() -> "ctypes.WinDLL":
    """惰性加载并固定 kernel32 的函数签名（HANDLE 在 64 位下不能按 int 截断）。"""
    global _kernel32
    if _kernel32 is None:  # pragma: no cover - 仅 Windows
        from ctypes import wintypes

        dll = ctypes.WinDLL("kernel32", use_last_error=True)
        dll.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
        dll.CreateJobObjectW.restype = wintypes.HANDLE
        dll.SetInformationJobObject.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            wintypes.LPVOID,
            wintypes.DWORD,
        ]
        dll.SetInformationJobObject.restype = wintypes.BOOL
        dll.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        dll.AssignProcessToJobObject.restype = wintypes.BOOL
        dll.GetCurrentProcess.argtypes = []
        dll.GetCurrentProcess.restype = wintypes.HANDLE
        dll.CloseHandle.argtypes = [wintypes.HANDLE]
        dll.CloseHandle.restype = wintypes.BOOL
        _kernel32 = dll
    return _kernel32


def is_supported() -> bool:
    """当前平台是否支持 Job Object 自监护（仅 Windows 为 True）。"""
    return _IS_WINDOWS


def create_kill_on_close_job(job_name: str | None = None) -> int | None:
    """创建 ``KILL_ON_JOB_CLOSE`` 的匿名 Job Object，返回内核句柄。

    非 Windows：返回 ``None``（no-op，降级不报错）。
    Windows 调用失败：抛 ``OSError``，由调用方决定是否带病继续启动。
    句柄保存在模块全局，进程存活期间一直有效——句柄一旦被关闭，Job 内的进程
    （包括本进程）会被内核立即终止。
    """
    global _JOB_HANDLE
    if not _IS_WINDOWS:
        return None

    kernel32 = _kernel32_dll()
    from ctypes import wintypes

    handle = kernel32.CreateJobObjectW(None, job_name)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())

    info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not kernel32.SetInformationJobObject(
        handle,
        JobObjectExtendedLimitInformation,
        ctypes.byref(info),
        ctypes.sizeof(_JOBOBJECT_EXTENDED_LIMIT_INFORMATION),
    ):
        err = ctypes.get_last_error()
        kernel32.CloseHandle(wintypes.HANDLE(handle))
        raise ctypes.WinError(err)

    _JOB_HANDLE = int(handle)
    return _JOB_HANDLE


def assign_current_process(job: int | None = None) -> bool:
    """把当前进程 assign 进 Job Object；默认使用 :func:`create_kill_on_close_job` 的句柄。

    非 Windows：返回 ``False``（no-op）。Windows 调用失败：抛 ``OSError``。
    """
    if not _IS_WINDOWS:
        return False

    handle = job if job is not None else _JOB_HANDLE
    if not handle:
        return False

    kernel32 = _kernel32_dll()
    if not kernel32.AssignProcessToJobObject(handle, kernel32.GetCurrentProcess()):
        raise ctypes.WinError(ctypes.get_last_error())
    return True


def enable_self_protection() -> bool:
    """便捷组合：建 Job 并把自己 assign 进去。成功返回 True，非 Windows 返回 False。"""
    handle = create_kill_on_close_job()
    if handle is None:
        return False
    return assign_current_process(handle)
