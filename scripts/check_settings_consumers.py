#!/usr/bin/env python
"""设置项消费点门禁：**UI 上能改的键，后端必须有地方读它**。

真机 2026-12-05：设置页写「保存后立即生效」，但 16 个键（streaming / compression /
delegation / terminal / browser / approvals / tools.computer_use / gateway / reasoning_effort）
写进 config.yaml 后运行时一个都不读——用户改了没效果，还以为自己改错了。

判定规则：
- 后端消费点 = 在 `core/ runtime/ harness/ tools/ providers/ integrations/ secrets/
  storage/ api/` 与入口层 `backend/koven/*.py`（`cli.py` / `server_main.py`）里出现
  「读取该键」的证据；`api/system_config.py`（写入校验）、`storage/app_config.py`
  （字段定义）、`storage/layout.py`（YAML 模板）**不算**消费点。
- 证据优先取「完整键名 / `config.<a>.<b>` 链」命中的行，其次才回落到「同文件出现过
  根段名 + 本行读叶子键」的宽松匹配（宽松匹配容易撞到 `listener.port` 这类同名字段）。
- UI 出现 = `apps/desktop/src/components/settings/` 里出现该键的字符串字面量。
- `UI 有 + 后端无` → FAIL（exit 1）；`后端有 + UI 无` → 警告；两边都没有 → 死键。

用法：`python scripts/check_settings_consumers.py [--json]`
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend" / "koven"
UI_SETTINGS = ROOT / "apps" / "desktop" / "src" / "components" / "settings"

#: 这些文件只负责“定义/校验/模板”，不能算消费点。
_NOT_CONSUMERS = {
    BACKEND / "api" / "system_config.py",
    BACKEND / "storage" / "app_config.py",
    BACKEND / "storage" / "layout.py",
}

_SCAN_DIRS = ("core", "runtime", "harness", "tools", "providers", "integrations", "secrets", "api", "storage", "")

#: 上面的 ``""`` = 入口层 ``backend/koven/*.py``：`cli.py` 才是真正把 ``gateway.host`` /
#: ``gateway.port`` 从 config.yaml 读出来交给 ``koven serve`` 的地方，`storage/bootstrap.py`
#: 也直接读 ``config.gateway.host``。只把 `app_config.py` / `layout.py` 这两个定义/模板
#: 文件排除（见 ``_NOT_CONSUMERS``），不整层排除——否则 ``gateway.host`` 永远查不到消费点。

#: 证据行里出现 CJK 基本等于 docstring / 注释（仓库代码没有中文字面量），排在真代码行之后。
_CJK = re.compile(r"[\u4e00-\u9fff]")


def _iter_backend_files():
    for sub in _SCAN_DIRS:
        base = (BACKEND / sub) if sub else BACKEND
        if not base.is_dir():
            continue
        candidates = sorted(base.rglob("*.py")) if sub else sorted(base.glob("*.py"))
        for path in candidates:
            if path in _NOT_CONSUMERS:
                continue
            yield path


def _config_keys() -> list[str]:
    text = (BACKEND / "api" / "system_config.py").read_text(encoding="utf-8")
    return sorted(set(re.findall(r'"([a-z_]+\.[a-z_]+(?:\.[a-z_]+)?)"\s*:\s*FieldSpec', text)))


def _is_prose(line: str) -> bool:
    """中文行基本都是 docstring / 注释（仓库代码里没有中文字面量）：证据优先级最低。"""

    return bool(_CJK.search(line))


def _consumer_evidence(key: str, sources: dict[Path, str]) -> str:
    """返回第一条证据（`file:line`），没有就返回空串。

    两轮扫描，每轮都优先取「真代码行」：

    1. 精确命中：完整键名，或 ``config.<a>.<b>`` / ``.<a>.<b>`` 链；
    2. 宽松命中：本行读叶子键（``.port`` / ``getattr(x, "port")``）且同一文件里出现过
       根段名——容易撞到 ``listener.port`` 这类同名字段，所以永远排在最后。

    只认「第一处命中」会把 ``providers/oauth/service.py`` 的 ``listener.port`` 当成
    ``gateway.port`` 的消费点，也会让一句 docstring 顶掉真正读配置的代码行。
    """

    parts = key.split(".")
    leaf = parts[-1]
    chain = r"\.\s*".join(re.escape(part) for part in parts)
    literal = re.compile(re.escape(key))
    attr_chain = re.compile(rf"\bconfig\.{chain}\b|\.{chain}\b")
    leaf_getattr = re.compile(rf'(?:getattr\([^)]*,\s*"{re.escape(leaf)}"|\.{re.escape(leaf)}\b)')
    root_hint = re.compile(rf"\b{re.escape(parts[0])}\b")

    strict: list[tuple[tuple[bool, int, int], str]] = []
    loose: list[tuple[tuple[bool, int, int], str]] = []
    for index, (path, text) in enumerate(sources.items()):
        relative = path.relative_to(ROOT).as_posix()
        for lineno, line in enumerate(text.splitlines(), 1):
            prose = _is_prose(line)
            if literal.search(line) or attr_chain.search(line):
                strict.append(((prose, index, lineno), f"{relative}:{lineno}"))
            elif leaf_getattr.search(line) and root_hint.search(text):
                loose.append(((prose, index, lineno), f"{relative}:{lineno}"))

    for bucket in (strict, loose):
        if bucket:
            return min(bucket, key=lambda item: item[0])[1]
    return ""


def _ui_uses(key: str) -> bool:
    if not UI_SETTINGS.is_dir():
        return False
    for path in UI_SETTINGS.rglob("*.ts*"):
        if key in path.read_text(encoding="utf-8", errors="ignore"):
            return True
    return False


def main(argv: list[str]) -> int:
    keys = _config_keys()
    if not keys:
        print("✗ 没读到任何可写键：api/system_config.py 的 FieldSpec 注册表结构变了？")
        return 1

    sources = {path: path.read_text(encoding="utf-8", errors="ignore") for path in _iter_backend_files()}

    rows: list[dict[str, object]] = []
    for key in keys:
        evidence = _consumer_evidence(key, sources)
        in_ui = _ui_uses(key)
        if in_ui and evidence:
            verdict = "ok"
        elif in_ui and not evidence:
            verdict = "FAIL: UI 无消费点"
        elif evidence and not in_ui:
            verdict = "warn: 无 UI"
        else:
            verdict = "unused"
        rows.append({"key": key, "ui": in_ui, "backend": bool(evidence), "evidence": evidence, "verdict": verdict})

    if "--json" in argv:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    else:
        print(f"{'key':34s} {'UI':5s} {'backend':8s} evidence / verdict")
        print("-" * 100)
        for row in rows:
            print(
                f"{str(row['key']):34s} {'yes' if row['ui'] else 'no':5s} "
                f"{'yes' if row['backend'] else 'no':8s} "
                f"{row['verdict']} | {row['evidence'] or '-'}"
            )

    fails = [row for row in rows if str(row["verdict"]).startswith("FAIL")]
    warns = [row for row in rows if str(row["verdict"]).startswith("warn")]

    if fails:
        print(f"\n✗ {len(fails)} 个键在 UI 里存在但后端没有读取点：")
        for row in fails:
            print(f"  - {row['key']}")
        print("  修法：接上运行时消费点（计划内功能），或从设置页摘掉该行。")
    if warns:
        print(f"\n⚠ {len(warns)} 个键有后端读取点但设置页没展示：")
        for row in warns:
            print(f"  - {row['key']}")
    if not fails:
        print("\nPASS · 每个可改的键都有真实消费点")

    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
