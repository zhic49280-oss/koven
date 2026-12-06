"""桌面端配置读写适配层（``GET/PUT /api/v1/system/config``）。

目标：让界面看到并修改 ``<home>/config.yaml`` 里**真实存在**的值，而不是
代码内默认值；改完立刻落盘、回读校验，失败不留半截文件。

HTTP 语义：

- ``GET  /system/config``  返回 ``config_file``、``exists`` 与白名单键的**文件实际值**
  （缺失一律 ``None``，不拿默认值冒充）；
- ``PUT  /system/config``  body ``{key, value}``，只接受白名单键；
  先按 :class:`AppConfig` 对应字段类型校验（int/float/bool/str/enum），非法 **422**
  并带字段名；写入走 ``set_path`` + ``dump_config_text`` + 同目录
  ``mkstemp``/``os.replace`` 原子替换，写后回读校验，失败回滚；
- 任何名字含 ``key/token/secret/password`` 的键一律 **403**，提示改用 ``.env``。

已知局限（响应里也会带 ``limits`` 告知前端）：

- 写盘会按结构重排整个 ``config.yaml`` 并**丢失注释**；写前自动备份
  ``config.yaml.bak``（:func:`save_config_value` 的契约）；
- 只反映文件内容，不含 ``KOVEN__*`` 环境变量覆盖。

分层（ARCHITECTURE §2.1）：本层只做 HTTP 映射；读写、点路径、原子替换全部
下沉到 :mod:`koven.storage.app_config`，不出现 SQL / subprocess / 直接文件读写。
"""

from __future__ import annotations

import math
import re
import threading
from dataclasses import dataclass
from typing import Any, Final, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from koven.storage.app_config import (
    SEARCH_SOURCES,
    ConfigError,
    ConfigValidationError,
    config_path,
    get_path,
    is_https_url,
    read_file_config,
    save_config_value,
    validate_config,
)
from koven.storage.paths import AppPaths

__all__ = ["router", "WHITELIST", "is_secret_key"]

router = APIRouter(prefix="/api/v1/system", tags=["system"])

#: 允许界面写入的配置键（白名单）。键必须与 :class:`AppConfig` 的点路径一一对应；
#: 增删键时同步补测试，不要从请求里透传任意路径。
#: ``float`` 与 ``int`` 严格分开：bool 不算数字，字符串数字也不做隐式转换。
Kind = Literal["int", "float", "bool", "str", "enum", "list", "url"]


@dataclass(frozen=True)
class FieldSpec:
    """单个白名单键的本地类型约束；pydantic 仍会做最终权威校验。

    ``minimum``/``maximum`` 允许小数（``float`` 键），``int`` 键传整数即可。
    ``allow_empty`` 只给「留空 = 关闭」的键用（如 ``updates.manifest_url``）。
    """

    kind: Kind
    enum: tuple[str, ...] = ()
    minimum: float | None = None
    maximum: float | None = None
    allow_empty: bool = False


WHITELIST: Final[dict[str, FieldSpec]] = {
    "model.provider": FieldSpec("str"),
    "model.model": FieldSpec("str"),
    "model.reasoning_effort": FieldSpec("enum", ("low", "medium", "high")),
    "agent.max_turns": FieldSpec("int", minimum=1, maximum=1000),
    "agent.allow_writes": FieldSpec("bool"),
    "web.search.primary": FieldSpec("enum", tuple(SEARCH_SOURCES)),
    "gateway.host": FieldSpec("str"),
    "gateway.port": FieldSpec("int", minimum=1, maximum=65535),
    # --- 审批 / 压缩 / 流式（与 AppConfig 同名点路径一一对应） ---
    "approvals.destructive_commands": FieldSpec("enum", ("allow", "ask", "deny")),
    "compression.max_context_ratio": FieldSpec("float", minimum=0.1, maximum=0.95),
    "compression.keep_recent_turns": FieldSpec("int", minimum=1, maximum=100),
    "streaming.enabled": FieldSpec("bool"),
    "sessions.auto_title": FieldSpec("bool"),
    # --- 记忆 ---
    "memory.enabled": FieldSpec("bool"),
    "memory.user_profile_enabled": FieldSpec("bool"),
    "memory.memory_char_limit": FieldSpec("int", minimum=1000, maximum=100000),
    "memory.user_char_limit": FieldSpec("int", minimum=500, maximum=20000),
    # --- 子任务委派 ---
    "delegation.max_concurrent_children": FieldSpec("int", minimum=1, maximum=30),
    "delegation.max_iterations": FieldSpec("int", minimum=1, maximum=200),
    "delegation.default_readonly": FieldSpec("bool"),
    "delegation.worktree_isolation": FieldSpec("bool"),
    # --- 终端 / 浏览器 / 工具 ---
    "terminal.shell": FieldSpec("enum", ("auto", "pwsh", "powershell", "cmd")),
    "terminal.timeout_s": FieldSpec("int", minimum=5, maximum=3600),
    "browser.headless": FieldSpec("bool"),
    "browser.timeout_s": FieldSpec("int", minimum=5, maximum=600),
    "tools.computer_use": FieldSpec("bool"),
    # --- 浏览器引擎 / 提取预算 / 列表型开关 ---
    # ``browser.engine`` 的取值与 ``integrations/browser_engine.py`` 一致；
    # 旧值 ``playwright`` 由 AppConfig 归为 ``auto``，这里只放合法值。
    "browser.engine": FieldSpec("enum", ("auto", "chromium", "chrome", "msedge")),
    "web.extract.char_limit": FieldSpec("int", minimum=2000, maximum=500000),
    "tools.disabled": FieldSpec("list"),
    "plugins.enabled": FieldSpec("list"),
    # --- 更新通道 ---
    # 唯一消费点是 ``api/updates.py`` 发清单请求；空串 = 未配置（界面显示「未设置」）。
    "updates.manifest_url": FieldSpec("url", allow_empty=True),
}

#: 密钥类键的识别词（大小写/分隔符不敏感：``api_key``、``api-key``、``apiKey`` 都命中）。
_SECRET_MARKERS: Final[tuple[str, ...]] = ("key", "token", "secret", "password")
_SECRET_MESSAGE: Final = "密钥不在这里保存，请到提供方或工具页面填写。"
_NON_WHITELIST_MESSAGE: Final = "该配置键不在可写白名单内；请从 writable_keys 中选择。"

#: 局限说明，随 GET/PUT 响应返回，前端可直接展示给用户。
LIMITS: Final[tuple[str, ...]] = (
    "保存后会按当前设置重写配置文件，原文件已自动备份。",
    "这里显示配置文件里的值；没写过的项显示「未设置」。",
    "密钥不在这里保存，请到提供方或工具页面填写。",
)

#: 同一进程内串行化「读-改-写」，避免并发 PUT 互相覆盖（Sidecar 是单实例）。
_WRITE_LOCK: Final = threading.Lock()


class SystemConfigOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    config_file: str
    exists: bool
    values: dict[str, Any]
    writable_keys: list[str]
    limits: list[str]


class ConfigValueIn(BaseModel):
    """``PUT`` 请求体：``value`` 故意声明为 ``Any``，由本层按白名单字段再校验。"""

    model_config = ConfigDict(extra="forbid")

    key: str = Field(min_length=1, max_length=128)
    value: Any = None


class ConfigValueOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: bool
    key: str
    value: Any
    config_file: str
    backup: str | None
    limits: list[str]


def _paths() -> AppPaths:
    """只解析路径，不在读请求里顺手创建目录（写入时由存储层 mkdir）。"""

    return AppPaths(create=False)


def is_secret_key(key: str) -> bool:
    """键名是否像密钥（按字母数字归一后做子串匹配，覆盖 snake/kebab/camel）。"""

    normalized = re.sub(r"[^a-z0-9]", "", key.lower())
    return any(marker in normalized for marker in _SECRET_MARKERS)


def _brief(value: Any, limit: int = 80) -> str:
    """错误信息里的值摘要：截断且只用于非密钥白名单键，避免日志塞长串。"""

    text = repr(value)
    return text if len(text) <= limit else text[:limit] + "…"


def _number_text(value: float) -> str:
    """范围文案用紧凑数字：``1`` 不写成 ``1.0``，``0.1`` 保持一位小数。"""

    return str(value) if isinstance(value, int) else f"{value:g}"


def _validate_value(key: str, spec: FieldSpec, value: Any) -> list[dict[str, str]]:
    """按字段类型做严格校验；全部通过后再交给 AppConfig 校验权威约束。

    返回空列表表示合法；否则每项形如 ``{"field": 点路径, "message": 原因}``。
    """

    errors: list[dict[str, str]] = []
    if spec.kind == "bool":
        # 不使用 isinstance：bool 是 int 子类，且 "true"/1 一律拒绝，避免隐式转换。
        if type(value) is not bool:
            errors.append({"field": key, "message": "必须是布尔值 true/false"})
    elif spec.kind == "int":
        if type(value) is not int:
            errors.append({"field": key, "message": "必须是整数（不要加引号）"})
        elif spec.minimum is not None and value < spec.minimum:
            errors.append({"field": key, "message": f"不能小于 {_number_text(spec.minimum)}"})
        elif spec.maximum is not None and value > spec.maximum:
            errors.append({"field": key, "message": f"不能大于 {_number_text(spec.maximum)}"})
    elif spec.kind == "list":
        # 列表型：必须是字符串数组；空串/纯空白一律拒绝（避免 "a,,b" 这种静默脏值）。
        if not isinstance(value, list):
            errors.append({"field": key, "message": "必须是字符串数组"})
        elif len(value) > 200:
            errors.append({"field": key, "message": "最多 200 项"})
        else:
            for index, item in enumerate(value):
                if not isinstance(item, str):
                    errors.append({"field": key, "message": f"第 {index + 1} 项必须是字符串"})
                    break
                if not item.strip():
                    errors.append({"field": key, "message": f"第 {index + 1} 项是空字符串"})
                    break
                if len(item) > 100:
                    errors.append({"field": key, "message": f"第 {index + 1} 项超过 100 字"})
                    break

    elif spec.kind == "float":
        # bool 是 int 子类，必须显式排除；整数值（如 1）视为合法数字，
        # 但字符串 "0.5" 一律拒绝，避免隐式转换掩盖前端传参错误。
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            errors.append({"field": key, "message": "必须是数字（可带小数，不要加引号）"})
        else:
            number = float(value)
            if not math.isfinite(number):
                errors.append({"field": key, "message": "必须是有限数字（不能是 NaN/Infinity）"})
            elif spec.minimum is not None and number < spec.minimum:
                errors.append(
                    {"field": key, "message": f"不能小于 {_number_text(spec.minimum)}"}
                )
            elif spec.maximum is not None and number > spec.maximum:
                errors.append(
                    {"field": key, "message": f"不能大于 {_number_text(spec.maximum)}"}
                )
    elif spec.kind == "str":
        if not isinstance(value, str):
            errors.append({"field": key, "message": "必须是字符串"})
        elif not value.strip():
            errors.append({"field": key, "message": "不能为空字符串"})
        elif "\n" in value or "\r" in value:
            errors.append({"field": key, "message": "不能包含换行符"})
    elif spec.kind == "url":
        # 空串 = 关闭该功能（只有 allow_empty 的键允许），其余必须是可请求的 HTTPS 地址。
        if not isinstance(value, str):
            errors.append({"field": key, "message": "必须是 https:// 开头的地址（字符串）"})
        elif not value.strip():
            if not spec.allow_empty:
                errors.append({"field": key, "message": "不能为空字符串"})
        elif not is_https_url(value):
            errors.append(
                {
                    "field": key,
                    "message": "必须是不含账号密码的 https:// 绝对地址（或留空表示未配置）",
                }
            )
    elif spec.kind == "enum":
        if not isinstance(value, str) or value not in spec.enum:
            errors.append(
                {"field": key, "message": f"只能是 {' / '.join(spec.enum)}（收到 {_brief(value)}）"}
            )

    if errors:
        return errors

    # 再按 AppConfig 组装最小嵌套映射，让 pydantic 校验范围/枚举/未来新增约束；
    # 错误路径本身就是完整字段名（如 model.reasoning_effort），直接透传。
    nested: Any = value
    for segment in reversed(key.split(".")):
        nested = {segment: nested}
    try:
        validate_config(nested)
    except ConfigValidationError as exc:
        return [
            {"field": item["path"] or key, "message": item["message"]} for item in exc.errors
        ]
    return []


def _http(status_code: int, code: str, message: str, **extra: Any) -> HTTPException:
    detail: dict[str, Any] = {"code": code, "message": message}
    detail.update(extra)
    return HTTPException(status_code=status_code, detail=detail)


@router.get("/config", response_model=SystemConfigOut)
def get_system_config() -> SystemConfigOut:
    """返回配置文件名、是否存在，以及白名单键在 ``config.yaml`` 里的实际值。"""

    paths = _paths()
    target = config_path(paths)
    try:
        raw = read_file_config(paths)
    except ConfigError as exc:
        raise _http(
            500,
            "CONFIG_READ_FAILED",
            f"读取配置失败：{exc}",
            config_file=str(target),
        ) from exc

    values = {key: get_path(raw, key, default=None) for key in WHITELIST}
    return SystemConfigOut(
        config_file=str(target),
        exists=target.is_file(),
        values=values,
        writable_keys=sorted(WHITELIST),
        limits=list(LIMITS),
    )


@router.put("/config", response_model=ConfigValueOut)
def set_system_config(payload: ConfigValueIn) -> ConfigValueOut:
    """校验并原子写入单个白名单配置键；返回写入后的值、备份路径与局限说明。"""

    key = payload.key.strip()
    # 先拒绝密钥类键：即使不在白名单也回 403，避免把「写入被拒」误读成可重试。
    if is_secret_key(key):
        raise _http(403, "SECRET_KEY_FORBIDDEN", _SECRET_MESSAGE, key=key)

    spec = WHITELIST.get(key)
    if spec is None:
        raise _http(
            400,
            "KEY_NOT_WRITABLE",
            _NON_WHITELIST_MESSAGE,
            key=key,
            writable_keys=sorted(WHITELIST),
        )

    errors = _validate_value(key, spec, payload.value)
    if errors:
        first = errors[0]
        raise _http(
            422,
            "INVALID_CONFIG_VALUE",
            f"配置项 {first['field']} 非法：{first['message']}",
            key=key,
            field=first["field"],
            errors=errors,
        )

    paths = _paths()
    target = config_path(paths)
    try:
        with _WRITE_LOCK:
            _, backup = save_config_value(paths, key, payload.value)
    except (ConfigError, OSError) as exc:
        raise _http(
            500,
            "CONFIG_WRITE_FAILED",
            f"写入配置失败：{exc}",
            key=key,
            config_file=str(target),
        ) from exc

    return ConfigValueOut(
        ok=True,
        key=key,
        value=payload.value,
        config_file=str(target),
        backup=str(backup) if backup is not None else None,
        limits=list(LIMITS),
    )
