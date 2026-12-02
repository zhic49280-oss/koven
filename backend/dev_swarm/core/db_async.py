"""异步 DB 桥：单写者队列 + WAL 只读连接池（P2-02）。

设计约束（``ARCHITECTURE.md`` §2.2 / 05 P2-02）：

- **单写者**：所有写操作只提交到一个 ``ThreadPoolExecutor(max_workers=1)``，
  在专属线程里用 ``SwarmDB.tx()``（``BEGIN IMMEDIATE``）执行，天然串行；
  SQLite 侧永远只有一个写连接，因此不存在 ``database is locked``。
- **读不阻塞写**：读走独立的 WAL 短连接池（默认 4 条），每条连接
  ``PRAGMA query_only=ON``，只读事务在 WAL 快照上并发执行，不会拿写锁。
- **禁止协程进入写队列**：``write()`` 只接受**同步可调用**；传入
  ``async def`` / 返回 awaitable 一律抛 ``sqlite3.ProgrammingError``。
  同步函数本来无法 ``await``，但写事务内仍可能误调 ``subprocess`` / HTTP
  这类阻塞 IO（会长时间持锁），因此每次写事务用 ``time.monotonic()`` 计时，
  超过 ``slow_tx_threshold``（默认 5s）触发 ``tx_guard`` 钩子并记 warning。
- **DAL 自检**：:meth:`AsyncSwarmDB.assert_writer_thread` 供写函数/未来 DAL
  校验“自己确实在唯一写线程里”，跨线程误用会立刻炸掉而不是静默竞争。

典型用法::

    adb = AsyncSwarmDB(AppPaths().db_path)
    row = await adb.write(lambda conn: conn.execute("SELECT ...").fetchone())
    # 复用既有同步 DAL（其内部自行 BEGIN IMMEDIATE）：
    project = await adb.write_dal(lambda db: db.create_project(name="x", root_path="..."))

    async with AsyncSwarmDB(path) as adb:   # __aexit__ 优雅关闭
        ...

事件循环延迟测量见 :func:`install_event_loop_lag_meter`。
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from concurrent.futures import ThreadPoolExecutor
import queue
import sqlite3
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Callable, Deque, Optional, TypeVar

from dev_swarm.core.db import SwarmDB

__all__ = [
    "AsyncSwarmDB",
    "DBClosedError",
    "EventLoopLagMeter",
    "install_event_loop_lag_meter",
]

logger = logging.getLogger("dev_swarm.core.db_async")

T = TypeVar("T")

DEFAULT_READ_POOL_SIZE = 4
DEFAULT_SLOW_TX_SECONDS = 5.0


class DBClosedError(RuntimeError):
    """``AsyncSwarmDB`` 已关闭后仍尝试读写：必须显式失败，不允许静默丢弃。"""


def _default_tx_guard(fn: Callable[..., Any], elapsed: float, threshold: float) -> None:
    name = getattr(fn, "__name__", repr(fn))
    logger.warning(
        "写事务耗时 %.3fs，超过 %.1fs 阈值（fn=%s）。"
        "写事务内禁止 subprocess / HTTP / LLM / await 等阻塞操作（05 P2-02）。",
        elapsed,
        threshold,
        name,
    )


def _reject_awaitable(fn: Callable[..., Any], result: Any) -> None:
    """写/读函数若返回 awaitable，说明误传了协程：立即报错并回收协程对象。"""
    if not inspect.isawaitable(result):
        return
    if inspect.iscoroutine(result):
        result.close()  # 避免 "coroutine was never awaited" 噪音
    raise sqlite3.ProgrammingError(
        f"{fn!r} 返回了 awaitable：DB 桥的 write/read 只接受同步可调用；"
        "协程/async 函数不得进入单写者队列（05 P2-02）。"
    )


class AsyncSwarmDB:
    """异步门面：单写线程 + ``BEGIN IMMEDIATE``，读侧 WAL 只读池。"""

    def __init__(
        self,
        db_path: str | Path | None = None,
        *,
        read_pool_size: int = DEFAULT_READ_POOL_SIZE,
        slow_tx_threshold: float = DEFAULT_SLOW_TX_SECONDS,
        tx_guard: Optional[Callable[[Callable[..., Any], float, float], None]] = None,
    ) -> None:
        if read_pool_size < 1:
            raise ValueError("read_pool_size 必须 >= 1")
        if slow_tx_threshold <= 0:
            raise ValueError("slow_tx_threshold 必须 > 0")

        self._db = SwarmDB(db_path)
        # 触发冷启动建表/迁移，保证随后打开的只读连接一定看到完整 schema。
        self._db.schema_version

        self._read_pool_size = int(read_pool_size)
        self._slow_tx_threshold = float(slow_tx_threshold)
        self._tx_guard = tx_guard or _default_tx_guard
        self.slow_tx_count = 0
        self.last_slow_tx: Optional[tuple[str, float]] = None

        self._writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="db-writer")
        self._writer_ident: Optional[int] = None
        self._closing = False
        self._closed = False
        self._close_lock = asyncio.Lock()

        self._read_conns: "queue.LifoQueue[sqlite3.Connection]" = queue.LifoQueue()
        for _ in range(self._read_pool_size):
            self._read_conns.put(self._open_read_connection())

    # ---- 生命周期 -----------------------------------------------------

    @property
    def db_path(self) -> Path:
        return self._db.db_path

    @property
    def read_pool_size(self) -> int:
        return self._read_pool_size

    @property
    def writer_thread_ident(self) -> Optional[int]:
        """最近一次写任务所在线程的 ident（首个写任务后才有值）。"""
        return self._writer_ident

    @property
    def closed(self) -> bool:
        return self._closed or self._closing

    def assert_writer_thread(self) -> bool:
        """断言当前线程就是唯一写线程；供写函数/DAL 自检。"""
        ident = threading.get_ident()
        expected = self._writer_ident
        if expected is None:
            raise RuntimeError("尚无写任务：assert_writer_thread() 只能在 write/write_dal 内调用")
        if ident != expected:
            raise RuntimeError(
                f"非写线程访问写事务：ident={ident}，唯一写线程 ident={expected}（05 P2-02）"
            )
        return True

    async def close(self) -> None:
        """优雅关闭：先排空写队列，再关只读连接与写连接；可重复调用。"""
        async with self._close_lock:
            if self._closed:
                return
            self._closing = True
            # 等队列里已提交的写全部落盘；shutdown(wait=True) 会阻塞，放到线程里。
            await asyncio.get_running_loop().run_in_executor(None, self._writer.shutdown, True)
            while True:
                try:
                    conn = self._read_conns.get_nowait()
                except queue.Empty:
                    break
                conn.close()
            self._db.close()
            self._closed = True

    async def __aenter__(self) -> "AsyncSwarmDB":
        if self._closing or self._closed:
            raise DBClosedError("AsyncSwarmDB 已关闭，不能再次进入上下文")
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.close()

    # ---- 写 -----------------------------------------------------------

    async def write(self, fn: Callable[[sqlite3.Connection], T]) -> T:
        """在唯一写线程里以 ``BEGIN IMMEDIATE`` 执行 ``fn(conn)`` 并返回其结果。

        ``fn`` 必须是同步可调用：传入 ``async def``（或返回 awaitable）会抛
        ``sqlite3.ProgrammingError``。事务内禁止任何阻塞操作。
        """
        if inspect.iscoroutinefunction(fn):
            raise sqlite3.ProgrammingError(
                f"{getattr(fn, '__name__', fn)!r} 是协程函数：write() 只接受同步可调用"
                "（05 P2-02 禁止持写锁跨 await）。"
            )
        return await self._submit_write(self._write_with_tx, fn)

    async def write_dal(self, fn: Callable[[SwarmDB], T]) -> T:
        """在唯一写线程里执行 ``fn(SwarmDB)``，供复用既有同步 DAL 方法。

        这些 DAL 方法内部自行 ``BEGIN IMMEDIATE``，因此这里不再包事务；
        但仍走同一写线程队列，保证全库只有一个写连接、写入严格串行。
        """
        if inspect.iscoroutinefunction(fn):
            raise sqlite3.ProgrammingError(
                f"{getattr(fn, '__name__', fn)!r} 是协程函数：write_dal() 只接受同步可调用。"
            )
        return await self._submit_write(self._run_dal, fn)

    async def _submit_write(self, runner: Callable[[Callable[..., T]], T], fn: Callable[..., T]) -> T:
        if self._closing or self._closed:
            raise DBClosedError("AsyncSwarmDB 已关闭：拒绝新的写操作（不会静默丢弃）")
        loop = asyncio.get_running_loop()
        try:
            future = loop.run_in_executor(self._writer, runner, fn)
        except RuntimeError as exc:  # 执行器已在关闭过程中
            raise DBClosedError(f"AsyncSwarmDB 正在关闭：{exc}") from exc
        return await future

    def _run_dal(self, fn: Callable[[SwarmDB], T]) -> T:
        self._writer_ident = threading.get_ident()
        started = time.monotonic()
        result = fn(self._db)
        _reject_awaitable(fn, result)
        self._after_tx(fn, time.monotonic() - started)
        return result

    def _write_with_tx(self, fn: Callable[[sqlite3.Connection], T]) -> T:
        self._writer_ident = threading.get_ident()
        started = time.monotonic()
        with self._db.tx() as conn:
            result = fn(conn)
            _reject_awaitable(fn, result)
        self._after_tx(fn, time.monotonic() - started)
        return result

    def _after_tx(self, fn: Callable[..., Any], elapsed: float) -> None:
        if elapsed <= self._slow_tx_threshold:
            return
        self.slow_tx_count += 1
        self.last_slow_tx = (getattr(fn, "__name__", repr(fn)), elapsed)
        try:
            self._tx_guard(fn, elapsed, self._slow_tx_threshold)
        except Exception:  # noqa: BLE001 - 钩子自身的问题不能吞掉/污染真实写结果
            logger.exception("tx_guard 钩子执行失败（不影响已提交的写事务）")

    # ---- 读 -----------------------------------------------------------

    async def read(self, fn: Callable[[sqlite3.Connection], T]) -> T:
        """在 WAL 只读连接池上执行 ``fn(conn)``；不持有任何写锁。

        ``fn`` 必须同步并在返回前把结果物化（``fetchall`` / ``fetchone``），
        读事务在返回时提交。传入协程函数会抛 ``ProgrammingError``。
        """
        if inspect.iscoroutinefunction(fn):
            raise sqlite3.ProgrammingError(
                f"{getattr(fn, '__name__', fn)!r} 是协程函数：read() 只接受同步可调用。"
            )
        if self._closing or self._closed:
            raise DBClosedError("AsyncSwarmDB 已关闭：拒绝新的读操作")
        return await asyncio.to_thread(self._read_sync, fn)

    def _read_sync(self, fn: Callable[[sqlite3.Connection], T]) -> T:
        try:
            conn = self._read_conns.get(timeout=10.0)
        except queue.Empty as exc:
            raise DBClosedError("只读连接池已关闭或无可用连接") from exc
        try:
            conn.execute("BEGIN")
            try:
                result = fn(conn)
                _reject_awaitable(fn, result)
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            else:
                conn.execute("COMMIT")
                return result
        finally:
            self._read_conns.put(conn)

    def _open_read_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            str(self._db.db_path),
            timeout=10.0,
            check_same_thread=False,
            isolation_level=None,  # 手动管理只读事务
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA query_only=ON")
        mode = conn.execute("PRAGMA query_only").fetchone()[0]
        if int(mode) != 1:
            conn.close()
            raise RuntimeError("只读连接 query_only=ON 未生效，拒绝启动（05 P2-02）")
        return conn


class EventLoopLagMeter:
    """用 ``await asyncio.sleep(0)`` 往返测事件循环调度延迟。

    Windows 默认定时器精度约 15.6ms，``asyncio.sleep(0.001)`` 无法直接测延迟；
    ``sleep(0)`` 不经过操作系统定时器，只衡量“协程让出后多久被重新调度”，
    正是同步阻塞写库会拉高的指标。采样用 ``deque(maxlen=...)`` 限内存。
    """

    def __init__(self, *, max_samples: int = 20_000) -> None:
        self._lags_ms: Deque[float] = deque(maxlen=max_samples)
        self._max_lag_ms = 0.0
        self._task: Optional[asyncio.Task[None]] = None
        self._stop = False
        self._total_samples = 0

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    @property
    def sample_count(self) -> int:
        return self._total_samples

    @property
    def max_lag_ms(self) -> float:
        return self._max_lag_ms

    @property
    def samples_ms(self) -> list[float]:
        return list(self._lags_ms)

    def p99_lag_ms(self) -> float:
        if not self._lags_ms:
            return 0.0
        ordered = sorted(self._lags_ms)
        index = min(len(ordered) - 1, int(round(0.99 * (len(ordered) - 1))))
        return ordered[index]

    def start(self) -> "EventLoopLagMeter":
        if self._task is not None:
            raise RuntimeError("EventLoopLagMeter 已启动，不能重复 start()")
        self._task = asyncio.get_running_loop().create_task(self._run())
        return self

    async def _run(self) -> None:
        while not self._stop:
            # perf_counter 在 Windows 走 QPC（亚微秒）；time.monotonic 只有 ~15.6ms
            # 粒度（GetTickCount64），会伪造出 16ms 的“延迟”。
            started = time.perf_counter()
            await asyncio.sleep(0)
            lag_ms = (time.perf_counter() - started) * 1000.0
            self._total_samples += 1
            self._lags_ms.append(lag_ms)
            if lag_ms > self._max_lag_ms:
                self._max_lag_ms = lag_ms

    async def stop(self) -> "EventLoopLagMeter":
        self._stop = True
        if self._task is not None:
            await self._task
        return self

    async def __aenter__(self) -> "EventLoopLagMeter":
        return self.start()

    async def __aexit__(self, *_exc: object) -> None:
        await self.stop()


def install_event_loop_lag_meter(*, max_samples: int = 20_000) -> EventLoopLagMeter:
    """在当前事件循环上安装并启动延迟采样器（返回已启动的 meter）。"""
    return EventLoopLagMeter(max_samples=max_samples).start()
