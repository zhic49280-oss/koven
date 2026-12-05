#!/usr/bin/env python3
"""UI 类名门禁（.hermes/plans/2026-12-05-dialogue-extensions-ui.md §I.1 / §I.3）。

补的是「样式写了但没人引用」与「拿首字母当图标」这两类口头约定，代码里没有红线：

1. **FAIL** TSX 里 `className` 引用的 `ds-*` 类在 CSS 里零命中（悬空引用）。
   `className` 是静态字符串、模板字符串、三元分支都算；动态拼接前缀
   （`ds-cfg-status--${tone}` → `ds-cfg-status--`）不要求精确命中，但要求
   CSS 里至少有一个以该前缀开头的类，否则同样是拼错了没人发现。
2. **FAIL** 用首字母/汉字当图标：`Array.from(name)[0]`，或 `{name[0]}` /
   `{name.charAt(0)}` / `{name.slice(0, 1)}` 直接落在 icon / avatar / logo /
   glyph / badge 容器里。这类方块在 Windows 上会缺字，视觉上比空图标更糟。
3. **基线**：存量悬空类写进 `scripts/ui_classes_baseline.json`，只拦新增。
   清掉一个存量就从 baseline 里删一条——不要整体重生成，否则新违规会被一起
   写进去（`--update-baseline` 只在明确要收存量时用）。

不查的东西（避免误报）：`ds-` 之外的类（`is-*` 状态类、lucide 的 `size-*`、
`evo-*` 等由各自 CSS/第三方负责），以及测试文件（`*.test.tsx` / `*.spec.tsx`）。

扫描范围：`apps/desktop/src/**/*.tsx` 与 `apps/desktop/src/**/*.css`。

用法：
    python scripts/check_ui_classes.py
    python scripts/check_ui_classes.py --update-baseline   # 收存量时才用
退出码：0 = 干净（允许 baseline 里的存量）；1 = 有新增违规。
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "apps" / "desktop" / "src"
BASELINE = ROOT / "scripts" / "ui_classes_baseline.json"

CLASS_ATTR = re.compile(r"className\s*=\s*")
DS_TOKEN = re.compile(r"[A-Za-z0-9_-]+")
CSS_CLASS = re.compile(r"\.(-?[_a-zA-Z][-_a-zA-Z0-9]*)")
ICON_CONTAINER = re.compile(r"(icon|avatar|logo|glyph|badge|mark)", re.I)
FIRST_UNIT = re.compile(
    r"\[\s*0\s*\]|\.charAt\(\s*0\s*\)|\.(?:slice|substring)\(\s*0\s*,\s*1\s*\)"
)
TEST_SUFFIXES = (".test.tsx", ".spec.tsx", ".test.ts", ".spec.ts")


def strip_css_comments(text: str) -> str:
    """删 CSS 注释但保留换行，保证报出来的行号能直接跳转。"""

    def blank(match: re.Match[str]) -> str:
        return "".join("\n" if char == "\n" else " " for char in match.group(0))

    return re.sub(r"/\*.*?\*/", blank, text, flags=re.S)


def iter_selectors(text: str):
    """产出 (选择器, 行号)：只认块前的那段；@ 规则与 @keyframes 内部跳过。"""
    line = 1
    start = 1
    buf = ""
    depth = 0
    skip_depth = -1
    for char in text:
        if char == "\n":
            line += 1
        if char == "{":
            prelude = " ".join(buf.split())
            skipping = skip_depth >= 0 and depth >= skip_depth
            if prelude and not prelude.startswith("@") and not skipping:
                yield prelude, start
            if prelude.startswith("@keyframes") or prelude.startswith("@-webkit-keyframes"):
                skip_depth = depth + 1
            depth += 1
            buf = ""
            start = line
        elif char == "}":
            depth = max(0, depth - 1)
            if skip_depth >= 0 and depth < skip_depth:
                skip_depth = -1
            buf = ""
            start = line
        elif char == ";":
            if buf.strip().startswith("@"):
                buf = ""
            start = line
        else:
            buf += char


def css_class_inventory() -> dict[str, list[tuple[str, int]]]:
    inventory: dict[str, list[tuple[str, int]]] = {}
    for path in sorted(SRC.rglob("*.css")):
        rel = path.relative_to(SRC).as_posix()
        text = strip_css_comments(path.read_text(encoding="utf-8", errors="replace"))
        for selector, line in iter_selectors(text):
            for cls in CSS_CLASS.findall(selector):
                inventory.setdefault(cls, []).append((rel, line))
    return inventory


def _skip_ws(text: str, pos: int) -> int:
    while pos < len(text) and text[pos].isspace():
        pos += 1
    return pos


def class_attribute_value(text: str, start: int) -> str:
    """取 `className=` 后面的字面量文本：`"..."` / `'...'` / `{...}`（配平花括号）。"""
    pos = _skip_ws(text, start)
    if pos >= len(text):
        return ""
    quote = text[pos]
    if quote in "\"'`":
        end = text.find(quote, pos + 1)
        return text[pos + 1:end] if end != -1 else text[pos + 1:]
    if quote == "{":
        depth = 0
        for index in range(pos, len(text)):
            if text[index] == "{":
                depth += 1
            elif text[index] == "}":
                depth -= 1
                if depth == 0:
                    return text[pos + 1:index]
    return ""


def tsx_class_refs() -> dict[str, list[tuple[str, int]]]:
    refs: dict[str, list[tuple[str, int]]] = {}
    for path in sorted(SRC.rglob("*.tsx")):
        if path.name.endswith(TEST_SUFFIXES):
            continue
        rel = path.relative_to(SRC).as_posix()
        text = path.read_text(encoding="utf-8", errors="replace")
        for match in CLASS_ATTR.finditer(text):
            value = class_attribute_value(text, match.end())
            line = text.count("\n", 0, match.start()) + 1
            for token in DS_TOKEN.findall(value):
                if not token.startswith("ds-"):
                    continue
                bucket = refs.setdefault(token, [])
                if (rel, line) not in bucket:
                    bucket.append((rel, line))
    return refs


def _matching_paren(text: str, open_pos: int) -> int:
    depth = 0
    for index in range(open_pos, len(text)):
        if text[index] == "(":
            depth += 1
        elif text[index] == ")":
            depth -= 1
            if depth == 0:
                return index
    return -1


def _enclosing_class_name(text: str, expr_start: int) -> str:
    """向上找最近的 JSX 开标签，取它的 className 值；找不到返回空串。"""
    window = text[max(0, expr_start - 800):expr_start]
    tags = list(re.finditer(r"<([A-Za-z][\w.]*)([^<>]*)", window))
    if not tags:
        return ""
    tail = tags[-1].group(2)
    attr = CLASS_ATTR.search(tail)
    if not attr:
        return ""
    return class_attribute_value(tail, attr.end())


def icon_letter_hits() -> list[tuple[str, int, str]]:
    """返回 [(文件, 行号, 说明)]：把首字母/汉字当图标的地方。"""
    hits: list[tuple[str, int, str]] = []
    for path in sorted(SRC.rglob("*.tsx")):
        if path.name.endswith(TEST_SUFFIXES):
            continue
        rel = path.relative_to(SRC).as_posix()
        text = path.read_text(encoding="utf-8", errors="replace")

        # 1) Array.from(...)[0]：不管容器，落下来就是「取第一个字符」的写法。
        for match in re.finditer(r"Array\.from\s*\(", text):
            close = _matching_paren(text, match.end() - 1)
            if close == -1:
                continue
            if re.match(r"\s*\[\s*0\s*\]", text[close + 1:close + 12]):
                line = text.count("\n", 0, match.start()) + 1
                hits.append((rel, line, "Array.from(...)[0] 当图标"))

        # 2) {x[0]} / {x.charAt(0)} / {x.slice(0, 1)} 落在图标容器里。
        for open_pos, char in enumerate(text):
            if char != "{":
                continue
            body = class_attribute_value(text, open_pos)
            if not body or not FIRST_UNIT.search(body):
                continue
            # 只在 JSX 表达式里判定：代码块/对象字面量（含 ; => return）跳过。
            if any(mark in body for mark in (";", "=>", "return ")):
                continue
            container = _enclosing_class_name(text, open_pos)
            if container and ICON_CONTAINER.search(container):
                line = text.count("\n", 0, open_pos) + 1
                hits.append(
                    (rel, line, f'图标容器 className="{container}" 里渲染首字母/汉字')
                )
    return hits


def load_baseline() -> dict[str, str]:
    if not BASELINE.is_file():
        return {}
    raw = json.loads(BASELINE.read_text(encoding="utf-8"))
    classes = raw.get("classes", {})
    return {str(name): str(reason) for name, reason in classes.items()}


def write_baseline(classes: dict[str, str]) -> None:
    payload = {
        "version": 1,
        "note": (
            "存量悬空 ds-* 类（TSX 引用、CSS 零命中）：只拦新增。"
            "修掉一个就从这里删一条，不要整体重生成，否则新违规会被一起写进来。"
            "清单来源：2026-12-05 补门禁时实测，清理属另一批（改 apps/）。"
        ),
        "classes": dict(sorted(classes.items())),
    }
    BASELINE.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="UI 类名门禁")
    parser.add_argument(
        "--update-baseline",
        action="store_true",
        help="把当前全部悬空类写进 baseline（收存量时才用）",
    )
    args = parser.parse_args()

    css = css_class_inventory()
    refs = tsx_class_refs()
    baseline = load_baseline()

    failures: list[str] = []
    pending_baseline: dict[str, str] = dict(baseline)

    for token, where in sorted(refs.items()):
        places = ", ".join(f"{rel}:{line}" for rel, line in where[:4])
        more = f" 等 {len(where)} 处" if len(where) > 4 else ""
        if token.endswith("-"):
            prefix = token.rstrip("-")
            matched = [name for name in css if name.startswith(prefix)]
            if not matched:
                if token not in baseline:
                    failures.append(
                        f"FAIL [dynamic-class] {token}（{places}{more}）"
                        f"动态拼接前缀在 CSS 里没有 {prefix}* 任何命中（拼错了？）"
                    )
            continue
        if token in css:
            continue
        if token in baseline:
            continue
        failures.append(
            f"FAIL [ds-class-undefined] {token}（{places}{more}）"
            f"className 引用了 CSS 里不存在的类"
        )

    if args.update_baseline:
        for token in sorted(refs):
            if token.endswith("-"):
                continue
            if token in css:
                continue
            pending_baseline.setdefault(token, "存量悬空引用，待清理")
        write_baseline(pending_baseline)
        print(f"baseline 已更新：{len(pending_baseline)} 条 → {BASELINE.relative_to(ROOT).as_posix()}")

    icon_hits = icon_letter_hits()
    for rel, line, reason in icon_hits:
        failures.append(f"FAIL [letter-icon] {rel}:{line} {reason}（用真实图标或纯色块）")

    warnings = [
        f"WARN [baseline-stale] {name} 已无 TSX 引用，可以从 scripts/ui_classes_baseline.json 删掉"
        for name in sorted(baseline)
        if name not in refs
    ]

    for item in failures:
        print(item)
    for item in warnings:
        print(item)

    dynamic = sum(1 for token in refs if token.endswith("-"))
    print(
        f"\nCSS 类 {len(css)} 个；TSX 引用的 ds-* 类 {len(refs)} 个"
        f"（其中动态前缀 {dynamic} 个）；baseline 存量 {len(baseline)} 条；"
        f"扫描 {sum(1 for _ in SRC.rglob('*.tsx'))} 个 tsx / {sum(1 for _ in SRC.rglob('*.css'))} 个 css"
    )

    if failures:
        print(f"\nFAIL · {len(failures)} 项新增违规（baseline 存量不算）")
        return 1
    print("\nPASS · className 全部有 CSS 落点，无首字母图标")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
