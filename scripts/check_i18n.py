#!/usr/bin/env python
"""i18n 门禁（W-001）。

两种模式：

1. **默认**（总是可跑）：中/英文案 key 集合必须一致 —— 中文是唯一事实源，
   英文漏翻就是用户看到中文 English 界面里混着一句中文。
2. `--strict`：额外扫描 `apps/desktop/src/**/*.tsx` 里**硬编码中文**（`src/i18n/` 除外），
   强制所有可见文案走 `t('key')`。等历史文案抽取完成后默认开启。

用法：
    backend/.venv/Scripts/python.exe scripts/check_i18n.py
    backend/.venv/Scripts/python.exe scripts/check_i18n.py --strict
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "apps" / "desktop" / "src"
LOCALES = SRC / "i18n" / "locales"

KEY_LINE = re.compile(r"^\s*'([a-zA-Z0-9_.]+)'\s*:", re.M)
CN_CHAR = re.compile(r"[\u4e00-\u9fa5]")


def keys_of(path: Path) -> list[str]:
    return KEY_LINE.findall(path.read_text(encoding="utf-8"))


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

    strict = "--strict" in sys.argv
    if strict:
        for path in sorted(SRC.rglob("*.tsx")):
            if path.name.endswith(".test.tsx") or SRC / "i18n" in path.parents:
                continue
            for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                stripped = line.strip()
                if stripped.startswith(("//", "*", "/*")):
                    continue
                if CN_CHAR.search(line):
                    rel = path.relative_to(ROOT).as_posix()
                    failures.append(
                        f"FAIL [hardcoded-cn] {rel}:{lineno} {stripped[:48]}"
                        "（请移到 src/i18n/locales/zh-CN.ts 并用 t('key')）"
                    )

    for item in failures:
        print(item)
    if failures:
        print(f"exit code 1  ({len(failures)} 处 / zh {len(zh_set)} keys, en {len(en_set)} keys)")
        return 1

    print(f"PASS · i18n 一致（zh {len(zh_set)} keys / en {len(en_set)} keys{'，无硬编码中文' if strict else ''}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
