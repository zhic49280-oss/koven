"""Windows DPAPI 凭据保险库（``providers`` 第 1 层，仅依赖 ``storage``）。

安全契约（05 P1-06 / 01 §4.8 / ARCHITECTURE §2）：

- **明文绝不落盘**：只有 ``CryptProtectData`` 产出的密文经 base64 编码后写入
  ``<root>/config/secrets.dpapi``；临时文件、日志、异常消息里都不出现密钥；
- **DPAPI 用户绑定**：``crypt32.CryptProtectData`` / ``CryptUnprotectData`` 一律传入
  ``CRYPTPROTECT_UI_FORBIDDEN = 0x01``，后台线程绝不触发系统弹窗卡死 Sidecar；
- **无内存泄漏**：输出 ``DATA_BLOB.pbData`` 由系统 ``LocalAlloc`` 分配，必须
  ``kernel32.LocalFree`` 释放；``finally`` 保证解密失败时同样释放；
- **原子替换**：同目录 ``tempfile.mkstemp`` + ``fsync`` + ``os.replace``，读者永远
  看到完整 JSON，绝不会读到半截密文库；
- **统一 ref 命名**：``cred:provider:<id>`` / ``cred:search:<id>`` /
  ``cred:mcp:<server>:<env>``，以及 OAuth 登录的 ``<provider>:<field>``
  （``nous:access_token`` / ``xai:refresh_token`` / ``openrouter:api_key`` 等），
  其它形态一律 ``ValueError``，防止任意键名写进库；
- :class:`MemoryVault` 只服务单测与非 Windows 降级，纯内存、**不落盘**。

分层约束：本模块只允许 import ``storage`` / ``schemas``（见 ARCHITECTURE §2.1），
因此不引入任何第三方加密库，DPAPI 全部通过标准库 ``ctypes`` 调用。
"""

from __future__ import annotations

import base64
import binascii
import ctypes
import json
import os
import re
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any, Final, Protocol, runtime_checkable

from ..storage.paths import AppPaths

__all__ = [
    "CRYPTPROTECT_UI_FORBIDDEN",
    "DpapiVault",
    "InvalidCredentialRef",
    "MemoryVault",
    "SECRETS_FILENAME",
    "SecretVault",
    "VaultDecryptError",
    "VaultError",
    "VaultUnsupportedError",
    "create_default_vault",
    "mask_secret",
    "validate_ref",
]

#: ``CryptProtectData`` / ``CryptUnprotectData`` 的强制标志：后台调用禁止任何 UI。
CRYPTPROTECT_UI_FORBIDDEN: Final[int] = 0x01
#: 密文库文件名（01 §4.8 目录树），固定不可由调用方改写。
SECRETS_FILENAME: Final[str] = "secrets.dpapi"
#: 文件格式版本，便于以后升级加密方案时迁移。
_FILE_VERSION: Final[int] = 1
#: 掩码阈值：不超过该长度时全部打星，避免短密钥被“前缀+后缀”还原。
_MASK_MIN_HIDDEN: Final[int] = 8

#: 允许的凭据引用族；分段字符集刻意收窄（无空白/控制符/冒号/斜杠）。
#: ``<provider>:<field>`` 是 OAuth 登录的专用族（字段名白名单固定），
#: 前缀来自 ``providers/oauth/registry.py``，不会变成任意键名入口。
_REF_PATTERN: Final = re.compile(
    r"^(?:"
    r"cred:(?:provider|search):[A-Za-z0-9][A-Za-z0-9_.\-]{0,127}"
    r"|"
    r"cred:mcp:[A-Za-z0-9][A-Za-z0-9_.\-]{0,63}:[A-Za-z0-9][A-Za-z0-9_.\-]{0,127}"
    r"|"
    r"[a-z][a-z0-9_.\-]{0,31}:(?:access_token|refresh_token|expires_at|api_key)"
    r")$"
)
_REF_MAX_LEN: Final[int] = 256


class VaultError(RuntimeError):
    """保险库运行时错误基类（消息中永远不包含密钥明文）。"""


class VaultUnsupportedError(VaultError):
    """当前平台/进程无法使用 Windows DPAPI（应降级到 :class:`MemoryVault`）。"""


class VaultDecryptError(VaultError):
    """密文无法解密：不属于当前 Windows 用户、被篡改或文件损坏。"""


class InvalidCredentialRef(ValueError):
    """凭据引用不符合 ``cred:...`` 统一命名。"""


# ---------------------------------------------------------------------------
# DPAPI：ctypes 绑定（仅 Windows；导入本模块在其它平台也必须成功）
# ---------------------------------------------------------------------------

_DATA_BLOB: Any = None
_CRYPT32: Any = None
_KERNEL32: Any = None
_DPAPI_LOAD_ERROR: str = ""


def _load_dpapi() -> None:
    """加载 ``crypt32`` / ``kernel32`` 并锁定函数签名（64 位下 restype 必须正确）。"""
    global _DATA_BLOB, _CRYPT32, _KERNEL32, _DPAPI_LOAD_ERROR

    if sys.platform != "win32":
        _DPAPI_LOAD_ERROR = f"非 Windows 平台（{sys.platform}）"
        return

    try:
        import ctypes.wintypes as wintypes

        class DATA_BLOB(ctypes.Structure):
            _fields_ = [
                ("cbData", wintypes.DWORD),
                ("pbData", ctypes.POINTER(ctypes.c_char)),
            ]

        crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        blob_ptr = ctypes.POINTER(DATA_BLOB)
        crypt32.CryptProtectData.argtypes = [
            blob_ptr,
            wintypes.LPCWSTR,
            blob_ptr,
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.DWORD,
            blob_ptr,
        ]
        crypt32.CryptProtectData.restype = wintypes.BOOL
        crypt32.CryptUnprotectData.argtypes = [
            blob_ptr,
            ctypes.POINTER(wintypes.LPWSTR),
            blob_ptr,
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.DWORD,
            blob_ptr,
        ]
        crypt32.CryptUnprotectData.restype = wintypes.BOOL
        # LocalFree 的 restype 必须是 void*：默认 c_int 会在 64 位下截断句柄。
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p

        _DATA_BLOB = DATA_BLOB
        _CRYPT32 = crypt32
        _KERNEL32 = kernel32
        _DPAPI_LOAD_ERROR = ""
    except (AttributeError, ImportError, OSError) as exc:  # pragma: no cover - 平台异常
        _DATA_BLOB = None
        _CRYPT32 = None
        _KERNEL32 = None
        _DPAPI_LOAD_ERROR = f"{type(exc).__name__}: {exc}"


_load_dpapi()


def _ensure_dpapi() -> None:
    if _CRYPT32 is None or _KERNEL32 is None or _DATA_BLOB is None:
        raise VaultUnsupportedError(f"Windows DPAPI 不可用：{_DPAPI_LOAD_ERROR or '未初始化'}")


def _as_blob(data: bytes) -> tuple[ctypes.Array[Any], Any]:
    """把 Python bytes 包成 ``DATA_BLOB``；返回 (保活 buffer, blob)。"""
    _ensure_dpapi()
    # 传入精确长度，create_string_buffer 不会额外写 NUL，避免密文长度漂移。
    buffer = ctypes.create_string_buffer(data, len(data))
    blob = _DATA_BLOB(
        cbData=len(data),
        pbData=ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)),
    )
    return buffer, blob


def _free_local(pointer: Any) -> None:
    """释放系统分配的 ``DATA_BLOB`` 内存（``LocalFree``）；失败不掩盖原异常。"""
    if not pointer:
        return
    _KERNEL32.LocalFree(ctypes.cast(pointer, ctypes.c_void_p))


def _protect_data(data: bytes, flags: int = CRYPTPROTECT_UI_FORBIDDEN) -> bytes:
    """``CryptProtectData`` 封装：加密后立刻 ``LocalFree`` 输出缓冲区。"""
    _ensure_dpapi()
    _in_buffer, blob_in = _as_blob(data)
    blob_out = _DATA_BLOB()
    ok = _CRYPT32.CryptProtectData(
        ctypes.byref(blob_in),
        None,
        None,
        None,
        None,
        ctypes.c_ulong(flags),
        ctypes.byref(blob_out),
    )
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        _free_local(blob_out.pbData)


def _unprotect_data(data: bytes, flags: int = CRYPTPROTECT_UI_FORBIDDEN) -> bytes:
    """``CryptUnprotectData`` 封装：同样强制无 UI，并释放输出缓冲区。"""
    _ensure_dpapi()
    _in_buffer, blob_in = _as_blob(data)
    blob_out = _DATA_BLOB()
    ok = _CRYPT32.CryptUnprotectData(
        ctypes.byref(blob_in),
        None,
        None,
        None,
        None,
        ctypes.c_ulong(flags),
        ctypes.byref(blob_out),
    )
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        _free_local(blob_out.pbData)


# ---------------------------------------------------------------------------
# ref 校验与脱敏
# ---------------------------------------------------------------------------


def validate_ref(ref: object) -> str:
    """校验统一凭据引用；非法形态抛 :class:`InvalidCredentialRef`（``ValueError``）。"""
    if not isinstance(ref, str):
        raise InvalidCredentialRef(f"凭据引用必须是字符串，收到 {type(ref).__name__}")
    if not ref or len(ref) > _REF_MAX_LEN or not _REF_PATTERN.match(ref):
        raise InvalidCredentialRef(
            "非法凭据引用：必须是 cred:provider:<id> / cred:search:<id> / "
            f"cred:mcp:<server>:<env> / nous:<name>，收到 {ref!r}"
        )
    return ref


def mask_secret(value: str | None) -> str:
    """脱敏供 REST 响应使用：保留前 3 位与末 4 位，如 ``sk-****a9f2``。

    - 空值（``None`` / ``""``）返回空串；
    - ``len <= 8`` 时全部打星（``"*" * len``），避免“前缀 + 后缀”拼回短密钥；
    - 其余：``value[:3] + "****" + value[-4:]``，幂等（重复脱敏结果不变）。
    """
    if value is None:
        return ""
    secret = value if isinstance(value, str) else str(value)
    if not secret:
        return ""
    if len(secret) <= _MASK_MIN_HIDDEN:
        return "*" * len(secret)
    return f"{secret[:3]}****{secret[-4:]}"


# ---------------------------------------------------------------------------
# 协议
# ---------------------------------------------------------------------------


@runtime_checkable
class SecretVault(Protocol):
    """凭据保险库统一接口（DPAPI 与内存实现行为一致）。"""

    def set(self, ref: str, value: str) -> None:
        """写入/覆盖一条凭据；``ref`` 非法或值为空时抛错且不落盘。"""
        ...

    def get(self, ref: str) -> str:
        """返回明文；不存在抛 ``KeyError``。"""
        ...

    def delete(self, ref: str) -> bool:
        """删除一条凭据；返回是否真的删掉（不存在返回 ``False``）。"""
        ...

    def list_refs(self) -> list[str]:
        """返回全部引用键（升序），永远不返回值内容。"""
        ...

    def has(self, ref: str) -> bool:
        """引用是否存在。"""
        ...


# ---------------------------------------------------------------------------
# 共享持久化辅助
# ---------------------------------------------------------------------------

_LOCKS_GUARD: Final = threading.Lock()
_PATH_LOCKS: dict[str, threading.RLock] = {}


def _lock_for_path(path: Path) -> threading.RLock:
    """同一密文库在全进程共享一把可重入锁，多实例并发写不会丢更新。"""
    key = str(path).casefold() if os.name == "nt" else str(path)
    with _LOCKS_GUARD:
        return _PATH_LOCKS.setdefault(key, threading.RLock())


def _atomic_write_bytes(target: Path, payload: bytes) -> None:
    """同目录临时文件 + fsync + ``os.replace``；失败时清理临时文件。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent)
    )
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, target)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    _fsync_dir(target.parent)


def _fsync_dir(directory: Path) -> None:
    """尽力 fsync 目录项；Windows 不允许打开目录，忽略即可。"""
    try:
        dir_fd = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(dir_fd)
    except OSError:
        pass
    finally:
        os.close(dir_fd)


# ---------------------------------------------------------------------------
# DpapiVault
# ---------------------------------------------------------------------------


class DpapiVault:
    """Windows 用户级 DPAPI 保险库，密文索引持久化到 ``config/secrets.dpapi``。"""

    def __init__(self, paths: AppPaths | str | os.PathLike[str] | None = None) -> None:
        if not self.is_supported():
            raise VaultUnsupportedError(
                f"Windows DPAPI 不可用：{_DPAPI_LOAD_ERROR or '当前进程不支持'}"
            )
        if isinstance(paths, AppPaths):
            self.paths = paths
        elif paths is None:
            self.paths = AppPaths()
        else:
            self.paths = AppPaths(paths)
        self._path = self.paths.resolve_inside(self.paths.config_dir / SECRETS_FILENAME)
        self._lock = _lock_for_path(self._path)

    # ---- 能力探测 -----------------------------------------------------
    @staticmethod
    def is_supported() -> bool:
        """当前平台是否可真正调用 DPAPI（测试用 monkeypatch 模拟非 Windows）。"""
        return sys.platform == "win32" and _CRYPT32 is not None and _KERNEL32 is not None

    @property
    def store_path(self) -> Path:
        return self._path

    # ---- 读 -----------------------------------------------------------
    def _read_locked(self) -> dict[str, str]:
        try:
            raw = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}
        except OSError as exc:
            raise VaultError(f"无法读取密文库 {self._path.name}：{exc.strerror or exc}") from exc

        try:
            document = json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError):
            self._quarantine_locked()
            return {}

        if not isinstance(document, dict) or document.get("version", _FILE_VERSION) != _FILE_VERSION:
            self._quarantine_locked()
            return {}

        entries = document.get("entries", {})
        if not isinstance(entries, dict):
            self._quarantine_locked()
            return {}

        cleaned: dict[str, str] = {}
        for ref, cipher in entries.items():
            # 文件可能被手工编辑：只接受合法 ref + base64 字符串，坏条目忽略。
            if not isinstance(ref, str) or not isinstance(cipher, str):
                continue
            try:
                validate_ref(ref)
                base64.b64decode(cipher, validate=True)
            except (InvalidCredentialRef, binascii.Error):
                continue
            cleaned[ref] = cipher
        return cleaned

    def _quarantine_locked(self) -> None:
        """把损坏的密文库改名为 ``secrets.dpapi.corrupt``（内容是密文，非明文）。"""
        backup = self._path.with_name(self._path.name + ".corrupt")
        try:
            os.replace(self._path, backup)
        except OSError:
            pass

    # ---- 写 -----------------------------------------------------------
    def _write_locked(self, entries: dict[str, str]) -> None:
        document = {"version": _FILE_VERSION, "entries": dict(sorted(entries.items()))}
        payload = (json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode(
            "utf-8"
        )
        _atomic_write_bytes(self._path, payload)

    # ---- SecretVault --------------------------------------------------
    def set(self, ref: str, value: str) -> None:
        clean_ref = validate_ref(ref)
        if not isinstance(value, str):
            raise TypeError(f"凭据值必须是字符串，收到 {type(value).__name__}")
        if not value:
            raise ValueError("凭据值不能为空")
        # 先加密再进锁，缩短持锁时间；私有数据只在内存里停留。
        cipher = _protect_data(value.encode("utf-8"), CRYPTPROTECT_UI_FORBIDDEN)
        encoded = base64.b64encode(cipher).decode("ascii")
        with self._lock:
            entries = self._read_locked()
            entries[clean_ref] = encoded
            self._write_locked(entries)

    def get(self, ref: str) -> str:
        clean_ref = validate_ref(ref)
        with self._lock:
            entries = self._read_locked()
        try:
            encoded = entries[clean_ref]
        except KeyError as exc:
            raise KeyError(f"凭据不存在：{clean_ref}") from exc

        try:
            cipher = base64.b64decode(encoded, validate=True)
        except binascii.Error as exc:
            raise VaultDecryptError(f"密文 base64 损坏：{clean_ref}") from exc
        try:
            plain = _unprotect_data(cipher, CRYPTPROTECT_UI_FORBIDDEN)
        except OSError as exc:
            # 不把 WinError 原文塞给 UI，避免泄露系统细节；只说明归属/损坏。
            raise VaultDecryptError(
                f"无法解密凭据 {clean_ref}：密文不属于当前 Windows 用户或已损坏"
            ) from exc
        try:
            return plain.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise VaultDecryptError(f"凭据明文编码损坏：{clean_ref}") from exc

    def delete(self, ref: str) -> bool:
        clean_ref = validate_ref(ref)
        with self._lock:
            entries = self._read_locked()
            if clean_ref not in entries:
                return False
            del entries[clean_ref]
            self._write_locked(entries)
        return True

    def list_refs(self) -> list[str]:
        with self._lock:
            return sorted(self._read_locked())

    def has(self, ref: str) -> bool:
        clean_ref = validate_ref(ref)
        with self._lock:
            return clean_ref in self._read_locked()

    def __len__(self) -> int:  # pragma: no cover - 便捷方法
        return len(self.list_refs())


# ---------------------------------------------------------------------------
# MemoryVault
# ---------------------------------------------------------------------------


class MemoryVault:
    """纯内存保险库：单测注入与非 Windows 降级；**绝不落盘**。"""

    def __init__(self, paths: AppPaths | str | os.PathLike[str] | None = None) -> None:
        # 签名与 DpapiVault 对齐，便于工厂无差别替换；path 不参与任何 IO。
        self.paths = paths
        self._secrets: dict[str, str] = {}
        self._lock = threading.RLock()

    @staticmethod
    def is_supported() -> bool:
        return True

    def set(self, ref: str, value: str) -> None:
        clean_ref = validate_ref(ref)
        if not isinstance(value, str):
            raise TypeError(f"凭据值必须是字符串，收到 {type(value).__name__}")
        if not value:
            raise ValueError("凭据值不能为空")
        with self._lock:
            self._secrets[clean_ref] = value

    def get(self, ref: str) -> str:
        clean_ref = validate_ref(ref)
        with self._lock:
            try:
                return self._secrets[clean_ref]
            except KeyError as exc:
                raise KeyError(f"凭据不存在：{clean_ref}") from exc

    def delete(self, ref: str) -> bool:
        clean_ref = validate_ref(ref)
        with self._lock:
            return self._secrets.pop(clean_ref, None) is not None

    def list_refs(self) -> list[str]:
        with self._lock:
            return sorted(self._secrets)

    def has(self, ref: str) -> bool:
        clean_ref = validate_ref(ref)
        with self._lock:
            return clean_ref in self._secrets

    def keys(self) -> tuple[str, ...]:
        """``list_refs()`` 的元组别名（与测试替身 MemoryVault 保持同形）。"""
        return tuple(self.list_refs())

    def __len__(self) -> int:
        return len(self.list_refs())


def create_default_vault(paths: AppPaths | str | os.PathLike[str] | None = None) -> SecretVault:
    """生产工厂：Windows 用 :class:`DpapiVault`，其余平台降级到 :class:`MemoryVault`。"""
    if DpapiVault.is_supported():
        return DpapiVault(paths)
    return MemoryVault(paths)
