"""三协议共用的流式数据结构与工具调用拼接（05 P3-02）。

三家供应商的流式形态完全不同：

- OpenAI ``delta.tool_calls[i].function.arguments`` 是**逐字符 JSON 片段**；
- Anthropic ``content_block_delta`` 的 ``input_json_delta.partial_json`` 同样是片段；
- Gemini ``functionCall.args`` 是**完整对象**（在一个 chunk 里一次性给出）。

统一成 :class:`NormalizedChunk` 后，``AgentRuntime`` 只认 ``kind`` 与增量字段，
不再关心协议差异。:func:`merge_tool_calls` 负责把片段拼成**可 ``json.loads``
的完整参数**，是 P3-03 真正发工具调用的唯一来源——绝不在这里 ``eval`` 或宽松
修补残缺 JSON。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Final, Iterable, Literal, Mapping

__all__ = [
    "CHUNK_DONE",
    "CHUNK_REASONING",
    "CHUNK_TEXT",
    "CHUNK_TOOL_CALL_DELTA",
    "CHUNK_USAGE",
    "CREDENTIAL_KINDS",
    "ChunkKind",
    "NormalizedChunk",
    "ProviderConfig",
    "TokenUsage",
    "ToolCall",
    "merge_tool_calls",
    "normalize_credential_kind",
    "normalize_last_test",
]

ChunkKind = Literal["text", "reasoning", "tool_call_delta", "usage", "done"]

#: 凭据种类（08 §2.1）：API Key / 设备码登录 / 复用 CLI 登录态。
CREDENTIAL_KINDS: Final[tuple[str, ...]] = ("api_key", "oauth_device", "oauth_cli_import")


def normalize_credential_kind(value: object) -> str:
    """把 ``credential_kind`` 归一化；未知/缺失一律按 ``api_key``（旧配置兼容）。"""

    kind = str(value or "").strip().lower()
    return kind if kind in CREDENTIAL_KINDS else "api_key"


def normalize_last_test(value: object) -> dict[str, Any] | None:
    """把 ``last_test`` 归一化成固定形状；缺失/损坏一律 ``None``（不抛错）。

    只认 ``{at: int 秒, latency_ms: int, ok: bool, code: str, model: str}``；
    多余字段丢弃，非 Mapping 或时间/延迟不是数字时视为「没有测试记录」。
    """

    if not isinstance(value, Mapping):
        return None
    try:
        at = int(value.get("at"))  # type: ignore[arg-type]
        latency_ms = int(value.get("latency_ms") or 0)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return {
        "at": at,
        "latency_ms": max(0, latency_ms),
        "ok": bool(value.get("ok")),
        "code": str(value.get("code") or ""),
        "model": str(value.get("model") or ""),
    }


CHUNK_TEXT: Final[ChunkKind] = "text"
CHUNK_REASONING: Final[ChunkKind] = "reasoning"
CHUNK_TOOL_CALL_DELTA: Final[ChunkKind] = "tool_call_delta"
CHUNK_USAGE: Final[ChunkKind] = "usage"
CHUNK_DONE: Final[ChunkKind] = "done"


@dataclass(slots=True)
class TokenUsage:
    """统一 usage：``prompt`` 含缓存命中部分，``cached`` 单独统计（A-010）。"""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    def merged(self, other: "TokenUsage") -> "TokenUsage":
        """两个分片 usage 合并（Anthropic 的 input/output 分在不同事件里）。"""
        return TokenUsage(
            prompt_tokens=self.prompt_tokens or other.prompt_tokens,
            completion_tokens=max(self.completion_tokens, other.completion_tokens),
            cached_tokens=max(self.cached_tokens, other.cached_tokens),
        )

    def as_dict(self) -> dict[str, int]:
        return {
            "prompt_tokens": int(self.prompt_tokens),
            "completion_tokens": int(self.completion_tokens),
            "cached_tokens": int(self.cached_tokens),
        }


@dataclass(slots=True)
class NormalizedChunk:
    """统一的流式增量块。

    ``tool_call_index`` 是**供应商内部块序号**（OpenAI ``tool_calls[].index`` /
    Anthropic ``content_block`` 索引 / Gemini 自增序号），拼接时必须按它分组，
    否则并行工具调用会互相串参数。

    ``meta`` 承载「这次请求到底按什么参数发的」这类可观测信息（目前是
    ``reasoning_effort`` 的生效/忽略决策，只在 ``done`` chunk 上给），
    不参与文本拼接。
    """

    kind: ChunkKind
    text: str = ""
    reasoning: str = ""
    tool_call_index: int | None = None
    tool_call_id: str = ""
    tool_call_name: str = ""
    arguments_delta: str = ""
    usage: TokenUsage | None = None
    finish_reason: str = ""
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ToolCall:
    """拼接完成的工具调用；``arguments`` 是原始 JSON 文本，``parsed`` 是解析结果。"""

    index: int
    id: str = ""
    name: str = ""
    arguments: str = ""
    parsed: Any = field(default=None)

    def as_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "id": self.id,
            "name": self.name,
            "arguments": self.arguments,
            "parsed": self.parsed,
        }


def merge_tool_calls(chunks: Iterable[NormalizedChunk]) -> list[ToolCall]:
    """把 ``tool_call_delta`` 序列拼成完整调用（按 index 保序）。

    - ``arguments`` 严格按到达顺序字符串拼接，不做任何「修复」；
    - 空参数（``arguments == ""``）视为 ``{}``（Anthropic/Gemini 无参工具）；
    - 非法 JSON 抛 :class:`ValueError`，由网关归一化为 ``MALFORMED_STREAM``。
    """
    order: list[int] = []
    buckets: dict[int, dict[str, str]] = {}

    for chunk in chunks:
        if chunk.kind != CHUNK_TOOL_CALL_DELTA or chunk.tool_call_index is None:
            continue
        index = int(chunk.tool_call_index)
        bucket = buckets.get(index)
        if bucket is None:
            bucket = {"id": "", "name": "", "arguments": ""}
            buckets[index] = bucket
            order.append(index)
        if chunk.tool_call_id:
            bucket["id"] = chunk.tool_call_id
        if chunk.tool_call_name:
            bucket["name"] = chunk.tool_call_name
        if chunk.arguments_delta:
            bucket["arguments"] += chunk.arguments_delta

    calls: list[ToolCall] = []
    for index in order:
        bucket = buckets[index]
        raw = bucket["arguments"].strip()
        if raw == "":
            parsed: Any = {}
            raw = "{}"
        else:
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError as exc:  # 不猜、不修补
                raise ValueError(
                    f"tool_call[{index}] 参数不是合法 JSON（{bucket['name'] or '?'}）：{exc.msg}"
                ) from exc
        calls.append(
            ToolCall(
                index=index,
                id=bucket["id"],
                name=bucket["name"],
                arguments=raw,
                parsed=parsed,
            )
        )
    return calls


@dataclass(slots=True)
class ProviderConfig:
    """``providers.json`` 的一条供应商元数据（**不含明文 Key**）。"""

    id: str
    type: str    # openai | anthropic | gemini | openai_compatible | codex_responses | cli_agent | cli_worker
    base_url: str = ""
    default_model: str = ""
    models: list[str] = field(default_factory=list)
    enabled: bool = True
    name: str = ""
    fallback_provider_id: str = ""
    fallback_model: str = ""
    timeout_s: float = 120.0
    #: 自定义单价（USD / 1M tokens），缺省由 core.guards 的兜底单价表估算。
    input_rate: float | None = None
    output_rate: float | None = None
    extra_headers: dict[str, str] = field(default_factory=dict)
    #: 凭据种类（08 §2.1）：``api_key`` / ``oauth_device`` / ``oauth_cli_import``。
    #: 旧 ``providers.json`` 无此字段时按 ``api_key`` 读（向后兼容）。
    credential_kind: str = "api_key"
    #: 保险库引用；留空表示默认 ``cred:provider:<id>``（旧配置同样适用）。
    credential_ref: str = ""
    #: ``type="cli_agent"`` 时指向本机 CLI（hermes/codex/...）；其它类型恒为空。
    cli_id: str = ""
    #: 本机 CLI provider 的模型清单出处（官方文档 URL）；API 供应商为空。
    models_source: str = ""
    #: 是否使用供应商自带的搜索工具。**恒为 False**：CLI 自带搜索不是 Koven 工具，
    #: 搜索一律走 Koven 自己的搜索路由（api/search.py）。
    native_search: bool = False
    #: 上一次真实连接测试的结果：``{at, latency_ms, ok, code, model}``；
    #: 从未测试过 / 老配置无此字段 / 字段损坏时一律 ``None``（向后兼容）。
    last_test: dict[str, Any] | None = None

    @property
    def vault_ref(self) -> str:
        """实际使用的保险库引用（未显式指定时按 id 推导）。"""
        return self.credential_ref or f"cred:provider:{self.id}"

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "ProviderConfig":
        """容错解析：未知字段忽略，缺失字段取默认值；``api_key`` 一律丢弃。"""
        models_raw = raw.get("models") or []
        if isinstance(models_raw, str):
            models_list = [item.strip() for item in models_raw.split(",") if item.strip()]
        else:
            models_list = [str(item) for item in models_raw if str(item).strip()]
        headers_raw = raw.get("extra_headers") or {}
        headers = (
            {str(k): str(v) for k, v in headers_raw.items()}
            if isinstance(headers_raw, Mapping)
            else {}
        )
        return cls(
            id=str(raw.get("id") or "").strip(),
            type=str(raw.get("type") or "openai").strip().lower(),
            base_url=str(raw.get("base_url") or "").strip(),
            default_model=str(raw.get("default_model") or "").strip(),
            models=models_list,
            enabled=bool(raw.get("enabled", True)),
            name=str(raw.get("name") or raw.get("id") or "").strip(),
            fallback_provider_id=str(raw.get("fallback_provider_id") or "").strip(),
            fallback_model=str(raw.get("fallback_model") or "").strip(),
            timeout_s=float(raw.get("timeout_s") or 120.0),
            input_rate=(
                float(raw["input_rate"]) if raw.get("input_rate") is not None else None
            ),
            output_rate=(
                float(raw["output_rate"]) if raw.get("output_rate") is not None else None
            ),
            extra_headers=headers,
            credential_kind=normalize_credential_kind(raw.get("credential_kind")),
            credential_ref=str(raw.get("credential_ref") or "").strip(),
            cli_id=str(raw.get("cli_id") or "").strip().lower(),
            models_source=str(raw.get("models_source") or "").strip(),
            native_search=False,  # 旧配置即使写了 true 也按 False 读：一律不用 CLI 搜索
            last_test=normalize_last_test(raw.get("last_test")),
        )

    def as_public_dict(self) -> dict[str, Any]:
        """供 REST 返回的元数据（绝无密钥）。"""
        return {
            "id": self.id,
            "name": self.name,
            "type": self.type,
            "base_url": self.base_url,
            "default_model": self.default_model,
            "models": list(self.models),
            "enabled": self.enabled,
            "fallback_provider_id": self.fallback_provider_id,
            "fallback_model": self.fallback_model,
            "timeout_s": self.timeout_s,
            "extra_headers": dict(self.extra_headers),
            "credential_kind": self.credential_kind,
            "credential_ref": self.credential_ref,
            "cli_id": self.cli_id,
            "models_source": self.models_source,
            "native_search": self.native_search,
            "last_test": dict(self.last_test) if self.last_test is not None else None,
        }
