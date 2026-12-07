"""Sidecar 组合根：把 Provider → 网关 → 运行时 → 工具沙箱 → 编排 → 总控接起来。

背景（P5-02 发现的缺口）：`P0`~`P4` 把每一段都实现成了独立模块，但**没有任何
生产路径把它们装配进 FastAPI 进程**——`api/sessions.py` 只有会话 CRUD，
前端 `POST /sessions/{id}/turns` 一直没有对应路由（真实 E2E 会拿到 404）。
本模块补上这一层「组合根」，并保持既有分层：

- 位于 ``api`` 层（第 4 层），只 import 下层（core/runtime/providers/tools/storage）；
- **不做 SQL/subprocess**（分层门禁禁止）：所有持久化都走 ``SwarmDB`` 的公共方法；
- 单例：编排器的 wave 状态、唤醒队列、Runtime 的 worker 句柄都是进程内状态，
  必须是**进程级单例**，否则每次请求新建 orchestrator 会把在途 worker 的唤醒信号丢掉。

两个能力：

:meth:`SwarmService.run_turn`
    落一条 user turn → 按会话模式分流：

    - **chat（默认）**：``harness.loop.run_turn`` 驱动普通聊天，工具集 = ``harness.tools``
      的全量内置工具（含 ``koven_delegate``），历史取最近 20 轮 ``chat_turns``；
      不建 Run，只写回 user + 助手两条 turn。
    - **collab（有活跃 Run / 显式 mode）**：旧 ``ControllerLoop``（Architect +
      真实 tool-calling），本轮只负责「Architect 这一轮」，子成员在后台跑。
:meth:`SwarmService.advance`
    机械推进（``orchestrator.advance``）：启动 verifier / 收口 Run。等价于 UI 的
    「推进」按钮，不消耗 token。

chat 内的 ``koven_delegate`` 工具 → :func:`koven.harness.delegation.delegate`
→ 组合根注入的 ``LocalAgentRuntime`` 起子代理（角色档案限定工具集，默认只读），
子代理有自己的 child session，不能递归委派。

默认值注入（显式、可审计）：模型不一定记得传 ``repo_path``/``dod_commands``/
``ownership``，而缺任何一项都会让下游（worktree、Verifier、沙箱）直接失败。
:class:`_DefaultsControllerLoop` 只在**字段缺失**时补项目级默认值，并在返回值里
带 ``defaults_applied``，绝不覆盖模型已经给出的值。
"""

from __future__ import annotations

import asyncio
import json
import os
import logging
import time
from pathlib import Path
from typing import Any, AsyncIterator, Mapping, Optional, Sequence, cast

from koven.core.db import SwarmDB
from koven.core.evidence_gate import EvidenceGate
from koven.core.orchestrator import KovenOrchestrator
from koven.core.session_manager import DEFAULT_SESSION_TITLE, derive_title_from_message
from koven.core.tool_guard import ToolGuard
from koven.core.worktree import WorktreeManager
from koven.harness import delegation as delegation_module
from koven.harness import tools as harness_tools
from koven.harness.executor import ToolExecutor
from koven.harness.guardrails import Guardrails
from koven.harness.loop import run_turn as run_harness_turn
from koven.harness.types import RunPolicy, ToolCall, ToolOutcome, Turn
from koven.providers.errors import LLMError, LLMErrorCode
from koven.providers.gateway import LLMGateway
from koven.providers.native_search import native_search_backend
from koven.providers.store import ProviderStore
from koven.providers.types import NormalizedChunk, merge_tool_calls
from koven.providers.vault import DpapiVault
from koven.core.approvals import APPROVAL_DEFAULT_TOOLS, ApprovalGate, coerce_tools
from koven.roles.profiles import default_profile
from koven.runtime.agent_runtime import LocalAgentRuntime
from koven.runtime.cli_worker import CliWorkerRunner
from koven.runtime.controller_loop import (
    CONTROLLER_TOOLS,
    ControllerChunk,
    ControllerLoop,
)
from koven.runtime.event_bus import EVENT_BUS
from koven.runtime.interfaces import SteerPayload, WorkerTaskSpec
from koven.runtime.memory_store import load_memory
from koven.runtime.tool_sandbox import ToolSandbox
from koven.runtime.verifier_flow import VerifierFlow
from koven.schemas import WsEventEnvelope, WsEventType
from koven.storage.app_config import (
    AppConfig,
    ConfigError,
    destructive_command_policy,
    load_config,
    streaming_enabled,
)
from koven.storage.paths import AppPaths
from koven.tools import builtin_tools, swarm_tools, web_tools
from koven.tools.base import ComposedExecutor
from koven.tools.mcp_tools import McpToolManager
from koven.tools.prune_policy import canonical_tool_name

__all__ = [
    "GatewayBrain",
    "ServiceError",
    "SwarmService",
    "build_chat_system_prompt",
    "compose_chat_system_prompt",
    "read_agents_md",
]

_LOGGER = logging.getLogger(__name__)

#: 会话级默认 DoD（项目未配置时兜底）；只写 pytest，避免误跑构建脚本。
DEFAULT_DOD = "python -m pytest -q"

#: ControllerLoop 单轮最多轮次（工具调用 + 收尾）；防止真实模型空转烧额度。
MAX_CONTROLLER_ROUNDS = 6

#: chat 模式回填模型的历史轮数（最近 20 轮 user/architect turn）。
CHAT_HISTORY_TURNS = 20
#: 上下文超窗兜底：丢最旧轮次后保留的最近轮数（一轮 = 一条 ``user`` 起头）。
#: 与 worker 的完整压缩不同，chat 没有摘要预算，只做最保守的「丢最旧」。
CHAT_OVERFLOW_KEEP_TURNS = 6
#: chat 模式单轮最多「模型 ↔ 工具」轮次（harness.loop 的 max_turns）。
CHAT_MAX_TURNS = 8
#: chat 工具单次超时：委派子代理可能跑几分钟，不能沿用 120s 默认值。
CHAT_TOOL_TIMEOUT_S = 900.0
#: chat 模式单轮成本上限（美元）。
CHAT_MAX_COST_USD = 5.0

#: 注入模型的**工具消息正文**字符硬上限（只算 ``role=tool`` 的 content，不含
#: assistant / user 正文）。
#:
#: 来源：注入前历史只有正文（20 轮 × 几百字符）；注入工具输出后，单轮 8 次工具 ×
#: 每次最多 4000 字符（``harness.executor.DEFAULT_MAX_CHARS``）就能到 3 万字符以上，
#: 20 轮最坏情况会翻十几倍。60000 字符 ≈ 15k token，约为最小上下文窗口（32k）的
#: 一半，既能装下最近几轮的工具证据，又不会把窗口挤爆。超限时按「最旧的先丢」
#: 处理（见 :func:`_trim_tool_history`），不静默截断正文。
CHAT_TOOL_HISTORY_CHARS = 60_000
#: 预算裁剪时优先保留的轮数（最近 N 轮内的工具消息最后才动）。
CHAT_TOOL_HISTORY_KEEP_TURNS = 6
#: 一次注入最多读多少条工具日志（历史窗口内正常远低于该值）。
CHAT_TOOL_HISTORY_LOG_LIMIT = 2_000
#: 工具日志与 turn ``created_at`` 的容差（秒）：同一次调用可能落在同一时钟刻度，
#: 留 1s 余量避免把本轮的第一条日志挡在窗口外。
CHAT_TOOL_LOG_WINDOW_SLACK = 1.0

#: 家目录 / 工作区 AGENTS.md 的读取上限：先按字节截断，再按字符截断给模型。
AGENTS_MD_READ_BYTES = 32 * 1024
#: 家目录 AGENTS.md 进入 system prompt 的最大字符数（超出截断，不报错）。
CHAT_IDENTITY_MAX_CHARS = 8_000
#: ``harness.build_system_prompt`` 给角色指令段的预算（超出从尾部裁）。
_CHAT_ROLE_BUDGET = 4000
#: 工作区 AGENTS.md 的字符上限；比身份段更小，避免两份规则挤掉对话预算。
CHAT_PROJECT_MAX_CHARS = 4_000
#: 两个 AGENTS.md 都缺失/不可读时的内置最小提示词（不含角色人格）。
CHAT_MINIMAL_PROMPT = "你是 Koven 桌面端的普通聊天助手。先直接回答用户问题；需要看代码时用只读工具，改文件前先读。"

#: 固定行为约束：与身份内容无关，任何情况下都追加。
CHAT_BEHAVIOR_RULES = (
    "## 行为约束\n"
    "- 用中文回答，结论先写，再给依据。\n"
    "- 不伪造未实际执行的结果：没跑的测试/命令直说没跑。\n"
    "- 改文件前先读原文件，不凭印象改。\n"
    "- 遇到可独立完成、耗时较长的调研/审查，可调用 koven_delegate 派给子代理（默认只读），不要自己逐文件穷举。"
)

#: 显式指定这些 mode 时继续走旧 ControllerLoop（有 Run 的协作路径）。
_LEGACY_MODES = frozenset({"collab", "audit", "goal", "batch"})
#: 这些 phase 的 Run 仍活跃 → 后续消息继续走 ControllerLoop。
_ACTIVE_RUN_PHASES = frozenset({"planning", "contract_locked", "running", "verifying"})
#: 只读委派要物理裁掉的写/执行工具（组合根按 spec.stage 判定）。
_READONLY_DISABLED_TOOLS = frozenset(
    spec.name
    for module in (builtin_tools, web_tools, swarm_tools)
    for spec in module.SPECS
    if bool(spec.write)
) | frozenset({"run_command", "terminal", "browser_exec", "browser"})

#: ``llm_requests`` 允许写入的字段（与 ``SwarmDB.add_llm_request`` 对齐）。
_LLM_ROW_FIELDS = frozenset(
    {
        "session_id",
        "run_id",
        "card_id",
        "provider",
        "model",
        "purpose",
        "prompt_tokens",
        "completion_tokens",
        "cached_tokens",
        "latency_ms",
        "error_code",
        "attempt_no",
    }
)


class ServiceError(RuntimeError):
    """可预期的服务层失败（缺 provider / 会话不存在等），带稳定 ``code``。"""

    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = int(status_code)


def _tool_schemas(tools: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """把 ``CONTROLLER_TOOLS`` 换成真实 JSON Schema（复用 ``swarm_tools.SPECS``）。

    ``CONTROLLER_TOOLS`` 只是名字/描述占位（``parameters`` 是 ``{"title": "str"}``），
    直接喂给 OpenAI 兼容端点会得到非法 schema。这里按名字映射到工具模块里的
    规范定义，模型才能稳定产出可解析参数。
    """

    specs = {spec.name: spec for spec in swarm_tools.SPECS}
    out: list[dict[str, Any]] = []
    for tool in tools:
        name = str(tool.get("name") or "")
        if not name:
            continue
        spec = specs.get(name)
        if spec is not None:
            out.append(
                {
                    "type": "function",
                    "function": {
                        "name": name,
                        "description": spec.description,
                        "parameters": dict(spec.parameters),
                    },
                }
            )
            continue
        out.append(
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": str(tool.get("description") or name),
                    "parameters": {"type": "object", "properties": {}},
                },
            }
        )
    return out


class _ReadOnlyToolExecutor:
    """``agent.allow_writes: false`` 时的写工具过滤器（包装真实执行器）。

    只暴露 ``ToolSpec.write == False`` 的工具：``ToolSandbox`` 从 ``specs`` 派生工具
    白名单，模型根本看不到 write_file/edit_file/delete_file；即使硬拼一个写工具名，
    :meth:`execute` 也会返回 ``TOOL_FORBIDDEN``。其余工具原样委托，行为不变。
    """

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self._specs = tuple(spec for spec in getattr(inner, "specs", ()) if not getattr(spec, "write", False))
        self._names = {getattr(spec, "name", "") for spec in self._specs}
        self._write_names = {
            getattr(spec, "name", "")
            for spec in getattr(inner, "specs", ())
            if getattr(spec, "write", False)
        }

    @property
    def specs(self) -> tuple[Any, ...]:
        return self._specs

    def tool_definitions(self) -> Sequence[Mapping[str, Any]]:
        return tuple(spec.to_schema() for spec in self._specs)

    def allowed_for(self, role: str) -> tuple[Any, ...]:
        return tuple(spec for spec in self._specs if not spec.roles or role in spec.roles)

    async def execute(self, ctx: Any, name: str, args: Mapping[str, Any]) -> Any:
        if name in self._write_names:
            from koven.runtime.interfaces import ToolExecutionResult  # noqa: PLC0415 - 只在拒绝分支需要

            return ToolExecutionResult(
                tool_name=name,
                ok=False,
                content=f"[TOOL_FORBIDDEN] 当前配置 agent.allow_writes=false，禁止写工具 {name}",
                error_code="TOOL_FORBIDDEN",
            )
        if name not in self._names:
            # 交给内层执行器给出统一的 TOOL_NOT_FOUND 文案。
            return await self._inner.execute(ctx, name, args)
        result = self._inner.execute(ctx, name, args)
        if hasattr(result, "__await__"):
            return await result
        return result


def apply_search_priority(config: Any, paths: Any = None) -> list[str]:
    """把 ``web.search.primary`` 落成进程级搜索路由优先级（组合根职责）。

    两个配置源的优先级（单一事实源，避免互相覆盖）：

    1. ``config/search.json`` 的 ``provider``（设置页 ``PUT /search/provider`` 写的）；
    2. ``config.yaml`` 的 ``web.search.primary`` + ``web.search.order``（手改文件）。

    第 1 项存在时它就是权威值，第 2 项只在 ``search.json`` 未选主源时生效。
    这里顺带注入 Nous 托管客户端（token 没有时该源会被如实标 NO_TOKEN）。
    返回 warning 列表；任何失败都只降级（搜索是增强能力，不能阻断启动）。
    """

    messages: list[str] = []
    search = getattr(getattr(config, "web", None), "search", None)
    primary = str(getattr(search, "primary", "") or "").strip()
    order = [str(item) for item in (getattr(search, "order", None) or []) if str(item).strip()]
    try:
        from koven.integrations.managed_tools import NousManagedTools  # noqa: PLC0415
        from koven.integrations.web_search import WebSearchRouter  # noqa: PLC0415
        from koven.storage.config_store import ConfigStore  # noqa: PLC0415
        from koven.tools import web_tools  # noqa: PLC0415

        async def _refresh_nous_token() -> Any:
            from koven.providers.oauth import service  # noqa: PLC0415

            return await service.refresh_credentials("nous")

        try:
            stored = ConfigStore(paths).read("search.json") or {}
        except Exception:  # noqa: BLE001 - search.json 坏了仍按 config.yaml 排序
            _LOGGER.debug("读取 search.json 失败，仅应用 config.yaml 的搜索优先级", exc_info=True)
            stored = {}
        if not isinstance(stored, dict):
            stored = {}

        stored_provider = str(stored.get("provider") or "").strip()
        merged = dict(stored)
        if stored_provider:
            # 设置页的显式选择优先；config.yaml 只提供其余顺序做参考。
            merged["priority"] = [stored_provider] + [
                item
                for item in ([primary] + order if primary else order)
                if item and item != stored_provider
            ]
        elif primary:
            merged["priority"] = [primary] + [item for item in order if item != primary]
        if not stored_provider and not primary:
            return messages

        enabled: Mapping[str, Any] = {}
        if isinstance(stored.get("enabled"), Mapping):
            enabled = stored["enabled"]

        vault = None
        try:
            from koven.providers.vault import create_default_vault  # noqa: PLC0415

            vault = create_default_vault(paths)
        except Exception:  # noqa: BLE001 - 无凭据库时零配置源（builtin/browser）仍可用
            _LOGGER.debug("创建搜索凭据库失败，按无 Key 处理", exc_info=True)

        web_tools.set_default_router(
            WebSearchRouter.from_config(
                {**merged, "enabled": dict(enabled)},
                vault=vault,
                managed=NousManagedTools(vault=vault, refresher=_refresh_nous_token),
            )
        )
    except Exception as exc:  # noqa: BLE001 - 搜索优先级只是增强，绝不能阻断启动
        messages.append(
            f"应用 web.search.primary={primary or '(search.json)'} 失败"
            f"（沿用默认搜索顺序）：{type(exc).__name__}: {exc}"
        )
    return messages


class GatewayBrain:
    """``ControllerBrain`` 的生产实现：一层薄适配，把网关流翻译成总控 chunk。"""

    def __init__(
        self,
        gateway: LLMGateway,
        *,
        provider_id: str = "",
        model: str = "",
        max_tokens: int | None = None,
        on_usage: Any = None,
        reasoning_effort: str | None = None,
    ) -> None:
        self.gateway = gateway
        self.provider_id = str(provider_id or "")
        self.model = str(model or "")
        self.max_tokens = max_tokens
        self.on_usage = on_usage
        #: ``config.yaml`` 的 ``model.reasoning_effort``；None = 不传该参数。
        self.reasoning_effort = reasoning_effort
        self.calls = 0

    async def stream(
        self,
        *,
        session_id: str,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]],
    ) -> AsyncIterator[ControllerChunk]:
        buffered: list[NormalizedChunk] = []
        self.calls += 1
        async for chunk in self.gateway.stream_chat(
            messages,
            _tool_schemas(tools) or None,
            provider_id=self.provider_id,
            model=self.model,
            purpose="chat",
            session_id=session_id,
            max_tokens=self.max_tokens,
            reasoning_effort=self.reasoning_effort,
            temperature=None,
        ):
            if chunk.kind == "text" and chunk.text:
                yield ControllerChunk(text=chunk.text)
            elif chunk.kind == "reasoning" and chunk.reasoning:
                yield ControllerChunk(reasoning=chunk.reasoning)
            elif chunk.kind == "tool_call_delta":
                buffered.append(chunk)
            elif chunk.kind == "usage" and chunk.usage is not None:
                yield ControllerChunk(usage=chunk.usage.as_dict())

        if not buffered:
            return
        for call in merge_tool_calls(buffered):
            try:
                args = call.parsed if isinstance(call.parsed, Mapping) else {}
            except Exception:  # noqa: BLE001 - 残缺 JSON 由循环层报错，不在此猜
                args = {}
            yield ControllerChunk(
                tool_name=call.name,
                tool_args=dict(args),
                call_id=call.id or f"call_{call.index}",
            )


class ChatContextOverflowError(RuntimeError):
    """chat 超窗兜底失败：丢最旧轮次后重试一次仍然超窗。

    错误码与 worker / 网关一致（:class:`LLMErrorCode.CONTEXT_WINDOW_EXCEEDED`），
    但**不继承** ``LLMError``：harness 的 ``run_turn`` 只把异常收口成
    ``BRAIN_ERROR``，这里需要一句用户能读懂的话（由 ``_run_chat_turn`` 写回
    对话流），而不是把厂商原始 400 报文直接抛给前端。
    """

    code = "CONTEXT_WINDOW_EXCEEDED"


#: 重试仍超窗时的用户可读文案（含「上下文过长」语义，不吞错误）。
CHAT_OVERFLOW_MESSAGE = (
    "上下文过长：本轮内容超出模型上下文窗口，已丢弃最旧的对话轮次并重试一次，仍然超窗。"
    "请缩短问题、清理会话历史，或换用上下文窗口更大的模型后重试。"
)


def trim_messages_for_overflow(
    messages: Sequence[Mapping[str, Any]],
    keep_turns: int = CHAT_OVERFLOW_KEEP_TURNS,
) -> list[dict[str, Any]]:
    """丢掉最旧的对话轮次，保留 system 段 + 最近 ``keep_turns`` 轮。

    worker 超窗走完整压缩管线（摘要 + 折叠）；chat 没有压缩预算，只做最保守
    的「丢最旧」：**一轮 = 一条 ``user`` 消息起头，直到下一条 ``user`` 之前**。
    按 user 边界切可以避免把 ``assistant tool_calls`` 与随后的 ``role=tool``
    结果拆开（拆开会被 provider 直接 400）。

    有两条保险：多于一轮时至少丢最旧一轮（否则重试就是原样重发同一份超长
    请求），但最多保留 ``keep_turns`` 轮；system 消息（含 harness 拼的
    AGENTS.md）永远保留——chat 的角色约束不能因为超窗被静默裁掉。
    """

    limit = max(1, int(keep_turns))
    items = [dict(message) for message in messages]
    head_end = 0
    while head_end < len(items) and str(items[head_end].get("role") or "") == "system":
        head_end += 1
    head = items[:head_end]
    body = items[head_end:]
    starts = [
        index
        for index, message in enumerate(body)
        if str(message.get("role") or "") == "user"
    ]
    if not starts:
        # 没有可对齐的 user 轮次（异常历史）：只留最后一条，至少不是原样重发。
        return [*head, *body[-1:]]
    keep = min(limit, max(1, len(starts) - 1))
    return [*head, *body[starts[-keep]:]]


class ChatBrain:
    """``harness.loop.BrainStream`` 的生产适配器（普通聊天）。

    与 :class:`GatewayBrain` 的区别：harness 的协议是
    ``stream(messages, tools)``（两个位置参数），且**原样**消费网关的
    :class:`NormalizedChunk`（``kind`` / ``text`` / ``tool_call_*`` / ``usage``
    正好是 ``harness/loop.py`` 能解析的字段），不需要二次翻译成总控 chunk。
    """

    def __init__(
        self,
        gateway: LLMGateway,
        *,
        provider_id: str = "",
        model: str = "",
        max_tokens: int | None = None,
        session_id: str = "",
        overflow_keep_turns: int = CHAT_OVERFLOW_KEEP_TURNS,
        reasoning_effort: str | None = None,
    ) -> None:
        self.gateway = gateway
        self.provider_id = str(provider_id or "")
        self.model = str(model or "")
        self.max_tokens = max_tokens
        self.session_id = str(session_id or "")
        self.calls = 0
        #: ``config.yaml`` 的 ``model.reasoning_effort``；None = 不传该参数。
        self.reasoning_effort = reasoning_effort
        #: 超窗丢轮兜底保留的最近轮数（默认 :data:`CHAT_OVERFLOW_KEEP_TURNS`）。
        self.overflow_keep_turns = max(1, int(overflow_keep_turns))
        #: 本次调用是否真的丢过轮次（审计用，不参与控制流）。
        self.overflow_trimmed = False
        #: 兜底失败时的用户可读文案；``_run_chat_turn`` 据此写回对话流。
        self.overflow_error = ""

    def _trim_for_overflow(
        self, messages: Sequence[Mapping[str, Any]], error: LLMError
    ) -> Sequence[Mapping[str, Any]]:
        """网关超窗回调：丢最旧轮次后返回新历史，由网关重发**一次**。

        与 worker 的 ``_compact_for_overflow`` 同一接缝（同一错误码、同一
        「网关只压缩一次」上限），区别只是 chat 不做摘要，直接丢最旧轮次。
        """

        trimmed = trim_messages_for_overflow(messages, self.overflow_keep_turns)
        dropped = len(messages) - len(trimmed)
        self.overflow_trimmed = self.overflow_trimmed or dropped > 0
        if dropped > 0:
            _LOGGER.warning(
                "chat 上下文超窗（%s）：丢弃最旧 %d 条消息，保留最近 %d 轮后重试一次",
                error.code.value,
                dropped,
                self.overflow_keep_turns,
            )
        else:
            _LOGGER.warning(
                "chat 上下文超窗（%s）：历史已不足 %d 轮，无可丢弃轮次，重试仍可能失败",
                error.code.value,
                self.overflow_keep_turns,
            )
        return trimmed

    async def stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> AsyncIterator[NormalizedChunk]:
        self.calls += 1
        self.overflow_error = ""
        try:
            async for chunk in self.gateway.stream_chat(
                messages,
                list(tools) or None,
                provider_id=self.provider_id,
                model=self.model,
                purpose="chat",
                session_id=self.session_id,
                max_tokens=self.max_tokens,
                reasoning_effort=self.reasoning_effort,
                temperature=None,
                on_context_overflow=self._trim_for_overflow,
            ):
                yield chunk
        except LLMError as exc:
            # 网关的压缩配额（默认 1 次）已经用完仍超窗：转成可读错误，不吞。
            if exc.code is LLMErrorCode.CONTEXT_WINDOW_EXCEEDED:
                self.overflow_error = CHAT_OVERFLOW_MESSAGE
                raise ChatContextOverflowError(CHAT_OVERFLOW_MESSAGE) from exc
            raise


class _HarnessEvents:
    """harness 事件 → WS 总线；只发 ``WsEventType`` 认识的事件（其余静默）。

    事件名对齐 ``harness/types.py``：``llm.delta`` / ``tool.started`` /
    ``tool.completed`` / ``llm.done``。工具结果同时留在 :attr:`outcomes` 里，
    供 ``run_turn`` 回报真实的 ``tool_calls``（不伪造 ok）。
    """

    def __init__(self, emit: Any, session_id: str, project_id: str = "") -> None:
        self._emit = emit
        self.session_id = str(session_id or "")
        self.project_id = str(project_id or "")
        self.outcomes: list[ToolOutcome] = []

    def _payload(self, **extra: Any) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "project_id": self.project_id,
            "actor": "architect",
            **extra,
        }

    def delta(self, session_id: str, text: str) -> None:  # noqa: ARG002 - 协议参数
        if text:
            self._emit("llm.delta", self._payload(delta=text))

    def reasoning(self, session_id: str, text: str) -> None:  # noqa: ARG002
        if text:
            self._emit("llm.delta", self._payload(reasoning=text))

    def tool_start(self, session_id: str, call: ToolCall) -> None:  # noqa: ARG002
        self._emit("tool.started", self._payload(tool=call.name, call_id=call.id))

    def tool_result(self, session_id: str, outcome: ToolOutcome) -> None:  # noqa: ARG002
        self.outcomes.append(outcome)
        meta = dict(outcome.meta or {})
        payload: dict[str, Any] = {
            "tool": outcome.call.name,
            "call_id": outcome.call.id,
            "ok": bool(outcome.ok),
            "error_code": outcome.error_code,
            "duration_ms": int(outcome.duration_ms),
        }
        # 危险命令被拒时把审批来源带给前端：``ask->deny(no_operator)`` 与配置
        # 本来就是 ``deny`` 是两件事，不能都渲染成同一个「拒绝」而看不出降级。
        approvals = str(meta.get("approvals") or "").strip()
        if approvals:
            payload["approvals"] = approvals
        self._emit("tool.completed", self._payload(**payload))

    def turn_end(self, session_id: str, turn: Turn) -> None:  # noqa: ARG002
        # 中间轮（tool_calls）不发 llm.done，避免前端把「还要继续」误判成收尾。
        if str(turn.stop_reason or "") == "tool_calls":
            return
        self._emit(
            "llm.done",
            self._payload(stop_reason=turn.stop_reason, usage=dict(turn.usage or {})),
        )

    def run_blocked(self, session_id: str, code: str, reason: str) -> None:  # noqa: ARG002
        self._emit("llm.done", self._payload(code=code, reason=reason))


def _fill_card(item: Any, defaults: Mapping[str, Any]) -> Any:
    """只补缺失的 ownership（只读角色与显式声明过的卡不动）。"""

    if not isinstance(item, Mapping):
        return item
    card = dict(item)
    role = str(card.get("role") or "").strip().lower()
    if not card.get("ownership") and role not in {"researcher", "security", "docs"}:
        if defaults.get("ownership"):
            card["ownership"] = list(defaults["ownership"])
    return card


def _apply_tool_defaults(name: str, args: Mapping[str, Any], defaults: Mapping[str, Any]) -> dict[str, Any]:
    """给 ``koven_init_run`` / ``koven_lock_contract`` 补缺失字段。

    供旧 ``_DefaultsControllerLoop`` 与 chat 的 harness 执行器共用，保证两条
    路径对「模型忘传 repo_path / dod_commands / mode / ownership」的处理一致。
    """

    data = dict(args or {})
    if name == "koven_init_run":
        if not str(data.get("repo_path") or "").strip() and defaults.get("repo_path"):
            data["repo_path"] = defaults["repo_path"]
        if not data.get("dod_commands") and defaults.get("dod_commands"):
            data["dod_commands"] = list(defaults["dod_commands"])
        if not str(data.get("mode") or "").strip() and defaults.get("mode"):
            data["mode"] = defaults["mode"]
        # 奇偶校验：cards 若在 init_run 里给出，也按同一规则补 ownership。
        if isinstance(data.get("cards"), list):
            data["cards"] = [_fill_card(item, defaults) for item in data["cards"]]
    elif name == "koven_lock_contract":
        if isinstance(data.get("cards"), list):
            data["cards"] = [_fill_card(item, defaults) for item in data["cards"]]
        if not str(data.get("contract_md") or "").strip() and defaults.get("contract_md"):
            data["contract_md"] = defaults["contract_md"]
    return data


def _applied_defaults(name: str, data: Mapping[str, Any], defaults: Mapping[str, Any]) -> list[str]:
    """回报哪些字段真的用了默认值（不覆盖模型显式给的值）。"""

    if name == "koven_init_run":
        out = []
        if defaults.get("repo_path") and str(data.get("repo_path") or "") == str(defaults["repo_path"]):
            out.append("repo_path")
        if defaults.get("dod_commands") and list(data.get("dod_commands") or []) == list(defaults["dod_commands"]):
            out.append("dod_commands")
        return out
    if name == "koven_lock_contract":
        cards = data.get("cards") or []
        if defaults.get("ownership") and any(
            list((card or {}).get("ownership") or []) == list(defaults["ownership"]) for card in cards
        ):
            return ["ownership"]
    return []


# ---------------------------------------------------------------- chat 提示词
def read_agents_md(path: str | os.PathLike[str] | None, limit: int) -> str:
    """安全读取一份 ``AGENTS.md``：缺失/目录/无权限/编码坏都返回空串，绝不抛异常。

    先按 ``AGENTS_MD_READ_BYTES`` 字节截断再解码（UTF-8，坏字节替换掉），
    最后按 ``limit`` 字符截断并加标记——避免一个超大文件把整轮上下文挤爆。
    """

    if path is None:
        return ""
    try:
        target = Path(path)
        if not target.is_file():
            return ""
        raw = target.read_bytes()[:AGENTS_MD_READ_BYTES]
    except (OSError, ValueError, TypeError):
        return ""
    text = raw.decode("utf-8-sig", errors="replace").strip()
    if not text:
        return ""
    cap = max(0, int(limit))
    if cap and len(text) > cap:
        return text[:cap].rstrip() + "\n…（已截断）"
    return text


def compose_chat_system_prompt(identity: str, project: str = "") -> str:
    """纯拼装：固定行为约束 → 全局身份 → 项目约定。

    行为约束放在**最前面**：``harness.build_system_prompt`` 会给角色指令段一个
    4000 字符预算并从尾部裁，放末尾时它会被整段截掉（见回归审计 P1）。
    身份与项目约定按剩余预算各自截断，带「（已截断）」标记。

    不做任何 IO，方便单测；身份为空时退回 :data:`CHAT_MINIMAL_PROMPT`。
    """

    rules = CHAT_BEHAVIOR_RULES
    # 4000 是 harness 的角色段预算；留 200 给段标题与分隔符。
    remaining = max(600, _CHAT_ROLE_BUDGET - len(rules) - 200)
    raw_identity = str(identity or "").strip()
    identity_text = raw_identity or CHAT_MINIMAL_PROMPT
    identity_header = (
        "## 全局身份（来自家目录 AGENTS.md）" if raw_identity else "## 全局身份"
    )
    project_text = str(project or "").strip()

    identity_cap = remaining if not project_text else max(400, remaining // 2)
    project_cap = max(0, remaining - min(len(identity_text), identity_cap))

    def clip(text: str, cap: int) -> str:
        if cap <= 0:
            return ""
        return text if len(text) <= cap else text[: max(0, cap - 8)].rstrip() + "…（已截断）"

    parts: list[str] = [rules]
    parts.append(identity_header + "\n" + clip(identity_text, identity_cap))
    if project_text:
        parts.append("## 项目约定（来自会话工作区 AGENTS.md）\n" + clip(project_text, project_cap))
    return "\n\n".join(parts)


def build_chat_system_prompt(
    home_root: str | os.PathLike[str] | None = None,
    workspace_path: str | os.PathLike[str] | None = None,
) -> str:
    """chat 的系统提示词：``<home>/AGENTS.md`` + 可选 ``<workspace>/AGENTS.md``。

    ``home_root`` 为 Koven 家目录（``AppPaths.root``）；``workspace_path`` 是会话
    工作区。任一文件缺失或不可读都只是少一段，不影响聊天；两者都缺时用
    :data:`CHAT_MINIMAL_PROMPT`。
    """

    identity = ""
    if home_root:
        try:
            identity = read_agents_md(Path(home_root) / "AGENTS.md", CHAT_IDENTITY_MAX_CHARS)
        except (OSError, ValueError, TypeError):
            identity = ""
    project = ""
    if workspace_path:
        try:
            project = read_agents_md(
                Path(str(workspace_path)) / "AGENTS.md", CHAT_PROJECT_MAX_CHARS
            )
        except (OSError, ValueError, TypeError):
            project = ""
    return compose_chat_system_prompt(identity, project)


class _DefaultsControllerLoop(ControllerLoop):
    """只补缺失字段的总控循环（见模块 docstring 的「默认值注入」）。"""

    def __init__(self, *args: Any, defaults_provider: Any = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.defaults_provider = defaults_provider

    def dispatch_controller_tool(  # type: ignore[override]
        self,
        name: str,
        args: Mapping[str, Any],
        *,
        session_id: str,
        run_id: str = "",
    ) -> dict[str, Any]:
        defaults: dict[str, Any] = {}
        if self.defaults_provider is not None:
            try:
                defaults = dict(self.defaults_provider(session_id) or {})
            except Exception:  # noqa: BLE001 - 默认值拿不到不阻断主流程
                defaults = {}

        data = _apply_tool_defaults(name, args, defaults)
        result = super().dispatch_controller_tool(name, data, session_id=session_id, run_id=run_id)
        if isinstance(result, Mapping):
            result = dict(result)
            applied = _applied_defaults(name, data, defaults)
            if applied:
                result["defaults_applied"] = applied
        return result


# ---- chat 历史里的工具消息注入 ---------------------------------------------


def _parse_chat_segments(raw: Any) -> list[dict[str, Any]]:
    """``chat_turns.segments`` → 稳定片段列表；缺失/非法一律返回 ``[]``。

    只认两种片段：``kind=text``（非空正文）与 ``kind=tool``（带 ``name`` 的调用）。
    工具片段若自带输出文本（``output`` / ``result`` / ``content``）就一并带上，
    没有则调用方去 ``tool_execution_logs.result_summary`` 取**裁剪后**的文本。
    解析失败绝不抛错——老数据没有该列，行为必须和改动前一致。
    """

    if isinstance(raw, str):
        if not raw.strip():
            return []
        try:
            raw = json.loads(raw)
        except ValueError:
            return []
    if not isinstance(raw, (list, tuple)):
        return []
    cleaned: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, Mapping):
            continue
        kind = str(item.get("kind") or "").strip().lower()
        if kind == "text":
            text = str(item.get("text") or "").strip()
            if text:
                cleaned.append({"kind": "text", "text": text})
            continue
        if kind != "tool":
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        segment: dict[str, Any] = {"kind": "tool", "name": name}
        call_id = str(item.get("call_id") or "").strip()
        if call_id:
            segment["call_id"] = call_id
        for key in ("output", "result", "content"):
            value = item.get(key)
            if isinstance(value, str) and value.strip():
                segment["output"] = value
                break
        cleaned.append(segment)
    return cleaned


def _tool_call_args_text(args: Any) -> str:
    """``tool_execution_logs.args`` → OpenAI 的 ``arguments`` 字符串（永不为空）。"""

    try:
        return json.dumps(dict(args or {}), ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return "{}"


def _drop_tool_messages(messages: list[dict[str, Any]], dropped_ids: set[str]) -> None:
    """把丢弃的工具结果与它的 ``tool_calls`` 声明成对删掉。

    OpenAI/Anthropic 都要求 ``assistant.tool_calls`` 与 ``role=tool`` 一一对应，
    只删结果会让下一轮请求 400；因此这里是「成对删除」的唯一实现。
    """

    kept: list[dict[str, Any]] = []
    for message in messages:
        if message.get("role") == "tool" and str(message.get("tool_call_id") or "") in dropped_ids:
            continue
        calls = message.get("tool_calls")
        if message.get("role") == "assistant" and calls:
            remaining = [call for call in calls if str(call.get("id") or "") not in dropped_ids]
            if len(remaining) != len(calls):
                if not remaining and not str(message.get("content") or ""):
                    continue  # 只剩工具声明的空正文消息，整条删
                message = {key: value for key, value in message.items() if key != "tool_calls"}
                if remaining:
                    message["tool_calls"] = remaining
        kept.append(message)
    messages[:] = kept


def _trim_tool_history(
    messages: list[dict[str, Any]],
    exchanges: list[dict[str, Any]],
    *,
    turn_count: int,
    budget: Optional[int] = None,
    keep_turns: Optional[int] = None,
) -> tuple[int, int, int]:
    """按字符预算裁工具消息：**最旧的先丢**，正文一个字都不动。

    两轮淘汰：先丢「最近 ``keep_turns`` 轮之外」的旧工具结果；仍超预算时连保护
    区的也丢（硬上限优先），但**最新一条工具结果永远保留**——它是下一轮最直接的
    证据，缺失会让模型重复调用工具。返回值 ``(kept_chars, dropped, overflow_chars)``，
    ``overflow_chars`` 只有在「只留最新一条也超预算」时才 > 0，如实回报给日志。
    """

    total = sum(int(item.get("chars") or 0) for item in exchanges)
    limit = CHAT_TOOL_HISTORY_CHARS if budget is None else int(budget)
    keep = CHAT_TOOL_HISTORY_KEEP_TURNS if keep_turns is None else int(keep_turns)
    if total <= limit or not exchanges:
        return total, 0, 0
    protected_from = max(0, int(turn_count) - max(0, keep))
    dropped: set[str] = set()
    dropped_count = 0

    def _drop(entry: Mapping[str, Any]) -> None:
        nonlocal total, dropped_count
        dropped.add(str(entry.get("call_id") or ""))
        total -= int(entry.get("chars") or 0)
        dropped_count += 1

    for entry in exchanges:  # 最旧 → 最新，先动保护区外的
        if total <= limit:
            break
        if int(entry.get("turn_index") or 0) >= protected_from:
            continue
        _drop(entry)
    for entry in exchanges:  # 硬上限优先：保护区也照丢，仍从最旧开始
        if total <= limit:
            break
        if str(entry.get("call_id") or "") in dropped:
            continue
        if entry is exchanges[-1]:
            break  # 最新一条工具结果永不丢，超出量如实上报
        _drop(entry)

    if dropped:
        _drop_tool_messages(messages, dropped)
    return max(0, total), dropped_count, max(0, total - limit)


class _ChatToolExecutor(ToolExecutor):
    """chat 工具执行器：与旧总控共用「只补缺失字段」的默认值注入。

    ToolExecutor 的默认路径会自己构造 ``ToolContext`` 并调注册表 handler；
    这里只在其前面补一层参数默认值（``koven_init_run`` /
    ``koven_lock_contract``），其余行为完全沿用父类（权限、并行、截断）。
    """

    def __init__(self, *, defaults_provider: Any = None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._defaults_provider = defaults_provider

    async def _one(  # type: ignore[override]
        self, call: ToolCall, session_id: str, *args: Any, **kwargs: Any
    ) -> ToolOutcome:
        outcome = await super()._one(call, session_id, *args, **kwargs)
        self._record_tool_outcome(session_id, call, outcome)
        return outcome

    def _record_tool_outcome(
        self, session_id: str, call: ToolCall, outcome: ToolOutcome
    ) -> None:
        """把 chat 工具输出落进 ``tool_execution_logs``（历史注入与 /prune 的唯一数据源）。

        chat 走 harness 执行器、不经过 ``ToolSandbox``，所以在此之前**没有任何**
        持久化的 chat 工具输出——历史注入无内容可注、``/prune`` 也无从省 token。
        ``result_summary`` 存的是模型实际看到的那份（已被 ``max_chars`` 截断）。
        落库失败只 warn，绝不改变工具结果。
        """

        db = self._context_extras.get("db")
        sid = str(session_id or "")
        if db is None or not sid:
            return
        try:
            safe_args = json.loads(
                json.dumps(dict(call.args or {}), ensure_ascii=False, default=str)
            )
        except (TypeError, ValueError):
            safe_args = {}
        try:
            db.log_tool_execution(
                session_id=sid,
                actor_role="architect",
                tool_name=call.name,
                args=safe_args if isinstance(safe_args, dict) else {},
                result_summary=str(outcome.content or ""),
                status="ok" if outcome.ok else "error",
                duration_ms=int(outcome.duration_ms or 0),
            )
        except Exception as exc:  # noqa: BLE001 - 审计失败不得改变工具结果
            _LOGGER.warning("chat 工具输出落库失败（不影响本轮）：%s", exc)

    async def _default_dispatch(  # type: ignore[override]
        self,
        call: ToolCall,
        *,
        session_id: str,
        policy: RunPolicy,
        tool_guard: ToolGuard,
    ) -> Any:
        if self._defaults_provider is not None and call.name in {
            "koven_init_run",
            "koven_lock_contract",
        }:
            try:
                defaults = dict(self._defaults_provider(session_id) or {})
            except Exception:  # noqa: BLE001
                defaults = {}
            filled = _apply_tool_defaults(call.name, dict(call.args), defaults)
            if filled != dict(call.args):
                call = ToolCall(id=call.id, name=call.name, args=filled)
        return await super()._default_dispatch(
            call, session_id=session_id, policy=policy, tool_guard=tool_guard
        )


class SwarmService:
    """进程级组合根（单例）；非线程安全，只在 uvicorn 单事件循环里使用。"""

    _instance: "SwarmService | None" = None
    #: 启动期注入的 ``AppConfig``（``instance()`` 首次装配时消费，见 :meth:`configure`）。
    _pending_config: "AppConfig | None" = None

    @classmethod
    def instance(cls) -> "SwarmService":
        if cls._instance is None:
            cls._instance = cls(config=cls._pending_config)
            cls._pending_config = None
        return cls._instance

    @classmethod
    def configure(cls, config: "AppConfig | None") -> None:
        """组合根在 ``create_app()`` 之前注入启动期配置；即使还没建单例也生效。

        为什么不在构造后改属性：服务的水位（路由/轮次/写权限）在首次访问时才装配，
        而路由是惰性构建的，提前把配置挂到类上即可保证第一次请求就用对配置。
        """

        cls._pending_config = config

    @classmethod
    def reset_instance(cls) -> None:
        """测试用：丢掉单例（下次 ``instance()`` 重新装配）。"""

        if cls._instance is not None:
            try:
                cls._instance._mcp_manager.close_all()
            except Exception:  # noqa: BLE001
                pass
        cls._instance = None
        cls._pending_config = None

    def __init__(
        self,
        paths: AppPaths | None = None,
        *,
        db: Any = None,
        gateway: Any = None,
        event_bus: Any = None,
        provider_store: Any = None,
        config: "AppConfig | None" = None,
        max_controller_tokens: int = 2048,
        default_agent_mode: str = "chat",
    ) -> None:
        self.paths = paths or AppPaths()
        self.config = self._resolve_config(config)
        if config is not None:
            # 只有组合根显式注入配置时才改进程级搜索路由器：避免测试/第三方直接构造
            # SwarmService 时产生全局副作用。
            for warning in apply_search_priority(self.config, self.paths):
                _LOGGER.warning(warning)
        self.db = db or SwarmDB(self.paths.db_path)
        self._gateway = gateway
        self._store = provider_store
        self._bus = event_bus if event_bus is not None else EVENT_BUS
        self._runtime: LocalAgentRuntime | None = None
        self._orchestrator: KovenOrchestrator | None = None
        self._loop: ControllerLoop | None = None
        self._brain: GatewayBrain | None = None
        #: v15 命令审批闸门（进程级单例；REST decide 与工具挂起必须共享它）。
        self._approval_gate: ApprovalGate | None = None
        #: 已启用 MCP Server 的常驻连接池与动态工具快照（Worker + Chat 共享）。
        self._mcp_manager = McpToolManager(paths=self.paths)
        self._locks: dict[str, asyncio.Lock] = {}
        self._active_chat_tasks: dict[str, asyncio.Task[Any]] = {}
        self._cancelled_chat_sessions: set[str] = set()
        self.max_controller_tokens = int(max_controller_tokens)
        self.defaults: dict[str, dict[str, Any]] = {}
        #: 会话没有 ``agent_mode`` 字段时的默认模式（config 注入点，默认 chat）。
        mode = str(default_agent_mode or "").strip().lower()
        self.default_agent_mode = mode if mode in {"chat", "collab"} else "chat"
        self._route_warned = False

    def _resolve_config(self, config: "AppConfig | None") -> "AppConfig":
        """缺省读 ``<home>/config.yaml``；读坏时回退默认配置并告警（不阻断启动）。

        语法错由入口（``server_main`` / ``cli serve``）在 bootstrap 阶段拦下；走到
        这里仍失败说明单例是测试或第三方直接构造的，退默认值比抛栈更安全。
        """

        if config is not None:
            return config
        try:
            return load_config(self.paths)
        except ConfigError as exc:
            _LOGGER.warning("读取 config.yaml 失败，使用默认配置：%s", exc)
            return AppConfig()

    def _destructive_policy(self) -> tuple[str, bool, str]:
        """``approvals.destructive_commands`` → ``(approvals, block, note)``。

        chat/headless 路径没有审批回调（没人能点「允许」），``ask`` 必须降为
        ``deny`` 并在拦截 meta 里标明 ``ask->deny(no_operator)``——绝不静默放行。
        """

        approvals_cfg = getattr(self.config, "approvals", None)
        raw = getattr(approvals_cfg, "destructive_commands", "deny")
        return destructive_command_policy(raw, operator_available=False)

    def _chat_guardrails(self, policy: RunPolicy) -> Guardrails:
        """chat 一轮的守卫：审批策略来自配置，无人值守时如实降级。"""

        approvals, _block, note = self._destructive_policy()
        return Guardrails(policy, approvals=approvals, approvals_label=note)

    def _publish_approval_event(self, envelope: dict[str, Any]) -> None:
        self._bus.publish(envelope)

    def approval_gate(self) -> ApprovalGate:
        """进程内命令审批闸门（v15，惰性单例）。

        配置来源 ``config.approvals``：

        - ``enabled``（默认 **false**）：关闭时 ``requires()`` 恒 False，工具直接执行，
          不写任何审批行——无人值守环境（CI / headless / 纯 CLI）不会被审批卡住；
        - ``timeout_seconds``（默认 300）：等待决定的真实上限，超时按拒绝处理；
        - ``tools``（默认 ``run_command`` / ``terminal``）：需要审批的工具名。
        """

        if self._approval_gate is None:
            cfg = getattr(self.config, "approvals", None)
            raw_tools = getattr(cfg, "tools", None)
            tools = coerce_tools(raw_tools) if raw_tools is not None else APPROVAL_DEFAULT_TOOLS
            self._approval_gate = ApprovalGate(
                self.db,
                enabled=bool(getattr(cfg, "enabled", False)),
                timeout_s=float(getattr(cfg, "timeout_seconds", 300) or 300),
                tools=tools,
                on_event=self._publish_approval_event,
            )
        return self._approval_gate

    def _auto_title_enabled(self) -> bool:
        """``sessions.auto_title`` 的有效值（缺字段默认开启，与模板一致）。"""

        sessions_cfg = getattr(self.config, "sessions", None)
        return bool(getattr(sessions_cfg, "auto_title", True))

    def _maybe_auto_title(
        self, session: Mapping[str, Any], text: str, turn: Mapping[str, Any]
    ) -> None:
        """首条用户消息生成会话标题（本地启发式，不调用模型）。

        只在 ``sessions.auto_title`` 开启、且这是会话第一条 turn（``seq == 1``）、
        当前标题仍是默认值（或为空）时改名；用户已手动改过标题就不覆盖。
        派生不出可用标题（空消息/纯标点）时保留默认标题，不编造。
        """

        if not self._auto_title_enabled() or int(turn.get("seq") or 0) != 1:
            return
        title = derive_title_from_message(text)
        if not title:
            return
        current = str(session.get("title") or "").strip()
        if current and current != DEFAULT_SESSION_TITLE:
            return
        session_id = str(session.get("id") or "").strip()
        if not session_id:
            return
        try:
            self.db.update_session(session_id, title=title)
        except Exception as exc:  # noqa: BLE001 - 标题失败不能拖垮本轮对话
            _LOGGER.warning("自动标题写库失败：%s", exc)

    # ---------------------------------------------------------------- 配置
    def provider_store(self) -> ProviderStore:
        if self._store is None:
            self._store = ProviderStore(self.paths, vault=DpapiVault(self.paths))
        return self._store

    def _default_route(self) -> tuple[str, str]:
        """默认模型路由：``config.yaml`` 的 ``model.provider/model.model`` 优先。

        规则（可审计、不静默）：
        - ``model.provider`` 已配置且该 provider 存在且启用 → 用它，模型取
          ``model.model``（为空再退该 provider 的默认模型）；
        - 配置的 provider 不可用（没配/被禁用）→ 回退第一个启用 provider，并**只告警
          一次**，避免每轮 turn 都刷日志；
        - 一个 provider 都没有 → 返回空串，由调用方抛 ``PROVIDER_MISSING``。
        """

        try:
            configs = [cfg for cfg in self.provider_store().configs() if cfg.id and cfg.enabled]
        except Exception:  # noqa: BLE001 - 配置文件坏了按「未配置」处理
            configs = []
        if not configs:
            return "", ""

        want_provider = str(getattr(self.config.model, "provider", "") or "").strip()
        want_model = str(getattr(self.config.model, "model", "") or "").strip()
        chosen = next((cfg for cfg in configs if str(cfg.id) == want_provider), None) if want_provider else None
        if chosen is None:
            if want_provider and not self._route_warned:
                self._route_warned = True
                _LOGGER.warning(
                    "config.yaml 的 model.provider=%s 未配置或已禁用，回退到 %s",
                    want_provider,
                    configs[0].id,
                )
            chosen = configs[0]
            want_model = ""
        model = want_model or str(
            chosen.default_model or (chosen.models[0] if chosen.models else "") or ""
        )
        return str(chosen.id), model

    def _provider_configs(self) -> dict[str, Any]:
        """``providers.json`` 的 ``{id: ProviderConfig}``；读坏按空表处理（不阻断默认路由）。"""

        try:
            return {
                str(cfg.id): cfg
                for cfg in self.provider_store().configs()
                if str(getattr(cfg, "id", "") or "")
            }
        except Exception:  # noqa: BLE001 - 配置损坏时仍允许默认路由
            return {}

    def _route_for_session(
        self,
        session: Mapping[str, Any],
        *,
        provider_id: Optional[str] = None,
        model: Optional[str] = None,
    ) -> tuple[str, str]:
        """解析一轮真实调用的 ``(provider, model)``，优先级：

        1. 本次 turn 显式覆盖（``TurnIn.provider_id/model``，**不落库**）；
        2. 会话存储值（``swarm_sessions.provider_id/model``，v14）；
        3. ``config.yaml`` 默认路由（:meth:`_default_route`）。

        ``model`` 为空时回退该供应商的 ``default_model``（再退 ``models[0]``）。
        显式覆盖非法（供应商/模型不存在）→ ``ServiceError`` 400；会话里存的供应商
        已被删除时记 warning 并回退默认路由（历史选择不能把会话永久卡死）。
        """

        configs = self._provider_configs()
        override_provider = str(provider_id or "").strip() if provider_id is not None else ""
        override_model = str(model or "").strip() if model is not None else ""
        session_provider = str(session.get("provider_id") or "").strip()
        session_model = str(session.get("model") or "").strip()

        if not override_provider and not override_model and not session_provider:
            return self._default_route()
        if not override_provider and override_model and not session_provider:
            raise ServiceError(
                "MODEL_REQUIRES_PROVIDER",
                "选择了模型但没有选择供应商",
                400,
            )

        chosen_id = override_provider or session_provider
        provider = configs.get(chosen_id)
        if provider is None:
            if override_provider:
                raise ServiceError(
                    "PROVIDER_NOT_FOUND",
                    f"供应商 {chosen_id} 不存在，请刷新供应商列表后重选",
                    400,
                )
            _LOGGER.warning(
                "会话 %s 保存的供应商 %s 已不存在，本轮回退默认路由",
                session.get("id") or "",
                chosen_id,
            )
            return self._default_route()

        models = [str(item).strip() for item in (getattr(provider, "models", ()) or ())]
        if override_model:
            if override_model not in models:
                raise ServiceError(
                    "MODEL_NOT_FOUND",
                    f"模型 {override_model} 不在供应商 {chosen_id} 的模型列表里",
                    400,
                )
            chosen_model = override_model
        else:
            # 换了供应商时不能沿用另一家的模型名。
            same_provider = chosen_id == session_provider
            chosen_model = session_model if same_provider else ""
            if chosen_model and chosen_model not in models:
                if override_provider:
                    raise ServiceError(
                        "MODEL_NOT_FOUND",
                        f"模型 {chosen_model} 不在供应商 {chosen_id} 的模型列表里",
                        400,
                    )
                _LOGGER.warning(
                    "会话 %s 保存的模型 %s 已不在供应商 %s 的模型列表里，本轮用默认模型",
                    session.get("id") or "",
                    chosen_model,
                    chosen_id,
                )
                chosen_model = ""
        if not chosen_model:
            chosen_model = str(getattr(provider, "default_model", "") or "").strip()
        if not chosen_model and models:
            chosen_model = models[0]
        return chosen_id, chosen_model

    def gateway(self) -> Any:
        if self._gateway is None:
            configs = [cfg for cfg in self.provider_store().configs() if cfg.id]
            if not configs:
                raise ServiceError(
                    "PROVIDER_MISSING",
                    "尚未配置任何模型供应商（先 POST /api/v1/providers 或在配置中心添加）",
                    409,
                )
            self._gateway = LLMGateway(
                configs,
                vault=DpapiVault(self.paths),
                recorder=self._record_llm,
                emit=self._emit,
                # ``web.search_backend=openai-native`` 时由 Codex Responses 服务端搜索。
                web_search_backend=native_search_backend(getattr(self, "config", None)),
            )
        return self._gateway

    def _record_llm(self, **row: Any) -> Any:
        payload = {key: value for key, value in row.items() if key in _LLM_ROW_FIELDS}
        try:
            return self.db.add_llm_request(**payload)
        except Exception:  # noqa: BLE001 - 记账失败不能打断对话
            return None

    def _emit(self, event: str, payload: Mapping[str, Any]) -> None:
        """把编排/网关事件发到 WS 总线；未知事件类型安静跳过（不伪造 seq）。"""

        try:
            kind = WsEventType(str(event))
        except ValueError:
            return
        data = dict(payload or {})
        try:
            self._bus.publish(
                WsEventEnvelope(
                    seq=0,
                    ts=time.time(),
                    project_id=str(data.get("project_id") or ""),
                    session_id=str(data.get("session_id") or ""),
                    run_id=str(data.get("run_id") or "") or None,
                    card_id=str(data.get("card_id") or "") or None,
                    actor=str(data.get("actor") or "system"),
                    type=kind,
                    payload=data,
                )
            )
        except Exception:  # noqa: BLE001 - 事件是增强信息，失败不阻断编排
            return

    # ---------------------------------------------------------------- 装配
    def _spec_factory(self, **kwargs: Any) -> WorkerTaskSpec:
        return WorkerTaskSpec(**kwargs)

    def _executor_factory(self, spec: WorkerTaskSpec) -> ToolSandbox:
        #: 组合根要把**所有**工具模块（含已启用 MCP 动态工具）都挂进来，再让 ToolSandbox
        #: 按角色能力组裁剪；少挂一个模块（例如曾经漏了 web_tools）时，白名单里配了也用不上。
        builtin_names = {
            s.name
            for mod in (builtin_tools, web_tools, swarm_tools)
            for s in getattr(mod, "SPECS", ())
        }
        mcp_module = self._mcp_manager.as_tool_module(reserved_names=builtin_names)
        executor: Any = ComposedExecutor(
            cast(Any, [builtin_tools, web_tools, swarm_tools, mcp_module])
        )
        if not bool(getattr(self.config.agent, "allow_writes", True)):
            # agent.allow_writes=false：worker 侧直接看不到写工具（只读沙箱）。
            executor = _ReadOnlyToolExecutor(executor)
        profile = default_profile(str(spec.role))
        # 只读委派（delegation.READONLY_STAGE + 无 ownership）：物理裁掉写/执行工具，
        # 不是调用期拒绝 —— 子代理的 schema 里根本没有它们。
        if (
            str(getattr(spec, "stage", "") or "") == delegation_module.READONLY_STAGE
            and not tuple(spec.ownership_globs or ())
        ):
            overrides = dict(profile.tool_overrides or {})
            for name in _READONLY_DISABLED_TOOLS:
                overrides.setdefault(name, False)
            profile = profile.model_copy(update={"tool_overrides": overrides})
        return ToolSandbox(
            executor,
            self.db,
            workspace_root=str(spec.working_directory),
            role_profile=profile,
            ownership=tuple(spec.ownership_globs or ()),
            session_id=str(spec.session_id),
            run_id=str(spec.run_id),
            card_id=str(spec.card_id),
            orchestrator=self.orchestrator(),
            event_bus=self._bus,
            subagent_id=str(spec.worker_id or ""),
            approval_gate=self.approval_gate(),
        )

    def runtime(self) -> LocalAgentRuntime:
        if self._runtime is None:
            self._runtime = LocalAgentRuntime(
                self.gateway(),
                db=self.db,
                event_bus=self._bus,
                tool_executor_factory=self._executor_factory,
                # B-D8b：type=cli_worker 的卡片走「独立 worktree → CLI 执行 → 我们重跑 DoD」。
                cli_worker_runner=CliWorkerRunner(
                    self.db, worktree_manager=WorktreeManager(self.paths)
                ),
                config=self.config,
                # 模型窗口目录（storage 层唯一事实源）在运行时按 provider/model/base_url 查。
                paths=self.paths,
            )
        return self._runtime

    def orchestrator(self) -> KovenOrchestrator:
        if self._orchestrator is None:
            provider_id, model = self._default_route()
            approvals, block_destructive, note = self._destructive_policy()
            config = {
                "default_provider": provider_id,
                "default_model": model,
                "default_mode": "collab",
                # approvals.destructive_commands 映射到编排器既有的布尔语义；
                # ``destructive_approvals`` 只用于拦截事件，标明是否为 ask 降级。
                "block_destructive_commands": block_destructive,
                "destructive_approvals": note or approvals,
            }
            self._orchestrator = KovenOrchestrator(
                self.db,
                runtime=self.runtime(),
                paths=self.paths,
                spec_factory=self._spec_factory,
                config=config,
                repo_root="",
                evidence_gate=EvidenceGate(self.db),
                verifier_flow=VerifierFlow(
                    self.db,
                    executor=ComposedExecutor(cast(Any, [builtin_tools])),
                ),
                event_sink=self._emit,
            )
        return self._orchestrator

    def _configured_reasoning_effort(self) -> str | None:
        """``config.yaml`` 里**显式写下**的 ``model.reasoning_effort``。

        只认文件里真实存在的键：没写就是 ``None``（不传该参数），
        不用 pydantic 的 ``"medium"`` 默认值替用户做决定。
        """

        from koven.storage.runtime_settings import model_reasoning_effort  # noqa: PLC0415

        try:
            return model_reasoning_effort(self.paths)
        except Exception:  # noqa: BLE001 - 配置读取失败按未配置处理
            return None

    def brain(self) -> GatewayBrain:
        if self._brain is None:
            provider_id, model = self._default_route()
            self._brain = GatewayBrain(
                self.gateway(),
                provider_id=provider_id,
                model=model,
                max_tokens=self.max_controller_tokens,
                reasoning_effort=self._configured_reasoning_effort(),
            )
        return self._brain

    def controller_brain(
        self,
        provider_id: str,
        model: str,
        *,
        reasoning_effort: Optional[str] = None,
    ) -> GatewayBrain:
        """为某个会话的模型选择临时构造总控 brain（不污染单例 ``self._brain``）。

        只有会话/turn 选择与 ``config.yaml`` 默认路由不同时才会被调用；失败路径
        与默认 brain 完全一致（同一网关、同一 ``max_tokens`` / 推理档位）。
        """

        return GatewayBrain(
            self.gateway(),
            provider_id=provider_id,
            model=model,
            max_tokens=self.max_controller_tokens,
            reasoning_effort=reasoning_effort or self._configured_reasoning_effort(),
        )

    def controller(self) -> ControllerLoop:
        if self._loop is None:
            provider_id, model = self._default_route()
            # agent.max_turns：单轮会话最大工具循环次数；非法值退回常量兜底。
            try:
                max_rounds = int(getattr(self.config.agent, "max_turns", MAX_CONTROLLER_ROUNDS))
            except (TypeError, ValueError):
                max_rounds = MAX_CONTROLLER_ROUNDS
            if max_rounds < 1:
                max_rounds = MAX_CONTROLLER_ROUNDS
            self._loop = _DefaultsControllerLoop(
                self.orchestrator(),
                self.runtime(),
                self.db,
                self.paths,
                brain=self.brain(),
                provider_id=provider_id,
                model=model,
                max_rounds=max_rounds,
                event_sink=self._emit,
                defaults_provider=self.session_defaults,
                brain_factory=self.controller_brain,
                config=self.config,
            )
        return self._loop

    # ---------------------------------------------------------------- 默认值
    def session_defaults(self, session_id: str) -> dict[str, Any]:
        """项目级默认值：worktree 路径 / DoD / ownership / contract。"""

        session = self.db.get_session(session_id)
        if session is None:
            raise ServiceError("SESSION_NOT_FOUND", f"会话 {session_id} 不存在", 404)
        project = self.db.get_project(str(session.get("project_id") or "")) or {}
        root = str(project.get("root_path") or "")
        worktree = str(session.get("worktree_path") or "") or root
        dod = [str(item) for item in (project.get("default_dod_commands") or []) if str(item).strip()]
        if not dod:
            dod = [DEFAULT_DOD]
        return {
            "repo_path": worktree,
            "dod_commands": dod,
            "ownership": ["**"],
            "mode": "collab",
            "contract_md": (
                "## Contract\n"
                f"- 工作目录：{worktree}\n"
                "- 只改本卡 ownership 内的文件；改前先 read_file\n"
                f"- DoD：{' / '.join(dod)} 必须真实 exit 0 才能交卡\n"
            ),
        }

    # ---------------------------------------------------------------- 对外
    def run_lock(self, session_id: str) -> asyncio.Lock:
        key = str(session_id)
        lock = self._locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[key] = lock
        return lock

    def cancel_chat_turn(self, session_id: str) -> bool:
        """取消正在运行的普通 chat 对话任务；若当前无活跃 chat 任务返回 ``False``。"""

        sid = str(session_id or "").strip()
        if not sid:
            return False
        task = self._active_chat_tasks.get(sid)
        if task is None or task.done():
            return False
        self._cancelled_chat_sessions.add(sid)
        task.cancel()
        return True

    async def steer_run(self, session_id: str, text: str, *, card_id: str = "") -> dict[str, Any]:
        """运行中把用户消息当「引导」投给正在跑的 worker（不是开新一轮）。"""

        body = str(text or "").strip()
        if not body:
            raise ServiceError("EMPTY_STEER", "引导内容不能为空", 422)
        if self.db.get_session(session_id) is None:
            raise ServiceError("SESSION_NOT_FOUND", f"会话 {session_id} 不存在", 404)
        payload = SteerPayload(text=body, card_id=str(card_id or ""))
        delivered = await self.runtime().steer_card(session_id, str(card_id or ""), payload)
        return {"ok": delivered > 0, "delivered": delivered, "text": body}

    async def interrupt_run(self, session_id: str, run_id: str) -> dict[str, Any]:
        """停止一轮运行：取消本会话所有在跑的 worker，并把未收口的卡与 run 标为 interrupted。

        只做「停」，不做「回滚」：已改的文件留在 worktree 里，由用户决定合并还是丢弃。
        """

        session = self.db.get_session(session_id)
        if session is None:
            raise ServiceError("SESSION_NOT_FOUND", f"会话 {session_id} 不存在", 404)
        run = self.db.get_run(session_id, run_id)
        if run is None:
            raise ServiceError("RUN_NOT_FOUND", f"运行 {run_id} 不存在", 404)

        cancelled = await self.runtime().cancel_session(session_id)
        stopped: list[str] = []
        for card in self.db.list_cards(session_id, run_id=run_id, limit=10_000):
            status = str(card.get("status") or "")
            if status in {"queued", "contract", "develop", "review", "running", "verifying"}:
                self.db.update_card(
                    session_id,
                    str(card["id"]),
                    status="interrupted",
                    summary=str(card.get("summary") or "") or "已被用户停止",
                )
                stopped.append(str(card["id"]))
        phase = str(run.get("phase") or "")
        if phase not in {"completed", "cancelled", "interrupted"}:
            self.db.update_run(session_id, run_id, phase="interrupted")
            phase = "interrupted"
        self._emit(
            "run.updated",
            {"session_id": session_id, "run_id": run_id, "project_id": str(session.get("project_id") or "")},
        )
        return {
            "ok": True,
            "run_id": run_id,
            "phase": phase,
            "cancelled_workers": cancelled,
            "stopped_cards": stopped,
        }

    # ---------------------------------------------------------------- 聊天模式
    def agent_mode(self, session: Mapping[str, Any]) -> str:
        """会话级代理模式：``session.agent_mode`` 优先，否则用构造期 config。

        迁移尚未给 ``swarm_sessions`` 加列时，``session.get`` 自然回落；后续加列
        只需让 DB 返回该字段，无需再改这里。
        """

        raw = str(session.get("agent_mode") or session.get("agentMode") or "").strip().lower()
        if raw in {"chat", "collab"}:
            return raw
        return self.default_agent_mode

    def has_active_run(self, session_id: str) -> bool:
        """会话是否还有活跃 Run（决定是否继续走旧 ControllerLoop）。"""

        try:
            runs = self.db.list_runs(session_id, limit=20)
        except Exception:  # noqa: BLE001 - 读模型失败按「无活跃 Run」处理
            return False
        return any(str(run.get("phase") or "") in _ACTIVE_RUN_PHASES for run in runs)

    def _chat_worktree(self, session: Mapping[str, Any]) -> str:
        """chat 工具的工作区：会话 worktree → 项目根 → 进程 cwd。"""

        worktree = str(session.get("worktree_path") or "").strip()
        if worktree:
            return worktree
        try:
            project = self.db.get_project(str(session.get("project_id") or "")) or {}
        except Exception:  # noqa: BLE001
            project = {}
        return str(project.get("root_path") or "").strip() or os.getcwd()

    def _chat_history(self, session_id: str) -> list[dict[str, Any]]:
        """取最近 ``CHAT_HISTORY_TURNS`` 轮 turn 转成模型 messages（不含统计）。

        兼容旧调用方（测试/快照只看 messages）；需要预算统计用
        :meth:`_chat_history_with_stats`。
        """

        messages, _stats = self._chat_history_with_stats(session_id)
        return messages

    def _chat_history_with_stats(
        self, session_id: str
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """取最近 ``CHAT_HISTORY_TURNS`` 轮 turn 转成模型 messages，含工具消息。

        组装规则：

        - 正文（``role=architect`` → ``assistant``，其余 → ``user``）行为与改动前
          完全一致：一轮一条，内容取 ``chat_turns.content``；
        - 带工具片段的轮按 ``segments`` 的**真实顺序**装配：工具调用用
          ``assistant.tool_calls`` 表达，结果用 ``role=tool`` + ``tool_call_id``，
          两者一一对应（OpenAI/Anthropic 的硬要求）；
        - 工具内容只读 ``tool_execution_logs.result_summary``（已被 ``/prune``
          换成占位行的，注入的就是占位行——这才是 prune 真正省 token 的前提），
          或片段自带的 ``output``；**不拼正文、不截断正文**；
        - 工具消息总字符超 ``CHAT_TOOL_HISTORY_CHARS`` 时从最旧的开始成对丢弃
          （见 :func:`_trim_tool_history`），丢弃条数写进 ``stats`` 供日志；
        - ``segments`` 缺失/解析失败/没有可用输出 → 回退改动前的纯正文行为。

        ``stats`` 字段：``tool_messages`` / ``dropped_tool_messages`` /
        ``tool_chars`` / ``unpaired_tool_segments`` / ``budget_overflow_chars``。
        """

        stats: dict[str, Any] = {
            "tool_messages": 0,
            "dropped_tool_messages": 0,
            "tool_chars": 0,
            "unpaired_tool_segments": 0,
            "budget_overflow_chars": 0,
        }
        try:
            rows = self.db.list_recent_turns(session_id, limit=CHAT_HISTORY_TURNS)
        except Exception:  # noqa: BLE001 - 历史读失败不阻断本轮
            rows = []

        parsed: list[tuple[Mapping[str, Any], list[dict[str, Any]]]] = [
            (row, _parse_chat_segments(row.get("segments"))) for row in rows
        ]
        has_tool_segments = any(
            any(segment["kind"] == "tool" for segment in segments) for _, segments in parsed
        )
        # 只有真的存在工具片段的会话才读工具日志：旧会话零额外开销。
        logs = self._chat_tool_logs(session_id, rows) if has_tool_segments else []

        messages: list[dict[str, Any]] = []
        exchanges: list[dict[str, Any]] = []
        for turn_index, (row, segments) in enumerate(parsed):
            role = str(row.get("role") or "").strip().lower()
            if role == "system":
                continue
            text_role = "assistant" if role in {"architect", "assistant"} else "user"
            content = str(row.get("content") or "").strip()
            tool_segments = [segment for segment in segments if segment["kind"] == "tool"]
            if not tool_segments:
                # 改动前的行为：一轮一条正文消息。
                if content:
                    messages.append({"role": text_role, "content": content})
                continue

            window = self._tool_logs_for_turn(parsed, turn_index, logs)
            used_log_ids: set[Any] = set()
            turn_messages: list[dict[str, Any]] = []
            pending: list[dict[str, Any]] = []

            def _flush(calls: list[dict[str, Any]]) -> None:
                if not calls:
                    return
                turn_messages.append(
                    {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "id": call["id"],
                                "type": "function",
                                "function": {
                                    "name": call["name"],
                                    "arguments": call["arguments"],
                                },
                            }
                            for call in calls
                        ],
                    }
                )
                for call in calls:
                    turn_messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": call["id"],
                            "name": call["name"],
                            "content": call["content"],
                        }
                    )
                pending.clear()

            for segment in segments:
                if segment["kind"] == "text":
                    _flush(pending)
                    previous = turn_messages[-1] if turn_messages else None
                    if (
                        previous is not None
                        and previous.get("role") == text_role
                        and not previous.get("tool_calls")
                    ):
                        previous["content"] = str(previous["content"]) + segment["text"]
                    else:
                        turn_messages.append(
                            {"role": text_role, "content": segment["text"]}
                        )
                    continue
                resolved = self._resolve_tool_segment(
                    segment, window, turn_index, used_log_ids
                )
                if resolved is None:
                    stats["unpaired_tool_segments"] += 1
                    continue
                pending.append(resolved)
            _flush(pending)

            if not turn_messages and content:
                # 工具有调用但一条输出都取不到：回到「只注入正文」，不丢这一轮。
                turn_messages.append({"role": text_role, "content": content})

            messages.extend(turn_messages)
            for message in turn_messages:
                if message.get("role") != "tool":
                    continue
                exchanges.append(
                    {
                        "turn_index": turn_index,
                        "call_id": str(message.get("tool_call_id") or ""),
                        "chars": len(str(message.get("content") or "")),
                    }
                )
            stats["tool_messages"] += sum(
                1 for message in turn_messages if message.get("role") == "tool"
            )

        kept_chars, dropped, overflow = _trim_tool_history(
            messages, exchanges, turn_count=len(parsed)
        )
        stats["tool_chars"] = kept_chars
        stats["dropped_tool_messages"] = dropped
        stats["budget_overflow_chars"] = overflow
        return messages, stats

    def _chat_tool_logs(
        self, session_id: str, rows: Sequence[Mapping[str, Any]]
    ) -> list[dict[str, Any]]:
        """最近历史窗口内真实执行过的工具日志（``id`` 升序 = 执行顺序）。"""

        if not rows:
            return []
        fetch = getattr(self.db, "list_tool_logs_since", None)
        if not callable(fetch):
            return []
        try:
            start = (
                min(float(row.get("created_at") or 0.0) for row in rows)
                - CHAT_TOOL_LOG_WINDOW_SLACK
            )
            found = fetch(
                session_id, since=start, limit=CHAT_TOOL_HISTORY_LOG_LIMIT
            )
        except Exception:  # noqa: BLE001 - 读日志失败退回纯正文
            return []
        return [dict(row) for row in (found or []) if isinstance(row, Mapping)]

    @staticmethod
    def _tool_logs_for_turn(
        parsed: Sequence[tuple[Mapping[str, Any], list[dict[str, Any]]]],
        turn_index: int,
        logs: Sequence[Mapping[str, Any]],
    ) -> list[Mapping[str, Any]]:
        """落在「上一轮结束 → 本轮落库」之间的工具日志（本轮真实执行的那些）。

        一轮 = 一条 user 消息触发的全部工具往返；harness 在所有往返跑完后才写
        architect turn，所以该轮日志的时间必在 ``(上一条 turn, 本条 turn.created_at]``。
        只按名字取「最近的历史日志」会把上一次协作 Run 的输出错配上，因此必须用时间窗。
        """

        turn = parsed[turn_index][0]
        end = float(turn.get("created_at") or 0.0) + CHAT_TOOL_LOG_WINDOW_SLACK
        start = float("-inf")
        if turn_index > 0:
            start = float(parsed[turn_index - 1][0].get("created_at") or 0.0)
        return [
            row
            for row in logs
            if start <= float(row.get("created_at") or 0.0) <= end
        ]

    @staticmethod
    def _resolve_tool_segment(
        segment: Mapping[str, Any],
        window: Sequence[Mapping[str, Any]],
        turn_index: int,
        used_log_ids: set[Any],
    ) -> Optional[dict[str, Any]]:
        """把一个工具片段配上真实输出；配不上返回 ``None``（绝不用空内容凑数）。

        优先用片段自带的输出（历史/其它写入路径），否则按「同轮时间窗 + 归一化
        工具名」取第一条还没用过的日志。日志里的 ``result_summary`` 就是模型当时
        看到的那份，``/prune`` 换成占位行后这里读到的自然是占位行。
        """

        name = str(segment.get("name") or "").strip()
        wanted = canonical_tool_name(name)
        for row in window:
            log_id = row.get("id")
            if log_id in used_log_ids:
                continue
            row_name = canonical_tool_name(str(row.get("tool_name") or ""))
            if row_name != wanted:
                continue
            used_log_ids.add(log_id)
            return {
                "id": str(segment.get("call_id") or f"call_log_{log_id}_{turn_index}"),
                "name": name,
                "arguments": _tool_call_args_text(row.get("args")),
                "content": str(row.get("result_summary") or ""),
            }
        inline = segment.get("output")
        if isinstance(inline, str) and inline.strip():
            return {
                "id": str(segment.get("call_id") or f"call_seg_{turn_index}"),
                "name": name,
                "arguments": "{}",
                "content": inline,
            }
        return None

    def _chat_tool_registry(self) -> Mapping[str, harness_tools.ToolBinding]:
        """合并静态 harness 注册表与已启用 MCP 动态工具绑定。"""
        mcp_module = self._mcp_manager.as_tool_module(
            reserved_names=harness_tools.REGISTRY.keys()
        )
        if not mcp_module.SPECS:
            return harness_tools.REGISTRY
        merged = dict(harness_tools.REGISTRY)
        for spec in mcp_module.SPECS:
            merged[spec.name] = harness_tools.ToolBinding(
                spec=spec,
                module="mcp_tools",
                handler=lambda ctx, args, _m=mcp_module, _n=spec.name: _m.execute(
                    ctx, _n, dict(args or {})
                ),
                write=bool(spec.write),
                roles=tuple(spec.roles or ()),
                modes=tuple(spec.modes or ()),
                activity=str(spec.activity_kind),
            )
        return merged

    def _build_chat_executor(
        self,
        registry: Mapping[str, harness_tools.ToolBinding],
        worktree: str,
        events: Any,
        session_id: str = "",
    ) -> ToolExecutor:
        return _ChatToolExecutor(
            registry=registry,
            defaults_provider=self.session_defaults if session_id else None,
            events=events,
            worktree_path=str(worktree or ""),
            timeout_s=CHAT_TOOL_TIMEOUT_S,
            approval_gate=self.approval_gate(),
            context_extras={
                "db": self.db,
                "orchestrator": self.orchestrator(),
                "config": self.config,
                "paths": self.paths,
                swarm_tools.DELEGATION_RUNTIME_KEY: self.runtime(),
                swarm_tools.DELEGATION_SPEC_FACTORY_KEY: self._spec_factory,
            },
        )

    def chat_executor(self, worktree: str, events: Any, session_id: str = "") -> ToolExecutor:
        """chat 模式的工具执行器（用 harness 的注册表 + 动态 MCP 工具，不是 ToolSandbox）。

        ``context_extras`` 把组合根能力注入工具层：DB、编排器、委派 runtime 与
        spec 工厂。``koven_delegate`` 靠后两者启动 ``LocalAgentRuntime`` 子代理。
        默认值注入与旧总控共用同一套规则（``_apply_tool_defaults``）。
        """

        return self._build_chat_executor(
            self._chat_tool_registry(), worktree, events, session_id
        )

    async def _chat_executor_async(
        self, worktree: str, events: Any, session_id: str = ""
    ) -> ToolExecutor:
        """在工作线程装配动态 MCP 工具，避免首次启动阻塞 uvicorn 事件循环。"""

        registry = await asyncio.to_thread(self._chat_tool_registry)
        return self._build_chat_executor(registry, worktree, events, session_id)

    #: 会话工作区已验证可写时的写范围：范围就是整个会话工作区。
    #:
    #: 这不是「默认全放行」：只有 (a) 会话/锁显式声明了 ownership，或
    #: (b) ``workspace_mode`` 可写且工作区目录真实存在，才生效；取不到真实
    #: ownership 时返回空元组（只读），harness 的写工具会被物理拒绝。
    _WORKSPACE_WRITE_SCOPE: tuple[str, ...] = ("**",)

    @staticmethod
    def _clean_ownership(values: Any) -> tuple[str, ...]:
        if isinstance(values, str):
            values = (values,)
        if not isinstance(values, (list, tuple, set, frozenset)):
            return ()
        cleaned: list[str] = []
        for raw in values:
            glob = str(raw or "").replace("\\", "/").strip()
            if glob:
                cleaned.append(glob)
        return tuple(cleaned)

    def _session_lock_ownership(self, session: Mapping[str, Any]) -> tuple[str, ...]:
        """会话创建时通过 ``SessionCreate.ownership`` 声明的写范围（落在锁 meta）。"""

        project_id = str(session.get("project_id") or "").strip()
        session_id = str(session.get("id") or "").strip()
        if not project_id or not session_id:
            return ()
        try:
            rows = self.db.list_active_locks(project_id)
        except Exception:  # noqa: BLE001 - 锁视图读失败按未声明处理
            return ()
        for row in rows:
            if str(row.get("session_id") or "") != session_id:
                continue
            raw = row.get("meta_json")
            if isinstance(raw, str) and raw.strip():
                try:
                    meta = json.loads(raw)
                except ValueError:
                    meta = {}
            elif isinstance(raw, Mapping):
                meta = dict(raw)
            else:
                meta = {}
            declared = self._clean_ownership(
                meta.get("ownership") if isinstance(meta, Mapping) else None
            )
            if declared:
                return declared
        return ()

    def _chat_ownership(self, session: Mapping[str, Any]) -> tuple[str, ...]:
        """解析 chat 会话的真实写入范围；取不到就返回空（只读）。"""

        declared = self._clean_ownership(session.get("ownership"))
        if declared:
            return declared
        declared = self._session_lock_ownership(session)
        if declared:
            return declared
        mode = str(session.get("workspace_mode") or "").strip().lower()
        if mode == "readonly_head":
            return ()
        worktree = str(session.get("worktree_path") or "").strip()
        if not worktree:
            try:
                project = self.db.get_project(str(session.get("project_id") or "")) or {}
            except Exception:  # noqa: BLE001 - 项目读失败按无工作区处理
                project = {}
            worktree = str(project.get("root_path") or "").strip()
        if not worktree or not Path(worktree).is_dir():
            return ()  # 没有真实可写工作区 = 不许写
        return self._WORKSPACE_WRITE_SCOPE

    def _chat_policy(self, session: Mapping[str, Any], *, model: str = "") -> RunPolicy:
        """chat 的 RunPolicy：角色 ``main``（全量内置工具）、写权限限于会话工作区。

        ``ownership`` 来自会话/锁的真实声明；只有能解析出非空写范围、且全局
        ``agent.allow_writes`` 打开时 ``allow_writes`` 才为真——取不到就不许写。
        harness executor 会用它做 ownership / Write-Before-Fresh-Read 硬校验。

        system prompt 的「身份」来自家目录 ``AGENTS.md``，「项目约定」来自会话
        工作区 ``AGENTS.md``（都是可选叠加），末尾始终追加固定行为约束——见
        :func:`build_chat_system_prompt`。
        """

        _default_provider, default_model = self._default_route()
        route_model = str(model or default_model or "")
        ownership = self._chat_ownership(session)
        agent_cfg = getattr(self.config, "agent", None)
        config_allows_writes = bool(getattr(agent_cfg, "allow_writes", True))
        return RunPolicy(
            role="main",
            mode="chat",
            max_turns=CHAT_MAX_TURNS,
            max_cost_usd=CHAT_MAX_COST_USD,
            allow_writes=bool(ownership) and config_allows_writes,
            ownership=ownership,
            model=route_model,
            system_prompt=build_chat_system_prompt(
                home_root=self.paths.root,
                workspace_path=str(session.get("workspace_path") or "").strip() or None,
            ),
        )

    async def _run_chat_turn(
        self,
        session_id: str,
        session: Mapping[str, Any],
        turn_user: Mapping[str, Any],
        *,
        provider_id: str = "",
        model: str = "",
        reasoning_effort: Optional[str] = None,
    ) -> dict[str, Any]:
        """普通聊天一轮：harness.loop.run_turn 驱动，不建 Run。

        ``provider_id`` / ``model`` 是本轮已解析好的真实路由（turn 覆盖 > 会话选择 >
        默认路由）；空串表示沿用 :meth:`_default_route`（不伪造供应商）。
        """

        worktree = self._chat_worktree(session)
        if not provider_id:
            # 会话未选模型时的历史路径：默认路由（model 可能是空串 → 网关自己取默认）。
            provider_id, model = self._default_route()
        events = _HarnessEvents(
            self._emit, session_id, str(session.get("project_id") or "")
        )
        brain = ChatBrain(
            self.gateway(),
            provider_id=provider_id,
            model=model,
            max_tokens=self.max_controller_tokens,
            session_id=session_id,
            reasoning_effort=reasoning_effort or self._configured_reasoning_effort(),
        )
        policy = self._chat_policy(session, model=model)
        guardrails = self._chat_guardrails(policy)

        started = time.perf_counter()
        run_before = self._latest_run_id(session_id)
        current_task = asyncio.current_task()
        if current_task is not None:
            self._active_chat_tasks[session_id] = current_task
        self._cancelled_chat_sessions.discard(session_id)
        try:
            executor = await self._chat_executor_async(worktree, events, session_id)
            # 长期记忆：每轮重读 <home>/memories 下的 MEMORY.md / USER.md；开关关、
            # 仅模板或两者都空时给 None，避免向提示词里塞空标题。
            memory_payload = load_memory(self.paths, self.config).as_prompt_payload()
            async with self.run_lock(session_id):
                messages, history_stats = self._chat_history_with_stats(session_id)
                if history_stats.get("tool_messages") or history_stats.get("dropped_tool_messages"):
                    # 预算裁剪必须可见：注入多少条、丢了多少条、真实占用多少字符。
                    _LOGGER.info(
                        "chat 历史注入工具消息 %d 条（%d 字符，预算 %d）；"
                        "丢弃最旧 %d 条；未配上输出 %d 段；超预算 %d 字符",
                        history_stats.get("tool_messages") or 0,
                        history_stats.get("tool_chars") or 0,
                        CHAT_TOOL_HISTORY_CHARS,
                        history_stats.get("dropped_tool_messages") or 0,
                        history_stats.get("unpaired_tool_segments") or 0,
                        history_stats.get("budget_overflow_chars") or 0,
                    )
                turn = await run_harness_turn(
                    session_id=session_id,
                    messages=messages,
                    policy=policy,
                    brain=brain,
                    executor=executor,
                    guardrails=guardrails,
                    events=events,
                    memory=memory_payload,
                    streaming=streaming_enabled(self.config),
                )
        except asyncio.CancelledError:
            self._emit("llm.done", events._payload(cancelled=True, stop_reason="cancelled"))
            if session_id in self._cancelled_chat_sessions:
                self._cancelled_chat_sessions.discard(session_id)
                return {
                    "ok": False,
                    "session_id": session_id,
                    "run_id": "",
                    "mode": "chat",
                    "blocked": False,
                    "reason": "cancelled",
                    "rounds": 0,
                    "final_text": "",
                    "turn_id": "",
                    "user_turn_id": str(turn_user.get("id") or ""),
                    "tool_calls": [],
                    "elapsed_ms": int((time.perf_counter() - started) * 1000),
                }
            raise
        finally:
            if current_task is not None and self._active_chat_tasks.get(session_id) is current_task:
                self._active_chat_tasks.pop(session_id, None)
            self._cancelled_chat_sessions.discard(session_id)
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        # chat 本身不建 Run；但模型可能通过 koven_init_run 工具建了新的 Run，
        # 这时把真实 run_id 回报给前端（与旧路径同一字段语义），下一条消息即转 collab。
        run_after = self._latest_run_id(session_id)
        created_run_id = run_after if run_after and run_after != run_before else ""

        #: 多轮工具往返时 ``text`` 只是最后一轮文本；写回对话流用 ``joined_text``，
        #: 否则用户只能看到最后一句，中间的工具结论会丢。
        final_text = str(getattr(turn, "joined_text", "") or turn.text or "").strip()
        # 超窗兜底失败必须给用户可读原因（含「上下文过长」），不落成空答复，
        # 也不能因为之前轮次有部分正文就把失败原因吞掉。
        overflow_error = str(getattr(brain, "overflow_error", "") or "").strip()
        if overflow_error:
            final_text = f"{final_text}\n\n{overflow_error}".strip() if final_text else overflow_error
        if not final_text:
            final_text = f"[{turn.stop_reason or 'error'}] 本轮没有生成正文。"
        blocked = str(turn.stop_reason or "") in {"error", "max_turns", "guardrail"}
        token_count = sum(int(v or 0) for v in dict(turn.usage or {}).values())
        #: 有序片段（v11）失败不能让整轮失败：回退旧格式照样写回内容。
        try:
            assistant = self.db.add_chat_turn(
                session_id=session_id,
                role="architect",  # 前端角色表沿用 architect；喂模型时映射为 assistant
                content=final_text,
                token_count=token_count,
                segments=getattr(turn, "segments", None),
            )
        except Exception as exc:  # noqa: BLE001 - 落库降级，不阻断本轮答复
            _LOGGER.warning("segments 写入失败，回退旧格式：%s", exc)
            assistant = self.db.add_chat_turn(
                session_id=session_id,
                role="architect",
                content=final_text,
                token_count=token_count,
            )
        return {
            "ok": not blocked,
            "session_id": session_id,
            "run_id": created_run_id,
            "mode": "chat",
            "blocked": blocked,
            "reason": str(turn.stop_reason or "") if blocked else "",
            "rounds": int(turn.turn_index),
            "final_text": final_text,
            "turn_id": str(assistant.get("id") or ""),
            "user_turn_id": str(turn_user.get("id") or ""),
            "tool_calls": [
                {"name": outcome.call.name, "ok": bool(outcome.ok)}
                for outcome in events.outcomes
            ],
            "elapsed_ms": elapsed_ms,
        }

    async def run_turn(
        self,
        session_id: str,
        content: str,
        *,
        mode: str = "",
        attachments: Sequence[Mapping[str, Any]] | None = None,
        provider_id: Optional[str] = None,
        model: Optional[str] = None,
        reasoning_effort: Optional[str] = None,
    ) -> dict[str, Any]:
        """落 user turn 并驱动一轮模型；返回本轮真实结果（不伪造 success）。

        路由规则（不建 Run 的 chat 是默认路径）：

        - ``mode`` 显式给 ``collab/audit/goal/batch`` → 旧 ``ControllerLoop``；
        - ``mode='chat'`` → 普通聊天；
        - 未给 mode：会话 ``agent_mode='collab'`` 或存在活跃 Run → 旧路径，
          否则走 chat。这样「chat 里用 koven_init_run 建了 Run」之后，
          后续消息自动回到协作总控，旧 collab 行为保持不动。

        模型路由优先级：本次 ``provider_id``/``model`` > 会话存储（v14）>
        ``config.yaml`` 默认路由；显式覆盖非法在落 user turn 前就返回 400。
        """

        text = str(content or "").strip()
        if not text:
            raise ServiceError("EMPTY_TURN", "消息内容不能为空", 422)
        session = self.db.get_session(session_id)
        if session is None:
            raise ServiceError("SESSION_NOT_FOUND", f"会话 {session_id} 不存在", 404)

        route_provider, route_model = self._route_for_session(
            session, provider_id=provider_id, model=model
        )

        requested = str(mode or "").strip().lower()
        if requested in _LEGACY_MODES:
            use_controller = True
        elif requested == "chat":
            use_controller = False
        else:
            use_controller = self.agent_mode(session) == "collab" or self.has_active_run(session_id)

        attachment_rows = [dict(item) for item in (attachments or [])]

        effort = str(reasoning_effort or "").strip().lower() or None

        if not use_controller:
            # 先装配网关（缺 Provider 时在落 turn 之前失败，不留半条记录）。
            self.gateway()
            turn_user = self.db.add_chat_turn(
                session_id=session_id,
                role="user",
                content=text,
                attachments=attachment_rows or None,
            )
            self._maybe_auto_title(session, text, turn_user)
            return await self._run_chat_turn(
                session_id,
                session,
                turn_user,
                provider_id=route_provider,
                model=route_model,
                reasoning_effort=effort,
            )

        # ---- 旧协作路径（有 Run / 显式 collab 模式）：完全保持原行为 ----
        loop = self.controller()
        turn_user = self.db.add_chat_turn(
            session_id=session_id,
            role="user",
            content=text,
            attachments=attachment_rows or None,
        )
        self._maybe_auto_title(session, text, turn_user)
        started = time.perf_counter()
        async with self.run_lock(session_id):
            turn_kwargs: dict[str, Any] = {}
            # 只有真实选择与总控默认路由不同时才传 route：旧测试用最小替身
            # （run_turn 没有该参数）不因新增契约而崩。
            if (route_provider, route_model) != (
                str(getattr(loop, "provider_id", "") or ""),
                str(getattr(loop, "model", "") or ""),
            ):
                turn_kwargs["route"] = (route_provider, route_model)
            turn = await loop.run_turn(
                session_id,
                text,
                mode=(str(mode or "") or None),
                **turn_kwargs,
            )
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        run_id = turn.run_id or self._latest_run_id(session_id)

        if turn.blocked and not turn.written:
            self.db.add_chat_turn(
                session_id=session_id,
                role="architect",
                run_id=turn.run_id,
                content=f"[blocked: {turn.reason or 'GATE_BLOCKED'}] 本轮未落结论。",
            )
        return {
            "ok": not turn.blocked,
            "session_id": session_id,
            "run_id": run_id,
            "mode": turn.mode,
            "blocked": bool(turn.blocked),
            "reason": turn.reason,
            "rounds": int(turn.rounds),
            "final_text": turn.final_text,
            "turn_id": turn.turn_id,
            "user_turn_id": str(turn_user.get("id") or ""),
            "tool_calls": [
                {"name": call.get("name"), "ok": bool(call.get("ok", True))}
                for call in (turn.tool_calls or [])
            ],
            "elapsed_ms": elapsed_ms,
        }

    def _latest_run_id(self, session_id: str) -> str:
        """本轮工具调用新建了 Run 时，``ControllerTurn.run_id`` 仍是轮前值 → 兜底取最新。"""

        try:
            runs = self.db.list_runs(session_id, limit=1)
        except Exception:  # noqa: BLE001 - 读模型失败不影响本轮结果
            return ""
        return str((runs[0] or {}).get("id") or "") if runs else ""

    def advance(self, session_id: str, run_id: str) -> dict[str, Any]:
        """机械推进（不调模型）：启动 verifier / 收口 review 卡 / 完成 Run。"""

        orchestrator = self.orchestrator()
        result = orchestrator.advance({"run_id": run_id})
        run = result.get("run") or {}
        cards = self.db.list_cards(session_id, run_id=run_id, limit=1000)
        return {
            "ok": True,
            "run_id": run_id,
            "phase": str(run.get("phase") or ""),
            "launched_verifiers": len(result.get("launched_verifiers") or []),
            "completed_now": list(result.get("completed_now") or []),
            "cards": [
                {"id": card["id"], "role": card["role"], "status": card["status"], "title": card["title"]}
                for card in cards
            ],
        }

    async def aclose(self) -> None:
        if self._runtime is not None:
            await self._runtime.shutdown()
        gateway = self._gateway
        if gateway is not None and hasattr(gateway, "aclose"):
            await gateway.aclose()
        try:
            self.db.close()
        except Exception:  # noqa: BLE001 - 关闭失败不影响退出码
            pass
        SwarmService._instance = None
