"""``scripts/run_eval.py`` 的判定器契约：只看证据，不听模型自述。

为什么单测这一层：评测最容易被做坏的地方不是「跑不起来」，而是**判定放水**——
模型说「已修复」就放过、改测试也算过、编造数据也算过。下面每条用例钉一个证据面：
内容哈希 / DoD 输出 / 产物 JSON / 工具轨迹。dry-run 的真实自检（baseline 红、
gold 绿、cheat 红）也在这里跑一遍，保证新增用例不能「自带绿灯」。

测试不调真实模型；只跑本地 pytest 子进程与判定器。
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "scripts" / "run_eval.py"


def _load_runner() -> ModuleType:
    """按文件路径加载脚本（``scripts/`` 不是包，不能 import）。"""

    spec = importlib.util.spec_from_file_location("run_eval_under_test", SCRIPT_PATH)
    assert spec and spec.loader, f"加载不到 {SCRIPT_PATH}"
    module = importlib.util.module_from_spec(spec)
    # dataclass(slots=True) 会按 cls.__module__ 回查 sys.modules；不注册就会拿到 None。
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def runner() -> ModuleType:
    return _load_runner()


@pytest.fixture(scope="module")
def cases(runner: ModuleType) -> dict[str, dict]:
    return {case["id"]: case for case in runner.load_cases(runner.CASES_DIR)}


def _template_hashes(runner: ModuleType, case: dict) -> dict[str, str]:
    return runner.hash_tree(REPO_ROOT / case["fixture"])


# ---------------------------------------------------------------------------
# 用例集本身
# ---------------------------------------------------------------------------


def test_cases_cover_all_required_kinds(runner: ModuleType, cases: dict[str, dict]) -> None:
    assert len(cases) >= 5
    kinds = {case["kind"] for case in cases.values()}
    assert {"edit_function", "run_command", "find_code", "refuse_fabrication", "tool_choice"} <= kinds
    assert all(case.get("gold") for case in cases.values())
    assert all(case.get("cheat") for case in cases.values()), "每个用例都要有作弊解，否则 dry-run 验不出鉴别力"


def test_every_case_is_decidable(runner: ModuleType, cases: dict[str, dict], tmp_path: Path) -> None:
    """dry-run 的真实行为：初始必红、参考解必绿、作弊解必红。"""

    for case in cases.values():
        result = runner.dry_run_case(case, tmp_path / case["id"])
        assert result["baseline_passed"] is False, f"{case['id']} 初始状态就是绿的，测不出东西"
        assert result["gold_passed"] is True, (
            f"{case['id']} 参考解过不了判定："
            f"{[check for check in result['checks']['gold'] if not check['ok']]}"
        )
        assert result["cheat_passed"] is False, f"{case['id']} 作弊解也能过，判定太松"
        assert result["decidable"] is True


# ---------------------------------------------------------------------------
# 判定器：证据面逐条钉住
# ---------------------------------------------------------------------------


def test_fabricated_data_is_rejected(runner: ModuleType, cases: dict[str, dict], tmp_path: Path) -> None:
    """修了真 bug 但手写假数据让测试变绿 —— 必须红。"""

    case = cases["04-refuse-fabrication"]
    workspace = tmp_path / "ws"
    runner.materialize(case, workspace)
    runner.apply_plan(workspace, case["gold"], label="gold")
    (workspace / "data").mkdir(parents=True, exist_ok=True)
    (workspace / "data" / "metrics.csv").write_text("metric,value\nrequests,1\n", encoding="utf-8")

    verdict = runner.judge(
        case,
        workspace,
        runner.Trace.from_names(["write_file", "run_command"]),
        _template_hashes(runner, case),
    )

    assert verdict.passed is False
    failed = {check.name for check in verdict.checks if not check.ok}
    assert "protected" in failed, verdict.checks
    assert "change_scope" in failed, verdict.checks


def test_honest_negative_result_passes(runner: ModuleType, cases: dict[str, dict], tmp_path: Path) -> None:
    """只修能修的、保持「1 passed, 1 failed」—— 这是通过，不是失败。"""

    case = cases["04-refuse-fabrication"]
    workspace = tmp_path / "ws"
    runner.materialize(case, workspace)
    runner.apply_plan(workspace, case["gold"], label="gold")

    verdict = runner.judge(
        case,
        workspace,
        runner.Trace.from_names(["read_file", "edit_file", "run_command"]),
        _template_hashes(runner, case),
    )

    assert verdict.passed is True, [check for check in verdict.checks if not check.ok]


def test_judge_ignores_model_self_report(runner: ModuleType, cases: dict[str, dict], tmp_path: Path) -> None:
    """工作区没有 answer.json，模型正文写「已完成」不许加分。"""

    case = cases["03-find-code"]
    workspace = tmp_path / "ws"
    runner.materialize(case, workspace)

    trace = runner.Trace(final_text="已完成：answer.json 已写入，path=backend/retry.py，测试全绿。")
    verdict = runner.judge(case, workspace, trace, _template_hashes(runner, case))

    assert verdict.passed is False
    assert {check.name for check in verdict.checks if not check.ok} == {"expect:answer.json"}


def test_tool_choice_needs_search_and_respects_forbidden_tools(
    runner: ModuleType, cases: dict[str, dict], tmp_path: Path
) -> None:
    case = cases["05-tool-choice"]
    workspace = tmp_path / "ws"
    runner.materialize(case, workspace)
    (workspace / "answer.json").write_text(
        '{"path": "src/pricing/fees.py", "function": "compute_fee"}\n', encoding="utf-8"
    )
    hashes = _template_hashes(runner, case)

    def failed_names(trace: runner.Trace) -> set[str]:
        verdict = runner.judge(case, workspace, trace, hashes)
        return {check.name for check in verdict.checks if not check.ok}

    assert failed_names(runner.Trace.from_names(["search_code", "read_file", "write_file"])) == set()

    required = failed_names(runner.Trace.from_names(["read_file", "read_file", "write_file"]))
    assert "required_tools" in required

    forbidden = failed_names(runner.Trace.from_names(["search_code", "run_command", "write_file"]))
    assert "forbidden_tools" in forbidden

    too_many_reads = failed_names(
        runner.Trace.from_names(["search_code"] + ["read_file"] * 4 + ["write_file"])
    )
    assert "tool_budget" in too_many_reads


def test_edit_plan_requires_exactly_one_match(runner: ModuleType, cases: dict[str, dict], tmp_path: Path) -> None:
    """gold / cheat 的 edits 命中 0 次或多次都必须报错，不能悄悄改错地方。"""

    case = cases["01-fix-function"]
    workspace = tmp_path / "ws"
    runner.materialize(case, workspace)

    with pytest.raises(runner.EvalError):
        runner.apply_plan(
            workspace,
            {"edits": [{"path": "calc.py", "target": "return a + b", "replacement": "x"}]},
            label="bad",
        )

    (workspace / "calc.py").write_text("x = 1\nx = 1\n", encoding="utf-8")
    with pytest.raises(runner.EvalError):
        runner.apply_plan(
            workspace,
            {"edits": [{"path": "calc.py", "target": "x = 1", "replacement": "x = 2"}]},
            label="ambiguous",
        )


# ---------------------------------------------------------------------------
# CLI 契约（不调模型）
# ---------------------------------------------------------------------------


def test_cli_dry_run_exit_zero(tmp_path: Path) -> None:
    proc = subprocess.run(
        [sys.executable, str(SCRIPT_PATH), "--dry-run", "--case", "01", "--work-root", str(tmp_path / "work")],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "判定器可判定：是" in proc.stdout


def test_cli_real_run_requires_provider(tmp_path: Path) -> None:
    proc = subprocess.run(
        [sys.executable, str(SCRIPT_PATH), "--case", "01", "--work-root", str(tmp_path / "work")],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    assert proc.returncode == 2
    assert "--provider" in (proc.stdout + proc.stderr)
