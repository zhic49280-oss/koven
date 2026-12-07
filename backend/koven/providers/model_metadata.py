"""从真实来源采集模型窗口（providers 层，网络调用只在这里）。

背景：压缩阈值需要真实 ``context_window``，而仓库此前没有任何数据源。这里按
Hermes 已验证的解析顺序实现两个**可核实**的来源：

1. 端点 ``/models`` 元数据（OpenRouter 风格 ``context_length``、Gemini
   ``inputTokenLimit``、OpenAI 兼容端点里显式给出的窗口字段）；
2. 全局注册表 ``https://models.dev/api.json``（``providers[].models[].limit``）。

拿不到就是拿不到：返回空结果 + 人话原因，**绝不猜默认窗口、绝不把坏数据写进**
:mod:`koven.storage.model_catalog`。api 层不许发网络请求（``api/providers.py``
已有的违规不再扩大），CLI / REST 都只调用这里的函数。
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from koven.storage import model_catalog
from koven.storage.paths import AppPaths

__all__ = [
    "MODELS_DEV_URL",
    "PROVIDER_ALIASES",
    "FetchResult",
    "ModelsDevResult",
    "ProviderTarget",
    "fetch_endpoint",
    "fetch_models_dev",
    "models_dev_entries",
    "protocol_for",
    "refresh",
    "resolve_api_key",
    "targets_from_configs",
]

#: 全局模型注册表（models.dev）。可用 ``KOVEN_MODELS_DEV_URL`` 指向镜像。
MODELS_DEV_URL = "https://models.dev/api.json"
MODELS_DEV_CACHE_FILENAME = "models_dev_cache.json"
#: 缓存新鲜期：4 小时内重复刷新不再打网络（与 Hermes 的 TTL 对齐）。
MODELS_DEV_CACHE_TTL_SECONDS = 4 * 3600

#: Koven provider id → models.dev provider id。
#:
#: 两个命名空间并不一致（例如 ``gemini`` 在 models.dev 里叫 ``google``），
#: 必须显式列出；**匹配不到就不记录**，不按模型名跨 provider 猜。
PROVIDER_ALIASES: dict[str, str] = {
    # 同名
    "openai": "openai",
    "anthropic": "anthropic",
    "deepseek": "deepseek",
    "openrouter": "openrouter",
    "xai": "xai",
    "xiaomi": "xiaomi",
    "stepfun": "stepfun",
    "mistral": "mistral",
    "cohere": "cohere",
    "perplexity": "perplexity",
    "groq": "groq",
    "huggingface": "huggingface",
    "nvidia-nim": "nvidia",
    "minimax-cn": "minimax-cn",
    "minimax-intl": "minimax",
    # 名字不同
    "gemini": "google",
    "gemini-openai": "google",
    "dashscope-qwen": "alibaba",  # 百炼上的 Qwen 在 models.dev 归 alibaba
    "qwen": "alibaba",
    "codex": "openai",  # Codex CLI 用的是 OpenAI 模型
    "moonshot": "moonshotai",
    "moonshot-intl": "moonshotai",
    "zhipu": "zai",
    "zai-intl": "zai",
    "together": "togetherai",
    "fireworks": "fireworks-ai",
}

_CACHE_WRITE_LOCK = threading.Lock()

_ISO_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime(_ISO_FORMAT)


def _resolve(paths: AppPaths | str | os.PathLike[str] | None) -> AppPaths:
    if isinstance(paths, AppPaths):
        return paths
    return AppPaths(paths)


@dataclass(frozen=True, slots=True)
class ProviderTarget:
    """一次刷新要采集的目标（由 api / cli 层从 ``providers.json`` 组装）。"""

    id: str
    base_url: str
    protocol: str = "openai"
    api_key: str = field(default="", repr=False)
    extra_headers: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class FetchResult:
    """端点采集结果：``error`` 非空表示失败，``entries`` 只含核实过的窗口。"""

    entries: tuple[dict[str, Any], ...] = ()
    error: str = ""
    note: str = ""


@dataclass(frozen=True, slots=True)
class ModelsDevResult:
    """models.dev 结果：``data`` 为 ``None`` 时 ``error`` 说明原因。"""

    data: dict[str, Any] | None = None
    error: str = ""
    cached: bool = False
    fetched_at: str = ""


def protocol_for(provider_type: Any) -> str:
    """``providers.json`` 的 type → 采集协议；不支持的类型返回空串。"""

    kind = str(provider_type or "").strip().lower()
    if kind in ("openai", "openai_compatible", "openai_compat"):
        return "openai"
    if kind in ("anthropic", "gemini"):
        return kind
    return ""


def resolve_api_key(
    vault: Any,
    provider_id: str,
    vault_ref: str = "",
) -> str:
    """与网关一致的密钥解析：保险库优先，再退回 ``<ID>_API_KEY`` 环境变量。"""

    ref = str(vault_ref or "").strip() or f"cred:provider:{provider_id}"
    if vault is not None:
        try:
            key = vault.get(ref)
            if key:
                return str(key)
        except Exception:  # noqa: BLE001 - 读不到密钥时按无密钥处理，让端点自己报 401
            pass
    env_name = f"{str(provider_id).upper().replace('-', '_')}_API_KEY"
    return os.environ.get(env_name, "").strip()


def targets_from_configs(
    configs: Iterable[Any],
    vault: Any = None,
) -> list[ProviderTarget]:
    """把 ``ProviderConfig`` 列表收敛成可采集目标（跳过 CLI 型 / 无 base_url）。"""

    targets: list[ProviderTarget] = []
    for config in configs:
        if not bool(getattr(config, "enabled", True)):
            continue
        protocol = protocol_for(getattr(config, "type", ""))
        base_url = str(getattr(config, "base_url", "") or "").strip()
        provider_id = str(getattr(config, "id", "") or "").strip()
        if not protocol or not base_url or not provider_id:
            continue
        raw_extra = getattr(config, "extra_headers", None)
        extra_headers = (
            {str(k): str(v) for k, v in raw_extra.items()}
            if isinstance(raw_extra, Mapping)
            else {}
        )
        targets.append(
            ProviderTarget(
                id=provider_id,
                base_url=base_url,
                protocol=protocol,
                api_key=resolve_api_key(vault, provider_id, getattr(config, "vault_ref", "")),
                extra_headers=extra_headers,
            )
        )
    return targets


# ---------------------------------------------------------------------------
# HTTP（单点封装，测试只 monkeypatch 这一个函数）
# ---------------------------------------------------------------------------


def _http_get_json(
    url: str,
    headers: Mapping[str, str] | None = None,
    timeout: float = 15.0,
) -> Any:
    merged = {"Accept": "application/json", "User-Agent": "koven-model-metadata/1"}
    merged.update({str(k): str(v) for k, v in (headers or {}).items()})
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            response = client.get(url, headers=merged)
    except httpx.HTTPError as exc:
        raise RuntimeError(f"请求失败：{str(exc) or exc.__class__.__name__}") from exc
    if response.status_code >= 400:
        snippet = (response.text or "").strip().replace("\n", " ")[:200]
        raise RuntimeError(f"HTTP {response.status_code}{('：' + snippet) if snippet else ''}")
    try:
        return response.json()
    except ValueError as exc:
        raise RuntimeError("响应不是合法 JSON") from exc


# ---------------------------------------------------------------------------
# 来源一：供应商 /models 端点
# ---------------------------------------------------------------------------


def _endpoint_request(target: ProviderTarget) -> tuple[str, dict[str, str]]:
    base = target.base_url.strip().rstrip("/")
    if not base:
        raise RuntimeError("未配置 base_url")
    headers: dict[str, str] = {}
    if target.api_key:
        if target.protocol == "openai":
            headers["Authorization"] = f"Bearer {target.api_key}"
        elif target.protocol == "anthropic":
            headers["x-api-key"] = target.api_key
            headers["anthropic-version"] = "2023-06-01"
        elif target.protocol == "gemini":
            headers["x-goog-api-key"] = target.api_key
    if target.extra_headers:
        for key, value in target.extra_headers.items():
            text = str(value)
            headers[str(key)] = text.replace("{api_key}", target.api_key) if "{api_key}" in text else text
    if target.protocol == "openai":
        return base + "/models", headers
    if target.protocol == "anthropic":
        return base + "/v1/models", headers
    return base + "/models", headers


def _as_positive_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, float) and value.is_integer():
        return int(value) if value > 0 else None
    if isinstance(value, str) and value.strip().isdigit():
        parsed = int(value.strip())
        return parsed if parsed > 0 else None
    return None


def _window_from_item(item: Mapping[str, Any]) -> tuple[int | None, int | None]:
    context = None
    for key in ("context_length", "context_window", "max_context_length", "inputTokenLimit", "input_token_limit"):
        context = _as_positive_int(item.get(key))
        if context:
            break
    max_output = None
    for key in ("max_completion_tokens", "max_output_tokens", "outputTokenLimit", "output_token_limit"):
        max_output = _as_positive_int(item.get(key))
        if max_output:
            break
    top_provider = item.get("top_provider")
    if isinstance(top_provider, Mapping):
        if not context:
            context = _as_positive_int(top_provider.get("context_length"))
        if not max_output:
            max_output = _as_positive_int(top_provider.get("max_completion_tokens"))
    return context, max_output


def _models_from_payload(payload: Any) -> list[Mapping[str, Any]]:
    if not isinstance(payload, Mapping):
        return []
    items = payload.get("data")
    if items is None:
        items = payload.get("models")
    if not isinstance(items, Sequence) or isinstance(items, (str, bytes)):
        return []
    return [item for item in items if isinstance(item, Mapping)]


def fetch_endpoint(target: ProviderTarget, *, timeout: float = 15.0) -> FetchResult:
    """拉一个供应商的 ``/models``，只保留带真实窗口字段的条目。"""

    try:
        url, headers = _endpoint_request(target)
        payload = _http_get_json(url, headers=headers, timeout=timeout)
    except RuntimeError as exc:
        return FetchResult(error=f"{target.id} 端点：{exc}")
    items = _models_from_payload(payload)
    if not items:
        return FetchResult(note=f"{target.id} 端点没有返回模型列表")
    entries: list[dict[str, Any]] = []
    for item in items:
        name = str(item.get("id") or item.get("name") or "").strip()
        if name.startswith("models/"):
            name = name.split("/", 1)[1]
        if not name:
            continue
        context, max_output = _window_from_item(item)
        if not context:
            continue
        entries.append(
            {
                "provider_id": target.id,
                "model": name,
                "base_url": target.base_url,
                "context_window": context,
                "max_output": max_output,
            }
        )
    if not entries:
        return FetchResult(note=f"{target.id} 端点返回 {len(items)} 个模型，但都没有窗口字段")
    return FetchResult(entries=tuple(entries))


# ---------------------------------------------------------------------------
# 来源二：models.dev
# ---------------------------------------------------------------------------


def _cache_path(paths: AppPaths | str | os.PathLike[str] | None) -> Path:
    resolved = _resolve(paths)
    return resolved.resolve_inside(resolved.cache_dir / MODELS_DEV_CACHE_FILENAME)


def _parse_cache(path: Path) -> tuple[dict[str, Any] | None, str, bool]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None, "", False
    if not isinstance(raw, Mapping):
        return None, "", False
    data = _normalise_registry(raw.get("data"))
    if data is None:
        return None, "", False
    fetched_at = str(raw.get("fetched_at") or "").strip()
    return data, fetched_at, True


def _cache_is_fresh(fetched_at: str) -> bool:
    if not fetched_at:
        return False
    text = fetched_at[:-1] + "+00:00" if fetched_at.endswith("Z") else fetched_at
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return False
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    age = (datetime.now(timezone.utc) - parsed.astimezone(timezone.utc)).total_seconds()
    return 0 <= age <= MODELS_DEV_CACHE_TTL_SECONDS


def _normalise_registry(payload: Any) -> dict[str, Any] | None:
    """把 models.dev 的响应收敛成 ``{provider_id: provider_entry}``。

    线上 ``api.json`` 顶层就是 provider 映射（``{"google": {"models": ...}}``）；
    有些镜像/旧版会包一层 ``{"providers": {...}}``。两种都接受，其它一律当失败——
    **绝不把坏数据当空注册表静默成功**。
    """

    if not isinstance(payload, Mapping) or not payload:
        return None
    wrapped = payload.get("providers")
    candidates = wrapped if isinstance(wrapped, Mapping) else payload
    providers = {
        str(key): value
        for key, value in candidates.items()
        if isinstance(value, Mapping)
    }
    if not providers:
        return None
    if not any(isinstance(value.get("models"), Mapping) for value in providers.values()):
        return None
    return providers


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def fetch_models_dev(
    *,
    paths: AppPaths | str | os.PathLike[str] | None = None,
    force: bool = False,
    timeout: float = 20.0,
) -> ModelsDevResult:
    """拉 ``models.dev/api.json`` 并缓存原始 JSON（带 ``fetched_at``）。

    失败（5xx / 超时 / JSON 非法 / 不是 provider 注册表）返回 ``data=None`` 并说明原因，
    **不写坏缓存、不写目录**。缓存 4 小时内视为新鲜，``force`` 可绕过。
    """

    cache = _cache_path(paths)
    if not force:
        data, fetched_at, ok = _parse_cache(cache)
        if ok and _cache_is_fresh(fetched_at):
            return ModelsDevResult(data=data, cached=True, fetched_at=fetched_at)

    url = os.environ.get("KOVEN_MODELS_DEV_URL", "").strip() or MODELS_DEV_URL
    try:
        payload = _http_get_json(url, timeout=timeout)
    except RuntimeError as exc:
        return ModelsDevResult(error=f"models.dev：{exc}")
    if not _normalise_registry(payload):
        return ModelsDevResult(error="models.dev：返回内容不是 provider 注册表，按失败处理")
    fetched_at = _now_iso()
    with _CACHE_WRITE_LOCK:
        try:
            _atomic_write_json(
                cache,
                {"url": url, "fetched_at": fetched_at, "data": payload},
            )
        except OSError:
            # 缓存写不进去不影响本次使用，但也不能谎称已落盘。
            pass
    return ModelsDevResult(data=dict(payload), fetched_at=fetched_at)


def _models_dev_id_for(provider_id: str) -> str:
    return PROVIDER_ALIASES.get(str(provider_id or "").strip(), "")


def models_dev_entries(
    registry: Mapping[str, Any] | None,
    target: ProviderTarget,
) -> tuple[list[dict[str, Any]], str]:
    """把注册表里该 provider 的全部模型转成目录条目；匹配不到返回空 + 原因。"""

    providers = _normalise_registry(registry)
    if providers is None:
        return [], "models.dev 数据不可用"
    mdev_id = _models_dev_id_for(target.id)
    if not mdev_id:
        return [], f"{target.id} 没有 models.dev 别名"
    provider = providers.get(mdev_id)
    if not isinstance(provider, Mapping):
        return [], f"models.dev 没有 provider {mdev_id}"
    models = provider.get("models")
    if not isinstance(models, Mapping):
        return [], f"models.dev 的 {mdev_id} 没有 models 表"
    entries: list[dict[str, Any]] = []
    for model_id, model_entry in models.items():
        if not isinstance(model_entry, Mapping):
            continue
        limit = model_entry.get("limit")
        if not isinstance(limit, Mapping):
            continue
        context = _as_positive_int(limit.get("context"))
        if not context:
            # context=0 / 缺失一律视为无效（Hermes 同规则），不写脏数据。
            continue
        name = str(model_entry.get("id") or model_id).strip()
        if not name:
            continue
        entries.append(
            {
                "provider_id": target.id,
                "model": name,
                "base_url": target.base_url,
                "context_window": context,
                "max_output": _as_positive_int(limit.get("output")),
            }
        )
    if not entries:
        return [], f"models.dev 的 {mdev_id} 没有有效窗口数据"
    return entries, ""


# ---------------------------------------------------------------------------
# 刷新编排
# ---------------------------------------------------------------------------

REFRESH_SOURCES: tuple[str, ...] = ("endpoint", "models-dev", "all")


def refresh(
    targets: Iterable[ProviderTarget],
    source: str = "all",
    *,
    paths: AppPaths | str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """按来源采集并写入目录；返回每个 provider / 来源的真实结果。

    ``source``：``endpoint`` / ``models-dev`` / ``all``。失败原因原样带回，
    不把「没拉到」说成「更新 0 条成功」。
    """

    if source not in REFRESH_SOURCES:
        raise ValueError(f"未知刷新来源 {source!r}（允许：{', '.join(REFRESH_SOURCES)}）")
    target_list = list(targets)
    want_endpoint = source in ("endpoint", "all")
    want_models_dev = source in ("models-dev", "all")

    dev_result: ModelsDevResult | None = None
    if want_models_dev:
        dev_result = fetch_models_dev(paths=paths)

    reports: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    updated_total = 0
    models_dev_written = 0

    for target in target_list:
        provider_updated = 0
        provider_errors: list[str] = []
        provider_notes: list[str] = []

        if want_endpoint:
            result = fetch_endpoint(target)
            if result.error:
                provider_errors.append(result.error)
                errors.append({"provider": target.id, "source": "endpoint", "reason": result.error})
            elif result.entries:
                written = model_catalog.upsert_many(result.entries, "endpoint", paths=paths)
                provider_updated += written
            if result.note:
                provider_notes.append(result.note)

        if want_models_dev and dev_result is not None:
            if dev_result.error:
                # 顶层来源错误只报一次，避免每个 provider 重复刷屏。
                pass
            elif dev_result.data is not None:
                entries, note = models_dev_entries(dev_result.data, target)
                if entries:
                    written = model_catalog.upsert_many(entries, "models_dev", paths=paths)
                    provider_updated += written
                    models_dev_written += written
                if note:
                    provider_notes.append(note)

        updated_total += provider_updated
        reports.append(
            {
                "id": target.id,
                "updated": provider_updated,
                "errors": provider_errors,
                "notes": provider_notes,
            }
        )

    sources: list[dict[str, Any]] = []
    if want_models_dev and dev_result is not None:
        sources.append(
            {
                "source": "models-dev",
                "updated": models_dev_written,
                "error": dev_result.error,
                "cached": dev_result.cached,
                "fetched_at": dev_result.fetched_at,
            }
        )
        if dev_result.error:
            errors.append({"provider": "", "source": "models-dev", "reason": dev_result.error})

    return {
        "updated": updated_total,
        "providers": reports,
        "sources": sources,
        "errors": errors,
    }
