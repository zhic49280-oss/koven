#!/usr/bin/env python3
"""设计稿 DOM class 覆盖检查（静态第一遍）。

比较 `docs/ui-redesign/*.html` 里出现的 class 与 `src/ui/**/*.tsx` 里写出的
class。它不能证明 DOM 层级完全一致（React 有条件渲染/循环），但能抓住
“设计稿有一整块，我们根本没渲染”的回归。

基线 `scripts/ui_dom_baseline.json` 记录当前已知缺口；新增缺口 → FAIL。
更新基线：`python scripts/check_ui_dom_parity.py --update`。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DESIGN = ROOT / "docs" / "ui-redesign"
UI = ROOT / "apps" / "desktop" / "src" / "ui"
BASELINE = ROOT / "scripts" / "ui_dom_baseline.json"
PAGES = ("koven-settings", "koven-workspace", "koven-states")
VALID = re.compile(r"^[a-z][a-z0-9-]*$")
CLASS_ATTR = re.compile(r'class="([^"]+)"')
CLASSNAME = re.compile(r"className=(?:\"([^\"]*)\"|\{`([^`]*)`\}|\{'([^']*)'\})")


def design_classes(page: str) -> set[str]:
    text = (DESIGN / f"{page}.html").read_text(encoding="utf-8")
    body = text[text.find("<body") :]
    return {
        token
        for match in CLASS_ATTR.finditer(body)
        for token in match.group(1).split()
        if VALID.match(token)
    }


def code_classes() -> set[str]:
    found: set[str] = set()
    for path in UI.rglob("*.tsx"):
        if path.name.endswith(".test.tsx"):
            continue
        text = path.read_text(encoding="utf-8")
        for match in CLASSNAME.finditer(text):
            raw = next(group for group in match.groups() if group is not None)
            raw = re.sub(r"\$\{[^}]*\}", " ", raw)
            found.update(token for token in raw.split() if VALID.match(token))
    return found


def snapshot() -> dict[str, list[str]]:
    code = code_classes()
    return {page: sorted(design_classes(page) - code) for page in PAGES}


def main() -> int:
    current = snapshot()
    if "--update" in sys.argv:
        BASELINE.write_text(json.dumps(current, indent=2) + "\n", encoding="utf-8")
        total = sum(len(items) for items in current.values())
        print(f"OK 基线已更新：{BASELINE.relative_to(ROOT)}（已知缺口 {total} 个 class）")
        return 0
    if not BASELINE.exists():
        print("FAIL 缺少 scripts/ui_dom_baseline.json；先跑 --update")
        return 1
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    errors: list[str] = []
    for page in PAGES:
        known = set(baseline.get(page, []))
        missing = set(current[page])
        new = sorted(missing - known)
        if new:
            errors.append(f"{page}: 新增未渲染 class {', '.join(new)}")
    if errors:
        print("FAIL 设计稿 DOM 覆盖出现新缺口：")
        for item in errors:
            print("  -", item)
        return 1
    total = sum(len(items) for items in current.values())
    print(f"PASS · 设计稿 class 覆盖（已知缺口 {total}，无新增）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
