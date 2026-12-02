"""逐条真连 ``config/mcp_catalog.json`` 里的精选 MCP：``initialize`` + ``tools/list``。

硬规则（P5-03 交付 3）：

* **真子进程**：复用产品自己的 :class:`dev_swarm.integrations.mcp_client.MCPClient`
  （同一套 JSON-RPC 握手、同一套超时/僵尸清理），不 mock、不读缓存；
* **任何一条失败 → exit 1**，并打印该条目的错误码、消息与服务端 stderr 尾部；绝不
  “4 项里 3 项通过也算成功”；
* 运行期依赖（``npx`` / ``uvx`` / 内置 python）**先探测**，缺失就直接失败并给出安装提示，
  不允许假装通过；
* 所有缓存/临时文件落在仓库 ``.tmp/``（``UV_CACHE_DIR`` / ``NPM_CONFIG_CACHE`` /
  ``TMP``），不污染用户系统临时目录。

用法::

    python scripts/verify_mcp_catalog.py               # 全部条目
    python scripts/verify_mcp_catalog.py --only python-mcp,web-search
    python scripts/verify_mcp_catalog.py --timeout 300

退出码：``0`` 全绿，``1`` 有失败项，``2`` 清单本身不合法（缺字段/重复 id）。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Any, Final

REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[1]
BACKEND_DIR: Final[Path] = REPO_ROOT / "backend"
CATALOG_PATH: Final[Path] = REPO_ROOT / "config" / "mcp_catalog.json"
TMP_DIR: Final[Path] = REPO_ROOT / ".tmp"
REPORT_PATH: Final[Path] = TMP_DIR / "mcp_catalog_report.json"

#: 清单里 ``command == "python"`` 表示“用随包/当前解释器跑内置 stdio server”。
PYTHON_SENTINEL: Final[str] = "python"
#: 卡片要求的最小条目集（缺一项即视为清单不合格）。
REQUIRED_IDS: Final[tuple[str, ...]] = ("playwright", "windows-computer-use", "python-mcp", "web-search")
REQUIRED_FIELDS: Final[tuple[str, ...]] = (
    "id",
    "name",
    "description",
    "command",
    "args",
    "env_required",
    "verified_at",
)


def log(message: str) -> None:
    print(message, flush=True)


def load_catalog(path: Path) -> list[dict[str, Any]]:
    """读取并做结构性校验；不合法直接 ``SystemExit(2)``（清单错不是“某条失败”）。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"[catalog] 无法读取 {path}：{exc}") from exc
    entries = data.get("entries") if isinstance(data, dict) else None
    if not isinstance(entries, list) or not entries:
        raise SystemExit("[catalog] 缺少非空 entries 数组")

    seen: set[str] = set()
    problems: list[str] = []
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            problems.append(f"entries[{index}] 不是对象")
            continue
        for field in REQUIRED_FIELDS:
            if field not in entry:
                problems.append(f"entries[{index}] 缺少字段 {field}")
        if not isinstance(entry.get("args"), list) or not all(
            isinstance(item, str) for item in entry.get("args", [])
        ):
            problems.append(f"entries[{index}].args 必须是字符串数组")
        if not isinstance(entry.get("env_required"), list):
            problems.append(f"entries[{index}].env_required 必须是数组")
        entry_id = entry.get("id")
        if not isinstance(entry_id, str) or not entry_id:
            problems.append(f"entries[{index}].id 必须是字符串")
        elif entry_id in seen:
            problems.append(f"重复 id：{entry_id}")
        else:
            seen.add(entry_id)
    missing = [entry_id for entry_id in REQUIRED_IDS if entry_id not in seen]
    if missing:
        problems.append(f"缺少必备条目：{', '.join(missing)}")
    if problems:
        raise SystemExit("[catalog] 清单不合法：\n  - " + "\n  - ".join(problems))
    return entries


def child_env() -> dict[str, str]:
    """把依赖缓存/临时文件钉在仓库 ``.tmp``（避免用户 Temp 里堆几个 G 的 npx 缓存）。"""
    tmp = TMP_DIR / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    env = {
        "TMP": str(tmp),
        "TEMP": str(tmp),
        "TMPDIR": str(tmp),
        "UV_CACHE_DIR": str(TMP_DIR / "uv-cache"),
        "NPM_CONFIG_CACHE": str(TMP_DIR / "npm-cache"),
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUNBUFFERED": "1",
    }
    return {key: value for key, value in env.items() if value}


def resolve_command(entry: dict[str, Any]) -> tuple[str | None, str]:
    """返回 ``(可执行路径, 失败原因)``；内置 python 条目用当前解释器。"""
    command = str(entry["command"])
    if command == PYTHON_SENTINEL:
        if not sys.executable:
            return None, "当前进程没有可用的 Python 解释器"
        return sys.executable, ""
    found = shutil.which(command)
    if not found:
        requires = str(entry.get("requires") or command)
        hint = {
            "npx": "请安装 Node.js（含 npx）后重试",
            "uvx": "请安装 uv（uvx）后重试",
        }.get(requires, f"请确认 {command} 在 PATH 上")
        return None, f"运行时缺失：{requires} 不在 PATH（{hint}）"
    return found, ""


def missing_env(entry: dict[str, Any]) -> list[str]:
    return [
        str(name)
        for name in entry.get("env_required") or []
        if not os.environ.get(str(name), "").strip()
    ]


def verify_entry(entry: dict[str, Any], timeout_s: float) -> dict[str, Any]:
    """真连一条：返回结构化结果（``ok`` 决定整体退出码）。"""
    entry_id = str(entry["id"])
    started = time.perf_counter()
    result: dict[str, Any] = {
        "id": entry_id,
        "ok": False,
        "tool_count": 0,
        "tools": [],
        "latency_ms": 0,
        "error_code": "",
        "message": "",
        "hint": "",
    }

    unresolved = missing_env(entry)
    if unresolved:
        result.update(
            error_code="MCP_ENV_MISSING",
            message=f"缺少必需环境变量：{', '.join(unresolved)}",
            hint="在凭据保险库/环境变量中补齐后重试（明文绝不写进 mcp_catalog.json）",
        )
        return result

    command, reason = resolve_command(entry)
    if command is None:
        result.update(error_code="MCP_RUNTIME_MISSING", message=reason)
        return result

    args = [str(item) for item in entry["args"]]
    env = child_env()
    if command == sys.executable:
        # 内置条目必须能 import 到本仓库包（防止在错误 cwd 下“空跑成功”）。
        existing = os.environ.get("PYTHONPATH", "")
        env["PYTHONPATH"] = (
            str(BACKEND_DIR) + (os.pathsep + existing if existing else "")
        )

    from dev_swarm.integrations.mcp_client import MCPClientError, list_tools_via_subprocess

    try:
        tools = list_tools_via_subprocess(
            command,
            args,
            env=env,
            timeout_s=timeout_s,
            name=entry_id,
        )
    except MCPClientError as exc:
        result.update(
            error_code=exc.code,
            message=exc.message,
            hint=exc.hint,
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
        return result
    except Exception as exc:  # noqa: BLE001 - 验证脚本要把任何异常变成可读失败
        result.update(
            error_code=type(exc).__name__,
            message=str(exc),
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
        return result

    names = [str(tool.get("name") or "") for tool in tools]
    result.update(
        ok=True,
        tool_count=len(names),
        tools=names,
        latency_ms=int((time.perf_counter() - started) * 1000),
    )
    declared = entry.get("verified_tool_count")
    if isinstance(declared, int) and declared != len(names):
        result["tool_count_drift"] = f"清单记录 {declared} 个工具，实际 {len(names)} 个"
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="真连验证精选 MCP 目录（initialize + tools/list）")
    parser.add_argument("--only", help="只验证指定 id（逗号分隔）")
    parser.add_argument("--timeout", type=float, default=240.0, help="单条 initialize+tools/list 超时（秒）")
    parser.add_argument("--catalog", type=Path, default=CATALOG_PATH, help="清单路径（默认 config/mcp_catalog.json）")
    args = parser.parse_args(argv)

    entries = load_catalog(args.catalog.resolve() if args.catalog.is_absolute() else (REPO_ROOT / args.catalog))
    if args.only:
        wanted = {item.strip() for item in args.only.split(",") if item.strip()}
        unknown = sorted(wanted - {str(entry["id"]) for entry in entries})
        if unknown:
            log(f"[catalog] --only 里出现未知 id：{', '.join(unknown)}")
            return 2
        entries = [entry for entry in entries if str(entry["id"]) in wanted]

    if str(BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(BACKEND_DIR))

    log(f"验证 {len(entries)} 条精选 MCP（{args.catalog}，单条超时 {args.timeout:.0f}s）")
    results = []
    for entry in entries:
        result = verify_entry(entry, args.timeout)
        results.append(result)
        status = "OK  " if result["ok"] else "FAIL"
        if result["ok"]:
            drift = result.get("tool_count_drift")
            log(
                f"[{status}] {result['id']:<20} tools={result['tool_count']:<3} "
                f"{result['latency_ms']:>6} ms  " + (", ".join(result["tools"][:6]) or "-")
            )
            if drift:
                log(f"         ⚠ {drift}（上游工具集变动，请复核清单并更新 verified_at）")
        else:
            log(f"[{status}] {result['id']:<20} {result['error_code']}: {result['message']}")
            if result.get("hint"):
                hint = str(result["hint"]).strip().splitlines()
                log("         hint: " + " ".join(line.strip() for line in hint[-6:])[:800])

    TMP_DIR.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(
        json.dumps(
            {
                "catalog": str(args.catalog),
                "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "python": sys.version.split()[0],
                "results": results,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    passed = sum(1 for item in results if item["ok"])
    log(f"\n{passed}/{len(results)} 通过；报告：{REPORT_PATH}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
