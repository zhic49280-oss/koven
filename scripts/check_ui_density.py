#!/usr/bin/env python3
"""UI 密度门禁（P4-04b / docs/design/UI_SPEC.md §6）。

只挡「网页式排版」这类硬红线，不替代人眼：

1. **FAIL** 组件 CSS 里的裸 `font-size: <n>px` —— 必须走 `var(--fs-*)`；
2. **FAIL** 组件 CSS 里的硬编码 hex 颜色 —— 状态色必须走 `var(--st-*)`；
3. **WARN** 卡片选择器的 padding 任一分量 ≥ 20px（网页留白会把一屏压成半屏）；
4. 打印统计：字号种类数 / 卡片数 / 状态色令牌使用数。

扫描范围：`apps/desktop/src/index.css` 与 `apps/desktop/src/components/**/*.css`（含 `components/team/**`，
右栏 372px 是用户觉得最丑的一块，必须参与判定）。
排除：`theme/*.css`（令牌事实源本身含 px 与 hex）。

行号必须是真实行号：删注释时保留换行（注释字符换成空格），否则报错位置会和编辑器差几十行。

用法：
    backend/.venv/Scripts/python.exe scripts/check_ui_density.py
退出码：0 = 无 FAIL（WARN 允许）；1 = 有 FAIL。
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "apps" / "desktop" / "src"

#: 卡片选择器（UI_SPEC §3 / UI 重写后）：这些规则的 padding 不允许 ≥ 20px。
#: `ds-*` 是重写前的旧壳；新界面统一 `kv-*`，两套都留一份，避免新增卡片逃过检查。
CARD_SELECTORS = (
    ".ds-project",
    ".ds-session-item",
    ".ds-msg-body",
    ".ds-toolsum",
    ".ds-tool-card",
    ".ds-wave-card",
    ".ds-section",
    ".ds-empty",
    ".ds-onb-card",
    ".ds-onb-step",
    ".ds-settings-entry",
    ".ds-newdialog",
    ".kv-msg",
    ".kv-thread",
    ".kv-decision",
    ".kv-closure",
    ".kv-card",
    ".kv-studio__kcard",
    ".kv-studio__rail-card",
    ".kv-studio__sess",
    ".kv-solo-empty",
    ".kv-composer",
)

FONT_SIZE = re.compile(r"font-size\s*:\s*([^;]+);")
HEX = re.compile(r"#[0-9a-fA-F]{3,8}\b")
FS_VAR = re.compile(r"var\(--fs-[a-z0-9-]+\)")
ST_VAR = re.compile(r"var\(--st-[a-z-]+\)")
RULE = re.compile(r"([^{}]+)\{([^{}]*)\}")
PADDING = re.compile(r"padding(?:-(?:top|right|bottom|left))?\s*:\s*([^;]+);")


def scanned_files() -> list[Path]:
    files: list[Path] = []
    index = SRC / "index.css"
    if index.exists():
        files.append(index)
    for path in sorted((SRC / "components").rglob("*.css")):
        files.append(path)
    return files


def strip_comments(text: str) -> str:
    """删注释但**保留换行**：注释内容换成空格，换行原样留下。

    旧实现 `re.sub(r"/\\*.*?\\*/", "", ...)` 会把整段注释连换行一起删掉，
    之后 `text.count("\\n", 0, pos)` 算出的行号比真实行号小（settings.css:232 → :206），
    报错位置对不上，修的时候会找错地方。
    """

    def blank(match: re.Match[str]) -> str:
        return "".join("\n" if char == "\n" else " " for char in match.group(0))

    return re.sub(r"/\*.*?\*/", blank, text, flags=re.S)


def main() -> int:
    failures: list[str] = []
    warnings: list[str] = []
    sizes: set[str] = set()
    statuses: set[str] = set()
    cards = 0
    decls = 0

    for path in scanned_files():
        rel = path.relative_to(ROOT).as_posix()
        text = strip_comments(path.read_text(encoding="utf-8", errors="replace"))

        for match in FONT_SIZE.finditer(text):
            value = match.group(1).strip()
            decls += 1
            if FS_VAR.search(value):
                sizes.update(FS_VAR.findall(value))
                continue
            if re.fullmatch(r"(inherit|initial|unset|1rem|0)", value):
                continue
            line = text.count("\n", 0, match.start()) + 1
            failures.append(f"FAIL [bare-font-size] {rel}:{line} font-size: {value}（改用 var(--fs-*)）")

        for match in HEX.finditer(text):
            line = text.count("\n", 0, match.start()) + 1
            failures.append(f"FAIL [hardcoded-hex] {rel}:{line} {match.group(0)}（用 var(--ds-*) / var(--st-*)）")

        for match in RULE.finditer(text):
            selector = " ".join(match.group(1).split())
            body = match.group(2)
            statuses.update(ST_VAR.findall(body))
            if not any(card in selector for card in CARD_SELECTORS):
                continue
            cards += 1
            for pad in PADDING.finditer(body):
                values = re.findall(r"([0-9.]+)px", pad.group(1))
                big = [v for v in values if float(v) >= 20]
                if big:
                    line = text.count("\n", 0, match.start(2) + pad.start()) + 1
                    warnings.append(
                        f"WARN [card-padding] {rel}:{line} {selector} padding: {pad.group(1).strip()}"
                        f"（>=20px 是网页留白）"
                    )

    for item in failures:
        print(item)
    for item in warnings:
        print(item)

    # UI_SPEC §6 三层阈值：截图里必须看得出层次，否则等于没做。
    if len(sizes) < 3:
        failures.append(f"FAIL [too-few-font-sizes] 只有 {len(sizes)} 种字号（≥3）")
    if len(statuses) < 4:
        failures.append(f"FAIL [too-few-status-colors] 只有 {len(statuses)} 个状态色令牌（≥4）")
    if cards < 6:
        failures.append(f"FAIL [too-few-cards] 只有 {cards} 条卡片规则（≥6）")

    print(f"\n字号种类 {len(sizes)} 种：{', '.join(sorted(sizes))}")
    print(f"卡片规则 {cards} 条；status 令牌 {len(statuses)} 个：{', '.join(sorted(statuses))}")
    print(f"font-size 声明 {decls} 条；扫描 {len(scanned_files())} 个 CSS 文件")

    if failures:
        print(f"\nFAIL · {len(failures)} 项不满足（WARN {len(warnings)} 项）")
        return 1
    print(f"\nPASS · 无裸字号 / 无硬编码 hex（WARN {len(warnings)} 项）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
