"""``model.reasoning_effort`` → 各协议真实参数的**唯一**映射表。

为什么需要这一层：``reasoning_effort`` 是厂商私有参数，三种流式协议的收法
完全不同，各自硬编码一份常量必然漂移：

* **OpenAI 系**：顶层 ``reasoning_effort``。只有真正的推理模型
  （``gpt-5*`` / o 系列）接受它；普通聊天模型、第三方 OpenAI 兼容端点
  （DeepSeek / Moonshot / 小米 …）多数字段白名单严格，发了就 400
  ``unknown field``。所以只在「端点类型 + 模型族」都对得上时才发。
* **Anthropic**：``thinking.budget_tokens``（extended thinking）。预算必须
  ``>= 1024`` 且**严格小于** ``max_tokens``；不够时把 ``max_tokens`` 抬到
  ``budget + 1024``（给最终回答留余量），并在 meta 里写明抬高后的值。
* **Gemini / 本机 CLI**：目前没有通用等价开关 → **显式忽略**，并在 done
  chunk 的 meta 里写明 ``ignored_reason``，绝不假装生效。

映射只在这个文件里定义；适配器只负责把 :class:`ReasoningPlan` 填进
payload。新增协议改这里，不要再往适配器里写第二份常量。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

__all__ = [
    "REASONING_EFFORTS",
    "THINKING_BUDGETS",
    "THINKING_ANSWER_RESERVE",
    "OPENAI_EFFORT_ENDPOINTS",
    "OPENAI_EFFORT_MODEL_PREFIXES",
    "ReasoningPlan",
    "normalize_reasoning_effort",
    "plan_reasoning",
]

#: 合法档位（与 ``storage.app_config.ModelConfig`` / ``RoleProfile`` 一致）。
REASONING_EFFORTS: Final[tuple[str, ...]] = ("low", "medium", "high")

#: Anthropic extended thinking 预算（token）。
#: 来源：Anthropic extended thinking 文档的「budget ≥ 1024 且 < max_tokens」
#: 规则 + 1k / 4k / 16k 的常用档位；这是**产品约定**的档位表，不是猜的默认值。
THINKING_BUDGETS: Final[dict[str, int]] = {"low": 1024, "medium": 4096, "high": 16384}

#: thinking 打开后给「最终回答」预留的 token（budget 不包含正文输出）。
THINKING_ANSWER_RESERVE: Final[int] = 1024

#: 真正接受顶层 ``reasoning_effort`` 的端点类型（``ProviderConfig.type``）。
#: ``openai_compatible`` / ``deepseek`` 等一律不发：字段白名单不可知，宁可不发。
OPENAI_EFFORT_ENDPOINTS: Final[frozenset[str]] = frozenset({"openai", "azure_openai"})

#: 接受 ``reasoning_effort`` 的 OpenAI 模型族前缀（推理模型）。
OPENAI_EFFORT_MODEL_PREFIXES: Final[tuple[str, ...]] = ("gpt-5", "o1", "o3", "o4")

#: 映射表来源标注：写进 meta，排查时能一眼看出预算数字从哪来。
ANTHROPIC_BUDGET_SOURCE: Final[str] = "low=1024/medium=4096/high=16384"


def normalize_reasoning_effort(value: Any) -> str | None:
    """归一化档位；空 / 非法一律 ``None``（调用方据此「不传」，不补 medium）。"""

    text = str(value or "").strip().lower()
    return text if text in REASONING_EFFORTS else None


@dataclass(frozen=True, slots=True)
class ReasoningPlan:
    """一次请求的 reasoning 决策（适配器据此填 payload、网关据此回报 meta）。"""

    effort: str
    applied: bool
    field: str = ""
    value: Any = None
    ignored_reason: str = ""
    #: thinking 打开后实际要用的 ``max_tokens``；``None`` = 保持调用方给的值。
    max_tokens: int | None = None
    #: 额外来源标注（Anthropic 预算表）。
    note: str = ""

    def as_meta(self) -> dict[str, Any]:
        """稳定形状：前端/日志/测试都只依赖这些键。"""

        meta: dict[str, Any] = {
            "effort": self.effort,
            "applied": bool(self.applied),
            "field": self.field,
            "value": self.value,
            "ignored_reason": self.ignored_reason,
        }
        if self.max_tokens is not None:
            meta["max_tokens"] = int(self.max_tokens)
        if self.note:
            meta["source"] = self.note
        return meta


def _ignored(effort: str, reason: str) -> ReasoningPlan:
    return ReasoningPlan(effort=effort, applied=False, ignored_reason=reason)


def _openai_supported(endpoint: str, model: str) -> bool:
    kind = str(endpoint or "").strip().lower()
    if kind and kind not in OPENAI_EFFORT_ENDPOINTS:
        return False
    name = str(model or "").strip().lower()
    return any(name.startswith(prefix) for prefix in OPENAI_EFFORT_MODEL_PREFIXES)


def plan_reasoning(
    protocol: str,
    effort: Any,
    *,
    endpoint: str = "",
    model: str = "",
    max_tokens: int | None = None,
) -> ReasoningPlan:
    """把档位翻译成协议参数；不支持时给出可读 ``ignored_reason``。

    优先级判断在调用方（角色档案 > ``config.yaml``）；这里只负责「怎么发」。
    空值表示调用方**没有要求** reasoning，因此 ``applied=False`` 且
    ``ignored_reason="reasoning_effort_not_set"``，绝不补默认档位。
    """

    raw = str(effort or "").strip().lower()
    if not raw:
        return _ignored("", "reasoning_effort_not_set")
    normalized = normalize_reasoning_effort(raw)
    if normalized is None:
        return _ignored(raw, "invalid_reasoning_effort")

    kind = str(protocol or "").strip().lower()
    if kind == "openai":
        if not _openai_supported(endpoint, model):
            endpoint_kind = str(endpoint or "").strip().lower()
            if not endpoint_kind or endpoint_kind in OPENAI_EFFORT_ENDPOINTS:
                reason = "model_does_not_support_reasoning_effort"
            else:
                reason = "endpoint_does_not_accept_reasoning_effort"
            return _ignored(normalized, reason)
        return ReasoningPlan(
            effort=normalized, applied=True, field="reasoning_effort", value=normalized
        )

    if kind == "anthropic":
        budget = THINKING_BUDGETS[normalized]
        given = int(max_tokens) if max_tokens is not None else 0
        # Anthropic 要求 max_tokens > budget_tokens（严格大于）。
        required = budget + THINKING_ANSWER_RESERVE
        effective = given if given > budget else required
        return ReasoningPlan(
            effort=normalized,
            applied=True,
            field="thinking.budget_tokens",
            value=budget,
            max_tokens=effective,
            note=ANTHROPIC_BUDGET_SOURCE,
        )

    if kind == "codex_responses":
        # Codex Responses 端点的推理档位是 ``reasoning.effort``（不是顶层
        # ``reasoning_effort``）；该端点上的模型全部是推理模型，不需要再按模型族判断。
        return ReasoningPlan(
            effort=normalized, applied=True, field="reasoning.effort", value=normalized
        )

    return _ignored(normalized, "protocol_does_not_support_reasoning_effort")
