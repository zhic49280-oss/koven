"""把 DPAPI 保险库一次性迁移到 ``<home>/.env``（P1 / impl-spec §5.3）。

规则：

- ``.env`` 已存在 → 直接跳过（``{"skipped": "env_exists"}``），不覆盖用户密钥；
- ``secrets.dpapi`` 不存在 → 跳过（``no_dpapi``）；
- 按 ``secrets_catalog.json`` 的 ``id`` 生成环境变量名
  （``cred:provider:firecrawl`` → ``FIRECRAWL_API_KEY``）；
- 全部 ref 都能映射且解密成功才写 ``.env``；任一失败即中止，**不写半套密钥、
  不改名 dpapi**，避免丢凭据；
- 成功后把 ``secrets.dpapi`` 改名为 ``secrets.dpapi.bak``，并在数据根写
  ``migration.json``（``{"dpapi_to_env": <ISO 时间>}``）防止重复迁移。

迁移结果里的密钥值只写进 ``.env``，不打印、不进日志。
本模块只依赖标准库与 ``storage`` 内部模块；DPAPI/目录加载延迟 import，
这样非 Windows 环境也能安全导入。
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from .paths import DB_FILENAME
from typing import Final
from dataclasses import dataclass
import sys
from typing import Any, Final, Iterable, Mapping, TextIO

from .dotenv import dump as dump_env
from .paths import AppPaths

__all__ = [
    "BACKUP_SUFFIX",
    "ENV_HEADER",
    "MIGRATION_FILENAME",
    "catalog_env_map",
    "env_name",
    "migrate_dpapi_to_env",
]

#: 迁移后的旧库后缀（与 DPAPI 原文件同目录）。
BACKUP_SUFFIX = ".bak"
#: 一次性迁移标记文件（数据根）。
MIGRATION_FILENAME = "migration.json"
#: 写入 .env 的表头（纯注释，不含任何密钥）。
ENV_HEADER = (
    "# Koven 密钥（由 config/secrets.dpapi 一次性迁移生成；请勿提交到版本库）\n"
    "# 语法：KEY=value；支持引号与 export 前缀；修改后重启引擎生效。\n"
)

#: 少数服务的环境变量名不是简单 ``<ID>_API_KEY``。
_SPECIAL_ENV_NAMES: Mapping[str, str] = {
    "GITHUB": "GITHUB_TOKEN",
}


def _env_name_for_id(secret_id: str) -> str | None:
    """把目录里的 ``id`` 规范化成环境变量名（``openai-image`` → ``OPENAI_API_KEY``）。"""

    base = str(secret_id or "").strip().lower()
    for suffix in ("-image", "-sub"):
        if base.endswith(suffix):
            base = base[: -len(suffix)]
    base = re.sub(r"[^a-z0-9]+", "_", base).strip("_").upper()
    if not base:
        return None
    return _SPECIAL_ENV_NAMES.get(base, f"{base}_API_KEY")


def _entry_field(entry: Any, name: str, default: str = "") -> str:
    if isinstance(entry, Mapping):
        value = entry.get(name, default)
    else:
        value = getattr(entry, name, default)
    return str(value if value is not None else default)


def catalog_env_map(entries: Iterable[Any] | None) -> dict[str, str]:
    """``ref`` → 环境变量名；只收 ``via == "api_key"`` 的条目（订阅/CLI 无密钥）。"""

    mapping: dict[str, str] = {}
    for entry in entries or ():
        ref = _entry_field(entry, "ref").strip()
        secret_id = _entry_field(entry, "id").strip()
        via = _entry_field(entry, "via", "api_key").strip() or "api_key"
        if not ref or not secret_id or via != "api_key":
            continue
        name = _env_name_for_id(secret_id)
        if name:
            # 同一 ref 可能有多条（openai / openai-image），先到先得。
            mapping.setdefault(ref, name)
    return mapping


def _default_catalog() -> list[Any]:
    """读取内置目录；缺失/损坏时返回空表（随后会以 ``no_env_name`` 中止迁移）。"""

    try:
        from ..secrets.catalog import load_catalog  # noqa: PLC0415 - 延迟导入

        return list(load_catalog())
    except Exception:  # 目录缺失不应让 CLI/启动流程崩掉
        return []


def env_name(ref: str, entries: Iterable[Any] | None = None) -> str | None:
    """按 ``ref`` 查环境变量名；未知 ref 返回 None（调用方决定是否中止）。"""

    text = str(ref or "").strip()
    if not text:
        return None
    catalog = list(entries) if entries is not None else _default_catalog()
    return catalog_env_map(catalog).get(text)


def _build_vault(paths: AppPaths) -> tuple[Any | None, str | None]:
    try:
        from ..providers.vault import DpapiVault  # noqa: PLC0415 - 延迟导入

        return DpapiVault(paths), None
    except Exception as exc:  # 非 Windows / DPAPI 不可用
        return None, f"{type(exc).__name__}: {exc}"


def _atomic_write_text(target: Path, text: str) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, target)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return target


def _timestamp(now: datetime | None) -> str:
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.isoformat(timespec="seconds")


def migrate_dpapi_to_env(
    paths: AppPaths | str | os.PathLike[str] | None = None,
    *,
    vault: Any | None = None,
    catalog: Iterable[Any] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """执行一次性迁移，返回结构化结果（``ok`` / ``skipped`` / 失败明细）。

    参数可注入 ``vault``（需有 ``list_refs()`` / ``get(ref)``）与 ``catalog``，
    便于单测不依赖真实 Windows DPAPI。
    """

    resolved = paths if isinstance(paths, AppPaths) else AppPaths(paths)
    env_path = resolved.resolve_inside(resolved.root / ".env")
    dpapi_path = resolved.resolve_inside(resolved.config_dir / "secrets.dpapi")

    if env_path.exists():
        return {"ok": False, "skipped": "env_exists", "env_path": str(env_path)}
    if not dpapi_path.is_file():
        return {"ok": False, "skipped": "no_dpapi", "env_path": str(env_path)}

    secret_vault = vault
    if secret_vault is None:
        secret_vault, error = _build_vault(resolved)
        if secret_vault is None:
            return {"ok": False, "skipped": "vault_unsupported", "error": error}

    try:
        refs = sorted(str(ref) for ref in secret_vault.list_refs())
    except Exception as exc:
        return {
            "ok": False,
            "skipped": "vault_error",
            "error": f"{type(exc).__name__}: {exc}",
        }

    if not refs:
        return {"ok": False, "skipped": "no_secrets", "env_path": str(env_path)}

    entries = list(catalog) if catalog is not None else _default_catalog()
    mapping = catalog_env_map(entries)

    values: dict[str, str] = {}
    failures: list[dict[str, str]] = []
    for ref in refs:
        name = mapping.get(ref)
        if not name:
            failures.append({"ref": ref, "reason": "no_env_name"})
            continue
        try:
            values[name] = secret_vault.get(ref)
        except Exception as exc:
            failures.append({"ref": ref, "reason": "decrypt_failed", "error": type(exc).__name__})

    if failures:
        # 有失败就整体中止：宁可下次再迁，也不写半套密钥后把 dpapi 改名。
        return {
            "ok": False,
            "skipped": "migration_incomplete",
            "env_path": str(env_path),
            "failures": failures,
        }

    ordered = dict(sorted(values.items()))
    _atomic_write_text(env_path, ENV_HEADER + "\n" + dump_env(ordered))

    backup_path = dpapi_path.with_name(dpapi_path.name + BACKUP_SUFFIX)
    os.replace(dpapi_path, backup_path)

    stamp = _timestamp(now)
    migration_path = resolved.resolve_inside(resolved.root / MIGRATION_FILENAME)
    record = {
        "dpapi_to_env": stamp,
        "migrated": len(ordered),
        "backup": backup_path.name,
        "env": ".env",
        "keys": list(ordered),
    }
    _atomic_write_text(
        migration_path,
        json.dumps(record, ensure_ascii=False, indent=2) + "\n",
    )

    return {
        "ok": True,
        "skipped": None,
        "migrated": len(ordered),
        "migrated_at": stamp,
        "env_path": str(env_path),
        "backup": str(backup_path),
        "migration_file": str(migration_path),
    }


# ---------------------------------------------------------------------------
# 旧数据目录（Koven）只读探测
# ---------------------------------------------------------------------------
#: 旧版数据目录名。**这是历史事实，不是品牌名**：改名后必须继续用旧字符串才能探测到
#: 老用户的数据（`%LOCALAPPDATA%\DevSwarmDesktop`）。不要跟着项目改名。
LEGACY_APP_DIR_NAME: Final = "DevSwarmDesktop"
#: 显式指定旧目录位置的环境变量；只读引用，不会搬数据。
LEGACY_HOME_ENV: Final = "KOVEN_LEGACY_HOME"
#: 数据库所在子目录（与 ``paths.MANAGED_DIRS`` 中的 ``db`` 保持一致）。
_DB_DIR_NAME: Final = "db"
#: 进程内"已经探测并提示过"的标记；:func:`reset_legacy_warning_state` 供测试使用。
_warned: bool = False


@dataclass(frozen=True)
class LegacyHomeFinding:
    """一次探测的结果（纯数据，不含任何副作用）。"""

    legacy_root: Path
    new_root: Path
    #: 旧目录里是否有 ``db/swarm.db``。
    legacy_has_database: bool
    #: 新目录里是否已经有 ``db/swarm.db``（有则视为已在使用新目录）。
    new_has_database: bool

    @property
    def missing_legacy_database(self) -> bool:
        """旧库存在而新库缺失——最危险的情况，会话会"看不见"。"""

        return self.legacy_has_database and not self.new_has_database


def _safe_resolve(path: Path) -> Path:
    """尽量 ``resolve()``；权限/坏链接导致的失败退化为绝对路径，绝不抛。"""

    try:
        return path.resolve()
    except OSError:  # pragma: no cover - 极端文件系统状态
        return Path(os.path.abspath(str(path)))


def _norm_key(path: Path) -> str:
    """用于去重/比较的大小写不敏感键（不要求路径存在）。"""

    return os.path.normcase(os.path.abspath(str(path)))


def legacy_home_candidates() -> tuple[Path, ...]:
    """返回旧数据目录的候选位置（按优先级，已去重）。

    ``KOVEN_LEGACY_HOME`` 非空时**只**用它——用户显式指定的位置优先于平台猜测，
    这样老用户把数据放在自定义目录时也能被提醒到。
    """

    explicit = os.environ.get(LEGACY_HOME_ENV, "").strip()
    if explicit:
        return (Path(explicit).expanduser(),)

    candidates: list[Path] = []
    local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app_data:
        candidates.append(Path(local_app_data) / LEGACY_APP_DIR_NAME)
    xdg = os.environ.get("XDG_DATA_HOME", "").strip()
    if xdg:
        candidates.append(Path(xdg) / LEGACY_APP_DIR_NAME)
    if not candidates:
        # 两个环境变量都缺失才用 home 兜底（与 default_home 的分支保持一致）；
        # 否则在测试/便携环境里会误探到真实用户的 %LOCALAPPDATA%。
        candidates.append(Path.home() / "AppData" / "Local" / LEGACY_APP_DIR_NAME)

    seen: set[str] = set()
    unique: list[Path] = []
    for candidate in candidates:
        key = _norm_key(candidate)
        if key in seen:
            continue
        seen.add(key)
        unique.append(candidate)
    return tuple(unique)


def _has_any_file(root: Path) -> bool:
    """目录里是否至少有一个文件（找到第一个就返回，绝不统计全树）。

    旧数据根可能包含 ``wt/`` 下的完整工作树，全量统计会很慢；这里只回答
    "非空与否"，并在遇到第一个文件名时立即停止遍历。
    """

    try:
        if not root.is_dir():
            return False
        for _dirpath, _dirnames, filenames in os.walk(root, onerror=lambda _exc: None):
            if filenames:
                return True
    except OSError:  # pragma: no cover - 权限异常按"没数据"处理，避免误报
        return False
    return False


def detect_legacy_home(new_root: str | os.PathLike[str]) -> LegacyHomeFinding | None:
    """探测旧目录；需要提示时返回 :class:`LegacyHomeFinding`，否则 ``None``。

    判定规则（刻意保守，宁可不打扰也不要狼来了）：

    1. 旧目录必须存在且**非空**（空壳目录通常是卸载残留，没有提醒价值）；
    2. 新目录已经有 ``db/swarm.db`` → 视为已在使用新目录，不再提示；
    3. 旧目录与传入的新根是同一路径（例如用户把 ``KOVEN_HOME`` 指到旧目录）
       → 不提示，否则会对着自己报警。

    本函数**只读**：不写文件、不建目录、不修改旧目录。
    """

    resolved_new = _safe_resolve(Path(new_root))
    new_database = resolved_new / _DB_DIR_NAME / DB_FILENAME
    new_has_database = new_database.is_file()

    for candidate in legacy_home_candidates():
        legacy_root = _safe_resolve(candidate)
        if _norm_key(legacy_root) == _norm_key(resolved_new):
            continue
        if not _has_any_file(legacy_root):
            continue
        if new_has_database:
            # 新库已经存在：无论旧目录剩什么，用户都已经迁移过了，静默即可。
            continue
        legacy_database = legacy_root / _DB_DIR_NAME / DB_FILENAME
        return LegacyHomeFinding(
            legacy_root=legacy_root,
            new_root=resolved_new,
            legacy_has_database=legacy_database.is_file(),
            new_has_database=new_has_database,
        )
    return None


def format_legacy_warning(finding: LegacyHomeFinding) -> str:
    """把探测结果渲染成一段可直接读的中文警告（含手动搬迁命令）。"""

    old = str(finding.legacy_root)
    new = str(finding.new_root)
    # Git Bash / macOS / Linux 用正斜杠更稳；Windows 路径在提示里保持原样。
    old_sh = old.replace("\\", "/")
    new_sh = new.replace("\\", "/")
    lines = [f"[koven] 发现旧版数据目录：{old}"]
    if finding.missing_legacy_database:
        lines.append(
            "[koven] 警告：旧目录里有 db/swarm.db，而新目录还没有 —— "
            "现在直接启动会看不到旧的会话、项目和配置。"
        )
    lines.extend(
        [
            f"[koven] 当前使用的是新目录：{new}",
            "[koven] 数据不会自动搬迁，旧目录也不会被删除；需要旧数据请手动复制（确认无误后再自行处理旧目录）：",
            f'[koven]   Windows: robocopy "{old}" "{new}" /E',
            f'[koven]   sh:      cp -a "{old_sh}/." "{new_sh}/"',
            f"[koven] 旧目录不在默认位置时，可用环境变量 {LEGACY_HOME_ENV}=<旧目录> 显式指向它"
            "（只用于定位，同样不会移动数据）。",
        ]
    )
    return "\n".join(lines)


def warn_legacy_home(
    new_root: str | os.PathLike[str],
    *,
    stream: TextIO | None = None,
    force: bool = False,
) -> LegacyHomeFinding | None:
    """探测并在需要时向 stderr 打一次警告；返回探测结果（无提示时为 ``None``）。

    ``force=True`` 仅用于测试/诊断，跳过"每进程一次"的幂等标记。
    """

    global _warned
    if _warned and not force:
        return None
    finding = detect_legacy_home(new_root)
    _warned = True
    if finding is None:
        return None
    print(format_legacy_warning(finding), file=stream or sys.stderr, flush=True)
    return finding


def reset_legacy_warning_state() -> None:
    """清空进程内的提示标记（测试夹具使用，生产代码不需要调用）。"""

    global _warned
    _warned = False
