"""最小 Unified Diff 应用器（P4-07，只服务自进化提案）。

刻意**不做模糊匹配**：上下文行必须逐字相等，否则拒绝应用，防止 LLM 生成的
Diff 在用户已改过的文件上“猜位置”造成静默破坏。支持一个文件、多 hunk、
``\\ No newline at end of file`` 标记；不执行任何 shell / 外部 patch 命令。

UI 展示的也是同一份 Unified Diff（P4-08），因此这里解析失败意味着提案本身
不可信，应重新生成而不是重试。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Final

from .targets import EvolutionError

__all__ = ["DiffApplyError", "apply_unified_diff", "parse_unified_diff"]

_HUNK_RE: Final = re.compile(
    r"^@@ -(?P<old_start>\d+)(?:,(?P<old_count>\d+))? "
    r"\+(?P<new_start>\d+)(?:,(?P<new_count>\d+))? @@"
)
_NO_NEWLINE: Final = "\\ No newline at end of file"


class DiffApplyError(EvolutionError):
    """Diff 与当前文件不一致 / 格式非法（不可信提案）。"""

    def __init__(self, message: str) -> None:
        super().__init__(
            "INVALID_PROPOSAL_CONTENT",
            message,
            hint="Diff 已与目标文件不匹配，请重新生成提案。",
        )


@dataclass
class _Hunk:
    old_start: int
    old_count: int
    new_start: int
    new_count: int
    lines: list[str] = field(default_factory=list)


def _strip_headers(lines: list[str]) -> list[str]:
    """跳过 git/diff 头与文件头，只留下 hunk 及其后内容。"""
    start = 0
    while start < len(lines):
        line = lines[start].rstrip("\r\n")
        if line.startswith("@@"):
            break
        start += 1
    return lines[start:]


def parse_unified_diff(diff_text: str) -> list[_Hunk]:
    text = str(diff_text or "")
    if not text.strip():
        raise DiffApplyError("提案 Diff 为空")
    lines = text.splitlines(keepends=True)
    lines = _strip_headers(lines)
    if not lines:
        raise DiffApplyError("提案 Diff 没有 @@ hunk")

    hunks: list[_Hunk] = []
    current: _Hunk | None = None
    for raw in lines:
        bare = raw.rstrip("\r\n")
        if bare.startswith("@@"):
            match = _HUNK_RE.match(bare)
            if match is None:
                raise DiffApplyError(f"非法 hunk 头：{bare!r}")
            old_start = int(match.group("old_start"))
            old_count = int(match.group("old_count") or 1)
            new_start = int(match.group("new_start"))
            new_count = int(match.group("new_count") or 1)
            current = _Hunk(old_start, old_count, new_start, new_count)
            hunks.append(current)
            continue
        if current is None:
            # 头之后、hunk 之前的零散行一律忽略（例如 "\ No newline" 的边界情况）。
            continue
        if bare == _NO_NEWLINE:
            continue
        if raw in ("\n", "\r\n"):
            # 宽容处理没有前导空格的空上下文行，补回 Diff 的 " " 前缀。
            current.lines.append(" " + raw)
            continue
        tag = raw[0]
        if tag not in (" ", "+", "-"):
            raise DiffApplyError(f"非法 Diff 行：{raw[:120]!r}")
        current.lines.append(raw)

    if not hunks:
        raise DiffApplyError("提案 Diff 没有可应用 hunk")
    for hunk in hunks:
        old_seen = sum(1 for line in hunk.lines if line[0] in (" ", "-"))
        new_seen = sum(1 for line in hunk.lines if line[0] in (" ", "+"))
        if old_seen != hunk.old_count or new_seen != hunk.new_count:
            raise DiffApplyError(
                f"hunk 行数与头不一致：expected {hunk.old_count}/{hunk.new_count}, "
                f"got {old_seen}/{new_seen}"
            )
    return hunks


def apply_unified_diff(original: str, diff_text: str) -> str:
    """把 Unified Diff 应用到 ``original`` 文本；任何上下文不匹配立即报错。"""
    hunks = parse_unified_diff(diff_text)
    original_lines = original.splitlines(keepends=True)
    output: list[str] = []
    cursor = 0

    for hunk in hunks:
        old_start = hunk.old_start
        target_index = old_start - 1 if hunk.old_count > 0 else old_start
        if target_index < cursor or target_index > len(original_lines):
            raise DiffApplyError(
                f"hunk 位置越界：@@ -{hunk.old_start},{hunk.old_count} @@ (文件 {len(original_lines)} 行)"
            )
        output.extend(original_lines[cursor:target_index])
        cursor = target_index

        for entry in hunk.lines:
            tag, text = entry[0], entry[1:]
            if tag == " ":
                if cursor >= len(original_lines) or original_lines[cursor] != text:
                    raise DiffApplyError(
                        f"上下文不匹配（第 {cursor + 1} 行）：expected {original_lines[cursor]!r} got {text!r}"
                        if cursor < len(original_lines)
                        else "上下文超出文件末尾"
                    )
                output.append(original_lines[cursor])
                cursor += 1
            elif tag == "-":
                if cursor >= len(original_lines) or original_lines[cursor] != text:
                    raise DiffApplyError(
                        f"待删除行不匹配（第 {cursor + 1} 行）：expected {original_lines[cursor]!r} got {text!r}"
                        if cursor < len(original_lines)
                        else "待删除行超出文件末尾"
                    )
                cursor += 1
            else:  # '+'
                output.append(text)

    output.extend(original_lines[cursor:])
    return "".join(output)
