#!/usr/bin/env python3
"""跨文件重复选择器门禁（.hermes/plans/2026-12-05-dialogue-extensions-ui.md §I.2）。

审计发现 `index.css` 在 `main.tsx` 里最后加载，和 `team.css` / `settings.css` /
`evolution.css` / `extensions.css` 各写了一份同名类：同权重下后加载的胜出，
`team.css` 里那版更贴设计稿的样式**静默失效**（.hermes/audit/2026-12-05-ui-audit.md §4.1）。

本脚本按**类**判定（不是按整条选择器字符串）：
同一个 `ds-*` 类在两个及以上 CSS 文件里被写成某条规则的**主语**
（选择器最后一个复合选择器里出现的类，例如 `.ds-team-panel .ds-roster-tile`
的主语是 `.ds-roster-tile`）——就算一次重复定义。
`.ds-roster-status.ds-activity-blocked` 这种复合主语里的每个类都单独算。

当前**只报 WARN 不 FAIL**：存量是已知技术债，清理属另一批；先把完整清单打出来，
等清干净再把 `--strict` 接进 CI 就能拦住新增。

扫描：`apps/desktop/src/index.css` 与组件样式
（`components/settings/settings.css`、`components/settings/extensions.css`、
`components/team/team.css`、`components/evolution/evolution.css`、
`components/chat/composer.css`）。
不扫 `theme/*.css`：令牌事实源只有一个，不属于「跨文件重复定义」。

用法：
    python scripts/check_css_dupes.py
    python scripts/check_css_dupes.py --strict    # 清完存量后接 CI 用：WARN 转 FAIL
退出码：0 = 无重复（或非 strict 模式下只有 WARN）；1 = strict 且有重复。
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "apps" / "desktop" / "src"

#: 实际会被打包加载的样式文件；相对 SRC。新增组件样式表时加到这里。
SCANNED = (
    "index.css",
    "components/settings/settings.css",
    "components/settings/extensions.css",
    "components/team/team.css",
    "components/evolution/evolution.css",
    "components/chat/composer.css",
)

CSS_CLASS = re.compile(r"\.(-?[_a-zA-Z][-_a-zA-Z0-9]*)")

#: 审计 §4.1 已经登记过的 9 个同名类：打印时打标，便于对照清单逐条核销。
KNOWN_DEBT = frozenset(
    {
        "ds-drawer-body",
        "ds-drawer-head",
        "ds-drawer-title",
        "ds-roster",
        "ds-roster-name",
        "ds-roster-tile",
        "ds-run-summary",
        "ds-sec-label",
        "ds-section",
    }
)


def strip_comments(text: str) -> str:
    """删注释、保留换行：行号必须是真实行号，别让人照着错行去改样式。"""

    def blank(match: re.Match[str]) -> str:
        return "".join("\n" if char == "\n" else " " for char in match.group(0))

    return re.sub(r"/\*.*?\*/", blank, text, flags=re.S)


def iter_rules(text: str):
    """产出 (选择器, 行号)：块前那段；@ 规则内部也照收（媒体查询里的定义同样会覆盖）。"""
    line = 1
    start = 1
    buf = ""
    for char in text:
        if char == "\n":
            line += 1
        if char == "{":
            prelude = " ".join(buf.split())
            if prelude and not prelude.startswith("@"):
                yield prelude, start
            buf = ""
            start = line
        elif char in "}":
            buf = ""
            start = line
        elif char == ";":
            if buf.strip().startswith("@"):
                buf = ""
            start = line
        else:
            buf += char


def subject_classes(selector: str) -> set[str]:
    """选择器主语（最后一个复合选择器）里出现的类名。"""
    classes: set[str] = set()
    for part in selector.split(","):
        compounds = [token for token in re.split(r"\s+", part.strip()) if token]
        if not compounds:
            continue
        classes.update(CSS_CLASS.findall(compounds[-1]))
    return classes


def collect() -> dict[str, dict[str, list[int]]]:
    """{类名: {文件: [行号...]}}，按主语类统计。"""
    found: dict[str, dict[str, list[int]]] = {}
    for rel in SCANNED:
        path = SRC / rel
        if not path.is_file():
            continue
        text = strip_comments(path.read_text(encoding="utf-8", errors="replace"))
        for selector, line in iter_rules(text):
            for cls in subject_classes(selector):
                if not cls.startswith("ds-"):
                    continue
                per_file = found.setdefault(cls, {}).setdefault(rel, [])
                if line not in per_file:
                    per_file.append(line)
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description="跨文件重复选择器门禁")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="把 WARN 当 FAIL（存量清干净后接 CI 用）",
    )
    args = parser.parse_args()

    found = collect()
    dupes = {cls: files for cls, files in found.items() if len(files) > 1}
    known = [cls for cls in dupes if cls in KNOWN_DEBT]
    fresh = [cls for cls in dupes if cls not in KNOWN_DEBT]

    for cls in sorted(dupes):
        files = dupes[cls]
        places = "  ↔  ".join(
            f"{rel}:{','.join(str(line) for line in lines)}" for rel, lines in sorted(files.items())
        )
        tag = "（审计 §4.1 已登记）" if cls in KNOWN_DEBT else "（本门禁新发现）"
        print(f"WARN [css-dupe] .{cls}  {places}  {tag}")

    scanned = sum(1 for rel in SCANNED if (SRC / rel).is_file())
    print(
        f"\n扫描 {scanned} 个 CSS 文件；ds-* 主语类 {len(found)} 个；"
        f"跨文件重复 {len(dupes)} 个（审计已登记 {len(known)} 个 / 新发现 {len(fresh)} 个）"
    )
    if not dupes:
        print("\nPASS · 无跨文件重复类")
        return 0
    if args.strict:
        print(f"\nFAIL · {len(dupes)} 个类在多份 CSS 里重复定义（清理后从清单消失）")
        return 1
    print("\nWARN · 上述重复是已知存量（index.css 后加载会压死 team.css）；清理属另一批")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
