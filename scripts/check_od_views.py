#!/usr/bin/env python3
"""Dev Swarm Desktop — OD 视觉稿机检门禁

对 OpenDesign 项目根目录下的 od-0X.html 做硬约束检查（不替代人眼，只挡硬红线）。
用法：
  python scripts/check_od_views.py                     # 检查已有视图
  python scripts/check_od_views.py --only od-01        # 只查一张
  python scripts/check_od_views.py --path <html...>    # 检查任意副本
退出码：0 全过；1 有 FAIL；2 无文件。
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

OD_DIR = Path(
    os.environ.get("OD_PROJECT_DIR")
    or Path(os.environ.get("APPDATA", r"C:\Users\35337\AppData\Roaming"))
    / "Open Design/namespaces/release-stable-win/data/projects/dev-swarm-desktop"
    # 外部 OpenDesign 项目目录名属于用户本机数据，未随仓库更名迁移；可用 OD_PROJECT_DIR 覆盖。
)

# 全局红线：任何 OD 视图都不许出现
FORBIDDEN = [
    "个子代理",          # Hermes 宿主横幅
    "批准开干",          # 阻塞审批卡
    "记痛点",            # 手动摩擦按钮
    "Powered by Hermes",
    "Hermes Desktop",
]

# 每张视图必须出现的要素（大小写敏感的业务/组件关键词）
REQUIRED = {
    "od-01": ["Overview", "Board", "Members", "Merge Queue", "Live Activity", "Wave"],
    "od-02": ["Pinned Facts", "Context Anchors", "Evidence", "Fork", "Stale"],
    "od-03": ["Tool Logs", "ownership", "conflict"],
    "od-04": ["Provider", "测试连接", "Reasoning"],
    "od-05": ["权限矩阵", "Skills", "MCP"],
    "od-06": ["添加本地项目", "Provider"],
    "od-07": ["Diff", "回滚"],
}

# 必须用共享资产的视图（禁止自成一套 token）
ASSET_REFS = ["tokens.css", "sprites.js", "ui.js"]
# 右栏宽度契约（至少命中一种写法）
WIDTH_PAT = re.compile(r"(min-width:\s*22rem|min-width:\s*352px)")


def check(path: Path, vid: str) -> list[tuple[str, str, str]]:
    """返回 [(级别, 检查项, 说明)]"""
    res: list[tuple[str, str, str]] = []
    if not path.exists():
        return [("FAIL", "exists", f"文件不存在: {path}")]
    text = path.read_text(encoding="utf-8", errors="replace")
    size = path.stat().st_size
    res.append(("PASS" if size > 8000 else "FAIL", "size", f"{size} bytes (>8000)"))

    for bad in FORBIDDEN:
        hit = bad.lower() in text.lower()
        res.append(("FAIL" if hit else "PASS", f"forbid:{bad}", "命中" if hit else "未出现"))

    for ref in ASSET_REFS:
        res.append(("PASS" if ref in text else "FAIL", f"asset:{ref}", "已引用" if ref in text else "缺失"))

    for kw in REQUIRED.get(vid, []):
        res.append(("PASS" if kw in text else "FAIL", f"need:{kw}", "存在" if kw in text else "缺失"))

    if vid == "od-01":
        res.append(("PASS" if WIDTH_PAT.search(text) else "FAIL", "right:22rem", "右栏宽度契约"))
        n = len(re.findall(r"data-activity\s*=", text))
        res.append(("PASS" if n >= 8 else "FAIL", "sprites", f"data-activity 出现 {n} 次 (>=8)"))
        tabs = [t for t in ("Overview", "Board", "Members") if t in text]
        res.append(("PASS" if len(tabs) == 3 else "FAIL", "tabs:3", f"{tabs}"))
        res.append(("FAIL" if re.search(r">\s*Graph\s*<", text) else "PASS", "no:Graph", "无 Graph 页签"))

    # ---- v2 交互契约（A-002）----
    if vid in ("od-01", "od-02"):
        res.append(("PASS" if 'data-ds="work-strip"' in text else "FAIL", "work-strip", "Work Strip 容器"))
        wr = len(re.findall(r'data-work-role\s*=', text))
        res.append(("PASS" if wr >= 2 else "FAIL", "work-roles", f"工作角色 chip {wr} 个 (>=2)"))
        res.append(("PASS" if 'data-ds="tool-summary"' in text else "FAIL", "tool-summary", "单行工具统计"))
        rows = len(re.findall(r'data-ds="tool-row"', text))
        res.append(("PASS" if rows <= 1 else "FAIL", "tool-rows<=1", f"中栏工具明细 {rows} 条 (<=1)"))
    if vid in ("od-01", "od-02"):
        res.append(("PASS" if 'data-ds="threads"' in text else "FAIL", "threads", "Threads 视图"))
        cards = len(re.findall(r'data-thread-card\s*=', text))
        hops = len(re.findall(r'data-thread-hop', text))
        kinds = len(re.findall(r'data-kind="(?:handoff|question|answer|review_request|review_result|block|unblock|decision|broadcast)"', text))
        res.append(("PASS" if cards >= 1 and hops >= 3 else "FAIL", "thread-chain", f"卡 {cards} / 跳 {hops} (>=3)"))
        res.append(("PASS" if kinds >= 3 else "FAIL", "thread-kinds", f"带 kind 的跳 {kinds} (>=3)"))
    # 所有视图都不得出现宿主版本号/品牌残留（导入源名称如「从本机 Hermes 导入」允许）
    bad_ver = re.search(r"v0\.2\d\.\d", text)
    residues = ("Hermes Desktop", "Powered by Hermes", "Hermes Agent", "hermes-agent")
    bad = bad_ver or any(r.lower() in text.lower() for r in residues)
    res.append(("FAIL" if bad else "PASS", "own-version", "无 Hermes 版本/品牌残留"))
    # 画布必须是 1440×900 单屏（允许 1px 误差），不得横向溢出
    res.append(("PASS" if not re.search(r"width:\s*14\d\dpx", text) or "1440" in text else "FAIL",
                "canvas:1440", "1440 画布"))
    return res


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default=None)
    ap.add_argument("--path", nargs="*", default=None)
    ap.add_argument("--od-dir", default=str(OD_DIR))
    args = ap.parse_args()

    if args.path:
        targets = {Path(p).stem: Path(p) for p in args.path}
    else:
        od = Path(args.od_dir)
        if not od.is_dir():
            print(f"FAIL: 项目目录不存在: {od}", file=sys.stderr)
            return 2
        targets = {f"od-0{i}": od / f"od-0{i}.html" for i in range(1, 8) if (od / f"od-0{i}.html").exists()}
    if args.only:
        targets = {k: v for k, v in targets.items() if k == args.only}
    if not targets:
        print("FAIL: 没有找到任何 od-0X.html（先跑 scripts/sync_od_project.py 并让 worker 生成）", file=sys.stderr)
        return 2

    failed = 0
    for vid, path in sorted(targets.items()):
        rows = check(path, vid)
        bad = [r for r in rows if r[0] == "FAIL"]
        failed += len(bad)
        print(f"\n=== {vid}  {path.name}  {'PASS' if not bad else f'FAIL x{len(bad)}'} ===")
        for lvl, name, note in rows:
            if lvl == "FAIL":
                print(f"  FAIL  {name:22s} {note}")
        if not bad:
            print(f"  PASS  {len(rows)} 项检查全过")
    print(f"\n{'FAIL' if failed else 'PASS'} · {failed} 项不满足")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
