"""进程内实时事件总线（P1-04）。

职责与边界：

- **全局单调递增 ``seq``**：所有事件按发布顺序获得唯一序号，从 1 开始；
- **内存环形缓冲 2000 条**：断线重连时用 ``since_seq`` 做增量补推；
- **订阅分发**：``subscribe(since_seq)`` 返回异步迭代器，先补历史再推实时；
- **不落盘**：本模块没有任何 SQLite / 文件读写依赖。按 02 §5.2 的铁律，
  高频 ``llm.delta`` **只进环形缓冲**，绝不写入 SQLite；持久化状态恢复一律
  走 ``GET /api/v1/sessions/{id}/snapshot``。

断线语义（03 §4.3 第 5 条）：

- ``since_seq`` 仍在环形窗口内 → 补推 ``seq > since_seq`` 的全部事件；
- 已超窗（或客户端记录的 seq 比服务端还新，例如 Sidecar 重启）→ 订阅流先产出
  一条控制帧 ``{"type": "sync.snapshot_required"}``，随后正常推送实时事件，
  由前端调用 snapshot 全量校准。

线程模型：``publish`` 必须在事件循环线程调用（生产上 AgentRuntime 与 API 同处
一个 uvicorn worker 的 loop）。订阅队列的投递只在每次 ``publish`` 时发生，
测试若在别的线程发布事件，应先确保没有活跃订阅者。
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections import deque
from collections.abc import AsyncGenerator, Mapping
from typing import Any

from dev_swarm.schemas import WsEventEnvelope, WsEventType

#: 环形缓冲容量（05 P1-04 冻结值）。
RING_CAPACITY = 2000

#: 单个订阅者的实时队列上限；高频 delta 下宁可丢旧数据并触发一次 snapshot。
SUBSCRIBER_QUEUE_MAX = 512

#: 超窗控制帧（不是 ``WsEventEnvelope``，不带 seq，客户端据此拉 snapshot）。
SNAPSHOT_REQUIRED_FRAME: dict[str, str] = {"type": WsEventType.sync_snapshot_required.value}


class _Gap:
    """订阅队列溢出哨兵：说明中间有事件被丢弃，需要 snapshot 校准。"""

    __slots__ = ()


_GAP = _Gap()


class Subscription:
    """一次订阅的补推快照 + 实时队列。

    由 :meth:`EventBus.subscribe` 构造。``backlog`` 与实时队列在同一把锁内
    原子建立，因此不会漏事件也不会重复投递。
    """

    __slots__ = ("backlog", "snapshot_required", "queue")

    def __init__(
        self,
        backlog: tuple[WsEventEnvelope, ...],
        snapshot_required: bool,
        queue: asyncio.Queue[Any],
    ) -> None:
        self.backlog = backlog
        self.snapshot_required = snapshot_required
        self.queue = queue


class EventBus:
    """线程安全的进程内事件总线。"""

    def __init__(self, capacity: int = RING_CAPACITY) -> None:
        if capacity <= 0:
            raise ValueError("capacity must be positive")
        self._capacity = capacity
        self._seq = 0
        self._ring: deque[WsEventEnvelope] = deque(maxlen=capacity)
        self._subscribers: set[asyncio.Queue[Any]] = set()
        self._lock = threading.Lock()

    # ---- 只读属性 ---------------------------------------------------
    @property
    def last_seq(self) -> int:
        """已发布的最后一个 seq（无事件时为 0）。"""
        with self._lock:
            return self._seq

    @property
    def capacity(self) -> int:
        return self._capacity

    @property
    def buffered(self) -> int:
        """当前环形缓冲内的事件条数（<= capacity）。"""
        with self._lock:
            return len(self._ring)

    @property
    def oldest_seq(self) -> int | None:
        """环形缓冲内最早事件的 seq；空缓冲返回 ``None``。"""
        with self._lock:
            return self._ring[0].seq if self._ring else None

    # ---- 发布 -------------------------------------------------------
    def publish(self, envelope: WsEventEnvelope | Mapping[str, Any]) -> WsEventEnvelope:
        """发布一条事件，返回带权威 ``seq``/``ts`` 的冻结信封。

        调用方不得自行猜测 ``seq``：即使传入模型里带了 seq/ts，也会被总线
        覆盖。校验失败时直接抛 ``ValidationError``，不会消耗 seq。
        """
        if isinstance(envelope, WsEventEnvelope):
            data: dict[str, Any] = envelope.model_dump()
        else:
            data = dict(envelope)
        data["seq"] = 0
        data["ts"] = time.time()
        # 先校验再分配 seq：非法事件不会在序号序列里留下空洞。
        draft = WsEventEnvelope.model_validate(data)

        with self._lock:
            self._seq += 1
            event = draft.model_copy(update={"seq": self._seq})
            self._ring.append(event)
            # 在锁内抓取订阅者快照：之后新增的订阅者会在 backlog 里看到本条，
            # 不会与实时队列重复投递。
            subscribers = tuple(self._subscribers)

        self._deliver(subscribers, event)
        return event

    def _deliver(self, subscribers: tuple[asyncio.Queue[Any], ...], event: WsEventEnvelope) -> None:
        for queue in subscribers:
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                # 慢消费者：清空积压并投递 gap 哨兵，让它走 snapshot 兜底。
                while not queue.empty():
                    try:
                        queue.get_nowait()
                    except asyncio.QueueEmpty:  # pragma: no cover - 竞态兜底
                        break
                try:
                    queue.put_nowait(_GAP)
                except asyncio.QueueFull:  # pragma: no cover - 防御性
                    pass

    # ---- 订阅 -------------------------------------------------------
    async def subscribe(self, since_seq: int | None = None) -> AsyncGenerator[WsEventEnvelope | dict[str, str], None]:
        """返回“续传 + 实时”异步迭代器。

        - ``since_seq is None``：只订阅实时事件；
        - ``since_seq`` 在窗口内：先按序补齐 ``seq > since_seq`` 的事件；
        - 超窗/客户端 seq 超前：先产出一条 ``sync.snapshot_required`` 控制帧。

        迭代器被 ``aclose()`` 或任务取消时自动退订。
        """
        backlog, snapshot_required, queue = self._open(since_seq)
        try:
            if snapshot_required:
                yield dict(SNAPSHOT_REQUIRED_FRAME)
            for event in backlog:
                yield event
            while True:
                item = await queue.get()
                if isinstance(item, _Gap):
                    yield dict(SNAPSHOT_REQUIRED_FRAME)
                else:
                    yield item
        finally:
            with self._lock:
                self._subscribers.discard(queue)

    def _open(self, since_seq: int | None) -> tuple[tuple[WsEventEnvelope, ...], bool, asyncio.Queue[Any]]:
        with self._lock:
            backlog: tuple[WsEventEnvelope, ...] = ()
            snapshot_required = False
            if since_seq is not None:
                if not self._ring:
                    # 没有任何历史：只有 since_seq=0 可视为“从头对齐”。
                    snapshot_required = since_seq != 0
                else:
                    oldest = self._ring[0].seq
                    latest = self._ring[-1].seq
                    if since_seq < oldest - 1 or since_seq > latest:
                        snapshot_required = True
                    else:
                        backlog = tuple(ev for ev in self._ring if ev.seq > since_seq)
            queue: asyncio.Queue[Any] = asyncio.Queue(maxsize=SUBSCRIBER_QUEUE_MAX)
            self._subscribers.add(queue)
        return backlog, snapshot_required, queue

    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subscribers)


#: 进程级单例。测试可 monkeypatch 成独立实例，避免跨用例串 seq。
EVENT_BUS = EventBus()
