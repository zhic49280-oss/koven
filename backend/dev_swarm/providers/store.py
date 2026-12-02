"""providers.json + DPAPI 的供应商配置仓库（05 P3-02 第 6 项）。

元数据（id/type/base_url/models/enabled/fallback）写 ``config/providers.json``，
API Key 只进 :class:`SecretVault`（``cred:provider:<id>``）。REST 层永远拿不到明文，
只能看到 ``has_key``。
"""

from __future__ import annotations

import re
from typing import Any, Mapping

from ..storage.config_store import ConfigStore
from ..storage.paths import AppPaths
from .types import ProviderConfig
from .vault import SecretVault, create_default_vault

__all__ = ["ProviderStore", "ProviderStoreError", "PROVIDER_TYPES"]

PROVIDER_TYPES = ("openai", "anthropic", "gemini")
_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


class ProviderStoreError(ValueError):
    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


class ProviderStore:
    filename = "providers.json"

    def __init__(self, paths: AppPaths | None = None, vault: SecretVault | None = None) -> None:
        self.paths = paths or AppPaths()
        self.config = ConfigStore(self.paths)
        self.vault = vault or create_default_vault(self.paths)

    # ---- 内部 --------------------------------------------------------
    def _load(self) -> list[dict[str, Any]]:
        raw = self.config.read(self.filename)
        items = raw.get("providers")
        if not isinstance(items, list):
            return []
        return [dict(item) for item in items if isinstance(item, Mapping) and item.get("id")]

    def _save(self, items: list[dict[str, Any]]) -> None:
        self.config.write(self.filename, {"providers": items})

    def configs(self) -> list[ProviderConfig]:
        return [ProviderConfig.from_dict(item) for item in self._load()]

    def get(self, provider_id: str) -> ProviderConfig:
        for item in self._load():
            if str(item.get("id")) == provider_id:
                return ProviderConfig.from_dict(item)
        raise ProviderStoreError("PROVIDER_NOT_FOUND", f"供应商 {provider_id} 不存在", 404)

    def has_key(self, provider_id: str) -> bool:
        try:
            return self.vault.has(f"cred:provider:{provider_id}")
        except Exception:
            return False

    @staticmethod
    def _validate(payload: Mapping[str, Any], *, existing: str = "") -> dict[str, Any]:
        provider_id = str(payload.get("id") or existing or "").strip()
        if not _ID_PATTERN.match(provider_id):
            raise ProviderStoreError("INVALID_PROVIDER_ID", "id 只能是字母/数字/._-，长度 1-64")
        kind = str(payload.get("type") or "").strip().lower()
        if kind not in PROVIDER_TYPES:
            raise ProviderStoreError("INVALID_PROVIDER_TYPE", f"type 必须是 {PROVIDER_TYPES}")
        base_url = str(payload.get("base_url") or "").strip()
        if base_url and not base_url.startswith(("http://", "https://")):
            raise ProviderStoreError("INVALID_BASE_URL", "base_url 必须是 http(s) 地址")
        models = payload.get("models") or []
        if isinstance(models, str):
            models = [item.strip() for item in models.split(",") if item.strip()]
        record: dict[str, Any] = {
            "id": provider_id,
            "name": str(payload.get("name") or provider_id),
            "type": kind,
            "base_url": base_url,
            "default_model": str(payload.get("default_model") or ""),
            "models": [str(item) for item in models],
            "enabled": bool(payload.get("enabled", True)),
            "fallback_provider_id": str(payload.get("fallback_provider_id") or ""),
            "fallback_model": str(payload.get("fallback_model") or ""),
            "timeout_s": float(payload.get("timeout_s") or 120.0),
        }
        for rate_key in ("input_rate", "output_rate"):
            if payload.get(rate_key) is not None:
                record[rate_key] = float(payload[rate_key])
        return record

    def create(self, payload: Mapping[str, Any], api_key: str | None = None) -> dict[str, Any]:
        record = self._validate(payload)
        items = self._load()
        if any(str(item.get("id")) == record["id"] for item in items):
            raise ProviderStoreError("PROVIDER_EXISTS", f"供应商 {record['id']} 已存在", 409)
        items.append(record)
        self._save(items)
        if api_key:
            self.vault.set(f"cred:provider:{record['id']}", api_key)
        return self.public(record)

    def update(self, provider_id: str, payload: Mapping[str, Any], api_key: str | None = None) -> dict[str, Any]:
        current = self.get(provider_id)
        merged = current.as_public_dict()
        for key, value in payload.items():
            if key != "id" and value is not None:
                merged[key] = value
        record = self._validate(merged, existing=provider_id)
        if api_key:
            self.vault.set(f"cred:provider:{provider_id}", api_key)
        items = self._load()
        replaced = [item for item in items if str(item.get("id")) != provider_id]
        order = [i for i, item in enumerate(items) if str(item.get("id")) == provider_id]
        position = order[0] if order else len(replaced)
        replaced.insert(position, record)
        self._save(replaced)
        return self.public(record)

    def delete(self, provider_id: str) -> bool:
        items = self._load()
        kept = [item for item in items if str(item.get("id")) != provider_id]
        if len(kept) == len(items):
            raise ProviderStoreError("PROVIDER_NOT_FOUND", f"供应商 {provider_id} 不存在", 404)
        self._save(kept)
        try:
            self.vault.delete(f"cred:provider:{provider_id}")
        except Exception:
            pass
        return True

    def public(self, record: Mapping[str, Any]) -> dict[str, Any]:
        provider_id = str(record.get("id") or "")
        data = ProviderConfig.from_dict(record).as_public_dict()
        data["has_key"] = self.has_key(provider_id)
        return data

    def list(self) -> list[dict[str, Any]]:
        return [self.public(item) for item in self._load()]
