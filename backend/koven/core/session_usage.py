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

from datetime import datetime, timezone
from typing import Any, Optional

from koven.core import token_meter
from koven.core.db import SwarmDB, require_session_id
from koven.storage import model_catalog

__all__ = [
    "USAGE_SOURCE",
    "WINDOW_SOURCE_CATALOG",
    "WINDOW_SOURCE_UNAVAILABLE",
    "build_session_usage",
]

#: ``sources.window`` 的两种取值（前端据此显示真实窗口或「未知」）。
WINDOW_SOURCE_CATALOG = "model_catalog"
WINDOW_SOURCE_UNAVAILABLE = "unavailable"
#: 台账来源固定为 ``llm_requests``（失败行不参与指标）。
USAGE_SOURCE = "llm_requests"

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


def resolve_context_window(provider: str, model: str) -> Optional[int]:
    """按 ``provider/model`` 查真实窗口；查不到返回 ``None``。

    先按 ``<provider>/<model>@``（空 base_url）精确查，再在目录里找同
    provider/model 的任意 base_url（与 ``GET /api/v1/models/meta`` 的回退一致）。
    多 base_url 时取 ``verified_at`` 最新的一条，仍不编造任何默认值。
    """
    provider_id = str(provider or "").strip()
    model_name = str(model or "").strip()
    if not provider_id or not model_name:
        return None

    record = model_catalog.lookup(provider_id, model_name, "")
    if record is None:
        prefix = f"{provider_id}/{model_name}@"
        matches = [
            item
            for key, item in model_catalog.load().items()
            if key.startswith(prefix)
        ]
        if matches:
            record = max(matches, key=lambda item: str(item.get("verified_at") or ""))
    if record is None:
        return None

    window = _as_int(record.get("context_window"))
    return window if window is not None and window > 0 else None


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
    if db.get_session(sid) is None:
        return None

    payload = _empty_usage()
    latest = db.latest_llm_request(sid, lookback=lookback)

    # ---- context：measure 没有任何 turn 时是「尚未测量」，不是 0 --------
    measurement = token_meter.measure(sid, db=db)
    window = None
    if latest is not None:
        provider = str(latest.get("provider") or "")
        model = str(latest.get("model") or "")
        payload["model"] = {"provider": provider, "model": model}
        window = resolve_context_window(provider, model)
        payload["updated_at"] = _iso_utc(latest.get("created_at"))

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
    payload["sources"]["window"] = (
        WINDOW_SOURCE_CATALOG if window is not None else WINDOW_SOURCE_UNAVAILABLE
    )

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
