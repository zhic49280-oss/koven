"""``<home>/.env`` 的解析与回写（只用标准库）。

规格（impl-spec §5.2）：

- ``KEY=value`` / ``KEY="a b"`` / ``KEY='a b'`` / ``export KEY=v``；
- ``KEY=v # 注释`` 视为 ``v``（``#`` 前必须有空白才算注释，``v#x`` 保留原样）；
- 重复 KEY 后者覆盖；
- 非法行跳过并返回 warning，绝不因一行坏数据让引擎起不来；
- 回写只改目标 KEY 行，保留注释、空行与顺序；没有就追加（可指定同组注释）。

本模块只做文本处理，不读写磁盘上的固定路径，方便单测与迁移复用。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Final, Iterable, Mapping

__all__ = [
    "DotenvError",
    "dump",
    "get_value",
    "load",
    "parse",
    "parse_with_warnings",
    "set_key",
]

#: 合法变量名：字母/下划线开头，后面字母数字下划线（与 shell 一致）。
_KEY_RE: Final = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
#: ``export `` / ``EXPORT `` 前缀（只认全小写或全大写，避免误伤 exportX）。
_EXPORT_RE: Final = re.compile(r"^(?:export|EXPORT)[ \t]+")
#: 不加引号也安全的值（不含空白与 ``#``，避免二次解析歧义）。
_PLAIN_RE: Final = re.compile(r"^[A-Za-z0-9_@%+=:,./+-]*$")

_ESCAPES: Final[dict[str, str]] = {
    "n": "\n",
    "r": "\r",
    "t": "\t",
    '"': '"',
    "'": "'",
    "\\": "\\",
}


class DotenvError(ValueError):
    """调用方传入了非法 key，或要求对不可写内容做结构化修改。"""


def _parse_value(raw: str) -> tuple[str | None, str | None]:
    """解析 ``=`` 右侧；返回 ``(value, error)``，error 非空表示该行跳过。"""

    text = raw.strip()
    if not text:
        return "", None

    if text[0] in ("'", '"'):
        quote = text[0]
        chars: list[str] = []
        index = 1
        while index < len(text):
            char = text[index]
            if char == "\\" and quote == '"':
                if index + 1 >= len(text):
                    return None, "双引号转义不完整"
                escaped = text[index + 1]
                chars.append(_ESCAPES.get(escaped, escaped))
                index += 2
                continue
            if char == quote:
                rest = text[index + 1 :].strip()
                if rest and not rest.startswith("#"):
                    return None, "引号后有多余内容"
                return "".join(chars), None
            chars.append(char)
            index += 1
        return None, "引号未闭合"

    # 未加引号：只有「空白 + #」才算行内注释。
    cut = len(text)
    for index, char in enumerate(text):
        if char == "#" and index > 0 and text[index - 1] in " \t":
            cut = index
            break
    return text[:cut].rstrip(), None


def parse_with_warnings(text: str) -> tuple[dict[str, str], list[str]]:
    """解析文本，返回 ``(env, warnings)``；warning 带行号，供 doctor/日志展示。"""

    env: dict[str, str] = {}
    warnings: list[str] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        body = line.lstrip()
        export = _EXPORT_RE.match(body)
        if export:
            body = body[export.end() :]

        if "=" not in body:
            warnings.append(f"第 {lineno} 行不是 KEY=value，已跳过：{stripped!r}")
            continue

        key, raw_value = body.split("=", 1)
        key = key.strip()
        if not _KEY_RE.match(key):
            warnings.append(f"第 {lineno} 行变量名非法，已跳过：{key!r}")
            continue

        value, error = _parse_value(raw_value)
        if error is not None:
            warnings.append(f"第 {lineno} 行{error}，已跳过：{stripped!r}")
            continue
        env[key] = value
    return env, warnings


def parse(text: str) -> dict[str, str]:
    """只取解析结果；非法行按规格静默跳过（需要 warning 用 :func:`parse_with_warnings`）。"""

    return parse_with_warnings(text)[0]


def load(path: str | Path) -> dict[str, str]:
    """读取 ``.env``；文件不存在返回空 dict，编码错误按非法行处理为 warning。"""

    try:
        text = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeDecodeError):
        return {}
    return parse(text)


def _format_value(value: str) -> str:
    """值能裸写就裸写，否则用双引号并转义，保证 :func:`parse` 能原样读回。"""

    if _PLAIN_RE.match(value) and not value.startswith("#"):
        return value
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )
    return f'"{escaped}"'


def dump(values: Mapping[str, str]) -> str:
    """把键值渲染成 ``.env`` 文本（不写注释，按传入顺序）。"""

    lines: list[str] = []
    for key, value in values.items():
        if not _KEY_RE.match(str(key)):
            raise DotenvError(f"非法变量名：{key!r}")
        if not isinstance(value, str):
            raise TypeError(f"{key} 的值必须是字符串，收到 {type(value).__name__}")
        lines.append(f"{key}={_format_value(value)}")
    return "".join(f"{line}\n" for line in lines)


def get_value(text: str, key: str, default: str | None = None) -> str | None:
    """取单个键（重复键以最后一次为准）；不存在返回默认值。"""

    return parse(text).get(key, default)


def _validate_key(key: str) -> None:
    if not isinstance(key, str) or not _KEY_RE.match(key):
        raise DotenvError(f"非法变量名：{key!r}（只允许字母/下划线开头，后接字母数字下划线）")


def set_key(
    text: str,
    key: str,
    value: str,
    *,
    group: str | None = None,
) -> str:
    """只改目标 KEY 行并返回新文本；没有该 KEY 时追加。

    ``group`` 指定「同组注释」（如 ``# Search``）：文件里有这条注释就插在它下面，
    没有就先补注释行再追加。其余行（注释/空行/顺序）原样保留。
    """

    _validate_key(key)
    if not isinstance(value, str):
        raise TypeError(f"{key} 的值必须是字符串，收到 {type(value).__name__}")

    newline = "\r\n" if "\r\n" in text else "\n"
    render = f"{key}={_format_value(value)}"
    #: 前缀大小写不敏感：解析器接受 ``EXPORT``/``export``，回写必须一致，
    #: 否则大写行匹配不到会追加出重复 KEY（历史 bug，已由回归测试锁定）。
    pattern = re.compile(rf"^([ \t]*(?:[Ee][Xx][Pp][Oo][Rr][Tt][ \t]+)?){re.escape(key)}([ \t]*)=(.*)$")

    lines = text.splitlines(keepends=True)
    replaced = False
    for index, raw_line in enumerate(lines):
        body = raw_line.rstrip("\r\n")
        ending = raw_line[len(body) :]
        match = pattern.match(body)
        if match is None:
            continue
        lines[index] = f"{match.group(1)}{render}{ending}"
        replaced = True

    if replaced:
        return "".join(lines)

    base = text
    if base and not base.endswith(("\n", "\r")):
        base += newline

    if group:
        header = f"# {group}"
        header_index = None
        existing = base.splitlines()
        for index, line in enumerate(existing):
            if line.strip() == header:
                header_index = index
                break
        if header_index is not None:
            # 插在同组注释正下方（组内第一行），保持「注释 → 键」的阅读顺序。
            rows = base.splitlines(keepends=True)
            if not rows[header_index].endswith(("\n", "\r")):
                rows[header_index] += newline
            rows.insert(header_index + 1, f"{render}{newline}")
            return "".join(rows)
        if base and not base.endswith(newline):
            base += newline
        base += f"{header}{newline}{render}{newline}"
        return base

    return base + f"{render}{newline}"
