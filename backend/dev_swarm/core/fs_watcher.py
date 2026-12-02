"""零依赖 FS Watcher：只校验**已锚定文件**，发现漂移即标 stale / missing（P3-08）。

设计依据 ``docs/design/05_master_implementation_plan.md`` P3-08 与
``AMENDMENTS.md`` A-011 / A-012：

- **红线 1：禁止全仓扫描**。本模块只从 ``context_anchors`` 取当前会话已锚定的
  ``target_path`` 逐个 ``stat``，绝不递归遍历仓库目录树；未锚定的文件
  无论怎么改都不会产生事件（它还没进过模型上下文，没有可失效的基线）。
- **红线 2：零第三方依赖**。不引入任何第三方文件监听库，只用
  ``threading.Thread`` + ``time`` 轮询（默认 500ms），可被 ``stop()`` 立即唤醒。
- **两段式判定**：先比 ``(mtime_ns, size)`` 的 ``stat`` 快照（便宜）；只有变化时
  才读文件算 SHA256（贵）。SHA 与上次观测相同 → **不写库**（避免 touch 造成
  假 stale）；不同 → 在同一个 ``upsert_context_anchor`` 事务里标 ``stale`` 并追加
  ``anchor_events``（A-011），同时可选推送 ``context.stale.detected``。
- **删除** → ``missing``（文件已不存在，任何引用都无法核对）。
- **幂等**：``start()`` 重复调用返回 ``False``；``stop()`` 未运行时返回 ``False``；
  未修改的锚定文件在重启后不会重复写事件。
- **隔离故障**：单个文件 ``PermissionError`` / 目录 / 编码异常只累计
  ``error_count`` 并 `continue`，轮询线程绝不退出。

层次约束：本模块在 ``core``（第 2 层），**不得** import ``runtime.event_bus``；
事件总线按鸭子类型注入（只要求有 ``publish(mapping)``），失败一律吞掉——事件
推送失败不能改变「锚点已经 stale」这个事实。
"""

from __future__ import annotations

import hashlib
import os
import stat as stat_module
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from dev_swarm.core.db import SwarmDB, require_session_id
from dev_swarm.schemas import WsEventType

__all__ = [
    "DEFAULT_POLL_INTERVAL_MS",
    "FsWatcher",
    "ScanChange",
    "sha256_file",
]

#: 默认轮询周期（05 P3-08 冻结值）。
DEFAULT_POLL_INTERVAL_MS = 500

#: 永不进入校验的目录段（即使有人把锚点指到里面也拒绝，避免变相全仓扫描）。
EXCLUDED_DIR_PARTS = frozenset({".git", "node_modules", ".venv", "dist", "build", "__pycache__"})

#: 单次 SHA256 读取块大小（64 KiB，避免把小文件也按大块分配）。
_READ_CHUNK = 64 * 1024


@runtime_checkable
class EventSink(Protocol):
    """事件总线最小协议（``EventBus.publish`` 即可满足）。"""

    def publish(self, envelope: Mapping[str, Any]) -> Any: ...


def sha256_file(path: str | Path, *, chunk_size: int = _READ_CHUNK) -> str:
    """流式计算文件 SHA256（十六进制小写）；不把整文件读进内存。"""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


@dataclass(frozen=True)
class _Fingerprint:
    """上一次观测到的文件状态；``exists=False`` 表示已知被删除。"""

    exists: bool
    mtime_ns: int
    size: int
    sha256: str


@dataclass(frozen=True)
class ScanChange:
    """一次扫描中单个文件的状态迁移（用于测试断言与事件 payload）。"""

    session_id: str
    target_path: str
    status: str  # stale | missing
    old_sha256: str
    new_sha256: str
    reason: str
    anchor_rows: int

    def to_payload(self) -> dict[str, Any]:
        return {
            "path": self.target_path,
            "status": self.status,
            "old_sha256": self.old_sha256,
            "new_sha256": self.new_sha256,
            "reason": self.reason,
            "anchors_updated": self.anchor_rows,
            "source": "watcher",
        }


class FsWatcher:
    """轮询已锚定文件并维护 ``stale`` / ``missing`` 投影。

    参数
    ----
    db:
        已初始化 schema 的 ``SwarmDB``。只使用 ``list_anchors`` /
        ``get_session`` / ``upsert_context_anchor`` / ``refresh_session_grounding``。
    session_id:
        被监视的会话；跨会话锚点不会被本实例触碰。
    workspace_root:
        相对 ``target_path`` 的解析根。缺省回退到会话 ``worktree_path``；
        两者都为空时不允许 ``start()``（无法定位文件）。
    interval_ms:
        轮询周期，默认 :data:`DEFAULT_POLL_INTERVAL_MS`（500ms）。
    event_bus:
        可选事件总线；只在真的发生迁移时推送。
    """

    def __init__(
        self,
        db: SwarmDB,
        *,
        session_id: str,
        workspace_root: str | Path = "",
        interval_ms: int = DEFAULT_POLL_INTERVAL_MS,
        event_bus: EventSink | None = None,
        actor: str = "watcher",
        clock: Callable[[], float] = time.time,
    ) -> None:
        if int(interval_ms) <= 0:
            raise ValueError("interval_ms 必须为正数")
        self._db = db
        self._session_id = require_session_id(session_id)
        self._workspace_root = str(workspace_root or "").strip()
        self._interval_s = int(interval_ms) / 1000.0
        self._event_bus = event_bus
        self._actor = str(actor or "watcher")
        self._clock = clock

        self._fingerprints: dict[str, _Fingerprint] = {}
        self._scan_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._scan_count = 0
        self._error_count = 0
        self._last_error = ""
        self._last_scan_at: float | None = None
        self._changes_total = 0
        self._project_id_cache: str | None = None
        self._root_cache: Path | None = None

    # ---- 生命周期 -----------------------------------------------------

    @property
    def interval_ms(self) -> int:
        return int(round(self._interval_s * 1000))

    @property
    def is_running(self) -> bool:
        thread = self._thread
        return bool(thread is not None and thread.is_alive())

    @property
    def scan_count(self) -> int:
        return self._scan_count

    @property
    def error_count(self) -> int:
        return self._error_count

    @property
    def last_error(self) -> str:
        return self._last_error

    @property
    def last_scan_at(self) -> float | None:
        return self._last_scan_at

    @property
    def changes_total(self) -> int:
        return self._changes_total

    def start(self) -> bool:
        """启动轮询；已运行则幂等返回 ``False``。

        首次扫描在**调用线程内同步完成**，既建立基线，也保证 ``start()`` 返回后
        测试再改文件时，下一次扫描是完整的一个 ``interval``（延迟可预测）。
        """
        with self._state_lock:
            if self.is_running:
                return False
            self._root()  # 提前暴露「没有 workspace root」的配置错误
            self._stop.clear()
            self.scan_once()
            thread = threading.Thread(
                target=self._run, name=f"fs-watcher-{self._session_id}", daemon=True
            )
            self._thread = thread
            thread.start()
            return True

    def stop(self, timeout: float = 5.0) -> bool:
        """停止轮询并 join；未运行返回 ``False``。"""
        with self._state_lock:
            thread = self._thread
            if thread is None:
                return False
            self._stop.set()
            if thread.is_alive() and thread is not threading.current_thread():
                thread.join(timeout=timeout)
            self._thread = None
            return True

    def __enter__(self) -> "FsWatcher":
        self.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.stop()

    def _run(self) -> None:
        while not self._stop.wait(self._interval_s):
            try:
                self.scan_once()
            except Exception as exc:  # noqa: BLE001 - 线程绝不能被单轮异常杀死
                self._record_error(f"scan failed: {exc}")

    # ---- 扫描 ---------------------------------------------------------

    def scan_once(self) -> list[ScanChange]:
        """执行一轮扫描，返回本轮的迁移列表（无迁移 = 空列表）。"""
        with self._scan_lock:
            self._scan_count += 1
            self._last_scan_at = self._clock()
            anchors = self._db.list_anchors(self._session_id, limit=10_000)
            grouped: dict[str, tuple[Path, list[dict[str, Any]]]] = {}
            for anchor in anchors:
                try:
                    path = self._resolve(anchor)
                except Exception as exc:  # noqa: BLE001 - 单锚点路径非法不拖死整轮
                    self._record_error(f"resolve {anchor.get('target_path')!r}: {exc}")
                    continue
                key = self._key(path)
                grouped.setdefault(key, (path, []))[1].append(anchor)

            changes: list[ScanChange] = []
            for key, (path, rows) in grouped.items():
                try:
                    change = self._check_path(key, path, rows)
                except Exception as exc:  # noqa: BLE001 - 单文件故障隔离
                    self._record_error(f"{path}: {exc}")
                    continue
                if change is not None:
                    changes.append(change)

            if changes:
                self._changes_total += len(changes)
                try:
                    self._db.refresh_session_grounding(self._session_id)
                except Exception as exc:  # noqa: BLE001
                    self._record_error(f"refresh_session_grounding: {exc}")
                for change in changes:
                    self._publish(change)
            return changes

    def _check_path(
        self, key: str, path: Path, rows: list[dict[str, Any]]
    ) -> ScanChange | None:
        cached = self._fingerprints.get(key)
        try:
            stat = path.stat()
        except FileNotFoundError:
            if cached is not None and not cached.exists:
                return None
            self._fingerprints[key] = _Fingerprint(False, 0, 0, "")
            if cached is None and all(str(r.get("status") or "") == "missing" for r in rows):
                return None
            if cached is None and all(
                str(r.get("status") or "") in ("stale", "missing", "unknown") for r in rows
            ):
                return None
            return self._mark_missing(path, rows)

        if not stat_module.S_ISREG(stat.st_mode):  # 目录/设备/管道
            raise OSError(f"不是常规文件（mode={oct(stat.st_mode)}）")

        if (
            cached is not None
            and cached.exists
            and cached.mtime_ns == stat.st_mtime_ns
            and cached.size == stat.st_size
        ):
            return None  # stat 未变：连 SHA 都不算

        sha = sha256_file(path)
        if cached is not None and cached.exists and cached.sha256 == sha:
            # mtime/size 抖动但内容相同 → 只更新快照，**不写库**（红线）。
            self._fingerprints[key] = _Fingerprint(True, stat.st_mtime_ns, stat.st_size, sha)
            return None

        if cached is None:
            fresh_rows = [r for r in rows if str(r.get("status") or "") == "fresh"]
            if not fresh_rows:
                # 启动时锚点本来就 stale/missing/unknown：只建基线，不重复写事件。
                self._fingerprints[key] = _Fingerprint(True, stat.st_mtime_ns, stat.st_size, sha)
                return None
            if all(str(r.get("content_sha256") or "") == sha for r in fresh_rows):
                self._fingerprints[key] = _Fingerprint(True, stat.st_mtime_ns, stat.st_size, sha)
                return None
            if all(not str(r.get("content_sha256") or "") for r in fresh_rows):
                # 没有基线哈希 = 无法自证；留给显式 reground，不伪造 fresh。
                self._fingerprints[key] = _Fingerprint(True, stat.st_mtime_ns, stat.st_size, sha)
                return None

        self._fingerprints[key] = _Fingerprint(True, stat.st_mtime_ns, stat.st_size, sha)
        return self._mark_stale(path, rows, sha, stat.st_mtime, stat.st_size)

    # ---- 状态迁移（写库 + 事件）--------------------------------------

    def _mark_stale(
        self, path: Path, rows: list[dict[str, Any]], sha: str, mtime: float, size: int
    ) -> ScanChange:
        reason = "watcher: mtime/size changed and sha256 mismatch"
        old_sha = ""
        for row in rows:
            old_sha = old_sha or str(row.get("content_sha256") or "")
            self._db.upsert_context_anchor(
                session_id=self._session_id,
                anchor_type=str(row.get("anchor_type") or "file"),
                target_path=str(row.get("target_path") or ""),
                workspace_key=str(row.get("workspace_key") or "session"),
                project_id=str(row.get("project_id") or self._project_id()),
                run_id=str(row.get("run_id") or ""),
                symbol_name=str(row.get("symbol_name") or ""),
                line_start=int(row.get("line_start") or 0),
                line_end=int(row.get("line_end") or 0),
                repo_commit_sha=str(row.get("repo_commit_sha") or ""),
                content_sha256=sha,
                file_mtime=float(mtime),
                file_size=int(size),
                status="stale",
                stale_reason=reason,
                event_source="watcher",
                event_reason=reason,
            )
        return ScanChange(
            session_id=self._session_id,
            target_path=str(rows[0].get("target_path") or str(path)),
            status="stale",
            old_sha256=old_sha,
            new_sha256=sha,
            reason=reason,
            anchor_rows=len(rows),
        )

    def _mark_missing(self, path: Path, rows: list[dict[str, Any]]) -> ScanChange:
        reason = "watcher: file missing on disk"
        old_sha = ""
        for row in rows:
            old_sha = old_sha or str(row.get("content_sha256") or "")
            self._db.upsert_context_anchor(
                session_id=self._session_id,
                anchor_type=str(row.get("anchor_type") or "file"),
                target_path=str(row.get("target_path") or ""),
                workspace_key=str(row.get("workspace_key") or "session"),
                project_id=str(row.get("project_id") or self._project_id()),
                run_id=str(row.get("run_id") or ""),
                symbol_name=str(row.get("symbol_name") or ""),
                line_start=int(row.get("line_start") or 0),
                line_end=int(row.get("line_end") or 0),
                repo_commit_sha=str(row.get("repo_commit_sha") or ""),
                content_sha256="",
                file_mtime=0.0,
                file_size=0,
                status="missing",
                stale_reason=reason,
                event_source="watcher",
                event_reason=reason,
            )
        return ScanChange(
            session_id=self._session_id,
            target_path=str(rows[0].get("target_path") or str(path)),
            status="missing",
            old_sha256=old_sha,
            new_sha256="",
            reason=reason,
            anchor_rows=len(rows),
        )

    # ---- 路径 / 事件 / 错误 -------------------------------------------

    def _session(self) -> dict[str, Any]:
        return self._db.get_session(self._session_id) or {}

    def _project_id(self) -> str:
        if self._project_id_cache is None:
            self._project_id_cache = str(self._session().get("project_id") or "")
        return self._project_id_cache

    def _root(self) -> Path:
        if self._root_cache is not None:
            return self._root_cache
        root = self._workspace_root
        if not root:
            root = str(self._session().get("worktree_path") or "")
        if not root:
            raise ValueError(
                f"FsWatcher 无法定位 workspace root（session={self._session_id!r}）；"
                "请显式传 workspace_root 或先设置会话 worktree_path"
            )
        self._root_cache = Path(root)
        return self._root_cache

    def _resolve(self, anchor: Mapping[str, Any]) -> Path:
        raw = str(anchor.get("target_path") or "").strip()
        if not raw:
            raise ValueError("空 target_path")
        candidate = Path(raw)
        if not candidate.is_absolute():
            candidate = self._root() / raw
        absolute = Path(os.path.abspath(str(candidate)))
        parts = {part.casefold() for part in absolute.parts}
        if parts & EXCLUDED_DIR_PARTS:
            raise ValueError(f"锚点命中排除目录：{absolute}")
        return absolute

    @staticmethod
    def _key(path: Path) -> str:
        return os.path.normcase(os.path.abspath(str(path)))

    def _publish(self, change: ScanChange) -> None:
        bus = self._event_bus
        if bus is None:
            return
        payload = change.to_payload()
        session = self._session()
        envelope = {
            "type": WsEventType.context_stale_detected,
            "project_id": str(session.get("project_id") or ""),
            "session_id": self._session_id,
            "run_id": None,
            "card_id": None,
            "actor": self._actor,
            "payload": payload,
        }
        try:
            bus.publish(envelope)
            bus.publish(
                {
                    "type": WsEventType.context_health_updated,
                    "project_id": str(session.get("project_id") or ""),
                    "session_id": self._session_id,
                    "run_id": None,
                    "card_id": None,
                    "actor": self._actor,
                    "payload": {
                        "source": "watcher",
                        "path": change.target_path,
                        "status": change.status,
                        "stale_anchor_count": len(
                            self._db.list_anchors(self._session_id, status="stale")
                        ),
                    },
                }
            )
        except Exception as exc:  # noqa: BLE001 - 事件失败不回滚锚点事实
            self._record_error(f"publish: {exc}")

    def _record_error(self, message: str) -> None:
        self._error_count += 1
        self._last_error = str(message or "")[:500]
