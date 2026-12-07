"""会话用量快照（状态栏的 context / cache / speed 三项指标，core 层）。

数据来源只有两个，且都**不编造**：

- **上下文占用**：:func:`koven.core.token_meter.measure` 对 ``chat_turns`` 的
  实测/估算总量（项目里 P3-03 的 80% 判定就用它，见 ``docs/design/AMENDMENTS.md``）。
  会话还没有任何 turn 时视为「尚未测量」，返回 ``null`` 而不是 0。
- **窗口**：:mod:`koven.storage.model_catalog`（唯一事实源），按最近一次成功
  调用的 ``provider/model`` 查；查不到就 ``unavailable``，绝不补默认窗口。
- **缓存 / 速度**：``llm_requests`` 台账里最近一条成功行（``error_code=''``）
  的 ``prompt_tokens / cached_tokens / completion_tokens / latency_ms``。

比例规则（任一操作数缺失即为 ``null``，不用 0 顶替）：

- ``ratio = used_tokens / window``，两者都有才计算；
- ``hit_ratio = cached_tokens / prompt_tokens``，``prompt_tokens <= 0`` → ``null``；
- ``tokens_per_second = completion_tokens / (latency_ms / 1000)``，``latency_ms <= 0`` → ``null``。

本模块只读 ``SwarmDB``，不写任何表；api 层只做 HTTP 映射。
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Optional

from koven.core import token_meter
from koven.core.db import SwarmDB, require_session_id
from koven.storage import model_catalog

__all__ = [
    "DEFAULT_CONTEXT_LENGTHS",
    "USAGE_SOURCE",
    "WINDOW_SOURCE_BUILTIN",
    "WINDOW_SOURCE_CATALOG",
    "WINDOW_SOURCE_UNAVAILABLE",
    "build_session_usage",
    "resolve_context_window",
    "resolve_context_window_with_source",
]

#: ``sources.window`` 的三种取值（目录实测 / 内置已知规格 / 未知）。
WINDOW_SOURCE_CATALOG = "model_catalog"
WINDOW_SOURCE_BUILTIN = "builtin"
WINDOW_SOURCE_UNAVAILABLE = "unavailable"
#: 台账来源固定为 ``llm_requests``（失败行不参与指标）。
USAGE_SOURCE = "llm_requests"

#: 对齐 Hermes ``agent/model_metadata.py`` 的已知模型窗口表（按最长键优先、版本号分隔符归一化）。
#: 仅当本地 ``model_catalog.json`` 未收录时作为跨厂商兜底，绝不给未知模型编造默认值。
DEFAULT_CONTEXT_LENGTHS: dict[str, int] = {
    # Anthropic
    "claude-fable-5": 1_000_000,
    "claude-fable": 1_000_000,
    "claude-mythos": 1_000_000,
    "claude-opus-5": 1_000_000,
    "claude-sonnet-5": 1_000_000,
    "claude-haiku-5": 1_000_000,
    "claude-opus-4-8": 1_000_000,
    "claude-opus-4.8": 1_000_000,
    "claude-opus-4-7": 1_000_000,
    "claude-opus-4.7": 1_000_000,
    "claude-opus-4-6": 1_000_000,
    "claude-sonnet-4-6": 1_000_000,
    "claude-opus-4.6": 1_000_000,
    "claude-sonnet-4.6": 1_000_000,
    "claude": 200_000,
    # OpenAI
    "gpt-6.2-astra": 1_050_000,
    "gpt-6.2-sol": 1_050_000,
    "gpt-6-astra": 1_050_000,
    "gpt-6.1-sol": 1_050_000,
    "gpt-6.1-terra": 1_050_000,
    "gpt-6-sol": 1_050_000,
    "gpt-6-luna": 1_050_000,
    "gpt-5.6": 1_050_000,
    "gpt-5.6-luna": 1_050_000,
    "gpt-5.6-terra": 1_050_000,
    "gpt-5.6-sol": 1_050_000,
    "gpt-5.5": 1_050_000,
    "gpt-5.4-nano": 400_000,
    "gpt-5.4-mini": 400_000,
    "gpt-5.4": 1_050_000,
    "gpt-5.3-codex-spark": 128_000,
    "gpt-5.1-chat": 128_000,
    "gpt-5": 400_000,
    "gpt-4.1": 1_047_576,
    "gpt-4": 128_000,
    # Google / Gemma
    "gemini": 1_048_576,
    "gemma-4": 256_000,
    "gemma4": 256_000,
    "gemma-4-31b": 256_000,
    "gemma-3": 131_072,
    "gemma": 8_192,
    # DeepSeek
    "deepseek-v4-pro": 1_000_000,
    "deepseek-v4.1-flash": 1_000_000,
    "deepseek-v4-flash": 1_000_000,
    "deepseek-chat": 1_000_000,
    "deepseek-reasoner": 1_000_000,
    "deepseek-flash": 1_000_000,
    "deepseek": 128_000,
    # Meta / Muse / Inkling
    "llama": 131_072,
    "muse-spark-1.3": 1_048_576,
    "muse-spark": 1_048_576,
    "inkling": 1_048_576,
    # Qwen
    "qwen3.8-max": 1_000_000,
    "qwen3.8-flash": 1_000_000,
    "qwen3.6-plus": 1_048_576,
    "qwen3.7-plus": 1_048_576,
    "qwen3-coder-plus": 1_000_000,
    "qwen3-coder": 262_144,
    "qwen3-max": 262_144,
    "qwen": 131_072,
    # MiniMax
    "minimax-m3": 1_000_000,
    "minimax": 204_800,
    # GLM
    "glm-5.3": 1_048_576,
    "glm-5.3-flash": 1_048_576,
    "glm-5.3:batch": 1_048_576,
    "glm-5.3:us": 1_048_576,
    "glm-5.3-flash:batch": 1_048_576,
    "glm-5.3-flash:us": 1_048_576,
    "glm-5.3-flashx": 1_048_576,
    "glm-5.2": 1_048_576,
    "glm-5.2:free": 256_000,
    "glm-5.1": 204_800,
    "glm-5-turbo": 202_752,
    "glm-5v-turbo": 202_752,
    "glm-5": 204_800,
    "glm-4.7-flash": 202_752,
    "glm-4.7": 204_800,
    "glm-4.6v": 131_072,
    "glm-4.6": 204_800,
    "glm": 202_752,
    # xAI Grok
    "grok-composer": 200_000,
    "grok-build-latest": 500_000,
    "grok-build": 256_000,
    "grok-code-fast": 256_000,
    "grok-2-vision": 8_192,
    "grok-4-fast": 2_000_000,
    "grok-4.20": 1_000_000,
    "grok-4.7": 500_000,
    "grok-4.6": 500_000,
    "grok-4.5": 500_000,
    "grok-4.3": 1_000_000,
    "grok-4": 256_000,
    "grok-3": 131_072,
    "grok-2": 131_072,
    "grok": 131_072,
    # Kimi
    "kimi-k3": 1_048_576,
    "kimi": 262_144,
    # Upstage Solar
    "solar-open2": 262_144,
    "solar-pro3": 131_072,
    "solar-pro2": 65_536,
    "solar-mini": 32_768,
    "solar-": 524_288,
    # Tencent Hunyuan
    "hy4-preview": 1_048_576,
    "hy3-preview": 262_144,
    "hy3": 262_144,
    # Xiaomi MiMo & other Hermes-verified families
    "mimo-v2.6-pro-ultraspeed": 1_048_576,
    "mimo-v2.6-pro": 1_048_576,
    "mimo-v2.6-flash": 1_048_576,
    "mimo-v2-pro": 1_048_576,
    "mimo-v2.5-pro": 1_048_576,
    "mimo-v2.5": 1_048_576,
    "mimo-v2-omni": 262_144,
    "mimo-v2-flash": 262_144,
    "xiaomi/mimo-v2-flash": 262_144,
    "xiaomimimo/mimo-v2-flash": 262_144,
    "zai-org/glm-5": 202_752,
    "nemotron-3.5-lightning": 1_000_000,
    "nemotron-3.5-super-vl": 1_000_000,
    "nemotron": 131_072,
    "union-alpha": 262_144,
    "ox-alpha": 1_048_576,
    "x-preview-f": 1_048_576,
    "laguna-s-2.1": 262_144,
    "laguna-xs-2.1": 262_144,
    "trinity": 262_144,
    "elephant": 262_144,
}

_BOUNDARY_MATCHED_KEY_PREFIXES = ("solar-",)
_HYPHENATED_GENERATION_RE = re.compile(
    rf"((?:{'|'.join(map(re.escape, _BOUNDARY_MATCHED_KEY_PREFIXES))})[a-z]+)-(\d{{1,2}})(?=[-:.@]|$)"
)
_OPENAI_REASONING_RE = re.compile(r"^(?:o1|o3|o4)(?:[-.:]|$)")

_SORTED_DEFAULT_CONTEXT_ENTRIES: tuple[tuple[str, int], ...] = tuple(
    sorted(
        ((key.lower(), window) for key, window in DEFAULT_CONTEXT_LENGTHS.items()),
        key=lambda item: len(item[0]),
        reverse=True,
    )
)

#: 比例保留位数（避免 JSON 里出现 0.32780000000000004 这类浮点尾巴）。
_RATIO_DIGITS = 6
#: 速度保留位数（状态栏只显示整数 t/s）。
_SPEED_DIGITS = 3


def _as_int(value: Any) -> Optional[int]:
    """把 SQLite 值收敛成 ``int``；``None`` / 非数字一律 ``None``（不补 0）。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _iso_utc(timestamp: Any) -> Optional[str]:
    """把 ``llm_requests.created_at``（epoch 秒）转成 ISO8601 UTC 串。"""
    try:
        value = float(timestamp)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if value <= 0:
        return None
    return datetime.fromtimestamp(value, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ratio(
    numerator: Optional[int], denominator: Optional[int], *, digits: int = _RATIO_DIGITS
) -> Optional[float]:
    if numerator is None or denominator is None or denominator <= 0:
        return None
    return round(numerator / denominator, digits)


def _normalize_model_version(model: str) -> str:
    """对齐 Hermes：版本号的点与连字符归一化（``4.6`` ↔ ``4-6``）。"""
    return model.replace(".", "-")


def _catalog_key_matches(key: str, model_lower: str) -> bool:
    if key.startswith(_BOUNDARY_MATCHED_KEY_PREFIXES):
        normalized = _HYPHENATED_GENERATION_RE.sub(r"\1\2", model_lower)
        if key.endswith("-"):
            return re.match(re.escape(key) + "[a-z]", normalized.rsplit("/", 1)[-1]) is not None
        return re.search(re.escape(key) + r"(?:[-:.@]|$)", normalized) is not None
    return key in model_lower or _normalize_model_version(key) in _normalize_model_version(model_lower)


def _builtin_context_window(model: str) -> Optional[int]:
    """按 Hermes ``DEFAULT_CONTEXT_LENGTHS`` 最长键优先查找已知模型窗口。"""
    model_lower = str(model or "").strip().lower()
    if not model_lower:
        return None
    for key, window in _SORTED_DEFAULT_CONTEXT_ENTRIES:
        if _catalog_key_matches(key, model_lower):
            return window
    tail = model_lower.rsplit("/", 1)[-1]
    if _OPENAI_REASONING_RE.match(tail):
        return 200_000
    return None


def resolve_context_window_with_source(provider: str, model: str) -> tuple[Optional[int], str]:
    """按 Hermes 分层策略解析模型窗口与来源；未知返回 ``(None, unavailable)``。

    1. ``model_catalog.json`` 中同 ``provider/model`` 精确条目（``model_catalog``）；
    2. ``model_catalog.json`` 跨供应商同 bare model ID 条目（``model_catalog``）；
    3. Hermes 对齐的 :data:`DEFAULT_CONTEXT_LENGTHS` 已知规格表（``builtin``）；
    4. 完全未知的模型返回 ``(None, unavailable)``，绝不编造默认值。
    """
    provider_id = str(provider or "").strip()
    model_name = str(model or "").strip()
    if not provider_id or not model_name:
        return None, WINDOW_SOURCE_UNAVAILABLE

    catalog_entries: dict[str, dict[str, Any]] | None = None
    record = model_catalog.lookup(provider_id, model_name, "")
    if record is None:
        catalog_entries = model_catalog.load()
        prefix = f"{provider_id}/{model_name}@"
        matches = [
            item
            for key, item in catalog_entries.items()
            if key.startswith(prefix)
        ]
        if matches:
            record = max(matches, key=lambda item: str(item.get("verified_at") or ""))
    if record is not None:
        window = _as_int(record.get("context_window"))
        if window is not None and window > 0:
            return window, WINDOW_SOURCE_CATALOG

    if catalog_entries is None:
        catalog_entries = model_catalog.load()
    req_full = model_name.lower()
    req_bare = req_full.rsplit("/", 1)[-1]
    cross_matches: list[dict[str, Any]] = []
    for key, item in catalog_entries.items():
        head = key.split("@", 1)[0]
        if "/" not in head:
            continue
        _entry_provider, entry_model = head.split("/", 1)
        entry_full = entry_model.strip().lower()
        entry_bare = entry_full.rsplit("/", 1)[-1]
        if entry_full == req_full or entry_bare == req_bare:
            cross_matches.append(item)
    if cross_matches:
        best = max(cross_matches, key=lambda item: str(item.get("verified_at") or ""))
        window = _as_int(best.get("context_window"))
        if window is not None and window > 0:
            return window, WINDOW_SOURCE_CATALOG

    builtin = _builtin_context_window(model_name)
    if builtin is not None and builtin > 0:
        return builtin, WINDOW_SOURCE_BUILTIN
    return None, WINDOW_SOURCE_UNAVAILABLE


def resolve_context_window(provider: str, model: str) -> Optional[int]:
    """按 ``provider/model`` 查真实窗口；查不到返回 ``None``。"""
    window, _source = resolve_context_window_with_source(provider, model)
    return window


def _empty_usage() -> dict[str, Any]:
    """无任何台账/测量时的响应骨架：全部 ``null``，不填 0。"""
    return {
        "context": {"used_tokens": None, "window": None, "ratio": None},
        "cache": {"prompt_tokens": None, "cached_tokens": None, "hit_ratio": None},
        "speed": {"completion_tokens": None, "latency_ms": None, "tokens_per_second": None},
        "model": {"provider": "", "model": ""},
        "updated_at": None,
        "sources": {"window": WINDOW_SOURCE_UNAVAILABLE, "usage": USAGE_SOURCE},
        "by_role": [],
    }


def build_session_usage(
    db: SwarmDB, session_id: str, *, lookback: int = 50
) -> Optional[dict[str, Any]]:
    """组装一个会话的用量快照；会话不存在返回 ``None``（api 层映射 404）。

    ``lookback`` 透传给 :meth:`SwarmDB.latest_llm_request`：只在最近
    ``lookback`` 条台账里找最近一次成功调用。
    """

    sid = require_session_id(session_id)
    session = db.get_session(sid)
    if session is None:
        return None

    payload = _empty_usage()
    latest = db.latest_llm_request(sid, lookback=lookback)

    # ---- context：measure 没有任何 turn 时是「尚未测量」，不是 0 --------
    measurement = token_meter.measure(sid, db=db)
    window: Optional[int] = None
    window_source = WINDOW_SOURCE_UNAVAILABLE
    if latest is not None:
        provider = str(latest.get("provider") or "")
        model = str(latest.get("model") or "")
        payload["model"] = {"provider": provider, "model": model}
        window, window_source = resolve_context_window_with_source(provider, model)
        payload["updated_at"] = _iso_utc(latest.get("created_at"))
    else:
        s_provider = str(session.get("provider_id") or "").strip()
        s_model = str(session.get("model") or "").strip()
        if s_provider and s_model:
            payload["model"] = {"provider": s_provider, "model": s_model}
            window, window_source = resolve_context_window_with_source(s_provider, s_model)

    used = int(measurement.total_tokens) if measurement.nodes else None
    payload["context"] = {
        "used_tokens": used,
        "window": window,
        "ratio": _ratio(used, window),
        # ``baseline`` 说明这个数字是**估算**还是**按 provider 回报锚定**的：
        # ``estimated`` = 按字符类别估；``usage`` = 以最近一次真实 prompt_tokens 为锚再估增量。
        # UI 据此决定是否显示 ``~``（Hermes 状态栏也是 ``~335.3k`` 这种估算形态）。
        "baseline": measurement.baseline if measurement.nodes else None,
        "anchored_at_seq": measurement.provider_anchor_seq if measurement.nodes else None,
    }
    payload["sources"]["window"] = window_source

    if latest is None:
        payload["by_role"] = db.llm_request_usage_by_role(sid)
        return payload

    # ---- cache：最近一次成功调用上报的 prompt / cached -----------------
    prompt_tokens = _as_int(latest.get("prompt_tokens"))
    cached_tokens = _as_int(latest.get("cached_tokens"))
    payload["cache"] = {
        "prompt_tokens": prompt_tokens,
        "cached_tokens": cached_tokens,
        "hit_ratio": _ratio(cached_tokens, prompt_tokens),
    }

    # ---- speed：completion / 延迟 --------------------------------------
    completion_tokens = _as_int(latest.get("completion_tokens"))
    latency_ms = _as_int(latest.get("latency_ms"))
    tokens_per_second = None
    if completion_tokens is not None and latency_ms is not None and latency_ms > 0:
        tokens_per_second = round(completion_tokens / (latency_ms / 1000.0), _SPEED_DIGITS)
    payload["speed"] = {
        "completion_tokens": completion_tokens,
        "latency_ms": latency_ms,
        "tokens_per_second": tokens_per_second,
    }
    payload["by_role"] = db.llm_request_usage_by_role(sid)
    return payload
