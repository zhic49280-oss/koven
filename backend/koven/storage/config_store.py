"""配置文件的原子读写与并发保护。

- 原子写入：同目录 ``tempfile.mkstemp`` + ``fsync`` + ``os.replace``，进程内任何时刻
  读者看到的要么是旧完整文件、要么是新完整文件，绝不出现半截 JSON；
- 读时容错：JSON 损坏（含编码错误、根节点不是对象）时把原文件改名为
  ``<name>.corrupt`` 备份，返回默认值，绝不把异常抛给 UI / Sidecar 启动流程；
- 并发安全：锁粒度按文件名（``threading.Lock``），``update()`` 在同一把锁内完成
  “读-改-写”，因此多线程并发自增不会丢更新。

本模块只依赖标准库与同层 ``paths``（storage 层只依赖 ``schemas``，见 ARCHITECTURE §2.1）。
"""

from __future__ import annotations

import copy
import json
import os
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable, Final, Iterable

from .paths import AppPaths

__all__ = [
    "ConfigStore",
    "CONFIG_FILENAMES",
    "DEFAULT_CONFIGS",
]

#: ConfigStore 唯一允许管理的配置文件（白名单，禁止任意文件名/路径注入）。
CONFIG_FILENAMES: Final[tuple[str, ...]] = (
    "settings.json",
    "providers.json",
    "role_profiles.json",
    "search.json",
    # 生图后端/模型（``{"provider": "nous", "model": "<fal id>"}``，见 api/images.py）。
    "image_gen.json",
    "mcp_servers.json",
    "team_presets.json",
    # P4-02：Swarm 专属 Skills 的启用/禁用状态（skills_manager 原子读写）。
    "skills.json",
)


#: 文件缺失时的默认值；返回前一律深拷贝，调用方修改不会污染默认值。
DEFAULT_CONFIGS: Final[dict[str, dict[str, Any]]] = {name: {} for name in CONFIG_FILENAMES}

_CORRUPT_SUFFIX: Final = ".corrupt"


class ConfigStore:
    """管理 ``config/*.json`` 的线程安全原子存储。"""

    def __init__(self, paths: AppPaths | str | os.PathLike[str] | None = None) -> None:
        if isinstance(paths, AppPaths):
            self.paths = paths
        elif paths is None:
            self.paths = AppPaths()
        else:
            self.paths = AppPaths(paths)
        self._config_dir = self.paths.config_dir
        # 每个文件一把独立锁：不同文件可并行，同一文件严格串行。
        self._locks: dict[str, threading.Lock] = {name: threading.Lock() for name in CONFIG_FILENAMES}

    # ---- 路径与默认值 -------------------------------------------------
    @property
    def config_dir(self) -> Path:
        return self._config_dir

    def path(self, filename: str) -> Path:
        """返回白名单文件的绝对路径；非法文件名直接 ``ValueError``。"""
        if filename not in self._locks:
            raise ValueError(f"ConfigStore 不管理该文件：{filename!r}；允许：{CONFIG_FILENAMES}")
        return self.paths.resolve_inside(self._config_dir / filename)

    def default(self, filename: str) -> dict[str, Any]:
        if filename not in DEFAULT_CONFIGS:
            raise ValueError(f"未知配置文件：{filename!r}")
        return copy.deepcopy(DEFAULT_CONFIGS[filename])

    def _lock_for(self, filename: str) -> threading.Lock:
        try:
            return self._locks[filename]
        except KeyError as exc:  # pragma: no cover - path() 已先校验
            raise ValueError(f"ConfigStore 不管理该文件：{filename!r}") from exc

    # ---- 读 -----------------------------------------------------------
    def read(self, filename: str) -> dict[str, Any]:
        """读取配置；缺失/损坏都返回默认值（损坏文件先备份为 ``.corrupt``）。"""
        with self._lock_for(filename):
            return self._read_locked(filename)

    def load(self, filename: str) -> dict[str, Any]:
        """``read`` 的语义别名（供配置中心门面使用）。"""
        return self.read(filename)

    def _read_locked(self, filename: str) -> dict[str, Any]:
        target = self.path(filename)
        try:
            raw = target.read_text(encoding="utf-8")
        except FileNotFoundError:
            return self.default(filename)
        except OSError:
            # 权限/占用等临时错误不应让调用方崩溃；恢复后下次读取即可。
            return self.default(filename)

        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError):
            self._quarantine(target)
            return self.default(filename)

        if not isinstance(data, dict):
            self._quarantine(target)
            return self.default(filename)
        return data

    def _quarantine(self, target: Path) -> Path | None:
        """把损坏文件原子改名为 ``<name>.corrupt``（保留最近一次坏文件）。"""
        backup = target.with_name(target.name + _CORRUPT_SUFFIX)
        try:
            os.replace(target, backup)
        except OSError:
            return None
        return backup

    # ---- 写 -----------------------------------------------------------
    def write(self, filename: str, value: dict[str, Any]) -> Path:
        """原子覆盖写入；返回最终路径。非 dict / 不可 JSON 序列化会抛错且不落盘。"""
        if not isinstance(value, dict):
            raise TypeError(f"{filename} 的根节点必须是 JSON 对象，收到 {type(value).__name__}")
        # 先序列化，确保坏数据不会留下临时文件或破坏旧文件。
        payload = self._encode(value)
        with self._lock_for(filename):
            return self._atomic_write(filename, payload)

    def save(self, filename: str, value: dict[str, Any]) -> Path:
        """``write`` 的语义别名。"""
        return self.write(filename, value)

    def update(
        self,
        filename: str,
        mutator: Callable[[dict[str, Any]], dict[str, Any] | None],
    ) -> dict[str, Any]:
        """锁内完成读-改-写，返回写入后的值；``mutator`` 返回 None 表示原地修改。"""
        with self._lock_for(filename):
            current = self._read_locked(filename)
            updated = mutator(current)
            result = current if updated is None else updated
            if not isinstance(result, dict):
                raise TypeError(f"{filename} 的 mutator 必须返回 dict 或 None")
            payload = self._encode(result)
            self._atomic_write(filename, payload)
            return copy.deepcopy(result)

    def ensure_all(self) -> list[Path]:
        """确保全部配置文件都存在（缺失时写默认 ``{}``），返回路径列表。"""
        paths: list[Path] = []
        for name in CONFIG_FILENAMES:
            with self._lock_for(name):
                target = self.path(name)
                if not target.exists():
                    self._atomic_write(name, self._encode(self.default(name)))
                paths.append(target)
        return paths

    # ---- 内部实现 -----------------------------------------------------
    @staticmethod
    def _encode(value: dict[str, Any]) -> bytes:
        text = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=False) + "\n"
        return text.encode("utf-8")

    def _atomic_write(self, filename: str, payload: bytes) -> Path:
        target = self.path(filename)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=f".{filename}.", suffix=".tmp", dir=str(target.parent))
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
        self._fsync_dir(target.parent)
        return target

    @staticmethod
    def _fsync_dir(directory: Path) -> None:
        """尽力 fsync 目录项；Windows 不支持打开目录，忽略即可。"""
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

    # ---- 便捷读取 -----------------------------------------------------
    def load_many(self, filenames: Iterable[str]) -> dict[str, dict[str, Any]]:
        return {name: self.read(name) for name in filenames}
