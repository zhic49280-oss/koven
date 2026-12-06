"""Nous Tool Gateway 客户端（搜索 / 正文提取 / 生图，订阅托管通道）。

背景（与 Hermes 对齐，只读参考其 ``tools/managed_tool_gateway.py`` 与
``plugins/web/*/provider.py``）：Nous 订阅账号可以把 Perplexity 搜索、Firecrawl
抓取、FAL 生图交给 Nous 的托管网关执行，客户端只需要带 **本账号的 OAuth
access token**：

* 搜索：``POST https://perplexity-gateway.nousresearch.com/search``
  （``search_type: "fast"``，对所有 Nous 身份开放，不额外校验付费权益）；
* 提取：``POST https://firecrawl-gateway.nousresearch.com/v1/scrape``
  （与 Firecrawl 官方 ``/v1/scrape`` 同 body，网关替换 origin + 用 Nous token 鉴权）；
* 生图：``POST https://fal-gateway.nousresearch.com/<model_id>``（FAL 队列协议：
  提交 → 轮询 ``status_url`` → ``response_url``），Krea / Portal 两个后端本轮
  **未接线**，状态里如实标 ``supported=false``，请求时返回
  ``MANAGED_BACKEND_UNSUPPORTED``，绝不假装成功。

token 来源：:class:`providers.vault.SecretVault` 的 ``nous:access_token``
（``providers/oauth/registry.py`` 里 ``nous`` spec 的 ``credential_ref``）。
本模块只通过注入的 ``token_reader`` 读，**不**自己碰 DPAPI 文件；可选
``refresher`` 在 401 时刷新一次（API 层绑定到
``providers.oauth.service.refresh_credentials``）。

真正的权益（付费/额度）无法在本地判定：本模块只回答「有没有 token、网关是否
可路由」，请求时网关回 402/403 才映射成 ``MANAGED_NOT_ENTITLED``——这是唯一
诚实的判定点，不猜、不预授权。

分层：``integrations``（第 1 层），只 import ``storage``；providers 的刷新通过
回调注入（避免 integrations ↔ providers 的导入顺序纠缠）。
"""

from __future__ import annotations

import logging
import os
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal, Protocol, runtime_checkable

import httpx

__all__ = [
    "DEFAULT_GATEWAY_DOMAIN",
    "FIRECRAWL_GATEWAY",
    "IMAGE_BACKENDS",
    "IMAGE_MODELS",
    "MANAGED_VENDORS",
    "NOUS_TOKEN_REF",
    "PERPLEXITY_GATEWAY",
    "FAL_GATEWAY",
    "KREA_GATEWAY",
    "PORTAL_BASE",
    "ManagedToolError",
    "NousManagedTools",
    "RouteDecision",
    "TokenReader",
    "decide_route",
    "gateway_origin",
    "managed_ready",
]

_LOGGER: Final = logging.getLogger("koven.integrations.managed_tools")

#: 托管网关共享域名（与 Hermes 的 ``TOOL_GATEWAY_DOMAIN`` 默认值一致）。
DEFAULT_GATEWAY_DOMAIN: Final[str] = "nousresearch.com"
#: 保险库里 Nous access token 的 ref（见 ``providers/oauth/registry.py``）。
NOUS_TOKEN_REF: Final[str] = "nous:access_token"

#: 各 vendor 的网关默认 origin；可用 ``<VENDOR>_GATEWAY_URL`` 覆盖（测试/自建）。 
PERPLEXITY_GATEWAY: Final[str] = "https://perplexity-gateway.nousresearch.com"
FIRECRAWL_GATEWAY: Final[str] = "https://firecrawl-gateway.nousresearch.com"
FAL_GATEWAY: Final[str] = "https://fal-gateway.nousresearch.com"
KREA_GATEWAY: Final[str] = "https://krea-gateway.nousresearch.com"
PORTAL_BASE: Final[str] = "https://portal.nousresearch.com"

#: 已接线的托管 vendor：``perplexity``（搜索）与 ``firecrawl``（搜索 + 提取）。
MANAGED_VENDORS: Final[tuple[str, ...]] = ("perplexity", "firecrawl")

#: 生图后端。``krea`` / ``portal`` 本轮只有状态位，没有实现（请求时明确报未接线）。
IMAGE_BACKENDS: Final[dict[str, dict[str, Any]]] = {
    "fal": {"label": "FAL (Nous 网关)", "supported": True, "gateway": FAL_GATEWAY},
    "krea": {"label": "Krea (Nous 网关)", "supported": False, "gateway": KREA_GATEWAY},
    "portal": {"label": "Nous Portal", "supported": False, "gateway": PORTAL_BASE},
}

#: 生图模型目录：**只收录真实存在于 FAL 的 model id**（与 Hermes 的
#: ``tools/image_generation_catalog.py`` 同名同 id），``backend`` 指明由哪个网关服务。
#: 目录为空时不允许生图（``IMAGE_MODEL_REQUIRED``）；这里绝不编造 id。
IMAGE_MODELS: Final[tuple[dict[str, Any], ...]] = (
    {
        "id": "fal-ai/flux-2/klein/9b",
        "label": "FLUX 2 Klein 9B",
        "backend": "fal",
        "sizes": {"landscape": "landscape_16_9", "square": "square_hd", "portrait": "portrait_16_9"},
    },
    {
        "id": "fal-ai/flux-2-pro",
        "label": "FLUX 2 Pro",
        "backend": "fal",
        "sizes": {"landscape": "landscape_16_9", "square": "square_hd", "portrait": "portrait_16_9"},
    },
    {
        "id": "fal-ai/z-image/turbo",
        "label": "Z-Image Turbo",
        "backend": "fal",
        "sizes": {"landscape": "landscape_16_9", "square": "square_hd", "portrait": "portrait_16_9"},
    },
)

#: 网关 origin 覆盖用的环境变量前缀：``PERPLEXITY_GATEWAY_URL`` 等。
_GATEWAY_ENV_SUFFIX: Final[str] = "_GATEWAY_URL"

_GATEWAY_TIMEOUT_S: Final[float] = 60.0
#: 生图默认模型（目录首项）；目录为空时为空串。
DEFAULT_IMAGE_MODEL: Final[str] = IMAGE_MODELS[0]["id"] if IMAGE_MODELS else ""

Channel = Literal["direct", "managed", "unavailable"]


class TokenReader(Protocol):
    """读取当前 Nous access token（无 token 返回 None/空串）。"""

    def __call__(self) -> str | None: ...


@runtime_checkable
class _Refresher(Protocol):
    async def __call__(self) -> Any: ...


@runtime_checkable
class _Vault(Protocol):
    def has(self, ref: str) -> bool: ...

    def get(self, ref: str) -> str: ...


class ManagedToolError(Exception):
    """托管通道的可预期失败：稳定 ``code`` + 可读 ``message`` + 提示。

    ``http_status`` 是**上游** HTTP 状态（本地无 token 时为 ``None``）；API 层
    ``api_status`` 给出应回给前端的状态码（默认 400）。
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        hint: str = "",
        http_status: int | None = None,
        api_status: int = 400,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
        self.http_status = http_status
        self.api_status = int(api_status)

    def to_detail(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "hint": self.hint,
            "upstream_status": self.http_status,
        }


# ---------------------------------------------------------------------------
# 路由判定（纯函数，可单测）
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RouteDecision:
    """一次「用户自己的 Key 还是订阅网关」的判定结果。"""

    channel: Channel
    backend: str
    reason: str
    vendor: str = ""
    hint: str = ""

    @property
    def usable(self) -> bool:
        return self.channel != "unavailable"

    @property
    def managed(self) -> bool:
        return self.channel == "managed"

    def to_dict(self) -> dict[str, Any]:
        return {
            "backend": self.backend,
            "channel": self.channel,
            "reason": self.reason,
            "vendor": self.vendor,
            "hint": self.hint,
        }


def gateway_origin(vendor: str, env: Mapping[str, str] | None = None) -> str:
    """vendor 网关 origin；``<VENDOR>_GATEWAY_URL`` 可整体覆盖（测试/自建）。"""

    key = str(vendor or "").strip().lower()
    source = os.environ if env is None else env
    override = str(source.get(key.upper().replace("-", "_") + _GATEWAY_ENV_SUFFIX) or "").strip()
    if override:
        return override.rstrip("/")
    defaults = {
        "perplexity": PERPLEXITY_GATEWAY,
        "firecrawl": FIRECRAWL_GATEWAY,
        "fal": FAL_GATEWAY,
        "fal-queue": FAL_GATEWAY,
        "krea": KREA_GATEWAY,
        "portal": PORTAL_BASE,
    }
    base = defaults.get(key)
    if base:
        return base.rstrip("/")
    domain = str(source.get("TOOL_GATEWAY_DOMAIN") or "").strip().strip("/") or DEFAULT_GATEWAY_DOMAIN
    return f"https://{key}-gateway.{domain}"


def decide_route(
    backend: str,
    *,
    user_key: bool,
    managed_ready: bool,
) -> RouteDecision:
    """路由判定：**用户自己的 Key 优先于托管**（与 Hermes 一致）。

    - ``nous``：只能用托管（没有 key 概念），无 token → ``unavailable / NO_TOKEN``；
    - ``firecrawl``：有用户 Key 走官方接口，否则回落到 firecrawl 网关；
    - 其它（``tavily`` / ``exa`` / ``brave``）：只有官方 Key 一条路，网关不代理；
    - ``builtin`` / ``browser``：本地零配置档，永远 ``direct``。
    """

    bid = str(backend or "").strip().lower()
    if bid in ("builtin", "browser"):
        return RouteDecision("direct", bid, "no_key_required")
    if bid == "nous":
        if managed_ready:
            return RouteDecision("managed", bid, "subscription", vendor="perplexity")
        return RouteDecision(
            "unavailable",
            bid,
            "NO_TOKEN",
            vendor="perplexity",
            hint="先在设置里登录 Nous Portal（/api/v1/nous/login/start），或改用自带 Key 的搜索源。",
        )
    if bid == "firecrawl":
        if user_key:
            return RouteDecision("direct", bid, "user_key", vendor="firecrawl")
        if managed_ready:
            return RouteDecision("managed", bid, "user_key_missing", vendor="firecrawl")
        return RouteDecision(
            "unavailable",
            bid,
            "MISSING_KEY",
            vendor="firecrawl",
            hint="填写 Firecrawl API Key，或登录 Nous Portal 使用订阅网关。",
        )
    if bid in ("tavily", "exa", "brave"):
        if user_key:
            return RouteDecision("direct", bid, "user_key")
        return RouteDecision(
            "unavailable",
            bid,
            "MISSING_KEY",
            hint=f"填写 {bid} 的 API Key（Nous 订阅网关不代理该源）。",
        )
    return RouteDecision("unavailable", bid or "unknown", "UNKNOWN_BACKEND")


# ---------------------------------------------------------------------------
# 客户端
# ---------------------------------------------------------------------------


def _request_kwargs(
    method: str, payload: Mapping[str, Any] | None
) -> dict[str, Any]:
    """GET 不带 body；其余按 JSON 发送（httpx 的 ``json=`` 会自动设 Content-Type）。"""

    if str(method).upper() == "GET" or payload is None:
        return {}
    return {"json": dict(payload)}


class NousManagedTools:
    """Nous 订阅托管工具客户端（搜索 / 提取 / 生图）。

    所有 HTTP 调用都可以复用外部传入的 ``httpx.AsyncClient``（路由层/测试的
    ``MockTransport``），未传时才自建并关闭——测试因此不需要真实网络。
    """

    def __init__(
        self,
        *,
        vault: _Vault | None = None,
        token_reader: Callable[[], str | None] | None = None,
        refresher: Callable[[], Awaitable[Any]] | None = None,
        client: httpx.AsyncClient | None = None,
        timeout_s: float = _GATEWAY_TIMEOUT_S,
        sleep: Callable[[float], Awaitable[Any]] | None = None,
        poll_interval_s: float = 1.0,
        max_polls: int = 60,
        environ: Mapping[str, str] | None = None,
    ) -> None:
        self._vault = vault
        self._token_reader = token_reader or self._vault_token
        self._refresher = refresher
        self._client = client
        self._timeout_s = max(1.0, float(timeout_s))
        self._sleep = sleep
        self._poll_interval_s = max(0.0, float(poll_interval_s))
        self._max_polls = max(1, int(max_polls))
        self._environ = environ

    # ---- token -------------------------------------------------------
    def _vault_token(self) -> str | None:
        if self._vault is None:
            return None
        try:
            if not self._vault.has(NOUS_TOKEN_REF):
                return None
            return str(self._vault.get(NOUS_TOKEN_REF) or "").strip() or None
        except Exception:  # DPAPI 解密失败按「没有 token」处理，绝不乐观放行
            _LOGGER.warning("读取 Nous access token 失败（按未登录处理）", exc_info=True)
            return None

    def token(self) -> str | None:
        """当前可用的 access token（只读，不刷新）。"""

        try:
            value = self._token_reader()
        except Exception:
            _LOGGER.warning("token_reader 抛错（按未登录处理）", exc_info=True)
            return None
        text = str(value or "").strip()
        return text or None

    def ready(self) -> bool:
        """是否具备发起托管请求的最低条件（有 token）。权益由网关裁决。"""

        return self.token() is not None

    def origin(self, vendor: str) -> str:
        return gateway_origin(vendor, self._environ)

    # ---- 状态 --------------------------------------------------------
    def status(self) -> dict[str, Any]:
        """``GET /search/managed`` 的数据：**不联网**，只报本地可知的事实。"""

        token_present = self.token() is not None
        return {
            "provider": "nous",
            "token_ref": NOUS_TOKEN_REF,
            "token_present": token_present,
            "search": {
                "vendor": "perplexity",
                "gateway": self.origin("perplexity"),
                "ready": token_present,
                "requires": "nous_access_token",
            },
            "extract": {
                "vendor": "firecrawl",
                "gateway": self.origin("firecrawl"),
                "ready": token_present,
                "requires": "nous_access_token",
            },
            "image": self.image_status(),
            # 本地无法判定付费权益：只在请求时由网关回 402/403 说话。
            "entitlement": {
                "checked": False,
                "verdict_source": "gateway_response",
                "note": "本地只校验 token 是否存在；付费/额度权益由网关在请求时裁决"
                "（402/403 → MANAGED_NOT_ENTITLED）。",
            },
            "reason": "" if token_present else "NO_TOKEN",
        }

    def image_status(self) -> dict[str, Any]:
        token_present = self.token() is not None
        backends = {
            name: {
                "label": str(meta["label"]),
                "supported": bool(meta["supported"]),
                "gateway": self.origin(name),
                "ready": bool(meta["supported"]) and token_present,
                "reason": "" if meta["supported"] else "BACKEND_UNSUPPORTED",
            }
            for name, meta in IMAGE_BACKENDS.items()
        }
        return {
            "token_present": token_present,
            "ready": token_present and any(item["supported"] for item in backends.values()),
            "default_model": DEFAULT_IMAGE_MODEL,
            "backends": backends,
        }

    def image_catalog(self) -> list[dict[str, Any]]:
        """可用于生图的模型目录（含 backend 与尺寸映射）。"""

        return [
            {
                "id": str(item["id"]),
                "label": str(item["label"]),
                "backend": str(item["backend"]),
                "sizes": dict(item.get("sizes") or {}),
            }
            for item in IMAGE_MODELS
        ]

    # ---- HTTP --------------------------------------------------------
    def _headers(self, token: str) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    @staticmethod
    def _error_for(response: httpx.Response, vendor: str) -> ManagedToolError:
        status = int(response.status_code)
        body = ""
        try:
            body = (response.text or "").strip()
        except Exception:  # pragma: no cover - 极端响应体读取失败
            body = ""
        excerpt = body[:400]
        lowered = excerpt.lower()
        if status in (402,) or any(
            marker in lowered
            for marker in ("billing", "entitle", "subscription", "credit", "quota", "insufficient")
        ):
            return ManagedToolError(
                "MANAGED_NOT_ENTITLED",
                f"Nous 订阅没有 {vendor} 的托管权益（HTTP {status}）：{excerpt or '无响应体'}",
                hint="在 Nous Portal 确认订阅/额度，或改用自带 API Key 的通道。",
                http_status=status,
                api_status=403,
            )
        if status in (401, 403):
            return ManagedToolError(
                "MANAGED_AUTH_FAILED",
                f"{vendor} 网关鉴权失败（HTTP {status}）：{excerpt or '无响应体'}",
                hint="Nous 登录可能已过期，重新登录 Portal 后再试。",
                http_status=status,
                api_status=401,
            )
        if status == 429:
            return ManagedToolError(
                "MANAGED_RATE_LIMITED",
                f"{vendor} 网关限流（HTTP 429）",
                hint="稍后重试，或改用自带 Key。",
                http_status=status,
                api_status=429,
            )
        if status >= 500:
            return ManagedToolError(
                "MANAGED_UPSTREAM_ERROR",
                f"{vendor} 网关上游错误（HTTP {status}）：{excerpt}",
                http_status=status,
                api_status=502,
            )
        return ManagedToolError(
            "MANAGED_UPSTREAM_ERROR",
            f"{vendor} 网关返回 HTTP {status}：{excerpt or '无响应体'}",
            http_status=status,
        )

    async def _call(
        self,
        action: str,
        *,
        client: httpx.AsyncClient | None = None,
        vendor: str,
        method: str,
        url: str,
        payload: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """发一次网关请求；无 token / 401 刷新一次 / 统一错误映射。"""

        token = self.token()
        if not token:
            raise ManagedToolError(
                "MANAGED_NO_TOKEN",
                "未登录 Nous Portal，无法使用订阅托管通道",
                hint="先在设置里登录 Nous Portal（/api/v1/nous/login/start），或改用自带 API Key。",
                api_status=400,
            )
        return await self._send(
            action,
            client=client,
            vendor=vendor,
            method=method,
            url=url,
            payload=payload,
            token=token,
        )

    async def _send(
        self,
        action: str,
        *,
        client: httpx.AsyncClient | None,
        vendor: str,
        method: str,
        url: str,
        payload: Mapping[str, Any] | None,
        token: str,
    ) -> dict[str, Any]:
        owned = client is None and self._client is None
        http = client or self._client or httpx.AsyncClient(timeout=self._timeout_s)
        try:
            try:
                response = await http.request(
                    method,
                    url,
                    headers=self._headers(token),
                    timeout=self._timeout_s,
                    **_request_kwargs(method, payload),
                )
            except (httpx.TimeoutException, TimeoutError) as exc:
                raise ManagedToolError(
                    "MANAGED_TIMEOUT",
                    f"{vendor} 网关请求超时：{type(exc).__name__}",
                    http_status=None,
                    api_status=504,
                ) from exc
            except httpx.HTTPError as exc:
                raise ManagedToolError(
                    "MANAGED_NETWORK_ERROR",
                    f"{vendor} 网关连接失败：{type(exc).__name__}: {exc}",
                    api_status=502,
                ) from exc

            if response.status_code == 401 and self._refresher is not None:
                # 只重试一次：刷新失败或刷新后仍 401 就如实报鉴权失败。
                try:
                    await self._refresher()
                except Exception:  # noqa: BLE001 - 刷新失败继续走下面的错误映射
                    _LOGGER.warning("Nous token 刷新失败", exc_info=True)
                refreshed = self.token()
                if refreshed and refreshed != token:
                    response = await http.request(
                        method,
                        url,
                        headers=self._headers(refreshed),
                        timeout=self._timeout_s,
                        **_request_kwargs(method, payload),
                    )

            if response.status_code >= 400:
                raise self._error_for(response, vendor)
            try:
                body = response.json()
            except (ValueError, httpx.DecodingError) as exc:
                raise ManagedToolError(
                    "MANAGED_PARSE_ERROR",
                    f"{vendor} 网关响应不是合法 JSON（{action}）",
                    http_status=response.status_code,
                ) from exc
            if not isinstance(body, dict):
                raise ManagedToolError(
                    "MANAGED_PARSE_ERROR",
                    f"{vendor} 网关响应根节点不是对象（{action}）",
                    http_status=response.status_code,
                )
            return body
        finally:
            if owned:
                await http.aclose()

    # ---- 搜索 --------------------------------------------------------
    async def search(
        self,
        query: str,
        max_results: int = 8,
        *,
        client: httpx.AsyncClient | None = None,
    ) -> list[dict[str, Any]]:
        """Perplexity 托管搜索（``search_type: "fast"``），返回归一化结果 dict。"""

        text = str(query or "").strip()
        if not text:
            raise ManagedToolError("MANAGED_BAD_QUERY", "搜索关键词不能为空")
        limit = max(1, min(int(max_results), 20))
        body = await self._call(
            "search",
            client=client,
            vendor="perplexity",
            method="POST",
            url=f"{self.origin('perplexity')}/search",
            payload={
                "query": text,
                "max_results": limit,
                "search_context_size": "low",
                "search_type": "fast",
            },
        )
        raw = body.get("results")
        if not isinstance(raw, list):
            raise ManagedToolError(
                "MANAGED_PARSE_ERROR", "Perplexity 网关响应缺少 results 数组"
            )
        return _normalize_search_results(raw, limit)

    async def search_vendor(
        self,
        vendor: str,
        query: str,
        max_results: int = 8,
        *,
        client: httpx.AsyncClient | None = None,
    ) -> list[dict[str, Any]]:
        """Firecrawl 托管搜索（``POST {gateway}/v1/search``）。"""

        name = str(vendor or "").strip().lower()
        if name != "firecrawl":
            raise ManagedToolError(
                "MANAGED_BACKEND_UNSUPPORTED", f"托管网关不代理 {name or 'unknown'} 的搜索"
            )
        text = str(query or "").strip()
        if not text:
            raise ManagedToolError("MANAGED_BAD_QUERY", "搜索关键词不能为空")
        limit = max(1, min(int(max_results), 50))
        body = await self._call(
            "search",
            client=client,
            vendor=name,
            method="POST",
            url=f"{self.origin(name)}/v1/search",
            payload={"query": text, "limit": limit},
        )
        raw = body.get("data")
        if not isinstance(raw, list):
            raise ManagedToolError("MANAGED_PARSE_ERROR", "Firecrawl 网关响应缺少 data 数组")
        return _normalize_search_results(raw, limit)

    # ---- 提取 --------------------------------------------------------
    async def extract(
        self,
        url: str,
        *,
        client: httpx.AsyncClient | None = None,
    ) -> dict[str, Any]:
        """Firecrawl 托管抓取单 URL：返回 ``{content,title,final_url,status}``。"""

        target = str(url or "").strip()
        if not target:
            raise ManagedToolError("MANAGED_BAD_URL", "URL 不能为空")
        body = await self._call(
            "extract",
            client=client,
            vendor="firecrawl",
            method="POST",
            url=f"{self.origin('firecrawl')}/v1/scrape",
            payload={"url": target, "formats": ["markdown"], "onlyMainContent": True},
        )
        data = body.get("data")
        if not isinstance(data, Mapping):
            raise ManagedToolError("MANAGED_PARSE_ERROR", "Firecrawl 网关响应缺少 data 对象")
        content = str(data.get("markdown") or data.get("content") or "").strip()
        metadata = data.get("metadata")
        meta = metadata if isinstance(metadata, Mapping) else {}
        if not content:
            raise ManagedToolError(
                "MANAGED_EXTRACT_EMPTY", f"Firecrawl 网关未返回 {target} 的正文"
            )
        return {
            "content": content,
            "title": str(meta.get("title") or "").strip(),
            "final_url": str(meta.get("sourceURL") or meta.get("url") or target).strip() or target,
            "status": 200,
        }

    # ---- 生图 --------------------------------------------------------
    @staticmethod
    def image_model_backend(model_id: str) -> str:
        """模型 id → 后端名；目录外按 ``portal``（未接线）处理，交给调用方报错。"""

        candidate = str(model_id or "").strip()
        for item in IMAGE_MODELS:
            if item["id"] == candidate:
                return str(item["backend"])
        return "portal"

    async def generate_image(
        self,
        prompt: str,
        *,
        model: str = "",
        aspect_ratio: str = "",
        client: httpx.AsyncClient | None = None,
    ) -> dict[str, Any]:
        """用 FAL 托管网关生成一张图（提交 → 轮询 → 取结果）。

        绝不编图片：网关没给出任何图片 URL 时抛 ``MANAGED_IMAGE_EMPTY``。
        """

        text = str(prompt or "").strip()
        if not text:
            raise ManagedToolError("MANAGED_BAD_PROMPT", "生图提示词不能为空")
        model_id = str(model or DEFAULT_IMAGE_MODEL).strip()
        if not model_id:
            raise ManagedToolError(
                "IMAGE_MODEL_REQUIRED",
                "生图模型目录为空，必须显式指定 model",
                hint="在设置里选择模型，或在请求里传 model（FAL model id）。",
            )
        backend = self.image_model_backend(model_id)
        meta = IMAGE_BACKENDS.get(backend, {})
        if not meta.get("supported"):
            raise ManagedToolError(
                "MANAGED_BACKEND_UNSUPPORTED",
                f"生图后端 {backend} 未接线（模型 {model_id} 只能走该后端）",
                hint="当前只接了 FAL 网关；换一个 backend=fal 的模型，或等待后续接入。",
                api_status=501,
            )
        payload: dict[str, Any] = {"prompt": text}
        sizes = next(
            (item.get("sizes") for item in IMAGE_MODELS if item["id"] == model_id), None
        )
        ratio = str(aspect_ratio or "").strip().lower()
        if ratio:
            if not isinstance(sizes, Mapping) or ratio not in sizes:
                raise ManagedToolError(
                    "IMAGE_BAD_ASPECT_RATIO",
                    f"模型 {model_id} 不支持尺寸 {ratio!r}",
                    hint="可用尺寸：" + ", ".join(sorted(sizes)) if isinstance(sizes, Mapping) else "",
                )
            payload["image_size"] = sizes[ratio]

        submit = await self._call(
            "image",
            client=client,
            vendor="fal",
            method="POST",
            url=f"{self.origin('fal')}/{model_id}",
            payload=payload,
        )
        status_url = str(submit.get("status_url") or "").strip()
        response_url = str(submit.get("response_url") or "").strip()
        request_id = str(submit.get("request_id") or "").strip()

        if status_url:
            response_url = await self._poll_status(status_url, response_url, client=client)
        if not response_url:
            raise ManagedToolError(
                "MANAGED_IMAGE_EMPTY",
                "FAL 网关未返回可读取的结果地址（response_url）",
                http_status=200,
                api_status=502,
            )
        result = await self._call(
            "image_result",
            client=client,
            vendor="fal",
            method="GET",
            url=response_url,
        )
        urls = _image_urls(result)
        if not urls:
            raise ManagedToolError(
                "MANAGED_IMAGE_EMPTY",
                "FAL 网关返回成功但没有图片 URL（不返回占位图）",
                http_status=200,
                api_status=502,
            )
        return {
            "provider": "nous",
            "backend": backend,
            "model": model_id,
            "request_id": request_id,
            "images": urls,
            "prompt": text,
            "aspect_ratio": ratio,
        }

    async def _poll_status(
        self,
        status_url: str,
        response_url: str,
        *,
        client: httpx.AsyncClient | None,
    ) -> str:
        """轮询 FAL 队列状态直到完成；超时/失败都抛结构化错误。"""

        sleep = self._sleep
        if sleep is None:
            import asyncio

            sleep = asyncio.sleep
        token = self.token() or ""
        owned = client is None and self._client is None
        http = client or self._client or httpx.AsyncClient(timeout=self._timeout_s)
        try:
            for _ in range(self._max_polls):
                try:
                    response = await http.request(
                        "GET", status_url, headers=self._headers(token), timeout=self._timeout_s
                    )
                except httpx.HTTPError as exc:
                    raise ManagedToolError(
                        "MANAGED_NETWORK_ERROR",
                        f"FAL 状态查询失败：{type(exc).__name__}: {exc}",
                        api_status=502,
                    ) from exc
                if response.status_code >= 400:
                    raise self._error_for(response, "fal")
                try:
                    body = response.json()
                except ValueError as exc:
                    raise ManagedToolError(
                        "MANAGED_PARSE_ERROR", "FAL 状态响应不是合法 JSON"
                    ) from exc
                status = str(body.get("status") or "").strip().upper()
                if status in ("COMPLETED", "OK", "SUCCESS"):
                    return str(body.get("response_url") or response_url).strip()
                if status in ("FAILED", "ERROR", "CANCELLED", "CANCELED"):
                    detail = str(body.get("error") or body.get("detail") or "").strip()
                    raise ManagedToolError(
                        "MANAGED_IMAGE_FAILED",
                        f"FAL 生成失败：{detail or status}",
                        http_status=response.status_code,
                        api_status=502,
                    )
                await sleep(self._poll_interval_s)
        finally:
            if owned:
                await http.aclose()
        raise ManagedToolError(
            "MANAGED_IMAGE_TIMEOUT",
            f"FAL 生成在 {self._max_polls} 次轮询内没有完成",
            api_status=504,
        )


# ---------------------------------------------------------------------------
# 归一化助手
# ---------------------------------------------------------------------------


def managed_ready(
    *,
    vault: _Vault | None = None,
    token_reader: Callable[[], str | None] | None = None,
) -> bool:
    """轻量判断「有 token 能发托管请求」（不联网）。"""

    return NousManagedTools(vault=vault, token_reader=token_reader).ready()


def _normalize_search_results(raw: Sequence[Any], limit: int) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, Mapping):
            continue
        url = str(item.get("url") or item.get("link") or "").strip()
        if not url.startswith(("http://", "https://")):
            continue
        title = str(item.get("title") or item.get("name") or "").strip() or url
        snippet = (
            item.get("snippet")
            or item.get("description")
            or item.get("text")
            or item.get("content")
            or item.get("markdown")
            or ""
        )
        out.append(
            {
                "title": title,
                "url": url,
                "snippet": str(snippet).strip()[:600],
                "score": item.get("score"),
                "published": item.get("published_date") or item.get("published"),
            }
        )
        if len(out) >= limit:
            break
    return out


def _image_urls(payload: Mapping[str, Any]) -> list[str]:
    """从 FAL 结果里抽图片 URL（``images[].url`` / ``image.url`` 两种形状）。"""

    urls: list[str] = []
    images = payload.get("images")
    if isinstance(images, list):
        for entry in images:
            if isinstance(entry, Mapping):
                url = str(entry.get("url") or "").strip()
            else:
                url = str(entry or "").strip()
            if url.startswith(("http://", "https://")):
                urls.append(url)
    image = payload.get("image")
    if isinstance(image, Mapping):
        url = str(image.get("url") or "").strip()
        if url.startswith(("http://", "https://")) and url not in urls:
            urls.append(url)
    return urls
