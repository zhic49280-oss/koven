#!/usr/bin/env python3
"""文档引用门禁：``docs/ARCHITECTURE.md`` / ``docs/INSTALL.md`` 指向的文件必须真实存在。

为什么要有它：架构文档一路漂移（`api/schemas.py`、`roles/registry.py` 的
`RoleProfile`、`curated_catalog.py`、`src/api/queries.ts` 全都不存在），
读者照着文档改代码会改到空气里，而且没人会主动发现。这里把「文档里的路径」
当成可执行断言。

规则（**宁可少报，不要误报**）：

- 只认代码片段（反引号内）里以 `backend/` `apps/` `scripts/` `docs/` 开头的路径，
  以及后端短路径（`core/x.py` / `runtime/x.py` / …，补 `backend/koven/` 后校验）；
- 带通配符（`*` `{` `<` `>`）的引用一律跳过——那是模式不是文件；
- 以 `/` 结尾的当目录校验，其余当文件校验；`:123` / `:123-456` 行号后缀先剥掉；
- 符号检查只做「显式写了 `.py` 路径 + 相邻反引号符号」这一种句式，文件里找不到
  该标识符才报；短文件名（如裸 `schemas.py`）不查，避免指错文件。

用法::

    python scripts/check_doc_refs.py          # 有失效引用时打印清单并 exit 1
    python scripts/check_doc_refs.py --root . # 指定仓库根（测试用）
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

DOCS = ("docs/ARCHITECTURE.md", "docs/INSTALL.md")

#: 需要补前缀的短路径：文档里写 `core/x.py` 指的是 `backend/koven/core/x.py`。
SHORT_PREFIXES = (
    "api",
    "config",
    "core",
    "evolution",
    "harness",
    "integrations",
    "providers",
    "roles",
    "runtime",
    "secrets",
    "skills",
    "storage",
    "tools",
)
SHORT_BASE = "backend/koven"

FULL_PREFIXES = ("backend/", "apps/", "scripts/", "docs/")

#: 代码片段：反引号内、不含空白的单段文本。
_SPAN = re.compile(r"`([^`\n]+)`")
#: 路径形态：字母数字 + `_ . / -`，可带行号后缀。
_PATH = re.compile(r"^(?P<path>[A-Za-z0-9_][A-Za-z0-9_./\-]*)(?::\d+(?:-\d+)?)?$")
#: 通配符 / 占位符：不是可校验的文件名。
_WILDCARD = re.compile(r"[*{}<>|]")
#: 「`x/y.py` 的 `symbol`」「`x/y.py` 里的 `symbol()`」「`x/y.py` → `symbol`」。
_SYMBOL = re.compile(r"`([^`\n]+\.py)`\s*(?:里的|中的|的|→)\s*`([A-Za-z_][A-Za-z0-9_]*)(?:\(\))?`")


def resolve(repo: Path, target: str) -> Path | None:
    """把文档里的写法映射到仓库内路径；认不出的返回 ``None``。

    短路径（`core/x.py`）只在**后端模块**语境下补前缀：带 ``.py`` 后缀，或完全不带
    扩展名的模块/目录引用。``runtime/browser.json`` 这类是同名家目录的数据文件，
    不是 `backend/koven/` 下的模块，补前缀只会制造误报。
    """

    if target.startswith(FULL_PREFIXES):
        return repo / target
    head = target.split("/", 1)[0]
    if head not in SHORT_PREFIXES:
        return None
    suffix = Path(target).suffix
    if suffix and suffix != ".py":
        return None
    return repo / SHORT_BASE / target


def _candidates(resolved: Path) -> list[Path]:
    """``x/y`` 既可能是目录，也可能是模块 ``x/y.py``。"""

    return [resolved, resolved.with_name(resolved.name + ".py")]


def path_refs(text: str):
    """产出 ``(lineno, raw_span, resolved)``；只吐本门禁认账的路径引用。"""

    for lineno, line in enumerate(text.splitlines(), 1):
        for match in _SPAN.finditer(line):
            span = match.group(1).strip()
            if _WILDCARD.search(span):
                continue
            parsed = _PATH.match(span)
            if not parsed:
                continue
            target = parsed.group("path").rstrip(".,;:")
            if not target:
                continue
            # 开发机本地目录（`.venv` / `.tmp`）不属于仓库内容，跳过。
            if any(segment.startswith(".") for segment in target.split("/")):
                continue
            yield lineno, span, target


def symbol_refs(text: str):
    """``(lineno, py_path, symbol)``：只取显式写了路径的那类句式。"""

    for lineno, line in enumerate(text.splitlines(), 1):
        for match in _SYMBOL.finditer(line):
            yield lineno, match.group(1).strip(), match.group(2)


def check(repo: Path) -> list[str]:
    problems: list[str] = []

    for doc in DOCS:
        doc_path = repo / doc
        if not doc_path.exists():
            problems.append(f"{doc}: 文档本身不存在")
            continue
        text = doc_path.read_text(encoding="utf-8")
        for lineno, span, target in path_refs(text):
            resolved = resolve(repo, target)
            if resolved is None:
                continue
            if target.endswith("/"):
                if not resolved.is_dir():
                    problems.append(f"{doc}:{lineno} → {span}（目录不存在）")
                continue
            if any(candidate.is_file() or candidate.is_dir() for candidate in _candidates(resolved)):
                continue
            problems.append(f"{doc}:{lineno} → {span}（文件不存在）")

        for lineno, py_path, symbol in symbol_refs(text):
            resolved = resolve(repo, py_path)
            if resolved is None or not resolved.is_file():
                continue  # 路径问题上面已报；符号检查只做尽力而为
            body = resolved.read_text(encoding="utf-8", errors="ignore")
            if not re.search(rf"\b{re.escape(symbol)}\b", body):
                problems.append(f"{doc}:{lineno} → {py_path} 里没有符号 {symbol}")

    return problems


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="文档路径引用门禁（纯 stdlib）")
    parser.add_argument("--root", default="", help="仓库根（默认脚本上一级）")
    args = parser.parse_args(argv)

    repo = Path(args.root).resolve() if args.root else Path(__file__).resolve().parents[1]
    problems = check(repo)

    if problems:
        print(f"✗ {len(problems)} 处文档引用指向不存在的文件/符号：")
        for item in problems:
            print(f"  - {item}")
        print("  修法：改成真实路径/符号；确实要保留的解释性名字就写进正文而不是反引号路径。")
        return 1

    print(f"PASS · {len(DOCS)} 份文档的路径引用都能落地（含显式路径的符号抽查）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
