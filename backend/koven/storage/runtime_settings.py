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

from .app_config import AppConfig, ConfigError, load_config
from .paths import AppPaths
from .shell_env import SHELL_CHOICES, ShellSpec, resolve_shell

__all__ = [
    "DEFAULT_BROWSER_HEADLESS",
    "DEFAULT_BROWSER_TIMEOUT_MS",
    "DEFAULT_BROWSER_TIMEOUT_S",
    "DEFAULT_COMMAND_TIMEOUT_SEC",
    "DEFAULT_SHELL_PREFERENCE",
    "browser_headless",
    "browser_timeout_ms",
    "browser_timeout_s",
    "describe_runtime_settings",
    "load_runtime_config",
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


def describe_runtime_settings(
    config: AppConfig | Mapping[str, Any] | None = None,
) -> list[str]:
    """启动日志用的两行「实际生效值」（英文，``→`` 风格）。

    存在的唯一理由：这四个键以前改了不生效，用户无从判断；现在启动时如实打出
    解析结果（含 shell 的来源），改完重启就能一眼看出算没算。
    """

    cfg = config if config is not None else load_runtime_config()
    shell = runtime_shell(configured=shell_preference(cfg))
    version = f" {shell.version}" if shell.version else ""
    engine = str(_raw(cfg, "browser", "engine") or "playwright")
    return [
        f"terminal → shell={shell.kind}{version} preference={shell.preference}"
        f" source={shell.source} timeout={terminal_timeout_sec(cfg)}s",
        f"browser → headless={str(browser_headless(cfg)).lower()}"
        f" timeout={browser_timeout_s(cfg)}s ({browser_timeout_ms(cfg)}ms) engine={engine}",
    ]
