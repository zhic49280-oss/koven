"""Codex（ChatGPT 订阅）**运行态**凭据与模型清单的只读来源。

定位：``type=codex_responses`` 的请求不再走普通 API Key，而是复用本机
``codex login`` 写下的 ChatGPT 订阅令牌，直接请求 Codex 的 Responses 端点
（``{base_url}/responses``）。这里只负责两件事：

1. **只读**解析 ``$KOVEN_CODEX_HOME`` → ``$CODEX_HOME`` → ``~/.codex/auth.json``
   （Codex 自己的目录约定；``CODEX_HOME`` 是 Codex CLI 公开支持的覆盖变量）；
2. 从 ``config.toml`` 的 ``model`` 与 :data:`CODEX_MODEL_CATALOG` 给出**可验证**的
   模型 id（不联网探测、不猜不存在的模型）。

红线：

- 令牌只在本进程内存里流向请求头，``repr`` / 异常消息 / 日志都不带令牌；
- 不刷新令牌：ChatGPT 订阅令牌的刷新由 ``codex login`` / Codex CLI 自己完成，
  这里没有可公开验证的刷新端点，过期就如实报「先重新登录」；
- 文件不存在 / JSON 坏 / 没有 ``access_token`` 一律抛 :class:`CodexAuthError`
  并带稳定 code，绝不伪造一个「已登录」。

分层：``providers``（第 1 层），只依赖标准库。
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

__all__ = [
    "CODEX_AUTH_FILENAME",
    "CODEX_BASE_URL",
    "CODEX_CONFIG_FILENAME",
    "CODEX_HOME_ENV",
    "CODEX_MODEL_CATALOG",
    "CODEX_MODEL_ENV",
    "CODEX_PROVIDER_TYPE",
    "CodexAuth",
    "CodexAuthError",
    "auth_path",
    "codex_home",
    "default_model",
    "is_logged_in",
    "model_catalog",
    "read_auth",
]

#: ``providers.json`` 里 Codex 订阅的 type（不是 CLI 单轮后端 ``cli_agent``）。
CODEX_PROVIDER_TYPE: Final[str] = "codex_responses"

#: Codex CLI 在 ChatGPT 订阅下的 Responses 基址（请求打到 ``{base}/responses``）。
CODEX_BASE_URL: Final[str] = "https://chatgpt.com/backend-api/codex"

CODEX_AUTH_FILENAME: Final[str] = "auth.json"
CODEX_CONFIG_FILENAME: Final[str] = "config.toml"

#: 目录覆盖：``KOVEN_CODEX_HOME`` 优先（测试/便携），其次 Codex 自己的 ``CODEX_HOME``。
CODEX_HOME_ENV: Final[str] = "KOVEN_CODEX_HOME"
CODEX_HOME_ENV_FALLBACK: Final[str] = "CODEX_HOME"

#: 模型清单覆盖：逗号分隔，只追加不虚构。
CODEX_MODEL_ENV: Final[str] = "KOVEN_CODEX_MODELS"

#: 显式 catalog：Codex CLI 文档中的 Responses 模型 id。
#: 只列真实已知的 id；本机 ``config.toml`` 的 ``model`` 会排在它们前面。
CODEX_MODEL_CATALOG: Final[tuple[str, ...]] = (
    "gpt-5.1-codex",
    "gpt-5.1-codex-max",
    "gpt-5-codex",
    "gpt-5.1",
)

#: 令牌最短长度：短于此的字符串不可能是一个真实 access_token（防止把占位符当令牌）。
_TOKEN_MIN_LEN: Final[int] = 16


class CodexAuthError(ValueError):
    """读取 Codex 登录态失败（稳定 ``code``，消息里绝不带令牌）。"""

    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class CodexAuth:
    """一份可用的 Codex 登录态；令牌字段 ``repr=False``，不会出现在日志里。"""

    access_token: str = field(repr=False, default="")
    refresh_token: str = field(repr=False, default="")
    account_id: str = ""
    auth_mode: str = ""
    last_refresh: str = ""
    path: str = ""

    def public(self) -> dict[str, Any]:
        """对外表示（无令牌本体）。"""
        return {
            "logged_in": bool(self.access_token),
            "auth_mode": self.auth_mode,
            "account_id": self.account_id,
            "last_refresh": self.last_refresh,
            "auth_path": self.path,
        }


def codex_home(home: str | os.PathLike[str] | None = None) -> Path:
    """Codex 数据目录：显式参数 → ``KOVEN_CODEX_HOME`` → ``CODEX_HOME`` → ``~/.codex``。"""

    if home is not None:
        return Path(home).expanduser()
    for name in (CODEX_HOME_ENV, CODEX_HOME_ENV_FALLBACK):
        override = os.environ.get(name, "").strip()
        if override:
            return Path(override).expanduser()
    return Path.home() / ".codex"


def auth_path(home: str | os.PathLike[str] | None = None) -> Path:
    """登录文件路径（不判断是否存在）。"""

    return codex_home(home) / CODEX_AUTH_FILENAME


def _as_token(value: object) -> str:
    text = str(value or "").strip()
    return text if len(text) >= _TOKEN_MIN_LEN and not any(ch.isspace() for ch in text) else ""


def read_auth(home: str | os.PathLike[str] | None = None) -> CodexAuth:
    """读取并解析 ``auth.json``；未登录/格式坏了抛 :class:`CodexAuthError`。"""

    path = auth_path(home)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise CodexAuthError(
            "CODEX_NOT_LOGGED_IN",
            f"未找到 Codex 登录文件 {path}；先在终端运行 codex login（登录 ChatGPT 订阅）",
            status_code=400,
        ) from exc
    except OSError as exc:
        raise CodexAuthError(
            "CODEX_AUTH_UNREADABLE",
            f"无法读取 {path}：{exc.strerror or type(exc).__name__}",
            status_code=400,
        ) from exc
    try:
        payload = json.loads(text)
    except (json.JSONDecodeError, ValueError) as exc:
        raise CodexAuthError(
            "CODEX_AUTH_INVALID",
            f"{path.name} 不是合法 JSON（Codex 格式可能已变更；重新运行 codex login）",
            status_code=400,
        ) from exc
    if not isinstance(payload, dict):
        raise CodexAuthError("CODEX_AUTH_INVALID", f"{path.name} 根节点不是对象", 400)

    tokens = payload.get("tokens") if isinstance(payload.get("tokens"), dict) else {}
    access = _as_token(tokens.get("access_token")) or _as_token(payload.get("access_token"))
    api_key = _as_token(payload.get("OPENAI_API_KEY") or payload.get("openai_api_key"))
    if not access:
        # auth_mode=apikey 的 Codex 登录没有 tokens 段，只写 OPENAI_API_KEY。
        access = api_key
    if not access:
        raise CodexAuthError(
            "CODEX_AUTH_INVALID",
            f"{path.name} 里没有可用的 access_token / OPENAI_API_KEY（重新运行 codex login）",
            status_code=400,
        )

    account_id = str(tokens.get("account_id") or payload.get("account_id") or "").strip()
    auth_mode = str(payload.get("auth_mode") or ("chatgpt" if tokens else "apikey")).strip()
    last_refresh = str(payload.get("last_refresh") or "").strip()
    return CodexAuth(
        access_token=access,
        refresh_token=_as_token(tokens.get("refresh_token")),
        account_id=account_id,
        auth_mode=auth_mode,
        last_refresh=last_refresh,
        path=str(path),
    )


def is_logged_in(home: str | os.PathLike[str] | None = None) -> bool:
    """本机是否有可用 Codex 登录态（只读；失败一律 ``False``，不抛错）。"""

    try:
        read_auth(home)
    except CodexAuthError:
        return False
    return True


def _config_model(home: Path) -> str:
    """``config.toml`` 里的 ``model``（本机 Codex 实际在用的模型 id）。"""

    path = home / CODEX_CONFIG_FILENAME
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return ""
    try:
        import tomllib  # Python 3.11+；仓库最低版本就是 3.11

        parsed = tomllib.loads(text)
        model = parsed.get("model") if isinstance(parsed, dict) else None
        text_model = str(model or "").strip()
        if text_model:
            return text_model
    except Exception:  # noqa: BLE001 - TOML 坏掉时退回逐行匹配，不让模型清单整体失败
        pass
    match = re.search(r"(?m)^\s*model\s*=\s*[\"']([^\"']+)[\"']\s*$", text)
    return match.group(1).strip() if match else ""


def model_catalog(home: str | os.PathLike[str] | None = None) -> list[str]:
    """可验证的模型 id：``config.toml`` 的 model → 环境变量 → 显式 catalog。

    只做「去重保序 + 去空」，不联网、不补未知模型。
    """

    root = codex_home(home)
    candidates: list[str] = []
    candidates.append(_config_model(root))
    candidates.extend(
        item.strip() for item in os.environ.get(CODEX_MODEL_ENV, "").split(",")
    )
    candidates.extend(CODEX_MODEL_CATALOG)

    models: list[str] = []
    seen: set[str] = set()
    for item in candidates:
        name = str(item or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        models.append(name)
    return models


def default_model(home: str | os.PathLike[str] | None = None) -> str:
    """默认模型：清单第一个（本机 Codex 在用的模型优先）；清单为空返回空串。"""

    models = model_catalog(home)
    return models[0] if models else ""
