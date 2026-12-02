#!/usr/bin/env python
"""角色色相一致性门禁：`roles/profiles.py` 的 accent 必须与冻结色表一致。

色表的唯一事实源是 `docs/design/sprite_tokens.md` 的角色表（A-001 用户拍板：
`frontend` 已从 `#e11d48` 改为 `#db2777`）。05 文档为只读基线仍写旧值，
所以用精灵 token 文档对账，而不是对账 05。

用法：
    backend/.venv/Scripts/python.exe scripts/check_role_palette.py
退出码：0 = 一致；1 = 有偏差（打印 role / 期望 / 实际）。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOKENS = ROOT / "docs" / "design" / "sprite_tokens.md"

ROW = re.compile(r"^\|\s*`(?P<role>[a-z]+)`\s*\|[^|]*\|[^|]*\|\s*`(?P<accent>#[0-9a-fA-F]{6})`")


def expected_accents() -> dict[str, str]:
    text = TOKENS.read_text(encoding="utf-8")
    out: dict[str, str] = {}
    for line in text.splitlines():
        m = ROW.match(line)
        if m:
            out.setdefault(m.group("role"), m.group("accent").lower())
    return out


def main() -> int:
    sys.path.insert(0, str(ROOT / "backend"))
    from dev_swarm.roles.profiles import _DEFAULT_PROFILE_DATA  # noqa: PLC0415

    want = expected_accents()
    bad: list[tuple[str, str, str]] = []
    for role, data in _DEFAULT_PROFILE_DATA.items():
        got = str(data.get("accent") or "").lower()
        exp = want.get(role)
        if exp is None:
            print(f"FAIL [missing-table-row] role={role} 在 sprite_tokens.md 角色表中没有对应行")
            return 1
        if got != exp:
            bad.append((role, exp, got))

    for role, exp, got in bad:
        print(f"FAIL [accent-mismatch] {role}: expected {exp}, got {got}")

    if bad:
        print(f"exit code 1  ({len(bad)} mismatch of {len(_DEFAULT_PROFILE_DATA)} roles)")
        return 1

    print(f"PASS · {len(_DEFAULT_PROFILE_DATA)} 角色 accent 与 sprite_tokens.md 一致")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
