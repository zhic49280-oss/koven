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
import os
from pathlib import Path
from typing import Any

import pytest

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
    assert REF_SOURCE.is_file(), (
        f"参考仓源文件不存在：{REF_SOURCE}。"
        "本机应保持 E:/vscode/hermes-dev-swarm 只读可用，或用 DEV_SWARM_REF_REPO 指定。"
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
