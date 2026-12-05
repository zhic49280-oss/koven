#!/usr/bin/env python3
"""设计系统规格页门禁：``docs/design/design-system.html`` 必须与真实令牌一致。

为什么要有它：规格页是**离线单文件**，不能 ``@import`` 令牌，只能把
``theme/tokens.css`` 与 ``theme/scale.css`` 的 ``:root`` 块逐值内嵌一份。内嵌就有漂移风险——
有人改了 ``--ds-accent``，规格页还印着旧色；或者规格页自己发明一个不存在的令牌，
组件照抄就写进空气里。这里把「页面里的令牌」当成可执行断言。

规则（任何一条不过 → exit 1）：

1. **逐值同步**：页面内嵌的 ``:root`` 块与源文件的同名声明必须逐字相等（多一个/少一个/值不同都报）；
2. **不许悬空**：页面里每个 ``var(--x)`` 都必须在 ``tokens.css`` / ``scale.css`` 里有声明；
3. **不许自造色**：``<style>`` 的令牌块之外、以及 ``style="..."`` 属性里，不得出现 hex 色值
   （展示用的色值文字是 ``<code>`` 里的正文，不算样式，允许）；
4. **不许外链**：不出现 ``http(s)://``、``<script src>``、``<link>``、``<img src>``——页面必须能脱网打开；
5. **文档里的新令牌必须真的存在**：页尾「本次新增令牌」清单里列的每个名字，都要在 ``scale.css`` 里。

用法::

    python scripts/check_design_system.py
    python scripts/check_design_system.py --root .     # 测试用

退出码：0 = 一致；1 = 有漂移。
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

TOKENS_CSS = Path("apps/desktop/src/theme/tokens.css")
SCALE_CSS = Path("apps/desktop/src/theme/scale.css")
PAGE = Path("docs/design/design-system.html")

DECL = re.compile(r"(--[a-z0-9-]+)\s*:\s*([^;{}]+);")
ROOT_OPEN = re.compile(r"^:root\s*\{", re.M)
# 只认 var(--x) 的完整形态；`var(--ds-*)` 是文档里的通配写法，不是引用。
VAR_REF = re.compile(r"var\(\s*(--[a-z0-9-]+)\s*\)")
HEX = re.compile(r"#[0-9a-fA-F]{3,8}\b")
STYLE_ATTR = re.compile(r'style="([^"]*)"')
EXTERNAL = re.compile(r"(?:https?:)?//|@import\s+(?:url\()?[\'\"]|<link\b|<script\b[^>]*\bsrc=|<img\b[^>]*\bsrc=")
NEW_TOKEN_ROW = re.compile(r"本次新增令牌（[^）]*）")


def root_block(text: str) -> str:
    """第一个**行首** ``:root {`` 到配对 ``}``。行首才算规则，注释里的 `:root` 不算。"""
    m = ROOT_OPEN.search(text)
    if not m:
        raise ValueError("找不到 :root 规则")
    depth = 0
    for i in range(m.end() - 1, len(text)):
        ch = text[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[m.start(): i + 1]
    raise ValueError(":root 未闭合")


def declarations(block: str) -> dict[str, str]:
    return {k: " ".join(v.split()) for k, v in DECL.findall(block)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=".", help="仓库根（默认当前目录）")
    args = ap.parse_args()
    root = Path(args.root)

    try:
        page = (root / PAGE).read_text(encoding="utf-8")
        tok_src = (root / TOKENS_CSS).read_text(encoding="utf-8")
        sc_src = (root / SCALE_CSS).read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        print(f"FAIL 缺文件：{exc.filename}", file=sys.stderr)
        return 1

    tok_dec = declarations(root_block(tok_src))
    sc_dec = declarations(root_block(sc_src))
    known = {**sc_dec, **tok_dec}
    errors: list[str] = []

    # --- 1. 逐值同步 -------------------------------------------------------
    # 页面里内嵌了两份 :root（tokens 在前、scale 在后），按出现顺序切出来。
    blocks = [root_block(page[i:]) for i in (m.start() for m in ROOT_OPEN.finditer(page))]
    if len(blocks) < 2:
        print(f"FAIL 页面里只找到 {len(blocks)} 个 :root 块（应有 tokens + scale 两份）", file=sys.stderr)
        return 1
    page_dec = {}
    for blk in blocks[:2]:
        page_dec.update(declarations(blk))

    for name, value in {**tok_dec, **sc_dec}.items():
        if name not in page_dec:
            errors.append(f"页面缺令牌 {name}（源值 {value}）")
        elif page_dec[name] != value:
            errors.append(f"令牌值漂移 {name}：源 {value} ≠ 页面 {page_dec[name]}")
    for name in page_dec:
        if name not in known:
            errors.append(f"页面自造令牌 {name}（源文件里没有）")

    style_blocks_raw = re.findall(r"<style>(.*?)</style>", page, re.S)

    # --- 2. 不许悬空 -------------------------------------------------------
    # 页面自己的 <style> 里可以定义组件局部变量（[data-st] 派的 --s / --s-soft 之类），
    # 这些不算“引用外部令牌”，只要在页面内声明过就合法。
    local = set()
    for blk in style_blocks_raw:
        local.update(re.findall(r"(--[a-z0-9-]+)\s*:", blk))
    known |= {n: "(page-local)" for n in local}
    dangling = sorted({n for n in VAR_REF.findall(page) if n not in known})
    for name in dangling:
        errors.append(f"var({name}) 在 tokens.css / scale.css 里没有声明")

    # --- 3. 样式里不许出现 hex ---------------------------------------------
    css_only = "\n".join(style_blocks_raw)
    for blk in blocks[:2]:                      # 令牌块本身当然有 hex，剔掉
        css_only = css_only.replace(blk, "")
    bad_css = HEX.findall(css_only)
    if bad_css:
        errors.append(f"<style> 里出现硬编码色值：{sorted(set(bad_css))[:5]}")
    for attr in STYLE_ATTR.findall(page):
        bad = HEX.findall(attr)
        if bad:
            errors.append(f'style="{attr[:48]}…" 里出现硬编码色值 {sorted(set(bad))}')

    # --- 4. 不许外链 -------------------------------------------------------
    stripped = re.sub(r"<!--.*?-->", "", page, flags=re.S)
    for hit in set(EXTERNAL.findall(stripped)):
        errors.append(f"页面引用了外部资源 / 内联 import：{hit!r} —— 必须离线可开")

    # --- 5. 文档列的新令牌必须存在 -----------------------------------------
    m = NEW_TOKEN_ROW.search(page)
    if not m:
        errors.append("找不到「本次新增令牌」清单（页尾 note）")
    else:
        end = page.find("</div>", m.end())
        tail = page[m.end(): end if end > 0 else m.end() + 1600]
        listed = re.findall(r"<code>(--[a-z0-9-]+)</code>", tail)
        if not listed:
            errors.append("「本次新增令牌」清单里没解析到任何 <code>--x</code>")
        for name in listed:
            if name not in sc_dec:
                errors.append(f"文档把 {name} 列为新增令牌，但 scale.css 里没有")
            if name not in page_dec:
                errors.append(f"文档把 {name} 列为新增令牌，但页面内嵌块里没有")

    if errors:
        print(f"FAIL docs/design/design-system.html 与令牌源不一致（{len(errors)} 处）：", file=sys.stderr)
        for e in errors:
            print(f"  - {e}", file=sys.stderr)
        print("\n改令牌后请同步重跑规格页生成并更新 design-system.png。", file=sys.stderr)
        return 1

    print(
        f"OK 规格页与令牌一致：{len(page_dec)} 个令牌逐值同步，"
        f"{len(dangling)} 处悬空引用，0 处硬编码色值，0 处外链"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
