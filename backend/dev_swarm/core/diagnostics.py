"""诊断包（B-B4）：在**本机**打包排障所需事实，不联网、不碰凭据。

设计约束：

- **只读**：不迁移数据库、不创建日志、不改配置；
- **白名单**：只收系统/版本/日志尾部/DB 迁移版本/能力探测，绝不递归打包数据根。
  ``.env``、``config/secrets.dpapi``、``config.yaml``、``engine.json``、会话/聊天内容
  一律不进包；
- **脱敏**：日志可能被第三方库写入密钥，出包前统一过一遍
  :func:`redact_report_text`（复用 ``storage.logging_setup`` 的 ``sk-* / Bearer / AIza /
  ghp_`` 规则，并补充通用 ``key=value`` / JSON 字段 / URL userinfo）；
- 分层：本模块属于 ``core``（2），可依赖 ``storage``（1）与 ``schemas``；API 层只做
  HTTP 映射，文件读取与 zip 组装都在这里（见 ARCHITECTURE §2）。
"""

from __future__ import annotations

import io
import json
import os
import platform
import re
import sqlite3
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Final, Mapping, Sequence

from dev_swarm import __version__ as APP_VERSION
from dev_swarm.core.migrations import MIGRATIONS, current_version
from dev_swarm.storage.logging_setup import redact_secrets
from dev_swarm.storage.paths import AppPaths

__all__ = [
    "DIAGNOSTICS_SCHEMA_VERSION",
    "build_diagnostics_archive",
    "redact_report_text",
]

#: 诊断包结构版本；字段只追加，不改名（前端/客服脚本按此解析）。
DIAGNOSTICS_SCHEMA_VERSION: Final = 1

#: 单个日志文件最多带出的字节/行数：够定位，又不会把整份日志塞进 zip。
MAX_LOG_BYTES: Final = 256 * 1024
MAX_LOG_LINES: Final = 500

#: 诊断包里允许出现的日志文件名（数据根 ``logs/`` 下）；顺序即 zip 内顺序。
_LOG_FILES: Final[tuple[tuple[str, str], ...]] = (
    ("backend.log", "logs/backend.log.tail.txt"),
    ("renderer-crash.log", "logs/renderer-crash.log.tail.txt"),
    ("sidecar-crash.log", "logs/sidecar-crash.log.tail.txt"),
)

# ---------------------------------------------------------------------------
# 脱敏
# ---------------------------------------------------------------------------

_SECRET_KEY_WORDS: Final = (
    "api_key",
    "apikey",
    "access_key",
    "secret_key",
    "client_secret",
    "password",
    "passwd",
    "credential",
    "access_token",
    "refresh_token",
    "auth_token",
)

#: ``KEY=value`` / ``export KEY=value``（.env 形态，整行值打码）。
_ENV_ASSIGN: Final = re.compile(
    r"(?im)^(\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_.-]*)\s*=\s*)(.+)$"
)
#: ``api_key: value`` / ``token=value`` 等行内形态（只打码值）。
_INLINE_ASSIGN: Final = re.compile(
    r"(?i)\b(" + "|".join(re.escape(word) for word in _SECRET_KEY_WORDS) + r")(\s*[:=]\s*)([\"']?)([^\s\"',;]+)(\3)"
)
#: JSON 字段：``"api_key": "...."``。
_JSON_FIELD: Final = re.compile(
    r"(?i)(\"[^\"]*(?:" + "|".join(re.escape(word) for word in _SECRET_KEY_WORDS) + r")[^\"]*\"\s*:\s*\")([^\"]*)(\")"
)
#: URL userinfo：``https://user:pass@host``。
_URL_USERINFO: Final = re.compile(r"(?i)\b(https?://)([^/\s:@]+):([^@\s/]+)@")
#: 私钥块（多行）。
_PRIVATE_KEY: Final = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
    re.DOTALL,
)


def _mask_inline(match: re.Match[str]) -> str:
    return f"{match.group(1)}{match.group(2)}[REDACTED]"


def _mask_json_field(match: re.Match[str]) -> str:
    return f"{match.group(1)}[REDACTED]{match.group(3)}"


def _mask_env_line(match: re.Match[str]) -> str:
    name = match.group(2).upper()
    if any(word.upper().replace("_", "") in name.replace("_", "") for word in _SECRET_KEY_WORDS):
        return f"{match.group(1)}[REDACTED]"
    return match.group(0)


def _mask_url_userinfo(match: re.Match[str]) -> str:
    return f"{match.group(1)}[REDACTED]@"


def redact_report_text(text: object) -> str:
    """把诊断文本里可识别的凭据替换成占位符（幂等，绝不移除整行上下文）。

    先走仓库统一规则（``sk-*`` / ``Bearer`` / ``AIza*`` / ``ghp_*``），再补充诊断包
    特有的通用键值、JSON 字段、URL userinfo 与私钥块。未知格式无法保证 100% 命中，
    因此诊断包本身只收白名单文件，不收 ``.env`` / 密钥库。
    """

    result = redact_secrets(text)
    result = _PRIVATE_KEY.sub("[REDACTED PRIVATE KEY]", result)
    result = _URL_USERINFO.sub(_mask_url_userinfo, result)
    result = _ENV_ASSIGN.sub(_mask_env_line, result)
    result = _JSON_FIELD.sub(_mask_json_field, result)
    result = _INLINE_ASSIGN.sub(_mask_inline, result)
    return result


# ---------------------------------------------------------------------------
# 采集
# ---------------------------------------------------------------------------


def _system_info(package_version: str | None) -> dict[str, Any]:
    """系统与解释器事实；不读环境变量（可能含凭据）。"""

    return {
        "app": "Koven",
        "app_version": APP_VERSION,
        "package_version": package_version,
        "python_version": platform.python_version(),
        "python_implementation": platform.python_implementation(),
        "executable": redact_report_text(sys.executable),
        "platform": sys.platform,
        "platform_detail": platform.platform(),
        "system": platform.system(),
        "release": platform.release(),
        "version": platform.version(),
        "machine": platform.machine(),
        "processor": platform.processor(),
        "cpu_count": os.cpu_count(),
        "frozen": bool(getattr(sys, "frozen", False)),
    }


def _db_info(paths: AppPaths) -> dict[str, Any]:
    """只读读取 schema_migrations 的最新版本；不打开业务数据、不执行迁移。"""

    path = paths.db_path
    known_max = max(version for version, _sql, _desc in MIGRATIONS)
    info: dict[str, Any] = {
        "path": str(path),
        "exists": path.is_file(),
        "size_bytes": path.stat().st_size if path.is_file() else 0,
        "migration_version": None,
        "migration_name": None,
        "applied_at": None,
        "known_max_version": known_max,
        "error": None,
    }
    if not path.is_file():
        return info
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=2.0)
        info["migration_version"] = current_version(conn)
        row = conn.execute(
            "SELECT version, name, applied_at FROM schema_migrations ORDER BY version DESC LIMIT 1"
        ).fetchone()
        if row is not None:
            info["migration_version"] = int(row[0])
            info["migration_name"] = str(row[1])
            info["applied_at"] = float(row[2])
    except (sqlite3.Error, OSError, ValueError) as exc:
        # DB 损坏/被独占时不拖垮诊断包：如实写错误类型与消息（已脱敏）。
        info["error"] = redact_report_text(f"{type(exc).__name__}: {exc}")
    finally:
        if conn is not None:
            conn.close()
    return info


def _read_tail(path: Path) -> tuple[str, bool, int]:
    """读文件尾部（字节与行数双上限）；返回 ``(text, truncated, raw_bytes)``。"""

    size = path.stat().st_size
    truncated = size > MAX_LOG_BYTES
    with path.open("rb") as handle:
        if truncated:
            handle.seek(size - MAX_LOG_BYTES)
        raw = handle.read()
    text = raw.decode("utf-8", errors="replace")
    if truncated:
        # 从随机字节位置开始会截断第一行；丢掉半行，避免误导。
        newline = text.find("\n")
        if newline >= 0:
            text = text[newline + 1 :]
    lines = text.splitlines()
    if len(lines) > MAX_LOG_LINES:
        lines = lines[-MAX_LOG_LINES:]
        truncated = True
    cleaned = redact_report_text("\n".join(lines))
    if cleaned:
        cleaned += "\n"
    return cleaned, truncated, len(raw)


def _collect_logs(paths: AppPaths) -> tuple[dict[str, Any], dict[str, str]]:
    """白名单读取 ``logs/`` 下三个诊断文件；返回元信息与待写入内容。"""

    meta: dict[str, Any] = {"included": [], "files": {}}
    payloads: dict[str, str] = {}
    for source_name, archive_name in _LOG_FILES:
        source = paths.logs_dir / source_name
        entry: dict[str, Any] = {
            "source": source_name,
            "archive_path": archive_name,
            "included": False,
            "lines": 0,
            "bytes": 0,
            "truncated": False,
            "error": None,
        }
        try:
            if not source.is_file():
                entry["error"] = "missing"
                meta["files"][source_name] = entry
                continue
            text, truncated, raw_bytes = _read_tail(source)
        except OSError as exc:
            entry["error"] = redact_report_text(f"{type(exc).__name__}: {exc}")
            meta["files"][source_name] = entry
            continue
        entry.update(
            {
                "included": True,
                "lines": text.count("\n"),
                "bytes": raw_bytes,
                "truncated": truncated,
            }
        )
        meta["files"][source_name] = entry
        meta["included"].append(archive_name)
        payloads[archive_name] = text
    return meta, payloads


def _sanitize_capabilities(
    capabilities: Sequence[Mapping[str, Any]] | None,
) -> list[dict[str, Any]]:
    """只保留能力探测的公开字段；reason 过脱敏并截断。"""

    allowed = (
        "id",
        "name",
        "tools",
        "enabled",
        "disableable",
        "risk",
        "available",
        "degraded",
        "code",
        "codes",
        "reason",
    )
    items: list[dict[str, Any]] = []
    for item in capabilities or ():
        safe: dict[str, Any] = {}
        for key in allowed:
            if key not in item:
                continue
            value = item[key]
            if key == "reason" and isinstance(value, str):
                value = redact_report_text(value)[:500]
            elif key == "tools" and isinstance(value, (list, tuple)):
                value = [str(tool) for tool in value]
            elif key == "codes" and isinstance(value, (list, tuple)):
                value = [str(code) for code in value]
            elif key in {"enabled", "disableable", "available", "degraded"}:
                value = bool(value)
            elif value is not None:
                value = str(value) if key in {"id", "name", "risk", "code"} else value
            safe[key] = value
        items.append(safe)
    return items


def _readme() -> str:
    return (
        "Koven diagnostics bundle\n"
        "========================\n\n"
        "Generated locally on this machine; it is never uploaded automatically.\n\n"
        "Contents:\n"
        "- diagnostics.json: app/system versions, data paths, database migration version,\n"
        "  log summary and capability probe results.\n"
        "- capabilities.json: built-in capability probe details.\n"
        "- logs/*.tail.txt: redacted tails of recent local logs (if present).\n\n"
        "Deliberately excluded: .env, config/secrets.dpapi, config.yaml, engine.json,\n"
        "provider credentials, chat/session content and any other user files.\n"
    )


def build_diagnostics_archive(
    *,
    package_version: str | None = None,
    capabilities: Sequence[Mapping[str, Any]] | None = None,
    paths: AppPaths | None = None,
) -> tuple[str, bytes]:
    """组装诊断 zip，返回 ``(filename, bytes)``；纯内存操作，不写磁盘。"""

    app_paths = paths if paths is not None else AppPaths(create=False)
    logs_meta, log_payloads = _collect_logs(app_paths)
    caps = _sanitize_capabilities(capabilities)
    generated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

    diagnostics: dict[str, Any] = {
        "schema": DIAGNOSTICS_SCHEMA_VERSION,
        "generated_at": generated_at,
        "system": _system_info(package_version),
        "process": {
            "pid": os.getpid(),
            "cwd": redact_report_text(os.getcwd()),
        },
        "paths": {
            "home": str(app_paths.root),
            "logs": str(app_paths.logs_dir),
            "db": str(app_paths.db_dir),
        },
        "database": _db_info(app_paths),
        "logs": logs_meta,
        "capabilities": caps,
    }

    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr("README.txt", _readme())
        bundle.writestr(
            "diagnostics.json",
            json.dumps(diagnostics, ensure_ascii=False, indent=2) + "\n",
        )
        bundle.writestr(
            "capabilities.json",
            json.dumps({"capabilities": caps}, ensure_ascii=False, indent=2) + "\n",
        )
        for archive_name, text in log_payloads.items():
            bundle.writestr(archive_name, text)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return f"koven-diagnostics-{stamp}.zip", archive.getvalue()
