#!/usr/bin/env python3
"""Dev Swarm Desktop — 后端分层与环依赖门禁（纯 stdlib，AST 解析）

规则见 docs/ARCHITECTURE.md §2：
  schemas(0) < storage/providers/integrations(1) < core/roles(2) < runtime/tools/evolution(3) < api(4)
  - 只允许「向上层 import 下层」，层号大的可 import 层号小的
  - api 不得被任何层 import（自动由层号规则保证）
  - 包根组合根入口（server_main.py）属第 5 层：可 import 所有层，禁止被任何层 import
  - api/*.py 不得直接 import sqlite3 / subprocess（业务下沉到 core）
  - 禁止任何环依赖

用法：
  python scripts/check_import_layers.py            # 检查 backend/dev_swarm
  python scripts/check_import_layers.py --root X   # 指定包根
退出码：0 通过（含"尚无模块"）；1 违规；2 路径错误
"""
from __future__ import annotations

import argparse
import ast
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DEFAULT_ROOT = REPO / "backend" / "dev_swarm"

LAYERS = {
    "schemas": 0,
    "storage": 1,
    "providers": 1,
    "integrations": 1,
    "secrets": 1,  # 密钥中心（P6-01）：目录 + DPAPI 读写 + CLI 登录态只读导入
    "core": 2,
    "roles": 2,
    "skills": 2,  # 内置提示词资源包（仅 SKILL.md 等数据），与 core/roles 同层
    "runtime": 3,
    "tools": 3,
    "harness": 3,  # 单 agent 主循环（loop/tools/executor/guardrails/delegation）：与 runtime 同层
    "evolution": 3,
    "api": 4,
}
# 包根「组合根」入口：不属于任何业务层，可 import 所有层（层号最高），
# 但任何层反向 import 它都算违规。当前只有 Sidecar 进程入口 server_main.py。
ENTRYPOINT_MODULES = {"server_main", "__main__", "cli", "mcp_launcher"}
ENTRYPOINT_LEVEL = max(LAYERS.values()) + 1
API_FORBIDDEN_IMPORTS = {"sqlite3", "subprocess"}


def module_name(root: Path, path: Path) -> str:
    rel = path.relative_to(root).with_suffix("")
    parts = list(rel.parts)
    if parts and parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def resolve_relative(mod: str, level: int, target: str | None) -> str:
    base = mod.split(".")[:-1] if mod else []
    up = max(level - 1, 0)
    if up:
        base = base[: len(base) - up] if up <= len(base) else []
    if target:
        base = base + target.split(".")
    return ".".join(base)


def top_layer(mod: str) -> tuple[str, int] | None:
    if not mod:
        return None
    head = mod.split(".")[0]
    if head in LAYERS:
        return head, LAYERS[head]
    if head in ENTRYPOINT_MODULES:
        return head, ENTRYPOINT_LEVEL
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(DEFAULT_ROOT))
    args = ap.parse_args()
    root = Path(args.root)
    if not root.is_dir():
        print(f"SKIP: 包根不存在（尚未创建）：{root}")
        return 0

    files = sorted(p for p in root.rglob("*.py") if "__pycache__" not in p.parts)
    if not files:
        print(f"SKIP: {root} 下暂无 .py 模块")
        return 0

    errors: list[str] = []
    graph: dict[str, set[str]] = {}

    for path in files:
        mod = module_name(root, path)
        if not mod:
            # 包根 __init__.py（如 dev_swarm/__init__.py）不属于任何分层目录，跳过
            continue
        src = top_layer(mod)
        if not src:
            errors.append(f"[layer] {mod}: 不在已知分层目录下（{sorted(LAYERS)}）")
            continue
        src_dir, src_lv = src
        graph.setdefault(mod, set())
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except SyntaxError as exc:
            errors.append(f"[parse] {mod}: {exc}")
            continue

        for node in ast.walk(tree):
            targets: list[str] = []
            if isinstance(node, ast.Import):
                targets = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    targets = [resolve_relative(mod, node.level, node.module)]
                elif node.module:
                    targets = [node.module]
                if src_dir == "api" and node.module:
                    if node.module.split(".")[0] in API_FORBIDDEN_IMPORTS:
                        errors.append(f"[api-io] {mod}: api 层不得直接 import {node.module}")
            for t in targets:
                parts = t.split(".")
                # 归一化：允许 dev_swarm.xxx 与 xxx 两种写法
                if parts[0] == root.name:
                    parts = parts[1:]
                tgt = ".".join(parts)
                if not tgt:
                    continue
                if src_dir == "api" and tgt.split(".")[0] in API_FORBIDDEN_IMPORTS:
                    errors.append(f"[api-io] {mod}: api 层不得直接 import {tgt}")
                dst = top_layer(tgt)
                if not dst:
                    continue
                dst_dir, dst_lv = dst
                if dst_lv > src_lv:
                    errors.append(
                        f"[layer] {mod}({src_dir}:{src_lv}) → {tgt}({dst_dir}:{dst_lv}) "
                        f"反向依赖：上层模块不得被下层引用"
                    )
                if dst_dir == src_dir:
                    graph[mod].add(tgt)

    # ---- 环检测（Tarjan 简化：DFS + 栈）----
    WHITE, GREY, BLACK = 0, 1, 2
    color: dict[str, int] = {n: WHITE for n in graph}
    stack: list[str] = []

    def dfs(u: str) -> None:
        color[u] = GREY
        stack.append(u)
        for v in sorted(graph.get(u, ())):
            if v not in color:
                continue
            if color[v] == GREY:
                i = stack.index(v)
                errors.append("[cycle] " + " → ".join(stack[i:] + [v]))
            elif color[v] == WHITE:
                dfs(v)
        stack.pop()
        color[u] = BLACK

    for n in list(graph):
        if color[n] == WHITE:
            dfs(n)

    for e in errors:
        print("FAIL", e)
    n_mods = len(files)
    if errors:
        print(f"\nFAIL · {len(errors)} 项违规（{n_mods} 个模块）")
        return 1
    print(f"PASS · 分层与环依赖检查通过（{n_mods} 个模块，{len(LAYERS)} 层）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
