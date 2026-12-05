#!/usr/bin/env python3
"""资源目录门禁：图标文件名必须等于后端 catalog 的 logo_id，且同一品牌只有一张图。

规则（docs/ARCHITECTURE 资源目录一节的可执行版本）：

a. ``apps/desktop/src/assets/providers/`` 里每个文件名的 stem 必须是
   ``backend/koven/providers/catalog.py`` 的 catalog id，或在 :data:`ALLOWED_ALIASES`
   白名单里（白名单只用于确实无法放进 catalog 的历史资源，新增必须写理由）；
b. 没有任何两个文件内容相同（md5）——同品牌国内/国际站、``openai`` / ``openai-image``
   这类复制出来的第二份图会在这里变红；跨 ``assets/tools`` 的副本也算；
c. 每个 catalog id 要么在 ``assets/providers`` 有图，要么在生成的
   ``PROVIDER_MONOGRAMS`` 里显式豁免（不许静默缺图）；
d. ``providerIcons.ts`` 里生成的 ``PROVIDER_LOGO_ALIAS`` 必须与 catalog 的
   ``logo_id`` 完全一致，monogram 只能覆盖真正缺图的 id —— 防止有人再手写一层映射；
e. ``apps/desktop/src/assets/roles/`` 里每个文件名的 stem 必须是 ``RoleId``
   （唯一事实源：``types/swarm.ts`` 的 ``ROLE_IDS``）或 ``all``，且只允许非空
   ``.svg``；反过来每个 RoleId + ``all`` 都必须有图——缺一份就是构建期
   ``?raw`` import 直接炸，不能静默少一个头像。

用法::

    python scripts/check_assets.py          # 失败时打印清单并 exit 1
"""

from __future__ import annotations

import hashlib
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
ASSETS = ROOT / "apps" / "desktop" / "src" / "assets"
PROVIDERS = ASSETS / "providers"
TOOLS = ASSETS / "tools"
ROLES = ASSETS / "roles"
SWARM_TYPES = ROOT / "apps" / "desktop" / "src" / "types" / "swarm.ts"
INDEX = ROOT / "apps" / "desktop" / "src" / "components" / "settings" / "providerIcons.ts"

#: 允许存在、但不是 catalog id 的图标 stem。留空是目标状态：新资源先加进 catalog。
ALLOWED_ALIASES: frozenset[str] = frozenset()

IMAGE_SUFFIXES = (".png", ".ico", ".jpg", ".jpeg", ".svg")


def load_catalog():
    sys.path.insert(0, str(BACKEND))
    from koven.providers.catalog import build_catalog  # noqa: PLC0415 - 需要先补 sys.path

    return build_catalog()


def image_files(directory: Path) -> dict[str, Path]:
    """stem → path（同 stem 多后缀本身也是错误，单独报）。"""
    out: dict[str, Path] = {}
    for path in sorted(directory.iterdir()):
        if path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES:
            out[path.stem] = path
    return out


def md5_of(path: Path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest()


def parse_generated(index_text: str) -> tuple[dict[str, str], set[str]]:
    """从生成的 providerIcons.ts 里读 ALIAS 与 monogram 键（只读生成结果，不读手写清单）。"""
    alias_block = re.search(
        r'PROVIDER_LOGO_ALIAS\s*:\s*Record<[^>]*>\s*=\s*\{(?P<body>.*?)\n\}', index_text, re.S
    )
    aliases: dict[str, str] = {}
    if alias_block is not None:
        for key, value in re.findall(r'"([^"]+)"\s*:\s*"([^"]+)"', alias_block.group("body")):
            aliases[key] = value
    mono_block = re.search(
        r'PROVIDER_MONOGRAMS\s*:\s*Record<[^>]*>\s*=\s*\{(?P<body>.*?)\n\}', index_text, re.S
    )
    monograms: set[str] = set()
    if mono_block is not None:
        for key in re.findall(r'"([^"]+)"\s*:\s*\{\s*text:', mono_block.group("body")):
            monograms.add(key)
    return aliases, monograms


def load_role_ids() -> list[str]:
    """RoleId 的唯一事实源是前端 ``types/swarm.ts`` 的 ``ROLE_IDS``（按文本读，不重复抄一份）。"""
    if not SWARM_TYPES.is_file():
        return []
    text = SWARM_TYPES.read_text(encoding="utf-8")
    block = re.search(r"export const ROLE_IDS\s*=\s*\[(?P<body>.*?)\]", text, re.S)
    if block is None:
        return []
    return re.findall(r"'([a-z0-9_-]+)'", block.group("body"))


def main() -> int:
    errors: list[str] = []
    entries = load_catalog()
    catalog_ids = {entry.id for entry in entries}
    logo_ids = {entry.logo_id for entry in entries}

    if not INDEX.is_file():
        print(f"✗ 缺少生成的图标索引：{INDEX.relative_to(ROOT)}")
        return 1
    aliases, monograms = parse_generated(INDEX.read_text(encoding="utf-8"))

    provider_files = image_files(PROVIDERS)
    tool_files = image_files(TOOLS) if TOOLS.is_dir() else {}

    # (a) 文件名必须是有出处的 id
    for stem in sorted(provider_files):
        if stem not in catalog_ids and stem not in ALLOWED_ALIASES:
            errors.append(f"[a] 图标 {stem!r} 不是 catalog id（也不在白名单）")

    # 同一 id 两份不同后缀（foo.png + foo.ico）= 同一个图两个文件
    stems: dict[str, list[str]] = {}
    for path in sorted(PROVIDERS.iterdir()):
        if path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES:
            stems.setdefault(path.stem, []).append(path.name)
    for stem, names in sorted(stems.items()):
        if len(names) > 1:
            errors.append(f"[a] 同一个 id 有多个图标文件：{', '.join(sorted(names))}")

    # (b) md5 去重：providers 内部 + providers 与 tools 交叉
    seen: dict[str, list[str]] = {}
    for path in sorted(PROVIDERS.iterdir()):
        if path.is_file():
            seen.setdefault(md5_of(path), []).append(f"providers/{path.name}")
    for path in sorted(TOOLS.iterdir()) if TOOLS.is_dir() else ():
        if path.is_file():
            seen.setdefault(md5_of(path), []).append(f"tools/{path.name}")
    for digest, files in sorted(seen.items()):
        if len(files) > 1:
            errors.append(f"[b] md5 {digest[:8]} 重复：{', '.join(sorted(files))}")

    # (c) 每个 catalog id 有图或明确豁免
    for entry in entries:
        if entry.logo_id in provider_files:
            continue
        if entry.id in monograms or entry.logo_id in monograms:
            continue
        errors.append(f"[c] catalog id {entry.id!r} 既无图也无 monogram")

    # (d) 生成别名表 / monogram 与 catalog 一致
    expected_alias = {
        entry.id: entry.logo_id for entry in entries if entry.logo_id != entry.id
    }
    for key in sorted(set(expected_alias) | set(aliases)):
        got = aliases.get(key)
        want = expected_alias.get(key)
        if got != want:
            errors.append(f"[d] 别名漂移 {key!r}: providerIcons={got!r} catalog={want!r}")
    for key in sorted(monograms):
        if key not in catalog_ids:
            errors.append(f"[d] monogram {key!r} 不是 catalog id")
        elif key in provider_files or aliases.get(key) in provider_files:
            errors.append(f"[d] monogram {key!r} 已有真图，不应再豁免")
    for stem in sorted(provider_files):
        if stem not in logo_ids and stem not in catalog_ids:
            errors.append(f"[d] 图标 {stem!r} 没有任何 catalog 入口在用")

    # (e) 角色头像：一角色一份线性 SVG，文件名 = RoleId / all，且不许缺
    role_ids = load_role_ids()
    if not role_ids:
        errors.append("[e] 读不到 RoleId：types/swarm.ts 里的 ROLE_IDS 缺失或改名")
    allowed_roles = [*role_ids, "all"]
    role_files: dict[str, Path] = {}
    if not ROLES.is_dir():
        errors.append("[e] 缺少角色图标目录 apps/desktop/src/assets/roles/")
    else:
        for path in sorted(ROLES.iterdir()):
            if not path.is_file():
                errors.append(f"[e] roles/ 下只允许 SVG 文件：{path.name} 不是文件")
                continue
            if path.suffix.lower() != ".svg":
                errors.append(f"[e] roles/ 下只允许 SVG：{path.name}")
                continue
            if path.stat().st_size == 0:
                errors.append(f"[e] roles/{path.name} 是空文件")
                continue
            if path.stem not in allowed_roles:
                errors.append(f"[e] 角色图标 {path.name!r} 的 stem 不是 RoleId（也不是 all）")
                continue
            role_files[path.stem] = path
        for role in allowed_roles:
            if role not in role_files:
                errors.append(f"[e] 角色 {role!r} 缺 assets/roles/{role}.svg")

    if errors:
        print(f"✗ 资源目录检查失败（{len(errors)} 项）：")
        for line in errors:
            print(f"  - {line}")
        return 1

    print(
        "✓ 资源目录一致："
        f"providers={len(provider_files)} tools={len(tool_files)} roles={len(role_files)} "
        f"catalog={len(entries)} logos={len(logo_ids)} "
        f"monograms={len(monograms)} aliases={len(aliases)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
