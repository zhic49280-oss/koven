#!/usr/bin/env python
"""i18n 门禁（W-001 / B-D20）。

三种模式：

1. **默认**（总是可跑）：中/英文案 key 集合必须一致 —— 中文是唯一事实源，
   英文漏翻就是用户看到中文 English 界面里混着一句中文。
2. `--strict`：额外扫描 `apps/desktop/src/**/*.{ts,tsx}` 里**硬编码中文**
   （`src/i18n/` 与 `*.test.ts(x)` / `*.spec.ts(x)` 除外），强制所有可见文案走 `t('key')`。
3. `--list-cn`：只打印扫描到的硬编码中文（含已登记存量），不判失败；
   `--update-baseline`：把当前全部命中写回存量基线。

存量基线 `scripts/i18n_cn_baseline.json` 记录扩范围时**已经存在**的硬编码中文
（按「文件 + 归一化代码行」计数）。`--strict` 只拦基线之外的新增，避免一次性
把历史欠账变成红灯；修掉一处后从基线删除对应行即可。

扫描前会先去掉 `//`、`/* */` 与 HTML `<!-- -->` 注释（保留字符串内容），
所以注释里的中文不会被误报。

用法：
    backend/.venv/Scripts/python.exe scripts/check_i18n.py
    backend/.venv/Scripts/python.exe scripts/check_i18n.py --strict
    backend/.venv/Scripts/python.exe scripts/check_i18n.py --list-cn
    backend/.venv/Scripts/python.exe scripts/check_i18n.py --update-baseline
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "apps" / "desktop" / "src"
LOCALES = SRC / "i18n" / "locales"
BASELINE = ROOT / "scripts" / "i18n_cn_baseline.json"

KEY_LINE = re.compile(r"^\s*'([a-zA-Z0-9_.]+)'\s*:", re.M)
CN_CHAR = re.compile(r"[\u4e00-\u9fa5]")
HTML_COMMENT = re.compile(r"<!--.*?-->", re.S)

#: 已登记的硬编码中文（B-D20 扩范围时的一次性存量），见 BASELINE。
#: key = 仓库相对路径，value = Counter(归一化代码行 -> 次数)。
Baseline = dict[str, Counter[str]]


def keys_of(path: Path) -> list[str]:
    return KEY_LINE.findall(path.read_text(encoding="utf-8"))


def _regex_allowed(prev: str | None) -> bool:
    """`/` 前一个有效字符决定它是正则字面量还是除号。"""
    return prev is None or prev in "([{,;:=!&|?+-*%^~<>"


def strip_ts_comments(text: str) -> str:
    """把 TS/TSX 注释替换成等长空白，保留换行与字符串内容。

    手写扫描而非正则：`//` 出现在字符串、URL（`https://`）或正则字面量
    （`/^\\s*```/`，反引号在正则里）中都不能当注释。正则字面量按前一个
    有效字符判断（`=`、`(`、`,`、`return` 之外的位置视为除号）。
    """
    out: list[str] = []
    index, length = 0, len(text)
    quote: str | None = None
    last_significant: str | None = None
    while index < length:
        char = text[index]
        if quote is not None:
            out.append(char)
            if char == "\\" and index + 1 < length:
                out.append(text[index + 1])
                index += 2
                continue
            if char == quote:
                quote = None
                last_significant = "x"  # 字符串结束等价于一个值，后面 / 是除号
            index += 1
            continue
        if char in "'\"`":
            quote = char
            out.append(char)
            index += 1
            continue
        if text.startswith("//", index):
            end = text.find("\n", index)
            end = length if end < 0 else end
            out.append(" " * (end - index))
            index = end
            continue
        if text.startswith("/*", index):
            end = text.find("*/", index + 2)
            end = length if end < 0 else end + 2
            out.append("".join("\n" if c == "\n" else " " for c in text[index:end]))
            index = end
            continue
        if (
            char == "/"
            and index + 1 < length
            and text[index + 1] not in "/*"
            and _regex_allowed(last_significant)
        ):
            cursor = index + 1
            in_class = False
            while cursor < length:
                current = text[cursor]
                if current == "\\":
                    cursor += 2
                    continue
                if current == "\n":
                    break
                if current == "[":
                    in_class = True
                elif current == "]":
                    in_class = False
                elif current == "/" and not in_class:
                    cursor += 1
                    break
                cursor += 1
            out.append(text[index:cursor])
            index = cursor
            last_significant = "x"
            continue
        out.append(char)
        if not char.isspace():
            last_significant = char
        index += 1
    code = "".join(out)
    # SVG 素材里的 <!-- --> 标注同样不是界面文案（它们在模板字符串里，上面不会剥）。
    return HTML_COMMENT.sub(
        lambda match: "".join("\n" if c == "\n" else " " for c in match.group(0)), code
    )


def iter_hardcoded_cn() -> list[tuple[str, int, str]]:
    """返回 [(仓库相对路径, 行号, 归一化代码行)]，注释中文已排除。"""
    hits: list[tuple[str, int, str]] = []
    for pattern in ("*.ts", "*.tsx"):
        for path in sorted(SRC.rglob(pattern)):
            if path.name.endswith((".test.ts", ".test.tsx", ".spec.ts", ".spec.tsx")):
                continue
            if "i18n" in path.relative_to(SRC).parts:
                continue
            rel = path.relative_to(ROOT).as_posix()
            text = path.read_text(encoding="utf-8")
            for lineno, line in enumerate(strip_ts_comments(text).splitlines(), 1):
                if CN_CHAR.search(line):
                    hits.append((rel, lineno, " ".join(line.split())))
    return hits


def load_baseline() -> Baseline:
    if not BASELINE.is_file():
        return {}
    raw = json.loads(BASELINE.read_text(encoding="utf-8"))
    files = raw.get("files", raw)
    return {str(rel): Counter(str(line) for line in lines) for rel, lines in files.items()}


def write_baseline(hits: list[tuple[str, int, str]]) -> None:
    files: dict[str, list[str]] = {}
    for rel, _lineno, code in hits:
        files.setdefault(rel, []).append(code)
    payload = {
        "version": 1,
        "note": "B-D20 扩到 .ts 时的一次性存量；--strict 只拦这里之外的新增。",
        "files": {rel: sorted(lines) for rel, lines in sorted(files.items())},
    }
    BASELINE.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def main() -> int:
    zh = keys_of(LOCALES / "zh-CN.ts")
    en = keys_of(LOCALES / "en-US.ts")
    zh_set, en_set = set(zh), set(en)
    failures: list[str] = []

    for key in sorted(zh_set - en_set):
        failures.append(f"FAIL [missing-en] 「{key}」在 zh-CN 有，en-US 缺")
    for key in sorted(en_set - zh_set):
        failures.append(f"FAIL [extra-en] 「{key}」在 en-US 有，zh-CN 没有（key 以中文为准）")
    duplicates = {k for k in zh if zh.count(k) > 1}
    for key in sorted(duplicates):
        failures.append(f"FAIL [duplicate-key] 「{key}」在 zh-CN 重复定义")

    hits = iter_hardcoded_cn()

    if "--list-cn" in sys.argv:
        for rel, lineno, code in hits:
            print(f"{rel}:{lineno} {code[:100]}")
        print(f"共 {len(hits)} 处硬编码中文")
        return 0

    if "--update-baseline" in sys.argv:
        write_baseline(hits)
        print(f"已写入 {BASELINE.relative_to(ROOT).as_posix()}（{len(hits)} 处存量）")
        return 0

    if "--strict" in sys.argv:
        allowed: Baseline = {
            rel: Counter(counts) for rel, counts in load_baseline().items()
        }
        new_hits: list[tuple[str, int, str]] = []
        for rel, lineno, code in hits:
            if allowed.get(rel, Counter())[code] > 0:
                allowed[rel][code] -= 1
            else:
                new_hits.append((rel, lineno, code))
        for rel, lineno, code in new_hits:
            failures.append(
                f"FAIL [hardcoded-cn] {rel}:{lineno} {code[:48]}"
                "（请移到 src/i18n/locales/zh-CN.ts 并用 t('key')）"
            )
        if not hits:
            print("i18n 扫描：.ts/.tsx 无硬编码中文")
        elif not BASELINE.is_file():
            print(
                f"i18n 扫描：{len(hits)} 处硬编码中文，但缺存量基线 "
                f"{BASELINE.relative_to(ROOT).as_posix()}；先跑 --update-baseline 登记存量"
            )
        else:
            existing = len(hits) - len(new_hits)
            print(f"i18n 扫描：存量 {existing} 处（已登记基线），新增 {len(new_hits)} 处")

    for item in failures:
        print(item)
    if failures:
        print(f"exit code 1  ({len(failures)} 处 / zh {len(zh_set)} keys, en {len(en_set)} keys)")
        return 1

    strict = "--strict" in sys.argv
    print(
        f"PASS · i18n 一致（zh {len(zh_set)} keys / en {len(en_set)} keys"
        f"{'，无新增硬编码中文' if strict else ''}）"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
