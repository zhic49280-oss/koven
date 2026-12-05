"""``terminal.*`` / ``browser.*`` 的运行时生效值（唯一读取口径）。

为什么需要这一层：这四个键过去只过 pydantic 校验，运行时各写各的常量
（命令超时 120s、browser 15s / 30s、``headless=True`` 硬编码），用户在
``config.yaml`` 里改完看不出任何差别。把「读配置 + 默认值 + 单位换算」收敛到
一个模块，``tools``（第 3 层）与 ``integrations``（第 1 层）从同一处取值，
默认值不会再分叉，也让启动日志能如实报告「改的到底算没算」。

约定：

* **优先级**：工具显式入参 > ``KOVEN_SHELL`` 环境变量 > ``config.terminal.shell``
  > ``auto`` 探测（shell 链由 :func:`koven.storage.shell_env.resolve_shell` 实现，
  本模块只负责把 config 里的偏好与校验后的取值交出去）；
* **无效值不抛**：配置语法错/校验错、``terminal.shell: bash`` 之类的越界值一律
  ``warning`` + 回落代码默认值，绝不把配置错误升级成 500；
* **层内依赖**：本模块属 storage（第 1 层），只依赖 ``app_config`` / ``shell_env``，
  不得 import ``runtime`` / ``tools`` / ``integrations``（分层门禁会变红）。
"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from typing import Any, Final

from .app_config import (
    BROWSER_ENGINES,
    DEFAULT_BROWSER_ENGINE,
    LEGACY_BROWSER_ENGINE_ALIASES,
    AppConfig,
    ConfigError,
    load_config,
)
from .paths import AppPaths
from .shell_env import SHELL_CHOICES, ShellSpec, resolve_shell

__all__ = [
    "DEFAULT_BROWSER_ENGINE",
    "DEFAULT_BROWSER_HEADLESS",
    "DEFAULT_BROWSER_TIMEOUT_MS",
    "DEFAULT_BROWSER_TIMEOUT_S",
    "DEFAULT_COMMAND_TIMEOUT_SEC",
    "DEFAULT_EXTRACT_CHAR_LIMIT",
    "DEFAULT_SHELL_PREFERENCE",
    "browser_engine",
    "MAX_EXTRACT_CHAR_LIMIT",
    "MIN_EXTRACT_CHAR_LIMIT",
    "browser_headless",
    "browser_timeout_ms",
    "browser_timeout_s",
    "describe_runtime_settings",
    "disabled_tools",
    "extract_char_limit",
    "load_runtime_config",
    "model_reasoning_effort",
    "plugins_allowlist",
    "resolve_reasoning_effort",
    "runtime_shell",
    "shell_preference",
    "terminal_timeout_sec",
]

_LOGGER = logging.getLogger("koven.storage.runtime_settings")

#: ``config.yaml`` 缺失时的命令超时（秒）；也是 ``run_command`` 的兜底默认值。
DEFAULT_COMMAND_TIMEOUT_SEC: Final[int] = 120
#: ``config.yaml`` 缺失时的浏览器导航/操作超时（秒）。
DEFAULT_BROWSER_TIMEOUT_S: Final[int] = 30
#: 毫秒形态，供 Playwright 的 ``set_default_timeout`` 使用。
DEFAULT_BROWSER_TIMEOUT_MS: Final[int] = DEFAULT_BROWSER_TIMEOUT_S * 1000
#: ``config.yaml`` 缺失时的无头模式（CI / 无桌面环境必须无头）。
DEFAULT_BROWSER_HEADLESS: Final[bool] = True
#: ``config.yaml`` 缺失时的 shell 偏好（按 pwsh → powershell → cmd 探测）。
DEFAULT_SHELL_PREFERENCE: Final[str] = "auto"
#: ``web.extract.char_limit`` 的默认值与硬边界（与 Hermes 的
#: ``web.extract_char_limit`` 对齐：默认 15000，夹在 2000..500000）。
DEFAULT_EXTRACT_CHAR_LIMIT: Final[int] = 15_000
MIN_EXTRACT_CHAR_LIMIT: Final[int] = 2_000
MAX_EXTRACT_CHAR_LIMIT: Final[int] = 500_000

#: 与 pydantic schema 一致的上界（``TerminalConfig.timeout_s`` / ``BrowserConfig.timeout_s``）。
_MAX_COMMAND_TIMEOUT_SEC: Final[int] = 3_600
_MAX_BROWSER_TIMEOUT_S: Final[int] = 600

_TRUE_TEXT: Final[frozenset[str]] = frozenset({"1", "true", "yes", "on"})
_FALSE_TEXT: Final[frozenset[str]] = frozenset({"0", "false", "no", "off"})


def load_runtime_config(
    paths: AppPaths | str | os.PathLike[str] | None = None,
) -> AppConfig:
    """读 ``config.yaml``；任何失败都回落纯默认 :class:`AppConfig` 并 warning。

    运行时不能因为配置文件坏了就 500：启动链（``bootstrap``）已经承担「语法错拒绝
    启动」的决策，这里的调用方是工具/浏览器子进程，只负责拿一个可用的值。
    """

    try:
        return load_config(paths)
    except (ConfigError, OSError) as exc:  # 读失败 / 解析失败 / 校验失败
        _LOGGER.warning(
            "runtime settings → config.yaml unusable (%s), using built-in defaults",
            exc,
        )
        return AppConfig()


def _section(config: AppConfig | Mapping[str, Any] | None, name: str) -> Any:
    if config is None:
        return None
    section = getattr(config, name, None)
    if section is None and isinstance(config, Mapping):
        section = config.get(name)
    return section


def _raw(config: AppConfig | Mapping[str, Any] | None, section: str, key: str) -> Any:
    node = _section(config, section)
    if node is None:
        return None
    if isinstance(node, Mapping):
        return node.get(key)
    return getattr(node, key, None)


def _bounded_int(
    raw: Any,
    fallback: int,
    *,
    label: str,
    minimum: int = 1,
    maximum: int,
) -> int:
    """把配置值收敛成 ``minimum..maximum`` 的整数；转不动就回落并 warning。"""

    if raw is None:
        return fallback
    try:
        value = int(raw)
    except (TypeError, ValueError):
        _LOGGER.warning(
            "runtime settings → %s=%r is not an integer, using default %s",
            label,
            raw,
            fallback,
        )
        return fallback
    if value < minimum or value > maximum:
        _LOGGER.warning(
            "runtime settings → %s=%s out of range %s..%s, clamped",
            label,
            value,
            minimum,
            maximum,
        )
    return max(minimum, min(value, maximum))


def terminal_timeout_sec(config: AppConfig | Mapping[str, Any] | None = None) -> int:
    """``run_command`` 的默认超时（秒）；工具入参仍可覆盖。"""

    return _bounded_int(
        _raw(config, "terminal", "timeout_s"),
        DEFAULT_COMMAND_TIMEOUT_SEC,
        label="terminal.timeout_s",
        maximum=_MAX_COMMAND_TIMEOUT_SEC,
    )


def browser_timeout_s(config: AppConfig | Mapping[str, Any] | None = None) -> int:
    """浏览器导航/操作默认超时（秒）。"""

    return _bounded_int(
        _raw(config, "browser", "timeout_s"),
        DEFAULT_BROWSER_TIMEOUT_S,
        label="browser.timeout_s",
        maximum=_MAX_BROWSER_TIMEOUT_S,
    )


def browser_timeout_ms(config: AppConfig | Mapping[str, Any] | None = None) -> int:
    """浏览器超时的毫秒形态（Playwright 只认毫秒）。"""

    return browser_timeout_s(config) * 1000


def browser_engine(config: AppConfig | Mapping[str, Any] | None = None) -> str:
    """``browser.engine`` 的有效值：``auto`` / ``chromium`` / ``chrome`` / ``msedge``。

    旧配置里的 ``playwright``（框架名被当引擎写进去的）按 ``auto`` 处理并 warning；
    其它未知值同样回落 ``auto``——配置错不该让浏览器档整个不可用。
    本函数是唯一读口径，``browser_runtime`` 与 ``browser_server`` 都从这里取值。
    """

    raw = _raw(config, "browser", "engine")
    text = str(raw).strip().lower() if raw is not None else ""
    if not text:
        return DEFAULT_BROWSER_ENGINE
    if text in BROWSER_ENGINES:
        return text
    alias = LEGACY_BROWSER_ENGINE_ALIASES.get(text)
    if alias is not None:
        _LOGGER.warning(
            "runtime settings → browser.engine=%r is the legacy framework name, using %r",
            raw,
            alias,
        )
        return alias
    _LOGGER.warning(
        "runtime settings → browser.engine=%r is not one of %s, falling back to %r",
        raw,
        "/".join(BROWSER_ENGINES),
        DEFAULT_BROWSER_ENGINE,
    )
    return DEFAULT_BROWSER_ENGINE


def browser_headless(config: AppConfig | Mapping[str, Any] | None = None) -> bool:
    """``browser.headless``：True 时不弹窗口（默认值，桌面端也用无头）。"""

    raw = _raw(config, "browser", "headless")
    if raw is None:
        return DEFAULT_BROWSER_HEADLESS
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, (int, float)):
        return bool(raw)
    text = str(raw).strip().lower()
    if text in _TRUE_TEXT:
        return True
    if text in _FALSE_TEXT:
        return False
    _LOGGER.warning(
        "runtime settings → browser.headless=%r is not a boolean, using default %s",
        raw,
        DEFAULT_BROWSER_HEADLESS,
    )
    return DEFAULT_BROWSER_HEADLESS


def extract_char_limit(config: AppConfig | Mapping[str, Any] | None = None) -> int:
    """``web.extract.char_limit``：``web_extract`` 的默认正文字符预算。

    语义（与 Hermes 的 ``web.extract_char_limit`` 对齐）：

    * 未配置 / 配置读不了 → ``15000``；
    * 类型非法（字符串、``null`` 里的非数字） → ``15000`` + warning，绝不把
      坏配置升级成异常；
    * 数值越界 → 夹到 ``2000..500000``（warning 里写出夹紧后的值），因为
      「预算太大」只会多耗 token、「太小」则截断得没法读，都不该让工具直接失败。

    工具显式入参始终优先，本函数只负责「没传时用什么」。
    """

    raw = _raw(config, "web", "extract")
    raw = raw.get("char_limit") if isinstance(raw, Mapping) else getattr(raw, "char_limit", None)
    if raw is None:
        return DEFAULT_EXTRACT_CHAR_LIMIT
    try:
        value = int(raw)
    except (TypeError, ValueError):
        _LOGGER.warning(
            "runtime settings → web.extract.char_limit=%r is not an integer, using default %s",
            raw,
            DEFAULT_EXTRACT_CHAR_LIMIT,
        )
        return DEFAULT_EXTRACT_CHAR_LIMIT
    if value < MIN_EXTRACT_CHAR_LIMIT or value > MAX_EXTRACT_CHAR_LIMIT:
        clamped = max(MIN_EXTRACT_CHAR_LIMIT, min(value, MAX_EXTRACT_CHAR_LIMIT))
        _LOGGER.warning(
            "runtime settings → web.extract.char_limit=%s out of range %s..%s, clamped to %s",
            value,
            MIN_EXTRACT_CHAR_LIMIT,
            MAX_EXTRACT_CHAR_LIMIT,
            clamped,
        )
        return clamped
    return value


def disabled_tools(config: AppConfig | Mapping[str, Any] | None = None) -> tuple[str, ...]:
    """``tools.disabled``：全局工具黑名单（空/缺失 = 不禁用任何工具）。

    只做「去空白 + 去重 + 保序」；**是否认识这个工具名由工具层判定**
    （storage 第 1 层不能 import tools，见 ``koven.tools.disabled``）。
    非列表/条目不是字符串 → 该条目忽略并 warning，绝不整份配置报废。
    """

    raw = _raw(config, "tools", "disabled")
    if raw is None:
        return ()
    if isinstance(raw, str):  # 单个工具名容错（仍按 1 条处理，不按字符拆）
        raw = [raw]
    if not isinstance(raw, (list, tuple, set, frozenset)):
        _LOGGER.warning(
            "runtime settings → tools.disabled=%r is not a list, ignoring", raw
        )
        return ()
    names: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            _LOGGER.warning("runtime settings → tools.disabled entry %r is not a string, ignored", item)
            continue
        name = item.strip()
        if name and name not in names:
            names.append(name)
    return tuple(names)


def plugins_allowlist(config: AppConfig | Mapping[str, Any] | None = None) -> tuple[str, ...]:
    """``plugins.enabled``：允许加载的插件清单（空/缺失 = 不限制，保持现状）。

    与 ``config/plugins.json`` 的关系：这里是**加载闸门**（config.yaml 是用户
    手改的声明），``plugins.json`` 仍是启用状态（界面开关写的）。两者都满足
    才真正加载；本函数只吐出清单，交集判定在 ``core.plugins``。
    """

    raw = _raw(config, "plugins", "enabled")
    if raw is None:
        return ()
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, (list, tuple, set, frozenset)):
        _LOGGER.warning("runtime settings → plugins.enabled=%r is not a list, ignoring", raw)
        return ()
    ids: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            _LOGGER.warning("runtime settings → plugins.enabled entry %r is not a string, ignored", item)
            continue
        value = item.strip()
        if value and value not in ids:
            ids.append(value)
    return tuple(ids)


def shell_preference(config: AppConfig | Mapping[str, Any] | None = None) -> str:
    """``terminal.shell``（auto/pwsh/powershell/cmd）；越界值回落 ``auto``。

    这里**只**读 config；``KOVEN_SHELL`` 与工具显式入参的优先级由
    :func:`koven.storage.shell_env.resolve_shell` 统一裁决，避免两处各排一套顺序。
    """

    raw = _raw(config, "terminal", "shell")
    text = str(raw).strip().lower() if raw is not None else ""
    if not text:
        return DEFAULT_SHELL_PREFERENCE
    if text in SHELL_CHOICES:
        return text
    _LOGGER.warning(
        "runtime settings → terminal.shell=%r is not one of %s, falling back to auto",
        raw,
        "/".join(SHELL_CHOICES),
    )
    return DEFAULT_SHELL_PREFERENCE


def runtime_shell(
    paths: AppPaths | str | os.PathLike[str] | None = None,
    *,
    preference: str | None = None,
    configured: str | None = None,
) -> ShellSpec:
    """解析「实际会用哪个 shell」：工具入参 > ``KOVEN_SHELL`` > config > auto。

    ``configured`` 显式传入时不再读盘（调用方已经从 ``ctx.extras`` 拿到配置）；
    否则按 ``paths``/默认数据根读 ``config.yaml``。结果带 ``preference`` / ``source``，
    启动日志和工具 meta 都靠它说明「这个 shell 是哪来的」。
    """

    if configured is None:
        configured = shell_preference(load_runtime_config(paths))
    return resolve_shell(preference, configured=configured)


def model_reasoning_effort(
    paths: AppPaths | str | os.PathLike[str] | None = None,
) -> str | None:
    """``config.yaml`` 里用户**显式写下**的 ``model.reasoning_effort``。

    为什么不直接用 :attr:`AppConfig.model.reasoning_effort`：pydantic 默认值就是
    ``"medium"``，用它会让「用户没配」和「用户配了 medium」无法区分，最终每次
    请求都被强行补一个 medium。这里只认文件里真实存在的键；没写 / 值非法 /
    文件读不了 → ``None``（调用方据此**不传**该参数）。
    """

    from .app_config import config_path, parse_config_text  # noqa: PLC0415 - 与读取路径同源

    try:
        target = config_path(paths)
        if not target.is_file():
            return None
        data = parse_config_text(target.read_text(encoding="utf-8"), source=str(target))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        # 语法/编码错误由启动链负责拒绝；这里只保证「拿不到就不发」，不升级成异常。
        _LOGGER.warning(
            "runtime settings → model.reasoning_effort unreadable (%s), not sent", exc
        )
        return None
    section = data.get("model")
    raw = section.get("reasoning_effort") if isinstance(section, Mapping) else None
    if raw is None:
        return None
    from koven.providers.reasoning import normalize_reasoning_effort  # noqa: PLC0415

    value = normalize_reasoning_effort(raw)
    if value is None:
        _LOGGER.warning(
            "runtime settings → model.reasoning_effort=%r is invalid, not sent", raw
        )
    return value


def resolve_reasoning_effort(profile_value: Any, config_value: Any) -> tuple[str | None, str]:
    """档位优先级：**角色档案 > ``config.yaml`` > 不传**。

    返回 ``(effort, source)``；``source`` ∈ ``role_profile`` / ``config`` /
    ``unset``，供启动日志与 ``worker.started`` 事件如实报告来源。
    任何一侧为空/非法都不算数——绝不在这里补 ``medium``。
    """

    from koven.providers.reasoning import normalize_reasoning_effort  # noqa: PLC0415

    profile = normalize_reasoning_effort(profile_value)
    if profile is not None:
        return profile, "role_profile"
    configured = normalize_reasoning_effort(config_value)
    if configured is not None:
        return configured, "config"
    return None, "unset"


def describe_runtime_settings(
    config: AppConfig | Mapping[str, Any] | None = None,
) -> list[str]:
    """启动日志用的「实际生效值」（英文，``→`` 风格）。

    存在的唯一理由：这些键以前改了不生效，用户无从判断；现在启动时如实打出
    解析结果（含 shell 的来源），改完重启就能一眼看出算没算。
    """

    cfg = config if config is not None else load_runtime_config()
    shell = runtime_shell(configured=shell_preference(cfg))
    version = f" {shell.version}" if shell.version else ""
    engine = browser_engine(cfg)
    requested = _raw(cfg, "browser", "engine")
    requested_text = str(requested).strip() if requested is not None else ""
    requested_part = f" requested={requested_text}" if requested_text and requested_text != engine else ""
    disabled = disabled_tools(cfg)
    allow = plugins_allowlist(cfg)
    return [
        f"terminal → shell={shell.kind}{version} preference={shell.preference}"
        f" source={shell.source} timeout={terminal_timeout_sec(cfg)}s",
        f"browser → headless={str(browser_headless(cfg)).lower()}"
        f" timeout={browser_timeout_s(cfg)}s ({browser_timeout_ms(cfg)}ms)"
        f" engine={engine}{requested_part}",
        f"web.extract → char_limit={extract_char_limit(cfg)}",
        f"tools → disabled={','.join(disabled) if disabled else 'none'}",
        f"plugins → allowlist={','.join(allow) if allow else 'none (all enabled plugins load)'}",
    ]
