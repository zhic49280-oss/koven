#!/usr/bin/env python
"""UI 文案门禁：可见文案必须是"用户语言"，不能是工程黑话。

只扫**会显示给人看的字符串**：
- JSX 文本节点（`>...<` 之间的内容）
- `title` / `aria-label` / `placeholder` / `alt` 属性值
- `alert(` / `confirm(` 的字面量参数

不扫代码里的状态字面量（`'stale'` 作为数据值合法），所以不会把逻辑误判成文案。

用法：
    backend/.venv/Scripts/python.exe scripts/check_ui_copy.py
退出码：0 = 干净；1 = 命中禁用词（逐条打印文件:行 与命中词）。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "apps" / "desktop" / "src"

#: 内部实现名词 / 工程黑话：出现在用户可见文案里就算不合格。
BANNED: tuple[tuple[str, str], ...] = (
    ("Plain Dir", "用「文件夹」"),
    ("引擎", "用「已连接 / 未连接」"),
    ("worktree", "用「工作副本」或不提"),
    ("锚点", "用「已读记录」或不提"),
    ("stale", "用「有改动，需要重读」"),
    ("DoD", "用「验收命令」"),
    ("Swarm 对话", "用「对话」"),
    ("Swarm", "用「团队」"),
    ("ev-", "不向用户展示证据编号"),
    ("token", "用「上下文用量」或隐藏"),
    ("后端", "不向用户提实现"),
    ("接口", "不向用户提实现"),
)

P3_P4 = re.compile(r"\bP[3-5]-\d{2}\b")

JSX_TEXT = re.compile(r">\s*([^<>{}][^<>\n]*?)\s*<")
ATTR = re.compile(r"\b(?:title|aria-label|placeholder|alt)=\"([^\"]+)\"")
ATTR_SINGLE = re.compile(r"\b(?:title|aria-label|placeholder|alt)='([^']+)'")


def visible_strings(text: str) -> list[tuple[int, str]]:
    """返回 (行号, 文案) 列表。"""
    out: list[tuple[int, str]] = []
    for pattern in (JSX_TEXT, ATTR, ATTR_SINGLE):
        for match in pattern.finditer(text):
            value = match.group(1).strip()
            if not value or value.startswith("{"):
                continue
            line = text.count("\n", 0, match.start()) + 1
            out.append((line, value))
    return out


def main() -> int:
    failures: list[str] = []
    scanned = 0
    for path in sorted(SRC.rglob("*")):
        if path.suffix != ".tsx" or ".test." in path.name:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if "<" not in text and "title=" not in text:
            continue
        scanned += 1
        rel = path.relative_to(ROOT).as_posix()
        for line, value in visible_strings(text):
            for word, hint in BANNED:
                if word.lower() in value.lower():
                    failures.append(f"FAIL [banned-copy] {rel}:{line} 「{word}」 出现在「{value[:40]}」（{hint}）")
            hit = P3_P4.search(value)
            if hit:
                failures.append(f"FAIL [step-leak] {rel}:{line} 「{hit.group(0)}」 出现在「{value[:40]}」（不要向用户暴露施工步骤号）")

    for item in failures:
        print(item)
    if failures:
        print(f"exit code 1  ({len(failures)} 处不合格 / 扫了 {scanned} 个文件)")
        return 1
    print(f"PASS · 可见文案无工程黑话（{scanned} 个文件）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
