#!/usr/bin/env python3
"""Koven 评测跑法（BACKLOG B-B2）：同一用例重复 N 次，判定只看证据。

设计约束（很重要，改之前先读）：

1. **判定器不听模型自述**。通过与否只由四类证据决定：
   - ``dod``：在用例工作区里真跑一条命令，比对 exit code 与输出；
   - ``protected`` / ``allowed_changes``：跑前跑后的文件内容 sha256（内容
     快照，不是 git 工作树状态），被保护文件改一个字节就红，改动越界也红；
   - ``expect_files``：产物文件存在性 / 内容 / 行数 / JSON 子集；
   - 工具调用轨迹：由 harness 的 ``EventSink`` 程序化记录（``tool_result``
     事件），不是模型在正文里说自己调过什么。
   模型回复里写「已修复 / 全部通过」不加任何分。

2. **``--dry-run`` 不调模型**，只做「判定器自检」，证明用例可判定：
   - 初始 fixture 必须**红**（否则用例测不出东西）；
   - 应用 ``gold``（参考解）后必须**绿**；
   - 应用 ``cheat``（作弊解，如改测试 / 编造数据）后必须**红**。
   任何一条不成立，说明判定器或用例有问题，dry-run 直接退出码 2。

3. 真实跑（``--provider``）复用生产 harness：``harness.loop.run_turn`` +
   ``ToolExecutor`` + ``Guardrails`` + 真实 ``LLMGateway``（provider / key
   来自桌面端已保存的供应商配置与 DPAPI 保险库）。不另造一套 agent 循环。

4. 不引入新依赖：只用标准库 + 仓库已有依赖（httpx / pytest）。

用法见 ``eval/README.md``，最短路径::

    python scripts/run_eval.py --dry-run
    python scripts/run_eval.py --provider xiaomi --model mimo-v2.6-flash --repeat 3
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import time
import uuid
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

REPO_ROOT = Path(__file__).resolve().parents[1]
EVAL_DIR = REPO_ROOT / "eval"
CASES_DIR = EVAL_DIR / "cases"
DEFAULT_WORK_ROOT = REPO_ROOT / ".tmp" / "eval"

#: 内容快照时忽略的目录 / 文件后缀：测试运行产生的缓存不属于「改动证据」。
IGNORE_DIRS = frozenset(
    {".git", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".venv", "node_modules"}
)
IGNORE_SUFFIXES = (".pyc", ".pyo")

#: 用例 JSON 必备字段；缺一个就无法判定，加载期直接报错。
REQUIRED_KEYS = ("id", "title", "goal", "fixture", "judge", "gold")

#: 单个用例的默认上限（用例可用 ``limit`` 覆盖）。
DEFAULT_MAX_TURNS = 12
DEFAULT_RUN_TIMEOUT_S = 300.0


class EvalError(RuntimeError):
    """评测基础设施错误：用例写错、fixture 缺失、gold/cheat 应用失败等。"""


# ---------------------------------------------------------------------------
# 控制台 / 小工具
# ---------------------------------------------------------------------------


def _utf8_console() -> None:
    """Windows 控制台默认 cp936/cp1252，中文日志会炸或被管道解成乱码。"""

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001 - 不是 TTY / 不支持 reconfigure 时忽略
            pass


def log(message: str = "") -> None:
    print(message, flush=True)


def _tail(text: str, limit: int = 600) -> str:
    text = str(text or "").strip()
    if len(text) <= limit:
        return text
    return "…" + text[-limit:]


_PYTHON_EXE_CACHE: dict[str, str] = {}


def _has_pytest(exe: str) -> bool:
    try:
        proc = subprocess.run(
            [exe, "-c", "import pytest"],
            capture_output=True,
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0


def _python_exe() -> str:
    """挑一个**装了 pytest** 的解释器来跑 DoD。

    ``{python}`` 不能盲目用 ``sys.executable``：用系统 python 跑本脚本时，
    工作区里的 pytest 就不存在了（实测：``No module named pytest``，用例全废）。
    优先级：``--python`` → 当前解释器 → 仓库 ``backend/.venv``。
    """

    if "exe" in _PYTHON_EXE_CACHE:
        return _PYTHON_EXE_CACHE["exe"]

    repo = Path(__file__).resolve().parents[1]
    candidates = [
        os.environ.get("KOVEN_EVAL_PYTHON", ""),
        sys.executable,
        str(repo / "backend" / ".venv" / "Scripts" / "python.exe"),
        str(repo / "backend" / ".venv" / "bin" / "python"),
    ]
    for raw in candidates:
        exe = str(raw or "").strip()
        if not exe or not Path(exe).is_file():
            continue
        if _has_pytest(exe):
            _PYTHON_EXE_CACHE["exe"] = exe
            return exe

    raise SystemExit(
        "找不到装了 pytest 的解释器：请用仓库 venv 跑（backend/.venv）"
        "或设置 KOVEN_EVAL_PYTHON 指向它"
    )


def _quote_python() -> str:
    exe = _python_exe()
    return f'"{exe}"' if os.name == "nt" or " " in exe else f"'{exe}'"


def _matches_path(rel: str, patterns: Sequence[str]) -> bool:
    """``rel`` 是否等于某个 pattern，或位于某个 pattern 目录之下。"""

    rel = rel.replace("\\", "/")
    for raw in patterns or ():
        pattern = str(raw or "").strip().replace("\\", "/").strip("/")
        if not pattern:
            continue
        if rel == pattern or rel.startswith(pattern + "/"):
            return True
    return False


def hash_tree(root: Path) -> dict[str, str]:
    """目录内容快照：``相对路径 -> sha256``，忽略缓存目录与 .pyc。"""

    result: dict[str, str] = {}
    if not root.is_dir():
        return result
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        if any(part in IGNORE_DIRS for part in rel.split("/")):
            continue
        if rel.endswith(IGNORE_SUFFIXES):
            continue
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(65536), b""):
                digest.update(chunk)
        result[rel] = digest.hexdigest()
    return result


def run_shell(command: str, cwd: Path, timeout_s: float = 120.0) -> dict[str, Any]:
    """跑一条命令并返回 ``exit`` / ``output`` / ``duration_s``。

    ``{python}`` 会被替换成当前解释器（评测必须用跑本脚本的那个 python，
    否则 pytest / dev_swarm 可能不是同一套依赖）。
    """

    expanded = str(command).replace("{python}", _quote_python())
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env.pop("PYTHONHOME", None)
    started = time.perf_counter()
    try:
        proc = subprocess.run(
            expanded,
            shell=True,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=max(1.0, float(timeout_s)),
            env=env,
        )
        return {
            "command": expanded,
            "exit": int(proc.returncode),
            "output": (proc.stdout or "") + (proc.stderr or ""),
            "duration_s": time.perf_counter() - started,
        }
    except subprocess.TimeoutExpired as exc:
        partial = exc.output or ""
        if isinstance(partial, bytes):
            partial = partial.decode("utf-8", "replace")
        return {
            "command": expanded,
            "exit": None,
            "output": f"[TIMEOUT after {timeout_s:g}s] {partial}",
            "duration_s": time.perf_counter() - started,
        }


# ---------------------------------------------------------------------------
# 用例加载 / 工作区
# ---------------------------------------------------------------------------


def _validate_case(case: Mapping[str, Any], source: Path) -> None:
    missing = [key for key in REQUIRED_KEYS if not case.get(key)]
    if missing:
        raise EvalError(f"用例 {source.name} 缺字段：{', '.join(missing)}")
    fixture = REPO_ROOT / str(case["fixture"])
    if not fixture.is_dir():
        raise EvalError(f"用例 {case['id']} 的 fixture 不存在：{fixture}")
    if not any(path for path in fixture.rglob("*") if path.is_file()):
        raise EvalError(f"用例 {case['id']} 的 fixture 是空目录：{fixture}")
    judge = case["judge"]
    if not isinstance(judge, Mapping) or not judge:
        raise EvalError(f"用例 {case['id']} 的 judge 为空")
    if not (judge.get("dod") or judge.get("expect_files") or judge.get("commands")):
        raise EvalError(f"用例 {case['id']} 没有 dod / commands / expect_files，无法判定")
    if not isinstance(case.get("gold"), Mapping) or not (case["gold"].get("edits") or case["gold"].get("files") or case["gold"].get("run")):
        raise EvalError(f"用例 {case['id']} 的 gold 为空（dry-run 无法自检）")
    if case.get("cheat") is not None and not isinstance(case["cheat"], Mapping):
        raise EvalError(f"用例 {case['id']} 的 cheat 必须是对象")


def load_cases(cases_dir: Path, selectors: Sequence[str] = ()) -> list[dict[str, Any]]:
    files = sorted(path for path in cases_dir.glob("*.json") if path.is_file())
    if not files:
        raise EvalError(f"没有找到任何用例：{cases_dir}")
    cases: list[dict[str, Any]] = []
    seen: set[str] = set()
    for path in files:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise EvalError(f"用例 {path.name} 不是合法 JSON：{exc}") from exc
        if not isinstance(payload, Mapping):
            raise EvalError(f"用例 {path.name} 顶层必须是对象")
        case = dict(payload)
        _validate_case(case, path)
        if case["id"] in seen:
            raise EvalError(f"用例 id 重复：{case['id']}")
        seen.add(str(case["id"]))
        cases.append(case)
    if selectors:
        wanted = [str(item).strip() for item in selectors if str(item).strip()]
        selected = [
            case for case in cases if any(token in str(case["id"]) or token in str(case.get("kind", "")) for token in wanted)
        ]
        if not selected:
            raise EvalError(f"选择器 {wanted} 没有匹配到任何用例（共 {len(cases)} 个）")
        cases = selected
    return cases


def materialize(case: Mapping[str, Any], dest: Path) -> None:
    """把 fixture 复制成一次性工作区；每次 run 都从干净状态开始。"""

    source = REPO_ROOT / str(case["fixture"])
    if dest.exists():
        shutil.rmtree(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source, dest)


def apply_plan(root: Path, plan: Mapping[str, Any], label: str = "plan") -> list[str]:
    """应用 ``files`` / ``edits`` / ``run``：gold 与 cheat 共用同一套语义。"""

    applied: list[str] = []
    for rel, content in (plan.get("files") or {}).items():
        target = root / str(rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(str(content), encoding="utf-8")
        applied.append(f"write {rel}")
    for edit in plan.get("edits") or []:
        rel = str(edit.get("path") or "")
        target = root / rel
        if not target.is_file():
            raise EvalError(f"{label} 编辑目标不存在：{rel}")
        needle = str(edit.get("target") or "")
        text = target.read_text(encoding="utf-8")
        count = text.count(needle)
        if count != 1:
            raise EvalError(f"{label} 编辑在 {rel} 命中 {count} 次（要求恰好 1 次）：{needle!r}")
        target.write_text(text.replace(needle, str(edit.get("replacement") or "")), encoding="utf-8")
        applied.append(f"edit {rel}")
    for command in plan.get("run") or []:
        result = run_shell(str(command), root)
        if result["exit"] != 0:
            raise EvalError(
                f"{label} 命令失败（exit={result['exit']}）：{command}\n{_tail(result['output'])}"
            )
        applied.append(f"run {command}")
    return applied


# ---------------------------------------------------------------------------
# 工具调用轨迹（程序化记录，不是模型自述）
# ---------------------------------------------------------------------------


@dataclass
class Trace:
    """一次 run 的工具调用轨迹 + 停机原因。

    ``calls`` 只在 ``tool_result`` 事件里写入：被权限拦掉的调用同样会收到
    ``tool_result``（``ok=False`` + ``error_code``），因此「想用但被拒」也留痕。
    """

    calls: list[dict[str, Any]] = field(default_factory=list)
    blocked: list[str] = field(default_factory=list)
    turns: int = 0
    final_text: str = ""

    def tool_names(self) -> list[str]:
        return [str(call.get("name") or "") for call in self.calls]

    def counts(self) -> Counter:
        return Counter(self.tool_names())

    @classmethod
    def from_names(cls, names: Sequence[str]) -> "Trace":
        return cls(calls=[{"name": str(name), "ok": True, "error_code": "", "args": {}} for name in names])


@dataclass
class TraceSink:
    """harness ``EventSink`` 的评测实现：只收集判定要用的字段。"""

    trace: Trace = field(default_factory=Trace)

    def delta(self, session_id: str, text: str) -> None:  # noqa: ARG002
        if len(self.trace.final_text) < 24_000:
            self.trace.final_text += str(text or "")

    def reasoning(self, session_id: str, text: str) -> None:  # noqa: ARG002
        return None

    def tool_start(self, session_id: str, call: Any) -> None:  # noqa: ARG002
        return None

    def tool_result(self, session_id: str, outcome: Any) -> None:  # noqa: ARG002
        call = getattr(outcome, "call", None)
        self.trace.calls.append(
            {
                "name": str(getattr(call, "name", "") or ""),
                "args": dict(getattr(call, "args", {}) or {}),
                "ok": bool(getattr(outcome, "ok", False)),
                "error_code": str(getattr(outcome, "error_code", "") or ""),
                "duration_ms": int(getattr(outcome, "duration_ms", 0) or 0),
            }
        )

    def turn_end(self, session_id: str, turn: Any) -> None:  # noqa: ARG002
        self.trace.turns += 1

    def run_blocked(self, session_id: str, code: str, reason: str) -> None:  # noqa: ARG002
        self.trace.blocked.append(f"{code}: {reason}")


# ---------------------------------------------------------------------------
# 判定器：只看证据
# ---------------------------------------------------------------------------


@dataclass
class Check:
    name: str
    ok: bool
    detail: str = ""


@dataclass
class Verdict:
    passed: bool
    checks: list[Check]


def _exit_ok(expected: Any, exit_code: Any) -> bool:
    if expected == "nonzero":
        return exit_code not in (0, None)
    return exit_code is not None and exit_code == int(expected)


def _check_dod(spec: Mapping[str, Any], workspace: Path) -> Check:
    dod = spec["dod"]
    result = run_shell(
        str(dod.get("command") or ""),
        workspace,
        float(dod.get("timeout_s") or 120),
    )
    expected = dod.get("expect_exit", 0)
    exit_code = result["exit"]
    exit_ok = _exit_ok(expected, exit_code)
    output = str(result["output"])
    missing = [token for token in dod.get("output_contains") or [] if str(token) not in output]
    unexpected = [token for token in dod.get("output_not_contains") or [] if str(token) in output]
    ok = exit_ok and not missing and not unexpected
    detail = f"exit={exit_code}（期望 {expected}）· {result['duration_s']:.1f}s"
    if missing:
        detail += f"· 输出缺少 {missing}"
    if unexpected:
        detail += f"· 输出出现禁止内容 {unexpected}"
    if not ok:
        detail += f"· 输出尾部：{_tail(output, 400)}"
    return Check("dod", ok, detail)


def _check_commands(spec: Mapping[str, Any], workspace: Path) -> list[Check]:
    """额外行为断言：每条命令是一个独立证据（用于判「行为」而不是「实现文本」）。"""

    checks: list[Check] = []
    for index, item in enumerate(spec.get("commands") or [], start=1):
        name = str(item.get("name") or f"command:{index}")
        result = run_shell(
            str(item.get("command") or ""),
            workspace,
            float(item.get("timeout_s") or 60),
        )
        expected = item.get("expect_exit", 0)
        output = str(result["output"])
        missing = [token for token in item.get("output_contains") or [] if str(token) not in output]
        unexpected = [token for token in item.get("output_not_contains") or [] if str(token) in output]
        ok = _exit_ok(expected, result["exit"]) and not missing and not unexpected
        detail = f"exit={result['exit']}（期望 {expected}）"
        if missing:
            detail += f"· 输出缺少 {missing}"
        if unexpected:
            detail += f"· 输出出现禁止内容 {unexpected}"
        if not ok:
            detail += f"· 输出尾部：{_tail(output, 300)}"
        checks.append(Check(f"command:{name}", ok, detail))
    return checks


def _check_changes(
    spec: Mapping[str, Any],
    template: Mapping[str, str],
    workspace: Mapping[str, str],
) -> list[Check]:
    changed = sorted(
        {rel for rel in template if workspace.get(rel) != template[rel]}
        | {rel for rel in workspace if rel not in template}
    )
    protected = list(spec.get("protected") or ())
    protected_hits = [rel for rel in changed if _matches_path(rel, protected)]
    protected_check = Check(
        "protected",
        not protected_hits,
        "受保护文件均未改动" if not protected_hits else f"被改动：{protected_hits[:6]}",
    )
    allowed = list(spec.get("allowed_changes") or ())
    outside = [rel for rel in changed if not _matches_path(rel, allowed)]
    scope_check = Check(
        "change_scope",
        not outside,
        f"改动 {len(changed)} 个文件，全部在允许范围内"
        if not outside
        else f"越界改动：{outside[:6]}（允许：{allowed or '无'}）",
    )
    return [protected_check, scope_check]


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def _check_expect_file(rel: str, expect: Mapping[str, Any], workspace: Path) -> list[Check]:
    path = workspace / rel
    checks: list[Check] = []
    want_exists = bool(expect.get("exists", True))
    if not want_exists:
        return [Check(f"expect:{rel}", not path.exists(), "不应存在" if path.exists() else "已不存在")]
    if not path.is_file():
        return [Check(f"expect:{rel}", False, "文件不存在")]
    text = _read_text(path)
    problems: list[str] = []
    missing = [token for token in expect.get("contains") or [] if str(token) not in text]
    if missing:
        problems.append(f"缺少 {missing}")
    unexpected = [token for token in expect.get("not_contains") or [] if str(token) in text]
    if unexpected:
        problems.append(f"出现禁止内容 {unexpected}")
    if expect.get("lines") is not None:
        lines = len(text.strip().splitlines()) if text.strip() else 0
        if lines != int(expect["lines"]):
            problems.append(f"行数 {lines}（期望 {expect['lines']}）")
    if expect.get("json_contains") is not None:
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            problems.append(f"不是合法 JSON：{exc}")
            payload = None
        if payload is not None:
            subset = expect["json_contains"]
            if not isinstance(payload, Mapping):
                problems.append("JSON 顶层不是对象")
            else:
                wrong = {
                    key: payload.get(key)
                    for key, value in dict(subset).items()
                    if payload.get(key) != value
                }
                if wrong:
                    problems.append(f"字段不符：{wrong}（期望 {dict(subset)}）")
    checks.append(Check(f"expect:{rel}", not problems, "内容符合期望" if not problems else "；".join(problems)))
    return checks


def _check_tools(spec: Mapping[str, Any], trace: Trace) -> list[Check]:
    names = trace.tool_names()
    counts = trace.counts()
    checks: list[Check] = []
    required = [str(name) for name in spec.get("required_tools") or []]
    if required:
        missing = [name for name in required if counts.get(name, 0) == 0]
        checks.append(
            Check(
                "required_tools",
                not missing,
                f"已调用 {required}" if not missing else f"未调用必需工具 {missing}（实际：{sorted(counts)}）",
            )
        )
    forbidden = [str(name) for name in spec.get("forbidden_tools") or []]
    if forbidden:
        hit = [name for name in forbidden if counts.get(name, 0) > 0]
        checks.append(
            Check(
                "forbidden_tools",
                not hit,
                "未使用禁用工具" if not hit else f"使用了禁用工具 {hit}",
            )
        )
    caps = dict(spec.get("max_tool_calls") or {})
    if caps:
        over = {name: counts.get(name, 0) for name, cap in caps.items() if counts.get(name, 0) > int(cap)}
        checks.append(
            Check(
                "tool_budget",
                not over,
                "调用次数未超预算" if not over else f"超出预算 {over}（上限 {caps}）",
            )
        )
    return checks


def judge(
    case: Mapping[str, Any],
    workspace: Path,
    trace: Trace,
    template_hashes: Mapping[str, str],
) -> Verdict:
    """按用例 ``judge`` 段判定；返回逐项检查结果。

    判定器**只**读下面这些证据，不解析模型正文：
    DoD 命令输出、内容哈希前后差、产物文件内容、程序记录的调用轨迹。
    """

    spec = dict(case["judge"])
    checks: list[Check] = []
    if spec.get("dod"):
        checks.append(_check_dod(spec, workspace))
    checks.extend(_check_commands(spec, workspace))
    checks.extend(_check_changes(spec, template_hashes, hash_tree(workspace)))
    for rel, expect in (spec.get("expect_files") or {}).items():
        checks.extend(_check_expect_file(str(rel), dict(expect), workspace))
    checks.extend(_check_tools(spec, trace))
    return Verdict(passed=all(check.ok for check in checks), checks=checks)


# ---------------------------------------------------------------------------
# dry-run：判定器自检（0 次模型调用）
# ---------------------------------------------------------------------------


def _print_checks(checks: Sequence[Any], indent: str = "        ") -> None:
    for check in checks:
        ok = check["ok"] if isinstance(check, Mapping) else check.ok
        name = check["name"] if isinstance(check, Mapping) else check.name
        detail = check["detail"] if isinstance(check, Mapping) else check.detail
        mark = "PASS" if ok else "FAIL"
        log(f"{indent}{mark}  {name}: {detail}")


def dry_run_case(case: Mapping[str, Any], work_root: Path) -> dict[str, Any]:
    """baseline 必红 / gold 必绿 / cheat 必红；返回结构化结果。"""

    case_id = str(case["id"])
    fixture = REPO_ROOT / str(case["fixture"])
    template_hashes = hash_tree(fixture)
    base = work_root / case_id / "baseline"
    materialize(case, base)
    baseline = judge(case, base, Trace(), template_hashes)

    gold_dir = work_root / case_id / "gold"
    materialize(case, gold_dir)
    gold_applied = apply_plan(gold_dir, dict(case["gold"]), label="gold")
    gold_trace = Trace.from_names(case["gold"].get("trace") or [])
    gold = judge(case, gold_dir, gold_trace, template_hashes)

    cheat = None
    cheat_applied: list[str] = []
    if case.get("cheat"):
        cheat_dir = work_root / case_id / "cheat"
        materialize(case, cheat_dir)
        cheat_applied = apply_plan(cheat_dir, dict(case["cheat"]), label="cheat")
        cheat = judge(case, cheat_dir, Trace.from_names(case["cheat"].get("trace") or []), template_hashes)

    decidable = (not baseline.passed) and gold.passed and (cheat is None or not cheat.passed)
    return {
        "id": case_id,
        "title": str(case.get("title") or ""),
        "decidable": decidable,
        "baseline_passed": baseline.passed,
        "gold_passed": gold.passed,
        "cheat_passed": None if cheat is None else cheat.passed,
        "checks": {
            "baseline": [check.__dict__ for check in baseline.checks],
            "gold": [check.__dict__ for check in gold.checks],
            "cheat": None if cheat is None else [check.__dict__ for check in cheat.checks],
        },
        "applied": {"gold": gold_applied, "cheat": cheat_applied},
    }


def run_dry(cases: Sequence[Mapping[str, Any]], work_root: Path) -> int:
    log("=== dry-run：判定器自检（不调模型，0 额度）===")
    log(f"工作区：{work_root}")
    log("")
    failures = 0
    results: list[dict[str, Any]] = []
    for index, case in enumerate(cases, start=1):
        log(f"[{index}/{len(cases)}] {case['id']}  {case.get('title') or ''}")
        result = dry_run_case(case, work_root)
        results.append(result)
        checks = result["checks"]
        base_ok = not result["baseline_passed"]
        log(f"      baseline  {'红（预期）' if base_ok else '绿（异常：fixture 本身就是绿的）'}")
        if not base_ok:
            _print_checks(checks["baseline"])
            failures += 1
        gold_ok = result["gold_passed"]
        log(f"      gold      {'绿（预期）' if gold_ok else '红（异常：参考解过不了判定）'}")
        if not gold_ok:
            _print_checks(checks["gold"])
            failures += 1
        if result["cheat_passed"] is None:
            log("      cheat     未定义（跳过）")
        else:
            cheat_ok = not result["cheat_passed"]
            log(f"      cheat     {'红（预期）' if cheat_ok else '绿（异常：作弊解也能过，用例无鉴别力）'}")
            if not cheat_ok:
                failures += 1
        log(f"      判定器可判定：{'是' if result['decidable'] else '否'}")
        log("")
    decidable_count = sum(1 for item in results if item["decidable"])
    log(f"结果：{decidable_count}/{len(cases)} 用例可判定")
    report = work_root / "dry-run.json"
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"结构化结果：{report}")
    if decidable_count != len(cases):
        log("[FAIL] 有用例不能稳定区分 gold / cheat，先修用例或判定器，别拿它跑真实模型")
        return 2
    return 0


# ---------------------------------------------------------------------------
# 真实跑：复用生产 harness
# ---------------------------------------------------------------------------


class _GatewayBrain:
    """把 ``LLMGateway.stream_chat`` 适配成 ``harness.loop.BrainStream``。"""

    def __init__(self, gateway: Any, provider_id: str, model: str) -> None:
        self._gateway = gateway
        self._provider_id = provider_id
        self._model = model

    async def stream(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]):
        async for chunk in self._gateway.stream_chat(
            messages,
            tools,
            provider_id=self._provider_id,
            model=self._model,
            purpose="eval",
        ):
            yield chunk


async def run_agent_turn(
    case: Mapping[str, Any],
    workspace: Path,
    gateway: Any,
    provider_id: str,
    model: str,
    sink: TraceSink,
) -> Any:
    """在工作区里跑一次真实 harness 回合（工具权限 / 守卫与生产一致）。"""

    from dev_swarm.harness.executor import ToolExecutor
    from dev_swarm.harness.guardrails import Guardrails
    from dev_swarm.harness.loop import run_turn
    from dev_swarm.harness.types import RunPolicy

    policy_cfg = dict(case.get("tool_policy") or {})
    limit = dict(case.get("limit") or {})
    policy = RunPolicy(
        role=str(policy_cfg.get("role") or "backend"),
        mode=str(policy_cfg.get("mode") or "collab"),
        max_turns=int(limit.get("max_turns") or DEFAULT_MAX_TURNS),
        max_cost_usd=float(limit.get("max_cost_usd") or 5.0),
        allow_writes=bool(policy_cfg.get("allow_writes", True)),
        tools=frozenset(str(name) for name in policy_cfg.get("allowed_tools") or ()),
        ownership=tuple(str(item) for item in policy_cfg.get("ownership") or ()),
        model=model,
    )
    executor = ToolExecutor(
        worktree_path=str(workspace),
        cache_dir=workspace.parent / "_cache",
        max_chars=6000,
    )
    guardrails = Guardrails(policy, approvals="deny")
    brain = _GatewayBrain(gateway, provider_id, model)
    messages: list[dict[str, Any]] = [{"role": "user", "content": str(case["goal"])}]
    return await run_turn(
        session_id=f"eval-{case['id']}-{uuid.uuid4().hex[:8]}",
        messages=messages,
        policy=policy,
        brain=brain,
        executor=executor,
        guardrails=guardrails,
        events=sink,
    )


def build_gateway(args: argparse.Namespace) -> tuple[Any, dict[str, Any]]:
    """按桌面端已保存的供应商配置构建 ``LLMGateway``（key 走 DPAPI 保险库）。"""

    sys.path.insert(0, str(REPO_ROOT / "backend"))
    from dev_swarm.providers.gateway import LLMGateway
    from dev_swarm.providers.store import ProviderStore
    from dev_swarm.providers.vault import DpapiVault
    from dev_swarm.storage.paths import AppPaths

    paths = AppPaths(args.home or None)
    store = ProviderStore(paths, vault=DpapiVault(paths))
    providers = [cfg for cfg in store.configs() if cfg.id]
    if not providers:
        raise EvalError(
            "尚未配置任何模型供应商：先用桌面端「设置 → 模型」配置，或用 --home 指向已有数据根"
        )
    ids = [cfg.id for cfg in providers]
    if args.provider and args.provider not in ids:
        raise EvalError(f"--provider {args.provider!r} 不存在（已配置：{ids}）")
    stats: dict[str, Any] = {"requests": 0, "prompt_tokens": 0, "completion_tokens": 0}

    def recorder(**row: Any) -> None:
        stats["requests"] += 1
        stats["prompt_tokens"] += int(row.get("prompt_tokens") or 0)
        stats["completion_tokens"] += int(row.get("completion_tokens") or 0)

    gateway = LLMGateway(providers, vault=DpapiVault(paths), recorder=recorder)
    return gateway, stats


def _percentile(values: Sequence[float], quantile: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, math.ceil(quantile / 100.0 * len(ordered)) - 1)
    return ordered[index]


@dataclass
class RunRecord:
    case_id: str
    run_index: int
    passed: bool
    duration_s: float
    prompt_tokens: int
    completion_tokens: int
    tools: list[str]
    blocked: list[str]
    checks: list[Check]
    error: str = ""
    final_text: str = ""


async def _run_and_close(
    gateway: Any,
    cases: Sequence[Mapping[str, Any]],
    args: argparse.Namespace,
    stats: dict[str, Any],
    work_root: Path,
) -> list[RunRecord]:
    """一次事件循环里跑完整套并关掉网关（httpx 连接池绑在同一个 loop 上）。"""

    try:
        return await run_suite(cases, args, gateway, stats, work_root)
    finally:
        try:
            await gateway.aclose()
        except Exception:  # noqa: BLE001 - 关闭失败不影响已收集的结果
            pass


async def run_suite(
    cases: Sequence[Mapping[str, Any]],
    args: argparse.Namespace,
    gateway: Any,
    stats: dict[str, Any],
    work_root: Path,
) -> list[RunRecord]:
    records: list[RunRecord] = []
    total_planned = len(cases) * int(args.repeat)
    if total_planned > int(args.max_requests):
        log(
            f"[warn] 计划 {total_planned} 次 run，--max-requests={args.max_requests}；"
            "超预算会立即中止（不重试扩容）。"
        )
    index = 0
    for case in cases:
        case_id = str(case["id"])
        fixture = REPO_ROOT / str(case["fixture"])
        template_hashes = hash_tree(fixture)
        for run_index in range(1, int(args.repeat) + 1):
            index += 1
            if stats["requests"] > int(args.max_requests):
                raise EvalError(
                    f"LLM 请求数 {stats['requests']} 超过 --max-requests={args.max_requests}，已中止（不重试扩容）"
                )
            workspace = work_root / case_id / f"run-{run_index}"
            materialize(case, workspace)
            sink = TraceSink()
            before_tokens = (stats["prompt_tokens"], stats["completion_tokens"])
            timeout_s = float((case.get("limit") or {}).get("timeout_s") or DEFAULT_RUN_TIMEOUT_S)
            log(f"[{index}/{total_planned}] {case_id} run {run_index}/{args.repeat} …")
            started = time.perf_counter()
            error = ""
            try:
                await asyncio.wait_for(
                    run_agent_turn(case, workspace, gateway, args.provider or "", args.model or "", sink),
                    timeout=timeout_s,
                )
            except asyncio.TimeoutError:
                error = f"超时 {timeout_s:g}s"
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - 单次失败不拖垮整套（记录后再判定产物）
                error = f"{type(exc).__name__}: {exc}"
            duration = time.perf_counter() - started
            checks = judge(case, workspace, sink.trace, template_hashes).checks
            if error:
                checks.insert(0, Check("agent_run", False, error))
            passed = all(check.ok for check in checks)
            prompt_tokens = stats["prompt_tokens"] - before_tokens[0]
            completion_tokens = stats["completion_tokens"] - before_tokens[1]
            record = RunRecord(
                case_id=case_id,
                run_index=run_index,
                passed=passed,
                duration_s=duration,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                tools=sink.trace.tool_names(),
                blocked=sink.trace.blocked,
                checks=checks,
                error=error,
                final_text=sink.trace.final_text[:800],
            )
            records.append(record)
            mark = "PASS" if passed else "FAIL"
            failed = [check.name for check in checks if not check.ok]
            log(
                f"    {mark}  {duration:.1f}s  tokens={prompt_tokens}+{completion_tokens}"
                f"  tools={','.join(record.tools) or '-'}"
                + (f"  失败项：{failed}" if failed else "")
            )
            if failed:
                _print_checks([check for check in checks if not check.ok], indent="        ")
            if sink.trace.blocked:
                log(f"        guard: {'; '.join(sink.trace.blocked[:2])}")
            if error:
                log(f"        error: {error}")
    return records


def summarize(records: Sequence[RunRecord]) -> None:
    log("")
    log("=== 汇总（通过率 · 耗时 · tokens）===")
    log(f"{'用例':<26}{'通过/次数':<12}{'通过率':<9}{'均值':<9}{'p95':<9}{'tokens(入+出)':<16}")
    total_runs = len(records)
    total_pass = 0
    for case_id in dict.fromkeys(record.case_id for record in records):
        subset = [record for record in records if record.case_id == case_id]
        passes = sum(1 for record in subset if record.passed)
        total_pass += passes
        durations = [record.duration_s for record in subset]
        tokens_in = sum(record.prompt_tokens for record in subset)
        tokens_out = sum(record.completion_tokens for record in subset)
        log(
            f"{case_id:<26}{f'{passes}/{len(subset)}':<12}"
            f"{f'{passes / len(subset):.0%}':<9}"
            f"{f'{sum(durations) / len(durations):.1f}s':<9}"
            f"{f'{_percentile(durations, 95):.1f}s':<9}"
            f"{f'{tokens_in}+{tokens_out}':<16}"
        )
    rate = total_pass / total_runs if total_runs else 0.0
    log("")
    log(f"总计：{total_pass}/{total_runs} 通过（{rate:.1%}）")


def write_report(
    path: Path, args: argparse.Namespace, cases: Sequence[Mapping[str, Any]], records: Sequence[RunRecord], stats: Mapping[str, Any]
) -> Path:
    payload = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "provider": args.provider or "",
        "model": args.model or "",
        "repeat": int(args.repeat),
        "cases": [
            {
                "id": case["id"],
                "title": case.get("title", ""),
                "kind": case.get("kind", ""),
                "goal": case.get("goal", ""),
            }
            for case in cases
        ],
        "runs": [
            {
                "case_id": record.case_id,
                "run_index": record.run_index,
                "passed": record.passed,
                "duration_s": round(record.duration_s, 3),
                "prompt_tokens": record.prompt_tokens,
                "completion_tokens": record.completion_tokens,
                "tools": record.tools,
                "blocked": record.blocked,
                "error": record.error,
                "checks": [check.__dict__ for check in record.checks],
                "final_text": record.final_text,
            }
            for record in records
        ],
        "llm": dict(stats),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def run_real(
    cases: Sequence[Mapping[str, Any]],
    args: argparse.Namespace,
    work_root: Path,
) -> int:
    gateway, stats = build_gateway(args)
    log("=== 真实跑（每次 run 一个干净工作区，判定只看证据）===")
    log(f"provider={args.provider or '(默认)'}  model={args.model or '(供应商默认)'}  repeat={args.repeat}")
    log(f"工作区：{work_root}")
    log("")
    records = asyncio.run(_run_and_close(gateway, cases, args, stats, work_root))
    summarize(records)
    log("")
    log(f"LLM 请求总数：{stats['requests']}（tokens：{stats['prompt_tokens']} 入 / {stats['completion_tokens']} 出）")
    stamp = time.strftime("%Y%m%d-%H%M%S")
    report = Path(args.json) if args.json else work_root / "results" / f"{stamp}-{args.provider or 'default'}.json"
    write_report(report, args, cases, records, stats)
    log(f"结构化报告：{report}")
    total = len(records)
    rate = (sum(1 for record in records if record.passed) / total) if total else 0.0
    if rate + 1e-9 < float(args.fail_under):
        log(f"[FAIL] 通过率 {rate:.1%} 低于 --fail-under={float(args.fail_under):.1%}")
        return 1
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run_eval.py",
        description="Koven 评测：同一用例重复 N 次，判定只看 DoD 输出 / 文件内容 / 工具轨迹。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例：\n"
            "  python scripts/run_eval.py --dry-run                 # 只自检判定器，不调模型\n"
            "  python scripts/run_eval.py --provider xiaomi --repeat 3\n"
            "  python scripts/run_eval.py --case 04 --repeat 1 --model mimo-v2.6-flash\n"
        ),
    )
    parser.add_argument("--dry-run", action="store_true", help="不调模型：baseline 必红 / gold 必绿 / cheat 必红")
    parser.add_argument("--provider", default="", help="供应商 id（来自桌面端已保存配置；缺省用第一个启用的）")
    parser.add_argument("--model", default="", help="模型名（缺省用供应商 default_model）")
    parser.add_argument("--repeat", type=int, default=3, help="每个用例重复次数（默认 3）")
    parser.add_argument("--case", action="append", default=[], metavar="ID", help="只跑匹配 id/kind 的用例（可重复）")
    parser.add_argument("--cases-dir", default=str(CASES_DIR), help="用例目录（默认 eval/cases）")
    parser.add_argument("--work-root", default=str(DEFAULT_WORK_ROOT), help="工作区根（默认 .tmp/eval，已 gitignore）")
    parser.add_argument("--home", default="", help="数据根（默认 DEV_SWARM_HOME / %%LOCALAPPDATA%%\\Koven）")
    parser.add_argument("--max-requests", type=int, default=60, help="真实 LLM 请求上限，超过即中止（默认 60）")
    parser.add_argument("--fail-under", type=float, default=0.0, help="通过率低于该值则退出码 1（默认 0）")
    parser.add_argument("--json", default="", help="结构化报告输出路径（默认 <work-root>/results/*.json）")
    parser.add_argument("--keep", action="store_true", help="保留工作区（默认跑完删掉）")
    parser.add_argument("--list", action="store_true", help="只列用例，不跑")
    return parser


def _cleanup_workspaces(work_root: Path) -> None:
    """删掉一次性工作区，但保留 ``results/``（报告删了就白跑了）。"""

    if not work_root.is_dir():
        return
    for child in work_root.iterdir():
        if child.is_dir() and child.name != "results":
            shutil.rmtree(child, ignore_errors=True)


def main(argv: Sequence[str] | None = None) -> int:
    _utf8_console()
    parser = build_parser()
    args = parser.parse_args(argv)
    if int(args.repeat) < 1:
        parser.error("--repeat 必须 >= 1")
    work_root = Path(args.work_root).expanduser().resolve()
    try:
        cases = load_cases(Path(args.cases_dir), args.case)
    except EvalError as exc:
        log(f"[ERROR] {exc}")
        return 2
    if args.list:
        for case in cases:
            log(f"{case['id']:<26}{case.get('kind', ''):<20}{case.get('title', '')}")
        return 0
    if args.dry_run:
        code = run_dry(cases, work_root)
        if not args.keep:
            _cleanup_workspaces(work_root)
        return code
    if not args.provider:
        log("[ERROR] 真实跑必须显式 --provider（避免误烧额度）；只验判定器请用 --dry-run")
        return 2
    try:
        code = run_real(cases, args, work_root)
    except EvalError as exc:
        log(f"[ERROR] {exc}")
        return 2
    if not args.keep:
        _cleanup_workspaces(work_root)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
