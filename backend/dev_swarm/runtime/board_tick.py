"""协作板超时扫描任务：把 ``scan_overdue`` 接成可周期执行的真任务。

职责边界（Koven）：

- **只负责调度与投递**：全库超时判定、状态 CAS 抢单、升级级别计算都在
  :func:`dev_swarm.core.board.scan_overdue`；本模块不复制规则、不写 SQL，
  只把每次升级摘要投递成一条 ``progress`` 消息（``meta.event=timeout``）；
- **崩溃窗口补发**：每轮先调 :func:`dev_swarm.core.board.pending_escalations`
  找出「已标 ``timeout`` 但升级消息没落库」的残留并补发，再扫新过期——进程若
  死在「标 timeout」与「升级落库」之间，下个 tick 会自动补上，原消息状态
  保持 ``timeout`` 不变；补发失败也不回滚，下一轮残留查询会再命中；
- **幂等**：同一条原消息被 CAS 标成 ``timeout`` 后不会再被扫描命中；投递前
  再按 ``correlation_id=board-timeout-<seq>`` 查一次，进程重启/并发也不会重复
  写升级消息；
- **失败可重试**：单条升级消息投递失败时把原消息从 ``timeout`` CAS 回
  ``working``，下个 tick 重新扫描、重新投递——不留下「已标超时但从未通知」
  的静默卡死；
- **异常隔离**：单个会话扫描失败只记日志并跳过该会话；整库查询失败抛给
  循环层，由 ``BoardTickLoop.run_forever`` 记录后继续下一轮，循环不退出；
- **不自动启动**：本模块被导入时不会创建任何任务。启动链后续调用
  :func:`register_from_config` 拿到 :class:`BoardTickLoop`，再自行
  ``asyncio.create_task(loop.run_forever())``。
"""

from __future__ import annotations

import asyncio
import logging
import math
import os
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Optional

from dev_swarm.core.board import pending_escalations, scan_overdue, timeout_correlation_id
from dev_swarm.core.db import SwarmDB
from dev_swarm.storage.config_store import ConfigStore

__all__ = [
    "DEFAULT_INTERVAL_SECONDS",
    "ENV_BOARD_TICK_INTERVAL",
    "BoardTickLoop",
    "TickResult",
    "register_from_config",
    "resolve_interval_seconds",
    "run_once",
]

_LOGGER = logging.getLogger("dev_swarm.runtime.board_tick")

#: 未配置时的默认扫描间隔（秒）。
DEFAULT_INTERVAL_SECONDS = 60.0
#: 覆盖扫描间隔的环境变量（优先级高于 settings.json）。
ENV_BOARD_TICK_INTERVAL = "DEV_SWARM_BOARD_TICK_INTERVAL_S"

#: settings.json 里允许的平铺键名（按顺序取第一个有效值）。
_INTERVAL_KEYS = (
    "board_tick_interval_s",
    "board_tick_interval_seconds",
    "board_tick_interval",
)
#: ``{"board": {...}}`` 嵌套写法里的键名。
_NESTED_INTERVAL_KEYS = ("tick_interval_s", "tick_interval_seconds", "tick_interval")

_PROGRESS_AUTHOR = "board_tick"
_BODY_LIMIT = 2000


@dataclass
class TickResult:
    """单次扫描的可观测结果（测试与日志都直接读它，不猜副作用）。"""

    overdue: int = 0
    sessions: int = 0
    escalations: list[dict[str, Any]] = field(default_factory=list)
    posted: list[dict[str, Any]] = field(default_factory=list)
    skipped: int = 0
    #: 本轮发现的「已标 timeout 但升级消息缺失」残留条数（崩溃窗口补发）。
    residuals: int = 0
    #: 本轮真正补发成功的残留升级消息（``post_message`` 返回的行）。
    recovered: list[dict[str, Any]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def _positive_seconds(value: Any) -> Optional[float]:
    """把配置值收敛成正的有限秒数；``0`` / 负数 / 非数字都返回 ``None``。"""
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(seconds) or seconds <= 0:
        return None
    return seconds


def _settings_interval(settings: Optional[Mapping[str, Any]]) -> Optional[float]:
    """从 settings.json 形状的映射里读扫描间隔（平铺或 ``board`` 嵌套）。"""
    if not isinstance(settings, Mapping):
        return None
    for key in _INTERVAL_KEYS:
        if key in settings:
            seconds = _positive_seconds(settings.get(key))
            if seconds is not None:
                return seconds
    board = settings.get("board")
    if isinstance(board, Mapping):
        for key in _NESTED_INTERVAL_KEYS:
            if key in board:
                seconds = _positive_seconds(board.get(key))
                if seconds is not None:
                    return seconds
    return None


def resolve_interval_seconds(settings: Optional[Mapping[str, Any]] = None) -> float:
    """解析扫描间隔：环境变量 > settings.json > 默认 60s。

    非法值（``abc``、``0``、负数、``inf``）不会让启动失败：记一条 warning 后
    继续看下一层配置，最终兜底 :data:`DEFAULT_INTERVAL_SECONDS`。
    """
    raw_env = os.environ.get(ENV_BOARD_TICK_INTERVAL)
    if raw_env is not None and raw_env.strip():
        seconds = _positive_seconds(raw_env)
        if seconds is not None:
            return seconds
        _LOGGER.warning(
            "%s=%r 不是正的有限秒数，忽略该环境变量", ENV_BOARD_TICK_INTERVAL, raw_env
        )

    seconds = _settings_interval(settings)
    if seconds is not None:
        return seconds
    return DEFAULT_INTERVAL_SECONDS


def _progress_correlation_id(seq: int) -> str:
    """兼容旧调用点：格式定义已上移到 :mod:`dev_swarm.core.board`。"""
    return timeout_correlation_id(seq)


def _progress_body(escalation: Mapping[str, Any]) -> str:
    """生成升级消息正文：保留摘要与原文片段，总长受 2000 字符预算约束。"""
    level = escalation.get("escalation_level")
    target = escalation.get("escalate_to") or "project_manager"
    summary = str(escalation.get("summary") or "").strip()
    excerpt = str(escalation.get("body_excerpt") or "").strip()
    body = f"[超时升级 L{level} → {target}] {summary}"
    if excerpt:
        body += f"\n原文摘要：{excerpt}"
    body += f"\n请尽快处理；若已处理请 ack seq={int(escalation.get('seq') or 0)}。"
    return body[:_BODY_LIMIT]


def _announce(db: SwarmDB, escalation: Mapping[str, Any]) -> Optional[dict[str, Any]]:
    """把一条升级摘要写进协作板；已有同来源升级消息时返回 ``None``（幂等跳过）。"""
    session_id = str(escalation.get("session_id") or "")
    seq = int(escalation.get("seq") or 0)
    correlation_id = _progress_correlation_id(seq)
    existing = [
        message
        for message in db.list_messages(session_id, correlation_id=correlation_id, limit=10)
        if str(message.get("kind") or "") == "progress"
    ]
    if existing:
        return None

    level = int(escalation.get("escalation_level") or 1)
    target = str(escalation.get("escalate_to") or "project_manager")
    return db.post_message(
        session_id=session_id,
        author=_PROGRESS_AUTHOR,
        kind="progress",
        body=_progress_body(escalation),
        run_id=str(escalation.get("run_id") or ""),
        card_id=str(escalation.get("card_id") or ""),
        thread_id=str(escalation.get("thread_id") or ""),
        to_roles=[target],
        correlation_id=correlation_id,
        requires_reply=False,
        priority=str(escalation.get("priority") or "normal"),
        meta={
            "source": "board_tick",
            "event": "timeout",
            "escalation_level": level,
            "timeout_seq": seq,
            "original_correlation_id": str(escalation.get("correlation_id") or ""),
            "deadline_at": float(escalation.get("deadline_at") or 0.0),
            "overdue_seconds": float(escalation.get("overdue_seconds") or 0.0),
        },
    )


def _rollback_after_post_failure(
    db: SwarmDB, escalation: Mapping[str, Any], report: TickResult
) -> None:
    """投递失败后把原消息 CAS 回 ``working``，让下个 tick 能重新扫描并投递。

    只从 ``timeout`` 回滚：如果这期间已经有人 ack 成 ``done``，CAS 失败即保持
    原状，绝不把已完成的任务改回未收口。
    """
    session_id = str(escalation.get("session_id") or "")
    seq = int(escalation.get("seq") or 0)
    try:
        db.update_message_status(
            session_id, seq, "working", expected_status="timeout"
        )
    except Exception as exc:  # noqa: BLE001 - 回滚失败只能记日志，循环不能退出
        report.errors.append(f"seq={seq} 回滚 timeout→working 失败：{exc}")
        _LOGGER.exception("协作板升级消息投递失败后回滚 seq=%s 失败", seq)


def _resend_pending_escalations(
    db: SwarmDB, ts: float, report: TickResult
) -> None:
    """补发「已标 ``timeout`` 但升级消息没落库」的残留（崩溃窗口），纯补发不写状态。

    - 不改原消息状态：``timeout`` 是已发生的事实，回滚成 ``working`` 反而会
      让「超时过」这件事消失；
    - 补发失败只记错误、保持 ``timeout``：下一轮残留查询会再命中同一条，
      天然重试，不需要 ``escalated_at`` 之类的新状态列；
    - 幂等由 ``_announce`` 保证（已有同 ``correlation_id`` 的 progress 消息则跳过），
      因此并发 tick 重复扫描也不会发第二条。
    """
    try:
        pending = pending_escalations(db, now=ts)
    except Exception as exc:  # noqa: BLE001 - 残留查询失败不能拖垮本轮新扫描
        report.errors.append(f"残留超时升级查询失败：{exc}")
        _LOGGER.exception("协作板残留超时升级查询失败，本轮跳过补发")
        return

    report.residuals = len(pending)
    for escalation in pending:
        seq = int(escalation.get("seq") or 0)
        try:
            posted = _announce(db, escalation)
        except Exception as exc:  # noqa: BLE001 - 保持 timeout，下轮再补
            report.errors.append(f"seq={seq} 残留升级补发失败：{exc}")
            _LOGGER.exception(
                "协作板残留超时升级补发失败（seq=%s），下轮重试", seq
            )
            continue
        if posted is None:
            report.skipped += 1
        else:
            report.recovered.append(posted)
            report.posted.append(posted)


def run_once(db: SwarmDB, now: Optional[float] = None) -> TickResult:
    """扫描全库一次：**先补发残留升级**，再扫新过期并投递升级消息。

    - 残留（``status=timeout`` 且缺 ``correlation_id=board-timeout-<seq>`` 的
      升级消息）来自上轮「标 timeout 后、升级落库前」崩溃的窗口，必须先补，
      否则这条升级永远不会发出；
    - 全库候选由 ``db.list_overdue_messages`` 给出，再按会话分组调用
      ``scan_overdue``（会话内的 CAS 抢单仍由 board 模块负责）；
    - 单个会话扫描异常只记录并跳过，其他会话照常升级；
    - 单条消息投递异常回滚状态、记录错误，本 tick 不抛异常；
    - 只有整库查询本身失败才抛异常，交给 ``run_forever`` 记录后进入下一轮。
    """
    ts = float(now if now is not None else time.time())
    report = TickResult()

    # 1) 先补发历史残留：它们不会再被下面的新过期扫描命中。
    _resend_pending_escalations(db, ts, report)

    # 2) 再扫本轮新过期。
    try:
        candidates = db.list_overdue_messages(ts)
    except Exception as exc:  # 整库读失败属于基础设施错误，循环层会兜底重试
        raise RuntimeError(f"协作板超时扫描失败：读取全库超时消息出错：{exc}") from exc

    report.overdue = len(candidates)
    # 去重但保留首次出现顺序（list_overdue 已按 deadline 升序）。
    session_ids: list[str] = []
    for candidate in candidates:
        session_id = str(candidate.get("session_id") or "")
        if session_id and session_id not in session_ids:
            session_ids.append(session_id)
    report.sessions = len(session_ids)

    for session_id in session_ids:
        try:
            escalations = scan_overdue(db, session_id, now=ts)
        except Exception as exc:  # noqa: BLE001 - 单会话失败不能中断整轮扫描
            report.errors.append(f"session={session_id} 扫描失败：{exc}")
            _LOGGER.exception("协作板超时扫描会话 %s 失败，跳过该会话", session_id)
            continue

        for escalation in escalations:
            report.escalations.append(escalation)
            try:
                posted = _announce(db, escalation)
            except Exception as exc:  # noqa: BLE001 - 投递失败回滚后继续下一条
                report.errors.append(f"seq={escalation.get('seq')} 升级投递失败：{exc}")
                _LOGGER.exception(
                    "协作板超时升级投递失败（seq=%s），回滚以便下轮重试",
                    escalation.get("seq"),
                )
                _rollback_after_post_failure(db, escalation, report)
                continue
            if posted is None:
                report.skipped += 1
            else:
                report.posted.append(posted)

    return report


class BoardTickLoop:
    """协作板超时扫描的异步循环（构造后不会自己启动）。"""

    def __init__(
        self,
        db: SwarmDB,
        interval_seconds: Optional[float] = None,
        *,
        clock: Callable[[], float] = time.time,
        logger: Optional[logging.Logger] = None,
    ) -> None:
        seconds = (
            DEFAULT_INTERVAL_SECONDS
            if interval_seconds is None
            else _positive_seconds(interval_seconds)
        )
        if seconds is None:
            raise ValueError(f"扫描间隔必须是正的有限秒数，收到 {interval_seconds!r}")
        self._db = db
        self.interval_seconds = float(seconds)
        self._clock = clock
        self._logger = logger or _LOGGER

    def run_once(self, now: Optional[float] = None) -> TickResult:
        """同步执行一轮（供定时器/测试/CLI 单次调用）。"""
        return run_once(self._db, now)

    async def run_forever(self, *, stop: Optional[asyncio.Event] = None) -> None:
        """立即跑一轮，然后按 ``interval_seconds`` 周期执行，直到 ``stop`` 被置位。

        任何一轮的异常（包括整库查询失败）都只记日志，不退出循环；数据库访问
        放在 ``asyncio.to_thread``，不阻塞事件循环。
        """
        self._logger.info("协作板超时扫描启动，间隔 %.1fs", self.interval_seconds)
        try:
            while stop is None or not stop.is_set():
                try:
                    report = await asyncio.to_thread(self.run_once, self._clock())
                    if report.posted or report.errors:
                        self._logger.info(
                            "协作板超时扫描一轮：overdue=%d 残留=%d 补发=%d 升级=%d 投递=%d 跳过=%d 错误=%d",
                            report.overdue,
                            report.residuals,
                            len(report.recovered),
                            len(report.escalations),
                            len(report.posted),
                            report.skipped,
                            len(report.errors),
                        )
                except asyncio.CancelledError:
                    raise
                except Exception:  # noqa: BLE001 - 单轮失败必须继续下一轮
                    self._logger.exception(
                        "协作板超时扫描本轮失败，%.1fs 后继续", self.interval_seconds
                    )
                if await self._wait_next(stop):
                    break
        finally:
            self._logger.info("协作板超时扫描停止")

    async def _wait_next(self, stop: Optional[asyncio.Event]) -> bool:
        """等待到下一轮；``stop`` 先被置位则返回 ``True``。"""
        if stop is None:
            await asyncio.sleep(self.interval_seconds)
            return False
        try:
            await asyncio.wait_for(stop.wait(), timeout=self.interval_seconds)
            return True
        except asyncio.TimeoutError:
            return False


def _load_settings(config_store: Optional[ConfigStore]) -> Mapping[str, Any]:
    """读取 settings.json；任何读取异常都降级为空配置（不阻塞启动）。"""
    try:
        store = config_store or ConfigStore()
        data = store.read("settings.json")
    except Exception:  # noqa: BLE001 - 配置损坏/权限问题不能拖垮启动链
        _LOGGER.warning("读取 settings.json 失败，协作板扫描间隔使用默认值", exc_info=True)
        return {}
    return data if isinstance(data, Mapping) else {}


def register_from_config(
    db: SwarmDB,
    settings: Optional[Mapping[str, Any]] = None,
    *,
    config_store: Optional[ConfigStore] = None,
    clock: Callable[[], float] = time.time,
    logger: Optional[logging.Logger] = None,
) -> BoardTickLoop:
    """按配置构造扫描循环并返回（**注册但不启动**）。

    启动链后续接法::

        tick = register_from_config(db)
        asyncio.create_task(tick.run_forever())

    ``settings`` 传入已解析的 settings.json 内容；为 ``None`` 时从
    :class:`ConfigStore` 读取。环境变量
    ``DEV_SWARM_BOARD_TICK_INTERVAL_S`` 始终优先。
    """
    resolved = _load_settings(config_store) if settings is None else settings
    interval = resolve_interval_seconds(resolved)
    loop = BoardTickLoop(db, interval_seconds=interval, clock=clock, logger=logger)
    _LOGGER.info("协作板超时扫描任务已注册（未启动），间隔 %.1fs", interval)
    return loop
