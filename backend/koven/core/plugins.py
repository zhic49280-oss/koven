"""Swarm 插件管理器：扫描、安装、启停与卸载本地插件（P3 / ADR-8）。

插件目录格式（v1 只支持本地文件夹 / zip，不做市场）::

    plugins/<id>/
      plugin.json   {id,name,version,description,author,skills:[],mcp:[],prompts:[]}
      skills/*.md   与 skills/ 相同的 YAML frontmatter
      mcp.json      可选（额外 MCP 条目）
      prompts/*.md  可选

关键约定：

- ``plugin.json`` 的 ``id`` 必须匹配 ``^[a-z0-9][a-z0-9-]{1,63}$``，且与目录名一致；
- ``skills`` / ``prompts`` 里引用的相对路径必须真实存在，且解析后不得逃出插件目录；
- 启用状态写在 ``config/plugins.json``（``{"version": 1, "enabled": [...]}``），
  该文件不在 :class:`~koven.storage.config_store.ConfigStore` 白名单内，因此由本模块
  用同样的「临时文件 + fsync + os.replace」方式原子写；
- 已启用插件的 skills 通过 :class:`PluginSkillsManager` 追加到 ``SkillsManager`` 的扫描
  结果中（skill id 形如 ``plugin/<plugin_id>/skills/xxx``），无需复制文件；
- 插件声明的 MCP 条目在启用时真正写入 ``config/mcp_servers.json``（走
  :class:`~koven.storage.config_store.ConfigStore` 的锁内读-改-写）：保留用户已有条目，
  同 id 已存在则跳过并记录（不劫持 catalog / 手动安装的 Server），禁用 / 卸载时只删除
  ``source == plugin:<id>`` 的条目；
- 插件声明的 ``env`` 明文**绝不落盘**到 mcp_servers.json：当前只登记 Server，env 仅存在于
  plugin.json，合并报告里以 ``ignored_env`` 显式列出，交由后续凭据保险库接线处理。

分层：本模块属于 ``core``，持有全部文件 IO；``api`` 只做 HTTP 映射。
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import tempfile
import threading
import time
import zipfile
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Final

from ..integrations.mcp_client import (
    MCP_SERVERS_FILENAME,
    MCPConfigError,
    validate_server_id,
)
from ..storage.config_store import ConfigStore
from ..storage.paths import AppPaths
from ..storage.runtime_settings import load_runtime_config, plugins_allowlist
from .skills_manager import SkillsManager

logger = logging.getLogger(__name__)

__all__ = [
    "PLUGIN_MANIFEST_FILENAME",
    "PLUGIN_MCP_FILENAME",
    "PLUGINS_CONFIG_FILENAME",
    "PLUGIN_ID_PATTERN",
    "PLUGIN_SKILL_SOURCE",
    "PluginError",
    "PluginManager",
    "PluginSkillsManager",
    "create_skills_manager",
    "merge_mcp_entries",
    "merge_plugin_mcp",
    "validate_plugin_id",
]

PLUGIN_MANIFEST_FILENAME: Final = "plugin.json"
PLUGIN_MCP_FILENAME: Final = "mcp.json"
#: 插件启用状态配置文件（与 ``config/skills.json`` 同级，但不在 ConfigStore 白名单）。
PLUGINS_CONFIG_FILENAME: Final = "plugins.json"
#: 插件目录里的 SKILL.md 来源标记，API 层原样展示。
PLUGIN_SKILL_SOURCE: Final = "plugin"

#: ADR-8 / impl-spec §6.2 规定的插件 id（2~64 字符，小写字母/数字/连字符）。
PLUGIN_ID_PATTERN: Final = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")
#: 与 ``mcp_client`` 保持一致的 Server id 规则（允许下划线）。
_MCP_ID_PATTERN: Final = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_RISK_LEVELS: Final[tuple[str, ...]] = ("low", "medium", "high")
#: 单个 zip 解压后的体积上限，避免压缩炸弹塞满用户盘。
_MAX_ZIP_BYTES: Final = 64 * 1024 * 1024
#: ``config/plugins.json`` 跨实例的写锁（每请求新建 manager，锁必须模块级）。
_CONFIG_LOCK: Final = threading.Lock()
#: 已经 warning 过的 ``plugins.enabled`` 未知插件名（每进程只报一次，避免刷屏）。
_ALLOWLIST_WARNED: Final[set[str]] = set()


class PluginError(Exception):
    """结构化插件错误：稳定 ``code`` + HTTP 状态，供 API 原样映射。

    与 :class:`koven.core.skills_manager.SkillError` 同形：``to_dict()`` 直接作为
    ``HTTPException.detail``，前端按 ``code`` 分支而不是解析中文文案。
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        hint: str = "",
        status_code: int = 400,
        plugin_id: str | None = None,
        path: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
        self.status_code = int(status_code)
        self.plugin_id = plugin_id
        self.path = path

    def to_dict(self) -> dict[str, str]:
        detail = {"code": self.code, "message": self.message, "hint": self.hint}
        if self.plugin_id is not None:
            detail["plugin_id"] = self.plugin_id
        if self.path is not None:
            detail["path"] = self.path
        return detail

    def __repr__(self) -> str:  # pragma: no cover - 调试辅助
        return f"PluginError(code={self.code!r}, plugin_id={self.plugin_id!r})"


def validate_plugin_id(value: object) -> str:
    """校验插件 id；非法时抛 422 ``INVALID_PLUGIN_ID``。"""
    if not isinstance(value, str) or not PLUGIN_ID_PATTERN.match(value):
        raise PluginError(
            "INVALID_PLUGIN_ID",
            f"非法插件 id：{value!r}",
            hint="只允许小写字母、数字与连字符，2~64 字符，且以字母/数字开头",
            status_code=422,
        )
    return value


# ---------------------------------------------------------------------------
# 路径与 manifest 校验
# ---------------------------------------------------------------------------


def _resolve_member(base: Path, relative: object, *, field: str) -> tuple[Path, str]:
    """把 manifest 里的相对路径解析到插件目录内，返回 ``(绝对路径, posix 相对路径)``。

    拒绝绝对路径、盘符、``..`` 与符号链接逃逸；引用的文件/目录必须存在。
    """
    if not isinstance(relative, str) or not relative.strip():
        raise PluginError(
            "PLUGIN_FILE_MISSING",
            f"{field} 中存在空路径",
            hint="请填写相对插件根目录的文件路径，例如 skills/example.md",
            status_code=422,
        )
    text = relative.strip().replace("\\", "/")
    pure = PurePosixPath(text)
    if pure.is_absolute() or ".." in pure.parts:
        raise PluginError(
            "PLUGIN_PATH_ESCAPE",
            f"{field} 引用越界：{relative!r}",
            hint="插件只能引用自身目录内的文件，禁止绝对路径与 '..'",
            status_code=422,
        )
    root = base.resolve()
    candidate = (root / Path(*pure.parts)).resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise PluginError(
            "PLUGIN_PATH_ESCAPE",
            f"{field} 引用越界：{relative!r} -> {candidate}",
            status_code=422,
        ) from exc
    if not candidate.exists():
        raise PluginError(
            "PLUGIN_FILE_MISSING",
            f"{field} 引用的文件不存在：{relative}",
            hint=f"插件目录：{root}",
            status_code=422,
            path=str(candidate),
        )
    return candidate, candidate.relative_to(root).as_posix()


def _normalize_refs(
    raw: object,
    plugin_dir: Path,
    *,
    field: str,
    auto_dir: str,
) -> list[str]:
    """校验 skills / prompts 引用，返回去重后的 posix 相对路径列表。

    - 显式列表项可以是文件，也可以是目录（目录递归展开 ``*.md``）；
    - 显式列表为空时，自动扫描 ``<plugin>/<auto_dir>/`` 下的 ``*.md``（ADR-8 的目录约定）。
    """
    if raw is None:
        items: list[object] = []
    elif isinstance(raw, list):
        items = list(raw)
    else:
        raise PluginError(
            "PLUGIN_MANIFEST_INVALID",
            f"manifest 字段 {field} 必须是字符串数组",
            status_code=422,
        )

    out: list[str] = []
    for item in items:
        resolved, relative = _resolve_member(plugin_dir, item, field=field)
        if resolved.is_dir():
            for child in sorted(resolved.rglob("*.md")):
                if child.is_file():
                    out.append(child.relative_to(plugin_dir.resolve()).as_posix())
            continue
        if resolved.suffix.lower() != ".md":
            raise PluginError(
                "PLUGIN_MANIFEST_INVALID",
                f"{field} 只接受 Markdown 文件：{relative}",
                status_code=422,
            )
        out.append(relative)

    if not out:
        directory = plugin_dir / auto_dir
        if directory.is_dir():
            for child in sorted(directory.rglob("*.md")):
                if child.is_file():
                    out.append(child.relative_to(plugin_dir.resolve()).as_posix())

    # 去重但保留声明顺序，方便前端稳定展示。
    seen: set[str] = set()
    deduped: list[str] = []
    for item in out:
        if item not in seen:
            seen.add(item)
            deduped.append(item)
    return deduped


def _normalize_mcp_entry(raw: object, plugin_id: str) -> dict[str, Any]:
    """把插件声明的一条 MCP 条目收敛到白名单字段（不 spawn、不落盘）。"""
    if not isinstance(raw, Mapping):
        raise PluginError(
            "PLUGIN_MCP_INVALID",
            "mcp 条目必须是 JSON 对象",
            status_code=422,
            plugin_id=plugin_id,
        )
    server_id = raw.get("id")
    if not isinstance(server_id, str) or not _MCP_ID_PATTERN.match(server_id):
        raise PluginError(
            "PLUGIN_MCP_INVALID",
            f"非法 MCP Server id：{server_id!r}",
            hint="只允许小写字母、数字、下划线与连字符，且以字母/数字开头（≤64）",
            status_code=422,
            plugin_id=plugin_id,
        )
    command = raw.get("command")
    if not isinstance(command, str) or not command.strip():
        raise PluginError(
            "PLUGIN_MCP_INVALID",
            f"MCP 条目 {server_id} 缺少 command",
            status_code=422,
            plugin_id=plugin_id,
        )
    args_raw = raw.get("args", [])
    if args_raw is None:
        args_raw = []
    if isinstance(args_raw, str) or not isinstance(args_raw, (list, tuple)):
        raise PluginError(
            "PLUGIN_MCP_INVALID",
            f"MCP 条目 {server_id} 的 args 必须是字符串数组",
            status_code=422,
            plugin_id=plugin_id,
        )
    args: list[str] = []
    for item in args_raw:
        if not isinstance(item, str):
            raise PluginError(
                "PLUGIN_MCP_INVALID",
                f"MCP 条目 {server_id} 的 args 只能包含字符串",
                status_code=422,
                plugin_id=plugin_id,
            )
        args.append(item)

    risk = raw.get("risk_level", "medium")
    if risk not in _RISK_LEVELS:
        raise PluginError(
            "PLUGIN_MCP_INVALID",
            f"MCP 条目 {server_id} 的 risk_level 非法：{risk!r}",
            hint="允许：low / medium / high",
            status_code=422,
            plugin_id=plugin_id,
        )

    entry: dict[str, Any] = {
        "id": server_id,
        "name": str(raw.get("name") or server_id),
        "description": str(raw.get("description") or ""),
        "command": command.strip(),
        "args": args,
        "cwd": str(raw.get("cwd") or ""),
        "enabled": bool(raw.get("enabled", True)),
        "risk_level": risk,
        "source": f"plugin:{plugin_id}",
    }
    # TODO(P3-T3.5)：env 明文不应长期留在 plugin.json / mcp_servers.json，
    # 真正写入配置时必须经 mcp_client.upsert_server + DPAPI 保险库转成 secret ref。
    env = raw.get("env")
    if env is not None:
        if not isinstance(env, Mapping) or any(
            not isinstance(key, str) or not isinstance(value, str) for key, value in env.items()
        ):
            raise PluginError(
                "PLUGIN_MCP_INVALID",
                f"MCP 条目 {server_id} 的 env 必须是字符串映射",
                status_code=422,
                plugin_id=plugin_id,
            )
        entry["env"] = dict(env)
    return entry


def _load_mcp_entries(manifest_mcp: object, plugin_dir: Path, plugin_id: str) -> list[dict[str, Any]]:
    """合并 ``plugin.json.mcp`` 与可选的 ``mcp.json``（后者在 manifest 未声明时生效）。"""
    raw: object = manifest_mcp
    if raw in (None, [], ()):
        mcp_file = plugin_dir / PLUGIN_MCP_FILENAME
        if mcp_file.is_file():
            try:
                payload = json.loads(mcp_file.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise PluginError(
                    "PLUGIN_MCP_INVALID",
                    f"mcp.json 无法解析：{exc}",
                    status_code=422,
                    plugin_id=plugin_id,
                    path=str(mcp_file),
                ) from exc
            if isinstance(payload, Mapping):
                if "id" in payload and "command" in payload:
                    raw = [payload]
                else:
                    raw = payload.get("servers", payload.get("mcp", []))
            elif isinstance(payload, list):
                raw = payload
            else:
                raise PluginError(
                    "PLUGIN_MCP_INVALID",
                    "mcp.json 必须是条目数组或 {servers: [...]}",
                    status_code=422,
                    plugin_id=plugin_id,
                    path=str(mcp_file),
                )

    if raw is None:
        return []
    if not isinstance(raw, list):
        raise PluginError(
            "PLUGIN_MCP_INVALID",
            "manifest 字段 mcp 必须是对象数组",
            status_code=422,
            plugin_id=plugin_id,
        )
    return [_normalize_mcp_entry(item, plugin_id) for item in raw]


def _validate_manifest(
    raw: object,
    plugin_dir: Path,
    *,
    expected_id: str | None,
) -> dict[str, Any]:
    """校验并规范化 ``plugin.json``；任何不合规都抛 :class:`PluginError`。"""
    if not isinstance(raw, Mapping):
        raise PluginError(
            "PLUGIN_MANIFEST_INVALID",
            "plugin.json 的根节点必须是 JSON 对象",
            status_code=422,
            path=str(plugin_dir / PLUGIN_MANIFEST_FILENAME),
        )
    plugin_id = validate_plugin_id(raw.get("id"))
    if expected_id is not None and plugin_id != expected_id:
        raise PluginError(
            "PLUGIN_ID_MISMATCH",
            f"plugin.json 的 id（{plugin_id}）与目录名（{expected_id}）不一致",
            hint="请把目录重命名为 id，或修正 manifest 里的 id",
            status_code=422,
            plugin_id=plugin_id,
        )

    name = str(raw.get("name") or plugin_id).strip() or plugin_id
    return {
        "id": plugin_id,
        "name": name,
        "version": str(raw.get("version") or "0.0.0"),
        "description": str(raw.get("description") or ""),
        "author": str(raw.get("author") or ""),
        "skills": _normalize_refs(
            raw.get("skills"), plugin_dir, field="skills", auto_dir="skills"
        ),
        "mcp": _load_mcp_entries(raw.get("mcp"), plugin_dir, plugin_id),
        "prompts": _normalize_refs(
            raw.get("prompts"), plugin_dir, field="prompts", auto_dir="prompts"
        ),
    }


# ---------------------------------------------------------------------------
# zip 解压（防路径穿越 / 符号链接 / 压缩炸弹）
# ---------------------------------------------------------------------------


def _safe_extract(archive: Path, destination: Path) -> None:
    """把 zip 解到 *destination*，拒绝绝对路径、``..``、符号链接与超限体积。"""
    try:
        with zipfile.ZipFile(archive) as bundle:
            infos = bundle.infolist()
            total = sum(info.file_size for info in infos)
            if total > _MAX_ZIP_BYTES:
                raise PluginError(
                    "PLUGIN_SOURCE_INVALID",
                    f"插件压缩包解压后过大（{total} 字节 > {_MAX_ZIP_BYTES}）",
                    status_code=413,
                    path=str(archive),
                )
            root = destination.resolve()
            for info in infos:
                name = info.filename.replace("\\", "/")
                pure = PurePosixPath(name)
                if pure.is_absolute() or ".." in pure.parts or re.match(r"^[A-Za-z]:", name):
                    raise PluginError(
                        "PLUGIN_PATH_ESCAPE",
                        f"压缩包包含越界路径：{info.filename!r}",
                        status_code=422,
                        path=str(archive),
                    )
                # 0o120000 是 Unix 符号链接；解压后可能指向插件目录之外，一律拒绝。
                if (info.external_attr >> 16) & 0o170000 == 0o120000:
                    raise PluginError(
                        "PLUGIN_SOURCE_INVALID",
                        f"压缩包包含符号链接：{info.filename!r}",
                        status_code=422,
                        path=str(archive),
                    )
                target = (root / Path(*pure.parts)).resolve()
                try:
                    target.relative_to(root)
                except ValueError as exc:
                    raise PluginError(
                        "PLUGIN_PATH_ESCAPE",
                        f"压缩包包含越界路径：{info.filename!r}",
                        status_code=422,
                        path=str(archive),
                    ) from exc
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with bundle.open(info) as source, open(target, "wb") as sink:
                    shutil.copyfileobj(source, sink)
    except zipfile.BadZipFile as exc:
        raise PluginError(
            "PLUGIN_SOURCE_INVALID",
            f"不是合法的 zip 文件：{archive}",
            status_code=422,
            path=str(archive),
        ) from exc


def _find_plugin_root(extracted: Path) -> Path:
    """在解压目录里定位含 ``plugin.json`` 的根（支持 zip 内套一层目录）。"""
    direct = extracted / PLUGIN_MANIFEST_FILENAME
    if direct.is_file():
        return extracted
    candidates = [
        entry
        for entry in sorted(extracted.iterdir(), key=lambda p: p.name.lower())
        if entry.is_dir() and (entry / PLUGIN_MANIFEST_FILENAME).is_file()
    ]
    if len(candidates) == 1:
        return candidates[0]
    raise PluginError(
        "PLUGIN_MANIFEST_MISSING",
        "压缩包根目录（或其唯一子目录）缺少 plugin.json",
        hint="zip 里应包含 plugin.json 与 skills/，可以有一层同名目录",
        status_code=422,
        path=str(extracted),
    )


# ---------------------------------------------------------------------------
# 记录与管理器
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _PluginRecord:
    id: str
    path: Path
    manifest: Mapping[str, Any] | None
    error: PluginError | None

    @property
    def valid(self) -> bool:
        return self.manifest is not None and self.error is None


def _atomic_write_json(target: Path, payload: Mapping[str, Any]) -> None:
    """与 ConfigStore 相同的原子写：临时文件 + fsync + ``os.replace``。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data.encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, target)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


# ---------------------------------------------------------------------------
# 插件 MCP 条目落盘（config/mcp_servers.json）
#
# 设计取舍：
# - 写文件走 ConfigStore（同一把文件锁内 read-modify-write），和手动安装 / 目录安装
#   共用一份配置，不另建旁路文件；
# - 记录字段与 ``integrations.mcp_client._clean_record`` 白名单对齐，否则 load_servers
#   会把条目当成坏数据丢掉；
# - 插件 id 归属靠 ``source == "plugin:<id>"`` 表达，禁用 / 卸载只删自己的条目；
# - 同 id 已存在一律跳过（不覆盖）：插件不能劫持用户手动安装或目录安装的 Server。
# ---------------------------------------------------------------------------


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _plugin_source(plugin_id: str) -> str:
    """插件在 mcp_servers.json 里的归属标记。"""
    return f"plugin:{plugin_id}"


def _coerce_servers(raw: object) -> list[dict[str, Any]]:
    """把磁盘上的 ``servers`` 字段收敛成 dict 列表；结构不对直接抛结构化错误。

    非 dict 的数组项（手改文件常见的坏条目）会被丢弃 —— 与 ``load_servers`` 的
    容错语义一致；但 ``servers`` 整个不是数组时不能静默重建，否则会丢掉用户配置。
    """
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise PluginError(
            "PLUGIN_MCP_STORE_INVALID",
            "config/mcp_servers.json 的 servers 字段必须是数组",
            hint="请修复该文件后重试；为避免丢配置，本次不会覆盖写入",
            status_code=500,
        )
    return [dict(item) for item in raw if isinstance(item, Mapping)]


def _server_record(entry: Mapping[str, Any], plugin_id: str) -> dict[str, Any]:
    """把插件 MCP 条目转成 mcp_client 认可的 Server 记录（只写白名单字段）。

    插件声明的 ``env`` 明文不落盘：记录里只保留空 ``env_secret_refs``，明文留在
    plugin.json，由合并报告的 ``ignored_env`` 显式提示尚未接入凭据保险库。
    """
    server_id = validate_server_id(entry.get("id"))
    command = entry.get("command")
    if not isinstance(command, str) or not command.strip():
        raise MCPConfigError(
            f"MCP 条目 {server_id} 缺少 command",
            hint="stdio MCP Server 需要可执行命令",
        )
    args = [str(item) for item in entry.get("args") or [] if isinstance(item, str)]
    risk = str(entry.get("risk_level") or "medium")
    if risk not in _RISK_LEVELS:
        risk = "medium"
    now = _now_iso()
    return {
        "id": server_id,
        "name": str(entry.get("name") or server_id),
        "description": str(entry.get("description") or ""),
        "command": command.strip(),
        "args": args,
        "cwd": str(entry.get("cwd") or ""),
        "env_secret_refs": {},
        "enabled": bool(entry.get("enabled", True)),
        "risk_level": risk,
        "source": _plugin_source(plugin_id),
        "catalog_id": "",
        "created_at": now,
        "updated_at": now,
    }


def _log_mcp_sync(
    plugin_id: str, action: str, added: Iterable[str], skipped: Iterable[Mapping[str, Any]]
) -> None:
    """把「跳过 / 新增」写进应用日志，便于排查“为什么启用后没出现这个 Server”。"""
    added_ids = list(added)
    skipped_items = [dict(item) for item in skipped]
    if not added_ids and not skipped_items:
        return
    logger.info(
        "插件 %s MCP %s：新增 %d 条，跳过 %d 条", plugin_id, action, len(added_ids), len(skipped_items)
    )
    for item in skipped_items:
        logger.info(
            "插件 %s MCP 条目 %s 跳过：%s（现有 source=%s）",
            plugin_id,
            item.get("id") or "?",
            item.get("reason") or "unknown",
            item.get("source") or "-",
        )


def _merge_plugin_servers(
    paths: AppPaths | str | Path | None,
    *,
    plugin_id: str,
    entries: Iterable[Mapping[str, Any]],
) -> dict[str, Any]:
    """把单个插件的 MCP 条目合并进 ``config/mcp_servers.json``（幂等，不覆盖同 id）。"""
    store = ConfigStore(paths)
    added: list[str] = []
    skipped: list[dict[str, Any]] = []
    ignored_env: list[dict[str, Any]] = []

    def apply(current: dict[str, Any]) -> dict[str, Any]:
        servers = _coerce_servers(current.get("servers"))
        index = {
            str(item.get("id")): item
            for item in servers
            if isinstance(item.get("id"), str)
        }
        for entry in entries:
            if not isinstance(entry, Mapping):
                continue
            try:
                record = _server_record(entry, plugin_id)
            except MCPConfigError as exc:
                skipped.append(
                    {
                        "id": str(entry.get("id") or ""),
                        "reason": "invalid_entry",
                        "message": str(exc),
                    }
                )
                continue
            server_id = record["id"]
            if server_id in index:
                skipped.append(
                    {
                        "id": server_id,
                        "reason": "already_exists",
                        "source": str(index[server_id].get("source") or ""),
                    }
                )
                continue
            servers.append(record)
            index[server_id] = record
            added.append(server_id)
            env = entry.get("env")
            if isinstance(env, Mapping) and env:
                ignored_env.append(
                    {"id": server_id, "keys": sorted(str(key) for key in env)}
                )
        current["version"] = 1
        current["servers"] = servers
        return current

    try:
        store.update(MCP_SERVERS_FILENAME, apply)
    except PluginError:
        raise
    except OSError as exc:
        raise PluginError(
            "PLUGIN_MCP_SYNC_FAILED",
            f"写入 mcp_servers.json 失败：{exc}",
            hint="请检查配置目录权限或占用后重试",
            status_code=500,
            plugin_id=plugin_id,
        ) from exc

    _log_mcp_sync(plugin_id, "enable", added, skipped)
    return {
        "plugin_id": plugin_id,
        "source": _plugin_source(plugin_id),
        "added": added,
        "skipped": skipped,
        "ignored_env": ignored_env,
    }


def _remove_plugin_servers(
    paths: AppPaths | str | Path | None,
    *,
    plugin_id: str,
    ids: Iterable[str] | None = None,
) -> dict[str, Any]:
    """删除该插件注册的 Server 条目（``source == plugin:<id>``），幂等。

    ``ids`` 非空时只删这些 id（用于失败回滚时精确撤销本次新增，不影响插件此前
    已登记且仍应有效的条目）。
    """
    store = ConfigStore(paths)
    source = _plugin_source(plugin_id)
    wanted = {str(item) for item in ids} if ids is not None else None
    removed: list[str] = []

    def apply(current: dict[str, Any]) -> dict[str, Any]:
        raw = current.get("servers")
        if raw is None:
            return current
        servers = _coerce_servers(raw)
        kept: list[dict[str, Any]] = []
        for item in servers:
            item_id = str(item.get("id") or "")
            owned = str(item.get("source") or "") == source
            if owned and (wanted is None or item_id in wanted):
                removed.append(item_id)
                continue
            kept.append(item)
        current["version"] = 1
        current["servers"] = kept
        return current

    try:
        store.update(MCP_SERVERS_FILENAME, apply)
    except PluginError:
        raise
    except OSError as exc:
        raise PluginError(
            "PLUGIN_MCP_SYNC_FAILED",
            f"写入 mcp_servers.json 失败：{exc}",
            hint="请检查配置目录权限或占用后重试",
            status_code=500,
            plugin_id=plugin_id,
        ) from exc

    if removed:
        logger.info("插件 %s MCP 注销：移除 %d 条", plugin_id, len(removed))
    return {"plugin_id": plugin_id, "removed": removed, "count": len(removed)}


class PluginManager:
    """插件目录扫描 + ``config/plugins.json`` 启停状态 + 安装/卸载。

    所有磁盘 IO 都在本类；API 层只做 HTTP 映射并放进 ``asyncio.to_thread``。
    """

    def __init__(self, paths: AppPaths | str | Path | None = None) -> None:
        self.paths = paths if isinstance(paths, AppPaths) else AppPaths(paths)
        self.plugins_root: Path = self.paths.resolve_inside(self.paths.root / "plugins")
        self.plugins_root.mkdir(parents=True, exist_ok=True)

    # ---- 配置读写 -----------------------------------------------------
    @property
    def config_path(self) -> Path:
        return self.paths.resolve_inside(self.paths.config_dir / PLUGINS_CONFIG_FILENAME)

    def _read_config(self) -> dict[str, Any]:
        try:
            raw = json.loads(self.config_path.read_text(encoding="utf-8"))
        except (FileNotFoundError, OSError, UnicodeDecodeError, json.JSONDecodeError):
            return {"version": 1, "enabled": []}
        if not isinstance(raw, Mapping):
            return {"version": 1, "enabled": []}
        enabled = raw.get("enabled")
        ids = (
            sorted({str(item) for item in enabled if isinstance(item, str) and item})
            if isinstance(enabled, list)
            else []
        )
        return {"version": 1, "enabled": ids}

    def _enabled_ids(self) -> set[str]:
        with _CONFIG_LOCK:
            return set(self._read_config()["enabled"])

    def _write_enabled(self, ids: Iterable[str]) -> None:
        try:
            _atomic_write_json(self.config_path, {"version": 1, "enabled": sorted(set(ids))})
        except OSError as exc:
            raise PluginError(
                "PLUGIN_CONFIG_WRITE_FAILED",
                f"写入 plugins.json 失败：{exc}",
                hint="请检查配置目录权限或占用后重试",
                status_code=500,
                path=str(self.config_path),
            ) from exc

    # ---- 扫描 ---------------------------------------------------------
    def _read_manifest(self, plugin_dir: Path, *, expected_id: str | None) -> dict[str, Any]:
        manifest_path = plugin_dir / PLUGIN_MANIFEST_FILENAME
        if not manifest_path.is_file():
            raise PluginError(
                "PLUGIN_MANIFEST_MISSING",
                f"插件目录缺少 {PLUGIN_MANIFEST_FILENAME}：{plugin_dir}",
                status_code=422,
                path=str(manifest_path),
            )
        try:
            raw = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise PluginError(
                "PLUGIN_MANIFEST_INVALID",
                f"plugin.json 无法解析：{exc}",
                status_code=422,
                path=str(manifest_path),
            ) from exc
        return _validate_manifest(raw, plugin_dir, expected_id=expected_id)

    def _scan(self) -> list[_PluginRecord]:
        if not self.plugins_root.is_dir():
            return []
        records: list[_PluginRecord] = []
        for entry in sorted(self.plugins_root.iterdir(), key=lambda p: p.name.lower()):
            if not entry.is_dir() or entry.name.startswith((".", "_")):
                continue
            try:
                manifest = self._read_manifest(entry, expected_id=entry.name)
            except PluginError as exc:
                records.append(
                    _PluginRecord(id=exc.plugin_id or entry.name, path=entry, manifest=None, error=exc)
                )
                continue
            records.append(
                _PluginRecord(id=str(manifest["id"]), path=entry, manifest=manifest, error=None)
            )
        records.sort(key=lambda record: record.id)
        return records

    def _record_for(self, plugin_id: str) -> _PluginRecord:
        wanted = validate_plugin_id(plugin_id)
        for record in self._scan():
            if record.id == wanted:
                return record
        raise PluginError(
            "PLUGIN_NOT_FOUND",
            f"插件不存在：{wanted}",
            hint="先调用 GET /api/v1/plugins 获取已安装插件 id",
            status_code=404,
            plugin_id=wanted,
        )

    @staticmethod
    def _serialize(record: _PluginRecord, *, enabled: bool) -> dict[str, Any]:
        manifest = record.manifest or {}
        mcp = [dict(item) for item in manifest.get("mcp") or [] if isinstance(item, Mapping)]
        return {
            "id": record.id,
            "name": str(manifest.get("name") or record.id),
            "version": str(manifest.get("version") or ""),
            "description": str(manifest.get("description") or ""),
            "author": str(manifest.get("author") or ""),
            "enabled": bool(enabled),
            "valid": record.valid,
            "error": record.error.to_dict() if record.error else None,
            "path": str(record.path),
            "skills": list(manifest.get("skills") or []),
            "prompts": list(manifest.get("prompts") or []),
            "mcp": mcp,
            "mcp_count": len(mcp),
        }

    # ---- 查询 ---------------------------------------------------------
    def list_plugins(self) -> list[dict[str, Any]]:
        """列出全部插件；非法插件也返回 ``valid=false`` + ``error``，便于界面排错。"""
        enabled = self._enabled_ids()
        return [self._serialize(record, enabled=record.id in enabled) for record in self._scan()]

    def get_plugin(self, plugin_id: str) -> dict[str, Any]:
        record = self._record_for(plugin_id)
        return self._serialize(record, enabled=record.id in self._enabled_ids())

    def skills_roots(self) -> list[tuple[str, Path]]:
        """已启用插件的 ``skills/`` 目录（供其他扫描器追加根目录）。

        ``config.yaml`` 的 ``plugins.enabled`` 非空时是额外闸门：只有同时出现在
        该清单里的插件才真正加载（空/缺失 = 不限制，保持历史行为）。
        """
        records = self._scan()
        enabled = self._loading_ids(records)
        roots: list[tuple[str, Path]] = []
        for record in records:
            if not record.valid or record.id not in enabled:
                continue
            root = record.path / "skills"
            if root.is_dir():
                roots.append((record.id, root))
        return roots

    def skill_entries(self) -> list[tuple[str, Path]]:
        """已启用插件声明的全部技能文件，``[(skill_id, 绝对路径)]``。"""
        records = self._scan()
        enabled = self._loading_ids(records)
        entries: list[tuple[str, Path]] = []
        for record in records:
            if not record.valid or record.id not in enabled or record.manifest is None:
                continue
            for relative in record.manifest.get("skills") or []:
                if not isinstance(relative, str):
                    continue
                path = (record.path / Path(*PurePosixPath(relative).parts)).resolve()
                suffix_free = PurePosixPath(relative).with_suffix("").as_posix()
                entries.append((f"plugin/{record.id}/{suffix_free}", path))
        return entries

    def mcp_entries(self) -> list[dict[str, Any]]:
        """已启用插件声明的 MCP 条目（已带 ``source=plugin:<id>``）。"""
        records = self._scan()
        enabled = self._loading_ids(records)
        entries: list[dict[str, Any]] = []
        for record in records:
            if not record.valid or record.id not in enabled or record.manifest is None:
                continue
            entries.extend(dict(item) for item in record.manifest.get("mcp") or [])
        return entries

    # ---- 加载闸门（config.yaml plugins.enabled）-------------------------
    def _allowlist(self) -> set[str]:
        """``config.yaml`` 的 ``plugins.enabled``（读不到 → 空集 = 不限制加载）。"""

        try:
            return set(plugins_allowlist(load_runtime_config(self.paths)))
        except Exception:  # noqa: BLE001 - 配置坏了不能把插件全关掉
            logger.warning("读取 plugins.enabled 失败，插件加载不受清单限制", exc_info=True)
            return set()

    def _loading_ids(self, records: "list[_PluginRecord]") -> set[str]:
        """真正参与加载的插件 id = ``plugins.json`` 启用 ∩ ``config.yaml`` 清单。

        清单为空只表示「用户没在 config.yaml 里声明」，必须保持原行为（不读
        这一项的人无感）。清单里出现未安装的插件名 → warning 一次并忽略，
        绝不静默当成已生效。
        """

        enabled = self._enabled_ids()
        allow = self._allowlist()
        if not allow:
            return enabled
        installed = {record.id for record in records}
        for name in sorted(allow - installed):
            if name not in _ALLOWLIST_WARNED:
                _ALLOWLIST_WARNED.add(name)
                logger.warning(
                    "plugins.enabled → unknown plugin %r ignored（未安装或 id 拼错）", name
                )
        return enabled & allow

    # ---- 启停 ---------------------------------------------------------
    def set_enabled(self, plugin_id: str, enabled: bool) -> dict[str, Any]:
        """启用/禁用插件并原子写 ``config/plugins.json``（幂等）。

        启用时把 manifest 里声明的 MCP 条目合并进 ``config/mcp_servers.json``；禁用时
        移除 ``source=plugin:<id>`` 的条目。两个文件无法真正跨文件原子，因此方向固定：
        启用先登记 MCP 再置启用位，禁用先摘注册再清启用位 —— 任一步失败都不会出现
        「已启用但运行时指向不存在的 Server」；失败抛结构化 :class:`PluginError`，
        重试幂等（已完成的部分会被跳过）。
        """
        record = self._record_for(plugin_id)
        if record.error is not None:
            raise record.error
        if enabled:
            entries = list(record.manifest.get("mcp") or []) if record.manifest else []
            report = _merge_plugin_servers(self.paths, plugin_id=record.id, entries=entries)
            try:
                with _CONFIG_LOCK:
                    ids = set(self._read_config()["enabled"])
                    ids.add(record.id)
                    self._write_enabled(ids)
            except PluginError:
                # 启用位没写成功 → 只撤回本次新增的条目，不影响插件此前已登记的 Server。
                _remove_plugin_servers(
                    self.paths, plugin_id=record.id, ids=report["added"]
                )
                raise
        else:
            _remove_plugin_servers(self.paths, plugin_id=record.id)
            try:
                with _CONFIG_LOCK:
                    ids = set(self._read_config()["enabled"])
                    ids.discard(record.id)
                    self._write_enabled(ids)
            except PluginError:
                # 启用位仍写着 → 把刚摘掉的条目重新登记，保持“启用 = MCP 已注册”。
                entries = list(record.manifest.get("mcp") or []) if record.manifest else []
                _merge_plugin_servers(self.paths, plugin_id=record.id, entries=entries)
                raise
        return self._serialize(record, enabled=enabled)

    # ---- 安装 / 卸载 ---------------------------------------------------
    def install(
        self,
        source: str | os.PathLike[str],
        *,
        overwrite: bool = False,
        enable: bool = True,
    ) -> dict[str, Any]:
        """从本地文件夹或 zip 安装插件：校验 → 复制 → 注册 →（默认）启用。"""
        source_path = Path(source).expanduser()
        if not source_path.exists():
            raise PluginError(
                "PLUGIN_SOURCE_NOT_FOUND",
                f"插件来源不存在：{source_path}",
                hint="请选择包含 plugin.json 的目录，或一个 .zip 压缩包",
                status_code=404,
                path=str(source_path),
            )

        if source_path.is_dir():
            manifest = self._read_manifest(source_path.resolve(), expected_id=None)
            self._copy_into_place(source_path.resolve(), manifest["id"], overwrite=overwrite)
            plugin_id = str(manifest["id"])
        elif source_path.is_file() and source_path.suffix.lower() == ".zip":
            with tempfile.TemporaryDirectory(dir=str(self.paths.cache_dir), prefix="plugin-install-") as tmp:
                extracted = Path(tmp)
                _safe_extract(source_path, extracted)
                plugin_root = _find_plugin_root(extracted)
                manifest = self._read_manifest(plugin_root, expected_id=None)
                self._copy_into_place(plugin_root, manifest["id"], overwrite=overwrite)
                plugin_id = str(manifest["id"])
        else:
            raise PluginError(
                "PLUGIN_SOURCE_INVALID",
                f"不支持的插件来源：{source_path}",
                hint="v1 只支持本地文件夹与 .zip",
                status_code=400,
                path=str(source_path),
            )

        if enable:
            # 与 set_enabled 同序：先登记 manifest 里的 MCP 条目，再写启用位。
            record = self._record_for(plugin_id)
            entries = list(record.manifest.get("mcp") or []) if record.manifest else []
            report = _merge_plugin_servers(self.paths, plugin_id=plugin_id, entries=entries)
            try:
                with _CONFIG_LOCK:
                    ids = set(self._read_config()["enabled"])
                    ids.add(plugin_id)
                    self._write_enabled(ids)
            except PluginError:
                # 启用位写入失败 → 只撤销本次新增的 MCP 条目，避免“未启用却挂着 Server”。
                _remove_plugin_servers(
                    self.paths, plugin_id=plugin_id, ids=report["added"]
                )
                raise
        return self.get_plugin(plugin_id)

    def _copy_into_place(self, source_dir: Path, plugin_id: str, *, overwrite: bool) -> Path:
        target = self.paths.resolve_inside(self.plugins_root / plugin_id)
        if target == source_dir:
            raise PluginError(
                "PLUGIN_SOURCE_INVALID",
                "插件来源已经在插件目录中，无法自我覆盖安装",
                status_code=400,
                plugin_id=plugin_id,
                path=str(source_dir),
            )
        if target.exists():
            if not overwrite:
                raise PluginError(
                    "PLUGIN_EXISTS",
                    f"插件已安装：{plugin_id}",
                    hint="如需覆盖请传 overwrite=true",
                    status_code=409,
                    plugin_id=plugin_id,
                    path=str(target),
                )
            shutil.rmtree(target)
        try:
            shutil.copytree(
                source_dir,
                target,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".git"),
            )
        except OSError as exc:
            shutil.rmtree(target, ignore_errors=True)
            raise PluginError(
                "PLUGIN_COPY_FAILED",
                f"复制插件失败：{exc}",
                status_code=500,
                plugin_id=plugin_id,
                path=str(target),
            ) from exc
        return target

    def uninstall(self, plugin_id: str) -> dict[str, Any]:
        """卸载插件：先摘 MCP 注册并移出启用列表，再删除插件目录。"""
        record = self._record_for(plugin_id)
        # 先摘 mcp_servers.json 里属于该插件的条目：失败就整体中止，目录与启用位保持原样。
        _remove_plugin_servers(self.paths, plugin_id=record.id)
        with _CONFIG_LOCK:
            ids = set(self._read_config()["enabled"])
            ids.discard(record.id)
            self._write_enabled(ids)
        target = record.path
        if target.exists():
            try:
                shutil.rmtree(target)
            except OSError as exc:
                raise PluginError(
                    "PLUGIN_DELETE_FAILED",
                    f"删除插件目录失败：{exc}",
                    status_code=500,
                    plugin_id=record.id,
                    path=str(target),
                ) from exc
        return {"id": record.id, "deleted": not target.exists()}


# ---------------------------------------------------------------------------
# 与 SkillsManager 的接线
# ---------------------------------------------------------------------------


class PluginSkillsManager(SkillsManager):
    """在用户 ``skills/`` 之外，把已启用插件的技能追加进扫描结果。

    这是「插件内 skills 追加到 skills_manager 扫描根」的落地方式：不复制、不软链，
    直接复用父类的 ``_load_record`` 解析 frontmatter，skill id 前缀为
    ``plugin/<plugin_id>/...``，与内置技能（``builtin/...``）天然隔离。

    TODO(P3-T3.5)：``api/skills.py`` 目前仍直接构造 ``SkillsManager``；等组合根统一后，
    应改为 ``create_skills_manager(paths)``，让 /skills 与 /skills/route 也看到插件技能。
    """

    def __init__(
        self,
        paths: AppPaths | str | Path | None = None,
        *,
        skill_entries: Iterable[tuple[str, Path]] = (),
    ) -> None:
        super().__init__(paths)
        self.plugin_skill_entries: tuple[tuple[str, Path], ...] = tuple(
            (str(skill_id), Path(path)) for skill_id, path in skill_entries
        )

    def _scan_user_skills(self, fallback_license: str | None) -> list[Any]:
        records = super()._scan_user_skills(fallback_license)
        for skill_id, path in self.plugin_skill_entries:
            records.append(self._load_record(skill_id, path, PLUGIN_SKILL_SOURCE, fallback_license))
        return records


def create_skills_manager(paths: AppPaths | str | Path | None = None) -> PluginSkillsManager:
    """构造带插件技能的 ``SkillsManager``（capabilities 聚合使用）。"""
    manager = PluginManager(paths)
    return PluginSkillsManager(manager.paths, skill_entries=manager.skill_entries())


# ---------------------------------------------------------------------------
# MCP 合并：内存预览（纯函数）+ 真正落盘入口
# ---------------------------------------------------------------------------


def merge_mcp_entries(
    existing: Iterable[Mapping[str, Any]],
    incoming: Iterable[Mapping[str, Any]],
    *,
    plugin_id: str = "",
) -> list[dict[str, Any]]:
    """把插件 MCP 条目合并进现有 Server 列表，返回新列表（纯函数，不落盘）。

    该函数只用于需要“先看看合并结果”的调用方；启用 / 禁用插件的真实落盘走
    :func:`merge_plugin_mcp`（ConfigStore 锁内读-改-写，同 id 跳过而非覆盖）。
    """
    merged: list[dict[str, Any]] = [
        dict(item) for item in existing if isinstance(item, Mapping)
    ]
    index: dict[str, int] = {
        str(item.get("id")): position
        for position, item in enumerate(merged)
        if isinstance(item.get("id"), str)
    }
    for entry in incoming:
        if not isinstance(entry, Mapping):
            continue
        item = dict(entry)
        item.setdefault("source", f"plugin:{plugin_id}" if plugin_id else "plugin")
        server_id = item.get("id")
        if not isinstance(server_id, str) or not server_id:
            continue
        position = index.get(server_id)
        if position is None:
            index[server_id] = len(merged)
            merged.append(item)
            continue
        current_source = str(merged[position].get("source", ""))
        owns_current = (
            current_source == f"plugin:{plugin_id}" if plugin_id else current_source.startswith("plugin:")
        )
        if owns_current:
            merged[position] = item
    return merged


def merge_plugin_mcp(
    paths: AppPaths | str | Path | None = None,
    *,
    plugin_id: str | None = None,
) -> dict[str, Any]:
    """把插件的 MCP 条目真正写入 ``config/mcp_servers.json``（幂等）。

    - 不传 ``plugin_id``：同步全部**已启用**插件声明的条目；
    - 传 ``plugin_id``：只同步该插件（已安装即可，不要求已启用）；
    - 已有同 id 条目一律跳过并写入 ``skipped``（``reason=already_exists``，附带现有
      ``source``），绝不覆盖 catalog / 手动安装的 Server；
    - ``env`` 明文不落盘，命中的条目在 ``ignored_env`` 里列出键名；
    - ``servers`` 字段结构损坏时抛 ``PLUGIN_MCP_STORE_INVALID``，不静默重建。

    返回 ``{ok, scanned, added, skipped, ignored_env, plugins}``；``plugins`` 是逐插件
    明细，方便「启用后为什么没出现某个 Server」这类排查。
    """
    manager = PluginManager(paths)
    reports: list[dict[str, Any]] = []

    if plugin_id:
        record = manager._record_for(plugin_id)  # 校验 id / 存在性，抛结构化错误
        if record.error is not None:
            raise record.error
        manifest = record.manifest or {}
        reports.append(
            _merge_plugin_servers(
                manager.paths,
                plugin_id=record.id,
                entries=list(manifest.get("mcp") or []),
            )
        )
    else:
        grouped: dict[str, list[dict[str, Any]]] = {}
        for entry in manager.mcp_entries():
            source = str(entry.get("source") or "")
            if not source.startswith("plugin:"):
                continue
            owner = source.split(":", 1)[1]
            if owner:
                grouped.setdefault(owner, []).append(entry)
        for owner in sorted(grouped):
            reports.append(
                _merge_plugin_servers(manager.paths, plugin_id=owner, entries=grouped[owner])
            )

    return {
        "ok": True,
        "scanned": len(reports),
        "added": [item for report in reports for item in report["added"]],
        "skipped": [item for report in reports for item in report["skipped"]],
        "ignored_env": [item for report in reports for item in report["ignored_env"]],
        "plugins": reports,
    }
