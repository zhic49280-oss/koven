#!/usr/bin/env python3
"""Dev Swarm Desktop — OpenDesign 项目同步器（仓库 → OpenDesign 项目目录）

把仓库内的「唯一事实源」推到 OpenDesign 项目，避免两处各写一份而漂移：
  docs/design/od/tokens.css          -> <OD>/tokens.css
  docs/design/od/ui.js               -> <OD>/ui.js
  docs/design/sprite_preview/sprite_data.js -> <OD>/sprites.js
  docs/design/0[2-5]_*.md            -> <OD>/brief/

用法：
  python scripts/sync_od_project.py            # 同步
  python scripts/sync_od_project.py --check    # 只比对不写入，不一致退出码 1

铁律：任何 OD 视图生成前必须先跑本脚本；禁止直接手改 OpenDesign 项目里的
tokens.css / ui.js / sprites.js（下次同步会被覆盖）。
"""
from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
OD_DEFAULT = Path(
    os.environ.get("OD_PROJECT_DIR")
    or Path(os.environ.get("APPDATA", r"C:\Users\35337\AppData\Roaming"))
    / "Open Design/namespaces/release-stable-win/data/projects/dev-swarm-desktop"
    # 外部 OpenDesign 项目目录名属于用户本机数据，未随仓库更名迁移；可用 OD_PROJECT_DIR 覆盖。
)

PAIRS = [
    (REPO / "docs/design/od/tokens.css", "tokens.css"),
    (REPO / "docs/design/od/ui.js", "ui.js"),
    (REPO / "docs/design/sprite_preview/sprite_data.js", "sprites.js"),
]
BRIEFS = [
    ("docs/design/02_multi_session_anti_hallucination.md", "brief/02_antihallucination.md"),
    ("docs/design/03_desktop_ui_ux_design.md", "brief/03_ui.md"),
    ("docs/design/04_review_and_decisions.md", "brief/04_decisions.md"),
    ("docs/design/05_master_implementation_plan.md", "brief/05_plan.md"),
]


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="只比对，不写入")
    ap.add_argument("--od-dir", default=str(OD_DEFAULT))
    args = ap.parse_args()

    od = Path(args.od_dir)
    if not od.is_dir():
        print(f"FAIL: OpenDesign 项目目录不存在: {od}", file=sys.stderr)
        return 2

    plan = [(str(src), dst) for src, dst in PAIRS] + [(str(REPO / s), d) for s, d in BRIEFS]
    missing = [s for s, _ in plan if not Path(s).exists()]
    if missing:
        print("FAIL: 源文件缺失:\n  " + "\n  ".join(missing), file=sys.stderr)
        return 2

    drift = []
    for src, rel in plan:
        s, d = Path(src), od / rel
        same = d.exists() and sha(s) == sha(d)
        if args.check:
            print(("OK   " if same else "DRIFT") + f"  {rel:38s} {s.name}")
            if not same:
                drift.append(rel)
        else:
            d.parent.mkdir(parents=True, exist_ok=True)
            if d.exists():
                # Windows 上从只读源拷过来的文件会带只读属性，覆盖前先解除
                os.chmod(d, 0o666)
            shutil.copyfile(s, d)
            print(f"SYNC {rel:38s} <- {s.relative_to(REPO)}")

    if args.check and drift:
        print(f"\nFAIL: {len(drift)} 个文件与仓库不一致: {', '.join(drift)}", file=sys.stderr)
        return 1
    print("\nOK: OpenDesign 项目与仓库一致" if args.check else "\nOK: 同步完成")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
