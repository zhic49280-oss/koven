#!/usr/bin/env python3
"""设计源门禁：`src/ui/design/**` 必须是 `docs/ui-redesign` 的生成产物。

为什么需要：新 UI 的视觉唯一来源是设计稿。手改生成的 CSS 会让实现和稿子悄悄漂移，
下次改稿也发现不了。这里把「设计源文件」和「生成文件」的 sha256 都钉住：

- 设计稿（docs/ui-redesign）变了而生成物没重生成 → FAIL（提示跑同步）；
- 生成物被手改 → FAIL（还原后从设计稿重抽）。

用法：
    python scripts/check_ui_design_source.py
    python scripts/check_ui_design_source.py --update   # 设计稿更新后，重生成并写回清单
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs" / "ui-redesign"
GEN = ROOT / "apps" / "desktop" / "src" / "ui" / "design"
MANIFEST = GEN / "design-source.json"

SOURCE_FILES = (
    "tokens.css",
    "koven-workspace.html",
    "koven-settings.html",
    "koven-states.html",
)
GENERATED_FILES = (
    "tokens.css",
    "workspace.css",
    "settings.css",
    "settings.scoped.css",
    "states.css",
    "states.scoped.css",
)


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def build() -> dict[str, dict[str, str]]:
    return {
        "docs": {name: sha(DOCS / name) for name in SOURCE_FILES},
        "generated": {name: sha(GEN / name) for name in GENERATED_FILES},
    }


def main() -> int:
    if "--update" in sys.argv:
        payload = build()
        MANIFEST.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"OK 设计源清单已更新：{MANIFEST.relative_to(ROOT)}")
        return 0
    if not MANIFEST.exists():
        print("FAIL 缺少 design-source.json；先跑 --update")
        return 1
    recorded = json.loads(MANIFEST.read_text(encoding="utf-8"))
    current = build()
    errors: list[str] = []
    for group in ("docs", "generated"):
        for name, digest in recorded.get(group, {}).items():
            if current[group].get(name) != digest:
                where = "设计稿" if group == "docs" else "生成物"
                errors.append(f"{where} {name} 已变化（sha256 不一致）")
    if errors:
        print("FAIL 新 UI 样式与设计源不一致：")
        for item in errors:
            print("  -", item)
        print("\n设计稿更新：重抽 CSS 后跑 --update；生成物被手改：还原。")
        return 1
    print(f"PASS · 设计源一致（{len(SOURCE_FILES)} 份稿 + {len(GENERATED_FILES)} 份生成物）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
