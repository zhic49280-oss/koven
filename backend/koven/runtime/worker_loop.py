"""单 Card Worker 执行循环（05 P3-03 + A-008 + A-009）。

三件事必须在这里做对，否则后面全部返工：

1. **实时图文 ``steer``（01 §4.2）**：每轮 LLM 调用前排空 ``steer_queue``，带图片
   的 :class:`AttachmentRef` 读出真实字节并转成 ``image`` content block。图片读不到
   时**显式失败**（写一条 ``[image unavailable: ...]`` 文本并计数），绝不静默只发文本。
2. **预算只认 ``token_meter``（A-008）**：把本轮真正要发出去的 ``messages`` 投影成
   ``chat_turns`` 形状（``seq/role/content``），交给 ``TokenMeter`` 做 CJK 感知估算；
   阈值判断走 ``TokenMeter.pressure(...)``，本模块不出现任何「80%」之类的裸常量。
   provider 回报 usage 时带 ``based_on_seq`` 当锚点，只对锚点之后的增量重定价。
3. **压缩顺序固定（A-009）**：① 工具输出剪枝（确定性、零模型调用）→ ② 重新计量 →
   ③ 仍超阈值才折叠早期 turn → ④ 仍超阈值才 handoff（本轮 stub，但调用点在）。
   整个过程写 ``compaction_runs`` 写前日志：进入前 ``started``，每步推进
   ``pruned``/``summarized``，结束 ``committed`` 或 ``failed``；异常先把内存消息
   回滚到压缩前快照再写 ``failed``，因此不会留下「半折叠」历史。

数据库访问一律 ``asyncio.to_thread``（ARCHITECTURE §2 / 01 §4.2 并发铁律），
async 代码里不出现同步 ``sqlite3`` 调用。
"""

from __future__ import annotations

import asyncio
import base64
import copy
import hashlib
import inspect
import json
import os
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence, cast

from koven.core.memory_compactor import FoldResult, fold_session
from koven.core.token_meter import TokenMeasurement, TokenMeter, estimate_message
from koven.providers.errors import LLMError
from koven.providers.types import NormalizedChunk, TokenUsage, ToolCall, merge_tool_calls
from koven.schemas import WsEventEnvelope, WsEventType
from koven.runtime.interfaces import (
    ATTACHMENT_BLOCK_TYPE,
    DEFAULT_PRESSURE_THRESHOLD,
    ToolExecutionResult,
    ToolExecutor,
    ToolInvocation,
    WorkerResult,
    WorkerTaskSpec,
)

__all__ = [
    "ARCHIVED_TEMPLATE",
    "DEFAULT_CONTEXT_WINDOW",
    "DEFAULT_PRESSURE_THRESHOLD",
    "MAX_TOOL_CALL_CORRECTIONS",
    "CompactionOutcome",
    "CompactionPolicy",
    "LocalWorkerLoop",
    "ProcessRegistry",
    "ToolCallFormatError",
    "WorkerBudget",
    "cleanup_worktree_processes",
    "reap_orphan_compaction_runs",
]

#: 供应商类型 → 默认上下文窗口。**估算值**：只在 ``agent.context_window`` 与
#: ``spec.context_window`` 都没配置时用于阈值展示，标记 ``estimated``；
#: ``compression`` 不会拿估算窗口去折叠（见 ``LocalWorkerLoop._compression_window``）。
PROVIDER_CONTEXT_WINDOWS: dict[str, int] = {
    "openai": 128_000,
    "openai_compat": 128_000,
    "deepseek": 128_000,
    "anthropic": 200_000,
    "gemini": 1_000_000,
}
DEFAULT_CONTEXT_WINDOW = 128_000

#: 单张图片按固定开销计入上下文（真实计费随供应商与分辨率波动，这是保守常量的
#: **估算**，不是账单；见 A-008「误差预算」）。
IMAGE_TOKEN_ESTIMATE = 1_024

#: 剪枝占位符：``[Archived output -> ev-xxxxxxxx]``（证据编号存在时用真实编号）。
ARCHIVED_TEMPLATE = "[Archived output -> ev-{ref}]"

#: 只剪「早期」：最近 N 条工具结果永远保留原样，保证模型看得到刚跑的命令输出。
KEEP_RECENT_TOOL_RESULTS = 3

#: 会话折叠保留的最近消息条数**默认值**。实际值来自 ``config.yaml`` 的
#: ``compression.keep_recent_turns``；该键缺失时回落到这里的 10。
FOLD_KEEP_RECENT_MESSAGES = 10

#: 单条工具输出超过该字符数才值得剪（短输出剪了反而丢信息）。
DEFAULT_PRUNE_MIN_CHARS = 1_200

#: 工具调用参数非法 JSON 时最多纠错多少次；仍失败则整轮标记 MALFORMED_TOOL_CALL。
MAX_TOOL_CALL_CORRECTIONS = 2

#: 纠错提示：要求模型重发同一调用，参数必须是单个合法 JSON 对象。
TOOL_CALL_CORRECTION_PROMPT = (
    "Your previous tool call was rejected: {error}. "
    "Resend the tool call with `arguments` as a single valid JSON object "
    "(no markdown fences, no trailing text). If the task cannot be expressed "
    "as a valid tool call, answer with plain text instead. "
    "This is correction attempt {attempt}/{limit}."
)


class ToolCallFormatError(RuntimeError):
    """工具调用参数非法 JSON 且纠错次数耗尽（worker 终态 error_code 用）。"""

    code = "MALFORMED_TOOL_CALL"



# ---------------------------------------------------------------------------
# 预算 / 策略
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class WorkerBudget:
    """由 ``LocalAgentRuntime`` 从 ``RoleProfile`` + spec 合成后的生效预算。"""

    max_turns: int
    timeout_seconds: int
    context_window: int
    pressure_threshold: float = DEFAULT_PRESSURE_THRESHOLD
    output_reserve_tokens: int = 0
    #: 窗口是供应商默认值（非显式配置）时为 True，事件/日志里标 ``estimated``；
    #: 估算窗口不参与会话折叠（压缩只认真实窗口）。
    context_window_estimated: bool = False
    #: 窗口来源（``spec.context_window`` / ``model_catalog`` /
    #: ``config.agent.context_window`` / ``provider_type_default:<type>`` /
    #: ``default_context_window``），落进 ``compaction_runs.meta.window_source``，
    #: 便于事后区分真实/估算。
    context_window_source: str = ""
    #: 目录条目的校验时间与来源（``endpoint`` / ``models_dev``）；只有
    #: ``context_window_source="model_catalog"`` 时非空，随 ``session_fold`` 一起记录。
    context_window_verified_at: str = ""
    context_window_verified_source: str = ""

    def __post_init__(self) -> None:
        if int(self.max_turns) < 1:
            raise ValueError("WorkerBudget.max_turns 必须 >= 1")
        if int(self.timeout_seconds) < 1:
            raise ValueError("WorkerBudget.timeout_seconds 必须 >= 1")
        if int(self.context_window) < 1:
            raise ValueError("WorkerBudget.context_window 必须 >= 1")
        if not 0.0 < float(self.pressure_threshold) <= 1.0:
            raise ValueError("pressure_threshold 必须在 (0, 1] 区间")


@dataclass
class CompactionPolicy:
    """压缩动作的确定性参数（阈值在 :class:`WorkerBudget` + config 里）。

    ``fold_keep_recent_messages`` 只是**缺字段回落值**：实际值来自
    ``config.compression.keep_recent_turns``（见 ``LocalWorkerLoop.__init__``）。
    """

    prune_min_chars: int = DEFAULT_PRUNE_MIN_CHARS
    keep_recent_tool_results: int = KEEP_RECENT_TOOL_RESULTS
    fold_keep_recent_messages: int = FOLD_KEEP_RECENT_MESSAGES


@dataclass
class CompactionOutcome:
    """一次压缩的可观测结果（写日志 + 测试断言用）。"""

    triggered: bool = False
    reason: str = ""
    run_id: Optional[int] = None
    stages: tuple[str, ...] = ()
    pressure_before: float = 0.0
    pressure_after: float = 0.0
    freed_tokens: int = 0
    folded_messages: int = 0
    handoff_called: bool = False
    #: 本窗口内 ``fold_session`` 的真实结果（未启用时带 ``window_source`` 说明）
    session_fold: Optional[dict[str, Any]] = None


# ---------------------------------------------------------------------------
# token_meter 的只读表面
# ---------------------------------------------------------------------------


class _SurfaceTurns:
    """把 worker 的 ``messages`` 投影成 ``chat_turns`` 形状，仅供 TokenMeter 只读。

    ``TokenMeter`` 只依赖 ``list_turns(session_id, limit=...)`` 这一个方法；worker
    的历史是内存里的请求数组，不需要（也不应该）为了「量一下」往会话表里写脏行。
    投影时把图片块折算成固定 token 占位（见 :data:`IMAGE_TOKEN_ESTIMATE`），
    保证图片不会被当成 0 token 而低估上下文。
    """

    def __init__(self) -> None:
        self._rows: list[dict[str, Any]] = []

    def sync(self, messages: Sequence[Mapping[str, Any]]) -> None:
        rows: list[dict[str, Any]] = []
        for index, message in enumerate(messages, start=1):
            rows.append(
                {
                    "seq": index,
                    "role": str(message.get("role") or ""),
                    "content": _measure_content(message),
                }
            )
        self._rows = rows

    def list_turns(self, session_id: str = "", limit: int = 200) -> list[dict[str, Any]]:
        return self._rows[: int(limit)]

    @property
    def max_seq(self) -> int:
        return len(self._rows)

    @property
    def surface_tokens(self) -> int:
        return sum(estimate_message(row["role"], row["content"]) for row in self._rows)


def _measure_content(message: Mapping[str, Any]) -> str:
    """单条消息在计量器眼里的「文本等价物」。"""
    content = message.get("content")
    pieces: list[str] = []
    if isinstance(content, str):
        pieces.append(content)
    elif isinstance(content, (list, tuple)):
        for block in content:
            if not isinstance(block, Mapping):
                pieces.append(str(block))
                continue
            kind = str(block.get("type") or "")
            if kind == "text":
                pieces.append(str(block.get("text") or ""))
            elif kind == ATTACHMENT_BLOCK_TYPE:
                source = block.get("source") or {}
                mime = str(source.get("media_type") or "image")
                pieces.append(
                    f"[image {mime} {block.get('width') or 0}x{block.get('height') or 0}] "
                    # 4 ASCII chars ≈ 1 token：把图片固定开销折算成估算器看得懂的文本。
                    + "x" * (4 * IMAGE_TOKEN_ESTIMATE)
                )
            else:
                pieces.append(str(block))
    elif content is not None:
        pieces.append(str(content))
    tool_calls = message.get("tool_calls")
    if tool_calls:
        pieces.append(json.dumps(tool_calls, ensure_ascii=False, sort_keys=True, default=str))
    return "\n".join(piece for piece in pieces if piece)


# ---------------------------------------------------------------------------
# 子进程登记与清理
# ---------------------------------------------------------------------------


class ProcessRegistry:
    """本 worker 自己派生的子进程 pid 集合（只登记，绝不按名字猜）。"""

    def __init__(self) -> None:
        self._pids: set[int] = set()

    def register(self, pids: Iterable[int]) -> None:
        for pid in pids:
            value = int(pid)
            if value > 0:
                self._pids.add(value)

    def snapshot(self) -> tuple[int, ...]:
        return tuple(sorted(self._pids))

    def clear(self) -> tuple[int, ...]:
        pids = self.snapshot()
        self._pids.clear()
        return pids

    def __len__(self) -> int:
        return len(self._pids)


def _taskkill(pid: int) -> bool:
    """Windows：按 pid 杀整棵进程树（/T），不匹配命令行文本。"""
    try:
        completed = subprocess.run(
            ["taskkill", "/PID", str(int(pid)), "/T", "/F"],
            capture_output=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return completed.returncode == 0


def _posix_kill(pid: int) -> bool:
    try:
        os.kill(int(pid), 15)  # SIGTERM
    except (ProcessLookupError, PermissionError, OSError):
        return False
    return True


def cleanup_worktree_processes(
    pids: Iterable[int],
    *,
    killer: Optional[Callable[[int], bool]] = None,
) -> list[int]:
    """只杀掉传入的 pid 集合（本 worker 的子进程），返回真正杀掉的 pid。

    - 绝不按工作目录/命令行匹配进程（会误伤同机其他会话）；
    - pid 已退出、无权限都只是「没杀掉」，不抛异常；
    - ``killer`` 仅供测试注入。
    """
    killed: list[int] = []
    for pid in sorted({int(item) for item in pids if int(item) > 0}):
        try:
            ok = killer(pid) if killer is not None else (_taskkill(pid) if os.name == "nt" else _posix_kill(pid))
        except Exception:  # noqa: BLE001 - 清理失败不应覆盖原始超时/取消原因
            ok = False
        if ok:
            killed.append(pid)
    return killed


async def reap_orphan_compaction_runs(
    db: Any,
    *,
    older_than_seconds: float = 600.0,
    now: Optional[float] = None,
) -> list[dict[str, Any]]:
    """启动时清理 >10 分钟的 ``started`` 孤儿（A-009），返回被清掉的旧记录。"""
    orphans = await asyncio.to_thread(
        db.list_orphan_compaction_runs, older_than_seconds=older_than_seconds, now=now
    )
    reaped: list[dict[str, Any]] = []
    for row in orphans:
        try:
            await asyncio.to_thread(
                db.finish_compaction_run,
                int(row["id"]),
                stage="failed",
                error_code="ORPHANED",
                meta={"reason": "orphan_started_run"},
            )
        except ValueError:
            # 期间被别的进程正常结束：不是孤儿，忽略。
            continue
        reaped.append(row)
    return reaped


# ---------------------------------------------------------------------------
# Worker 循环
# ---------------------------------------------------------------------------


@dataclass
class _TurnOutcome:
    finished: bool
    text: str = ""


def _config_compression(config: Any) -> tuple[Optional[float], Optional[int]]:
    """从 ``config.compression`` 读 ``(max_context_ratio, keep_recent_turns)``。

    缺字段 / 非法值返回 ``None``，由调用方回落到运行时默认值
    （:data:`DEFAULT_PRESSURE_THRESHOLD` / :data:`FOLD_KEEP_RECENT_MESSAGES`）。
    不 import ``storage``：这里只做只读属性访问，保持 runtime 层依赖边界。
    """

    try:
        compression = getattr(config, "compression", None)
    except Exception:  # noqa: BLE001 - 损坏的配置对象按缺失处理
        return None, None
    if compression is None:
        return None, None
    ratio: Optional[float] = None
    keep: Optional[int] = None
    try:
        raw_ratio = getattr(compression, "max_context_ratio", None)
    except Exception:  # noqa: BLE001
        raw_ratio = None
    if raw_ratio is not None:
        try:
            value = float(raw_ratio)
        except (TypeError, ValueError):
            value = 0.0
        if 0.0 < value <= 1.0:
            ratio = value
    try:
        raw_keep = getattr(compression, "keep_recent_turns", None)
    except Exception:  # noqa: BLE001
        raw_keep = None
    if raw_keep is not None:
        try:
            value_int = int(raw_keep)
        except (TypeError, ValueError):
            value_int = -1
        if value_int >= 0:
            keep = value_int
    return ratio, keep


class LocalWorkerLoop:
    """一个 worker 的 LLM↔工具循环（每个 worker 独立实例，不共享可变状态）。"""

    def __init__(
        self,
        spec: WorkerTaskSpec,
        gateway: Any,
        *,
        worker_id: str,
        budget: WorkerBudget,
        db: Any = None,
        tool_executor: Optional[ToolExecutor] = None,
        event_bus: Any = None,
        steer_queue: Optional[asyncio.Queue[Any]] = None,
        policy: Optional[CompactionPolicy] = None,
        process_killer: Optional[Callable[[int], bool]] = None,
        on_compaction_stage: Optional[Callable[[str, Mapping[str, Any]], Any]] = None,
        handoff: Optional[Callable[[str], Any]] = None,
        config: Any = None,
    ) -> None:
        self.spec = spec
        self.worker_id = str(worker_id or spec.worker_id or "wk_local")
        self.budget = budget
        self._gateway = gateway
        self._db = db
        self._tool_executor = tool_executor
        self._event_bus = event_bus
        self._policy = policy or CompactionPolicy()
        self._process_killer = process_killer
        self._on_compaction_stage = on_compaction_stage
        self._handoff = handoff
        # 压缩阈值/保留轮数：config.yaml 优先，缺字段回落运行时默认值。
        # 0.75(UI) 曾经与 0.80(runtime) 各说各话；现在只有这一条解析。
        ratio, keep = _config_compression(config)
        self._pressure_threshold = (
            float(ratio) if ratio is not None else float(budget.pressure_threshold)
        )
        self._keep_recent_turns = (
            int(keep) if keep is not None else int(self._policy.fold_keep_recent_messages)
        )
        #: 上一次 guard_context 里 ``fold_session`` 的真实结果（测试/排障可见）。
        self.last_session_fold: Optional[dict[str, Any]] = None

        self.steer_queue: asyncio.Queue[Any] = steer_queue or asyncio.Queue()
        self.messages: list[dict[str, Any]] = []
        #: 每轮实际发给模型的 messages 快照（验收/排查用，深拷贝）。
        self.requests: list[list[dict[str, Any]]] = []
        self.processes = ProcessRegistry()
        self.outcomes: list[CompactionOutcome] = []
        self.handoff_calls = 0
        self.turns = 0
        self.attachment_errors: list[str] = []
        self.tool_call_corrections = 0
        self.last_output = ""
        self.last_measurement: Optional[TokenMeasurement] = None
        self.token_usage_total = 0

        self._surface = _SurfaceTurns()
        self._meter = TokenMeter(cast(Any, self._surface))
        self._usage_anchor = None
        self._overflow_compacted = False
        self._open_run_id: Optional[int] = None
        self._compaction_seq = 0
        self._closed = False

    # ---- 只读视图 -----------------------------------------------------

    @property
    def pressure(self) -> float:
        """当前压力（0..1），始终由 ``TokenMeter.pressure`` 计算。"""
        if not self.messages:
            return 0.0
        return self._meter.pressure(self.spec.session_id, self.budget.context_window)

    @property
    def open_compaction_run(self) -> Optional[int]:
        return self._open_run_id

    # ---- 主循环 -------------------------------------------------------

    async def run(self) -> WorkerResult:
        """跑满 ``max_turns`` 或直到模型不再请求工具。"""
        self._seed_messages()
        status: str = "failed"
        error_code = ""
        stop_reason = ""
        try:
            while self.turns < self.budget.max_turns:
                await self._drain_steers()
                await self.guard_context()
                outcome = await self._run_turn()
                self.turns += 1
                self.last_output = outcome.text or self.last_output
                if outcome.finished:
                    status = "succeeded"
                    break
            else:
                status = "fused"
                error_code = "MAX_TURNS"
                stop_reason = "max_turns"
        except asyncio.CancelledError:
            await self._abort_open_run("CANCELLED")
            raise
        except Exception as exc:  # noqa: BLE001 - 统一转成结构化失败
            status = "failed"
            error_code = _error_code(exc)
            import logging

            logging.getLogger("koven.runtime.worker_loop").exception(
                "worker failed (code=%s): %s", error_code, exc
            )
            if not self.last_output:
                self.last_output = f"worker error: {error_code} ({type(exc).__name__}: {exc})"[:2000]
            await self._abort_open_run(error_code)
        finally:
            self._sync_surface()
            self._refresh_measurement()
        return WorkerResult(
            status=status,  # type: ignore[arg-type]
            turns=self.turns,
            tokens=int(self.last_measurement.total_tokens) if self.last_measurement else 0,
            error_code=error_code,
            output=self.last_output,
            stop_reason=stop_reason,
        )

    def _seed_messages(self) -> None:
        header = (
            f"[Card {self.spec.card_id or '-'} · role={self.spec.role} · "
            f"stage={self.spec.stage or '-'} · worker={self.worker_id}]\n\n"
            f"## Goal\n{self.spec.goal}\n\n"
            f"## Workspace\n{self.spec.working_directory}"
        )
        if self.spec.ownership_globs:
            header += "\n\n## Ownership\n" + "\n".join(f"- {glob}" for glob in self.spec.ownership_globs)
        self.messages = [
            {"role": "system", "content": self.spec.system_context},
            {"role": "user", "content": header},
        ]
        self._surface.sync(self.messages)

    # ---- steer --------------------------------------------------------

    async def _drain_steers(self) -> int:
        """非阻塞排空 steer 队列，按到达顺序插入为 user 消息。"""
        drained = 0
        while True:
            try:
                payload = self.steer_queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            self.messages.append(await self._steer_message(payload))
            drained += 1
        if drained:
            self._sync_surface()
            # 历史变了，旧 usage 锚点不再覆盖当前 surface。
            self._usage_anchor = None
        return drained

    async def _steer_message(self, payload: Any) -> dict[str, Any]:
        text = str(getattr(payload, "text", "") or "").strip()
        author = str(getattr(payload, "author", "user") or "user")
        attachments = tuple(cast(Sequence[Any], getattr(payload, "attachments", None) or ()))
        label = f"[{author.capitalize()} Live Steer]"
        blocks: list[dict[str, Any]] = []
        if attachments:
            blocks.append({"type": "text", "text": f"{label}\n{text}".strip()})
            for ref in attachments:
                try:
                    data = await asyncio.to_thread(Path(str(ref.local_path)).read_bytes)
                except OSError as exc:
                    # 不静默丢图：把失败写进会话文本并计数，模型与编排层都能看到。
                    self.attachment_errors.append(f"{ref.id}: {exc}")
                    blocks.append(
                        {
                            "type": "text",
                            "text": f"[image unavailable: {ref.id} ({ref.mime_type}) — {exc}]",
                        }
                    )
                    continue
                blocks.append(
                    {
                        "type": ATTACHMENT_BLOCK_TYPE,
                        "source": {
                            "type": "base64",
                            "media_type": str(ref.mime_type),
                            "data": base64.b64encode(data).decode("ascii"),
                        },
                        "width": int(ref.width),
                        "height": int(ref.height),
                        "attachment_id": ref.id,
                    }
                )
            content: Any = blocks
        else:
            content = f"{label}\n{text}".strip()
        return {
            "role": "user",
            "content": content,
            "steer": True,
            "attachment_ids": [ref.id for ref in attachments],
        }

    # ---- 单轮 LLM + 工具 ----------------------------------------------

    async def _run_turn(self) -> _TurnOutcome:
        self._sync_surface()
        request_messages = copy.deepcopy(self.messages)
        self.requests.append(request_messages)
        sent_seq = self._surface.max_seq
        tool_definitions = self._tool_definitions()

        corrections = 0
        while True:
            text, tool_chunks, usage, compacted = await self._stream_once(
                request_messages, tool_definitions
            )
            try:
                tool_calls = merge_tool_calls(tool_chunks)
                break
            except ValueError as exc:
                # 非法 JSON 不猜、不修补：把错误回灌给模型，最多纠错 2 次。
                corrections += 1
                if corrections > MAX_TOOL_CALL_CORRECTIONS:
                    raise ToolCallFormatError(
                        f"MALFORMED_TOOL_CALL: {exc} "
                        f"(after {MAX_TOOL_CALL_CORRECTIONS} corrections)"
                    ) from exc
                self.tool_call_corrections += 1
                self.messages.append({"role": "assistant", "content": text})
                self.messages.append(
                    {
                        "role": "user",
                        "content": TOOL_CALL_CORRECTION_PROMPT.format(
                            error=str(exc)[:300],
                            attempt=corrections,
                            limit=MAX_TOOL_CALL_CORRECTIONS,
                        ),
                    }
                )
                self._sync_surface()
                request_messages = copy.deepcopy(self.messages)
                self.requests.append(request_messages)
                sent_seq = self._surface.max_seq
                continue

        if compacted:
            # 压缩重发后 surface 已换，旧 usage 锚点不再对应当前消息。
            sent_seq = self._surface.max_seq
        if usage.prompt_tokens > 0:
            self._usage_anchor = {
                "prompt_tokens": int(usage.prompt_tokens),
                "cached_tokens": int(usage.cached_tokens),
                # 这次 usage 覆盖的正是发出去的那 sent_seq 条消息。
                "based_on_seq": sent_seq,
            }
        self.token_usage_total += int(usage.total_tokens)

        assistant: dict[str, Any] = {"role": "assistant", "content": text}
        if tool_calls:
            assistant["tool_calls"] = [
                {
                    "id": call.id or f"call_{call.index}",
                    "type": "function",
                    "function": {
                        "name": call.name,
                        "arguments": (
                            call.arguments
                            if isinstance(call.arguments, str)
                            else json.dumps(call.arguments, ensure_ascii=False)
                        ),
                    },
                }
                for call in tool_calls
            ]
        self.messages.append(assistant)

        if not tool_calls:
            self._sync_surface()
            self._refresh_measurement()
            return _TurnOutcome(finished=True, text=text)

        for call in tool_calls:
            self.messages.append(await self._execute_tool(call))
        self._sync_surface()
        self._refresh_measurement()
        return _TurnOutcome(finished=False, text=text)

    async def _stream_once(
        self,
        messages: Sequence[Mapping[str, Any]],
        tool_definitions: Sequence[Mapping[str, Any]],
    ) -> tuple[str, list[NormalizedChunk], TokenUsage, bool]:
        """发一次流式请求并收齐 text/tool 增量；超窗时由网关回调强制压缩后重发。"""
        text_parts: list[str] = []
        tool_chunks: list[NormalizedChunk] = []
        usage = TokenUsage()
        self._overflow_compacted = False
        async for chunk in self._gateway.stream_chat(
            messages,
            tool_definitions or None,
            provider_id=self.spec.provider_id,
            model=self.spec.model,
            purpose="chat",
            session_id=self.spec.session_id,
            run_id=self.spec.run_id,
            card_id=self.spec.card_id,
            # 角色档案档位（编排层已按 profile > config.yaml > 不传 解析）；
            # None 表示不向供应商发该参数。
            reasoning_effort=getattr(self.spec, "reasoning_effort", None),
            temperature=None,
            on_context_overflow=self._compact_for_overflow,
        ):
            if chunk.kind == "text" and chunk.text:
                text_parts.append(chunk.text)
            elif chunk.kind == "usage" and chunk.usage is not None:
                usage = chunk.usage
            elif chunk.kind == "tool_call_delta":
                tool_chunks.append(chunk)
        return "".join(text_parts), tool_chunks, usage, self._overflow_compacted

    async def _compact_for_overflow(
        self, messages: Sequence[Mapping[str, Any]], error: LLMError
    ) -> Sequence[Mapping[str, Any]]:
        """网关超窗回调：强制走一次压缩管线，返回压缩后的完整历史。

        压缩失败不吞：网关会把它变成 ``UNKNOWN``；压缩后仍超窗由网关负责
        「只重试一次」的上限，不会形成压缩死循环。
        """
        await self.guard_context(force=True, reason="overflow")
        self._overflow_compacted = True
        self.requests.append(copy.deepcopy(self.messages))
        return copy.deepcopy(self.messages)

    def _tool_definitions(self) -> list[Mapping[str, Any]]:
        if self._tool_executor is None:
            return []
        try:
            return list(self._tool_executor.tool_definitions())
        except Exception:  # noqa: BLE001 - 工具 schema 坏了不应拖垮对话
            return []

    async def _execute_tool(self, call: ToolCall) -> dict[str, Any]:
        arguments = call.parsed if isinstance(call.parsed, Mapping) else {}
        if self._tool_executor is None:
            result = ToolExecutionResult(
                tool_name=call.name,
                ok=False,
                content="[tool executor unavailable — P3-06 ToolSandbox 尚未接入]",
                error_code="NO_TOOL_EXECUTOR",
            )
        else:
            self._emit(
                WsEventType.tool_started,
                {"tool": call.name, "call_id": call.id, "worker_id": self.worker_id},
            )
            result = await self._tool_executor.execute(
                ToolInvocation(tool_name=call.name, arguments=arguments, call_id=call.id),
                worker_id=self.worker_id,
                working_directory=self.spec.working_directory,
            )
            self._emit(
                WsEventType.tool_completed,
                {
                    "tool": call.name,
                    "call_id": call.id,
                    "worker_id": self.worker_id,
                    "ok": bool(result.ok),
                    "error_code": result.error_code,
                    "activity_kind": result.activity_kind,
                },
            )
        if result.child_pids:
            self.processes.register(result.child_pids)
        message: dict[str, Any] = {
            "role": "tool",
            "tool_call_id": call.id or f"call_{call.index}",
            "name": call.name,
            "content": (
                f"[evidence_id={result.evidence_id}]\n{result.content or ''}"
                if result.evidence_id
                else str(result.content or "")
            ),
            "ok": bool(result.ok),
        }
        if result.evidence_id:
            message["evidence_id"] = str(result.evidence_id)
        return message

    # ---- 预算 / 压缩 ---------------------------------------------------

    def _sync_surface(self) -> None:
        self._surface.sync(self.messages)

    def _refresh_measurement(self) -> None:
        if not self.messages:
            return
        self.last_measurement = self._meter.measure(
            self.spec.session_id,
            context_window=self.budget.context_window,
            provider_usage=self._usage_anchor,
            output_reserve=self.budget.output_reserve_tokens,
        )

    def _estimated_tokens(self) -> int:
        """纯估算的 surface tokens（不带 usage 锚点，压缩前后对比用）。"""
        measurement = self._meter.measure(
            self.spec.session_id,
            context_window=self.budget.context_window,
            provider_usage=None,
            output_reserve=0,
        )
        return int(measurement.surface_tokens)

    async def guard_context(self, *, force: bool = False, reason: str = "pressure") -> Optional[CompactionOutcome]:
        """A-009 压缩管线；未达阈值直接返回 ``None``（零压缩、零模型调用）。

        ``force=True`` 用于供应商回报超窗（估算器可能低估）：跳过阈值直接压缩，
        但 handoff/hard-trim 仍只在真正 >= 阈值时执行。
        """
        pressure_before = self.pressure
        threshold = 0.0 if force else self._pressure_threshold
        if not force and pressure_before < threshold:
            # 未超预算：不调用 fold_session、不写任何表（与 A-009 一致）。
            self.last_session_fold = None
            return None

        self._compaction_seq += 1
        snapshot = copy.deepcopy(self.messages)
        before_tokens = self._estimated_tokens()
        stage_log: list[str] = ["started"]
        run_id = await self._start_compaction_run(pressure_before, before_tokens, reason=reason)
        self._open_run_id = run_id
        folded_messages = 0
        handoff_called = False
        session_fold: Optional[dict[str, Any]] = None

        try:
            await self._notify_stage(
                "started",
                {
                    "run_id": run_id,
                    "pressure": pressure_before,
                    "threshold": threshold if not force else self._pressure_threshold,
                    "context_window": self.budget.context_window,
                    "estimated": self.budget.context_window_estimated,
                    "window_source": self._compression_window()[1],
                    "keep_recent_turns": self._keep_recent_turns,
                },
            )

            # ④ 真实会话折叠（fold_session，零 LLM）：阈值/保留轮数来自 config，
            # 未超预算时它自己返回 folded=False 且不写表；窗口未知则明确记「未启用」。
            session_fold = await self._run_handoff()
            self.last_session_fold = session_fold
            await self._notify_stage("session_fold", dict(session_fold or {}))

            # ① 确定性剪枝：零模型调用。
            freed, pruned_from, pruned_to = self._prune_tool_outputs()
            self._sync_surface()
            pressure_pruned = self.pressure
            await self._advance_compaction_run(
                run_id,
                "pruned",
                freed,
                pressure_pruned,
                shadowed_from_seq=pruned_from,
                shadowed_to_seq=pruned_to,
                kind="tool_output_prune",
            )
            stage_log.append("pruned")
            await self._notify_stage("pruned", {"pressure": pressure_pruned, "freed_tokens": freed})

            # ② 重新计量后仍超阈值 → ③ 确定性折叠早期 turn（仍然零模型调用）。
            if pressure_pruned >= threshold:
                folded_messages, fold_freed, fold_from, fold_to = self._fold_early_turns()
                self._sync_surface()
                pressure_folded = self.pressure
                await self._advance_compaction_run(
                    run_id,
                    "summarized",
                    max(0, fold_freed),
                    pressure_folded,
                    shadowed_from_seq=fold_from,
                    shadowed_to_seq=fold_to,
                    kind="deterministic_fold",
                    folded_messages=folded_messages,
                )
                stage_log.append("summarized")
                await self._notify_stage(
                    "summarized",
                    {"pressure": pressure_folded, "folded_messages": folded_messages, "method": "fold"},
                )

                # ⑤ 折叠后仍超阈值 → 可选 LLM handoff（只在显式开启时调用）。
                if pressure_folded >= self._pressure_threshold and self.spec.handoff_enabled:
                    handoff_called = True
                    self.handoff_calls += 1
                    await self._call_llm_handoff()
                    pressure_folded = self.pressure

                if pressure_folded >= self._pressure_threshold:
                    trimmed = self._hard_trim()
                    if trimmed:
                        self._sync_surface()
                        pressure_folded = self.pressure
            else:
                pressure_folded = pressure_pruned

            self._sync_surface()
            after_tokens = self._estimated_tokens()
            freed_total = max(0, before_tokens - after_tokens)
            pressure_after = self.pressure
            row = await self._finish_compaction_run(
                run_id,
                "committed",
                freed_total,
                {
                    "pressure_before": pressure_before,
                    "pressure_after": pressure_after,
                    "stages": stage_log,
                },
            )
            stage_log.append("committed")
            await self._notify_stage(
                "committed",
                {"pressure": pressure_after, "freed_tokens": freed_total, "stages": stage_log},
            )
            self._open_run_id = None
            # surface 已变，旧 usage 锚点作废。
            self._usage_anchor = None
            outcome = CompactionOutcome(
                triggered=True,
                reason=reason,
                run_id=run_id,
                stages=tuple(stage_log),
                pressure_before=pressure_before,
                pressure_after=pressure_after,
                freed_tokens=freed_total,
                folded_messages=folded_messages,
                handoff_called=handoff_called,
                session_fold=session_fold,
            )
            if row is None:
                outcome.run_id = run_id
            self.outcomes.append(outcome)
            return outcome
        except BaseException as exc:
            # 回滚未提交的消息替换：绝不留下「半折叠」历史（A-009 硬验收）。
            self.messages = snapshot
            self._sync_surface()
            self._usage_anchor = None
            code = "CANCELLED" if isinstance(exc, asyncio.CancelledError) else _error_code(exc)
            await self._finish_compaction_run(
                run_id, "failed", 0, {"pressure_before": pressure_before}, error_code=code
            )
            self._open_run_id = None
            await self._notify_stage("failed", {"error_code": code})
            raise

    def _prune_tool_outputs(self) -> tuple[int, Optional[int], Optional[int]]:
        """① 把早期超长工具输出替成 ``[Archived output -> ev-xxxx]``。

        返回 ``(释放 token, 首个被替换的 seq, 末个被替换的 seq)``；seq 与
        ``chat_turns`` 投影一致（1 起），供 ``compaction_runs.shadowed_*`` 记录
        到底动了哪一段历史。
        """
        indexes = [
            index
            for index, message in enumerate(self.messages)
            if str(message.get("role") or "") == "tool" and not message.get("archived")
        ]
        protected = set(indexes[-max(0, int(self._policy.keep_recent_tool_results)) :])
        freed = 0
        touched: list[int] = []
        for index in indexes:
            if index in protected:
                continue
            message = self.messages[index]
            content = str(message.get("content") or "")
            if len(content) <= int(self._policy.prune_min_chars):
                continue
            evidence_id = str(message.get("evidence_id") or "")
            ref = (
                evidence_id[3:]
                if evidence_id.startswith("ev-") and len(evidence_id) > 3
                else hashlib.sha1(
                    f"{message.get('tool_call_id') or ''}:{content}".encode("utf-8")
                ).hexdigest()[:8]
            )
            placeholder = ARCHIVED_TEMPLATE.format(ref=ref)
            before = estimate_message("tool", content)
            after = estimate_message("tool", placeholder)
            message["content"] = placeholder
            message["archived"] = True
            message["original_chars"] = len(content)
            message["original_tokens"] = before
            message["archive_ref"] = f"ev-{ref}"
            freed += max(0, before - after)
            touched.append(index + 1)
        if not touched:
            return 0, None, None
        return freed, min(touched), max(touched)

    def _fold_early_turns(self) -> tuple[int, int, Optional[int], Optional[int]]:
        """③ 确定性折叠早期 turn（摘要行，不调模型）。

        返回 ``(折叠条数, 释放 token, shadowed_from_seq, shadowed_to_seq)``。
        """
        head = self._protected_head_count()
        keep_tail = max(0, int(self._keep_recent_turns))
        stop = len(self.messages) - keep_tail
        if stop - head < 2:
            return 0, 0, None, None
        folded = self.messages[head:stop]
        lines: list[str] = []
        for message in folded:
            role = str(message.get("role") or "")
            text = str(message.get("content") or "").replace("\n", " ").strip()
            if message.get("archived"):
                text = f"{text} (archived {message.get('archive_ref')})"
            lines.append(f"- {role}: {text[:100]}")
        summary = (
            f"[Context folded — {len(folded)} earlier messages, deterministic, no model call]\n"
            + "\n".join(lines)[:2_000]
        )
        placeholder = {"role": "user", "content": summary, "folded": True}
        before = sum(estimate_message(m.get("role"), _measure_content(m)) for m in folded)
        after = estimate_message("user", summary)
        self.messages[head:stop] = [placeholder]
        return len(folded), max(0, before - after), head + 1, stop

    def _hard_trim(self) -> int:
        """最后防线：仍超阈值时按「最旧优先」丢弃未保护消息（确定性）。"""
        dropped = 0
        head = self._protected_head_count()
        keep_tail = max(0, int(self._keep_recent_turns))
        while self.pressure >= 1.0 and len(self.messages) - keep_tail > head:
            self.messages.pop(head)
            self._sync_surface()
            dropped += 1
            if dropped > 500:  # pragma: no cover - 防御性上限
                break
        return dropped

    def _protected_head_count(self) -> int:
        """永不裁剪的头部：system context + 含 Card Header/Contract 的首个 user。"""
        return 2 if len(self.messages) >= 2 else len(self.messages)

    def _compression_window(self) -> tuple[int, str]:
        """压缩可用的真实窗口与来源。

        ``WorkerBudget.context_window`` 可能是供应商类型默认值的**估算**
        （``context_window_estimated=True``）。压缩只认真实窗口：估算值一律
        视为「未知」，返回 ``(0, 来源说明)``，由调用方记录「未启用」。
        """

        source = str(getattr(self.budget, "context_window_source", "") or "")
        window = int(getattr(self.budget, "context_window", 0) or 0)
        if window <= 0 or bool(getattr(self.budget, "context_window_estimated", False)):
            return 0, source or "estimated_default"
        return window, source or "explicit"

    async def _fold_persisted_session(self) -> dict[str, Any]:
        """真实调用 :func:`koven.core.memory_compactor.fold_session`（零 LLM）。

        阈值 / 保留轮数来自 ``config.compression``（缺字段回落运行时默认），
        窗口来自 :meth:`_compression_window`。未超预算时 ``fold_session`` 自己
        返回 ``folded=False`` 且**不写任何表**，所以这里不需要额外门禁。
        """

        window, source = self._compression_window()
        if self._db is None:
            return {"enabled": False, "window_source": "no_db", "folded": False, "reason": "no_db"}
        if window <= 0:
            # 没有真实窗口就不折叠（绝不拿 128k 之类的估算值冒充真实配置）。
            return {
                "enabled": False,
                "window_source": source,
                "folded": False,
                "reason": "context_window_unavailable",
            }
        result: FoldResult = await asyncio.to_thread(
            fold_session,
            self._db,
            self.spec.session_id,
            context_window=window,
            pressure_threshold=self._pressure_threshold,
            keep_recent_turns=self._keep_recent_turns,
            run_id=self.spec.run_id,
        )
        fold: dict[str, Any] = {
            "enabled": True,
            "window_source": source,
            "context_window": window,
            "pressure_threshold": self._pressure_threshold,
            "keep_recent_turns": self._keep_recent_turns,
            "folded": bool(result.folded),
            "folded_count": int(result.folded_count),
            "compaction_run_id": result.compaction_run_id,
            "pressure_before": result.pressure_before,
            "reason": result.reason,
        }
        # 命中模型窗口目录时：把「这个窗口是谁、什么时候验的」一起留痕，
        # 事后能区分 endpoint 实测 / models.dev 注册表，而不是一个孤立数字。
        verified_at = str(getattr(self.budget, "context_window_verified_at", "") or "")
        if verified_at:
            fold["verified_at"] = verified_at
            fold["source"] = str(
                getattr(self.budget, "context_window_verified_source", "") or ""
            )
        return fold

    async def _run_handoff(self) -> dict[str, Any]:
        """④ 原 handoff stub 的真实实现：确定性 ``fold_session``（零 LLM）。

        未超预算 → ``folded=False`` 不写表；窗口未知 → 明确记录
        ``window_source`` 并跳过；可选 LLM handoff 由 :meth:`_call_llm_handoff`
        单独负责，只有 ``handoff_enabled`` 且折叠后仍超阈值时才调用。
        """

        return await self._fold_persisted_session()

    async def _call_llm_handoff(self) -> None:
        """可选 LLM handoff（唯一模型调用点；默认关闭）。"""

        index_text = "\n".join(
            str(message.get("content") or "") for message in self.messages[self._protected_head_count() :]
        )[:8_000]
        if self._handoff is None:
            return
        outcome = self._handoff(index_text)
        if inspect.isawaitable(outcome):
            await outcome

    # ---- compaction_runs 写前日志 --------------------------------------

    async def _start_compaction_run(
        self, pressure: float, before_tokens: int, *, reason: str = "pressure"
    ) -> Optional[int]:
        if self._db is None:
            return None
        return await asyncio.to_thread(
            self._db.start_compaction_run,
            session_id=self.spec.session_id,
            run_id=self.spec.run_id,
            wave_no=0,
            reason=reason,
            meta={
                "worker_id": self.worker_id,
                "card_id": self.spec.card_id,
                "pressure_before": pressure,
                "estimated_tokens_before": before_tokens,
                "context_window": self.budget.context_window,
                # A-008：窗口来自供应商默认值而非显式配置时必须可辨识。
                "context_window_estimated": self.budget.context_window_estimated,
                "window_source": self._compression_window()[1],
                # 实际生效的压缩参数（来自 config.compression；缺字段才是默认值）。
                "pressure_threshold": self._pressure_threshold,
                "keep_recent_turns": self._keep_recent_turns,
            },
        )

    async def _advance_compaction_run(
        self,
        run_id: Optional[int],
        stage: str,
        freed_tokens: int,
        pressure: float,
        *,
        shadowed_from_seq: Optional[int] = None,
        shadowed_to_seq: Optional[int] = None,
        **detail: Any,
    ) -> None:
        if self._db is None or run_id is None:
            return
        await asyncio.to_thread(
            self._db.advance_compaction_run,
            run_id,
            stage,
            shadowed_from_seq=shadowed_from_seq,
            shadowed_to_seq=shadowed_to_seq,
            freed_tokens=int(freed_tokens),
            meta={"pressure_after": pressure, **detail},
        )

    async def _finish_compaction_run(
        self,
        run_id: Optional[int],
        stage: str,
        freed_tokens: int,
        meta: Mapping[str, Any],
        *,
        error_code: str = "",
    ) -> Optional[dict[str, Any]]:
        if self._db is None or run_id is None:
            return None
        kwargs: dict[str, Any] = {
            "stage": stage,
            "freed_tokens": int(freed_tokens),
            "meta": dict(meta),
        }
        if error_code:
            kwargs["error_code"] = error_code
        return await asyncio.to_thread(self._db.finish_compaction_run, run_id, **kwargs)

    async def _abort_open_run(self, error_code: str) -> None:
        """取消/异常收尾：把仍在 ``started/pruned/summarized`` 的压缩行写成 failed。"""
        run_id = self._open_run_id
        if run_id is None:
            return
        self._open_run_id = None
        try:
            await self._finish_compaction_run(
                run_id, "failed", 0, {"reason": "worker_aborted"}, error_code=error_code
            )
        except Exception:  # noqa: BLE001 - 收尾失败不能掩盖原始取消原因
            pass

    # ---- 通知 / 事件 ---------------------------------------------------

    async def _notify_stage(self, stage: str, info: Mapping[str, Any]) -> None:
        hook = self._on_compaction_stage
        if hook is None:
            return
        try:
            outcome = hook(stage, dict(info))
            if inspect.isawaitable(outcome):
                await outcome
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - 观察者异常不得改变压缩语义
            return

    def _emit(self, event_type: WsEventType, payload: Mapping[str, Any]) -> None:
        if self._event_bus is None:
            return
        try:
            envelope = WsEventEnvelope.model_validate(
                {
                    "seq": 0,
                    "ts": time.time(),
                    "project_id": self.spec.project_id,
                    "session_id": self.spec.session_id,
                    "run_id": self.spec.run_id or None,
                    "card_id": self.spec.card_id or None,
                    "actor": self.spec.role or "worker",
                    "type": event_type,
                    "payload": {**dict(payload), "worker_id": self.worker_id},
                }
            )
            self._event_bus.publish(envelope)
        except Exception:  # noqa: BLE001 - 事件流故障不能中断 worker
            return

    # ---- 清理 ----------------------------------------------------------

    async def cleanup(self, reason: str = "") -> dict[str, Any]:
        """杀掉本 worker 的子进程并清空 pid 集合（幂等）。"""
        if self._closed:
            return {"reason": reason, "pids": [], "killed": []}
        self._closed = True
        pids = self.processes.clear()
        killed: list[int] = []
        if pids:
            killed = await asyncio.to_thread(
                cleanup_worktree_processes, pids, killer=self._process_killer
            )
        return {"reason": reason, "pids": list(pids), "killed": killed}


def _error_code(exc: BaseException) -> str:
    code = getattr(exc, "code", None)
    if code is not None:
        value = getattr(code, "value", None)
        return str(value if value is not None else code)
    name = type(exc).__name__
    if name == "CancelledError":
        return "CANCELLED"
    if name == "TimeoutError":
        return "TIMEOUT"
    return name.upper()
