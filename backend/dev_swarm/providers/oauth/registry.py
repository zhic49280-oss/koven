"""OAuth 供应商注册表：**所有 provider 差异都落在这份数据里**。

来源与冻结口径（照抄 Hermes 0.21.4 的 ``hermes_cli/auth_constants.py`` 与本机
``auth_*.py`` 实现，不自行猜测端点）：

- ``nous``：设备码，``hermes-cli`` 公开 client_id（可被 ``providers.json`` 覆盖）；
- ``xai``：设备码 + OIDC discovery（token 端点由 discovery 给出）；
- ``minimax``：user_code 流程（``grant_type=urn:...:user_code``，需要 PKCE）；
- ``openrouter``：loopback PKCE，换回的是**普通 API Key**，没有 refresh_token；
- ``codex`` / ``qwen`` / ``anthropic``：**不实现**（见 ``unsupported_reason``）。

硬规则：没有官方端点/文档能支撑的流程一律 ``flow="unsupported"``，绝不猜端点。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Final, Literal, Mapping

__all__ = [
    "DEVICE_CODE_GRANT_TYPE",
    "MINIMAX_GRANT_TYPE",
    "PROVIDER_SPECS",
    "ProviderSpec",
    "SUPPORTED_PROVIDERS",
    "get_spec",
]

#: RFC 8628 设备码换 token 的标准 grant_type。
DEVICE_CODE_GRANT_TYPE: Final[str] = "urn:ietf:params:oauth:grant-type:device_code"
#: MiniMax 的 user_code grant_type（Hermes ``MINIMAX_OAUTH_GRANT_TYPE``）。
MINIMAX_GRANT_TYPE: Final[str] = "urn:ietf:params:oauth:grant-type:user_code"

FlowKind = Literal["device_code", "loopback_pkce", "unsupported"]
DeviceStartKind = Literal["oauth_device", "user_code"]


@dataclass(frozen=True, slots=True)
class ProviderSpec:
    """单个 provider 的 OAuth 参数（数据驱动，flows.py 不出现任何家名判断）。

    字段命名与 OAuth 语义一一对应；``*_kind`` 之类的开关只描述**协议形状**，
    不描述具体厂商。
    """

    name: str
    label: str
    flow: FlowKind
    # ---- 客户端身份 ----
    client_id: str = ""
    client_id_section: str = ""  # providers.json 顶层小节（如 ``nous_oauth``）
    scope: str = ""
    # ---- 端点 ----
    device_code_url: str = ""
    token_url: str = ""
    discovery_url: str = ""
    authorize_url: str = ""
    exchange_url: str = ""
    # ---- 流程形状 ----
    device_start_kind: DeviceStartKind = "oauth_device"
    grant_type: str = DEVICE_CODE_GRANT_TYPE
    token_request: Literal["form", "json"] = "form"
    device_request: Literal["form", "json"] = "form"
    poll_field: str = "device_code"
    expires_field: str = "expires_in"
    requires_pkce: bool = False
    requires_state: bool = False
    supports_refresh: bool = True
    # ---- 落地 ----
    inference_base_url: str = ""
    provider_id: str = ""
    provider_name: str = ""
    provider_type: str = "openai_compatible"
    credential_kind: Literal["oauth", "api_key"] = "oauth"
    credential_ref: str = ""
    refresh_skew_s: int = 120
    authorize_callback_param: str = "callback_url"
    # ---- 文案 ----
    risk_note: str = ""
    unsupported_reason: str = ""
    notes: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if self.flow != "unsupported":
            if not self.provider_id:
                raise ValueError(f"{self.name}: 缺少 provider_id")
            if not self.inference_base_url:
                raise ValueError(f"{self.name}: 缺少 inference_base_url")
            if self.credential_kind == "oauth" and not self.credential_ref:
                raise ValueError(f"{self.name}: 缺少 credential_ref")
            if self.flow == "device_code" and not (self.token_url or self.discovery_url):
                raise ValueError(f"{self.name}: device_code 需要 token_url 或 discovery_url")
            if self.flow == "loopback_pkce" and not (self.authorize_url and self.exchange_url):
                raise ValueError(f"{self.name}: loopback_pkce 需要 authorize_url + exchange_url")
        elif not self.unsupported_reason:
            raise ValueError(f"{self.name}: unsupported 必须写原因")


_RISK_NOUS: Final[str] = (
    "合规提示：本登录复用 Hermes CLI 的公开 client_id（hermes-cli），"
    "该 client_id 并非本应用注册，可能违反 Nous Research 的服务条款；"
    "由此导致的账号被限流、限制或封禁风险由你自行承担。"
    "强烈建议专门注册一个仅用于本应用的 Nous 会员账号，不要使用你的主账号。"
)

_RISK_SUBSCRIPTION: Final[str] = (
    "合规提示：登录使用的是你自己的订阅账号，把订阅凭据用于第三方客户端可能违反对应厂商的"
    "服务条款；所有推理费用（含超额部分）都计入该账号，复用公开客户端标识还可能触发平台风控，"
    "由此导致的限流、限制或封禁风险由你自行承担。建议使用专用账号。"
)

_RISK_UNSUPPORTED: Final[str] = (
    "该供应商暂不支持 OAuth 登录（无公开、可验证的授权端点），请改用 API Key；"
    "费用仍计入你的订阅账号。"
)

_NOUS = ProviderSpec(
    name="nous",
    label="Nous Portal",
    flow="device_code",
    client_id="hermes-cli",
    client_id_section="nous_oauth",
    scope="inference:invoke",
    device_code_url="https://portal.nousresearch.com/api/oauth/device/code",
    token_url="https://portal.nousresearch.com/api/oauth/token",
    inference_base_url="https://inference-api.nousresearch.com/v1",
    provider_id="nous-portal",
    provider_name="Nous Portal",
    credential_ref="nous:access_token",
    refresh_skew_s=120,
    risk_note=_RISK_NOUS,
    notes=(
        "client_id=dev-swarm-desktop 实测 400（未注册），hermes-cli 实测 200。",
        "client_id 可用 providers.json 的 nous_oauth.client_id 覆盖。",
    ),
)

_XAI = ProviderSpec(
    name="xai",
    label="xAI Grok",
    flow="device_code",
    client_id="b1a00492-073a-47ea-816f-4c329264a828",
    scope="openid profile email offline_access grok-cli:access api:access",
    device_code_url="https://auth.x.ai/oauth2/device/code",
    discovery_url="https://auth.x.ai/.well-known/openid-configuration",
    inference_base_url="https://api.x.ai/v1",
    provider_id="xai",
    provider_name="xAI Grok",
    credential_ref="xai:access_token",
    # Grok access token 只有约 6 小时，提前 1 小时刷新。
    refresh_skew_s=3600,
    risk_note=_RISK_SUBSCRIPTION,
    notes=("token 端点来自 OIDC discovery；discovery 失败会明确报 OAUTH_DISCOVERY_FAILED。",),
)

_MINIMAX = ProviderSpec(
    name="minimax",
    label="MiniMax",
    flow="device_code",
    client_id="78257093-7e40-4613-99e0-527b14b39113",
    scope="group_id profile model.completion",
    device_code_url="https://api.minimax.io/oauth/code",
    token_url="https://api.minimax.io/oauth/token",
    device_start_kind="user_code",
    grant_type=MINIMAX_GRANT_TYPE,
    poll_field="user_code",
    expires_field="expired_in",
    requires_pkce=True,
    requires_state=True,
    inference_base_url="https://api.minimax.io/anthropic",
    provider_id="minimax",
    provider_name="MiniMax",
    credential_ref="minimax:access_token",
    refresh_skew_s=60,
    risk_note=_RISK_SUBSCRIPTION,
    notes=(
        "国内端点 https://api.minimaxi.com（推理 https://api.minimaxi.com/anthropic）。",
        "expired_in 既可能是 TTL 秒也可能是 unix-ms 绝对时间，flows 已按 Hermes 的启发式归一。",
    ),
)

_OPENROUTER = ProviderSpec(
    name="openrouter",
    label="OpenRouter",
    flow="loopback_pkce",
    # OpenRouter 的 OAuth 是用户侧 PKCE，不需要 client_id。
    client_id="",
    scope="",
    authorize_url="https://openrouter.ai/auth",
    exchange_url="https://openrouter.ai/api/v1/auth/keys",
    authorize_callback_param="callback_url",
    inference_base_url="https://openrouter.ai/api/v1",
    provider_id="openrouter",
    provider_name="OpenRouter",
    provider_type="openai_compatible",
    credential_kind="api_key",
    credential_ref="openrouter:api_key",
    supports_refresh=False,
    refresh_skew_s=0,
    risk_note=_RISK_SUBSCRIPTION,
    notes=(
        "换回的是普通 API Key（sk-or-v1-...），没有 refresh_token。",
        "授权页不要求 client_id，也不回显 state；CSRF 由本地 state + 回调路径保证。",
    ),
)

_CODEX = ProviderSpec(
    name="codex",
    label="OpenAI Codex",
    flow="unsupported",
    client_id="app_EMoamEEZ73f0CkXaXp7hrann",
    risk_note=_RISK_UNSUPPORTED,
    unsupported_reason=(
        "Codex 的设备授权走 OpenAI 内部端点 /api/accounts/deviceauth/usercode + "
        "/api/accounts/deviceauth/token（JSON、device_auth_id、403/404 表示 pending），"
        "不是 RFC 8628 device_code；这些端点没有公开文档，按“无官方端点不实现”跳过。"
    ),
)

_QWEN = ProviderSpec(
    name="qwen",
    label="Qwen",
    flow="unsupported",
    client_id="f0304373b74a44d2b584a3fb70ca9e56",
    risk_note=_RISK_UNSUPPORTED,
    unsupported_reason=(
        "Hermes 侧只复用了 qwen-cli 的 ~/.qwen/oauth_creds.json（token 端点 "
        "https://chat.qwen.ai/api/v1/oauth2/token 已知），但设备码申请端点没有在常量表/"
        "官方文档中给出；没有可验证的 device_code 入口，故不实现。"
    ),
)

_ANTHROPIC = ProviderSpec(
    name="anthropic",
    label="Anthropic Claude",
    flow="unsupported",
    risk_note=_RISK_UNSUPPORTED,
    unsupported_reason=(
        "Anthropic 订阅登录走 Claude Code CLI（授权码 + 回环），没有面向第三方的公开 "
        "OAuth device_code 端点/文档；按“无官方端点不实现”跳过，密钥请走 API Key。"
    ),
)

PROVIDER_SPECS: Final[Mapping[str, ProviderSpec]] = MappingProxyType(
    {spec.name: spec for spec in (_NOUS, _XAI, _MINIMAX, _OPENROUTER, _CODEX, _QWEN, _ANTHROPIC)}
)

#: 已实现（可真正发起登录）的 provider 名。
SUPPORTED_PROVIDERS: Final[tuple[str, ...]] = tuple(
    name for name, spec in PROVIDER_SPECS.items() if spec.flow != "unsupported"
)


def get_spec(provider: str) -> ProviderSpec | None:
    """按名字取 spec（大小写不敏感）；未知返回 ``None``。"""
    if not isinstance(provider, str):
        return None
    return PROVIDER_SPECS.get(provider.strip().lower())
