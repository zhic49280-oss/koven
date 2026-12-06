"""``<home>/config.yaml`` 的加载、校验、点路径读写与原子落盘（P1 / impl-spec §5.1）。

三层合并（后者覆盖前者）：

1. 代码内 :data:`DEFAULT_CONFIG`；
2. ``<home>/config.yaml``；
3. 环境变量 ``KOVEN__MODEL__PROVIDER``（双下划线分段，段名转小写）。

校验用 pydantic；失败抛 :class:`ConfigValidationError`，``errors`` 形如
``[{"path": "web.search.primary", "message": "unknown source: bing"}]``，
API 层可直接映射 422（``as_http()``）。

写盘：**不用 ruamel**（不新增依赖），重写整个文件，写前把旧文件备份成
``config.yaml.bak``，同目录临时文件 ``mkstemp`` + ``os.replace`` 原子替换。

YAML 解析只用标准库实现本仓库配置所需的子集：嵌套映射、``[a, b]`` 列表、
引号/数字/布尔/null 标量、``#`` 注释（含行尾）。不支持锚点、多行字符串与
flow mapping——遇到就报清晰的 :class:`ConfigError`，不静默猜。
"""

from __future__ import annotations

import copy
import json
import logging
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any, Final, Literal, Mapping
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from .paths import AppPaths

__all__ = [
    "APPROVAL_POLICIES",
    "BROWSER_ENGINES",
    "DEFAULT_BROWSER_ENGINE",
    "DEFAULT_CONFIG",
    "ENV_PREFIX",
    "LEGACY_BROWSER_ENGINE_ALIASES",
    "SEARCH_SOURCES",
    "AppConfig",
    "ConfigError",
    "ConfigPathError",
    "ConfigValidationError",
    "UpdatesConfig",
    "apply_env_overrides",
    "config_path",
    "deep_merge",
    "destructive_command_policy",
    "dump_config_text",
    "get_path",
    "is_https_url",
    "load_config",
    "load_raw_config",
    "parse_config_text",
    "read_file_config",
    "save_config_value",
    "set_path",
    "streaming_enabled",
    "validate_config",
    "write_config",
]

#: 环境变量前缀（双下划线分段），例如 ``KOVEN__WEB__SEARCH__PRIMARY=tavily``。
ENV_PREFIX: Final = "KOVEN__"

#: 搜索源白名单（与 impl-spec §2.3 一致；``nous`` = Nous 订阅托管网关）。
SEARCH_SOURCES: Final[tuple[str, ...]] = (
    "firecrawl",
    "tavily",
    "brave",
    "exa",
    "nous",
    "builtin",
    "browser",
)

#: ``approvals.destructive_commands`` 的合法值（与 :class:`ApprovalsConfig` 一致）。
APPROVAL_POLICIES: Final[tuple[str, ...]] = ("allow", "ask", "deny")

#: ``browser.engine`` 的合法值：决定自动化用哪个浏览器二进制（不是框架名）。
#:
#: * ``auto``：自带 Chromium → 系统 Chrome → 系统 Edge；
#: * ``chromium``：只用 Playwright 自带 Chromium（缺失时自动安装）；
#: * ``chrome`` / ``msedge``：只用系统浏览器的对应通道，没装才回落 ``auto`` 并报原因。
BROWSER_ENGINES: Final[tuple[str, ...]] = ("auto", "chromium", "chrome", "msedge")

#: ``browser.engine`` 缺省值。
DEFAULT_BROWSER_ENGINE: Final[str] = "auto"

#: 兼容旧配置：``playwright`` 曾是「框架名」被误当引擎写进 ``config.yaml``，按 ``auto`` 处理。
LEGACY_BROWSER_ENGINE_ALIASES: Final[dict[str, str]] = {"playwright": DEFAULT_BROWSER_ENGINE}

_LOGGER: Final = logging.getLogger("koven.storage.app_config")

#: 代码内默认配置（与 ``config.yaml`` 模板一一对应）。
DEFAULT_CONFIG: Final[dict[str, Any]] = {
    "_config_version": 1,
    "model": {
        "provider": "xiaomi",
        "model": "mimo-v2.6-flash",
        "reasoning_effort": "medium",
    },
    "agent": {
        "max_turns": 30,
        "allow_writes": True,
        "context_window": 0,
    },
    "memory": {
        "enabled": True,
        "user_profile_enabled": True,
        "memory_char_limit": 8000,
        "user_char_limit": 4000,
    },
    "delegation": {
        "max_concurrent_children": 6,
        "max_iterations": 30,
        "default_readonly": True,
        "worktree_isolation": False,
    },
    "terminal": {
        "shell": "auto",
        "timeout_s": 120,
    },
    "browser": {
        "engine": "auto",
        "headless": True,
        "timeout_s": 30,
    },
    "web": {
        "search": {
            "primary": "firecrawl",
            "order": list(SEARCH_SOURCES),
        },
        "extract": {
            "char_limit": 15000,
        },
        # 搜索执行后端："openai-native" = 由 Codex Responses 服务端 web_search 执行；
        # 空串 = 走本地搜索降级链。
        "search_backend": "",
    },
    "tools": {
        "computer_use": False,
        "disabled": [],
    },
    "compression": {
        "max_context_ratio": 0.75,
        "keep_recent_turns": 12,
    },
    "streaming": {"enabled": True},
    "approvals": {
        "destructive_commands": "ask",
        "enabled": False,
        "timeout_seconds": 300,
        "tools": ["run_command", "terminal"],
    },
    "sessions": {
        "auto_title": True,
    },
    "gateway": {
        "host": "127.0.0.1",
        "port": 8765,
    },
    "plugins": {"enabled": []},
    #: 更新通道：只有非空的 HTTPS 清单地址才会真的联网检查（见 ``api/updates.py``）。
    #: 默认留空 = 未配置，接口回 ``configured=false``，绝不猜发布源。
    "updates": {"manifest_url": ""},
}


# ---------------------------------------------------------------------------
# 错误类型
# ---------------------------------------------------------------------------


class ConfigError(RuntimeError):
    """配置文件缺失之外的读取/解析失败（消息里不含密钥，配置本就不该有密钥）。"""


class ConfigPathError(ConfigError, ValueError):
    """点路径非法，或中途撞到非映射节点。"""


class ConfigValidationError(ConfigError):
    """pydantic 校验失败；``errors`` 可直接序列化为 422 响应体。"""

    def __init__(self, errors: list[dict[str, str]]) -> None:
        self.errors = errors
        super().__init__(
            "配置校验失败：" + "; ".join(f"{item['path']}={item['message']}" for item in errors)
        )

    @property
    def status_code(self) -> int:
        return 422

    def as_http(self) -> dict[str, list[dict[str, str]]]:
        return {"errors": self.errors}


# ---------------------------------------------------------------------------
# 极简 YAML 子集（标准库实现）
# ---------------------------------------------------------------------------

_INT_RE: Final = re.compile(r"^[+-]?\d+$")
_FLOAT_RE: Final = re.compile(r"^[+-]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?$")
_PLAIN_SCALAR_RE: Final = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./:@%+-]*$")
_KEY_SHAPE_RE: Final = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_-]*$")


def _strip_comment(line: str) -> str:
    """去掉引号外的注释：``#`` 在行首或前面有空白时才算注释。"""

    in_single = False
    in_double = False
    for index, char in enumerate(line):
        if char == "'" and not in_double:
            in_single = not in_single
        elif char == '"' and not in_single:
            in_double = not in_double
        elif char == "#" and not in_single and not in_double:
            if index == 0 or line[index - 1] in " \t":
                return line[:index]
    return line


def _split_flow(text: str) -> list[str]:
    """按顶层逗号切分 ``[a, b]`` 内部（引号/嵌套括号内的逗号不切）。"""

    parts: list[str] = []
    buffer: list[str] = []
    quote: str | None = None
    depth = 0
    for char in text:
        if quote is not None:
            buffer.append(char)
            if char == quote:
                quote = None
            continue
        if char in ("'", '"'):
            quote = char
            buffer.append(char)
            continue
        if char in "[{":
            depth += 1
            buffer.append(char)
            continue
        if char in "]}":
            depth -= 1
            buffer.append(char)
            continue
        if char == "," and depth == 0:
            parts.append("".join(buffer).strip())
            buffer = []
            continue
        buffer.append(char)
    tail = "".join(buffer).strip()
    if tail:
        parts.append(tail)
    return parts


def _parse_scalar(text: str, lineno: int) -> Any:
    value = text.strip()
    if not value:
        return ""

    if value.startswith("["):
        if not value.endswith("]"):
            raise ConfigError(f"第 {lineno} 行列表缺少 ']'：{value!r}")
        inner = value[1:-1].strip()
        if not inner:
            return []
        return [_parse_scalar(part, lineno) for part in _split_flow(inner)]

    if value.startswith("{"):
        raise ConfigError(f"第 {lineno} 行不支持 flow mapping：{value!r}（请用缩进映射）")

    if value[0] == '"':
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError as exc:
            raise ConfigError(f"第 {lineno} 行双引号字符串非法：{value!r}") from exc
        if not isinstance(parsed, str):
            raise ConfigError(f"第 {lineno} 行不是字符串标量：{value!r}")
        return parsed

    if value[0] == "'":
        if len(value) < 2 or not value.endswith("'"):
            raise ConfigError(f"第 {lineno} 行单引号未闭合：{value!r}")
        return value[1:-1].replace("''", "'")

    lowered = value.lower()
    if lowered in ("null", "~"):
        return None
    if lowered in ("true", "false"):
        return lowered == "true"
    if _INT_RE.match(value):
        return int(value)
    if _FLOAT_RE.match(value):
        return float(value)
    return value


def _tokenize(text: str) -> list[tuple[int, int, str]]:
    tokens: list[tuple[int, int, str]] = []
    for lineno, raw in enumerate(text.splitlines(), start=1):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        if raw.strip() in ("---", "..."):
            continue
        body = _strip_comment(raw)
        if not body.strip():
            continue
        leading = body[: len(body) - len(body.lstrip(" \t"))]
        if "\t" in leading:
            raise ConfigError(f"第 {lineno} 行使用了 Tab 缩进，请改用空格")
        indent = len(body) - len(body.lstrip(" "))
        tokens.append((lineno, indent, body.strip()))
    return tokens


def _parse_block(tokens: list[tuple[int, int, str]], index: int, indent: int) -> tuple[Any, int]:
    if index >= len(tokens):
        return None, index
    if tokens[index][2].startswith("- "):
        return _parse_list(tokens, index, indent)
    return _parse_map(tokens, index, indent)


def _parse_map(tokens: list[tuple[int, int, str]], index: int, indent: int) -> tuple[dict[str, Any], int]:
    result: dict[str, Any] = {}
    while index < len(tokens):
        lineno, current_indent, content = tokens[index]
        if current_indent < indent:
            break
        if current_indent > indent:
            raise ConfigError(f"第 {lineno} 行缩进不一致（期望 {indent}，实际 {current_indent}）")
        if content.startswith("- "):
            raise ConfigError(f"第 {lineno} 行：映射中混入了列表项")
        if ":" not in content:
            raise ConfigError(f"第 {lineno} 行缺少 ':'：{content!r}")

        raw_key, raw_value = content.split(":", 1)
        key = raw_key.strip()
        raw_value = raw_value.strip()
        if not key:
            raise ConfigError(f"第 {lineno} 行键名为空")
        if key.startswith(("'", '"')):
            key = str(_parse_scalar(key, lineno))

        index += 1
        if raw_value:
            result[key] = _parse_scalar(raw_value, lineno)
        elif index < len(tokens) and tokens[index][1] > indent:
            child, index = _parse_block(tokens, index, tokens[index][1])
            result[key] = child
        else:
            result[key] = None
    return result, index


def _parse_list(tokens: list[tuple[int, int, str]], index: int, indent: int) -> tuple[list[Any], int]:
    items: list[Any] = []
    while index < len(tokens):
        lineno, current_indent, content = tokens[index]
        if current_indent < indent:
            break
        if current_indent > indent:
            raise ConfigError(f"第 {lineno} 行缩进不一致（期望 {indent}，实际 {current_indent}）")
        if not content.startswith("- "):
            break
        rest = content[2:].strip()
        index += 1
        if re.match(r"^[A-Za-z0-9_][A-Za-z0-9_-]*\s*:", rest):
            raise ConfigError(f"第 {lineno} 行不支持列表内映射项：{rest!r}（请改用 flow 写法）")
        if rest:
            items.append(_parse_scalar(rest, lineno))
        elif index < len(tokens) and tokens[index][1] > indent:
            child, index = _parse_block(tokens, index, tokens[index][1])
            items.append(child)
        else:
            items.append(None)
    return items, index


def parse_config_text(text: str, *, source: str = "config.yaml") -> dict[str, Any]:
    """解析配置文本；根节点必须是映射，否则抛 :class:`ConfigError`。"""

    tokens = _tokenize(text)
    if not tokens:
        return {}
    indent = tokens[0][1]
    if tokens[0][2].startswith("- "):
        raise ConfigError(f"{source} 的根节点必须是映射，不能是列表")
    data, index = _parse_map(tokens, 0, indent)
    if index != len(tokens):
        lineno = tokens[index][0]
        raise ConfigError(f"{source} 第 {lineno} 行无法解析（缩进或结构错误）")
    return data


def _render_scalar(value: Any) -> str:
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, str):
        looks_typed = (
            value.lower() in ("true", "false", "null", "~")
            or _INT_RE.match(value) is not None
            or _FLOAT_RE.match(value) is not None
        )
        if value and _PLAIN_SCALAR_RE.match(value) and not looks_typed:
            return value
        return json.dumps(value, ensure_ascii=False)
    # 兜底：JSON 是 YAML 子集，flow 写法不会破坏文件。
    return json.dumps(value, ensure_ascii=False)


def _render_list(values: list[Any]) -> str:
    if not values:
        return "[]"
    if all(not isinstance(item, (dict, list)) for item in values):
        return "[" + ", ".join(_render_scalar(item) for item in values) + "]"
    return json.dumps(values, ensure_ascii=False)


def dump_config_text(data: Mapping[str, Any], *, _indent: int = 0) -> str:
    """把配置映射渲染成 YAML 文本（不保留原注释——写盘按规格重写全文件）。"""

    if not isinstance(data, Mapping):
        raise TypeError(f"配置根节点必须是映射，收到 {type(data).__name__}")
    pad = " " * _indent
    lines: list[str] = []
    for key, value in data.items():
        key_text = str(key) if _KEY_SHAPE_RE.match(str(key)) else json.dumps(str(key), ensure_ascii=False)
        if isinstance(value, Mapping):
            if value:
                lines.append(f"{pad}{key_text}:")
                lines.append(dump_config_text(value, _indent=_indent + 2).rstrip("\n"))
            else:
                lines.append(f"{pad}{key_text}: {{}}")
        elif isinstance(value, list):
            lines.append(f"{pad}{key_text}: {_render_list(value)}")
        else:
            lines.append(f"{pad}{key_text}: {_render_scalar(value)}")
    return "\n".join(lines) + ("\n" if lines else "")


# ---------------------------------------------------------------------------
# pydantic schema
# ---------------------------------------------------------------------------


class _Base(BaseModel):
    # 允许保留未来新增段/键（roles 等），避免旧版本读到新配置就整体失败。
    model_config = ConfigDict(extra="allow", populate_by_name=True)


class ModelConfig(_Base):
    provider: str = "xiaomi"
    model: str = "mimo-v2.6-flash"
    reasoning_effort: Literal["low", "medium", "high"] = "medium"


class AgentConfig(_Base):
    max_turns: int = Field(30, ge=1, le=1000)
    allow_writes: bool = True
    #: 模型上下文窗口（token）。``0`` = 未配置：压缩需要真实窗口，配置缺失时
    #: 不启用会话折叠（绝不拿供应商默认估算值冒充真实窗口）。
    context_window: int = Field(0, ge=0, le=2_000_000)


class MemoryConfig(_Base):
    enabled: bool = True
    user_profile_enabled: bool = True
    memory_char_limit: int = Field(8000, ge=0)
    user_char_limit: int = Field(4000, ge=0)


class DelegationConfig(_Base):
    max_concurrent_children: int = Field(6, ge=1, le=64)
    max_iterations: int = Field(30, ge=1, le=1000)
    default_readonly: bool = True
    worktree_isolation: bool = False


class TerminalConfig(_Base):
    shell: Literal["auto", "pwsh", "powershell", "cmd"] = "auto"
    timeout_s: int = Field(120, ge=1, le=3600)


class BrowserConfig(_Base):
    engine: Literal["auto", "chromium", "chrome", "msedge"] = DEFAULT_BROWSER_ENGINE
    headless: bool = True
    timeout_s: int = Field(30, ge=1, le=600)

    @field_validator("engine", mode="before")
    @classmethod
    def _normalize_engine(cls, value: Any) -> Any:
        """旧值 / 非法值都不阻断启动：``playwright`` → ``auto``，其它未知值 → ``auto`` 并 warn。"""

        if value is None:
            return DEFAULT_BROWSER_ENGINE
        text = str(value).strip().lower()
        if not text:
            return DEFAULT_BROWSER_ENGINE
        if text in BROWSER_ENGINES:
            return text
        alias = LEGACY_BROWSER_ENGINE_ALIASES.get(text)
        if alias is not None:
            _LOGGER.warning(
                "config → browser.engine=%r is the legacy framework name, using %r",
                value,
                alias,
            )
            return alias
        _LOGGER.warning(
            "config → browser.engine=%r is not one of %s, falling back to %r",
            value,
            "/".join(BROWSER_ENGINES),
            DEFAULT_BROWSER_ENGINE,
        )
        return DEFAULT_BROWSER_ENGINE


class SearchConfig(_Base):
    primary: str = "firecrawl"
    order: list[str] = Field(default_factory=lambda: list(SEARCH_SOURCES))

    @field_validator("primary")
    @classmethod
    def _check_primary(cls, value: str) -> str:
        if value not in SEARCH_SOURCES:
            raise ValueError(f"unknown source: {value}")
        return value

    @field_validator("order")
    @classmethod
    def _check_order(cls, value: list[str]) -> list[str]:
        for source in value:
            if source not in SEARCH_SOURCES:
                raise ValueError(f"unknown source: {source}")
        return value


class ExtractConfig(_Base):
    #: 正文预算：``web_extract`` 未显式传 ``char_limit`` 时的默认值。
    #: 这里只挡住 ``<=0`` 这种明显坏值；真正生效值由
    #: ``storage.runtime_settings.extract_char_limit`` 夹到 2000..500000 并 warning。
    #: （不在 pydantic 里夹：越界值不该让整份 config.yaml 校验失败、把所有别的
    #: 设置一起打回默认。）
    char_limit: int = Field(15000, ge=1)


class WebConfig(_Base):
    search: SearchConfig = Field(default_factory=SearchConfig)
    extract: ExtractConfig = Field(default_factory=ExtractConfig)
    #: 搜索执行后端。``openai-native`` 表示交给 Codex Responses 服务端搜索
    #: （``tools: [{"type": "web_search"}]``）；其它值/空串走本地降级链。
    #: 这里只存字符串、不做白名单校验：写错一个值不该让整份 config.yaml 打回默认。
    search_backend: str = ""


class ToolsConfig(_Base):
    computer_use: bool = False
    disabled: list[str] = Field(default_factory=list)


class CompressionConfig(_Base):
    max_context_ratio: float = Field(0.75, gt=0, le=1)
    keep_recent_turns: int = Field(12, ge=1, le=200)


class StreamingConfig(_Base):
    enabled: bool = True


class ApprovalsConfig(_Base):
    destructive_commands: Literal["allow", "ask", "deny"] = "ask"
    #: v15 交互式命令审批：开启后 ``tools`` 里的工具在**执行前**落库并挂起等待
    #: UI 的 allow/deny。默认关闭 = 无人值守环境（CI / headless / 纯 CLI）绝不因
    #: 审批卡住工具调用；连审批记录都不会写。
    enabled: bool = False
    #: 等待决定的超时（秒）；超时按**拒绝**处理并写 ``APPROVAL_TIMEOUT``。
    timeout_seconds: int = Field(300, ge=5, le=3600)
    #: 需要审批的工具名（默认只审能执行任意命令的两个入口）。
    tools: list[str] = Field(
        default_factory=lambda: ["run_command", "terminal"]
    )


class SessionsConfig(_Base):
    auto_title: bool = True


class GatewayConfig(_Base):
    host: str = "127.0.0.1"
    port: int = Field(8765, ge=1, le=65535)


class PluginsConfig(_Base):
    enabled: list[str] = Field(default_factory=list)


class UpdatesConfig(_Base):
    """更新通道配置。

    ``manifest_url`` 空串 = 未配置。这里**不做 URL 校验**：手改坏的地址不能让
    整份 ``config.yaml`` 校验失败（那会把所有设置一起打回默认），合法性在
    ``api/updates.py`` 的请求路径与 ``/system/config`` 的写入白名单里把关。
    """

    manifest_url: str = ""


#: HTTPS 绝对地址（主机必须是第一段，禁止空白；账号密码在下面单独拒绝）。
_HTTPS_URL_RE: Final = re.compile(r"^https://[^\s/?#]+(?:[/?#]\S*)?$")


def is_https_url(value: Any) -> bool:
    """是否是可联网请求的 HTTPS 绝对地址。

    拒绝：非字符串、首尾空白、``http://``、相对路径、内嵌账号密码
    （``https://user:pass@host`` 会把凭据写进配置/日志）。
    """

    if not isinstance(value, str):
        return False
    text = value.strip()
    if not text or text != value:
        return False
    if not _HTTPS_URL_RE.match(text):
        return False
    parts = urlsplit(text)
    return (
        parts.scheme == "https"
        and bool(parts.hostname)
        and parts.username is None
        and parts.password is None
    )


class AppConfig(_Base):
    config_version: int = Field(1, alias="_config_version", ge=1)
    model: ModelConfig = Field(default_factory=ModelConfig)
    agent: AgentConfig = Field(default_factory=AgentConfig)
    memory: MemoryConfig = Field(default_factory=MemoryConfig)
    delegation: DelegationConfig = Field(default_factory=DelegationConfig)
    terminal: TerminalConfig = Field(default_factory=TerminalConfig)
    browser: BrowserConfig = Field(default_factory=BrowserConfig)
    web: WebConfig = Field(default_factory=WebConfig)
    tools: ToolsConfig = Field(default_factory=ToolsConfig)
    compression: CompressionConfig = Field(default_factory=CompressionConfig)
    streaming: StreamingConfig = Field(default_factory=StreamingConfig)
    approvals: ApprovalsConfig = Field(default_factory=ApprovalsConfig)
    sessions: SessionsConfig = Field(default_factory=SessionsConfig)
    gateway: GatewayConfig = Field(default_factory=GatewayConfig)
    plugins: PluginsConfig = Field(default_factory=PluginsConfig)
    updates: UpdatesConfig = Field(default_factory=UpdatesConfig)


# ---------------------------------------------------------------------------
# 合并 / 校验 / 读
# ---------------------------------------------------------------------------


def streaming_enabled(config: Any = None) -> bool:
    """``streaming.enabled`` 的有效值（缺字段/读取失败默认 ``True``）。

    旧 ``config.yaml`` 没有 ``streaming`` 段时必须保持原有流式行为，因此这里
    只把**显式 False** 当作关闭，其余情况一律返回 True。
    """

    if config is None:
        return True
    try:
        value = getattr(getattr(config, "streaming", None), "enabled", None)
    except Exception:  # noqa: BLE001 - 损坏的配置对象不能拖垮对话
        return True
    return True if value is None else bool(value)


def destructive_command_policy(
    raw: Any, *, operator_available: bool = False
) -> tuple[str, bool, str]:
    """把 ``approvals.destructive_commands`` 映射到既有两处语义。

    返回 ``(approvals, block_destructive_commands, note)``：

    - ``allow``：Guardrails 放行、编排器不再拦危险命令；
    - ``deny``：Guardrails 拒绝、编排器拦截；
    - ``ask``：有人值守时照常询问；**无人值守**（chat / headless 路径没有审批
      回调）必须降为 ``deny``，并在事件 meta 里带上
      ``ask->deny(no_operator)``，绝不静默放行；
    - 未知/缺失值一律按 ``deny`` 处理（fail closed）。

    ``note`` 为空串表示未降级；降级时由调用方原样写进拦截事件。
    """

    mode = str(raw or "").strip().lower()
    if mode == "allow":
        return "allow", False, ""
    if mode == "ask" and operator_available:
        return "ask", True, ""
    if mode == "ask":
        return "deny", True, "ask->deny(no_operator)"
    return "deny", True, ""


def _as_paths(value: AppPaths | str | os.PathLike[str] | None) -> AppPaths:
    if isinstance(value, AppPaths):
        return value
    # 读取配置不应顺手创建目录；写入时再 mkdir。
    return AppPaths(value, create=False)


def config_path(paths: AppPaths | str | os.PathLike[str] | None = None) -> Path:
    resolved = _as_paths(paths)
    return resolved.resolve_inside(resolved.root / "config.yaml")


def deep_merge(base: Mapping[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    """递归合并；``override`` 里的 ``None`` 在 ``base`` 是映射时视为「不覆盖」。"""

    result: dict[str, Any] = copy.deepcopy(dict(base))
    for key, value in override.items():
        current = result.get(key)
        if isinstance(value, Mapping) and isinstance(current, Mapping):
            result[key] = deep_merge(current, value)
        elif value is None and isinstance(current, Mapping):
            continue
        else:
            result[key] = copy.deepcopy(value)
    return result


def _format_errors(exc: ValidationError) -> list[dict[str, str]]:
    formatted: list[dict[str, str]] = []
    for error in exc.errors():
        path = ".".join(str(part) for part in error.get("loc", ()))
        message = str(error.get("msg", "invalid value"))
        if message.startswith("Value error, "):
            message = message[len("Value error, ") :]
        formatted.append({"path": path, "message": message})
    return formatted


def validate_config(data: Mapping[str, Any]) -> AppConfig:
    """校验合并后的原始映射；失败抛 :class:`ConfigValidationError`。"""

    if not isinstance(data, Mapping):
        raise ConfigValidationError(
            [{"path": "", "message": f"配置根节点必须是映射，实际是 {type(data).__name__}"}]
        )
    try:
        return AppConfig.model_validate(dict(data))
    except ValidationError as exc:
        raise ConfigValidationError(_format_errors(exc)) from exc


def load_raw_config(paths: AppPaths | str | os.PathLike[str] | None = None) -> dict[str, Any]:
    """只做「默认值 + config.yaml」两层合并，返回原始 dict（环境变量另加）。"""

    data = copy.deepcopy(DEFAULT_CONFIG)
    target = config_path(paths)
    if not target.is_file():
        return data
    try:
        text = target.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ConfigError(f"读取 {target} 失败：{exc}") from exc
    parsed = parse_config_text(text, source=str(target))
    return deep_merge(data, parsed)


_TRUE_VALUES: Final = frozenset({"1", "true", "yes", "on"})
_FALSE_VALUES: Final = frozenset({"0", "false", "no", "off"})


def _coerce_env(raw: str, current: Any) -> Any:
    """按默认值的类型把环境变量字符串转成对应类型；转不动就原样交给 pydantic 报错。"""

    text = raw.strip()
    if isinstance(current, bool):
        lowered = text.lower()
        if lowered in _TRUE_VALUES:
            return True
        if lowered in _FALSE_VALUES:
            return False
        return text
    if isinstance(current, int) and not isinstance(current, bool):
        try:
            return int(text)
        except ValueError:
            return text
    if isinstance(current, float):
        try:
            return float(text)
        except ValueError:
            return text
    if isinstance(current, list):
        if text.startswith("["):
            try:
                loaded = json.loads(text)
            except json.JSONDecodeError:
                return text
            return loaded if isinstance(loaded, list) else text
        return [item.strip() for item in text.split(",") if item.strip()]
    return raw


def _env_segments(name: str) -> list[str] | None:
    if not name.startswith(ENV_PREFIX):
        return None
    tail = name[len(ENV_PREFIX) :]
    if not tail:
        return None
    segments = tail.split("__")
    if any(not segment or not re.match(r"^[A-Za-z0-9_-]+$", segment) for segment in segments):
        return None
    return [segment.lower() for segment in segments]


def apply_env_overrides(
    data: Mapping[str, Any],
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """应用 ``KOVEN__A__B`` 环境变量覆盖，返回新的 dict（不改入参）。"""

    source = os.environ if env is None else env
    result = copy.deepcopy(dict(data))
    for name in sorted(source):
        segments = _env_segments(name)
        if segments is None:
            continue
        path = ".".join(segments)
        current = get_path(result, path, default=None)
        set_path(result, path, _coerce_env(source[name], current))
    return result


def load_config(
    paths: AppPaths | str | os.PathLike[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
) -> AppConfig:
    """三层合并 + 校验，返回 :class:`AppConfig`。"""

    return validate_config(apply_env_overrides(load_raw_config(paths), env))


# ---------------------------------------------------------------------------
# 点路径
# ---------------------------------------------------------------------------

_SEGMENT_RE: Final = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_-]*$")
_MISSING: Final = object()


def _split_path(path: str) -> list[str]:
    text = str(path or "").strip()
    if not text:
        raise ConfigPathError("点路径不能为空（示例：web.search.primary）")
    segments = text.split(".")
    for segment in segments:
        if not _SEGMENT_RE.match(segment):
            raise ConfigPathError(f"非法点路径：{path!r}（每段只允许字母/数字/下划线/短横线）")
    return segments


def get_path(data: Mapping[str, Any], path: str, default: Any = _MISSING) -> Any:
    """按点路径取值；缺省且给了 default 时返回 default，否则抛 :class:`ConfigPathError`。"""

    current: Any = data
    for segment in _split_path(path):
        if not isinstance(current, Mapping) or segment not in current:
            if default is not _MISSING:
                return default
            raise ConfigPathError(f"配置项不存在：{path}")
        current = current[segment]
    return current


def set_path(data: dict[str, Any], path: str, value: Any) -> dict[str, Any]:
    """按点路径写值，缺失的中间映射自动创建；原地修改并返回 ``data``。"""

    if not isinstance(data, dict):
        raise ConfigPathError(f"根节点必须是 dict，收到 {type(data).__name__}")
    segments = _split_path(path)
    current: dict[str, Any] = data
    for segment in segments[:-1]:
        child = current.get(segment)
        if child is None:
            child = {}
            current[segment] = child
        elif not isinstance(child, dict):
            raise ConfigPathError(f"配置项 {segment} 不是映射，无法继续下钻：{path}")
        current = child
    current[segments[-1]] = value
    return data


# ---------------------------------------------------------------------------
# 原子写
# ---------------------------------------------------------------------------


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


def write_config(
    paths: AppPaths | str | os.PathLike[str] | None,
    data: AppConfig | Mapping[str, Any],
) -> Path:
    """校验后原子写回 ``config.yaml``；旧文件先备份为 ``config.yaml.bak``。

    注释不保留（规格允许的降级：重写全文件 + 备份）。
    """

    if isinstance(data, AppConfig):
        payload = data.model_dump(by_alias=True)
    else:
        payload = validate_config(data).model_dump(by_alias=True)

    target = config_path(paths)
    if target.is_file():
        backup = target.with_name(target.name + ".bak")
        try:
            shutil.copyfile(target, backup)
        except OSError as exc:
            raise ConfigError(f"备份 {target.name} 失败：{exc}") from exc

    _atomic_write_text(target, dump_config_text(payload))
    return target


# ---------------------------------------------------------------------------
# 单键事务写（供 ``/api/v1/system/config`` 使用）
# ---------------------------------------------------------------------------


def read_file_config(paths: AppPaths | str | os.PathLike[str] | None = None) -> dict[str, Any]:
    """只读 ``config.yaml`` 文件本身，**不与** :data:`DEFAULT_CONFIG` 合并。

    与 :func:`load_raw_config` 的区别：这里只回答「文件里到底写了什么」。
    文件不存在或内容为空返回 ``{}``，调用方才能如实回报缺失（``None``），
    而不是把默认值冒充成用户配置。读取/解析失败抛 :class:`ConfigError`。
    """

    target = config_path(paths)
    try:
        text = target.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeDecodeError) as exc:
        raise ConfigError(f"读取 {target} 失败：{exc}") from exc
    return parse_config_text(text, source=str(target))


def _restore_after_failure(target: Path, backup: Path | None) -> None:
    """回读校验/写盘失败时恢复旧文件；原本不存在则删掉半成品。

    回滚是尽力而为：失败时保留现场（``.bak`` 仍在），真正的异常由调用方抛出。
    """

    if backup is not None and backup.is_file():
        try:
            _atomic_write_text(target, backup.read_text(encoding="utf-8"))
        except OSError:
            pass
        return
    try:
        target.unlink(missing_ok=True)
    except OSError:
        pass


def save_config_value(
    paths: AppPaths | str | os.PathLike[str] | None,
    path: str,
    value: Any,
) -> tuple[Path, Path | None]:
    """事务式写入单个点路径：读文件 → :func:`set_path` → 备份 → 原子替换 → 回读校验。

    约束（``/system/config`` 的实现依据）：

    1. 只读取文件本身（不含默认值），用 :func:`set_path` 就地改一个键，避免把
       默认值整体物化进 ``config.yaml``；
    2. 旧文件存在时先复制为 ``config.yaml.bak``——:func:`dump_config_text` 会重排
       全文件、**不保留注释**，写前备份是唯一兜底；
    3. :func:`_atomic_write_text` 用同目录 ``mkstemp`` + ``os.replace``，失败时
       旧文件保持完整，临时文件被清理；
    4. 写完回读同一路径，值不一致/无法解析时按备份回滚并抛 :class:`ConfigError`。

    返回 ``(config.yaml 路径, 备份路径或 None)``。
    """

    target = config_path(paths)
    had_original = target.is_file()
    data: dict[str, Any] = read_file_config(paths) if had_original else {}
    set_path(data, path, value)
    text = dump_config_text(data)

    backup: Path | None = None
    if had_original:
        backup = target.with_name(target.name + ".bak")
        try:
            shutil.copyfile(target, backup)
        except OSError as exc:
            raise ConfigError(f"备份 {target.name} 失败：{exc}") from exc

    try:
        _atomic_write_text(target, text)
        written = read_file_config(paths)
        if get_path(written, path, default=_MISSING) != value:
            raise ConfigError(f"回读校验失败：{path} 的值与写入不一致")
    except (ConfigError, OSError):
        _restore_after_failure(target, backup)
        raise
    return target, backup
