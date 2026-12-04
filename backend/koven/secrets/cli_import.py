"""CLI 登录态的**只读**导入（``oauth_cli_import``，08 §2.1）。

红线（写死，不许绕）：

1. **只读**：唯一允许的 IO 是对源文件 ``read_text`` / ``glob``；不写、不改名、
   不备份，更不会把源文件复制进项目目录（测试用 sha256 断言源文件不变）；
2. **不返回凭据本体**：扫描结果只有 ``{name, kind, expires_at?}``，值只在内存里
   从源文件流向 DPAPI 保险库（``vault.set``），不落日志、不进响应；
3. **默认关闭、显式确认**：``import_source`` 必须收到 ``confirm=True`` 才写入；
   每个源都带自己的 ``risk_note``，界面必须先展示 ToS 风险；
4. **格式变了就如实说**：解析失败返回 ``status="unreadable"`` + 原因，绝不抛栈、
   绝不假装 ``detected``；
5. **可测**：路径全部由 ``home`` 参数推导，测试用临时 HOME 造假文件。

支持的 8 个源（路径来自本机 Hermes 0.21.4 的 ``hermes_cli/auth_*.py`` 实现）：

=====================  ==========================================  ================
source id              路径                                        说明
=====================  ==========================================  ================
``codex``              ``$CODEX_HOME`` 或 ``~/.codex/auth.json``   ChatGPT/Codex
``qwen``               ``~/.qwen/oauth_creds.json``                Qwen Code
``hermes``             ``~/.hermes/auth.json``                     Nous Portal 账号库
``claude``             ``~/.claude/.credentials.json``             Claude Code
``gemini``             ``~/.gemini/oauth_creds.json``              Gemini CLI
``gh``                 ``~/.config/gh/hosts.yml``                  GitHub CLI
``cursor``             ``~/.cursor/*.json``（尽力探测）            Cursor
``windsurf``           ``~/.codeium/windsurf/*.json``（尽力探测）  Windsurf
=====================  ==========================================  ================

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
    "CLI_SOURCES",
    "CliCredential",
    "CliImportError",
    "CliSource",
    "RISK_NOTE",
    "SOURCE_STATUSES",
    "import_source",
    "read_source",
    "scan_sources",
]

#: 全局风险提示（导入接口总会带一份；每个源另有更具体的 ``risk_note``）。
RISK_NOTE: Final[str] = (
    "复用本机 CLI 的登录态可能违反对应服务条款（OpenAI Codex / 阿里云百炼 / "
    "GitHub CLI / Anthropic / Google 等），并可能因 token 轮换导致 CLI 掉线；"
    "token 会以 DPAPI 加密写入本应用本地保险库，不上传、不写入日志，但风险自负。"
    "默认关闭，需明确确认后才导入。"
)

#: 探测状态：``ok`` 可导入｜``empty`` 文件在但没识别出凭据｜``unreadable`` 格式变了｜
#: ``partial`` 尽力探测（cursor/windsurf）｜``missing`` 文件不存在。
SOURCE_STATUSES: Final[tuple[str, ...]] = ("ok", "empty", "partial", "unreadable", "missing")

#: 令牌最短长度（16）：避免把布尔/路径/URL 当密钥。
_TOKEN_MIN_LEN: Final[int] = 16
_SAFE_VALUE: Final = re.compile(r"^[A-Za-z0-9._\-~+/=:]{16,4096}$")
_SLUG: Final = re.compile(r"[^A-Za-z0-9_.\-]+")


class CliImportError(ValueError):
    """导入/解析失败（带稳定 ``code`` / ``status_code`` 供 API 映射）。"""

    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class CliSource:
    """一个可导入的 CLI 登录态源。"""

    id: str
    label: str
    candidates: tuple[str, ...]
    docs: str = ""
    risk_note: str = ""
    #: 目录型环境变量覆盖（Codex 的 ``CODEX_HOME``）。
    env_var: str = ""
    env_filenames: tuple[str, ...] = ()
    #: 目录型「尽力探测」：候选文件都不存在时再 glob 这些模式。
    probe_globs: tuple[str, ...] = ()
    best_effort: bool = False

    def resolve(self, home: Path) -> list[Path]:
        """该源在本机可能的文件（展开环境变量与 glob，去重保序）。"""

        if self.env_var:
            override = os.environ.get(self.env_var, "").strip()
            if override:
                base = Path(override).expanduser()
                return [base / name for name in self.env_filenames]
        found: list[Path] = [home / relative for relative in self.candidates]
        for pattern in self.probe_globs:
            try:
                found.extend(sorted((home / pattern).parent.glob(Path(pattern).name)))
            except OSError:
                continue
        unique: list[Path] = []
        seen: set[str] = set()
        for path in found:
            key = str(path)
            if key not in seen:
                seen.add(key)
                unique.append(path)
        return unique

    def primary_path(self, home: Path) -> Path:
        paths = self.resolve(home)
        return paths[0] if paths else home / self.candidates[0]

    def to_dict(self, home: Path) -> dict[str, Any]:
        return {
            "source": self.id,
            "label": self.label,
            "path": str(self.primary_path(home)),
            "docs": self.docs,
            "risk_note": self.risk_note,
        }


CLI_SOURCES: Final[tuple[CliSource, ...]] = (
    CliSource(
        "codex",
        "Codex CLI",
        (".codex/auth.json",),
        docs="https://github.com/openai/codex",
        risk_note=(
            "复用 Codex/ChatGPT 订阅登录态可能违反 OpenAI 服务条款；"
            "token 轮换会让 Codex CLI 掉线。"
        ),
        env_var="CODEX_HOME",
        env_filenames=("auth.json",),
    ),
    CliSource(
        "qwen",
        "Qwen Code",
        (".qwen/oauth_creds.json",),
        docs="https://github.com/QwenLM/qwen-code",
        risk_note=(
            "复用 Qwen Code 的 OAuth 凭据可能违反阿里云百炼服务条款；"
            "access_token 有效期短，过期后需重新导入。"
        ),
    ),
    CliSource(
        "hermes",
        "Hermes Agent 账号库",
        (".hermes/auth.json",),
        docs="https://hermes-agent.nousresearch.com/docs",
        risk_note=(
            "复用 Hermes 账号库（Nous Portal 等）可能违反对应服务条款；"
            "只导入 access_token/api_key，不改动 Hermes 自身配置。"
        ),
    ),
    CliSource(
        "claude",
        "Claude Code",
        (".claude/.credentials.json",),
        docs="https://docs.anthropic.com/en/docs/claude-code",
        risk_note=(
            "复用 Claude Code 的 OAuth 凭据可能违反 Anthropic 服务条款；"
            "Anthropic 限制把订阅凭据用于第三方客户端。"
        ),
    ),
    CliSource(
        "gemini",
        "Gemini CLI",
        (".gemini/oauth_creds.json",),
        docs="https://github.com/google-gemini/gemini-cli",
        risk_note=(
            "复用 Gemini CLI 的 OAuth 凭据可能违反 Google 服务条款；"
            "access_token 一小时后过期，需重新导入。"
        ),
    ),
    CliSource(
        "gh",
        "GitHub CLI",
        (".config/gh/hosts.yml",),
        docs="https://cli.github.com/manual/gh_auth_login",
        risk_note="复用 gh 的 oauth_token 会获得你 GitHub 账号的同等权限，注意最小权限原则。",
    ),
    CliSource(
        "cursor",
        "Cursor",
        (".cursor/auth.json", ".cursor/cli-config.json", ".cursor/token.json"),
        docs="https://cursor.com",
        risk_note=(
            "Cursor 没有公开的凭据格式，只能尽力探测本地文件；"
            "复用其登录态可能违反 Cursor 服务条款。"
        ),
        probe_globs=(".cursor/*.json",),
        best_effort=True,
    ),
    CliSource(
        "windsurf",
        "Windsurf (Codeium)",
        (
            ".codeium/windsurf/auth.json",
            ".codeium/windsurf/credentials.json",
            ".codeium/windsurf/token.json",
        ),
        docs="https://windsurf.com",
        risk_note=(
            "Windsurf 没有公开的凭据格式，只能尽力探测本地文件；"
            "复用其登录态可能违反 Codeium 服务条款。"
        ),
        probe_globs=(".codeium/windsurf/*.json",),
        best_effort=True,
    ),
)

#: 每个源解析后的默认供应商 id（决定写进哪个 ``cred:provider:<id>``）。
_DEFAULT_SECRET_ID: Final[dict[str, str]] = {
    "codex": "openai",
    "qwen": "qwen",
    "hermes": "nous",
    "claude": "anthropic",
    "gemini": "gemini",
    "gh": "github",
    "cursor": "cursor",
    "windsurf": "windsurf",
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

#: 明确不导入的键（refresh/id token 单独管理，避免覆盖 access_token）。
_SKIP_KEYS: Final[frozenset[str]] = frozenset({"refresh_token", "refreshToken", "id_token"})


@dataclass(frozen=True, slots=True)
class CliCredential:
    """一条待导入凭据：值只在内存里，``repr`` 也不会带出来。"""

    name: str
    kind: str
    ref: str
    secret_id: str
    value: str = field(repr=False, default="")
    expires_at: str = ""

    def public(self) -> dict[str, str]:
        """对外表示（去掉值），只给名称/种类/引用/过期时间。"""
        payload = {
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
    """Qwen Code ``oauth_creds.json``：只导入 access_token（refresh 单独管理）。"""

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


def _parse_claude(path: Path, catalog: dict[str, CatalogEntry]) -> list[CliCredential]:
    """Claude Code ``.credentials.json``：``claudeAiOauth`` 块（camelCase）。"""

    payload = _read_json(path)
    tokens = _walk_tokens(payload)
    if not tokens:
        raise CliImportError(
            "CLI_SOURCE_INVALID", f"{path.name} 里没有识别到 accessToken（格式可能已变更）", 400
        )
    return _credentials_from_tokens(
        tokens, fallback_id=_DEFAULT_SECRET_ID["claude"], catalog=catalog
    )


def _parse_gemini(path: Path, catalog: dict[str, CatalogEntry]) -> list[CliCredential]:
    """Gemini CLI ``oauth_creds.json``（Google OAuth snake_case）。"""

    payload = _read_json(path)
    access = payload.get("access_token")
    if not _token_like(access):
        raise CliImportError("CLI_SOURCE_INVALID", f"{path.name} 缺少 access_token", 400)
    secret_id = _DEFAULT_SECRET_ID["gemini"]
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


def _parse_hermes(path: Path, catalog: dict[str, CatalogEntry]) -> list[CliCredential]:
    """Hermes ``auth.json``：账号库结构随版本变化，递归令牌扫描保持容错。

    provider 从路径里最近的已知 id 推断（``{"accounts": {"nous": {...}}}`` → nous），
    推断不出时落到 Nous Portal（Hermes 的默认账号体系）。
    """

    payload = _read_json(path)
    tokens = _walk_tokens(payload)
    if not tokens:
        raise CliImportError(
            "CLI_SOURCE_INVALID", f"{path.name} 里没有识别到任何令牌（格式可能已变更）", 400
        )
    return _credentials_from_tokens(
        tokens, fallback_id=_DEFAULT_SECRET_ID["hermes"], catalog=catalog
    )


def _parse_generic_json(
    path: Path,
    catalog: dict[str, CatalogEntry],
    *,
    source_id: str,
) -> list[CliCredential]:
    """Cursor / Windsurf 的尽力探测：任何 JSON 里的令牌键都试一次。"""

    payload = _read_json(path)
    tokens = _walk_tokens(payload)
    if not tokens:
        raise CliImportError(
            "CLI_SOURCE_NO_TOKEN", f"{path.name} 里没有识别到令牌（尽力探测，格式未知）", 400
        )
    return _credentials_from_tokens(
        tokens, fallback_id=_DEFAULT_SECRET_ID[source_id], catalog=catalog
    )


_GH_HOST_LINE = re.compile(r"^([A-Za-z0-9_.\-]+):\s*$")
_GH_KV_LINE = re.compile(r"^\s+([A-Za-z0-9_.\-]+):\s*(.+?)\s*$")


def _parse_gh(path: Path, catalog: dict[str, CatalogEntry]) -> list[CliCredential]:
    """``hosts.yml`` 极简解析（不引入 PyYAML）：取每个 host 的 ``oauth_token``。"""

    text = _read_text(path)
    secret_id = _DEFAULT_SECRET_ID["gh"]
    entries: list[CliCredential] = []
    host = ""
    for line in text.splitlines():
        host_match = _GH_HOST_LINE.match(line.rstrip())
        if host_match:
            host = host_match.group(1)
            continue
        kv = _GH_KV_LINE.match(line.rstrip())
        if not kv:
            continue
        key, raw_value = kv.group(1), kv.group(2).strip().strip("'\"")
        if key != "oauth_token" or not _token_like(raw_value):
            continue
        entries.append(
            CliCredential(
                name=f"{host or 'github.com'}.oauth_token",
                kind="oauth_token",
                ref=_ref_for(secret_id, catalog),
                secret_id=secret_id,
                value=raw_value,
            )
        )
    if not entries:
        raise CliImportError("CLI_SOURCE_INVALID", f"{path.name} 里没有 oauth_token", 400)
    entries.sort(key=lambda item: not item.name.startswith("github.com"))
    return entries


_PARSERS: Final[dict[str, Callable[[Path, dict[str, CatalogEntry]], list[CliCredential]]]] = {
    "codex": _parse_codex,
    "qwen": _parse_qwen,
    "hermes": _parse_hermes,
    "claude": _parse_claude,
    "gemini": _parse_gemini,
    "gh": _parse_gh,
    "cursor": lambda path, catalog: _parse_generic_json(path, catalog, source_id="cursor"),
    "windsurf": lambda path, catalog: _parse_generic_json(path, catalog, source_id="windsurf"),
}


# ---------------------------------------------------------------------------
# 对外 API
# ---------------------------------------------------------------------------


def _collect(
    source: CliSource,
    home: Path,
    catalog: dict[str, CatalogEntry],
) -> tuple[list[CliCredential], list[str]]:
    """解析一个源的全部候选文件，返回 (凭据, 错误原因列表)；绝不抛栈。"""

    parser = _PARSERS[source.id]
    credentials: list[CliCredential] = []
    errors: list[str] = []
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
    """扫描全部源（只读）：``[{source, path, status, detected, entries:[{name,kind}]}]``。

    返回体**不含凭据本体**；``status`` 取值见 :data:`SOURCE_STATUSES`。
    """

    root = _home(home)
    catalog = _catalog_index(entries if entries is not None else load_catalog())
    out: list[dict[str, Any]] = []
    for source in CLI_SOURCES:
        present = [path for path in source.resolve(root) if path.is_file()]
        item = source.to_dict(root)
        item.update(
            {
                "detected": False,
                "readable": bool(present),
                "status": "missing",
                "entries": [],
                "error": "",
                "present_files": [str(path) for path in present],
            }
        )
        if not present:
            out.append(item)
            continue
        credentials, errors = _collect(source, root, catalog)
        item["detected"] = bool(credentials)
        item["entries"] = [credential.public() for credential in credentials]
        if credentials:
            item["status"] = "partial" if (errors and source.best_effort) else "ok"
            item["error"] = errors[0] if errors else ""
        elif errors:
            item["status"] = "unreadable"
            item["error"] = errors[0]
        else:
            item["status"] = "partial" if source.best_effort else "empty"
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
    """把源里的凭据**复制**进保险库（源文件只读、不备份、不修改）。

    ``confirm`` 必须为 ``True``：界面先展示该源的 ``risk_note`` 才能继续。
    """

    if not confirm:
        raise CliImportError(
            "CONFIRM_REQUIRED",
            "导入 CLI 登录态需要显式确认（confirm=true），请先阅读风险说明",
            400,
        )
    source = _source(source_id)
    catalog = _catalog_index(entries if entries is not None else load_catalog())
    credentials, errors = _collect(source, _home(home), catalog)
    if not credentials:
        if errors:
            raise CliImportError("CLI_SOURCE_UNREADABLE", errors[0], 400)
        raise CliImportError("CLI_SOURCE_EMPTY", f"{source.label} 未检测到可导入的凭据", 404)

    imported: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    written: set[str] = set()
    for credential in credentials:
        if credential.ref in written:
            skipped.append({"name": credential.name, "reason": "同一保险库引用已导入，跳过重复项"})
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
        "risk_note": source.risk_note or RISK_NOTE,
    }
