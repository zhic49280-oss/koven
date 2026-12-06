"""Harness 主循环（规格 §4.2）。

本模块只做**编排**，所有外部能力都靠注入：

- ``brain``：异步流式模型接口，``stream(messages, tools)`` 产出 text / reasoning /
  tool_call / usage 块；
- ``executor``：:class:`~koven.harness.executor.ToolExecutor`，负责工具权限、
  并行、超时、截断与事件；
- ``guardrails``：:class:`~koven.harness.guardrails.Guardrails`，负责调用前拦截
  与回合后收口；
- ``events``：:class:`~koven.harness.types.EventSink`，默认 :class:`NullEvents`；
- ``memory``：可选记忆块（字符串 / Mapping / 带 ``facts``、``profile`` 的对象），
  只用于拼接 system prompt，不在这里读写文件。

循环不导入 ``runtime.controller_loop`` / ``runtime.worker_loop``，也不依赖具体
provider，因此 controller / worker 后续可以直接适配到 :func:`run_turn`。

事件名与 :data:`koven.harness.types.EVENT_NAMES` 对齐，循环自身发出：

- ``llm.delta``        → ``events.delta(session_id, text)``
- ``llm.reasoning``    → ``events.reasoning(session_id, text)``
- ``turn.end``         → ``events.turn_end(session_id, turn)``
- ``run.blocked``      → ``events.run_blocked(session_id, code, reason)``
- ``tool.start`` / ``tool.result`` 由执行器发出，循环只负责把同一个 sink 传下去。
"""

from __future__ import annotations

import asyncio
import inspect
import json
import uuid
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from koven.harness import tools as tool_registry
from koven.harness.types import (
    NullEvents,
    RunPolicy,
    SinkMethod,
    STOP_REASONS,
    EventSink,
    ToolCall,
    Turn,
)

__all__ = [
    "AgentTurn",
    "BrainStream",
    "DEFAULT_MEMORY_CHARS",
    "DEFAULT_PROMPT_MAX_CHARS",
    "DEFAULT_SKILL_CHARS",
    "build_system_prompt",
    "run_turn",
]

#: system prompt 默认总预算（字符）。角色信息 + 指令 + 技能 + 记忆都在这里面。
DEFAULT_PROMPT_MAX_CHARS = 12_000

#: 记忆注入默认预算，与规格 §4.5 的 ``memory_char_limit`` 默认值一致。
DEFAULT_MEMORY_CHARS = 8_000

#: 角色技能总预算；技能正文很长，按需截断而不是整篇灌入。
DEFAULT_SKILL_CHARS = 4_000

_TRUNCATION_NOTE = "\n\n[...truncated to fit prompt budget...]"


class BrainStream(Protocol):
    """注入的模型流协议。

    ``stream`` 必须是**异步生成器方法**（``async def`` + ``yield``），而不是返回
    awaitable 的普通函数；循环用 ``async for`` 消费，逐块转发 delta 事件。
    """

    def stream(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> AsyncIterator[Any]: ...


@dataclass(slots=True)
class AgentTurn:
    """一次 :func:`run_turn` 的最终结果（可直接 JSON 化给前端/调用方）。

    ``text`` 保持「最后一轮文本」语义（兼容只读 ``text`` 的旧调用方）；
    ``text_parts`` 按轮次顺序记录每轮的非空文本，``joined_text`` 给出完整拼接
    答复，写回 ``chat_turns`` / 前端展示时应优先使用它，避免多轮工具往返时
    丢掉前面轮次的中间结论。

    ``segments`` 记录**真实发生顺序**的片段：连续正文合并为
    ``{"kind": "text", "text": ...}``，每次工具调用为
    ``{"kind": "tool", "name": ..., "call_id": ...}``。它解决旧
    ``content + tool_calls_json`` 只能「一轮一组工具」、无法还原
    「先说一段 → 调工具 → 再接着说」的问题。
    """

    turn_index: int
    text: str = ""
    reasoning: str = ""
    calls: list[ToolCall] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)
    stop_reason: str = "stop"
    #: 每轮的非空文本（按轮次顺序）；纯空白轮次不入列，拼接时不会产生空行。
    text_parts: list[str] = field(default_factory=list)
    #: 有序片段（正文 / 工具调用按模型实际输出顺序交错）。
    segments: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        if int(self.turn_index) < 1:
            raise ValueError("AgentTurn.turn_index 必须 >= 1")
        self.turn_index = int(self.turn_index)
        self.text = str(self.text or "")
        self.reasoning = str(self.reasoning or "")
        # 只保留非空（含空白判断）的轮次文本并去掉首尾空白，保证 joined_text
        # 不出现空行，同时保留轮次内部的换行/缩进。
        cleaned: list[str] = []
        for part in list(self.text_parts or []):
            value = str(part or "").strip()
            if value:
                cleaned.append(value)
        self.text_parts = cleaned
        if not self.text_parts and self.text.strip():
            # 兼容只传 text 的旧调用：等价于「唯一一轮的文本」。
            self.text_parts = [self.text.strip()]
        if not self.text and self.text_parts:
            # 只给 text_parts 时，text 取最后一轮，保持「最后一轮」语义。
            self.text = self.text_parts[-1]
        self.calls = list(self.calls or [])
        self.usage = {str(k): int(v) for k, v in dict(self.usage or {}).items()}
        self.segments = _normalize_segments(self.segments)
        if not self.segments and self.text_parts:
            # 兼容只给 text_parts 的旧调用：等价于纯文本片段。
            self.segments = [
                {"kind": "text", "text": part} for part in self.text_parts
            ]
        self.stop_reason = str(self.stop_reason or "stop")
        if self.stop_reason not in STOP_REASONS:
            raise ValueError(
                f"AgentTurn.stop_reason 非法：{self.stop_reason!r}"
                f"（允许：{sorted(STOP_REASONS)}）"
            )

    @property
    def has_tool_calls(self) -> bool:
        return bool(self.calls)

    @property
    def joined_text(self) -> str:
        """按轮次顺序拼接的完整答复（空轮已剔除，段间用空行分隔）。

        调用方写回 ``chat_turns`` 时应使用本属性；``text`` 仍只代表最后一轮，
        用于兼容旧调用方与「最后一轮即最终答复」的单轮场景。
        """

        if self.text_parts:
            return "\n\n".join(self.text_parts)
        return self.text


# ----------------------------------------------------------------------
# system prompt
# ----------------------------------------------------------------------
def _clip(text: str, limit: int, note: str = _TRUNCATION_NOTE) -> str:
    """把 *text* 截到 *limit* 字符以内；保留截断标记。"""

    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text
    if limit <= len(note):
        return text[:limit]
    return text[: limit - len(note)].rstrip() + note


def _role_spec(role: str) -> Any:
    """取内置角色档案；``main`` 等非团队角色返回 ``None``。"""

    try:
        from koven.roles.registry import BUILT_IN_ROLES
    except ImportError:  # pragma: no cover - 独立拆包使用时降级为无角色档案
        return None
    return BUILT_IN_ROLES.get(str(role or "").strip().lower())


def _role_header(policy: RunPolicy) -> str:
    spec = _role_spec(policy.role)
    if spec is None:
        return f"你是 Koven 的「{policy.role}」角色。"
    lines = [f"你是 Koven 的「{policy.role}」角色（{spec.title}）。"]
    if spec.description:
        lines.append(str(spec.description))
    if spec.boundaries:
        lines.append(f"角色边界：{spec.boundaries}")
    return "\n".join(line for line in lines if line).strip()


def _run_constraints(policy: RunPolicy) -> str:
    lines = [
        "## 运行约束",
        f"- 角色：{policy.role}",
        f"- 模式：{policy.mode}",
        f"- 最大轮次：{policy.max_turns}",
        f"- 写权限：{'允许' if policy.allow_writes else '禁止'}",
    ]
    if policy.mode == "audit":
        lines.append("- 审计模式为只读：不要调用写/删/执行类工具。")
    if policy.ownership:
        lines.append(f"- 可写范围（ownership）：{', '.join(policy.ownership)}")
    if policy.tools:
        lines.append(f"- 本次工具白名单：{', '.join(sorted(policy.tools))}")
    return "\n".join(lines)


def _skill_sections(policy: RunPolicy) -> list[tuple[str, str]]:
    """按角色路由私有技能，返回 ``(相对路径, 正文)``；失败时静默跳过。"""

    try:
        from koven.core.skill_loader import ROLE_SKILLS_DIR, select_skill_files
    except ImportError:  # pragma: no cover - 技能目录缺失时不影响主循环
        return []

    try:
        files = select_skill_files(policy.role, stage="develop", ui_mode="cli")
    except (ValueError, TypeError):
        return []

    sections: list[tuple[str, str]] = []
    for rel in files:
        try:
            text = (Path(ROLE_SKILLS_DIR) / rel).read_text(
                encoding="utf-8", errors="replace"
            ).strip()
        except OSError:
            continue
        if text:
            sections.append((str(rel), text))
    return sections


def _stringify_memory(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, Mapping):
        return "\n".join(f"- {key}: {val}" for key, val in value.items()).strip()
    if isinstance(value, (list, tuple, set)):
        return "\n".join(f"- {item}" for item in value if str(item).strip()).strip()
    return str(value).strip()


def _memory_parts(memory: Any) -> tuple[str, str, str]:
    """归一化记忆块，返回 ``(facts, profile, free_text)``。

    支持三种形态：纯字符串、``{"facts":..., "profile":...}`` 映射，以及带同名
    属性的对象（后续 ``harness/memory.py`` 的 ``MemoryBlock`` 可直接传入）。
    """

    if memory is None:
        return "", "", ""
    if isinstance(memory, str):
        return "", "", memory.strip()

    renderer = None
    for attr in ("as_prompt", "render"):
        candidate = getattr(memory, attr, None)
        if callable(candidate):
            renderer = candidate
            break
    if renderer is not None:
        try:
            rendered = renderer()
        except TypeError:  # pragma: no cover - 兼容需要参数的实现
            rendered = None
        if isinstance(rendered, str) and rendered.strip():
            return "", "", rendered.strip()

    def pick(*names: str) -> Any:
        for name in names:
            if isinstance(memory, Mapping) and name in memory:
                return memory[name]
            value = getattr(memory, name, None)
            if value is not None:
                return value
        return None

    facts = _stringify_memory(pick("facts", "facts_text"))
    profile = _stringify_memory(pick("profile", "user_profile", "profile_text"))
    free_text = _stringify_memory(pick("text", "content", "prompt"))
    return facts, profile, free_text


def _memory_block(memory: Any) -> str:
    facts, profile, free_text = _memory_parts(memory)
    if not facts and not profile and not free_text:
        return ""
    if facts or profile:
        blocks: list[str] = []
        if facts:
            blocks.append(
                "## 长期记忆（来自 MEMORY.md，仅当相关时使用）\n" + facts
            )
        if profile:
            blocks.append("## 用户画像（来自 USER.md）\n" + profile)
        return "\n\n".join(blocks)
    return "## 长期记忆（来自 MEMORY.md，仅当相关时使用）\n" + free_text


def build_system_prompt(
    policy: RunPolicy,
    memory: Any = None,
    *,
    max_chars: int = DEFAULT_PROMPT_MAX_CHARS,
    memory_char_limit: int = DEFAULT_MEMORY_CHARS,
    skill_char_limit: int = DEFAULT_SKILL_CHARS,
) -> str:
    """拼装 system prompt：角色 → 运行约束 → 角色指令 → 技能 → 记忆。

    先按优先级分配各段预算（记忆最多占总预算 1/3，避免被技能正文挤掉），
    再按剩余空间逐段截断；任何超预算的段落都会带截断标记，保证返回值总长度
    不超过 ``max_chars``（``max_chars <= 0`` 返回空串）。
    """

    if not isinstance(policy, RunPolicy):
        raise TypeError("build_system_prompt 的 policy 必须是 RunPolicy")
    total = max(0, int(max_chars))
    if total <= 0:
        return ""

    sections: list[str] = []
    used = 0

    def add(block: str, limit: int) -> None:
        nonlocal used
        text = str(block or "").strip()
        if not text:
            return
        room = total - used
        if room <= 0:
            return
        # 预留段间空行（"\n\n"）的位置，保证最终长度绝不超预算。
        allowed = min(max(0, int(limit)), max(0, room - 2))
        if allowed <= 0:
            return
        clipped = _clip(text, allowed)
        if not clipped:
            return
        sections.append(clipped)
        used += len(clipped) + 2

    memory_block = _memory_block(memory)
    memory_cap = max(0, int(memory_char_limit))
    # 记忆在 prompt 尾部，先为它留一块（最多总预算的 1/3），避免技能正文
    # 把记忆整段挤掉；真正拼接时仍按剩余空间二次截断。
    memory_reserve = min(len(memory_block), memory_cap, max(0, total // 3))

    add(_role_header(policy), total)
    add(_run_constraints(policy), total)
    if policy.system_prompt.strip():
        prompt_cap = max(1, min(total, max(1_000, total // 3)))
        add("## 角色指令\n" + policy.system_prompt.strip(), prompt_cap)

    skills = _skill_sections(policy)
    if skills:
        remaining = max(0, total - used)
        skill_total = min(
            max(0, int(skill_char_limit)), max(0, remaining - memory_reserve - 2)
        )
        remaining_skills = skill_total
        parts: list[str] = []
        for rel, body in skills:
            if remaining_skills <= 0:
                break
            per_skill = max(1, remaining_skills // max(1, len(skills) - len(parts)))
            clipped = _clip(body, per_skill)
            if clipped:
                parts.append(f"### {rel}\n{clipped}")
                remaining_skills -= len(clipped)
        if parts:
            add("## 角色技能（按需查阅）\n\n" + "\n\n".join(parts), skill_total)

    add(memory_block, memory_cap)
    return "\n\n".join(sections).strip()


# ----------------------------------------------------------------------
# 工具声明
# ----------------------------------------------------------------------
def _tool_schemas(policy: RunPolicy, executor: Any = None) -> list[dict[str, Any]]:
    """按角色/模式/白名单选工具并转成 OpenAI ``tools`` 数组（含动态 MCP 工具）。"""

    try:
        specs = tool_registry.select_tools(
            policy.role,
            policy.mode,
            allowed=policy.tools or None,
        )
    except ValueError:
        return []
    schemas: list[dict[str, Any]] = []
    seen: set[str] = set()
    for spec in specs:
        try:
            schemas.append(tool_registry.to_openai_schema(spec.name))
            seen.add(spec.name)
        except KeyError:  # pragma: no cover - select_tools 的结果必然在注册表里
            continue
    extra_fn = getattr(executor, "extra_tool_schemas", None)
    if callable(extra_fn):
        for item in extra_fn(policy) or ():
            fname = str(((item.get("function") or {}).get("name")) or "")
            if fname and fname not in seen:
                schemas.append(item)
                seen.add(fname)
    return schemas


def _with_system(system: str, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """返回带 system 的**视图**，不修改调用方的 ``messages``。

    已有 system 消息时合并到首条（角色提示在前），避免部分 provider 拒绝多条
    system 消息；循环追加的 assistant/tool 消息仍然写回原 ``messages``。
    """

    context: list[dict[str, Any]] = list(messages)
    if not system:
        return context
    if context and isinstance(context[0], Mapping) and context[0].get("role") == "system":
        merged = dict(context[0])
        existing = str(merged.get("content") or "").strip()
        merged["content"] = f"{system}\n\n{existing}" if existing else system
        context[0] = merged
        return context
    return [{"role": "system", "content": system}, *context]


# ----------------------------------------------------------------------
# 流块解析
# ----------------------------------------------------------------------
def _field(obj: Any, *names: str) -> Any:
    for name in names:
        if isinstance(obj, Mapping):
            if name in obj:
                return obj[name]
        else:
            value = getattr(obj, name, None)
            if value is not None:
                return value
    return None


def _chunk_kind(chunk: Any) -> str:
    if isinstance(chunk, str):
        return "text"
    kind = _field(chunk, "kind", "type")
    if kind is not None:
        return str(kind).strip().lower()
    if isinstance(chunk, ToolCall):
        return "tool_call"
    if _field(chunk, "usage") is not None:
        return "usage"
    if _field(chunk, "tool_call", "tool_calls", "function_call") is not None:
        return "tool_call"
    if _field(chunk, "reasoning") is not None:
        return "reasoning"
    if _field(chunk, "text", "delta", "content") is not None:
        return "text"
    return ""


def _chunk_text(chunk: Any, *names: str) -> str:
    if isinstance(chunk, str):
        return chunk
    value = _field(chunk, *names)
    return value if isinstance(value, str) else ""


def _as_mapping(value: Any) -> dict[str, Any]:
    """把 usage 等小块统一成 dict（Pydantic 模型 / dataclass / 普通对象都兼容）。"""

    if isinstance(value, Mapping):
        return dict(value)
    for attr in ("model_dump", "to_dict", "as_dict", "dict"):
        method = getattr(value, attr, None)
        if callable(method):
            try:
                dumped = method()
            except (TypeError, ValueError):  # pragma: no cover - 防御性
                continue
            if isinstance(dumped, Mapping):
                return dict(dumped)
    data = getattr(value, "__dict__", None)
    return dict(data) if isinstance(data, Mapping) else {}


def _next_index(pending: dict[int, "_PendingCall"], start: int) -> int:
    index = max(0, int(start))
    while index in pending:
        index += 1
    return index


def _tool_payload(chunk: Any) -> Any:
    for key in ("tool_call", "tool_calls", "call", "function_call", "data", "tool"):
        value = _field(chunk, key)
        if value is not None:
            return value
    return chunk


def _index_of(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


@dataclass(slots=True)
class _PendingCall:
    id: str = ""
    name: str = ""
    args_obj: dict[str, Any] | None = None
    fragments: list[str] = field(default_factory=list)


def _ingest_tool_item(
    item: Any,
    *,
    pending: dict[int, _PendingCall],
    fallback_index: int,
) -> None:
    """把一个 tool_call 块（完整调用或增量片段）合并进 *pending*。"""

    if isinstance(item, ToolCall):
        index = _next_index(pending, fallback_index)
        pending[index] = _PendingCall(id=item.id, name=item.name, args_obj=dict(item.args))
        return

    function = _field(item, "function")
    raw_index = _field(item, "index", "tool_index", "tool_call_index")
    if raw_index is None:
        raw_index = _field(function, "index")
    index = _index_of(raw_index)
    call_id = str(_field(item, "id", "tool_call_id", "call_id") or "").strip()
    if index is None:
        # 没有 index 时优先按 id 归并，否则每次都是新调用（一次性完整块的常见形态）。
        if call_id and not any(slot.id == call_id for slot in pending.values()):
            index = _next_index(pending, fallback_index)
        elif call_id:
            index = next(
                key for key, slot in pending.items() if slot.id == call_id
            )
        else:
            index = _next_index(pending, fallback_index)

    slot = pending.setdefault(index, _PendingCall())
    if call_id:
        slot.id = call_id

    name = ""
    for candidate in (
        _field(item, "name"),
        _field(item, "tool_name"),
        _field(item, "tool_call_name"),
        _field(function, "name") if function is not None else None,
    ):
        if isinstance(candidate, str) and candidate.strip():
            name = candidate.strip()
            break
    if name:
        slot.name = name

    raw_args: Any = None
    candidates = [
        _field(item, "args"),
        _field(item, "arguments"),
        _field(item, "input"),
        _field(item, "arguments_delta"),
    ]
    if function is not None:
        candidates.extend([_field(function, "arguments"), _field(function, "args")])
    for candidate in candidates:
        if isinstance(candidate, Mapping):
            raw_args = candidate
            break
        if isinstance(candidate, str) and candidate:
            raw_args = candidate
            break
    if isinstance(raw_args, Mapping):
        slot.args_obj = dict(raw_args)
        slot.fragments.clear()
    elif isinstance(raw_args, str):
        slot.fragments.append(raw_args)


def _normalize_segments(raw: Any) -> list[dict[str, Any]]:
    """清洗有序片段：只保留非空正文与带名称的工具调用。

    内部占位片段（``_index`` 尚未回填）在异常收口时会被丢弃；对外只暴露
    ``kind`` + ``text`` / ``name`` + ``call_id`` 四个稳定字段。
    """

    cleaned: list[dict[str, Any]] = []
    for item in list(raw or []):
        if not isinstance(item, Mapping):
            continue
        kind = str(item.get("kind") or "").strip().lower()
        if kind == "text":
            value = str(item.get("text") or "").strip()
            if value:
                cleaned.append({"kind": "text", "text": value})
            continue
        if kind == "tool":
            name = str(item.get("name") or "").strip()
            if not name:
                continue
            segment: dict[str, Any] = {"kind": "tool", "name": name}
            call_id = str(item.get("call_id") or "").strip()
            if call_id:
                segment["call_id"] = call_id
            cleaned.append(segment)
    return cleaned


def _append_text_segment(segments: list[dict[str, Any]], text: str) -> None:
    """把正文块并入片段流；与上一段同为正文时合并，避免逐 token 碎片化。"""

    if not text:
        return
    if segments and segments[-1].get("kind") == "text":
        segments[-1]["text"] = str(segments[-1].get("text") or "") + text
    else:
        segments.append({"kind": "text", "text": text})


async def _consume_chunk(
    chunk: Any,
    *,
    turn: Turn,
    pending: dict[int, _PendingCall],
    events: EventSink,
    session_id: str,
    segments: list[dict[str, Any]] | None = None,
    tool_slots: list[dict[str, Any]] | None = None,
) -> None:
    """消费一个模型块。

    ``segments`` / ``tool_slots`` 只用于记录**真实输出顺序**：正文块与工具调用
    增量按到达顺序落片段；工具名/``call_id`` 要等本轮结束才能确定，所以每个
    新出现的工具调用槽位先放一个占位字典，由 :func:`run_turn` 在收口时回填。
    不传这两个参数时行为与旧版完全一致。
    """

    kind = _chunk_kind(chunk)

    if kind in {"text", "llm.delta", "content", "delta"}:
        text = _chunk_text(chunk, "text", "delta", "content")
        if text:
            turn.text += text
            if segments is not None:
                _append_text_segment(segments, text)
            await _emit(events, "delta", session_id, text)
        return

    if kind in {"reasoning", "llm.reasoning", "reasoning_delta"}:
        text = _chunk_text(
            chunk, "reasoning", "reasoning_content", "text", "delta", "content"
        )
        if text:
            turn.reasoning += text
            await _emit(events, "reasoning", session_id, text)
        return

    if kind in {"usage", "llm.usage"}:
        payload = _field(chunk, "usage")
        if payload is None:
            payload = chunk
        for key, value in _as_mapping(payload).items():
            try:
                turn.usage[str(key)] = int(value)
            except (TypeError, ValueError):
                continue
        return

    if kind in {"tool_call", "tool_call_delta", "tool_calls", "function_call"}:
        payload = _tool_payload(chunk)
        items = payload if isinstance(payload, (list, tuple)) else [payload]
        # 一次性给出多个无 index 的完整调用时，从进入本块前的长度开始编号，
        # 避免每插入一个就把后一个的 fallback 序号推高。
        base_index = len(pending)
        before = set(pending)
        for offset, item in enumerate(items):
            _ingest_tool_item(
                item, pending=pending, fallback_index=base_index + offset
            )
        if segments is not None:
            # 新出现的调用槽位在此刻占位，保留「工具调用出现在第几段正文之后」；
            # 名称与 call_id 等本轮结束 _finalize_calls 后再回填。
            for index in sorted(set(pending) - before):
                placeholder: dict[str, Any] = {"kind": "tool", "_index": index}
                segments.append(placeholder)
                if tool_slots is not None:
                    tool_slots.append(placeholder)
        return

    # 未知块不打断循环：有正文就当文本转发，什么都没有就忽略。
    text = _chunk_text(chunk, "text", "delta", "content")
    if text:
        turn.text += text
        if segments is not None:
            _append_text_segment(segments, text)
        await _emit(events, "delta", session_id, text)


def _finalize_calls(pending: dict[int, _PendingCall], turn_index: int) -> list[ToolCall]:
    calls: list[ToolCall] = []
    for position, key in enumerate(sorted(pending)):
        slot = pending[key]
        name = str(slot.name or "").strip()
        if not name:
            raise ValueError(f"第 {turn_index} 轮的工具调用缺少 name（index={key}）")
        args: dict[str, Any] = dict(slot.args_obj or {})
        raw = "".join(slot.fragments).strip()
        if raw:
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise ValueError(
                    f"第 {turn_index} 轮工具 {name} 的参数不是合法 JSON：{exc}"
                ) from exc
            if not isinstance(parsed, Mapping):
                raise ValueError(
                    f"第 {turn_index} 轮工具 {name} 的参数必须是 JSON 对象"
                )
            args = {**args, **dict(parsed)}
        call_id = str(slot.id or "").strip() or f"call_{turn_index}_{position}"
        calls.append(ToolCall(id=call_id, name=name, args=args))
    return calls


# ----------------------------------------------------------------------
# 事件 / 成本
# ----------------------------------------------------------------------
async def _emit(sink: EventSink | None, method: SinkMethod, *args: Any) -> None:
    """事件出口异常不能打断回合（与执行器同语义）。

    ``method`` 只接受 :class:`EventSink` 上真实存在的方法名；与外部事件名的
    对应关系见 :data:`koven.harness.types.SINK_METHOD_EVENT_NAMES`。
    """

    if sink is None:
        return
    target = getattr(sink, method, None)
    if not callable(target):
        return
    try:
        value = target(*args)
        if inspect.isawaitable(value):
            await value
    except Exception:  # noqa: BLE001 - 前端断开/序列化失败一律静默降级
        return


async def _brain_cost(brain: Any) -> float:
    """读取网关累计成本（可选能力）；读不到按 0 处理。"""

    for attr in ("cost_so_far", "total_cost_usd", "cost_usd"):
        value = getattr(brain, attr, None)
        if value is None:
            continue
        try:
            if callable(value):
                value = value()
                if inspect.isawaitable(value):
                    value = await value
            return max(0.0, float(value))
        except (TypeError, ValueError):
            continue
        except Exception:  # noqa: BLE001 - 成本读取失败不影响回合
            continue
    return 0.0


def _stop_code(guardrails: Any, stop_reason: str) -> str:
    code = str(getattr(guardrails, "stop_code", "") or "")
    if code:
        return code
    return "MAX_TURNS" if stop_reason == "max_turns" else "GUARDRAIL_STOP"


def _stop_text(guardrails: Any, stop_reason: str, policy: RunPolicy) -> str:
    if stop_reason == "max_turns":
        return f"已达轮次上限 {policy.max_turns}，停止继续调用工具。"
    spent = getattr(guardrails, "total_cost_usd", 0.0)
    try:
        spent_text = f"（累计 ${float(spent):.4f}）"
    except (TypeError, ValueError):  # pragma: no cover - 防御性
        spent_text = ""
    return f"守卫触发：{stop_reason}{spent_text}"


def _agent_turn(
    index: int,
    turn: Turn,
    parts: list[str] | None = None,
    segments: list[dict[str, Any]] | None = None,
) -> AgentTurn:
    """把内部 ``Turn`` 转成对外 ``AgentTurn``，并把本轮文本并入累计列表。

    ``parts`` 是**此前各轮**的非空文本，本轮正文非空时**原地追加**到该列表
    （同一回合的多个返回路径复用同一个列表）。最后一轮只有工具调用、没有正文
    时，``text`` 回退为全部轮次的拼接，避免前端只看到空答复而丢掉前面轮次的
    中间结论。``segments`` 是跨轮累计的有序片段，原样交给 :class:`AgentTurn`
    清洗（未回填的工具占位会在异常路径被丢弃）。
    """

    collected = parts if parts is not None else []
    current = turn.text if turn.text.strip() else ""
    if current:
        collected.append(turn.text)
    text = current
    # 拼接时同样剔除空白轮次与首尾空白，避免 text 里出现空行。
    joined = "\n\n".join(
        str(part).strip() for part in collected if str(part).strip()
    )
    if not current and turn.calls and joined:
        text = joined
    return AgentTurn(
        turn_index=index,
        text=text,
        text_parts=collected,
        # 复制一份，避免 AgentTurn 清洗后反向改动循环内的占位结构。
        segments=[dict(item) for item in (segments or [])],
        reasoning=turn.reasoning,
        calls=list(turn.calls),
        usage=dict(turn.usage),
        stop_reason=turn.stop_reason or "stop",
    )


# ----------------------------------------------------------------------
# 主循环
# ----------------------------------------------------------------------
async def run_turn(
    *,
    session_id: str,
    messages: list[dict[str, Any]],
    policy: RunPolicy,
    brain: BrainStream,
    executor: Any,
    guardrails: Any,
    events: EventSink | None = None,
    memory: Any = None,
    streaming: bool = True,
) -> AgentTurn:
    """跑一次多轮 Agent 回合，返回最终 :class:`AgentTurn`。

    参数
    ----
    session_id:
        会话 ID，用于事件与工具上下文。
    messages:
        **可变**的消息列表；循环会把 assistant ``tool_calls`` 消息与 ``role=tool``
        结果原地追加进去。system prompt 只在开关内组成视图，不写回列表。
    policy:
        本次 Run 的工具白名单、轮次/成本预算、角色与模式。
    brain:
        注入的异步模型流；``stream(messages, tools)`` 产出 text / reasoning /
        tool_call / usage 块。
    executor:
        工具执行器；只要求 ``async run_all(session_id, calls, policy, events, guard)``。
    guardrails:
        循环守卫；必须有 ``reset/after_turn/should_stop``，执行器还会调用 ``pre_call``。
    events:
        事件出口，默认 :class:`NullEvents`。
    memory:
        可选记忆块，只用于 :func:`build_system_prompt`。
    streaming:
        ``config.streaming.enabled`` 的生效值。``False`` 时仍用 ``brain.stream``
        拉取完整结果，但**不向 sink 发逐块 delta/reasoning**：每轮模型输出收齐后
        只发一条完整 ``delta``，``turn.end`` / 工具事件保持原样（否则 UI 会卡死）。

    收口语义
    --------
    - 模型不再给 tool_call → ``stop``；
    - 守卫在 ``after_turn`` 后要求停机 → ``max_turns`` / ``guardrail``；
    - 模型流或工具参数异常 → ``error``（发 ``run.blocked``，不向上抛）；
    - 循环自然耗尽 → ``max_turns``（守卫未同步 policy 时的兜底）。

    返回值语义
    ----------
    ``AgentTurn.text`` 仍是**最后一轮**的文本（兼容旧调用方）；多轮往返的完整
    答复在 ``AgentTurn.text_parts``（每轮非空文本）与 ``AgentTurn.joined_text``
    （按轮次拼接）里，写回 ``chat_turns`` / 前端展示应使用后者。若最后一轮只有
    工具调用没有正文，``text`` 会自动回退为全部轮次的拼接文本。
    """

    if not str(session_id or "").strip():
        raise ValueError("run_turn 的 session_id 不能为空")
    if not isinstance(messages, list):
        raise TypeError("run_turn 的 messages 必须是 list[dict]")
    if not isinstance(policy, RunPolicy):
        raise TypeError("run_turn 的 policy 必须是 RunPolicy")

    sink: EventSink = events if events is not None else NullEvents()
    # streaming.enabled=False：模型照常流式拉取，但逐块 delta/reasoning 不外发。
    # 工具事件仍走 executor 的 sink；每轮收齐后补发一条完整 delta。
    chunk_sink: EventSink = sink if streaming else NullEvents()
    guardrails.reset()
    system = build_system_prompt(policy, memory)
    schemas = _tool_schemas(policy, executor)
    # 跨轮累计的非空文本：最终 AgentTurn.text_parts / joined_text 的唯一来源。
    parts: list[str] = []
    # 跨轮累计的有序片段：正文与工具调用按模型实际输出顺序交错。
    segments: list[dict[str, Any]] = []

    for index in range(1, policy.max_turns + 1):
        turn = Turn(turn_id=f"{session_id}:{index}:{uuid.uuid4().hex[:12]}")
        pending: dict[int, _PendingCall] = {}
        # 本轮工具占位片段：收口时按 _finalize_calls 的顺序回填 name/call_id。
        tool_slots: list[dict[str, Any]] = []
        context = _with_system(system, messages)

        try:
            async for chunk in brain.stream(context, schemas):
                await _consume_chunk(
                    chunk,
                    turn=turn,
                    pending=pending,
                    events=chunk_sink,
                    session_id=session_id,
                    segments=segments,
                    tool_slots=tool_slots,
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - 模型错误收口为 error，不拖垮宿主
            turn.stop_reason = "error"
            await _emit(sink, "turn_end", session_id, turn)
            await _emit(
                sink,
                "run_blocked",
                session_id,
                "BRAIN_ERROR",
                f"模型流异常：{type(exc).__name__}: {exc}",
            )
            return _agent_turn(index, turn, parts, segments)

        # 非流式：本轮输出已收齐，只发一条完整文本（UI 拿到的仍是全文）。
        if not streaming and turn.text:
            await _emit(sink, "delta", session_id, turn.text)

        try:
            turn.calls = _finalize_calls(pending, index)
        except ValueError as exc:
            turn.stop_reason = "error"
            await _emit(sink, "turn_end", session_id, turn)
            await _emit(sink, "run_blocked", session_id, "INVALID_TOOL_CALL", str(exc))
            return _agent_turn(index, turn, parts, segments)

        # 回填占位片段的工具名与 call_id；顺序与 calls 一致（均按 index 排序）。
        for slot, call in zip(tool_slots, turn.calls):
            slot["name"] = call.name
            slot["call_id"] = call.id
            slot.pop("_index", None)

        # 没有工具调用：模型已经给出最终答复。
        if not turn.calls:
            turn.stop_reason = "stop"
            await _emit(sink, "turn_end", session_id, turn)
            return _agent_turn(index, turn, parts, segments)

        turn.stop_reason = "tool_calls"

        # 先回填 assistant 的 tool_calls，再执行并追加 role=tool 结果。
        messages.append(
            {
                "role": "assistant",
                "content": turn.text,
                "tool_calls": [call.as_openai() for call in turn.calls],
            }
        )

        try:
            tool_messages = await executor.run_all(
                session_id, turn.calls, policy, sink, guardrails
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - 执行器约定不抛，这里只做兜底
            turn.stop_reason = "error"
            await _emit(sink, "turn_end", session_id, turn)
            await _emit(
                sink,
                "run_blocked",
                session_id,
                "TOOL_EXECUTION_FAILED",
                f"工具执行器异常：{type(exc).__name__}: {exc}",
            )
            return _agent_turn(index, turn, parts, segments)

        messages.extend(tool_messages)
        guardrails.after_turn(turn, total_cost_usd=await _brain_cost(brain))
        stop = guardrails.should_stop()
        if stop is not None:
            turn.stop_reason = stop
            await _emit(sink, "turn_end", session_id, turn)
            await _emit(
                sink,
                "run_blocked",
                session_id,
                _stop_code(guardrails, stop),
                _stop_text(guardrails, stop, policy),
            )
            return _agent_turn(index, turn, parts, segments)

        if index >= policy.max_turns:
            # 守卫可能没同步 policy.max_turns；到这里同样按轮次上限收口。
            turn.stop_reason = "max_turns"
            await _emit(sink, "turn_end", session_id, turn)
            await _emit(
                sink,
                "run_blocked",
                session_id,
                "MAX_TURNS",
                _stop_text(guardrails, "max_turns", policy),
            )
            return _agent_turn(index, turn, parts, segments)

        # 本轮没有收口，继续下一轮：先把本轮正文并入跨轮累计，最终返回时由
        # _agent_turn 补齐最后一轮（避免同一轮被重复追加）。空白轮次不入列。
        if turn.text.strip():
            parts.append(turn.text)

        await _emit(sink, "turn_end", session_id, turn)

    # 理论上 range 内必然 return（最后一轮走上面的 max_turns 分支）。
    await _emit(
        sink,
        "run_blocked",
        session_id,
        "MAX_TURNS",
        f"已达轮次上限 {policy.max_turns}，停止继续调用工具。",
    )
    return AgentTurn(
        turn_index=max(1, policy.max_turns),
        text_parts=list(parts),
        segments=[dict(item) for item in segments],
        stop_reason="max_turns",
    )
