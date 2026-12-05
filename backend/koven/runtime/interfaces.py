"""``AgentRuntime`` 抽象契约（05 P3-03，逐字对齐 ``01`` §4.2 的对外语义）。

本模块是 **runtime 层对编排层的唯一收口**：``KovenOrchestrator``（P3-04）只认
:class:`AgentRuntime` 协议，测试用 ``FakeAgentRuntime`` 实现同一协议即可替换。

与 ``01`` §4.2 的差异只有两处，且都是收紧而非放宽：

1. **任务规格**：§4.2 的 ``WorkerTaskSpec`` 保留全部字段；``max_turns`` /
   ``timeout_seconds`` 允许填 ``0``，表示「交给 ``RoleProfile`` 决定」——
   模型与预算的单一事实源是 ``roles/profiles.py``（05 P3-01），编排层不应再抄
   一份 40 轮 / 300 秒的硬编码。
2. **结果对象**：``WorkerResult`` 只暴露 ``status / turns / tokens /
   error_code / output`` 五个字段（验收口径要求），其余运行细节（用了哪个
   worker_id、杀了哪些子进程、压缩了几次）走结构化回调与事件，不塞进结果。

``ToolExecutor`` 本轮只定义协议（05 P3-06 才实现真工具）：``LocalWorkerLoop``
通过它执行工具调用并收集 ``child_pids``，用于取消/超时时**按 pid 集合**精确
清理本 worker 的子进程。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Literal, Mapping, Protocol, Sequence, runtime_checkable

__all__ = [
    "ATTACHMENT_BLOCK_TYPE",
    "DEFAULT_PRESSURE_THRESHOLD",
    "AgentRuntime",
    "AttachmentRef",
    "SteerPayload",
    "ToolExecutionResult",
    "ToolExecutor",
    "ToolInvocation",
    "WorkerFinishedCallback",
    "WorkerFinishedSink",
    "WorkerResult",
    "WorkerStatus",
    "WorkerTaskSpec",
]

#: 消息里图片内容块的 ``type``（内部统一格式，适配器再转各供应商方言）。
ATTACHMENT_BLOCK_TYPE = "image"

#: 压缩触发压力默认值（0.80）。**来源**：``config.yaml`` 的
#: ``compression.max_context_ratio``；该键缺失/非法时才回落到这里
#: （解析在 :mod:`koven.runtime.worker_loop`，落库的
#: ``compaction_runs.meta.pressure_threshold`` 记录实际生效值）。
#: 阈值只允许在这一处定义，不要在别处再写 0.75/0.8 之类的裸数字。
DEFAULT_PRESSURE_THRESHOLD = 0.80

WorkerStatus = Literal["succeeded", "failed", "fused", "cancelled", "timed_out"]


@dataclass(frozen=True)
class AttachmentRef:
    """一张已落盘图片的引用（P1-07 ``AttachmentStore`` 产出，只读）。"""

    id: str
    mime_type: str  # e.g. "image/png"
    local_path: str  # %LOCALAPPDATA%\Koven\attachments\<session>\<id>.png
    width: int = 0
    height: int = 0

    def __post_init__(self) -> None:
        if not str(self.id or "").strip():
            raise ValueError("AttachmentRef.id 不能为空")
        mime = str(self.mime_type or "").strip().lower()
        if not mime.startswith("image/"):
            # P1-07 只放行四种安全位图；这里不接受任何可执行/文本类型。
            raise ValueError(f"AttachmentRef.mime_type 必须是 image/*：{self.mime_type!r}")
        if not str(self.local_path or "").strip():
            raise ValueError("AttachmentRef.local_path 不能为空")
        if int(self.width) < 0 or int(self.height) < 0:
            raise ValueError("AttachmentRef 宽高不能为负")


@dataclass(frozen=True)
class SteerPayload:
    """用户/总控在 Worker 运行中注入的一条实时图文评论。

    ``attachments`` 必须真实转成下一轮请求里的 image block——05 P3-03 的
    防敷衍红线明确禁止「只传文本、丢掉图片」。
    """

    text: str
    attachments: tuple[AttachmentRef, ...] = ()
    author: str = "user"  # "user" | "architect"
    card_id: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "attachments", tuple(self.attachments or ()))
        if not str(self.text or "").strip() and not self.attachments:
            raise ValueError("SteerPayload 至少要有 text 或 attachments 之一")
        if not str(self.author or "").strip():
            raise ValueError("SteerPayload.author 不能为空")


@dataclass(frozen=True)
class WorkerTaskSpec:
    """一次卡片子成员执行所需的全部输入（编排层组装，运行时只读）。"""

    session_id: str
    run_id: str
    card_id: str
    role: str
    goal: str
    system_context: str
    working_directory: str
    provider_id: str = ""
    model: str = ""
    worker_role: str = "developer"  # "developer" | "verifier"
    stage: str = ""
    ownership_globs: tuple[str, ...] = ()
    #: 思考强度。``None`` = 调用方/配置都没要求，不向供应商发该参数
    #: （不默认 medium：不同厂商默认档位不同，补一个值等于替用户做决定）。
    reasoning_effort: Literal["low", "medium", "high"] | None = None
    allowed_tools: tuple[str, ...] = ()
    mcp_server_ids: tuple[str, ...] = ()
    #: ``0`` = 使用 ``RoleProfile.timeout_seconds``；>0 时覆盖（测试/调试用）。
    timeout_seconds: int = 0
    #: ``0`` = 使用 ``RoleProfile.max_turns``；>0 时覆盖。
    max_turns: int = 0
    #: 模型上下文窗口（A-008）。``0`` = 用户显式 ``config.agent.context_window``
    #: 优先；仍未配置才回落到供应商类型默认值（标记 estimated，压缩不启用）。
    context_window: int = 0
    #: 预留输出 token（防止「输入刚好卡满、输出无处可写」）。
    output_reserve_tokens: int = 0
    #: 压缩阈值兜底值；实际生效值优先读 ``config.compression.max_context_ratio``。
    pressure_threshold: float = DEFAULT_PRESSURE_THRESHOLD
    #: A-012：折叠后仍超阈值时是否允许可选 LLM handoff（P3-08 实现）。
    handoff_enabled: bool = False
    project_id: str = ""
    #: 由调用方指定时便于 ``steer`` / ``cancel`` 定位；缺省运行时生成 ``wk_*``。
    worker_id: str = ""

    def __post_init__(self) -> None:
        if not str(self.session_id or "").strip():
            raise ValueError("WorkerTaskSpec.session_id 不能为空")
        if not str(self.goal or "").strip():
            raise ValueError("WorkerTaskSpec.goal 不能为空")
        if not str(self.working_directory or "").strip():
            raise ValueError("WorkerTaskSpec.working_directory 不能为空")
        if int(self.timeout_seconds) < 0 or int(self.max_turns) < 0:
            raise ValueError("timeout_seconds / max_turns 不能为负")
        if int(self.context_window) < 0:
            raise ValueError("context_window 不能为负")
        if int(self.output_reserve_tokens) < 0:
            raise ValueError("output_reserve_tokens 不能为负")
        if not 0.0 < float(self.pressure_threshold) <= 1.0:
            raise ValueError("pressure_threshold 必须在 (0, 1] 区间")
        if self.reasoning_effort is not None and self.reasoning_effort not in ("low", "medium", "high"):
            raise ValueError("reasoning_effort 只能是 low / medium / high 或 None")
        object.__setattr__(self, "ownership_globs", tuple(self.ownership_globs or ()))
        object.__setattr__(self, "allowed_tools", tuple(self.allowed_tools or ()))
        object.__setattr__(self, "mcp_server_ids", tuple(self.mcp_server_ids or ()))


@dataclass(frozen=True)
class WorkerResult:
    """子成员终态（五个验收字段 + 可观测的 ``stop_reason``）。"""

    status: WorkerStatus
    turns: int = 0
    #: 结束时的上下文占用（token_meter 的 ``total_tokens``），不是计费金额。
    tokens: int = 0
    error_code: str = ""
    output: str = ""
    #: 停机原因（``max_turns`` / ``max_iterations(config)`` 等）；空串表示自然结束。
    #: 轮次上限来自配置时显式标记，便于上层区分「配置截断」与「角色预算耗尽」。
    stop_reason: str = ""


@dataclass(frozen=True)
class ToolInvocation:
    """一次工具调用（P3-06 的 ``ToolSandbox`` 消费）。"""

    tool_name: str
    arguments: Mapping[str, Any] = field(default_factory=dict)
    call_id: str = ""

    def __post_init__(self) -> None:
        if not str(self.tool_name or "").strip():
            raise ValueError("ToolInvocation.tool_name 不能为空")


@dataclass(frozen=True)
class ToolExecutionResult:
    """工具执行结果；``child_pids`` 是本 worker 由此派生的子进程集合。"""

    tool_name: str
    ok: bool
    content: str
    error_code: str = ""
    #: 真实证据编号（P3-08 的 ``evidence_records.id``）；空串表示本次未落证据。
    evidence_id: str = ""
    child_pids: tuple[int, ...] = ()
    activity_kind: str = ""
    meta: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "child_pids", tuple(int(p) for p in self.child_pids or ()))


@runtime_checkable
class ToolExecutor(Protocol):
    """工具执行器协议（本轮只有定义，实现见 05 P3-06 ``ToolSandbox``）。"""

    def tool_definitions(self) -> Sequence[Mapping[str, Any]]:
        """返回本轮允许发给模型的工具 schema 列表。"""
        ...

    async def execute(
        self,
        invocation: ToolInvocation,
        *,
        worker_id: str,
        working_directory: str,
    ) -> ToolExecutionResult:
        """执行一次工具调用；失败也必须返回结构化结果而不是抛裸异常。"""
        ...


@runtime_checkable
class AgentRuntime(Protocol):
    """编排层可见的运行时协议（05 P3-03 交付面）。"""

    async def run(self, spec: WorkerTaskSpec) -> WorkerResult:
        """跑完一个 Worker 并返回终态（并发上限由角色档案决定）。"""
        ...

    async def steer(self, worker_id: str, payload: SteerPayload) -> bool:
        """把实时图文评论投进运行中 Worker 的 steer 队列。"""
        ...

    async def cancel(self, worker_id: str) -> bool:
        """取消 Worker 并清理它自己的子进程；幂等。"""
        ...


@runtime_checkable
class WorkerFinishedSink(Protocol):
    """结构化回调：``Orchestrator.on_worker_finished(...)`` 的注入点。

    ``info`` 至少包含 ``worker_id / session_id / run_id / card_id / reason /
    pids / killed_pids``，供编排层推进卡片状态机与写事件。
    """

    def __call__(
        self,
        result: WorkerResult,
        info: Mapping[str, Any],
    ) -> Any:
        ...


#: 便于类型标注的别名（同步/异步回调都接受，运行时用 ``inspect.isawaitable`` 判别）。
WorkerFinishedCallback = Callable[[WorkerResult, Mapping[str, Any]], Any]
