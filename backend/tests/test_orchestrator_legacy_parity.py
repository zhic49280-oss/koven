"""P0-05 → P3-04 核心编排回归清单的「登记校验」（数据驱动，不写 skip 空测试）。

本文件不提前伪造 35 个空测试。它锁定三件事，任何一件漂移都会立刻失败：

1. :data:`LEGACY_CASES` 恰好 35 项，且 ``id`` 1..35、``source_test`` 与只读参考仓
   ``tests/test_dev_swarm.py`` 中全部 ``def test_`` 函数**同序一一对应、无重无漏**；
2. :data:`LEGACY_CASES` 与 ``docs/design/legacy_parity_matrix.md`` 的 35 行表格
   **双向一致**（函数名 / 场景 / P3-04 目标测试名逐字相同）；
3. 目标测试名唯一、可被 pytest 收集，且命名规则 ``test_parity_<源函数名去掉 test_>``
   可机械回溯到源用例。

参考仓路径可用环境变量 ``DEV_SWARM_REF_REPO`` 覆盖；默认指向只读参考仓，
不复制、不改写源文件。
"""

from __future__ import annotations

import ast
import asyncio
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator, Mapping

import pytest

from dev_swarm.core.db import SwarmDB
from dev_swarm.core.merge_queue import MergeQueue
from dev_swarm.core.mode_policy import MODE_POLICY, policy_for
from dev_swarm.core.orchestrator import (
    CARD_ROLES,
    parse_shortcut,
    extract_repo_path,
    is_readonly_audit_intent,
)
from dev_swarm.core.skill_loader import build_worker_context, select_skill_files
from dev_swarm.roles.registry import (
    AUXILIARY_TASK_SPECS,
    BUILT_IN_ROLES,
    list_roles_payload,
    role_toolsets,
)
from dev_swarm.runtime.interfaces import WorkerResult
from dev_swarm.schemas import RunMode
from dev_swarm.storage.paths import AppPaths
from fakes import FakeAgentRuntime

from orchestrator_support import (
    build_partial_db,
    make_orchestrator,
    make_project_session,
    open_db,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
REF_REPO = Path(os.environ.get("DEV_SWARM_REF_REPO", r"E:\vscode\hermes-dev-swarm"))
REF_SOURCE = REF_REPO / "tests" / "test_dev_swarm.py"
MATRIX_PATH = REPO_ROOT / "docs" / "design" / "legacy_parity_matrix.md"
EXPECTED_CASES = 35
TARGET_PREFIX = "test_parity_"


def _collect_source_tests(body: list[ast.stmt]) -> list[str]:
    """Walk module/class bodies in source order and collect ``test_*`` functions."""
    names: list[str] = []
    for node in body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
            names.append(node.name)
        elif isinstance(node, ast.ClassDef):
            names.extend(_collect_source_tests(node.body))
    return names


def _source_test_names() -> list[str]:
    if not REF_SOURCE.is_file():
        # CI 上没有那份参考仓副本：跳过而不是失败，避免把「环境缺件」误报成回归。
        pytest.skip(
            f"参考仓源文件不存在：{REF_SOURCE}（本机应有 E:/vscode/hermes-dev-swarm，"
            "或用 DEV_SWARM_REF_REPO 指定）"
        )
    tree = ast.parse(REF_SOURCE.read_text(encoding="utf-8"))
    return _collect_source_tests(tree.body)


def _matrix_rows() -> list[dict[str, str]]:
    assert MATRIX_PATH.is_file(), f"矩阵文件不存在：{MATRIX_PATH}"
    rows: list[dict[str, str]] = []
    for line_no, line in enumerate(MATRIX_PATH.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.lstrip().startswith("|"):
            continue
        cells = [cell.strip().strip("`").strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) != 4 or not cells[0].isdigit():
            continue
        rows.append(
            {
                "id": cells[0],
                "source_test": cells[1],
                "scenario": cells[2],
                "target": cells[3],
                "line": str(line_no),
            }
        )
    return rows


def _announce(request: pytest.FixtureRequest, message: str) -> None:
    reporter = request.config.pluginmanager.getplugin("terminalreporter")
    if reporter is not None:
        reporter.write_line(message, bold=True)
        return
    print(message)


def test_legacy_cases_cover_every_source_test() -> None:
    names = _source_test_names()
    assert len(names) == EXPECTED_CASES, (
        f"源仓 test_dev_swarm.py 现有 {len(names)} 个 def test_，"
        f"登记基线固定为 {EXPECTED_CASES}；若源仓确已变更，必须同步矩阵与 LEGACY_CASES。"
    )
    assert len(set(names)) == EXPECTED_CASES, "源仓存在重名 def test_"

    assert len(LEGACY_CASES) == EXPECTED_CASES
    assert [case["id"] for case in LEGACY_CASES] == list(range(1, EXPECTED_CASES + 1))
    # 同序比对同时保证「一一对应、无重复、无遗漏」
    assert [case["source_test"] for case in LEGACY_CASES] == names

    registered = {case["source_test"] for case in LEGACY_CASES}
    assert registered == set(names), f"漏登记={sorted(set(names) - registered)} 多登记={sorted(registered - set(names))}"

    targets = [case["target"] for case in LEGACY_CASES]
    assert len(set(targets)) == EXPECTED_CASES, "P3-04 目标测试名必须唯一"
    for case in LEGACY_CASES:
        assert case["target"].startswith(TARGET_PREFIX), case
        assert case["target"][len(TARGET_PREFIX):] == case["source_test"][len("test_"):], case
        assert case["scenario"].strip(), f"#{case['id']} 缺少场景描述"


def test_matrix_document_matches_legacy_cases(request: pytest.FixtureRequest) -> None:
    rows = _matrix_rows()
    assert len(rows) == EXPECTED_CASES, f"矩阵应有 {EXPECTED_CASES} 行，实际 {len(rows)} 行"
    assert [int(row["id"]) for row in rows] == list(range(1, EXPECTED_CASES + 1))

    rows_by_id = {int(row["id"]): row for row in rows}
    cases_by_id = {case["id"]: case for case in LEGACY_CASES}
    assert set(rows_by_id) == set(cases_by_id)

    for case_id in sorted(cases_by_id):
        row, case = rows_by_id[case_id], cases_by_id[case_id]
        assert row["source_test"] == case["source_test"], f"#{case_id} 源函数名不一致（矩阵第 {row['line']} 行）"
        assert row["scenario"] == case["scenario"], f"#{case_id} 场景描述不一致（矩阵第 {row['line']} 行）"
        assert row["target"] == case["target"], f"#{case_id} 目标测试名不一致（矩阵第 {row['line']} 行）"

    assert {row["source_test"] for row in rows} == {case["source_test"] for case in LEGACY_CASES}

    _announce(
        request,
        f"[P0-05] legacy parity mapping: {len(rows)}/{EXPECTED_CASES} rows verified against {REF_SOURCE}",
    )
    if request.config.option.verbose > 0:
        for case in LEGACY_CASES:
            _announce(request, f"[P0-05] #{case['id']:02d} {case['source_test']} -> {case['target']}")


LEGACY_CASES: list[dict[str, Any]] = [
    {
        "id": 1,
        "source_test": "test_wal_crud_and_atomic_wave_advance",
        "scenario": 'WAL 模式下 run/card CRUD 正常，同一 wave 的 try_claim_wave_advance 仅首次成功（CAS 原子抢占）。',
        "target": "test_parity_wal_crud_and_atomic_wave_advance",
    },
    {
        "id": 2,
        "source_test": "test_startup_reconciliation_marks_inflight_cards_interrupted",
        "scenario": '启动 reconcile 把 developing/review 卡置 interrupted、已完成卡保持 done，run 置 paused。',
        "target": "test_parity_startup_reconciliation_marks_inflight_cards_interrupted",
    },
    {
        "id": 3,
        "source_test": "test_legacy_db_without_controller_session_id_migrates_cleanly",
        "scenario": '旧库缺 controller_session_id 列时自动迁移补列与索引，并能按 session_key 找回活跃 run。',
        "target": "test_parity_legacy_db_without_controller_session_id_migrates_cleanly",
    },
    {
        "id": 4,
        "source_test": "test_zero_global_skills_and_safe_toolset_intersection",
        "scenario": '所有角色能力组不含 skills，且与父会话工具集求交只收窄不放宽（父级缺 dev-swarm 时安全省略）。',
        "target": "test_parity_zero_global_skills_and_safe_toolset_intersection",
    },
    {
        "id": 5,
        "source_test": "test_stage_and_ui_mode_routing_with_size_cap",
        "scenario": 'frontend/backend/verifier 按 stage 与 ui_mode 命中正确私有技能，超大契约+AGENTS.md 下上下文仍不超预算。',
        "target": "test_parity_stage_and_ui_mode_routing_with_size_cap",
    },
    {
        "id": 6,
        "source_test": "test_full_lifecycle_approval_gate_goal_wakeup_and_breakers",
        "scenario": 'collab 全生命周期：派发前审批门禁、锁契约自动批准、wave 结算仅一次唤醒、成本与打回熔断器生效。',
        "target": "test_parity_full_lifecycle_approval_gate_goal_wakeup_and_breakers",
    },
    {
        "id": 7,
        "source_test": "test_pre_tool_call_blocks_destructive_commands_and_allows_safe_ones",
        "scenario": 'pre_tool_call 对 4 类危险命令返回 block 并把卡片置 blocked，安全命令放行。',
        "target": "test_parity_pre_tool_call_blocks_destructive_commands_and_allows_safe_ones",
    },
    {
        "id": 8,
        "source_test": "test_rest_endpoints_end_to_end",
        "scenario": 'REST health/roles/runs/detail/approve/reply/pause/resume 端到端返回 200 且字段正确。',
        "target": "test_parity_rest_endpoints_end_to_end",
    },
    {
        "id": 9,
        "source_test": "test_desktop_plugin_js_allowlist_and_syntax",
        "scenario": 'desktop/plugin.js 仅允许 SDK/react 导入、无 eval/Function/import.meta，node --check 通过。',
        "target": "test_parity_desktop_plugin_js_allowlist_and_syntax",
    },
    {
        "id": 10,
        "source_test": "test_aux_tasks_count",
        "scenario": 'AUXILIARY_TASK_SPECS 恰好 7 个角色任务槽。',
        "target": "test_parity_aux_tasks_count",
    },
    {
        "id": 11,
        "source_test": "test_post_runs_and_merge_retry_endpoints",
        "scenario": 'POST /runs 创建 goal 运行；merge 冲突条目经 retry 接口回到 queued。',
        "target": "test_parity_post_runs_and_merge_retry_endpoints",
    },
    {
        "id": 12,
        "source_test": "test_empty_run_approve_guard_and_session_bind",
        "scenario": '空 run 绑定 controller session 后可 approve，唤醒文案提示 0 卡并引导 lock_contract。',
        "target": "test_parity_empty_run_approve_guard_and_session_bind",
    },
    {
        "id": 13,
        "source_test": "test_multi_run_counts_and_card_crud_endpoints",
        "scenario": '多 run 并存时 card_counts 正确；卡片/运行 DELETE、POST 别名与 batch-delete 一致生效。',
        "target": "test_parity_multi_run_counts_and_card_crud_endpoints",
    },
    {
        "id": 14,
        "source_test": "test_repo_path_extraction_and_readonly_intent",
        "scenario": '_extract_repo_path 从自然语言提取存在的目录/文件并回退，_is_readonly_audit_intent 区分只读与实现意图。',
        "target": "test_parity_repo_path_extraction_and_readonly_intent",
    },
    {
        "id": 15,
        "source_test": "test_slash_auto_audit_and_end_to_end_lightweight_audit_flow",
        "scenario": '/audit 自动建 audit run；audit 模式派发不建 merge、结算一次唤醒，advance 后自动完成。',
        "target": "test_parity_slash_auto_audit_and_end_to_end_lightweight_audit_flow",
    },
    {
        "id": 16,
        "source_test": "test_same_card_verifier_reject_and_approve_loop_with_goal_wakeups",
        "scenario": '同一张卡先开发后审查：REJECT 回 contract/rejection 并再次唤醒，重试 APPROVE 后 done 且入 merge queue。',
        "target": "test_parity_same_card_verifier_reject_and_approve_loop_with_goal_wakeups",
    },
    {
        "id": 17,
        "source_test": "test_watchdog_stall_controller_cost_and_slash_commands",
        "scenario": '/swarm goal 建 planning run、总控成本记账、watchdog 把停滞卡标 blocked、/status 输出 run id。',
        "target": "test_parity_watchdog_stall_controller_cost_and_slash_commands",
    },
    {
        "id": 18,
        "source_test": "test_serial_merge_clean_and_conflict",
        "scenario": '真实 git 仓串行 merge：干净分支 rebase+验证+合并成功；冲突分支返回 conflict 且主分支保持原样。',
        "target": "test_parity_serial_merge_clean_and_conflict",
    },
    {
        "id": 19,
        "source_test": "test_health_contract_and_batch_delete_with_not_found",
        "scenario": 'health 返回 capabilities 清单，按 session_key 过滤 runs，批量删除返回 deleted/not_found/count。',
        "target": "test_parity_health_contract_and_batch_delete_with_not_found",
    },
    {
        "id": 20,
        "source_test": "test_post_message_tool_and_rest_with_role_attribution",
        "scenario": 'worker/architect/人类经工具与 REST 发 board message 时正确推断 from_role、card_id 与 @to_role 前缀。',
        "target": "test_parity_post_message_tool_and_rest_with_role_attribution",
    },
    {
        "id": 21,
        "source_test": "test_worker_blocked_from_coordinator_tools_but_allowed_post_message",
        "scenario": 'worker 会话调用 6 个协调者工具被 block，devswarm_post_message/status 放行。',
        "target": "test_parity_worker_blocked_from_coordinator_tools_but_allowed_post_message",
    },
    {
        "id": 22,
        "source_test": "test_architect_delegation_guard_blocks_exec_and_bulk_reads",
        "scenario": '架构师禁写/禁终端/禁浏览器，直读仅前 3 次放行第 4 次 block；非本 run 与子 worker 会话不受限。',
        "target": "test_parity_architect_delegation_guard_blocks_exec_and_bulk_reads",
    },
    {
        "id": 23,
        "source_test": "test_init_run_readonly_auto_audit_and_approve_empty_unbound_400",
        "scenario": 'tool_init_run 对只读意图自动选 audit（显式 goal 保持），空卡且未绑会话的 approve 返回 400/错误。',
        "target": "test_parity_init_run_readonly_auto_audit_and_approve_empty_unbound_400",
    },
    {
        "id": 24,
        "source_test": "test_lock_contract_rejects_empty_cards_and_inserts_zero_messages",
        "scenario": 'lock_contract 拒绝空 cards/非法元素并返回合法角色清单，不写任何 board message，run 仍 planning。',
        "target": "test_parity_lock_contract_rejects_empty_cards_and_inserts_zero_messages",
    },
    {
        "id": 25,
        "source_test": "test_add_message_deduplicates_consecutive_identical_messages",
        "scenario": '连续相同 author/kind/body（含首尾空白）复用 seq 不重复入库，不同正文正常新增。',
        "target": "test_parity_add_message_deduplicates_consecutive_identical_messages",
    },
    {
        "id": 26,
        "source_test": "test_card_comments_get_and_post_persist_wake_and_isolate_by_card_id",
        "scenario": '卡片评论投递到 live worker+controller 或仅唤醒 controller，GET 按 card_id 严格隔离。',
        "target": "test_parity_card_comments_get_and_post_persist_wake_and_isolate_by_card_id",
    },
    {
        "id": 27,
        "source_test": "test_post_message_from_user_wakes_controller_and_accepts_body_author_aliases",
        "scenario": '用户 board 消息唤醒已绑定 controller（woke_controller），无绑定则 saved；兼容 body/author 字段别名。',
        "target": "test_parity_post_message_from_user_wakes_controller_and_accepts_body_author_aliases",
    },
    {
        "id": 28,
        "source_test": "test_security_and_docs_roles_skills_and_orchestrator",
        "scenario": 'security/docs 角色注册、只读能力组、技能路由与 lock_contract/post_message 全链路可用。',
        "target": "test_parity_security_and_docs_roles_skills_and_orchestrator",
    },
    {
        "id": 29,
        "source_test": "test_strict_session_isolation_runs_endpoint_and_dual_session_binding",
        "scenario": '按 session_key/session_id 查询 runs 严格隔离无串台，PATCH session 只改 controller_session_id。',
        "target": "test_parity_strict_session_isolation_runs_endpoint_and_dual_session_binding",
    },
    {
        "id": 30,
        "source_test": "test_slash_command_triggers_kickoff_and_pre_llm_call_sustains_orchestrator_context",
        "scenario": '/swarm 口令唤起初次 kickoff，同会话后续 pre_llm_call 注入 Architect 上下文，子/无关/已完成会话不注入。',
        "target": "test_parity_slash_command_triggers_kickoff_and_pre_llm_call_sustains_orchestrator_context",
    },
    {
        "id": 31,
        "source_test": "test_real_live_state_for_empty_vs_active_runs",
        "scenario": '空 run 不报 is_live；developing 卡时 is_live/active_workers 正确；review 待审为 pending_review 且 idle。',
        "target": "test_parity_real_live_state_for_empty_vs_active_runs",
    },
    {
        "id": 32,
        "source_test": "test_config_yaml_role_routing_respected",
        "scenario": '配置中 dev_swarm_verifier 的 provider/model 只作用于 verifier，其他角色回退 (None, None)。',
        "target": "test_parity_config_yaml_role_routing_respected",
    },
    {
        "id": 33,
        "source_test": "test_collab_mode_wakes_controller_with_blocker_reasons_when_wave_settles",
        "scenario": 'collab 模式 wave 结算即使部分失败也唤醒总控，文案含 done/blocked 计数与 BLOCKED 原因。',
        "target": "test_parity_collab_mode_wakes_controller_with_blocker_reasons_when_wave_settles",
    },
    {
        "id": 34,
        "source_test": "test_lock_contract_bumps_dependent_waves_and_dispatch_defers_unfinished_deps",
        "scenario": 'depends_on 按标题把依赖卡顶到后续 wave，未完成依赖使提前派发 defer，完成后正常派发。',
        "target": "test_parity_lock_contract_bumps_dependent_waves_and_dispatch_defers_unfinished_deps",
    },
    {
        "id": 35,
        "source_test": "test_role_alias_normalization_and_missing_role_guard",
        "scenario": '别名 analyst/ui/be/sec/writer/qa 归一化为 6 个标准角色；非 audit 缺 role 报错、audit 缺省推断 researcher。',
        "target": "test_parity_role_alias_normalization_and_missing_role_guard",
    },
]


# ===========================================================================
# P3-04：35 项核心编排回归（全部跑在 FakeAgentRuntime + 真 SQLite 上）
#
# 迁移说明（诚实登记差异）：
# - 旧仓用例经 Hermes 插件 ``ctx`` / ``subagent_lifecycle`` / REST 面板驱动；
#   本仓把同一**编排语义**迁到 ``DevSwarmOrchestrator`` + ``FakeAgentRuntime``。
# - 「批准开干」门禁已被 05 P3-04 红线明文禁止，同名用例断言改为
#   「派发无需批准，锁契约自动 plan_approved=1」。
# - REST 层属 P4，本文件用编排服务同语义接口（orchestrator.*）+ 真 DB 断言。
# ===========================================================================


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    home = tmp_path / "home"
    monkeypatch.setenv("DEV_SWARM_HOME", str(home))
    db = open_db(home)
    runtime = FakeAgentRuntime(project_id="proj-p304")
    root = tmp_path / "repo"
    root.mkdir()
    ctx = make_project_session(db, root)
    orch = make_orchestrator(db, runtime, home=home, repo_root=str(root))
    snapshot = SimpleNamespace(
        db=db,
        runtime=runtime,
        orch=orch,
        session=str(ctx["session"]["id"]),
        project=ctx["project"],
        root=root,
        home=home,
    )
    try:
        yield snapshot
    finally:
        db.close()


async def _dispatch(env: SimpleNamespace, run_id: str, wave: int = 1, orch: Any = None) -> dict[str, Any]:
    target = orch or env.orch
    out = target.dispatch_wave({"run_id": run_id, "wave": wave})
    await target.wait_wave(run_id, wave)
    return out


def _new_run(env: SimpleNamespace, *, mode: str = "collab", cards: list[dict[str, Any]] | None = None, **extra: Any) -> dict[str, Any]:
    payload = {
        "session_id": env.session,
        "title": extra.pop("title", "P3-04 Run"),
        "goal": extra.pop("goal", "deliver the feature"),
        "mode": mode,
        "cards": cards or [],
        **extra,
    }
    created = env.orch.init_run(payload)
    assert created["ok"], created
    return created["run"]


def test_parity_wal_crud_and_atomic_wave_advance(env: SimpleNamespace) -> None:
    """WAL CRUD + 同一 wave 的 CAS 原子推进。"""

    run = _new_run(env, mode="goal")
    card = env.db.create_card(
        session_id=env.session, run_id=run["id"], role="backend", title="API", goal="Implement API", wave=1
    )
    assert card["status"] == "contract"
    env.db.ensure_wave(env.session, run["id"], 1, status="running")
    assert env.db.try_claim_wave_advance(env.session, run["id"], 1) is True
    assert env.db.try_claim_wave_advance(env.session, run["id"], 1) is False
    assert env.db.is_wave_terminal(env.session, run["id"], 2) is False


def test_parity_startup_reconciliation_marks_inflight_cards_interrupted(env: SimpleNamespace) -> None:
    """启动对账：在途卡 interrupted、已完成卡保持 done、Run 置 paused。"""

    run = _new_run(env)
    dev = env.db.create_card(session_id=env.session, run_id=run["id"], role="backend", title="BE", goal="BE", status="developing")
    rev = env.db.create_card(session_id=env.session, run_id=run["id"], role="verifier", title="QA", goal="QA", status="review")
    done = env.db.create_card(session_id=env.session, run_id=run["id"], role="researcher", title="Recon", goal="Recon", status="done")
    env.db.update_run(env.session, run["id"], phase="running")

    count = env.db.reconcile_interrupted_on_startup()
    assert count == 2
    assert env.db.get_card(env.session, dev["id"])["status"] == "interrupted"
    assert env.db.get_card(env.session, rev["id"])["status"] == "interrupted"
    assert env.db.get_card(env.session, done["id"])["status"] == "done"
    assert env.db.get_run(env.session, run["id"])["phase"] == "paused"


def test_parity_legacy_db_without_controller_session_id_migrates_cleanly(tmp_path: Path) -> None:
    """旧版本 schema 打开即迁移，且能按 controller session key 找回活跃 Run。

    差异登记：旧仓用 ``ALTER TABLE ADD COLUMN`` 修复缺失列；本仓自 v1 起就带
    ``controller_session_id``，故本用例锁定「v5 旧库 → 自动升到当前版本 + 该列与
    索引存在 + ``find_active_run_by_controller`` 可用」。
    """

    db_path = AppPaths(str(tmp_path / "legacy")).db_path
    build_partial_db(db_path, up_to=5)
    db = SwarmDB(db_path)
    try:
        from dev_swarm.core.migrations import MIGRATIONS

        assert db.schema_version == max(version for version, _sql, _desc in MIGRATIONS)
        columns = {row[1] for row in db.connection.execute("PRAGMA table_info(runs)").fetchall()}
        assert "controller_session_id" in columns
        # 旧仓的单列索引 idx_runs_ctrl_session 在本仓被合并进 idx_runs_session；
        # 这里校验真实存在的索引，而不是断言一个本仓没有的索引名。
        index = db.connection.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND name='idx_runs_session'"
        ).fetchone()
        assert index is not None

        project = db.create_project(name="legacy", root_path=str(tmp_path / "repo"))
        session = db.create_session(project_id=project["id"], title="legacy")
        run = db.create_run(
            session_id=session["id"],
            title="Legacy",
            goal="Upgrade cleanly",
            phase="running",
        )
        db.update_run(session["id"], run["id"], controller_session_key="ses_legacy_1")
        found = db.find_active_run_by_controller("ses_legacy_1")
        assert found is not None and found["id"] == run["id"]
        assert found["controller_session_id"] == str(session["id"])
    finally:
        db.close()


def test_parity_zero_global_skills_and_safe_toolset_intersection() -> None:
    """所有角色不继承全局 skills，且与父能力集求交只收窄不放宽。"""

    class _Provider:
        def __init__(self, available: tuple[str, ...]) -> None:
            self._available = available

        def available_toolsets(self, role_id: str) -> tuple[str, ...]:
            return self._available

    parent = ("file", "terminal", "web", "browser", "devswarm", "skills")
    for role_id, spec in BUILT_IN_ROLES.items():
        assert "skills" not in spec.desired_toolsets
        granted = role_toolsets(role_id, _Provider(parent))
        assert "skills" not in granted
        assert set(granted) <= set(parent)
    assert "terminal" not in role_toolsets("security", _Provider(parent))
    assert "terminal" not in role_toolsets("architect", _Provider(parent))
    assert role_toolsets("researcher", _Provider(("file",))) == ("file",)


def test_parity_stage_and_ui_mode_routing_with_size_cap(tmp_path: Path) -> None:
    """阶段/UI 模式技能路由 + 超大契约仍不超上下文预算。"""

    assert select_skill_files("frontend", stage="develop", ui_mode="app") == ["frontend/frontend-design.md"]
    assert select_skill_files("frontend", stage="develop", ui_mode="prototype") == ["frontend/claude-design.md"]
    assert select_skill_files("backend", stage="develop") == ["backend/tdd.md"]
    assert select_skill_files("verifier", stage="ui") == [
        "verifier/verification-before-completion.md",
        "verifier/dogfood-qa.md",
    ]
    huge_contract = "endpoint /v1/orders: " + ("x" * 20_000)
    (tmp_path / "AGENTS.md").write_text("Rule 1: Always run tests.\n" * 200, encoding="utf-8")
    context = build_worker_context(
        role="backend",
        stage="rejection",
        ui_mode="app",
        card={"id": "c-1", "title": "Orders API", "wave": 1, "attempt": 2, "ownership": ["api/orders.py"], "last_rejection_reason": "Missing 404 check"},
        contract_md=huge_contract,
        repo_path=str(tmp_path),
        max_chars=26_000,
        recent_messages=[{"author": "architect", "body": "请 @后端 与 @前端 对齐 /v1/orders 字段。"}],
    )
    assert len(context) <= 26_000
    for marker in ("api/orders.py", "Missing 404 check", "Rule 1: Always run tests.", "systematic-debugging.md"):
        assert marker in context


async def test_parity_full_lifecycle_approval_gate_goal_wakeup_and_breakers(env: SimpleNamespace) -> None:
    """collab 全生命周期：无批准门禁直派、wave 结算只唤醒一次、成本与打回熔断生效。"""

    run = _new_run(
        env,
        mode="collab",
        cards=[{"role": "backend", "title": "JWT Service", "goal": "Implement JWT", "wave": 1, "ownership": ["src/auth.py"]}],
        max_card_rejections=2,
        max_run_cost_usd=0.05,
    )
    # P3-04 红线：init_run 不产生「批准开干」阻塞门禁。
    assert run["plan_approved"] == 1
    lock = env.orch.lock_contract(
        {
            "run_id": run["id"],
            "contract_md": "POST /login -> {token}",
            "cards": [{"role": "frontend", "title": "Login UI", "description": "Build login", "wave": 1, "ui_mode": "prototype", "ownership": ["web/login.tsx"]}],
        }
    )
    assert lock["ok"] and lock["run"]["plan_approved"] and lock["run"]["phase"] == "running"

    switched = env.orch.approve_run({"run_id": run["id"], "mode": "goal"})
    assert switched["run"]["mode"] == "goal"

    dispatched = env.orch.dispatch_wave({"run_id": run["id"], "wave": 1})  # 未调用任何 approve 也能派发
    assert dispatched["ok"] and len(dispatched["launched"]) == 2
    await env.orch.wait_wave(run["id"], 1)
    specs = env.runtime.run_specs
    assert all("skills" not in spec.allowed_tools for spec in specs)
    assert all(spec.worker_role == "developer" for spec in specs)

    wave_wakes = [w for w in env.orch.pending_wakes() if w.kind == "wave_settled"]
    assert len(wave_wakes) == 1, "一次 wave 结算只能唤醒总控一次（CAS）"

    breaker = env.orch.record_usage(session_id=env.session, run_id=run["id"], model="m", input_tokens=5000, output_tokens=2000, cost_usd=0.08)
    assert breaker["breaker"] is True
    assert env.db.get_run(env.session, run["id"])["phase"] == "paused"

    card_id = dispatched["launched"][0]["card_id"]
    first = env.orch.card_update({"run_id": run["id"], "card_id": card_id, "rejection_reason": "Missing 401"})
    assert first["circuit_breaker"] is False and first["card"]["status"] == "contract"
    second = env.orch.card_update({"run_id": run["id"], "card_id": card_id, "rejection_reason": "Still failing"})
    assert second["circuit_breaker"] is True and second["card"]["status"] == "blocked"


async def test_parity_pre_tool_call_blocks_destructive_commands_and_allows_safe_ones(env: SimpleNamespace) -> None:
    """危险命令被 pre_tool_call 拦截并把卡片置 blocked；安全命令放行。"""

    run = _new_run(env)
    card = env.db.create_card(session_id=env.session, run_id=run["id"], role="backend", title="DB", goal="DB", status="developing")
    env.orch.register_child_session(session_id="ses_danger", run_id=run["id"], card_id=card["id"], role="backend")

    assert env.orch.pre_tool_call(session_id="ses_danger", tool_name="terminal", args={"command": "pytest -q"}) is None
    for command in ("git push origin main --force", "rm -rf /", "git reset --hard HEAD~3", "psql -c 'DROP DATABASE prod;'"):
        blocked = env.orch.pre_tool_call(session_id="ses_danger", tool_name="terminal", args={"command": command})
        assert blocked is not None and blocked["action"] == "block"
    assert env.db.get_card(env.session, card["id"])["status"] == "blocked"
    assert "危险命令" in env.db.get_card(env.session, card["id"])["blocked_reason"]


def test_parity_rest_endpoints_end_to_end(env: SimpleNamespace) -> None:
    """REST 面板同语义服务面：health/roles/runs/detail/approve/reply/pause/resume。"""

    health = env.orch.health_payload()
    assert health["plugin"] == "dev-swarm" and len(health["capabilities"]) == 6
    assert len(list_roles_payload()) == 7

    run = _new_run(env, mode="collab", title="UI Test", goal="Ship dashboard")
    card = env.db.create_card(
        session_id=env.session, run_id=run["id"], role="frontend", title="Board", goal="Render", status="blocked", blocked_reason="Need token"
    )
    runs_view = env.orch.runs_view()
    assert len(runs_view) == 1
    detail = env.orch.run_detail(run["id"])
    assert detail["cards"][0]["id"] == card["id"]

    approved = env.orch.approve_run({"run_id": run["id"], "mode": "goal"})
    assert approved["ok"] and approved["run"]["plan_approved"] and approved["woke_controller"]
    replied = env.orch.reply_card(run["id"], card["id"], "Use VITE_API_URL")
    assert replied["card"]["human_reply"] == "Use VITE_API_URL" and replied["card"]["status"] == "contract"
    assert env.orch.pause_run(run["id"])["run"]["phase"] == "paused"
    assert env.orch.resume_run(run["id"])["run"]["phase"] == "running"


def test_parity_desktop_plugin_js_allowlist_and_syntax() -> None:
    """桌面端桥白名单：preload 只暴露 ``ds`` 窄接口，禁 eval/新 Function，主进程禁 nodeIntegration。"""

    desktop = REPO_ROOT / "apps" / "desktop"
    preload = (desktop / "electron" / "preload.ts").read_text(encoding="utf-8")
    main = (desktop / "electron" / "main.ts").read_text(encoding="utf-8")

    allowed_imports = {"electron", "../shared/ipc", "../shared/crashLog"}
    imports = set()
    for line in preload.splitlines():
        if not line.startswith("import "):
            continue
        marker = " from "
        if marker in line:
            imports.add(line.split(marker, 1)[1].strip().strip("'\"").rstrip(";"))
    assert imports == allowed_imports, imports
    for forbidden in ("eval(", "new Function(", "import.meta", "exposeInMainWorld('require'"):
        assert forbidden not in preload, f"preload 出现禁用写法：{forbidden}"

    assert "contextBridge.exposeInMainWorld('ds', bridge)" in preload
    bridge_section = preload.split("const bridge: DsBridge = {", 1)[1]
    bridge_keys = set(re.findall(r"^  (\w+):", bridge_section, flags=re.MULTILINE))
    assert bridge_keys == {
        "getRuntime",
        "getEngineConfig",
        "getEngineStatus",
        "saveEngineConfig",
        "testEngineConnection",
        "setThemeSource",
        "pickDirectory",
        "openInExplorer",
        "openInTerminal",
        "readClipboardImage",
        "saveFile",
        "writeCrashLog",
    }
    assert "ipcRenderer" not in bridge_keys and "require" not in bridge_keys

    assert "contextIsolation: true" in main and "nodeIntegration: false" in main


def test_parity_aux_tasks_count() -> None:
    """AUXILIARY_TASK_SPECS 恰好 7 个角色任务槽。"""

    assert len(AUXILIARY_TASK_SPECS) == 7
    keys = {spec["key"] for spec in AUXILIARY_TASK_SPECS}
    assert keys == {role.aux_task_key for role in BUILT_IN_ROLES.values()}


def test_parity_post_runs_and_merge_retry_endpoints(env: SimpleNamespace) -> None:
    """创建 goal Run；冲突 merge 项经 retry 回到 queued。"""

    run = _new_run(env, mode="goal", title="New UI Run", goal="Create run", dod_commands=["pytest -q"])
    assert run["mode"] == "goal" and run["dod_commands"] == ["pytest -q"]
    item = env.db.create_merge_item(
        project_id=env.project["id"],
        session_id=env.session,
        run_id=run["id"],
        branch="hermes-subagent/subagent-abc",
        target_branch="main",
        status="conflict",
        detail="merge conflict",
    )
    retried = env.orch.retry_merge_item(item["id"])
    assert retried["ok"] and retried["merge"]["status"] == "queued" and retried["merge"]["retry_count"] == 1
    assert env.orch.retry_merge_item(item["id"])["ok"] is False


def test_parity_empty_run_approve_guard_and_session_bind(env: SimpleNamespace) -> None:
    """空 Run 绑定 controller 后可 approve，唤醒文案提示 0 卡并引导 lock_contract。"""

    run = _new_run(env, mode="collab", title="Empty Run", goal="Analyze architecture first", controller_session_key="ses_bound_42")
    assert run["controller_session_key"] == "ses_bound_42"
    approved = env.orch.approve_run({"run_id": run["id"]})
    assert approved["ok"] and approved["card_count"] == 0 and approved["woke_controller"]
    wake = env.orch.pending_wakes("ses_bound_42")[-1].text
    assert "0 cards yet" in wake and "devswarm_lock_contract" in wake

    unbound = env.db.create_run(session_id=env.session, title="Unbound", goal="No cards", mode="collab")
    env.db.update_run(env.session, unbound["id"], controller_session_id="", controller_session_key="")
    failed = env.orch.approve_run({"run_id": unbound["id"]})
    assert failed["ok"] is False and "还没有任何任务卡" in failed["error"]


def test_parity_multi_run_counts_and_card_crud_endpoints(env: SimpleNamespace) -> None:
    """多 Run 并存 card_counts 正确；卡片/Run 删除与 batch-delete 一致生效。"""

    r1 = _new_run(env, mode="audit", title="Project One", goal="Audit API", controller_session_key="ses_p1")
    r2 = _new_run(env, mode="collab", title="Project Two", goal="Build UI")
    env.db.create_card(session_id=env.session, run_id=r2["id"], role="frontend", title="Header", goal="Header UI", status="done")

    created = env.orch.lock_contract(
        {"run_id": r1["id"], "contract_md": "audit", "cards": [{"role": "researcher", "title": "Audit Auth", "wave": 1}]}
    )
    assert created["ok"]
    second = env.db.create_card(session_id=env.session, run_id=r1["id"], role="researcher", title="Audit CSS", goal="CSS", wave=1)

    by_id = {run["id"]: run for run in env.orch.runs_view()}
    assert by_id[r1["id"]]["card_counts"]["total"] == 2 and by_id[r1["id"]]["card_counts"]["done"] == 0
    assert by_id[r2["id"]]["card_counts"]["total"] == 1 and by_id[r2["id"]]["card_counts"]["done"] == 1

    assert env.orch.delete_card(r1["id"], second["id"])["deleted"] == second["id"]
    assert env.db.get_card(env.session, second["id"]) is None
    assert len(env.db.list_cards(env.session, run_id=r1["id"])) == 1
    assert env.orch.delete_run(r1["id"])["deleted"] == r1["id"]
    assert env.orch.run_detail(r1["id"]) is None
    assert env.db.list_cards(env.session, run_id=r1["id"]) == []

    batch = env.orch.batch_delete_runs([r2["id"], "nonexistent_run_xyz"])
    assert batch["deleted"] == [r2["id"]] and batch["not_found"] == ["nonexistent_run_xyz"] and batch["count"] == 1


def test_parity_repo_path_extraction_and_readonly_intent(tmp_path: Path) -> None:
    """路径提取只认真实存在目录；只读意图与实现意图区分。"""

    sample_file = tmp_path / "main.py"
    sample_file.write_text("print('ok')\n", encoding="utf-8")
    assert extract_repo_path(f"我想优化一下项目，先分析 {tmp_path}，不要去操作", fallback="C:\\fallback") == str(tmp_path)
    assert extract_repo_path(f"请检查 {sample_file} 的问题", fallback="C:\\fallback") == str(tmp_path)
    assert extract_repo_path("请分析 Z:\\definitely_nonexistent_dir_12345 的结构", fallback="C:\\fallback") == "C:\\fallback"

    assert is_readonly_audit_intent("我想优化一下项目，先分析 E:\\vscode\\pearl-walle，不要去操作")
    assert is_readonly_audit_intent("只读审查一下代码安全风险")
    assert not is_readonly_audit_intent("帮我写一个登录模块并用 TDD 实现功能")
    assert not is_readonly_audit_intent("重构代码并修复并提交")


async def test_parity_slash_auto_audit_and_end_to_end_lightweight_audit_flow(env: SimpleNamespace) -> None:
    """/audit 自动建 audit Run；不建 merge、结算一次唤醒，advance 后自动完成。"""

    out = env.orch.handle_shortcut(f"我想优化一下项目，先分析 {env.root}，不要去操作", session_id=env.session)
    run = out["run"]
    assert run["mode"] == "audit" and run["phase"] == "planning" and run["plan_approved"] == 1
    assert run["repo_path"] == str(env.root)
    kickoff = env.orch.pending_wakes()[0]
    assert "devswarm_lock_contract" in kickoff.text

    locked = env.orch.lock_contract(
        {
            "run_id": run["id"],
            "contract_md": "Read-only architecture & security audit.",
            "cards": [
                {"role": "researcher", "title": "Arch Recon", "goal": "Inspect layout", "wave": 1},
                {"role": "verifier", "title": "Security Audit", "goal": "Audit secrets", "wave": 2},
            ],
        }
    )
    assert locked["ok"] and len(locked["added_cards"]) == 2

    for wave in (1, 2):
        dispatched = await _dispatch(env, run["id"], wave)
        assert dispatched["ok"] and len(dispatched["launched"]) == 1
        assert env.db.list_merge_items(session_id=env.session) == []
        env.orch.advance({"run_id": run["id"]})

    assert len([w for w in env.orch.pending_wakes() if w.kind == "wave_settled"]) == 2  # 每个 wave 一次
    assert env.db.get_run(env.session, run["id"])["phase"] == "completed"


async def test_parity_same_card_verifier_reject_and_approve_loop_with_goal_wakeups(env: SimpleNamespace) -> None:
    """同一张卡：开发 → REJECT 打回 → 重做 → APPROVE → done + 入 merge queue。"""

    run = _new_run(env, mode="goal", title="Same Card QA", goal="Build UI", cards=[{"role": "frontend", "title": "Button UI", "goal": "Render button", "wave": 1}])
    card_id = env.db.list_cards(env.session, run_id=run["id"])[0]["id"]

    first = await _dispatch(env, run["id"], 1)
    assert env.db.get_card(env.session, card_id)["status"] == "review"
    assert len([w for w in env.orch.pending_wakes() if w.kind == "wave_settled"]) == 1

    adv1 = env.orch.advance({"run_id": run["id"]})
    assert len(adv1["launched_verifiers"]) == 1
    assert env.db.get_card(env.session, card_id)["verifier_subagent_id"] == adv1["launched_verifiers"][0]["worker_id"]

    env.runtime.set_result("verifier", WorkerResult(status="succeeded", turns=1, output="VERDICT: REJECT: Missing aria-label"))
    await env.orch.wait_wave(run["id"], 1)
    after_reject = env.db.get_card(env.session, card_id)
    assert after_reject["status"] == "contract" and after_reject["stage"] == "rejection"
    assert after_reject["rejections"] == 1 and after_reject["verifier_subagent_id"] == ""
    assert len([w for w in env.orch.pending_wakes() if w.kind == "wave_settled"]) == 2
    messages = "\n".join(f"{m['author']}:{m['body']}" for m in env.db.list_messages(env.session, limit=100))
    assert "已认领" in messages and "审查未通过" in messages and "Missing aria-label" in messages

    await _dispatch(env, run["id"], 1)
    assert env.db.get_card(env.session, card_id)["status"] == "review"
    env.runtime.set_result("verifier", WorkerResult(status="succeeded", turns=1, output="VERDICT: APPROVE"))
    env.orch.advance({"run_id": run["id"]})
    await env.orch.wait_wave(run["id"], 1)
    final = env.db.get_card(env.session, card_id)
    assert final["status"] == "done"
    merges = env.db.list_merge_items(session_id=env.session)
    assert len(merges) == 1 and merges[0]["card_id"] == card_id
    assert first["launched"][0]["role"] == "frontend"


def test_parity_watchdog_stall_controller_cost_and_slash_commands(env: SimpleNamespace) -> None:
    """/swarm goal 建 planning Run、总控成本记账、watchdog 标 blocked、/status 输出 run id。"""

    out = env.orch.handle_shortcut("goal Rewrite legacy router", session_id=env.session)
    run = out["run"]
    assert run["mode"] == "goal" and run["phase"] == "planning" and run["plan_approved"] == 1

    outcome = env.orch.record_usage(session_id=env.session, run_id=run["id"], model="claude-opus", input_tokens=1000, output_tokens=500, cost_usd=0.12)
    assert outcome["breaker"] is False
    assert env.db.get_run(env.session, run["id"])["estimated_cost_usd"] == pytest.approx(0.12, abs=1e-6)

    card = env.db.create_card(session_id=env.session, run_id=run["id"], role="backend", title="Stalled Card", goal="Loop", status="developing")
    env.db.connection.execute("UPDATE cards SET last_activity_at = last_activity_at - 300 WHERE id = ?", (card["id"],))
    stalled = env.db.check_stalled_cards(env.session, run["id"], 60, mark_blocked=True)
    assert len(stalled) == 1
    blocked = env.db.get_card(env.session, card["id"])
    assert blocked["status"] == "blocked" and "Watchdog timeout" in blocked["blocked_reason"]
    assert run["id"] in env.orch.status_text()


def test_parity_serial_merge_clean_and_conflict(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """真实 git：干净分支 rebase 后合入；冲突分支返回 conflict 且主分支保持原样。"""

    home = tmp_path / "home"
    monkeypatch.setenv("DEV_SWARM_HOME", str(home))
    db = open_db(home)
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(cwd: Path, *args: str) -> str:
        completed = subprocess.run(
            ["git", "--no-optional-locks", "-c", "core.longpaths=true", *args],
            cwd=str(cwd), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120, check=False,
        )
        assert completed.returncode == 0, f"git {' '.join(args)}: {completed.stderr}"
        return completed.stdout.strip()

    try:
        git(repo, "init", "-q", "-b", "main")
        git(repo, "config", "user.email", "p304@example.com")
        git(repo, "config", "user.name", "P304")
        git(repo, "config", "commit.gpgsign", "false")
        (repo / "app.txt").write_text("base\n", encoding="utf-8")
        git(repo, "add", "app.txt")
        git(repo, "commit", "-q", "-m", "init")
        base_sha = git(repo, "rev-parse", "HEAD")

        project = db.create_project(name="merge", root_path=str(repo))
        session = db.create_session(
            project_id=project["id"], title="merge", workspace_mode="isolated_worktree", session_branch="swarm/s1"
        )
        run = db.create_run(session_id=session["id"], title="merge", goal="merge", base_branch="main", base_commit_sha=base_sha)
        wt1 = tmp_path / "wt1"
        git(repo, "worktree", "add", "-q", "-b", "swarm/s1", str(wt1))
        (wt1 / "feature.txt").write_text("ok\n", encoding="utf-8")
        git(wt1, "add", "feature.txt")
        git(wt1, "commit", "-q", "-m", "feat")
        db.update_session(session["id"], worktree_path=str(wt1), base_commit_sha=base_sha)

        item = db.create_merge_item(
            project_id=project["id"], session_id=session["id"], run_id=run["id"],
            branch="swarm/s1", target_branch="main", merge_level="session_to_base",
            base_commit_sha=base_sha, detail="queued",
        )
        with MergeQueue(db=db, paths=AppPaths(str(home))) as queue:
            merged = queue.process(item["id"])
            assert merged["status"] == "merged", merged
        assert (repo / "feature.txt").is_file()

        # 冲突分支：从 base_sha 拉出，改同一行；main 也改同一行。
        session2 = db.create_session(
            project_id=project["id"], title="merge2", workspace_mode="isolated_worktree", session_branch="swarm/s2"
        )
        run2 = db.create_run(session_id=session2["id"], title="merge2", goal="merge2", base_branch="main", base_commit_sha=base_sha)
        wt2 = tmp_path / "wt2"
        git(repo, "worktree", "add", "-q", "-b", "swarm/s2", str(wt2), base_sha)
        (wt2 / "app.txt").write_text("branch-2-edit\n", encoding="utf-8")
        git(wt2, "add", "app.txt")
        git(wt2, "commit", "-q", "-m", "edit 2")
        (repo / "app.txt").write_text("main-edit\n", encoding="utf-8")
        git(repo, "add", "app.txt")
        git(repo, "commit", "-q", "-m", "main edit")
        current_main = git(repo, "rev-parse", "main")
        db.update_session(session2["id"], worktree_path=str(wt2), base_commit_sha=base_sha)

        item2 = db.create_merge_item(
            project_id=project["id"], session_id=session2["id"], run_id=run2["id"],
            branch="swarm/s2", target_branch="main", merge_level="session_to_base",
            base_commit_sha=base_sha, detail="queued",
        )
        with MergeQueue(db=db, paths=AppPaths(str(home))) as queue:
            conflicted = queue.process(item2["id"])
        assert conflicted["status"] == "conflict", conflicted
        assert (repo / "app.txt").read_text(encoding="utf-8") == "main-edit\n"
        assert git(repo, "rev-parse", "main") == current_main
        assert not conflict_files_left(repo)
    finally:
        db.close()
        shutil.rmtree(tmp_path / "wt1", ignore_errors=True)
        shutil.rmtree(tmp_path / "wt2", ignore_errors=True)


def conflict_files_left(repo: Path) -> list[str]:
    completed = subprocess.run(
        ["git", "status", "--porcelain"], cwd=str(repo), capture_output=True, text=True, check=False
    )
    return [line for line in completed.stdout.splitlines() if line.strip()]


def test_parity_health_contract_and_batch_delete_with_not_found(env: SimpleNamespace) -> None:
    """health capabilities、按 session 过滤 runs、batch-delete 返回 deleted/not_found/count。"""

    health = env.orch.health_payload()
    assert health["version"] == "1.0.0"
    assert health["capabilities"] == [
        "batch_delete", "messages_post", "card_comments", "architect_guard", "worker_collab", "right_pane_swarm"
    ]
    r1 = _new_run(env, title="R1", goal="G1", controller_session_key="ses_a")
    r2 = _new_run(env, title="R2", goal="G2", controller_session_key="ses_b")
    r3 = _new_run(env, title="R3", goal="G3", controller_session_key="ses_a")
    assert {r["id"] for r in env.orch.runs_view(session_key="ses_a")} == {r1["id"], r3["id"]}
    assert [r["id"] for r in env.orch.runs_view(session_key="ses_b")] == [r2["id"]]

    batch = env.orch.batch_delete_runs([r3["id"], "nonexistent_run_xyz"])
    assert batch["deleted"] == [r3["id"]] and batch["not_found"] == ["nonexistent_run_xyz"] and batch["count"] == 1


def test_parity_post_message_tool_and_rest_with_role_attribution(env: SimpleNamespace) -> None:
    """worker/architect/human 发板消息时正确推断 from_role、card_id 与 @to_role 前缀。"""

    run = _new_run(env, mode="collab", cards=[{"role": "backend", "title": "API", "goal": "Implement API", "wave": 1}])
    card_id = env.db.list_cards(env.session, run_id=run["id"])[0]["id"]
    env.orch.register_child_session(session_id="ses_worker_be_1", run_id=run["id"], card_id=card_id, role="backend")

    worker = env.orch.post_message(
        session_id="ses_worker_be_1", kind="question", content="Should /health include capabilities?", to_role="architect"
    )
    assert worker["from_role"] == "backend" and worker["message"]["author"] == "backend"
    assert worker["message"]["card_id"] == card_id and worker["message"]["body"].startswith("@architect ")

    architect = env.orch.post_message(
        session_id=env.session, run_id=run["id"], kind="decision", content="Yes, return all 4 capabilities.", to_role="backend"
    )
    assert architect["from_role"] == "architect" and architect["message"]["body"].startswith("@backend ")

    human = env.orch.post_message(
        session_id=env.session, run_id=run["id"], author="human", kind="review_request", content="Verify /health output", to_role="verifier", card_id=card_id
    )
    assert human["from_role"] == "human" and human["message"]["author"] == "human"
    assert human["message"]["body"].startswith("@verifier ")


def test_parity_worker_blocked_from_coordinator_tools_but_allowed_post_message(env: SimpleNamespace) -> None:
    """worker 调 6 个协调者工具被 block，devswarm_post_message/status 放行。"""

    run = _new_run(env)
    card = env.db.create_card(session_id=env.session, run_id=run["id"], role="frontend", title="UI", goal="Build UI")
    env.orch.register_child_session(session_id="ses_worker_fe_1", run_id=run["id"], card_id=card["id"], role="frontend")
    for tool in (
        "devswarm_init_run", "devswarm_lock_contract", "devswarm_approve_run",
        "devswarm_dispatch_wave", "devswarm_advance", "devswarm_card_update",
    ):
        blocked = env.orch.pre_tool_call(session_id="ses_worker_fe_1", tool_name=tool, args={})
        assert blocked is not None and blocked["action"] == "block", tool
        assert blocked["code"] == "WORKER_COORDINATOR_TOOL"
    assert env.orch.pre_tool_call(session_id="ses_worker_fe_1", tool_name="devswarm_post_message", args={}) is None
    assert env.orch.pre_tool_call(session_id="ses_worker_fe_1", tool_name="devswarm_status", args={}) is None


def test_parity_architect_delegation_guard_blocks_exec_and_bulk_reads(env: SimpleNamespace) -> None:
    """Architect 禁写/禁执行；直读前 3 次放行第 4 次 block；无关/子会话不受限。"""

    run = _new_run(env)
    env.db.update_run(env.session, run["id"], phase="running")
    card = env.db.create_card(session_id=env.session, run_id=run["id"], role="researcher", title="Recon", goal="Scan")
    env.orch.register_child_session(session_id="ses_worker_r_1", run_id=run["id"], card_id=card["id"], role="researcher")

    for tool in ("write_file", "edit_file", "terminal", "run_command", "browser_exec"):
        blocked = env.orch.pre_tool_call(session_id=env.session, tool_name=tool, args={"command": "ls"})
        assert blocked is not None and blocked["action"] == "block", tool
        assert blocked["code"] == "ARCHITECT_READONLY"

    for index in range(3):
        assert env.orch.pre_tool_call(session_id=env.session, tool_name="read_file", args={"path": f"f{index}.py"}) is None
    fourth = env.orch.pre_tool_call(session_id=env.session, tool_name="read_file", args={"path": "f3.py"})
    assert fourth is not None and fourth["code"] == "ARCHITECT_READ_CAP"

    assert env.orch.pre_tool_call(session_id="ses_unrelated_user", tool_name="write_file", args={}) is None
    assert env.orch.pre_tool_call(session_id="ses_unrelated_user", tool_name="read_file", args={}) is None
    assert env.orch.pre_tool_call(session_id="ses_worker_r_1", tool_name="write_file", args={}) is None
    for _ in range(5):
        assert env.orch.pre_tool_call(session_id="ses_worker_r_1", tool_name="read_file", args={}) is None

    env.db.update_run(env.session, run["id"], phase="completed")
    assert env.orch.pre_tool_call(session_id=env.session, tool_name="write_file", args={}) is None


def test_parity_init_run_readonly_auto_audit_and_approve_empty_unbound_400(env: SimpleNamespace) -> None:
    """只读意图自动选 audit（显式 goal 保持）；空卡且未绑会话 approve 返回错误。"""

    audit = env.orch.init_run({"session_id": env.session, "title": "Inspect repo", "goal": "只分析项目结构，不要修改代码", "mode": "collab"})
    assert audit["run"]["mode"] == "audit"
    goal = env.orch.init_run({"session_id": env.session, "title": "Goal audit", "goal": "只分析项目结构", "mode": "goal"})
    assert goal["run"]["mode"] == "goal"

    unbound = env.db.create_run(session_id=env.session, title="Unbound Empty", goal="No cards", mode="collab")
    env.db.update_run(env.session, unbound["id"], controller_session_id="", controller_session_key="")
    failed = env.orch.approve_run({"run_id": unbound["id"]})
    assert failed["ok"] is False and "还没有任何任务卡" in failed["error"]


def test_parity_lock_contract_rejects_empty_cards_and_inserts_zero_messages(env: SimpleNamespace) -> None:
    """lock_contract 拒绝空 cards/非法元素，返回合法角色清单，且不写任何板消息。"""

    run = _new_run(env)
    before = len(env.db.list_messages(env.session, limit=500))
    empty = env.orch.lock_contract({"run_id": run["id"], "contract_md": "## Contract", "cards": []})
    assert empty["ok"] is False
    assert "researcher|frontend|backend|security|docs|verifier" in empty["error"]
    invalid = env.orch.lock_contract({"run_id": run["id"], "contract_md": "## Contract", "cards": ["not-a-dict"]})
    assert invalid["ok"] is False
    assert len(env.db.list_messages(env.session, limit=500)) == before
    assert env.db.get_run(env.session, run["id"])["phase"] == "planning"


def test_parity_add_message_deduplicates_consecutive_identical_messages(env: SimpleNamespace) -> None:
    """连续相同 author/kind/body（含首尾空白）复用 seq；不同正文正常新增。"""

    run = _new_run(env)
    first = env.orch.post_message(session_id=env.session, run_id=run["id"], author="architect", kind="decision", content="  已锁定范围契约  ")
    second = env.orch.post_message(session_id=env.session, run_id=run["id"], author="architect", kind="decision", content="已锁定范围契约")
    assert first["message"]["seq"] == second["message"]["seq"] and second["deduplicated"] is True
    assert len(env.db.list_messages(env.session, limit=50)) == 1
    third = env.orch.post_message(session_id=env.session, run_id=run["id"], author="backend", kind="progress", content="API ready")
    assert third["message"]["seq"] > second["message"]["seq"]
    assert len(env.db.list_messages(env.session, limit=50)) == 2


def test_parity_card_comments_get_and_post_persist_wake_and_isolate_by_card_id(env: SimpleNamespace) -> None:
    """卡片评论投递到 live worker + controller 或仅唤醒 controller；按 card_id 严格隔离。"""

    run = _new_run(env, mode="collab", controller_session_key="ses_ctrl_comments")
    card_a = env.db.create_card(session_id=env.session, run_id=run["id"], role="backend", title="Auth API", goal="Implement login", wave=1)
    card_b = env.db.create_card(session_id=env.session, run_id=run["id"], role="frontend", title="Login Form", goal="Implement form", wave=1)
    env.db.update_card(env.session, card_a["id"], child_session_id="child_ses_auth_1")

    posted_a = env.orch.post_card_comment(run["id"], card_a["id"], "Please use HS256 for JWT.", author="user")
    assert posted_a["child_session_id"] == "child_ses_auth_1"
    assert posted_a["delivery"] == "live_card_and_controller"
    posted_b = env.orch.post_card_comment(run["id"], card_b["id"], "Add remember-me checkbox.")
    assert posted_b["child_session_id"] == "" and posted_b["delivery"] == "woke_controller"

    a_comments = env.db.list_messages(env.session, card_id=card_a["id"], limit=50)
    b_comments = env.db.list_messages(env.session, card_id=card_b["id"], limit=50)
    assert [m["body"] for m in a_comments] == ["@backend Please use HS256 for JWT."]
    assert [m["body"] for m in b_comments] == ["@frontend Add remember-me checkbox."]


def test_parity_post_message_from_user_wakes_controller_and_accepts_body_author_aliases(env: SimpleNamespace) -> None:
    """用户板消息唤醒已绑定 controller（woke_controller），无绑定则 saved；兼容 body 别名。"""

    live = _new_run(env, title="Live Board Wake", goal="Verify user board message wakes controller", controller_session_key="ses_ctrl_board")
    woke = env.orch.post_message(session_id=env.session, run_id=live["id"], author="user", kind="note", content="Please expose /health capabilities.", to_role="backend")
    assert woke["delivery"] == "woke_controller" and woke["message"]["body"].startswith("@backend ")
    assert any("Please expose /health capabilities." in w.text for w in env.orch.pending_wakes("ses_ctrl_board"))

    saved_run = env.db.create_run(session_id=env.session, title="Saved Board", goal="No controller key", mode="collab")
    env.db.update_run(env.session, saved_run["id"], controller_session_id="", controller_session_key="")
    saved = env.orch.post_message(session_id=env.session, run_id=saved_run["id"], author="user", kind="note", content="Check status please.")
    assert saved["delivery"] == "saved" and saved["message"]["author"] == "user"


def test_parity_security_and_docs_roles_skills_and_orchestrator(env: SimpleNamespace) -> None:
    """security/docs 角色注册、只读能力组、技能路由与 lock_contract/post_message 全链路。"""

    assert "security" in BUILT_IN_ROLES and "docs" in BUILT_IN_ROLES
    assert BUILT_IN_ROLES["security"].aux_task_key == "dev_swarm_security"
    assert BUILT_IN_ROLES["docs"].aux_task_key == "dev_swarm_docs"
    assert "security" not in role_toolsets("security", None)
    assert select_skill_files("security") == ["security/security-audit.md"]
    assert select_skill_files("docs") == ["docs/technical-docs.md"]
    assert select_skill_files("docs", stage="rejection") == ["shared/receiving-code-review.md", "docs/technical-docs.md"]

    run = _new_run(env, mode="collab", title="Sec & Docs", goal="Verify new roles")
    locked = env.orch.lock_contract(
        {
            "run_id": run["id"],
            "contract_md": "# Contract\nAudit security and write docs.",
            "cards": [
                {"title": "Security Audit", "role": "security", "description": "Check secrets", "wave": 1},
                {"title": "Write Docs", "role": "docs", "description": "Update README", "wave": 1},
            ],
        }
    )
    assert locked["ok"] and [card["role"] for card in locked["added_cards"]] == ["security", "docs"]
    message = env.orch.post_message(session_id=env.session, run_id=run["id"], to_role="security", kind="note", content="Check auth flow")
    assert message["to_role"] == "security" and message["message"]["body"].startswith("@security ")


def test_parity_strict_session_isolation_runs_endpoint_and_dual_session_binding(env: SimpleNamespace) -> None:
    """按 controller key / session_id 查询严格隔离；PATCH 只改 controller_session_id。"""

    run_a = _new_run(env, title="Swarm A", goal="Goal A", controller_session_key="route:local:a", controller_session_id="ses_stored_a")
    run_b = _new_run(env, title="Swarm B", goal="Goal B", controller_session_key="route:local:b", controller_session_id="ses_stored_b")

    assert [r["id"] for r in env.orch.runs_view(session_key="route:local:a")] == [run_a["id"]]
    assert [r["id"] for r in env.orch.runs_view(session_id="ses_stored_b")] == [run_b["id"]]
    assert env.orch.runs_view(session_key="route:local:disk_check", session_id="ses_unrelated_disk") == []

    updated = env.db.update_run(env.session, run_a["id"], controller_session_id="ses_stored_a_v2")
    assert updated["controller_session_id"] == "ses_stored_a_v2"
    assert updated["controller_session_key"] == "route:local:a"


def test_parity_slash_command_triggers_kickoff_and_pre_llm_call_sustains_orchestrator_context(env: SimpleNamespace) -> None:
    """/swarm 唤起初次 kickoff；同会话后续 pre_llm_call 注入 Architect 上下文，其他会话不注入。"""

    out = env.orch.handle_shortcut("你是什么技能", session_id=env.session, session_key="route:local:chat1")
    run = out["run"]
    assert run["phase"] == "planning" and run["controller_session_key"] == "route:local:chat1"
    kickoff = env.orch.pending_wakes("route:local:chat1")[0]
    assert "devswarm_lock_contract" in kickoff.text

    injected = env.orch.pre_llm_call(session_id=env.session, user_message="继续")
    assert injected is not None and run["id"] in injected["context"]
    assert "Dev Swarm Architect Active" in injected["context"]

    card = env.db.create_card(session_id=env.session, run_id=run["id"], role="researcher", title="Recon", goal="Scan", wave=0)
    env.orch.register_child_session(session_id="ses_worker_recon_1", run_id=run["id"], card_id=card["id"], role="researcher")
    assert env.orch.pre_llm_call(session_id="ses_worker_recon_1", user_message="work") is None
    assert env.orch.pre_llm_call(session_id="ses_totally_unrelated", user_message="hello") is None

    env.db.update_run(env.session, run["id"], phase="completed")
    assert env.orch.pre_llm_call(session_id=env.session, user_message="normal chat again") is None


def test_parity_real_live_state_for_empty_vs_active_runs(env: SimpleNamespace) -> None:
    """空 Run 不报 is_live；developing 时 is_live/active_workers 正确；review 待审 pending_review 且 idle。"""

    run = _new_run(env, mode="audit", title="Empty Shell", goal="Init only", controller_session_key="ses_live_test")
    env.db.update_run(env.session, run["id"], phase="running")
    empty = env.orch.runs_view(session_key="ses_live_test")[0]
    assert empty["is_live"] is False and empty["active_workers"] == 0 and empty["status_state"] == "planning"

    card = env.db.create_card(session_id=env.session, run_id=run["id"], role="backend", title="API", goal="Build", status="developing")
    live = env.orch.run_detail(run["id"])
    assert live["is_live"] is True and live["active_workers"] == 1 and live["status_state"] == "live"

    env.db.update_card(env.session, card["id"], status="review", verifier_subagent_id="")
    pending = env.orch.run_detail(run["id"])
    assert pending["is_live"] is False and pending["active_workers"] == 0
    assert pending["pending_review"] == 1 and pending["status_state"] == "idle"


def test_parity_config_yaml_role_routing_respected(env: SimpleNamespace) -> None:
    """角色路由只作用于 verifier，其余角色回退 (None, None)。"""

    orch = make_orchestrator(
        env.db,
        env.runtime,
        home=env.home,
        repo_root=str(env.root),
        config={"default_provider": "", "default_model": ""},
        role_routing={"dev_swarm_verifier": {"provider": "nous", "model": "openai/gpt-6-luna"}},
    )
    assert orch.resolve_role_route("verifier") == ("nous", "openai/gpt-6-luna")
    for role in ("backend", "architect", "security"):
        assert orch.resolve_role_route(role) == (None, None)


async def test_parity_collab_mode_wakes_controller_with_blocker_reasons_when_wave_settles(env: SimpleNamespace) -> None:
    """collab 模式 wave 结算即使部分失败也唤醒总控，文案含 done/blocked 计数与 BLOCKED 原因。"""

    run = _new_run(
        env,
        mode="collab",
        title="Collab Blocker Wake",
        goal="Research market news",
        controller_session_key="route:local:collab_wake",
        cards=[
            {"role": "researcher", "title": "Market News", "goal": "Search news", "wave": 1},
            {"role": "researcher", "title": "Competitor Scan", "goal": "Search competitors", "wave": 1},
        ],
    )
    cards = env.db.list_cards(env.session, run_id=run["id"])
    env.runtime.set_result(cards[0]["id"], WorkerResult(status="failed", error_code="LLM_QUOTA", output="BLOCKED: Upstream LLM quota exceeded"))
    dispatched = await _dispatch(env, run["id"], 1)
    assert dispatched["ok"] and len(dispatched["launched"]) == 2

    wakes = [w for w in env.orch.pending_wakes("route:local:collab_wake") if w.kind == "wave_settled"]
    assert len(wakes) == 1
    text = wakes[0].text
    # collab 模式有 verifier：开发成功的卡进入 review（pending_review），失败的卡 blocked。
    assert "done=0" in text and "blocked=1" in text and "pending_review=1" in text
    assert "Upstream LLM quota exceeded" in text


async def test_parity_lock_contract_bumps_dependent_waves_and_dispatch_defers_unfinished_deps(env: SimpleNamespace) -> None:
    """depends_on 按标题把依赖卡顶到后续 wave；未完成依赖使提前派发 defer。"""

    run = _new_run(env, mode="collab", title="Dependency Gating", goal="Research then synthesize", controller_session_key="route:local:deps")
    locked = env.orch.lock_contract(
        {
            "run_id": run["id"],
            "contract_md": "## Scope\nResearch first, then synthesize report.",
            "cards": [
                {"role": "researcher", "title": "Market Recon", "description": "Gather data", "wave": 1},
                {"role": "docs", "title": "Final Synthesis", "description": "Write summary", "wave": 1, "depends_on": ["Market Recon"]},
            ],
        }
    )
    assert locked["ok"], locked
    recon, synth = locked["added_cards"]
    assert recon["wave"] == 1 and synth["wave"] == 2

    early = env.orch.dispatch_wave({"run_id": run["id"], "wave": 2})
    assert early["ok"] and early["launched"] == []
    assert [item["card_id"] for item in early["deferred_by_deps"]] == [synth["id"]]
    assert env.db.get_card(env.session, synth["id"])["status"] == "contract"

    env.db.update_card(env.session, recon["id"], status="done")
    ok = env.orch.dispatch_wave({"run_id": run["id"], "wave": 2})
    assert ok["ok"] and [item["card_id"] for item in ok["launched"]] == [synth["id"]]
    assert ok["deferred_by_deps"] == []
    await env.orch.wait_wave(run["id"], 2)


def test_shortcut_commands_map_to_run_modes(env: SimpleNamespace) -> None:
    """``/swarm`` ``/audit`` ``/goal`` ``/batch``（含 ``/swarm goal x`` 二级写法）→ RunMode。"""

    cases = {
        "/swarm 实现登录": RunMode.collab,
        "/audit 只读审查": RunMode.audit,
        "/goal 长目标重构": RunMode.goal,
        "/batch 夜间导入": RunMode.batch,
        "/swarm goal 嵌套写法": RunMode.goal,
        "goal 裸写法": RunMode.goal,
    }
    for text, expected in cases.items():
        shortcut = parse_shortcut(text)
        assert shortcut.mode is expected, (text, shortcut)
        assert shortcut.remainder, text
    assert parse_shortcut("普通聊天").mode is None

    for text, expected in cases.items():
        created = env.orch.handle_shortcut(text, session_id=env.session)
        assert created["ok"] and created["run"]["mode"] == expected.value, text
        assert MODE_POLICY[expected].mode is expected
        assert env.orch.policy(created["run"]) == MODE_POLICY[expected]
        env.db.update_run(env.session, created["run"]["id"], phase="completed")


def test_parity_role_alias_normalization_and_missing_role_guard(env: SimpleNamespace) -> None:
    """别名 analyst/ui/be/sec/writer/qa 归一化；非 audit 缺 role 报错、audit 缺省推断 researcher。"""

    run = _new_run(env, mode="collab", title="Role Alias Collab", goal="Test roles")
    locked = env.orch.lock_contract(
        {
            "run_id": run["id"],
            "contract_md": "## Contract",
            "cards": [
                {"role": "analyst", "title": "Research", "wave": 1},
                {"role": "ui", "title": "UI", "wave": 1},
                {"role": "be", "title": "API", "wave": 1},
                {"role": "sec", "title": "Audit", "wave": 1},
                {"role": "writer", "title": "Report", "wave": 2},
                {"role": "qa", "title": "QA", "wave": 2},
            ],
        }
    )
    assert locked["ok"], locked
    assert [card["role"] for card in locked["added_cards"]] == ["researcher", "frontend", "backend", "security", "docs", "verifier"]

    missing = env.orch.lock_contract({"run_id": run["id"], "contract_md": "## Contract", "cards": [{"title": "Unassigned", "wave": 1}]})
    assert missing["ok"] is False
    assert "researcher|frontend|backend|security|docs|verifier" in missing["error"]

    audit_run = _new_run(env, mode="audit", title="Audit Infer", goal="Read-only audit")
    audit_locked = env.orch.lock_contract(
        {"run_id": audit_run["id"], "contract_md": "## Audit Scope", "cards": [{"title": "Inspect layout", "wave": 1}]}
    )
    assert audit_locked["ok"] and audit_locked["added_cards"][0]["role"] == "researcher"
    assert set(card["role"] for card in audit_locked["added_cards"]) <= set(CARD_ROLES)
