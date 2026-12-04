"""官方 CLI 登录令牌的**只读**读取（``oauth_cli_import``，08 §2.1）。

定位：Nous 这类订阅走**原生设备码登录**（见 ``providers/oauth``），这里只处理
Hermes 所称的 ``oauth_external``——登录由**官方 CLI 自己完成**，我们只读它写下的
令牌，不抓浏览器登录态、不冒用任何 client_id：

===================  ============================================  =====================
source id            读取位置                                      说明
===================  ============================================  =====================
``codex``            ``$CODEX_HOME`` 或 ``~/.codex/auth.json``      ``codex login``
``qwen``             ``~/.qwen/oauth_creds.json``                  ``qwen login``
``anthropic``        ``$CLAUDE_CODE_OAUTH_TOKEN`` 或               ``claude setup-token``
                     ``~/.claude/.credentials.json``
``gemini``           ——（``unsupported``）                        官方无令牌导出路径
``copilot``          ——（``unsupported``）                        官方无令牌导出路径
===================  ============================================  =====================

红线（写死，不许绕）：

1. **只读**：唯一允许的 IO 是对源文件 ``read_text``；不写、不改名、不备份，
   更不会把源文件复制进项目目录（测试用 sha256 断言源文件不变）；
2. **不返回凭据本体**：扫描结果只有 ``{name, kind, expires_at?}``，值只在内存里
   从源文件/环境变量流向 DPAPI 保险库（``vault.set``），不落日志、不进响应；
3. **默认关闭、显式确认**：``import_source`` 必须收到 ``confirm=True`` 才写入；
   每个源都带 ``how_to``（怎么让官方 CLI 登录）与事实型 ``risk_note``；
4. **格式变了就如实说**：解析失败返回 ``status="unreadable"`` + 原因，绝不抛栈、
   绝不假装 ``detected``；官方没有令牌路径的来源标 ``unsupported`` 并写明原因；
5. **可测**：路径全部由 ``home`` 参数推导，测试用临时 HOME 造假文件。

分层：``secrets``（第 1 层）只依赖 ``providers`` / ``storage``，不 import ``api``。
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Final, Iterable

from ..providers.vault import SecretVault
from .catalog import CatalogEntry, load_catalog

__all__ = [
    "ACTION_LABEL_LOGGED_IN",
    "ACTION_LABEL_READ",
    "CLI_SOURCES",
    "CliCredential",
    "CliImportError",
    "CliSource",
    "RISK_NOTE",
    "SOURCE_GROUP",
    "SOURCE_GROUP_LABEL",
    "SOURCE_STATUSES",
    "import_source",
    "read_source",
    "scan_sources",
]

#: 界面分组：这些来源都是「官方 CLI 登录」，不是「本机登录态抓取」。
SOURCE_GROUP: Final[str] = "official_cli"
#: 分组显示名（后端给 UI 的文案，前端不再自己拼）。
SOURCE_GROUP_LABEL: Final[str] = "官方 CLI 登录"
#: 行内动作名：未登录时「读取」，已登录时「已登录」。
ACTION_LABEL_READ: Final[str] = "读取"
ACTION_LABEL_LOGGED_IN: Final[str] = "已登录"

#: 全局说明（扫描接口总会带一份；每个源另有更具体的 ``risk_note``）。
RISK_NOTE: Final[str] = (
    "只读取官方 CLI 自己生成的登录令牌（codex login / qwen login / "
    "claude setup-token 等），不抓取浏览器登录态、不冒用任何 client_id、不改动源文件；"
    "令牌以 DPAPI 加密写入本应用本地保险库，不上传、不写入日志。"
    "默认关闭，需明确确认后才读取。"
)

#: 探测状态：``ok`` 可读取｜``empty`` 路径在但没识别出令牌｜``unreadable`` 格式变了｜
#: ``missing`` 文件/环境变量都没有｜``unsupported`` 官方没有可复用的令牌路径。
SOURCE_STATUSES: Final[tuple[str, ...]] = (
    "ok",
    "empty",
    "unreadable",
    "missing",
    "unsupported",
)

#: 令牌最短长度（16）：避免把布尔/路径/URL 当密钥。
_TOKEN_MIN_LEN: Final[int] = 16
_SAFE_VALUE: Final = re.compile(r"^[A-Za-z0-9._\-~+/=:]{16,4096}$")
_SLUG: Final = re.compile(r"[^A-Za-z0-9_.\-]+")


class CliImportError(ValueError):
    """读取/解析失败（带稳定 ``code`` / ``status_code`` 供 API 映射）。"""

    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class CliSource:
    """一个可读取的官方 CLI 登录令牌来源。"""

    id: str
    label: str
    candidates: tuple[str, ...]
    docs: str = ""
    #: **事实**说明：这个令牌从哪来、复用它意味着什么（不做恐吓式措辞）。
    risk_note: str = ""
    #: 一句话怎么让官方 CLI 完成登录（界面直接展示）。
    how_to: str = ""
    #: 目录型环境变量覆盖（Codex 的 ``CODEX_HOME``）。
    env_var: str = ""
    env_filenames: tuple[str, ...] = ()
    #: 直接承载令牌的环境变量（``claude setup-token`` 的产物）。
    env_token_var: str = ""
    #: 官方没有可复用令牌路径时置 ``False``：只展示原因，不读任何文件。
    supported: bool = True
    unsupported_reason: str = ""

    def resolve(self, home: Path) -> list[Path]:
        """该源在本机可能的文件（展开环境变量，去重保序）。"""

        if self.env_var:
            override = os.environ.get(self.env_var, "").strip()
            if override:
                base = Path(override).expanduser()
                return _unique_paths(base / name for name in self.env_filenames)
        return _unique_paths(home / relative for relative in self.candidates)

    def env_token(self) -> str:
        """环境变量里的令牌（没有 / 形态不像令牌时返回空串）。"""

        if not self.env_token_var:
            return ""
        value = os.environ.get(self.env_token_var, "").strip()
        return value if _token_like(value) else ""

    def primary_path(self, home: Path) -> Path:
        paths = self.resolve(home)
        return paths[0] if paths else home

    def to_dict(self, home: Path) -> dict[str, Any]:
        return {
            "source": self.id,
            "label": self.label,
            "path": str(self.primary_path(home)) if self.supported else "",
            "docs": self.docs,
            "how_to": self.how_to,
            "risk_note": self.risk_note,
            "group": SOURCE_GROUP,
            "group_label": SOURCE_GROUP_LABEL,
            "action_label": ACTION_LABEL_READ,
            "action_label_logged_in": ACTION_LABEL_LOGGED_IN,
            "supported": self.supported,
            "unsupported_reason": self.unsupported_reason,
        }


CLI_SOURCES: Final[tuple[CliSource, ...]] = (
    CliSource(
        "codex",
        "Codex CLI",
        (".codex/auth.json",),
        docs="https://github.com/openai/codex",
        risk_note=(
            "需要先在终端运行 codex login 完成 ChatGPT 订阅登录；"
            "读取的是 Codex 自己保存的凭据，令牌轮换后 Codex 会重写该文件。"
        ),
        how_to="先在终端运行 codex login（已登录可跳过）",
        env_var="CODEX_HOME",
        env_filenames=("auth.json",),
    ),
    CliSource(
        "qwen",
        "Qwen Code",
        (".qwen/oauth_creds.json",),
        docs="https://github.com/QwenLM/qwen-code",
        risk_note=(
            "需要先在终端运行 qwen login 完成 Qwen Code 登录；"
            "access_token 有效期短，过期后需要重新读取。"
        ),
        how_to="先在终端运行 qwen login（已登录可跳过）",
    ),
    CliSource(
        "anthropic",
        "Claude Code",
        (".claude/.credentials.json",),
        docs="https://docs.anthropic.com/en/docs/claude-code",
        risk_note=(
            "推荐用 claude setup-token 生成 Anthropic 官方令牌（sk-ant-oat01…）"
            "并写入环境变量 CLAUDE_CODE_OAUTH_TOKEN；这是 Anthropic 给 CLI 的令牌，"
            "不是抓取浏览器登录态。没有该变量时才读取 claude login 的本地凭据文件。"
        ),
        how_to=(
            "先在终端运行 claude setup-token，把生成的令牌设为环境变量 "
            "CLAUDE_CODE_OAUTH_TOKEN"
        ),
        env_token_var="CLAUDE_CODE_OAUTH_TOKEN",
    ),
    CliSource(
        "gemini",
        "Gemini CLI",
        (".gemini/oauth_creds.json",),
        docs="https://github.com/google-gemini/gemini-cli",
        risk_note="Gemini CLI 没有官方提供的令牌导出/第三方复用方式，因此不复用它的本地凭据。",
        how_to="Koven 不复用 Gemini CLI 登录；请在 AI Studio 申请官方 API Key 使用",
        supported=False,
        unsupported_reason=(
            "Gemini CLI 只把 OAuth 凭据留在本机会话文件里，官方没有提供可复用的令牌导出路径"
            "（也没有 setup-token 之类命令），第三方复用既不支持也不稳定。"
        ),
    ),
    CliSource(
        "copilot",
        "GitHub Copilot",
        (),
        docs="https://docs.github.com/en/copilot",
        risk_note="GitHub Copilot 没有官方 CLI 令牌路径，第三方无法合法复用其订阅。",
        how_to="Koven 不复用 Copilot 登录；请改用官方 API Key 或其它供应商",
        supported=False,
        unsupported_reason=(
            "GitHub Copilot 的订阅只能在其官方客户端内使用，没有可导出的 CLI 令牌，"
            "第三方复用违反其条款。"
        ),
    ),
)

#: 每个源解析后的默认供应商 id（决定写进哪个 ``cred:provider:<id>``）。
_DEFAULT_SECRET_ID: Final[dict[str, str]] = {
    "codex": "openai",
    "qwen": "qwen",
    "anthropic": "anthropic",
    "gemini": "gemini",
    "copilot": "copilot",
}

#: JSON 里可能承载令牌的键（大小写变体都覆盖）。
_TOKEN_KEYS: Final[tuple[str, ...]] = (
    "access_token",
    "accessToken",
    "api_key",
    "apiKey",
    "oauth_token",
    "token",
    "OPENAI_API_KEY",
)

#: 明确不读取的键（refresh/id token 单独管理，避免覆盖 access_token）。
_SKIP_KEYS: Final[frozenset[str]] = frozenset({"refresh_token", "refreshToken", "id_token"})


@dataclass(frozen=True, slots=True)
class CliCredential:
    """一条待写入的凭据：值只在内存里，``repr`` 也不会带出来。"""

    name: str
    kind: str
    ref: str
    secret_id: str
    value: str = field(repr=False, default="")
    expires_at: str = ""

    def public(self) -> dict[str, Any]:
        """对外表示（去掉值），只给名称/种类/引用/过期时间。"""
        payload: dict[str, Any] = {
            "name": self.name,
            "kind": self.kind,
            "ref": self.ref,
            "secret_id": self.secret_id,
        }
        if self.expires_at:
            payload["expires_at"] = self.expires_at
        return payload


# ---------------------------------------------------------------------------
# 通用小工具
# ---------------------------------------------------------------------------


def _unique_paths(paths: Iterable[Path]) -> list[Path]:
    """去重保序（同一文件可能同时来自环境变量与 home 相对路径）。"""

    unique: list[Path] = []
    seen: set[str] = set()
    for path in paths:
        key = os.path.normcase(str(path))
        if key not in seen:
            seen.add(key)
            unique.append(path)
    return unique


def _home(home: str | os.PathLike[str] | None) -> Path:
    return Path(home).expanduser() if home is not None else Path.home()


def _source(source_id: str) -> CliSource:
    for source in CLI_SOURCES:
        if source.id == source_id:
            return source
    raise CliImportError(
        "CLI_SOURCE_UNKNOWN",
        f"未知的 CLI 来源 {source_id}；可用：{', '.join(s.id for s in CLI_SOURCES)}",
        404,
    )


def _token_like(value: object) -> bool:
    return isinstance(value, str) and bool(_SAFE_VALUE.match(value.strip()))


def _slug(value: str) -> str:
    cleaned = _SLUG.sub("-", str(value or "").strip()).strip("-.")[:64]
    return cleaned or "unknown"


def iso_timestamp(value: object) -> str:
    """把 epoch(秒/毫秒) 或 ISO 字符串统一成 UTC ISO-8601（``...Z``）。"""

    if value is None or value == "":
        return ""
    if isinstance(value, (int, float)):
        seconds = float(value)
        if seconds > 1e11:  # 毫秒
            seconds /= 1000.0
        try:
            return datetime.fromtimestamp(seconds, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except (OverflowError, OSError, ValueError):
            return ""
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return ""
        if text.replace(".", "", 1).isdigit():
            return iso_timestamp(float(text))
        return text
    return ""


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        try:
            return path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:  # pragma: no cover - 极端 IO 错误
            raise CliImportError(
                "CLI_SOURCE_UNREADABLE", f"无法读取 {path.name}：{exc.strerror or exc}", 400
            ) from exc
    except OSError as exc:
        raise CliImportError(
            "CLI_SOURCE_UNREADABLE", f"无法读取 {path.name}：{exc.strerror or exc}", 400
        ) from exc


def _read_json(path: Path) -> dict[str, Any]:
    text = _read_text(path)
    try:
        payload = json.loads(text)
    except (json.JSONDecodeError, ValueError) as exc:
        raise CliImportError(
            "CLI_SOURCE_INVALID", f"{path.name} 不是合法 JSON（格式可能已变更）", 400
        ) from exc
    if not isinstance(payload, dict):
        raise CliImportError("CLI_SOURCE_INVALID", f"{path.name} 根节点不是对象", 400)
    return payload


def _catalog_index(entries: Iterable[CatalogEntry]) -> dict[str, CatalogEntry]:
    return {entry.id: entry for entry in entries}


def _ref_for(secret_id: str, catalog: dict[str, CatalogEntry]) -> str:
    entry = catalog.get(secret_id)
    if entry is not None:
        return entry.ref
    return f"cred:provider:{_slug(secret_id)}"


def _walk_tokens(
    payload: Any,
    *,
    path: tuple[str, ...] = (),
    max_entries: int = 12,
) -> list[tuple[tuple[str, ...], str, str, str]]:
    """递归找令牌：返回 ``[(路径, 键名, 值, expires_at)]``，不猜、不构造值。"""

    found: list[tuple[tuple[str, ...], str, str, str]] = []
    if isinstance(payload, dict):
        expires = ""
        for key in ("expires_at", "expiresAt", "expiry_date", "expiry", "expires"):
            if payload.get(key) not in (None, ""):
                expires = iso_timestamp(payload.get(key))
                break
        for key, value in payload.items():
            if key in _SKIP_KEYS:
                continue
            if key in _TOKEN_KEYS and _token_like(value):
                found.append((path, str(key), str(value).strip(), expires))
            elif isinstance(value, (dict, list)):
                found.extend(
                    _walk_tokens(value, path=path + (str(key),), max_entries=max_entries)
                )
            if len(found) >= max_entries:
                break
    elif isinstance(payload, list):
        for index, item in enumerate(payload):
            if isinstance(item, (dict, list)):
                found.extend(
                    _walk_tokens(item, path=path + (str(index),), max_entries=max_entries)
                )
            if len(found) >= max_entries:
                break
    return found


def _provider_from_path(
    segments: tuple[str, ...], fallback: str, catalog: dict[str, CatalogEntry]
) -> str:
    for segment in reversed(segments):
        if segment.lower() in catalog:
            return segment.lower()
    return fallback


def _kind_for_token(key: str) -> str:
    lowered = key.lower()
    if "api_key" in lowered:
        return "api_key"
    if "oauth" in lowered:
        return "oauth_token"
    return "oauth_access_token"


def _credentials_from_tokens(
    tokens: list[tuple[tuple[str, ...], str, str, str]],
    *,
    fallback_id: str,
    catalog: dict[str, CatalogEntry],
) -> list[CliCredential]:
    out: list[CliCredential] = []
    seen: set[str] = set()
    for segments, key, value, expires in tokens:
        secret_id = _provider_from_path(segments, fallback_id, catalog)
        ref = _ref_for(secret_id, catalog)
        if ref in seen:
            continue
        seen.add(ref)
        out.append(
            CliCredential(
                name=".".join([*segments, key]) if segments else key,
                kind=_kind_for_token(key),
                ref=ref,
                secret_id=secret_id,
                value=value,
                expires_at=expires,
            )
        )
    return out


# ---------------------------------------------------------------------------
# 各源解析
# ---------------------------------------------------------------------------


def _parse_codex(path: Path, catalog: dict[str, CatalogEntry]) -> list[CliCredential]:
    """Codex ``auth.json``：优先 API Key，其次 OAuth access_token。"""

    payload = _read_json(path)
    secret_id = _DEFAULT_SECRET_ID["codex"]
    ref = _ref_for(secret_id, catalog)
    entries: list[CliCredential] = []
    api_key = payload.get("OPENAI_API_KEY") or payload.get("openai_api_key")
    if _token_like(api_key):
        entries.append(
            CliCredential(
                name="OPENAI_API_KEY",
                kind="api_key",
                ref=ref,
                secret_id=secret_id,
                value=str(api_key).strip(),
            )
        )
    tokens = payload.get("tokens")
    access = tokens.get("access_token") if isinstance(tokens, dict) else payload.get("access_token")
    expires = ""
    if isinstance(tokens, dict):
        expires = iso_timestamp(tokens.get("expires_at") or tokens.get("expiry_date"))
    if _token_like(access):
        entries.append(
            CliCredential(
                name="access_token",
                kind="oauth_access_token",
                ref=ref,
                secret_id=secret_id,
                value=str(access).strip(),
                expires_at=expires,
            )
        )
    if not entries:
        raise CliImportError(
            "CLI_SOURCE_INVALID", f"{path.name} 里没有识别到 API Key 或 access_token", 400
        )
    return entries


def _parse_qwen(path: Path, catalog: dict[str, CatalogEntry]) -> list[CliCredential]:
    """Qwen Code ``oauth_creds.json``：只读取 access_token（refresh 单独管理）。"""

    payload = _read_json(path)
    access = payload.get("access_token")
    if not _token_like(access):
        raise CliImportError("CLI_SOURCE_INVALID", f"{path.name} 缺少 access_token", 400)
    secret_id = _DEFAULT_SECRET_ID["qwen"]
    return [
        CliCredential(
            name="access_token",
            kind="oauth_access_token",
            ref=_ref_for(secret_id, catalog),
            secret_id=secret_id,
            value=str(access).strip(),
            expires_at=iso_timestamp(payload.get("expiry_date") or payload.get("expires_at")),
        )
    ]


def _parse_anthropic(path: Path, catalog: dict[str, CatalogEntry]) -> list[CliCredential]:
    """Claude Code ``.credentials.json``：``claudeAiOauth`` 块（camelCase）。

    ``claude setup-token`` 生成的官方令牌走环境变量（见 ``CliSource.env_token_var``），
    这里只兜底读取 ``claude login`` 写下的本地凭据文件。
    """

    payload = _read_json(path)
    tokens = _walk_tokens(payload)
    if not tokens:
        raise CliImportError(
            "CLI_SOURCE_INVALID",
            f"{path.name} 里没有识别到 accessToken（格式可能已变更；"
            "推荐改用 claude setup-token + CLAUDE_CODE_OAUTH_TOKEN）",
            400,
        )
    return _credentials_from_tokens(
        tokens, fallback_id=_DEFAULT_SECRET_ID["anthropic"], catalog=catalog
    )


_PARSERS: Final[dict[str, Callable[[Path, dict[str, CatalogEntry]], list[CliCredential]]]] = {
    "codex": _parse_codex,
    "qwen": _parse_qwen,
    "anthropic": _parse_anthropic,
}


# ---------------------------------------------------------------------------
# 对外 API
# ---------------------------------------------------------------------------


def _env_credential(
    source: CliSource, catalog: dict[str, CatalogEntry]
) -> CliCredential | None:
    """环境变量里的官方令牌（``CLAUDE_CODE_OAUTH_TOKEN``），没有则 ``None``。"""

    value = source.env_token()
    if not value:
        return None
    secret_id = _DEFAULT_SECRET_ID[source.id]
    return CliCredential(
        name=str(source.env_token_var),
        kind="oauth_access_token",
        ref=_ref_for(secret_id, catalog),
        secret_id=secret_id,
        value=value,
    )


def _collect(
    source: CliSource,
    home: Path,
    catalog: dict[str, CatalogEntry],
) -> tuple[list[CliCredential], list[str]]:
    """解析一个源的环境变量与候选文件，返回 (凭据, 错误原因列表)；绝不抛栈。"""

    credentials: list[CliCredential] = []
    errors: list[str] = []
    if not source.supported:
        return credentials, errors
    parser = _PARSERS[source.id]
    env_credential = _env_credential(source, catalog)
    if env_credential is not None:
        credentials.append(env_credential)
    for path in source.resolve(home):
        if not path.is_file():
            continue
        try:
            for item in parser(path, catalog):
                if not any(existing.ref == item.ref for existing in credentials):
                    credentials.append(item)
        except CliImportError as exc:
            errors.append(exc.message)
        except (OSError, ValueError, TypeError, KeyError) as exc:  # 格式变更兜底
            errors.append(f"{path.name} 解析失败：{type(exc).__name__}")
    return credentials, errors


def read_source(
    source_id: str,
    *,
    home: str | os.PathLike[str] | None = None,
    entries: list[CatalogEntry] | None = None,
) -> list[CliCredential]:
    """只读解析一个源；文件不存在返回空列表，格式错误抛 :class:`CliImportError`。"""

    source = _source(source_id)
    if not source.supported:
        raise CliImportError("CLI_SOURCE_UNSUPPORTED", source.unsupported_reason, 400)
    catalog = _catalog_index(entries if entries is not None else load_catalog())
    credentials, errors = _collect(source, _home(home), catalog)
    if credentials:
        return credentials
    if errors:
        raise CliImportError("CLI_SOURCE_INVALID", errors[0], 400)
    return []


def scan_sources(
    *,
    home: str | os.PathLike[str] | None = None,
    entries: list[CatalogEntry] | None = None,
) -> list[dict[str, Any]]:
    """扫描全部源（只读）：``[{source, path, status, detected, entries, how_to}]``。

    返回体**不含凭据本体**；``status`` 取值见 :data:`SOURCE_STATUSES`。
    """

    root = _home(home)
    catalog = _catalog_index(entries if entries is not None else load_catalog())
    out: list[dict[str, Any]] = []
    for source in CLI_SOURCES:
        item = source.to_dict(root)
        item.update(
            {
                "detected": False,
                "readable": False,
                "status": "missing",
                "entries": [],
                "error": "",
                "present_files": [],
            }
        )
        if not source.supported:
            # 官方没有可复用令牌路径：不读任何文件，如实说明原因。
            item["status"] = "unsupported"
            item["error"] = source.unsupported_reason
            out.append(item)
            continue
        present = [path for path in source.resolve(root) if path.is_file()]
        item["present_files"] = [str(path) for path in present]
        item["readable"] = bool(present) or bool(source.env_token())
        credentials, errors = _collect(source, root, catalog)
        item["detected"] = bool(credentials)
        item["entries"] = [credential.public() for credential in credentials]
        if credentials:
            item["status"] = "ok"
            item["error"] = errors[0] if errors else ""
            item["action_label"] = ACTION_LABEL_LOGGED_IN
        elif errors:
            item["status"] = "unreadable"
            item["error"] = errors[0]
        elif item["readable"]:
            item["status"] = "empty"
        out.append(item)
    return out


def import_source(
    source_id: str,
    *,
    confirm: bool,
    vault: SecretVault,
    home: str | os.PathLike[str] | None = None,
    entries: list[CatalogEntry] | None = None,
) -> dict[str, Any]:
    """把官方 CLI 的令牌**复制**进保险库（源文件只读、不备份、不修改）。

    ``confirm`` 必须为 ``True``：界面先展示该源的 ``how_to`` / ``risk_note`` 才能继续。
    """

    if not confirm:
        raise CliImportError(
            "CONFIRM_REQUIRED",
            "读取官方 CLI 登录需要显式确认（confirm=true），请先阅读使用说明",
            400,
        )
    source = _source(source_id)
    if not source.supported:
        raise CliImportError("CLI_SOURCE_UNSUPPORTED", source.unsupported_reason, 400)
    catalog = _catalog_index(entries if entries is not None else load_catalog())
    credentials, errors = _collect(source, _home(home), catalog)
    if not credentials:
        if errors:
            raise CliImportError("CLI_SOURCE_UNREADABLE", errors[0], 400)
        raise CliImportError("CLI_SOURCE_EMPTY", f"{source.label} 未检测到可读取的令牌", 404)

    imported: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    written: set[str] = set()
    for credential in credentials:
        if credential.ref in written:
            skipped.append({"name": credential.name, "reason": "同一保险库引用已读取，跳过重复项"})
            continue
        try:
            vault.set(credential.ref, credential.value)
        except Exception as exc:  # 保险库不可用/值非法：如实记录，绝不伪造成功
            skipped.append({"name": credential.name, "reason": f"{type(exc).__name__}: 写入失败"})
            continue
        written.add(credential.ref)
        imported.append({**credential.public(), "configured": True})
    if not imported:
        raise CliImportError("CLI_IMPORT_FAILED", "所有凭据都未能写入保险库", 500)

    return {
        "source": source.id,
        "path": str(source.primary_path(_home(home))),
        "imported": imported,
        "skipped": skipped,
        "how_to": source.how_to,
        "risk_note": source.risk_note or RISK_NOTE,
    }
