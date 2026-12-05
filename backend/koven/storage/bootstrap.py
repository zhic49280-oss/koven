"""启动链装配：家目录 → ``.env`` → 密钥迁移 → ``config.yaml`` → :class:`AppConfig`。

卡片要求（Koven 启动链）：``serve`` / ``setup`` / ``doctor`` / sidecar 启动前统一走
同一条装配顺序，保证「用户在 ``config.yaml`` / ``.env`` 里改的东西真的生效」：

1. :func:`koven.storage.layout.ensure_layout`：幂等建家目录，缺 ``config.yaml``
   时用带注释的模板播种（只补缺失，永不覆盖）；
2. :func:`load_env`：把 ``<home>/.env`` 里**白名单内**的密钥名注入 ``os.environ``
   （白名单外的变量不注入，避免 ``.env`` 变成任意环境变量后门；已存在的环境变量
   优先，不被 ``.env`` 覆盖）；
3. :func:`koven.storage.migration.migrate_dpapi_to_env`：旧 DPAPI 库一次性迁到
   ``.env``；任何失败只产生 warning，绝不阻断启动（首次迁移成功后会再注入一次，
   让本次启动就能用上新迁移的密钥）；
4. :func:`koven.storage.app_config.load_config`：默认值 → ``config.yaml`` →
   ``KOVEN__*`` 三层合并 + pydantic 校验，得到 :class:`AppConfig`。

失败策略（卡片约定「失败时可读报错但不阻断启动，除非 config 语法错」）：

- ``.env`` 读写/迁移失败 → warning，继续；
- ``config.yaml`` **语法**错（:class:`ConfigError`，非校验错）→ 向上抛，由入口
  决定拒绝启动（配置写坏了继续跑只会得到莫名其妙的行为）；
- ``config.yaml`` **语义**校验失败（如 ``web.search.primary: bing``）→ warning +
  回退纯默认 :class:`AppConfig`，服务仍可启动，且错误信息里带具体字段。

另外提供 :func:`inspect_config`（``doctor`` 只读探查用，不建目录）。
本模块位于 storage 层：只依赖同层模块，第三方/上层依赖（凭据库、密钥目录）全部延迟
import，失败只降级。
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, MutableMapping

from .app_config import (
    AppConfig,
    ConfigError,
    ConfigValidationError,
    config_path,
    load_config,
)
from .dotenv import parse_with_warnings
from .layout import ensure_layout
from .migration import migrate_dpapi_to_env, warn_legacy_home
from .paths import AppPaths
from .runtime_settings import describe_runtime_settings

__all__ = [
    "BootstrapResult",
    "STATIC_ENV_ALLOWLIST",
    "bootstrap",
    "env_allowlist",
    "inspect_config",
    "load_env",
]

_LOGGER = logging.getLogger(__name__)

#: 兜底白名单：与 ``config/secrets_catalog.json`` 的 ``via=api_key`` 条目一一对应。
#: 目录文件缺失/损坏时仍然按这份名单注入，避免「配置目录没播种 → 密钥全不生效」。
STATIC_ENV_ALLOWLIST: frozenset[str] = frozenset(
    {
        "ANTHROPIC_API_KEY",
        "BRAVE_API_KEY",
        "BRV_API_KEY",
        "CURSOR_API_KEY",
        "DEEPSEEK_API_KEY",
        "ELEVENLABS_API_KEY",
        "EXA_API_KEY",
        "FAL_API_KEY",
        "FIRECRAWL_API_KEY",
        "GEMINI_API_KEY",
        "GITHUB_TOKEN",
        "HINDSIGHT_API_KEY",
        "MOONSHOT_API_KEY",
        "NOUS_API_KEY",
        "OPENAI_API_KEY",
        "OPENROUTER_API_KEY",
        "QWEN_API_KEY",
        "REPLICATE_API_KEY",
        "SILICONFLOW_API_KEY",
        "STABILITY_API_KEY",
        "TAVILY_API_KEY",
        "WINDSURF_API_KEY",
        "XIAOMI_API_KEY",
    }
)

#: 缓存「目录推导出的白名单」，避免每次启动都读 JSON。
_CATALOG_ALLOWLIST: frozenset[str] | None = None


def _catalog_allowlist() -> frozenset[str]:
    """从密钥目录推导环境变量白名单（与迁移模块的命名规则完全一致）。"""

    global _CATALOG_ALLOWLIST
    if _CATALOG_ALLOWLIST is not None:
        return _CATALOG_ALLOWLIST
    names: set[str] = set()
    try:
        from ..secrets.catalog import load_catalog  # noqa: PLC0415 - 目录缺失不应影响启动

        from .migration import catalog_env_map  # noqa: PLC0415 - 同层延迟导入

        names.update(catalog_env_map(load_catalog()).values())
    except Exception:  # noqa: BLE001 - 目录损坏只降级到静态白名单
        _LOGGER.debug("读取密钥目录失败，使用静态 .env 白名单", exc_info=True)
    _CATALOG_ALLOWLIST = frozenset(names) | STATIC_ENV_ALLOWLIST
    return _CATALOG_ALLOWLIST


def env_allowlist() -> frozenset[str]:
    """返回允许从 ``.env`` 注入的环境变量名（目录推导 + 静态兜底）。"""

    return _catalog_allowlist()


def load_env(
    paths: AppPaths | str | os.PathLike[str] | None = None,
    *,
    environ: MutableMapping[str, str] | None = None,
    allowlist: Iterable[str] | None = None,
) -> dict[str, list[str]]:
    """把 ``<home>/.env`` 注入 ``environ``（默认 ``os.environ``），返回注入清单。

    语义（与 impl-spec §5.2 一致）：

    - 只注入 ``allowlist`` 内的键（默认 :func:`env_allowlist`）；其余键**不注入**，
      但会在 ``ignored`` 里列出名字，方便诊断「我配了却没生效」；
    - 空值不注入（空 key 等于没配）；
    - **已存在的环境变量优先**：显式 ``export`` 的值不被磁盘 ``.env`` 覆盖；
    - 返回值只含键名与告警，**绝不含密钥值**，可直接打印/进日志。

    文件不存在返回空结果，不创建任何文件（只读操作）。
    """

    resolved = paths if isinstance(paths, AppPaths) else AppPaths(paths, create=False)
    target = resolved.resolve_inside(resolved.root / ".env")
    result: dict[str, list[str]] = {
        "injected": [],
        "kept": [],
        "ignored": [],
        "empty": [],
        "warnings": [],
    }
    if not target.is_file():
        return result
    try:
        text = target.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        result["warnings"].append(f"读取 {target} 失败：{type(exc).__name__}: {exc}（已跳过 .env）")
        return result

    values, warnings = parse_with_warnings(text)
    result["warnings"].extend(f"{target.name}: {item}" for item in warnings)
    allowed = frozenset(allowlist) if allowlist is not None else env_allowlist()
    store = os.environ if environ is None else environ
    for key in sorted(values):
        value = values[key]
        if key not in allowed:
            result["ignored"].append(key)
            continue
        if not value.strip():
            result["empty"].append(key)
            continue
        if store.get(key, ""):
            # 显式环境变量（桌面壳/CI 注入）优先，磁盘文件不覆盖。
            result["kept"].append(key)
            continue
        store[key] = value
        result["injected"].append(key)
    return result


@dataclass(slots=True)
class BootstrapResult:
    """一次启动装配的结果（全部为可打印的信息，不含密钥值）。"""

    config: AppConfig
    paths: AppPaths
    created: list[str] = field(default_factory=list)
    env: dict[str, list[str]] = field(default_factory=dict)
    migration: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    #: ``config.yaml`` 语义校验失败时的可读原因；此时 ``config`` 已回退默认值。
    config_error: str | None = None


def bootstrap(
    paths: AppPaths | str | os.PathLike[str] | None = None,
    *,
    warn: Callable[[str], None] | None = None,
) -> BootstrapResult:
    """按固定顺序装配启动环境；``config.yaml`` 语法错时抛 :class:`ConfigError`。

    ``paths`` 为空时用默认数据根（``KOVEN_HOME`` / ``%LOCALAPPDATA%\\Koven``）。
    调用方（``server_main`` / ``cli serve|setup|doctor``）应把 ``warn`` 接到自己的
    stderr 输出上，让用户看到「哪一步降级了」。

    ``web.search.primary`` 不在这里落地：搜索路由器属于 tools 层，storage 反向引用会
    违反分层门禁，改由组合根（``api.swarm_service`` 收到显式 ``AppConfig`` 时）应用。
    """

    def emit(text: str) -> None:
        if warn is not None:
            warn(text)
        else:
            _LOGGER.warning(text)

    resolved = paths if isinstance(paths, AppPaths) else AppPaths(paths)

    # 旧数据目录（Koven）只提示不搬迁；显式 KOVEN_HOME 时用户已知根在哪。
    if not str(os.environ.get("KOVEN_HOME", "")).strip():
        try:
            warn_legacy_home(resolved.root)
        except Exception:  # noqa: BLE001 - 探测失败绝不能阻断启动
            pass
    warnings: list[str] = []

    # 1) 家目录布局：只补缺失，幂等。
    try:
        created = ensure_layout(resolved)
    except Exception as exc:  # noqa: BLE001 - 目录问题在后续步骤会暴露成具体错误
        created = []
        message = f"家目录布局失败：{type(exc).__name__}: {exc}"
        warnings.append(message)
        emit(message)

    # 2) .env 注入（白名单，已有环境变量优先）。
    env = load_env(resolved)
    warnings.extend(env.get("warnings", []))

    # 3) DPAPI → .env 一次性迁移（best-effort）。
    migration: dict[str, Any] = {}
    try:
        migration = migrate_dpapi_to_env(resolved)
    except Exception as exc:  # noqa: BLE001 - 迁移失败绝不能阻断启动
        message = f"密钥迁移失败（已跳过，可重跑 koven setup）：{type(exc).__name__}: {exc}"
        migration = {"ok": False, "error": message}
        warnings.append(message)
        emit(message)
    if migration.get("ok"):
        # 首次迁移刚写出 .env：再注入一次，本次启动即可用（load_env 不覆盖已有变量）。
        env = load_env(resolved)
        warnings.extend(env.get("warnings", []))

    # 4) config.yaml → AppConfig；语法错向上抛，校验错回退默认值。
    config_error: str | None = None
    try:
        config = load_config(resolved)
    except ConfigValidationError as exc:
        config_error = str(exc)
        config = AppConfig()
        warnings.append(f"{config_error}（已回退默认配置继续启动）")
        emit(warnings[-1])

    # 5) 运行时生效值：terminal.shell / terminal.timeout_s / browser.headless /
    #    browser.timeout_s 以前只过 schema 校验，用户在 config.yaml 里改完看不出效果。
    #    这里把**真正会用到的值**打一行，改完重启即可核对（无效值已在解析时 warning）。
    try:
        for line in describe_runtime_settings(config):
            emit(line)
    except Exception as exc:  # noqa: BLE001 - 报告失败绝不阻断启动
        emit(f"runtime settings → could not report effective values: {exc}")

    return BootstrapResult(
        config=config,
        paths=resolved,
        created=created,
        env=env,
        migration=migration,
        warnings=warnings,
        config_error=config_error,
    )


def inspect_config(paths: AppPaths | str | os.PathLike[str] | None = None) -> dict[str, Any]:
    """只读探查 ``config.yaml``：能否解析 + 关键字段（``doctor`` 用，零副作用）。

    返回 ``{"path", "exists", "ok", "error", "fields"}``；``fields`` 只放几个最常被问
    到的生效字段（模型/轮次/写权限/搜索源/网关），不回显任何密钥。
    """

    # create=False：doctor 的探查本身不得建目录/播种。
    resolved = paths if isinstance(paths, AppPaths) else AppPaths(paths, create=False)
    target = config_path(resolved)
    payload: dict[str, Any] = {
        "path": str(target),
        "exists": target.is_file(),
        "ok": False,
        "error": None,
        "fields": {},
    }
    if not target.is_file():
        payload["error"] = "config.yaml 不存在（首次启动/koven setup 会用默认模板创建）"
        return payload
    try:
        config = load_config(resolved)
    except ConfigError as exc:
        payload["error"] = str(exc)
        return payload
    payload["ok"] = True
    payload["fields"] = {
        "model.provider": config.model.provider,
        "model.model": config.model.model,
        "agent.max_turns": config.agent.max_turns,
        "agent.allow_writes": config.agent.allow_writes,
        "web.search.primary": config.web.search.primary,
        "gateway": f"{config.gateway.host}:{config.gateway.port}",
    }
    return payload
