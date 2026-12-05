"""模型元数据目录（**唯一事实源**，storage 层）。

为什么需要它：上下文压缩阈值要按「真实窗口」算比例，但仓库此前没有任何窗口
数据源——``core/token_meter.py`` / ``core/memory_compactor.py`` 只接收
``context_window`` 入参，调用方无处可查。这里按 Hermes 的做法落一份本地缓存：

- 落点：``<home>/model_catalog.json``（家目录根，与 ``config.yaml`` 同级；
  目录常量来自 :mod:`koven.storage.paths`，不新造目录）；
- 结构：``{"models": {"<provider_id>/<model>@<base_url>": {...}}}``；
- **读不到就是空表**，未知模型查不到返回 ``None``——绝不编默认窗口；
- 写入原子（同目录 tmp + ``os.replace``）并加跨进程文件锁，避免并发刷新互相覆盖。

本模块只依赖标准库与同层 ``paths``。
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping

from .paths import AppPaths

__all__ = [
    "MODEL_CATALOG_FILENAME",
    "SOURCES",
    "catalog_path",
    "load",
    "lookup",
    "model_key",
    "refresh_needed",
    "upsert_many",
]

#: 家目录根下的文件名（与 ``config.yaml`` / ``AGENTS.md`` 同级）。
MODEL_CATALOG_FILENAME = "model_catalog.json"

#: 允许的来源标记；不在表里的来源一律拒绝写入，避免脏数据混进唯一事实源。
SOURCES: tuple[str, ...] = ("endpoint", "models_dev", "static", "probe")

#: 进程内互斥：``msvcrt``/``fcntl`` 的文件锁只保证跨进程，同进程多线程
#: 仍可能同时进入「读-改-写」，所以先过一把 threading.Lock。
_PROCESS_LOCK = threading.Lock()

_ISO_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime(_ISO_FORMAT)


def _parse_iso(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _resolve(paths: AppPaths | str | os.PathLike[str] | None) -> AppPaths:
    if isinstance(paths, AppPaths):
        return paths
    return AppPaths(paths)


def catalog_path(paths: AppPaths | str | os.PathLike[str] | None = None) -> Path:
    """``<home>/model_catalog.json``（家目录根，不新建目录）。"""

    resolved = _resolve(paths)
    return resolved.resolve_inside(resolved.root / MODEL_CATALOG_FILENAME)


def _normalise_base_url(base_url: Any) -> str:
    return str(base_url or "").strip().rstrip("/")


def model_key(provider_id: Any, model: Any, base_url: Any) -> str:
    """目录键：``<provider_id>/<model>@<base_url>``（base_url 去掉结尾 ``/``）。"""

    provider = str(provider_id or "").strip()
    name = str(model or "").strip()
    base = _normalise_base_url(base_url)
    if not provider or not name:
        return ""
    return f"{provider}/{name}@{base}"


def _clean_record(record: Any) -> dict[str, Any] | None:
    """把磁盘/入参里的一条记录收敛成合法结构；非法记录丢弃（不猜数字）。"""

    if not isinstance(record, Mapping):
        return None
    window = record.get("context_window")
    if not isinstance(window, int) or isinstance(window, bool) or window <= 0:
        return None
    max_output = record.get("max_output")
    if not isinstance(max_output, int) or isinstance(max_output, bool) or max_output <= 0:
        max_output = None
    source = str(record.get("source") or "").strip()
    if source not in SOURCES:
        return None
    verified_at = str(record.get("verified_at") or "").strip()
    if _parse_iso(verified_at) is None:
        return None
    return {
        "context_window": window,
        "max_output": max_output,
        "source": source,
        "verified_at": verified_at,
    }


def _read_models(path: Path) -> dict[str, dict[str, Any]]:
    """读目录文件；缺失、坏 JSON、坏字段一律当空表（绝不补默认值）。"""

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return {}
    if not isinstance(raw, Mapping):
        return {}
    models = raw.get("models")
    if not isinstance(models, Mapping):
        return {}
    cleaned: dict[str, dict[str, Any]] = {}
    for key, value in models.items():
        record = _clean_record(value)
        if isinstance(key, str) and key and record is not None:
            cleaned[key] = record
    return cleaned


def load(paths: AppPaths | str | os.PathLike[str] | None = None) -> dict[str, dict[str, Any]]:
    """返回 ``{key: record}``；文件不存在/读不了时返回空 dict。"""

    return _read_models(catalog_path(paths))


def lookup(
    provider_id: str,
    model: str,
    base_url: str = "",
    *,
    paths: AppPaths | str | os.PathLike[str] | None = None,
) -> dict[str, Any] | None:
    """按 provider/model/base_url 查一条；查不到返回 ``None``（不是 0）。"""

    key = model_key(provider_id, model, base_url)
    if not key:
        return None
    record = load(paths).get(key)
    return dict(record) if record is not None else None


def _entry_to_record(entry: Any) -> tuple[str, dict[str, Any]] | None:
    if not isinstance(entry, Mapping):
        return None
    key = model_key(
        entry.get("provider_id") or entry.get("provider"),
        entry.get("model"),
        entry.get("base_url"),
    )
    if not key:
        return None
    window = entry.get("context_window")
    if not isinstance(window, int) or isinstance(window, bool) or window <= 0:
        return None
    max_output = entry.get("max_output")
    if not isinstance(max_output, int) or isinstance(max_output, bool) or max_output <= 0:
        max_output = None
    return key, {"context_window": window, "max_output": max_output}


@contextmanager
def _file_lock(path: Path) -> Iterator[None]:
    """跨进程写锁：``<path>.lock`` + ``msvcrt`` / ``fcntl``，线程内再加一把锁。"""

    lock_path = path.with_name(path.name + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with _PROCESS_LOCK:
        handle = lock_path.open("a+b")
        try:
            _lock_handle(handle)
            try:
                yield
            finally:
                _unlock_handle(handle)
        finally:
            handle.close()


def _lock_handle(handle: Any) -> None:
    if os.name == "nt":  # pragma: no cover - Windows 分支在 CI/Linux 上不跑
        import msvcrt

        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"\0")
            handle.flush()
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        return
    import fcntl

    fcntl.flock(handle.fileno(), fcntl.LOCK_EX)


def _unlock_handle(handle: Any) -> None:
    if os.name == "nt":  # pragma: no cover - Windows 分支在 CI/Linux 上不跑
        import msvcrt

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        return
    import fcntl

    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _atomic_write(path: Path, models: Mapping[str, Mapping[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"models": models}, ensure_ascii=False, indent=2, sort_keys=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(payload)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def upsert_many(
    entries: Iterable[Mapping[str, Any]],
    source: str,
    *,
    paths: AppPaths | str | os.PathLike[str] | None = None,
) -> int:
    """批量写入/更新一条或多条模型窗口；返回实际写入条数。

    非法条目（缺 provider/model、窗口缺失或 <=0）直接跳过——不做默认值填充。
    读-改-写在文件锁内完成，所以并发刷新不会互相丢数据。
    """

    if source not in SOURCES:
        raise ValueError(f"未知来源 {source!r}（允许：{', '.join(SOURCES)}）")
    prepared: dict[str, dict[str, Any]] = {}
    verified_at = _now_iso()
    for entry in entries:
        parsed = _entry_to_record(entry)
        if parsed is None:
            continue
        key, record = parsed
        prepared[key] = {
            "context_window": record["context_window"],
            "max_output": record["max_output"],
            "source": source,
            "verified_at": verified_at,
        }
    if not prepared:
        return 0

    path = catalog_path(paths)
    with _file_lock(path):
        models = _read_models(path)
        models.update(prepared)
        _atomic_write(path, models)
    return len(prepared)


def refresh_needed(
    max_age_days: int = 30,
    *,
    paths: AppPaths | str | os.PathLike[str] | None = None,
) -> bool:
    """是否需要刷新：空表、或任意条目超过 ``max_age_days`` 天（时间坏掉也算旧）。"""

    models = load(paths)
    if not models:
        return True
    if max_age_days <= 0:
        return True
    cutoff = datetime.now(timezone.utc) - timedelta(days=int(max_age_days))
    for record in models.values():
        verified = _parse_iso(record.get("verified_at"))
        if verified is None or verified < cutoff:
            return True
    return False
