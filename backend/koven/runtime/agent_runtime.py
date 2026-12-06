"""``LocalAgentRuntime``：每个 Worker 一个 ``asyncio.Task`` + 一条 steer 队列。

职责边界（05 P3-03 / 01 §4.2）：

- **并发上限**来自 ``RoleProfile.max_concurrent``（05 P3-01 的单一事实源）与
  ``config.delegation.max_concurrent_children`` 的较小值：同一角色的第 N+1 个
  worker 在信号量上**排队**而不是并行；配置缺失/非法时只看角色值。
- **轮次上限**是 ``RoleProfile.max_turns`` 与 ``config.delegation.max_iterations``
  的较小值；被配置截断时结果标 ``stop_reason=max_iterations(config)``。
- **超时**来自 ``RoleProfile.timeout_seconds``（spec 可显式覆盖，便于测试）；
  超时/取消都会走 ``LocalWorkerLoop.cleanup()`` → ``cleanup_worktree_processes``
  **按 pid 集合**杀掉本 worker 的子进程，再调结构化回调 ``on_worker_finished``。
- **数据库零阻塞**：所有 ``SwarmDB`` 调用（压缩日志、孤儿清理）一律
  ``asyncio.to_thread``；事件循环里不出现同步 sqlite 调用。
- **steer** 只入队，不 await LLM：忙 worker 也能被实时插话；队列在下一轮请求前
  被 ``LocalWorkerLoop`` 非阻塞排空。

本类不 import ``api`` / ``tools``（分层门禁），工具执行器由构造函数注入。
"""

from __future__ import annotations

import asyncio
import inspect
import time
import uuid
from contextlib import AsyncExitStack
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Mapping, Optional

from koven.roles.profiles import RoleProfile, default_profile
from koven.runtime.interfaces import (
    SteerPayload,
    ToolExecutor,
    WorkerResult,
    WorkerTaskSpec,
)
from koven.runtime.worker_loop import (
    DEFAULT_CONTEXT_WINDOW,
    PROVIDER_CONTEXT_WINDOWS,
    CompactionPolicy,
    LocalWorkerLoop,
    WorkerBudget,
    reap_orphan_compaction_runs,
)
from koven.storage import model_catalog

__all__ = ["LocalAgentRuntime", "WorkerBudgetError"]

_TERMINAL = frozenset({"succeeded", "failed", "fused", "cancelled", "timed_out"})

#: 孤儿压缩锁的默认年龄（A-009：>10 分钟）。
ORPHAN_COMPACTION_SECONDS = 600.0

#: B-D8b：CLI 卡片执行器未显式给超时时的兜底（秒）。
CLI_WORKER_DEFAULT_TIMEOUT_S = 900


class WorkerBudgetError(ValueError):
    """无法为 worker 解析出合法预算（角色档案/窗口配置异常）。"""


@dataclass(frozen=True)
class _WindowResolution:
    """窗口解析结果：数值 + 是否估算 + 来源 + 目录校验信息（命中目录时非空）。"""

    window: int
    estimated: bool
    source: str
    verified_at: str = ""
    verified_source: str = ""


@dataclass
class _WorkerHandle:
    worker_id: str
    spec: WorkerTaskSpec
    profile: RoleProfile
    budget: WorkerBudget
    queue: asyncio.Queue[Any]
    loop: LocalWorkerLoop
    task: Optional[asyncio.Task[WorkerResult]] = None
    status: str = "starting"
    created_at: float = field(default_factory=time.time)
    started_at: Optional[float] = None
    finished_at: Optional[float] = None
    cancel_requested: bool = False
    steer_count: int = 0
    result: Optional[WorkerResult] = None
    callback_error: str = ""
    #: ``config.delegation.max_iterations`` 生效且严格小于角色/规格预算时的上限值；
    #: 0 表示配置没有收紧轮次（命中 MAX_TURNS 时不应标成 config 截断）。
    config_max_iterations: int = 0

    @property
    def done(self) -> bool:
        return self.task is not None and self.task.done()


class LocalAgentRuntime:
    """进程内 ``AgentRuntime`` 实现（uvicorn 单 worker 事件循环内使用）。"""

    def __init__(
        self,
        gateway: Any,
        *,
        db: Any = None,
        event_bus: Any = None,
        profiles: Optional[Mapping[str, RoleProfile]] = None,
        profile_provider: Optional[Callable[[str], RoleProfile]] = None,
        tool_executor_factory: Optional[Callable[[WorkerTaskSpec], Optional[ToolExecutor]]] = None,
        on_worker_finished: Optional[Callable[[WorkerResult, Mapping[str, Any]], Any]] = None,
        process_killer: Optional[Callable[[int], bool]] = None,
        policy: Optional[CompactionPolicy] = None,
        loop_factory: Optional[Callable[..., LocalWorkerLoop]] = None,
        on_compaction_stage: Optional[Callable[[str, Mapping[str, Any]], Any]] = None,
        handoff: Optional[Callable[[str], Any]] = None,
        orphan_compaction_seconds: float = ORPHAN_COMPACTION_SECONDS,
        cli_worker_runner: Any = None,
        config: Any = None,
        paths: Any = None,
    ) -> None:
        self._gateway = gateway
        self._db = db
        self._event_bus = event_bus
        self._profiles = dict(profiles or {})
        self._profile_provider = profile_provider
        self._tool_executor_factory = tool_executor_factory
        self._on_worker_finished = on_worker_finished
        self._process_killer = process_killer
        self._policy = policy
        self._loop_factory = loop_factory
        self._on_compaction_stage = on_compaction_stage
        self._handoff = handoff
        self._orphan_compaction_seconds = float(orphan_compaction_seconds)
        #: B-D8b：``type=cli_worker`` 卡片的执行器（注入 ``CliWorkerRunner``）。
        self._cli_worker_runner = cli_worker_runner
        #: 启动装配注入的 ``AppConfig``；压缩阈值/保留轮数/context_window 从这里读。
        self._config = config
        #: 数据根（:class:`koven.storage.paths.AppPaths`）；注入后才查模型窗口目录，
        #: 避免测试/旧装配读到用户家目录里真实存在的 ``model_catalog.json``。
        self._paths = paths

        self._workers: dict[str, _WorkerHandle] = {}
        self._semaphores: dict[str, asyncio.Semaphore] = {}
        #: ``delegation.max_concurrent_children`` 的全局闸门（跨角色）；None = 未配置/非法。
        self._global_children_semaphore: Optional[asyncio.Semaphore] = None
        self._global_children_limit = 0
        self._reaped = False

    # ---- 生命周期 -----------------------------------------------------

    async def startup(self) -> list[dict[str, Any]]:
        """进程启动清理：>10 分钟的 ``compaction_runs.started`` 孤儿置 ``failed``。

        幂等；没有注入 ``db`` 时是 no-op（纯内存测试不需要假日志）。
        """
        if self._db is None:
            self._reaped = True
            return []
        reaped = await reap_orphan_compaction_runs(
            self._db, older_than_seconds=self._orphan_compaction_seconds
        )
        self._reaped = True
        return reaped

    async def shutdown(self) -> None:
        """停止本运行时下所有 worker（应用退出时调用）。"""
        for worker_id in list(self._workers):
            await self.cancel(worker_id)

    # ---- AgentRuntime 协议 --------------------------------------------

    async def run(self, spec: WorkerTaskSpec) -> WorkerResult:
        """启动并等待一个 worker 跑完；并发上限由角色档案决定。"""
        if not self._reaped:
            # 首次真正跑 worker 前先做一次孤儿清理（不等 orchestration 主动调）。
            await self.startup()
        spec = await self._apply_session_route(spec)
        provider_type = self._provider_type(spec.provider_id)
        if provider_type == "cli_worker":
            # B-D8b：卡片执行器不是 LLM 循环；建 worktree → 跑 CLI → 我们重跑 DoD。
            return await self._run_cli_worker(spec)
        profile = self._resolve_profile(spec.role)
        budget = self._build_budget(spec, profile)
        # 配置的 max_iterations 是否真的收紧了本 worker（严格小于 role/spec 预算）。
        role_max_turns = int(spec.max_turns or profile.max_turns)
        configured_iterations = self._delegation_int("max_iterations")
        config_max_iterations = (
            configured_iterations
            if configured_iterations is not None and configured_iterations < role_max_turns
            else 0
        )
        worker_id = str(spec.worker_id or f"wk_{uuid.uuid4().hex[:8]}")
        if worker_id in self._workers and not self._workers[worker_id].done:
            raise ValueError(f"worker_id 已在运行：{worker_id}")

        queue: asyncio.Queue[Any] = asyncio.Queue()
        loop = self._make_loop(spec, worker_id, budget, queue)
        handle = _WorkerHandle(
            worker_id=worker_id,
            spec=spec,
            profile=profile,
            budget=budget,
            queue=queue,
            loop=loop,
            config_max_iterations=config_max_iterations,
        )
        self._workers[worker_id] = handle
        handle.task = asyncio.create_task(
            self._guarded(handle), name=f"koven-worker:{worker_id}"
        )
        # run() 返回终态；取消由 cancel() 发起，_guarded 统一转成 cancelled 结果。
        return await handle.task

    async def steer(self, worker_id: str, payload: SteerPayload) -> bool:
        """把实时图文评论投进队列；队列只在“还没结束”的 worker 上存在。"""
        handle = self._workers.get(str(worker_id))
        if handle is None or handle.done or handle.status in _TERMINAL:
            return False
        handle.queue.put_nowait(payload)
        handle.steer_count += 1
        return True

    async def steer_card(self, session_id: str, card_id: str, payload: SteerPayload) -> int:
        """把引导投给该卡正在跑的 worker（按 card_id 精确匹配），返回投递成功数。"""

        target = str(card_id or "").strip()
        delivered = 0
        for worker_id, handle in list(self._workers.items()):
            if handle.spec.session_id != session_id or handle.done:
                continue
            if target and str(handle.spec.card_id or "") != target:
                continue
            handle.queue.put_nowait(payload)
            handle.steer_count += 1
            delivered += 1
        return delivered

    async def cancel(self, worker_id: str) -> bool:
        """取消 worker（幂等）：任务的 ``finally``/``cleanup`` 负责杀子进程。"""
        handle = self._workers.get(str(worker_id))
        if handle is None or handle.task is None or handle.done:
            return False
        handle.cancel_requested = True
        handle.task.cancel()
        try:
            await handle.task
        except asyncio.CancelledError:
            pass
        except Exception:  # noqa: BLE001 - 取消路径不向外抛渲染层异常
            pass
        return True

    async def cancel_session(self, session_id: str) -> int:
        """停止某会话下所有仍在跑的 worker，返回取消数量。"""
        targets = [
            worker_id
            for worker_id, handle in self._workers.items()
            if handle.spec.session_id == session_id and not handle.done
        ]
        for worker_id in targets:
            await self.cancel(worker_id)
        return len(targets)

    # ---- 可观测性（编排/测试用，不是协议） ----------------------------

    def worker_status(self, worker_id: str) -> str:
        handle = self._workers.get(str(worker_id))
        return "missing" if handle is None else handle.status

    def worker_loop(self, worker_id: str) -> Optional[LocalWorkerLoop]:
        handle = self._workers.get(str(worker_id))
        return None if handle is None else handle.loop

    def worker_result(self, worker_id: str) -> Optional[WorkerResult]:
        handle = self._workers.get(str(worker_id))
        return None if handle is None else handle.result

    def active_count(self) -> int:
        """正在跑或排队中的 worker 数（不是并发数）。"""
        return sum(1 for handle in self._workers.values() if not handle.done)

    def running_count(self) -> int:
        return sum(1 for handle in self._workers.values() if handle.status == "running")

    def queued_count(self) -> int:
        return sum(1 for handle in self._workers.values() if handle.status == "queued")

    def snapshot(self) -> list[dict[str, Any]]:
        return [
            {
                "worker_id": handle.worker_id,
                "role": handle.spec.role,
                "status": handle.status,
                "turns": handle.loop.turns,
                "steer_count": handle.steer_count,
                "max_turns": handle.budget.max_turns,
                "context_window": handle.budget.context_window,
                "callback_error": handle.callback_error,
            }
            for handle in self._workers.values()
        ]

    # ---- 内部 ---------------------------------------------------------

    async def _apply_session_route(self, spec: WorkerTaskSpec) -> WorkerTaskSpec:
        """用会话级模型选择补齐 spec 的空缺（spec/run 覆盖优先）。

        优先级：``spec.provider_id/model``（编排层按角色路由/全局默认传下来的，
        即 run 级覆盖）> ``swarm_sessions.provider_id/model``（v14 会话选择）>
        供应商的 ``default_model``。只有 spec 缺字段时才查库；``db`` 未注入
        （纯内存测试）或会话不存在时原样返回，不伪造路由。
        """

        if self._db is None:
            return spec
        if spec.provider_id and spec.model:
            return spec
        try:
            session = await asyncio.to_thread(self._db.get_session, spec.session_id)
        except Exception:  # noqa: BLE001 - 读会话失败只意味着「没有会话选择」
            return spec
        if not isinstance(session, Mapping):
            return spec
        provider_id = str(spec.provider_id or session.get("provider_id") or "").strip()
        model = str(spec.model or session.get("model") or "").strip()
        if not provider_id:
            return spec
        if not model:
            provider = self._provider(provider_id)
            if provider is not None:
                model = str(getattr(provider, "default_model", "") or "").strip()
                if not model:
                    models = [
                        str(item).strip()
                        for item in (getattr(provider, "models", ()) or ())
                        if str(item).strip()
                    ]
                    model = models[0] if models else ""
        if provider_id == spec.provider_id and model == spec.model:
            return spec
        return replace(spec, provider_id=provider_id, model=model)

    def _provider(self, provider_id: str) -> Any:
        """取供应商配置；网关未实现 ``provider()`` 时返回 ``None``（不阻断旧测试）。"""

        try:
            return self._gateway.provider(provider_id)  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            return None

    def _provider_type(self, provider_id: str) -> str:
        provider = self._provider(provider_id)
        return str(getattr(provider, "type", "") or "").lower()

    async def _run_cli_worker(self, spec: WorkerTaskSpec) -> WorkerResult:
        """B-D8b：CLI 卡片执行器。判定权在 ``CliWorkerRunner``（DoD + 证据门禁）。"""

        runner = self._cli_worker_runner
        if runner is None:
            return WorkerResult(
                status="failed",
                error_code="CLI_WORKER_NOT_CONFIGURED",
                output="供应商类型为 cli_worker，但运行时未注入 CliWorkerRunner；拒绝伪造成功。",
            )
        provider = self._provider(spec.provider_id)
        cli_id = str(getattr(provider, "cli_id", "") or "")
        timeout_s = float(
            spec.timeout_seconds
            or getattr(provider, "timeout_s", 0)
            or CLI_WORKER_DEFAULT_TIMEOUT_S
        )
        try:
            report = await asyncio.to_thread(
                runner.run,
                spec.card_id,
                session_id=spec.session_id,
                cli_id=cli_id,
                timeout_s=timeout_s,
            )
        except Exception as exc:  # noqa: BLE001 - 执行器崩溃必须收敛成显式失败
            return WorkerResult(
                status="failed",
                error_code="CLI_WORKER_ERROR",
                output=f"CLI 卡片执行器异常：{type(exc).__name__}: {exc}",
            )
        if bool(getattr(report, "ok", False)):
            return WorkerResult(
                status="succeeded",
                turns=1,
                output=str(getattr(report, "summary", lambda: "")()),
            )
        codes = tuple(getattr(report, "failure_codes", lambda: ())())
        return WorkerResult(
            status="failed",
            turns=1,
            error_code=str(codes[0]) if codes else "CLI_WORKER_FAILED",
            output=str(getattr(report, "summary", lambda: "")())[:4000],
        )

    def _resolve_profile(self, role: str) -> RoleProfile:
        if self._profile_provider is not None:
            return self._profile_provider(role)
        if self._profiles:
            found = self._profiles.get(role)
            if found is not None:
                return found
            raise WorkerBudgetError(f"角色 {role!r} 没有档案，无法确定并发/预算上限")
        return default_profile(role)

    def _build_budget(self, spec: WorkerTaskSpec, profile: RoleProfile) -> WorkerBudget:
        max_turns = int(spec.max_turns or profile.max_turns)
        # ``delegation.max_iterations`` 是**硬上限**：与角色/规格预算取小。
        # 非法/缺失时保持原值（回落 role 值，绝不因为配置读坏而抛）。
        configured_iterations = self._delegation_int("max_iterations")
        if configured_iterations is not None:
            max_turns = min(max_turns, configured_iterations)
        timeout = int(spec.timeout_seconds or profile.timeout_seconds)
        resolution = self._resolve_context_window_detail(spec)
        try:
            return WorkerBudget(
                max_turns=max_turns,
                timeout_seconds=timeout,
                context_window=resolution.window,
                pressure_threshold=float(spec.pressure_threshold),
                output_reserve_tokens=int(spec.output_reserve_tokens),
                context_window_estimated=resolution.estimated,
                context_window_source=resolution.source,
                context_window_verified_at=resolution.verified_at,
                context_window_verified_source=resolution.verified_source,
            )
        except ValueError as exc:
            raise WorkerBudgetError(str(exc)) from exc

    def _resolve_context_window(self, spec: WorkerTaskSpec) -> tuple[int, bool, str]:
        """兼容旧签名：只返回 ``(window, estimated, source)``。"""

        resolution = self._resolve_context_window_detail(spec)
        return resolution.window, resolution.estimated, resolution.source

    def _resolve_context_window_detail(self, spec: WorkerTaskSpec) -> "_WindowResolution":
        """窗口来源优先级（**只有真实来源**才标 ``estimated=False``，可参与折叠）：

        1. ``spec.context_window``（调用方显式给出）；
        2. ``model_catalog`` 里该 provider/model/base_url 的实测窗口（来源
           ``endpoint`` / ``models_dev``，带 ``verified_at``）；
        3. ``config.agent.context_window``（用户在 config.yaml / 设置里显式配置）；
        4. 供应商类型默认值 → 仍是**估算**（``estimated=True``，不折叠）；
        5. 全局兜底 :data:`DEFAULT_CONTEXT_WINDOW` → 估算。

        目录查不到 / 查坏一律当作「没有这一层」，**绝不补一个窗口数字**。
        """

        if int(spec.context_window) > 0:
            return _WindowResolution(int(spec.context_window), False, "spec.context_window")

        catalog = self._catalog_window(spec)
        if catalog is not None:
            return _WindowResolution(
                catalog["context_window"],
                False,
                "model_catalog",
                catalog["verified_at"],
                catalog["source"],
            )

        try:
            configured = int(getattr(getattr(self._config, "agent", None), "context_window", 0) or 0)
        except (TypeError, ValueError):
            configured = 0
        if configured > 0:
            return _WindowResolution(configured, False, "config.agent.context_window")
        provider_type = self._provider_type(spec.provider_id)
        window = PROVIDER_CONTEXT_WINDOWS.get(provider_type)
        if window:
            return _WindowResolution(
                int(window), True, f"provider_type_default:{provider_type}"
            )
        return _WindowResolution(DEFAULT_CONTEXT_WINDOW, True, "default_context_window")

    def _catalog_window(self, spec: WorkerTaskSpec) -> Optional[dict[str, Any]]:
        """查模型窗口目录；未注入 ``paths``、文件缺失/损坏、无该模型都返回 ``None``。

        只有运行时装配了数据根（``paths``）才查目录：未注入时（单元测试/旧装配）
        不去读用户家目录，避免测试结果被机器上的真实目录污染。
        """

        if self._paths is None:
            return None
        provider_id = str(getattr(spec, "provider_id", "") or "").strip()
        model = str(getattr(spec, "model", "") or "").strip()
        base_url = ""
        if provider_id:
            provider = self._provider(provider_id)
            if provider is not None:
                if not model:
                    model = str(getattr(provider, "default_model", "") or "").strip()
                if not model:
                    # 与网关选模型的顺序一致：provider.models 的第一项。
                    models = list(getattr(provider, "models", ()) or ())
                    model = str(models[0]).strip() if models else ""
                base_url = str(getattr(provider, "base_url", "") or "")
        if not provider_id or not model:
            return None
        try:
            record = model_catalog.lookup(provider_id, model, base_url, paths=self._paths)
        except Exception:  # noqa: BLE001 - 目录读坏只意味着「没有真值」，不能阻断启动
            return None
        if not isinstance(record, Mapping):
            return None
        window = record.get("context_window")
        if not isinstance(window, int) or isinstance(window, bool) or window <= 0:
            return None
        return {
            "context_window": int(window),
            "verified_at": str(record.get("verified_at") or ""),
            "source": str(record.get("source") or ""),
        }

    def _delegation_raw(self, key: str) -> Any:
        """读 ``config.delegation.<key>``；配置缺失/不是对象时返回 ``None``。"""

        section = getattr(self._config, "delegation", None)
        if section is None:
            return None
        if isinstance(section, Mapping):
            return section.get(key)
        return getattr(section, key, None)

    def _delegation_int(self, key: str) -> Optional[int]:
        """把配置整数解析成正数；缺失/坏值/``<1`` 一律返回 ``None``（回落角色值，不抛）。"""

        raw = self._delegation_raw(key)
        if isinstance(raw, bool) or raw is None:
            return None
        try:
            value = int(raw)
        except (TypeError, ValueError):
            return None
        return value if value >= 1 else None

    def _children_semaphore(self) -> Optional[asyncio.Semaphore]:
        """``delegation.max_concurrent_children`` 的全局闸门（跨角色共享）。

        与每个角色的 ``RoleProfile.max_concurrent`` 信号量**同时获取**，生效并发
        因此是二者的较小值；配置读坏时返回 ``None``，只保留角色值。
        """

        limit = self._delegation_int("max_concurrent_children")
        if limit is None:
            return None
        if self._global_children_semaphore is None or self._global_children_limit != limit:
            self._global_children_semaphore = asyncio.Semaphore(limit)
            self._global_children_limit = limit
        return self._global_children_semaphore

    def _semaphore(self, role: str, max_concurrent: int) -> asyncio.Semaphore:
        semaphore = self._semaphores.get(role)
        if semaphore is None:
            semaphore = asyncio.Semaphore(max(1, int(max_concurrent)))
            self._semaphores[role] = semaphore
        return semaphore

    def _make_loop(
        self,
        spec: WorkerTaskSpec,
        worker_id: str,
        budget: WorkerBudget,
        queue: asyncio.Queue[Any],
    ) -> LocalWorkerLoop:
        executor = None
        if self._tool_executor_factory is not None:
            executor = self._tool_executor_factory(spec)
        kwargs: dict[str, Any] = {
            "worker_id": worker_id,
            "budget": budget,
            "db": self._db,
            "tool_executor": executor,
            "event_bus": self._event_bus,
            "steer_queue": queue,
            "policy": self._policy,
            "process_killer": self._process_killer,
            "on_compaction_stage": self._on_compaction_stage,
            "handoff": self._handoff,
            "config": self._config,
        }
        if self._loop_factory is not None:
            return self._loop_factory(spec, self._gateway, **kwargs)
        return LocalWorkerLoop(spec, self._gateway, **kwargs)

    async def _guarded(self, handle: _WorkerHandle) -> WorkerResult:
        semaphore = self._semaphore(handle.spec.role, handle.profile.max_concurrent)
        children_gate = self._children_semaphore()
        result: Optional[WorkerResult] = None
        info: dict[str, Any] = {}
        try:
            handle.status = "queued"
            # 先拿全局闸门再拿角色闸门：生效并发 = min(配置全局上限, 角色上限)。
            async with AsyncExitStack() as stack:
                if children_gate is not None:
                    await stack.enter_async_context(children_gate)
                await stack.enter_async_context(semaphore)
                handle.status = "running"
                handle.started_at = time.time()
                try:
                    async with asyncio.timeout(handle.budget.timeout_seconds):
                        result = await handle.loop.run()
                except TimeoutError:
                    handle.status = "timed_out"
                    info = await handle.loop.cleanup("timed_out")
                    result = self._terminal_result(handle, "timed_out", "WORKER_TIMEOUT")
                except asyncio.CancelledError:
                    # 取消可能在 loop 内部已被转成结构化收尾；这里统一出结果。
                    if handle.cancel_requested:
                        handle.status = "cancelled"
                        info = await handle.loop.cleanup("cancelled")
                        result = self._terminal_result(handle, "cancelled", "CANCELLED")
                    else:
                        raise
                else:
                    handle.status = result.status
                    info = await handle.loop.cleanup("finished")
        except asyncio.CancelledError:
            # 还在排队（等全局/角色闸门）就被取消：没有 loop 运行，仍按结构化取消返回。
            handle.status = "cancelled"
            info = await handle.loop.cleanup("cancelled")
            result = self._terminal_result(handle, "cancelled", "CANCELLED")
        finally:
            if result is None:  # pragma: no cover - 防御性兜底
                result = self._terminal_result(handle, "failed", "UNKNOWN")
                handle.status = "failed"
            elif handle.config_max_iterations and result.error_code == "MAX_TURNS":
                # 配置硬上限真的生效：显式标 stop_reason，别让上层误以为角色预算耗尽。
                result = replace(result, stop_reason="max_iterations(config)")
            handle.finished_at = time.time()
            handle.result = result
            await self._notify(handle, result, info)
        return result

    def _terminal_result(self, handle: _WorkerHandle, status: str, error_code: str) -> WorkerResult:
        loop = handle.loop
        tokens = int(loop.last_measurement.total_tokens) if loop.last_measurement else 0
        return WorkerResult(
            status=status,  # type: ignore[arg-type]
            turns=loop.turns,
            tokens=tokens,
            error_code=error_code,
            output=loop.last_output,
        )

    async def _notify(
        self,
        handle: _WorkerHandle,
        result: WorkerResult,
        info: Mapping[str, Any],
    ) -> None:
        sink = self._on_worker_finished
        if sink is None:
            return
        payload = {
            **dict(info),
            "worker_id": handle.worker_id,
            "session_id": handle.spec.session_id,
            "run_id": handle.spec.run_id,
            "card_id": handle.spec.card_id,
            "role": handle.spec.role,
            "status": result.status,
        }
        try:
            outcome: Any = sink(result, payload)
            if inspect.isawaitable(outcome):
                await outcome  # type: ignore[misc]
        except Exception as exc:  # noqa: BLE001 - 回调失败必须可观测，但不得吞掉终态
            handle.callback_error = f"{type(exc).__name__}: {exc}"

