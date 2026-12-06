#!/usr/bin/env python3
"""前端分层门禁：新表现层 `src/ui` 必须待在框架里。

规则（任何一条不过 → exit 1）：
1. `src/ui/**` 只能依赖 `@/api`、`@/lib`、`@/stores`、`@/types`、`@/i18n`、`@/ui` 与自身相对路径；
   禁止 `@/components`、`@/electron`、`backend`；
2. `src/stores/**`、`src/api/**` 不得反向依赖 `@/ui`；
3. `src/ui` 不得直接 `fetch(` / `new WebSocket(`（必须走 api 层）；
4. `src/ui` 不得出现旧类名 `ds-` 或旧令牌 `--ds-`。

扫描范围：apps/desktop/src。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "apps" / "desktop" / "src"

IMPORT = re.compile(r"""(?:from\s+|import\s*\(\s*)['"]([^'"]+)['"]""")
FETCH = re.compile(r"\bfetch\s*\(")
WS = re.compile(r"new\s+WebSocket\s*\(")
OLD = re.compile(r"(?<![\w-])(?:--ds-|ds-[a-z])")

UI_ROOTS = ("@/api", "@/lib", "@/stores", "@/types", "@/i18n", "@/ui")
FORBIDDEN_UI = ("@/components/", "@/electron/", "backend/")


def files(base: Path, suffixes: tuple[str, ...]) -> list[Path]:
    return [p for p in base.rglob("*") if p.is_file() and p.suffix in suffixes]


def main() -> int:
    errors: list[str] = []
    for path in files(SRC / "ui", (".ts", ".tsx")):
        rel = path.relative_to(ROOT).as_posix()
        text = path.read_text(encoding="utf-8", errors="ignore")
        for match in IMPORT.finditer(text):
            spec = match.group(1)
            if spec.startswith(FORBIDDEN_UI) or spec.startswith("electron/"):
                errors.append(f"{rel}: 表现层不得 import {spec}")
            elif spec.startswith("@/") and not (
                spec == "@/" or any(spec == root or spec.startswith(root + "/") for root in UI_ROOTS)
            ):
                errors.append(f"{rel}: 表现层 import 越界 {spec}（只允许 api/lib/stores/types/i18n/ui）")
        if FETCH.search(text) or WS.search(text):
            errors.append(f"{rel}: 表现层不得直接 fetch / new WebSocket，走 api 层")
        if OLD.search(text):
            errors.append(f"{rel}: 出现旧类名/旧令牌 ds-*")
    for sub in ("api", "stores"):
        for path in files(SRC / sub, (".ts", ".tsx")):
            rel = path.relative_to(ROOT).as_posix()
            text = path.read_text(encoding="utf-8", errors="ignore")
            if "@/ui" in text:
                errors.append(f"{rel}: {sub} 层不得反向依赖 @/ui")
    if errors:
        print(f"FAIL 前端分层门禁：{len(errors)} 处")
        for item in errors:
            print("  -", item)
        return 1
    print("PASS · 前端分层：ui 只依赖 api/lib/stores/types/i18n，未反向依赖")
    return 0


if __name__ == "__main__":
    sys.exit(main())
