"""跨会话长期记忆工具：``memory``。

模型的「记事本」只有两个固定落点（**不存在任何由调用方拼路径的入口**）::

    <home>/memories/MEMORY.md   # target=memory：事实、决策、未决问题
    <home>/memories/USER.md     # target=user：用户画像与偏好

行为契约：

* ``add``：追加一行 ``- [YYYY-MM-DD] 内容``；同内容条目已存在时**不重写文件**
  （项目约定「重复不重记」），返回 ``duplicate=true``。
* ``replace``：只替换**第一处**完全匹配的行（先按整行、再按去掉日期前缀后的
  内容匹配），其余行原样保留。
* ``remove``：只删除**第一处**完全匹配的行。
* ``list``：返回当前条目（带序号），不改文件。
* 写入前统一脱敏：``sk-`` 密钥、``Bearer`` 令牌、长 token 与密码赋值一律替换成
  ``[已隐去]``，避免把密钥记进长期记忆。
* 超过 ``memory.memory_char_limit`` / ``memory.user_char_limit`` 时**拒绝写入**并
  给出当前字符数与上限，绝不静默截断。
* 落盘走同目录 ``tempfile`` + ``os.replace``，失败清理临时文件，不留半文件。

``activity_kind`` 只在 ``tools/base.py`` 的 :data:`TOOL_ACTIVITY` 登记一次
（``memory -> thinking``）；本模块导入期绝不改写该表。
"""

from __future__ import annotations

import os
import re
import tempfile
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any, Final

from dev_swarm.runtime.interfaces import ToolExecutionResult
from dev_swarm.storage.app_config import DEFAULT_CONFIG, load_config
from dev_swarm.storage.paths import default_home
from dev_swarm.tools.base import TOOL_ACTIVITY, ToolContext, ToolError, ToolSpec

__all__ = ["ACTIONS", "SPECS", "execute"]

#: 允许的动作。
ACTIONS: Final[tuple[str, ...]] = ("add", "replace", "remove", "list")
#: ``target`` -> 固定文件名（唯一允许落盘的两个文件）。
_TARGET_FILES: Final[Mapping[str, str]] = {"memory": "MEMORY.md", "user": "USER.md"}
#: ``target`` -> 配置里的字符上限键。
_LIMIT_KEYS: Final[Mapping[str, str]] = {
    "memory": "memory_char_limit",
    "user": "user_char_limit",
}
_DEFAULT_LIMITS: Final[Mapping[str, int]] = {"memory": 8000, "user": 4000}
#: 记忆条目形如 ``- [2026-12-04] 内容``。
_ENTRY_RE: Final = re.compile(r"^-\s*\[(\d{4}-\d{2}-\d{2})\]\s*(.*)$")


# ---------------------------------------------------------------------------
# 脱敏
# ---------------------------------------------------------------------------

#: 顺序有意义：先处理「键=值」，再处理带前缀的令牌，最后才是无前缀长 token。
_PASSWORD_ASSIGN_RE: Final = re.compile(
    r"(?i)(?<![A-Za-z0-9_])(password|passwd|pwd|pass|secret|token|api[_-]?key|"
    r"apikey|access[_-]?key|client[_-]?secret|密码|口令|密钥|令牌)\s*[:=：]\s*"
    r"([^\s,;，；]+)"
)
_BEARER_RE: Final = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{8,}")
_SK_RE: Final = re.compile(r"\bsk-[A-Za-z0-9_-]{8,}")
_GITHUB_RE: Final = re.compile(r"\b(?:gh[pousr]|github_pat)_[A-Za-z0-9_]{20,}")
_AWS_RE: Final = re.compile(r"\bAKIA[0-9A-Z]{16}\b")
_JWT_RE: Final = re.compile(
    r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"
)
_LONG_TOKEN_RE: Final = re.compile(r"(?<![A-Za-z0-9])[A-Za-z0-9_\-+/=]{32,}(?![A-Za-z0-9])")

_MASK: Final = "[已隐去]"


def _mask_long_token(match: re.Match[str]) -> str:
    """只掩掉「又长又像令牌」的串，别误伤长文件名/蛇形标识符。"""

    token = match.group(0)
    has_digit = any(char.isdigit() for char in token)
    has_alpha = any(char.isalpha() for char in token)
    if not (has_digit and has_alpha):
        return token
    # 纯小写 + 下划线的长名字更像代码标识符（如长测试文件名），不掩。
    if "_" in token and token.islower():
        return token
    return _MASK


def redact_secrets(text: str) -> str:
    """把常见密钥形态替换成 ``[已隐去]``；幂等，可安全重复调用。"""

    text = _PASSWORD_ASSIGN_RE.sub(lambda m: f"{m.group(1)}={_MASK}", text)
    text = _BEARER_RE.sub(f"Bearer {_MASK}", text)
    text = _SK_RE.sub(_MASK, text)
    text = _GITHUB_RE.sub(_MASK, text)
    text = _AWS_RE.sub(_MASK, text)
    text = _JWT_RE.sub(_MASK, text)
    text = _LONG_TOKEN_RE.sub(_mask_long_token, text)
    return text


# ---------------------------------------------------------------------------
# 工具声明
# ---------------------------------------------------------------------------

SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="memory",
        description=(
            "跨会话长期记忆。target=memory 写 MEMORY.md（事实/决策），target=user 写 "
            "USER.md（用户画像）。add 追加一行带日期（重复内容不重记）；replace/remove "
            "按 old 只处理第一处匹配行；list 查看当前条目。写入前自动隐去密钥。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": list(ACTIONS),
                    "description": "add=追加；replace=替换第一处匹配；remove=删除第一处匹配；list=查看",
                },
                "target": {
                    "type": "string",
                    "enum": sorted(_TARGET_FILES),
                    "description": "memory=长期事实；user=用户画像（默认 memory）",
                },
                "content": {
                    "type": "string",
                    "description": "add/replace 必填：要记住的一行内容（不含换行）",
                },
                "old": {
                    "type": "string",
                    "description": "replace/remove 必填：要匹配的旧条目（整行或去掉日期后的内容）",
                },
            },
            "required": ["action"],
            "additionalProperties": False,
        },
        write=True,
    ),
)


# ---------------------------------------------------------------------------
# 解析
# ---------------------------------------------------------------------------


def _require_str(args: Mapping[str, Any], key: str) -> str:
    value = args.get(key)
    if not isinstance(value, str):
        raise ToolError("INVALID_ARGUMENT", f"参数 {key!r} 必须是字符串")
    return value


def _normalise_action(args: Mapping[str, Any]) -> str:
    action = _require_str(args, "action").strip().lower()
    if action not in ACTIONS:
        raise ToolError(
            "INVALID_ARGUMENT",
            f"未知 action：{action!r}（允许：{', '.join(ACTIONS)}）",
        )
    return action


def _normalise_target(args: Mapping[str, Any]) -> str:
    raw = args.get("target")
    if raw is None:
        return "memory"
    if not isinstance(raw, str):
        raise ToolError("INVALID_ARGUMENT", "参数 'target' 必须是字符串")
    target = raw.strip().lower()
    if target not in _TARGET_FILES:
        # 这里只认两个枚举值，任何路径/文件名都不接受。
        raise ToolError(
            "INVALID_ARGUMENT",
            f"未知 target：{raw!r}（只允许 memory / user）",
        )
    return target


def _one_line(value: str, *, label: str) -> str:
    """条目必须一行；多行输入直接拒绝，避免一条记忆写成半截。"""

    text = value.strip()
    if not text:
        raise ToolError("INVALID_ARGUMENT", f"{label} 不能为空")
    if "\n" in text or "\r" in text:
        raise ToolError(
            "INVALID_ARGUMENT",
            f"{label} 必须是单行；请拆成多次 add，或把换行改成空格。",
        )
    return text


# ---------------------------------------------------------------------------
# 家目录 / 文件 / 配置
# ---------------------------------------------------------------------------


def _home(ctx: ToolContext) -> Path:
    """解析家目录：显式注入优先，其次 ``DEV_SWARM_HOME`` / 平台默认根。"""

    extras = ctx.extras or {}
    for key in ("home", "app_home", "memory_home"):
        value = extras.get(key)
        if isinstance(value, (str, os.PathLike)) and str(value).strip():
            return Path(value).expanduser().resolve(strict=False)
    for key in ("paths", "app_paths"):
        holder = extras.get(key)
        root = getattr(holder, "root", None)
        if root:
            return Path(root).expanduser().resolve(strict=False)
    return default_home().expanduser().resolve(strict=False)


def _memories_dir(home: Path) -> Path:
    return (home / "memories").resolve(strict=False)


def _target_path(ctx: ToolContext, target: str) -> Path:
    """返回固定的 ``<home>/memories/<FILE>``，并拒绝任何符号链接逃逸。"""

    memories = _memories_dir(_home(ctx))
    path = memories / _TARGET_FILES[target]
    resolved = path.resolve(strict=False)
    try:
        resolved.relative_to(memories)
    except ValueError as exc:  # pragma: no cover - 需要人为布置符号链接
        raise ToolError(
            "PATH_ESCAPE",
            f"记忆文件解析后越出 memories 目录：{resolved}",
            "memories 下的 MEMORY.md / USER.md 不能是指向外部的符号链接。",
        ) from exc
    return path


def _relative_label(target: str) -> str:
    return f"memories/{_TARGET_FILES[target]}"


def _read_text(path: Path) -> str:
    if not path.exists():
        return ""
    if path.is_dir():
        raise ToolError("IS_DIRECTORY", f"记忆路径是目录而非文件：{path.name}")
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise ToolError("READ_FAILED", f"读取记忆文件失败：{exc}") from exc
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ToolError(
            "BINARY_FILE",
            f"记忆文件不是 UTF-8 文本（偏移 {exc.start}）：{exc.reason}",
        ) from exc


def _atomic_write(path: Path, text: str) -> None:
    """同目录临时文件 + ``os.replace``；失败清理临时文件。"""

    data = text.encode("utf-8")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{path.name}.", suffix=".tmpwrite", dir=str(path.parent)
        )
    except OSError as exc:
        raise ToolError("WRITE_FAILED", f"无法创建临时文件：{exc}") from exc
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except OSError as exc:
        raise ToolError("WRITE_FAILED", f"写入记忆文件失败：{exc}") from exc
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:  # pragma: no cover - best effort
                pass


def _memory_config(ctx: ToolContext) -> Any:
    """取 ``memory`` 配置段：注入优先，其次 ``<home>/config.yaml``，最后代码默认值。"""

    extras = ctx.extras or {}
    for key in ("memory_config", "memory"):
        value = extras.get(key)
        if value is not None:
            return value
    for key in ("app_config", "config"):
        holder = extras.get(key)
        value = getattr(holder, "memory", None)
        if value is not None:
            return value
        if isinstance(holder, Mapping):
            value = holder.get("memory")
            if value is not None:
                return value
    try:
        return load_config(_home(ctx)).memory
    except Exception:  # noqa: BLE001 - 配置损坏不能把记忆工具整个打挂
        return DEFAULT_CONFIG["memory"]


def _limit_for(ctx: ToolContext, target: str) -> int:
    config = _memory_config(ctx)
    key = _LIMIT_KEYS[target]
    raw = config.get(key) if isinstance(config, Mapping) else getattr(config, key, None)
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = int(_DEFAULT_LIMITS[target])
    return max(0, value)


def _enforce_limit(
    target: str, text: str, limit: int, *, previous_chars: int | None = None
) -> None:
    if len(text) <= limit:
        return
    # 文件本就超限时，替换/删除只要不增大就允许，否则用户永远删不掉条目。
    if previous_chars is not None and len(text) <= previous_chars:
        return
    label = _relative_label(target)
    key = _LIMIT_KEYS[target]
    raise ToolError(
        "MEMORY_LIMIT_EXCEEDED",
        f"{label} 写入后将达 {len(text)} 字符，超过上限 {limit} 字符；本次未写入。",
        f"先 remove 过期条目，或调大 config.yaml 的 memory.{key} 后重试。",
    )


# ---------------------------------------------------------------------------
# 文本行操作
# ---------------------------------------------------------------------------


def _newline_of(text: str) -> str:
    return "\r\n" if "\r\n" in text else "\n"


def _split_lines(text: str) -> list[str]:
    if not text:
        return []
    return text.replace("\r\n", "\n").replace("\r", "\n").split("\n")


def _join_lines(lines: Sequence[str], newline: str) -> str:
    trimmed = list(lines)
    while trimmed and trimmed[-1] == "":
        trimmed.pop()
    if not trimmed:
        return ""
    return newline.join(trimmed) + newline


def _line_content(line: str) -> str | None:
    """返回条目内容（去掉 ``- [日期] `` 前缀）；非条目行返回 ``None``。"""

    stripped = line.strip()
    match = _ENTRY_RE.match(stripped)
    if match:
        return match.group(2).strip()
    if stripped.startswith("- "):
        return stripped[2:].strip()
    return None


def _find_first(lines: Sequence[str], wanted: str) -> int:
    """在**条目行**里先整行精确匹配，再按「去掉日期后的内容」匹配；只返回第一处。

    标题、说明等非 ``- `` 开头的行不参与匹配，避免 ``remove`` 误删文件结构。
    """

    needle = wanted.strip()
    for index, line in enumerate(lines):
        if _line_content(line) is None:
            continue
        if line.strip() == needle:
            return index
    for index, line in enumerate(lines):
        if _line_content(line) == needle:
            return index
    return -1


def _entry_line(day: str, content: str) -> str:
    return f"- [{day}] {content}"


def _entries(lines: Sequence[str]) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    for index, line in enumerate(lines):
        if _line_content(line) is not None:
            found.append((index, line.strip()))
    return found


# ---------------------------------------------------------------------------
# 动作
# ---------------------------------------------------------------------------


def _result(
    content: str,
    *,
    ok: bool = True,
    error_code: str = "",
    meta: Mapping[str, Any] | None = None,
) -> ToolExecutionResult:
    return ToolExecutionResult(
        tool_name="memory",
        ok=ok,
        content=content,
        error_code=error_code,
        activity_kind=TOOL_ACTIVITY["memory"],
        meta=dict(meta or {}),
    )


def _list_entries(ctx: ToolContext, target: str) -> ToolExecutionResult:
    path = _target_path(ctx, target)
    text = _read_text(path)
    lines = _split_lines(text)
    entries = _entries(lines)
    limit = _limit_for(ctx, target)
    label = _relative_label(target)
    if entries:
        body = "\n".join(f"{n}. {line}" for n, (_, line) in enumerate(entries, start=1))
    else:
        body = "（暂无条目）"
    header = f"{label}：{len(entries)} 条，{len(text)} / {limit} 字符"
    return _result(
        f"{header}\n{body}",
        meta={
            "target": target,
            "path": label,
            "entries": len(entries),
            "chars": len(text),
            "limit": limit,
        },
    )


def _add_entry(ctx: ToolContext, target: str, content: str) -> ToolExecutionResult:
    content = redact_secrets(_one_line(content, label="content"))
    path = _target_path(ctx, target)
    raw = _read_text(path)
    newline = _newline_of(raw)
    lines = _split_lines(raw)
    label = _relative_label(target)

    duplicate = next((line for line in lines if _line_content(line) == content), None)
    if duplicate is not None:
        return _result(
            f"{label} 已有相同条目，未重复写入：{duplicate.strip()}",
            meta={
                "target": target,
                "path": label,
                "duplicate": True,
                "entries": len(_entries(lines)),
                "chars": len(raw),
            },
        )

    today = date.today().isoformat()
    lines.append(_entry_line(today, content))
    updated = _join_lines(lines, newline)
    limit = _limit_for(ctx, target)
    _enforce_limit(target, updated, limit)
    _atomic_write(path, updated)
    return _result(
        f"已追加到 {label}（{len(updated)} / {limit} 字符）：{_entry_line(today, content)}",
        meta={
            "target": target,
            "path": label,
            "date": today,
            "duplicate": False,
            "entries": len(_entries(_split_lines(updated))),
            "chars": len(updated),
            "limit": limit,
        },
    )


def _replace_entry(
    ctx: ToolContext, target: str, content: str, old: str
) -> ToolExecutionResult:
    new_content = redact_secrets(_one_line(content, label="content"))
    needle = _one_line(old, label="old")
    path = _target_path(ctx, target)
    raw = _read_text(path)
    newline = _newline_of(raw)
    lines = _split_lines(raw)
    label = _relative_label(target)

    index = _find_first(lines, needle)
    if index < 0:
        raise ToolError(
            "NO_MATCH",
            f"{label} 中找不到要替换的条目：{needle!r}（本次未写入）",
            "先用 memory(action='list') 查看现有条目原文。",
        )

    match = _ENTRY_RE.match(lines[index].strip())
    day = match.group(1) if match else date.today().isoformat()
    previous = lines[index]
    lines[index] = _entry_line(day, new_content)
    updated = _join_lines(lines, newline)
    limit = _limit_for(ctx, target)
    _enforce_limit(target, updated, limit, previous_chars=len(raw))
    _atomic_write(path, updated)
    return _result(
        f"已替换 {label} 第 {index + 1} 行：{previous.strip()} -> {lines[index]}",
        meta={
            "target": target,
            "path": label,
            "line": index + 1,
            "date": day,
            "chars": len(updated),
            "limit": limit,
        },
    )


def _remove_entry(ctx: ToolContext, target: str, old: str) -> ToolExecutionResult:
    needle = _one_line(old, label="old")
    path = _target_path(ctx, target)
    raw = _read_text(path)
    newline = _newline_of(raw)
    lines = _split_lines(raw)
    label = _relative_label(target)

    index = _find_first(lines, needle)
    if index < 0:
        raise ToolError(
            "NO_MATCH",
            f"{label} 中找不到要删除的条目：{needle!r}（本次未写入）",
            "先用 memory(action='list') 查看现有条目原文。",
        )

    removed = lines.pop(index).strip()
    updated = _join_lines(lines, newline)
    limit = _limit_for(ctx, target)
    _enforce_limit(target, updated, limit, previous_chars=len(raw))
    _atomic_write(path, updated)
    return _result(
        f"已从 {label} 删除第 {index + 1} 行：{removed}",
        meta={
            "target": target,
            "path": label,
            "line": index + 1,
            "entries": len(_entries(_split_lines(updated))),
            "chars": len(updated),
            "limit": limit,
        },
    )


async def execute(
    ctx: ToolContext, name: str, args: Mapping[str, Any] | None = None
) -> ToolExecutionResult:
    """执行 ``memory``；可预期失败只抛 :class:`ToolError`。"""

    if name != "memory":
        raise ToolError("TOOL_NOT_FOUND", f"memory_tools 不提供工具 {name!r}")
    if args is None:
        args = {}
    if not isinstance(args, Mapping):
        raise ToolError("INVALID_ARGUMENT", "args 必须是对象（Mapping）")

    action = _normalise_action(args)
    target = _normalise_target(args)

    if action == "list":
        return _list_entries(ctx, target)
    if action == "add":
        return _add_entry(ctx, target, _require_str(args, "content"))
    if action == "replace":
        return _replace_entry(
            ctx, target, _require_str(args, "content"), _require_str(args, "old")
        )
    return _remove_entry(ctx, target, _require_str(args, "old"))
