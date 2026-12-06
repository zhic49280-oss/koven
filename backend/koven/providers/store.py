"""providers.json + DPAPI 的供应商配置仓库（05 P3-02 第 6 项）。

元数据（id/type/base_url/models/enabled/fallback）写 ``config/providers.json``，
API Key 只进 :class:`SecretVault`（``cred:provider:<id>``）。REST 层永远拿不到明文，
只能看到 ``has_key``。
"""

from __future__ import annotations

import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Mapping

from ..storage.config_store import ConfigStore
from ..storage.dotenv import parse_with_warnings
from ..storage.paths import AppPaths
from .cli_agent import CLI_IDS
from .codex import CODEX_PROVIDER_TYPE, is_logged_in as codex_is_logged_in
from .types import CREDENTIAL_KINDS, ProviderConfig, normalize_credential_kind
from .vault import InvalidCredentialRef, SecretVault, create_default_vault, validate_ref

__all__ = ["ProviderStore", "ProviderStoreError", "PROVIDER_TYPES"]

#: 支持的协议族；``openai_compatible`` 覆盖 DeepSeek / 小米 / Moonshot / vLLM / Ollama。
#: ``cli_agent`` 是本机 CLI 单轮后端（B-D8a）：无 base_url、无 API Key、无工具。
#: ``cli_worker`` 是本机 CLI 卡片执行器（B-D8b）：只能跑卡片，不能当对话模型。
#: ``codex_responses`` 是 ChatGPT 订阅（Codex Responses 端点）：凭据来自本机
#: ``codex login`` 的 ``auth.json``（只读），不是 API Key、也不是 CLI 单轮。
PROVIDER_TYPES = (
    "openai",
    "anthropic",
    "gemini",
    "openai_compatible",
    "cli_agent",
    "cli_worker",
    CODEX_PROVIDER_TYPE,
)
#: 需要 ``cli_id`` 的本机 CLI 类型。
_CLI_PROVIDER_TYPES = ("cli_agent", "cli_worker")
_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")

#: ``record_test`` 的进程内写锁：REST 每个请求都新建 ``ProviderStore``（各自一把
#: ``ConfigStore`` 锁），只有模块级锁能让并发的「读-改-写」互斥。
_TEST_WRITE_LOCK = threading.Lock()

#: 改动这些字段后，上一次连接测试的结论就不再可信，``update`` 会清掉 ``last_test``。
_TEST_INVALIDATING_FIELDS = (
    "type",
    "base_url",
    "default_model",
    "models",
    "extra_headers",
    "credential_kind",
    "credential_ref",
    "cli_id",
)


def _unset_env_file_var(path: Path, name: str) -> bool:
    """从 ``.env`` 里删掉一行 ``NAME=...``（含 ``export`` 前缀）；删了返回 True。"""

    try:
        if not path.is_file():
            return False
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return False
    pattern = re.compile(rf"^\s*(export\s+)?{re.escape(name)}\s*=")
    kept = [line for line in lines if not pattern.match(line)]
    if len(kept) == len(lines):
        return False
    try:
        path.write_text(chr(10).join(kept) + (chr(10) if kept else ""), encoding="utf-8", newline=chr(10))
    except OSError:
        return False
    return True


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

    def _ref_for(self, provider_id: str) -> str:
        """该供应商的保险库引用：显式 ``credential_ref`` 优先，否则按 id 推导。"""

        for item in self._load():
            if str(item.get("id")) == provider_id:
                return self._record_ref(item)
        return f"cred:provider:{provider_id}"

    @staticmethod
    def _env_var(provider_id: str) -> str:
        """该供应商回退读取的环境变量名（与 :mod:`providers.gateway` 保持一致）。"""

        return f"{provider_id.upper().replace('-', '_')}_API_KEY"

    def key_source(self, provider_id: str) -> str:
        """密钥的实际来源：``'vault'`` / ``'env'`` / ``''``（永不返回值本体）。

        保险库优先：两边都有时，网关实际用的是保险库里的密钥，所以来源报 ``vault``。
        """

        try:
            if self.vault.has(self._ref_for(provider_id)):
                return "vault"
        except Exception:
            pass
        if os.environ.get(self._env_var(provider_id), "").strip():
            return "env"
        return ""

    def _dotenv_keys(self) -> set[str]:
        """``<home>/.env`` 里有非空值键名集合（只读文本，不返回值）。"""

        target = self.paths.root / ".env"
        try:
            text = target.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return set()
        try:
            values, _warnings = parse_with_warnings(text)
        except Exception:  # noqa: BLE001 - 坏 .env 不应影响只读状态接口
            return set()
        return {str(name).upper() for name, value in values.items() if str(value).strip()}

    def _key_pending_allowlist(self, provider_id: str) -> bool:
        """``.env`` 已写该键、但键名不在注入白名单里（当前不会生效）。"""

        env_name = self._env_var(provider_id)
        if os.environ.get(env_name, "").strip():
            return False
        if env_name not in self._dotenv_keys():
            return False
        try:
            from ..storage.bootstrap import env_allowlist  # noqa: PLC0415 - 避免启动期重量级依赖

            allowed = env_allowlist()
        except Exception:  # noqa: BLE001 - 白名单推导失败时退回静态名单
            from ..storage.bootstrap import STATIC_ENV_ALLOWLIST

            allowed = STATIC_ENV_ALLOWLIST
        return env_name not in allowed

    def has_key(self, provider_id: str) -> bool:
        return bool(self.key_source(provider_id))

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
        if kind == "openai_compatible" and not base_url:
            # 自定义端点型必须自带 base_url，否则请求无处可发。
            raise ProviderStoreError(
                "INVALID_BASE_URL", "openai_compatible 类型必须提供 base_url"
            )
        cli_id = str(payload.get("cli_id") or "").strip().lower()
        if kind in _CLI_PROVIDER_TYPES:
            if cli_id not in CLI_IDS:
                raise ProviderStoreError(
                    "INVALID_CLI_ID", f"{kind} 的 cli_id 必须是 {CLI_IDS}"
                )
            if base_url:
                raise ProviderStoreError(
                    "INVALID_BASE_URL", f"{kind} 走本机进程，不应配置 base_url"
                )
        else:
            cli_id = ""
        credential_kind = str(payload.get("credential_kind") or "").strip().lower()
        if not credential_kind:
            # Codex 订阅默认「复用官方 CLI 登录态」；其余类型仍是 API Key。
            credential_kind = "oauth_cli_import" if kind == CODEX_PROVIDER_TYPE else "api_key"
        if credential_kind not in CREDENTIAL_KINDS:
            raise ProviderStoreError(
                "INVALID_CREDENTIAL_KIND", f"credential_kind 必须是 {CREDENTIAL_KINDS}"
            )
        credential_ref = str(payload.get("credential_ref") or "").strip()
        if credential_ref:
            try:
                validate_ref(credential_ref)
            except InvalidCredentialRef as exc:
                raise ProviderStoreError(
                    "INVALID_CREDENTIAL_REF", f"credential_ref 非法：{credential_ref}"
                ) from exc
        models = payload.get("models") or []
        if isinstance(models, str):
            models = [item.strip() for item in models.split(",") if item.strip()]
        headers_raw = payload.get("extra_headers") or {}
        extra_headers = (
            {str(key): str(value) for key, value in headers_raw.items()}
            if isinstance(headers_raw, Mapping)
            else {}
        )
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
            "extra_headers": extra_headers,
            "credential_kind": normalize_credential_kind(credential_kind),
            "credential_ref": credential_ref,
            "cli_id": cli_id,
            # CLI 自带搜索不是 Koven 工具：这里永远是 False（请求里写 true 也忽略）。
            "native_search": False,
        }
        models_source = str(payload.get("models_source") or "").strip()
        if kind in _CLI_PROVIDER_TYPES and models_source:
            record["models_source"] = models_source
        for rate_key in ("input_rate", "output_rate"):
            if payload.get(rate_key) is not None:
                record[rate_key] = float(payload[rate_key])
        return record

    @staticmethod
    def _record_ref(record: Mapping[str, Any]) -> str:
        """记录的保险库引用（显式 ``credential_ref`` 优先，否则按 id 推导）。"""

        ref = str(record.get("credential_ref") or "").strip()
        if ref:
            try:
                return validate_ref(ref)
            except InvalidCredentialRef:
                pass
        return f"cred:provider:{record['id']}"

    def create(self, payload: Mapping[str, Any], api_key: str | None = None) -> dict[str, Any]:
        record = self._validate(payload)
        items = self._load()
        if any(str(item.get("id")) == record["id"] for item in items):
            raise ProviderStoreError("PROVIDER_EXISTS", f"供应商 {record['id']} 已存在", 409)
        items.append(record)
        self._save(items)
        if api_key:
            self.vault.set(self._record_ref(record), api_key)
        return self.public(record)

    def update(self, provider_id: str, payload: Mapping[str, Any], api_key: str | None = None) -> dict[str, Any]:
        current = self.get(provider_id)
        previous_ref = current.vault_ref
        merged = current.as_public_dict()
        for key, value in payload.items():
            if key != "id" and value is not None:
                # 更新本机 CLI 类型时前端不带 cli_id 不应把已选 CLI 清空（校验会 400）。
                if key == "cli_id" and not str(value or "").strip():
                    continue
                merged[key] = value
        record = self._validate(merged, existing=provider_id)
        if current.last_test is not None and all(
            getattr(current, field) == record.get(field) for field in _TEST_INVALIDATING_FIELDS
        ):
            # 只改了名称/启用状态等：连接参数没变，旧测试结论仍有效，保留。
            record["last_test"] = dict(current.last_test)
        new_ref = self._record_ref(record)
        if api_key:
            self.vault.set(new_ref, api_key)
        if api_key and previous_ref != new_ref:
            # 引用改了：旧引用里的密文不能留成孤儿。
            try:
                self.vault.delete(previous_ref)
            except Exception:
                pass
        items = self._load()
        replaced = [item for item in items if str(item.get("id")) != provider_id]
        order = [i for i, item in enumerate(items) if str(item.get("id")) == provider_id]
        position = order[0] if order else len(replaced)
        replaced.insert(position, record)
        self._save(replaced)
        return self.public(record)

    def clear_key(self, provider_id: str) -> dict[str, Any]:
        """删掉某个供应商的密钥：保险库密文 + ``<home>/.env`` 里的 ``<ID>_API_KEY``。

        两处都清的原因：环境变量是 ``koven setup`` 迁移进来的既有密钥来源，
        只删保险库的话 ``has_key`` 仍会因为 env 存在而报「已配置」，用户会以为没删掉。
        """

        ref = self._ref_for(provider_id)
        removed_vault = False
        try:
            if self.vault.has(ref):
                self.vault.delete(ref)
                removed_vault = True
        except Exception:
            removed_vault = False
        env_name = self._env_var(provider_id)
        removed_env = _unset_env_file_var(self.paths.root / ".env", env_name)
        os.environ.pop(env_name, None)
        return {"vault": removed_vault, "env": removed_env}

    def delete(self, provider_id: str) -> bool:
        items = self._load()
        kept = [item for item in items if str(item.get("id")) != provider_id]
        if len(kept) == len(items):
            raise ProviderStoreError("PROVIDER_NOT_FOUND", f"供应商 {provider_id} 不存在", 404)
        ref = self._ref_for(provider_id)
        self._save(kept)
        try:
            self.vault.delete(ref)
        except Exception:
            pass
        return True

    def record_test(
        self,
        provider_id: str,
        *,
        ok: bool,
        latency_ms: int,
        code: str = "",
        model: str = "",
    ) -> dict[str, Any]:
        """把一次真实连接测试的结论写进 ``providers.json`` 对应记录。

        只在目标记录上追加/覆盖 ``last_test``，其它字段与顺序原样保留；写入走
        ``ConfigStore.update``（锁内读-改-写 + 原子替换），不会留下半截 JSON。
        记录不存在时抛 ``PROVIDER_NOT_FOUND``（与 :meth:`get` 一致）。

        返回写入的 ``last_test`` 结构（**不含任何密钥**）。
        """

        entry: dict[str, Any] = {
            "at": int(time.time()),
            "latency_ms": max(0, int(latency_ms)),
            "ok": bool(ok),
            "code": str(code or ""),
            "model": str(model or ""),
        }

        def mutate(raw: dict[str, Any]) -> dict[str, Any]:
            items = raw.get("providers")
            if not isinstance(items, list):
                raise ProviderStoreError(
                    "PROVIDER_NOT_FOUND", f"供应商 {provider_id} 不存在", 404
                )
            for item in items:
                if isinstance(item, dict) and str(item.get("id")) == provider_id:
                    # 追加在末尾：既有键的顺序不动。
                    item["last_test"] = dict(entry)
                    return raw
            raise ProviderStoreError("PROVIDER_NOT_FOUND", f"供应商 {provider_id} 不存在", 404)

        with _TEST_WRITE_LOCK:
            self.config.update(self.filename, mutate)
        return dict(entry)

    def public(self, record: Mapping[str, Any]) -> dict[str, Any]:
        provider_id = str(record.get("id") or "")
        data = ProviderConfig.from_dict(record).as_public_dict()
        source = self.key_source(provider_id)
        data["has_key"] = bool(source)
        if not source and str(data.get("type") or "") == CODEX_PROVIDER_TYPE:
            # Codex 订阅的凭据来自本机 codex login 的 auth.json（只读）：有登录态
            # 就算「有可用凭据」。``key_source`` 不新增取值（前端只认 vault/env），
            # 所以这里只影响 has_key，绝不谎报来源。
            data["has_key"] = codex_is_logged_in()
        # vault / env / '': tell the UI where the key comes from, never the value.
        data["key_source"] = source
        # .env has this key name but it is not allowlisted yet, so it is inert.
        data["key_pending_allowlist"] = (
            False if source else self._key_pending_allowlist(provider_id)
        )
        return data

    def list(self) -> list[dict[str, Any]]:
        return [self.public(item) for item in self._load()]
