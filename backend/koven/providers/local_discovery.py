"""Auto-discovery for keyless local model servers (LM Studio, Ollama, vLLM, etc.).

Layer 1 (``providers``): probes loopback ``/models`` endpoints without an
``Authorization`` header and registers or refreshes responding providers in
:class:`~koven.providers.store.ProviderStore`.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import httpx

from .presets import ProviderPreset, load_presets
from .store import ProviderStore, ProviderStoreError
from .types import ProviderConfig

__all__ = ["discover_local_providers", "fetch_local_models"]

_PLACEHOLDER_MODEL = "local-model"
_LOCAL_PROTOCOLS = frozenset({"openai", "openai_compat", "openai_compatible"})
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _normalize_base_url(base_url: str) -> str:
    return base_url.strip().rstrip("/").lower()


def _is_loopback_http(base_url: str) -> bool:
    try:
        parsed = urlparse(base_url.strip())
    except ValueError:
        return False
    return parsed.scheme in {"http", "https"} and (parsed.hostname or "").lower() in _LOOPBACK_HOSTS


def _extract_model_ids(payload: Any) -> list[str]:
    if not isinstance(payload, Mapping):
        return []
    items = payload.get("data")
    if items is None:
        items = payload.get("models")
    if not isinstance(items, list):
        return []
    seen: set[str] = set()
    names: list[str] = []
    for item in items:
        if isinstance(item, Mapping):
            raw = str(item.get("id") or item.get("name") or "").strip()
        elif isinstance(item, str):
            raw = item.strip()
        else:
            raw = ""
        if raw.startswith("models/"):
            raw = raw.split("/", 1)[1].strip()
        if raw and raw not in seen:
            seen.add(raw)
            names.append(raw)
    return names


def fetch_local_models(
    base_url: str,
    *,
    timeout: float = 0.8,
    client: httpx.Client | None = None,
) -> list[str]:
    """Probe a keyless ``<base_url>/models`` endpoint and return model IDs (empty on failure)."""

    cleaned = base_url.strip().rstrip("/")
    if not cleaned:
        return []
    url = f"{cleaned}/models"
    headers = {"Accept": "application/json"}
    try:
        if client is None:
            with httpx.Client(timeout=timeout) as http:
                response = http.get(url, headers=headers)
        else:
            response = client.get(url, headers=headers, timeout=timeout)
        if response.status_code >= 400:
            return []
        return _extract_model_ids(response.json())
    except (httpx.HTTPError, ValueError, TypeError, OSError):
        return []


@dataclass(frozen=True, slots=True)
class _DiscoveryTarget:
    norm_url: str
    base_url: str
    preset: ProviderPreset | None
    existing: ProviderConfig | None


def _build_targets(
    existing_configs: list[ProviderConfig],
    presets: tuple[ProviderPreset, ...],
) -> list[_DiscoveryTarget]:
    by_id: dict[str, ProviderConfig] = {cfg.id: cfg for cfg in existing_configs}
    by_url: dict[str, ProviderConfig] = {
        _normalize_base_url(cfg.base_url): cfg
        for cfg in existing_configs
        if cfg.base_url.strip()
    }

    targets: list[_DiscoveryTarget] = []
    seen_urls: set[str] = set()

    for preset in presets:
        if not preset.local or not preset.base_url:
            continue
        norm_url = _normalize_base_url(preset.base_url)
        existing = by_url.get(norm_url) or by_id.get(preset.id)
        if existing is not None:
            existing_norm = _normalize_base_url(existing.base_url) or norm_url
            if existing_norm in seen_urls:
                continue
            seen_urls.add(existing_norm)
            targets.append(
                _DiscoveryTarget(
                    norm_url=existing_norm,
                    base_url=existing.base_url.strip().rstrip("/") or preset.base_url,
                    preset=preset,
                    existing=existing,
                )
            )
            continue
        if norm_url in seen_urls:
            continue
        seen_urls.add(norm_url)
        targets.append(
            _DiscoveryTarget(
                norm_url=norm_url,
                base_url=preset.base_url,
                preset=preset,
                existing=None,
            )
        )

    for cfg in existing_configs:
        if cfg.type not in _LOCAL_PROTOCOLS or not _is_loopback_http(cfg.base_url):
            continue
        norm_url = _normalize_base_url(cfg.base_url)
        if not norm_url or norm_url in seen_urls:
            continue
        seen_urls.add(norm_url)
        targets.append(
            _DiscoveryTarget(
                norm_url=norm_url,
                base_url=cfg.base_url.strip().rstrip("/"),
                preset=None,
                existing=cfg,
            )
        )

    return targets


def discover_local_providers(
    store: ProviderStore | None = None,
    *,
    timeout: float = 0.8,
    fetcher: Callable[[str], list[str]] | None = None,
) -> list[dict[str, Any]]:
    """Concurrently probe local model servers and create/update keyless providers in ``store``."""

    active_store = store or ProviderStore()
    existing_configs = active_store.configs()
    catalog = load_presets()
    targets = _build_targets(existing_configs, catalog.presets)
    if not targets:
        return []

    probe_fn = fetcher or (lambda url: fetch_local_models(url, timeout=timeout))
    with ThreadPoolExecutor(max_workers=min(8, len(targets))) as pool:
        fetched = list(pool.map(lambda target: probe_fn(target.base_url), targets))

    results: list[dict[str, Any]] = []
    for target, live_models in zip(targets, fetched):
        cleaned_live = [m for m in dict.fromkeys(str(m).strip() for m in live_models) if m]
        if not cleaned_live:
            continue

        if target.existing is not None:
            current = target.existing
            kept = [m for m in current.models if m != _PLACEHOLDER_MODEL]
            merged = list(dict.fromkeys([*kept, *cleaned_live]))
            next_default = current.default_model.strip()
            if not next_default or next_default == _PLACEHOLDER_MODEL:
                next_default = cleaned_live[0]
            if merged != current.models or next_default != current.default_model:
                try:
                    active_store.update(
                        current.id,
                        {"models": merged, "default_model": next_default},
                    )
                except ProviderStoreError:
                    continue
            results.append(
                {
                    "id": current.id,
                    "name": current.name or current.id,
                    "base_url": current.base_url,
                    "models": merged,
                    "created": False,
                }
            )
            continue

        preset = target.preset
        if preset is None:
            continue
        payload = {
            "id": preset.id,
            "name": preset.name,
            "type": preset.protocol,
            "base_url": target.base_url,
            "default_model": cleaned_live[0],
            "models": cleaned_live,
            "enabled": True,
            "extra_headers": {},
        }
        try:
            active_store.create(payload, None)
        except ProviderStoreError:
            continue
        results.append(
            {
                "id": preset.id,
                "name": preset.name,
                "base_url": target.base_url,
                "models": cleaned_live,
                "created": True,
            }
        )

    return results
