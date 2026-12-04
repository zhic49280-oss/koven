"""密钥中心服务：目录 + DPAPI 保险库 + 连通性测试的统一入口（08 §2.3）。

职责边界：

- **只吐掩码**：``status()`` 返回的每一项只有 ``{id, configured, masked}``，
  明文只在内存里从保险库流向 :mod:`koven.secrets.probe`，既不进响应也不进日志；
- **写入即加密**：写路径全部委托 :class:`providers.vault.SecretVault`（DPAPI，
  ``CRYPTPROTECT_UI_FORBIDDEN``），本模块不碰任何加密细节；
- **未知 id 一律拒绝**：只能写目录里登记过的 ``ref``，防止任意键名进库。

分层：``secrets``（第 1 层）→ ``providers`` / ``storage``（同为第 1 层）。
"""

from __future__ import annotations

import threading
from typing import Any, Final

import httpx

from ..providers.vault import SecretVault, mask_secret
from .catalog import CatalogEntry, CatalogError, load_catalog
from .probe import ProbeOutcome, probe_secret

__all__ = ["MAX_SECRET_LEN", "SecretService", "SecretServiceError"]

#: 单条密钥上限：API Key 不可能这么长，防止误粘贴整份文件。
MAX_SECRET_LEN: Final[int] = 8_192


class SecretServiceError(ValueError):
    """带稳定 ``code`` / ``status_code`` 的领域错误（API 层直接映射）。"""

    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


class SecretService:
    """密钥中心的同步门面（网络测试是 async 方法）。"""

    def __init__(
        self,
        vault: SecretVault,
        entries: list[CatalogEntry] | None = None,
        *,
        catalog_file: str | None = None,
    ) -> None:
        self.vault = vault
        try:
            self._entries = list(entries) if entries is not None else load_catalog(catalog_file)
        except CatalogError as exc:
            raise SecretServiceError("SECRETS_CATALOG_INVALID", str(exc), 500) from exc
        self._by_id = {entry.id: entry for entry in self._entries}
        self._lock = threading.RLock()

    # ---- 目录 ---------------------------------------------------------
    def entries(self) -> list[CatalogEntry]:
        return list(self._entries)

    def entry(self, secret_id: str) -> CatalogEntry:
        try:
            return self._by_id[secret_id]
        except KeyError as exc:
            raise SecretServiceError(
                "SECRET_NOT_FOUND", f"未知密钥：{secret_id}", 404
            ) from exc

    def public_catalog(self) -> list[dict[str, Any]]:
        """目录元数据（名称/分类/文档地址/测试方式），**不含任何密钥**。"""
        return [entry.to_dict() for entry in self._entries]

    # ---- 状态 ---------------------------------------------------------
    def _configured(self, entry: CatalogEntry) -> bool:
        try:
            return bool(self.vault.has(entry.ref))
        except Exception:
            return False

    def _masked(self, entry: CatalogEntry) -> str:
        try:
            return mask_secret(self.vault.get(entry.ref))
        except Exception:
            # 已配置但解不开（换用户/损坏）：不抛给 UI，也不假装有值。
            return ""

    def status_of(self, secret_id: str) -> dict[str, Any]:
        entry = self.entry(secret_id)
        return {
            "id": entry.id,
            "configured": self._configured(entry),
            "masked": self._masked(entry),
            # 静态能力标签随状态一起下发：界面「能力」列不用再猜服务能做什么。
            "capabilities": list(entry.capabilities),
        }

    def status(self) -> list[dict[str, Any]]:
        """``GET /secrets`` 的数据：只有 id / configured / masked / capabilities。"""
        return [self.status_of(entry.id) for entry in self._entries]

    # ---- 写 -----------------------------------------------------------
    @staticmethod
    def _clean_value(value: object) -> str:
        if not isinstance(value, str):
            raise SecretServiceError("INVALID_SECRET_VALUE", "密钥值必须是字符串", 400)
        # 只去掉粘贴带进来的换行/首尾空白，中间字符一律保持原样。
        cleaned = value.strip()
        if not cleaned:
            raise SecretServiceError("EMPTY_SECRET", "密钥值不能为空", 400)
        if len(cleaned) > MAX_SECRET_LEN:
            raise SecretServiceError(
                "SECRET_TOO_LONG", f"密钥值过长（>{MAX_SECRET_LEN} 字符）", 400
            )
        if any(ch in cleaned for ch in "\r\n\t"):
            raise SecretServiceError("INVALID_SECRET_VALUE", "密钥值不能包含换行/制表符", 400)
        return cleaned

    def set(self, secret_id: str, value: object) -> dict[str, Any]:
        """写入 DPAPI 保险库；返回状态（掩码），**不返回明文**。"""
        entry = self.entry(secret_id)
        if not entry.takes_key:
            raise SecretServiceError(
                "SECRET_NOT_WRITABLE",
                f"「{entry.name}」走订阅或官方 CLI 登录，不接受密钥",
                400,
            )
        cleaned = self._clean_value(value)
        try:
            self.vault.set(entry.ref, cleaned)
        except Exception as exc:
            raise SecretServiceError(
                "SECRET_WRITE_FAILED", f"写入保险库失败：{type(exc).__name__}", 500
            ) from exc
        return {"id": entry.id, "configured": True, "masked": mask_secret(cleaned)}

    def delete(self, secret_id: str) -> bool:
        entry = self.entry(secret_id)
        try:
            return bool(self.vault.delete(entry.ref))
        except Exception as exc:
            raise SecretServiceError(
                "SECRET_DELETE_FAILED", f"删除失败：{type(exc).__name__}", 500
            ) from exc

    # ---- 测试连接 -----------------------------------------------------
    async def test(
        self,
        secret_id: str,
        *,
        client: httpx.AsyncClient | None = None,
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        """发真实请求验证 Key；失败返回真实状态码，``unsupported`` 不联网。"""

        entry = self.entry(secret_id)
        if not entry.supported:
            outcome = ProbeOutcome(
                secret_id=entry.id,
                supported=False,
                ok=False,
                latency_ms=0,
                error_code="UNSUPPORTED",
                message=entry.note or "该密钥没有可验证的连通性端点，测试连接不受支持",
            )
            return self._probe_payload(entry, outcome)
        try:
            secret = self.vault.get(entry.ref)
        except Exception:
            secret = ""
        if not secret:
            outcome = ProbeOutcome(
                secret_id=entry.id,
                supported=True,
                ok=False,
                latency_ms=0,
                error_code="MISSING_KEY",
                message=f"未配置密钥（{entry.ref}）",
            )
            return self._probe_payload(entry, outcome)
        kwargs: dict[str, Any] = {"client": client}
        if timeout_s is not None:
            kwargs["timeout_s"] = timeout_s
        outcome = await probe_secret(entry, secret, **kwargs)
        return self._probe_payload(entry, outcome)

    @staticmethod
    def _probe_payload(entry: CatalogEntry, outcome: ProbeOutcome) -> dict[str, Any]:
        payload = outcome.to_dict()
        payload["name"] = entry.name
        payload["docs_url"] = entry.docs_url
        return payload
