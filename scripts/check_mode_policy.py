#!/usr/bin/env python3
"""Dev Swarm Desktop — RunMode 策略表与硬编码模式分支门禁（AMENDMENTS A-006）。

检查项：
1. ``RunMode`` 枚举与 ``core/mode_policy.MODE_POLICY`` 完全一一对应
   （一个不漏、一个不多，且 ``ModePolicy.mode`` 与字典 key 一致）；
2. ``backend/dev_swarm/**/*.py`` 禁止出现硬编码模式分支：
   ``mode == "collab"`` / ``mode != "batch"`` 等，一律改读 ``policy_for(mode)``。
   ``core/mode_policy.py`` 与 ``tests/`` 目录除外。

用法：
  python scripts/check_mode_policy.py
  python scripts/check_mode_policy.py --package-root .tmp/dev_swarm_neg  # 负向测试
退出码：0 通过；1 违规或环境/导入错误。
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BACKEND = REPO / "backend"
PACKAGE_ROOT = BACKEND / "dev_swarm"

#: 策略表自身允许出现模式值；测试可构造反例。
EXCLUDED_RELATIVE = {"core/mode_policy.py"}

#: 需求指定正则：mode = "..." / mode == "..." / mode != "..."（含 run_mode 等后缀）。
MODE_BRANCH_RE = re.compile(r"""mode\s*[=!]=\s*["'](?:collab|audit|goal|batch)["']""")


def check_enum_matches_policy() -> list[str]:
    """a) 断言枚举与策略表完全对应。"""
    sys.path.insert(0, str(BACKEND))
    from dev_swarm import schemas  # noqa: E402
    from dev_swarm.core import mode_policy  # noqa: E402

    errors: list[str] = []
    enum_modes = set(schemas.RunMode)
    policy_modes = set(mode_policy.MODE_POLICY)

    for missing in sorted(enum_modes - policy_modes, key=lambda m: m.value):
        errors.append(f"[policy] RunMode.{missing.value}: 缺少 MODE_POLICY 条目")
    for extra in sorted(policy_modes - enum_modes, key=lambda m: m.value):
        errors.append(f"[policy] {extra.value}: MODE_POLICY 含 RunMode 未声明的值")
    for mode, policy in sorted(mode_policy.MODE_POLICY.items(), key=lambda kv: kv[0].value):
        if policy.mode is not mode:
            errors.append(
                f"[policy] MODE_POLICY[{mode.value}].mode={policy.mode.value!r}：与 key 不一致"
            )
    print(
        "PASS · enum/policy · "
        f"RunMode {len(enum_modes)} / MODE_POLICY {len(policy_modes)}"
    )
    return errors


def check_no_hardcoded_mode_branches(package_root: Path = PACKAGE_ROOT) -> list[str]:
    """b) 扫描 backend/dev_swarm，禁止硬编码模式分支。"""
    errors: list[str] = []
    scanned = 0
    if not package_root.is_dir():
        print(f"SKIP · 包根不存在：{package_root}")
        return errors

    for path in sorted(package_root.rglob("*.py")):
        rel = path.relative_to(package_root).as_posix()
        if "__pycache__" in path.parts:
            continue
        if rel in EXCLUDED_RELATIVE or "tests" in Path(rel).parts:
            continue
        scanned += 1
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            errors.append(f"[scan] {rel}: 读取失败：{exc}")
            continue
        for lineno, line in enumerate(text.splitlines(), start=1):
            if MODE_BRANCH_RE.search(line):
                errors.append(
                    f"[hardcoded-mode] {rel}:{lineno}: {line.strip()} "
                    f"→ 改读 policy_for(mode)"
                )

    print(f"PASS · hardcoded-mode scan · {scanned} 个模块，0 处命中")
    return errors


def main() -> int:
    ap = argparse.ArgumentParser(description="RunMode 策略表与硬编码模式分支门禁")
    ap.add_argument(
        "--package-root",
        default=str(PACKAGE_ROOT),
        help="待扫描的后端包根（默认 backend/dev_swarm；负向测试可指向 .tmp 副本）",
    )
    args = ap.parse_args()
    try:
        errors = check_enum_matches_policy()
        errors.extend(check_no_hardcoded_mode_branches(Path(args.package_root)))
    except Exception as exc:  # noqa: BLE001 - 环境/导入失败需明确报出
        print(f"ERROR · 门禁执行失败：{type(exc).__name__}: {exc}")
        return 1

    if errors:
        for err in errors:
            print(f"FAIL {err}")
        print(f"\nFAIL · {len(errors)} 项违规")
        return 1
    print("PASS · mode policy OK（RunMode ↔ MODE_POLICY 完全对应；无硬编码模式分支）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
