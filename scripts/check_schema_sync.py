#!/usr/bin/env python3
"""Dev Swarm Desktop — Pydantic ↔ TypeScript 契约同步门禁（P0-06）。

权威定义：``backend/dev_swarm/schemas.py``（分层 0）。
镜像：``apps/desktop/src/types/swarm.ts``。

检查项：
1. ActivityKind / BoardMessageKind / WsEventType（以及 CardStatus / RoleId /
   WorkspaceMode / RunMode）枚举集合完全相等；
2. ``WsEventEnvelope`` 字段名与可选性完全一致；
3. 每个 Pydantic 模型在 TS 中有同名 interface，字段集合与 required 集合一致；
4. ``ACTIVITY_KIND_BY_TOOL`` 覆盖 10 个原子工具，且前后端映射值一致。

用法：
  python scripts/check_schema_sync.py
  python scripts/check_schema_sync.py --ts .tmp/swarm_neg.ts   # 负向测试

退出码：0 通过；1 契约差异；2 环境/文件错误。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BACKEND = REPO / "backend"
DEFAULT_TS = REPO / "apps" / "desktop" / "src" / "types" / "swarm.ts"
DEFAULT_SCHEMA_OUT = REPO / ".tmp" / "schema.json"

sys.path.insert(0, str(BACKEND))

from pydantic import BaseModel  # noqa: E402

from dev_swarm import schemas as S  # noqa: E402

ENUM_SPECS = (
    ("ActivityKind", "ACTIVITY_KINDS", S.ActivityKind),
    ("BoardMessageKind", "BOARD_MESSAGE_KINDS", S.BoardMessageKind),
    ("WsEventType", "WS_EVENT_TYPES", S.WsEventType),
    ("CardStatus", "CARD_STATUSES", S.CardStatus),
    ("RoleId", "ROLE_IDS", S.RoleId),
    ("WorkspaceMode", "WORKSPACE_MODES", S.WorkspaceMode),
    ("RunMode", "RUN_MODES", S.RunMode),
)


def strip_ts_comments(src: str) -> str:
    src = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    src = re.sub(r"//[^\n]*", "", src)
    return src


def extract_brace(src: str, open_idx: int) -> tuple[str, int]:
    """Return body between ``{`` at open_idx and its matching ``}``."""
    depth = 0
    for i in range(open_idx, len(src)):
        ch = src[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return src[open_idx + 1 : i], i
    raise ValueError("unbalanced braces in TypeScript source")


def parse_interfaces(src: str) -> dict[str, dict[str, bool]]:
    """Parse ``export interface`` and object-literal ``export type`` into
    ``name -> {field: is_optional}``.
    """
    out: dict[str, dict[str, bool]] = {}
    patterns = (
        r"\bexport\s+interface\s+([A-Za-z_]\w*)\s*\{",
        r"\bexport\s+type\s+([A-Za-z_]\w*)\s*=\s*\{",
    )
    for pattern in patterns:
        for m in re.finditer(pattern, src):
            name = m.group(1)
            body, _ = extract_brace(src, m.end() - 1)
            fields: dict[str, bool] = {}
            for raw in body.splitlines():
                line = raw.strip().rstrip(",;")
                if not line:
                    continue
                fm = re.match(r"^([A-Za-z_]\w*)\s*(\?)?\s*:\s*(.+)$", line)
                if fm:
                    fields[fm.group(1)] = bool(fm.group(2))
            out.setdefault(name, fields)
    return out


def parse_const_arrays(src: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    pat = re.compile(
        r"\bexport\s+const\s+([A-Za-z_]\w*)\s*=\s*\[(.*?)\]\s*as\s+const",
        re.S,
    )
    for m in pat.finditer(src):
        values = re.findall(r"['\"]([^'\"]+)['\"]", m.group(2))
        out[m.group(1)] = values
    return out


def parse_type_aliases(src: str) -> set[str]:
    return set(re.findall(r"\bexport\s+type\s+([A-Za-z_]\w*)\s*=", src))


def parse_activity_map(src: str) -> dict[str, str]:
    m = re.search(r"\bexport\s+const\s+ACTIVITY_KIND_BY_TOOL\b[^=]*=\s*\{", src)
    if not m:
        return {}
    body, _ = extract_brace(src, m.end() - 1)
    out: dict[str, str] = {}
    pat = re.compile(r"['\"]?([A-Za-z_][\w.]*)['\"]?\s*:\s*['\"]([^'\"]+)['\"]")
    for km in pat.finditer(body):
        out[km.group(1)] = km.group(2)
    return out


def export_schema(path: Path) -> dict[str, object]:
    payload: dict[str, object] = {
        "models": {name: getattr(S, name).model_json_schema() for name in S.MODEL_NAMES},
        "enums": {name: [member.value for member in enum_cls] for name, _, enum_cls in ENUM_SPECS},
        "activity_kind_by_tool": {
            tool: kind.value for tool, kind in S.ACTIVITY_KIND_BY_TOOL.items()
        },
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return payload


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ts", default=str(DEFAULT_TS), help="TypeScript mirror path")
    ap.add_argument("--schema-out", default=str(DEFAULT_SCHEMA_OUT), help="exported JSON schema path")
    args = ap.parse_args()

    ts_path = Path(args.ts)
    if not ts_path.is_file():
        print(f"ERROR · TS 镜像不存在：{ts_path}")
        return 2

    payload = export_schema(Path(args.schema_out))
    src = strip_ts_comments(ts_path.read_text(encoding="utf-8"))
    interfaces = parse_interfaces(src)
    arrays = parse_const_arrays(src)
    aliases = parse_type_aliases(src)
    ts_map = parse_activity_map(src)

    errors: list[str] = []
    stats = {"models": 0, "enums": 0, "fields": 0}

    # 1) 枚举集合
    for type_name, array_name, enum_cls in ENUM_SPECS:
        stats["enums"] += 1
        py_values = {member.value for member in enum_cls}
        if type_name not in aliases:
            errors.append(f"[enum] {type_name}: TS 缺少 `export type {type_name}`")
        if array_name not in arrays:
            errors.append(f"[enum] {type_name}: TS 缺少常量数组 {array_name}")
            continue
        ts_values = set(arrays[array_name])
        for missing in sorted(py_values - ts_values):
            errors.append(f"[enum] {type_name}: TS 缺少值 {missing!r}")
        for extra in sorted(ts_values - py_values):
            errors.append(f"[enum] {type_name}: TS 多出未声明值 {extra!r}")

    # 2/3) 模型字段与可选性
    for model_name in S.MODEL_NAMES:
        stats["models"] += 1
        model = getattr(S, model_name)
        if not (isinstance(model, type) and issubclass(model, BaseModel)):
            errors.append(f"[model] {model_name}: 不是 Pydantic BaseModel")
            continue
        schema = payload["models"][model_name]  # type: ignore[index]
        assert isinstance(schema, dict)
        py_fields = set(schema.get("properties", {}))
        py_required = set(schema.get("required", []))
        stats["fields"] += len(py_fields)

        ts_fields = interfaces.get(model_name)
        if ts_fields is None:
            errors.append(f"[model] {model_name}: TS 缺少同名 interface")
            continue
        ts_names = set(ts_fields)
        ts_required = {name for name, optional in ts_fields.items() if not optional}

        for missing in sorted(py_fields - ts_names):
            errors.append(f"[field] {model_name}.{missing}: Pydantic 已声明但 TS 缺失")
        for extra in sorted(ts_names - py_fields):
            errors.append(f"[field] {model_name}.{extra}: TS 多出未在 Pydantic 声明")
        for name in sorted(py_required - ts_required):
            errors.append(f"[field] {model_name}.{name}: Pydantic required 但 TS 标为可选")
        for name in sorted(ts_required - py_required):
            errors.append(f"[field] {model_name}.{name}: TS required 但 Pydantic 有默认值")

    # 4) 活动映射
    if not ts_map:
        errors.append("[enum] ACTIVITY_KIND_BY_TOOL: TS 缺少导出常量")
    py_map = {tool: kind.value for tool, kind in S.ACTIVITY_KIND_BY_TOOL.items()}
    for tool in S.ATOMIC_TOOL_NAMES:
        if tool not in py_map:
            errors.append(f"[enum] ACTIVITY_KIND_BY_TOOL: Python 缺少原子工具 {tool!r}")
        if tool not in ts_map:
            errors.append(f"[enum] ACTIVITY_KIND_BY_TOOL: TS 缺少原子工具 {tool!r}")
        elif tool in py_map and ts_map[tool] != py_map[tool]:
            errors.append(
                f"[enum] ACTIVITY_KIND_BY_TOOL.{tool}: Python={py_map[tool]!r} / TS={ts_map[tool]!r}"
            )
    if py_map.get("llm.delta") != "thinking":
        errors.append("[enum] ACTIVITY_KIND_BY_TOOL.llm.delta: Python 必须映射为 'thinking'")

    if errors:
        for err in errors:
            print(f"FAIL {err}")
        print(f"\nFAIL · {len(errors)} 项契约差异（TS: {ts_path}）")
        return 1

    print(
        "PASS · schema sync OK · "
        f"模型 {stats['models']} / 枚举 {stats['enums']} / 字段 {stats['fields']} · "
        f"schema -> {args.schema_out}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
