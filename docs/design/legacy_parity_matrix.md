# 核心编排回归清单（`P0-05` 登记 → `P3-04` 零退化门禁）

> **来源**：只读参考仓 `E:\vscode\hermes-dev-swarm\tests\test_dev_swarm.py`（1672 行，35 个 `def test_`）。
> **源文件 SHA256**：`1ac2c6e7f3f9576eca21aec7167f9bbfc19028dd9f6bb9190fd61034f06ad70f`
> **提取方式**：AST 解析源文件全部 `test_*` 函数定义（保持源码顺序），逐项登记场景与 `P3-04` 目标测试名。
> **目标测试名规则**：`test_parity_<源函数名去掉 test_ 前缀>`，保证 35 个目标名唯一且可被 pytest 收集。
> **登记状态**：35 / 35（由 `backend/tests/test_orchestrator_legacy_parity.py` 双向校验本表与源码）。

| # | 源测试函数名 | 场景一句话 | P3-04 目标测试名 |
|---|---|---|---|
| 1 | `test_wal_crud_and_atomic_wave_advance` | WAL 模式下 run/card CRUD 正常，同一 wave 的 try_claim_wave_advance 仅首次成功（CAS 原子抢占）。 | `test_parity_wal_crud_and_atomic_wave_advance` |
| 2 | `test_startup_reconciliation_marks_inflight_cards_interrupted` | 启动 reconcile 把 developing/review 卡置 interrupted、已完成卡保持 done，run 置 paused。 | `test_parity_startup_reconciliation_marks_inflight_cards_interrupted` |
| 3 | `test_legacy_db_without_controller_session_id_migrates_cleanly` | 旧库缺 controller_session_id 列时自动迁移补列与索引，并能按 session_key 找回活跃 run。 | `test_parity_legacy_db_without_controller_session_id_migrates_cleanly` |
| 4 | `test_zero_global_skills_and_safe_toolset_intersection` | 所有角色能力组不含 skills，且与父会话工具集求交只收窄不放宽（父级缺 dev-swarm 时安全省略）。 | `test_parity_zero_global_skills_and_safe_toolset_intersection` |
| 5 | `test_stage_and_ui_mode_routing_with_size_cap` | frontend/backend/verifier 按 stage 与 ui_mode 命中正确私有技能，超大契约+AGENTS.md 下上下文仍不超预算。 | `test_parity_stage_and_ui_mode_routing_with_size_cap` |
| 6 | `test_full_lifecycle_approval_gate_goal_wakeup_and_breakers` | collab 全生命周期：派发前审批门禁、锁契约自动批准、wave 结算仅一次唤醒、成本与打回熔断器生效。 | `test_parity_full_lifecycle_approval_gate_goal_wakeup_and_breakers` |
| 7 | `test_pre_tool_call_blocks_destructive_commands_and_allows_safe_ones` | pre_tool_call 对 4 类危险命令返回 block 并把卡片置 blocked，安全命令放行。 | `test_parity_pre_tool_call_blocks_destructive_commands_and_allows_safe_ones` |
| 8 | `test_rest_endpoints_end_to_end` | REST health/roles/runs/detail/approve/reply/pause/resume 端到端返回 200 且字段正确。 | `test_parity_rest_endpoints_end_to_end` |
| 9 | `test_desktop_plugin_js_allowlist_and_syntax` | desktop/plugin.js 仅允许 SDK/react 导入、无 eval/Function/import.meta，node --check 通过。 | `test_parity_desktop_plugin_js_allowlist_and_syntax` |
| 10 | `test_aux_tasks_count` | AUXILIARY_TASK_SPECS 恰好 7 个角色任务槽。 | `test_parity_aux_tasks_count` |
| 11 | `test_post_runs_and_merge_retry_endpoints` | POST /runs 创建 goal 运行；merge 冲突条目经 retry 接口回到 queued。 | `test_parity_post_runs_and_merge_retry_endpoints` |
| 12 | `test_empty_run_approve_guard_and_session_bind` | 空 run 绑定 controller session 后可 approve，唤醒文案提示 0 卡并引导 lock_contract。 | `test_parity_empty_run_approve_guard_and_session_bind` |
| 13 | `test_multi_run_counts_and_card_crud_endpoints` | 多 run 并存时 card_counts 正确；卡片/运行 DELETE、POST 别名与 batch-delete 一致生效。 | `test_parity_multi_run_counts_and_card_crud_endpoints` |
| 14 | `test_repo_path_extraction_and_readonly_intent` | _extract_repo_path 从自然语言提取存在的目录/文件并回退，_is_readonly_audit_intent 区分只读与实现意图。 | `test_parity_repo_path_extraction_and_readonly_intent` |
| 15 | `test_slash_auto_audit_and_end_to_end_lightweight_audit_flow` | /audit 自动建 audit run；audit 模式派发不建 merge、结算一次唤醒，advance 后自动完成。 | `test_parity_slash_auto_audit_and_end_to_end_lightweight_audit_flow` |
| 16 | `test_same_card_verifier_reject_and_approve_loop_with_goal_wakeups` | 同一张卡先开发后审查：REJECT 回 contract/rejection 并再次唤醒，重试 APPROVE 后 done 且入 merge queue。 | `test_parity_same_card_verifier_reject_and_approve_loop_with_goal_wakeups` |
| 17 | `test_watchdog_stall_controller_cost_and_slash_commands` | /swarm goal 建 planning run、总控成本记账、watchdog 把停滞卡标 blocked、/status 输出 run id。 | `test_parity_watchdog_stall_controller_cost_and_slash_commands` |
| 18 | `test_serial_merge_clean_and_conflict` | 真实 git 仓串行 merge：干净分支 rebase+验证+合并成功；冲突分支返回 conflict 且主分支保持原样。 | `test_parity_serial_merge_clean_and_conflict` |
| 19 | `test_health_contract_and_batch_delete_with_not_found` | health 返回 capabilities 清单，按 session_key 过滤 runs，批量删除返回 deleted/not_found/count。 | `test_parity_health_contract_and_batch_delete_with_not_found` |
| 20 | `test_post_message_tool_and_rest_with_role_attribution` | worker/architect/人类经工具与 REST 发 board message 时正确推断 from_role、card_id 与 @to_role 前缀。 | `test_parity_post_message_tool_and_rest_with_role_attribution` |
| 21 | `test_worker_blocked_from_coordinator_tools_but_allowed_post_message` | worker 会话调用 6 个协调者工具被 block，devswarm_post_message/status 放行。 | `test_parity_worker_blocked_from_coordinator_tools_but_allowed_post_message` |
| 22 | `test_architect_delegation_guard_blocks_exec_and_bulk_reads` | 架构师禁写/禁终端/禁浏览器，直读仅前 3 次放行第 4 次 block；非本 run 与子 worker 会话不受限。 | `test_parity_architect_delegation_guard_blocks_exec_and_bulk_reads` |
| 23 | `test_init_run_readonly_auto_audit_and_approve_empty_unbound_400` | tool_init_run 对只读意图自动选 audit（显式 goal 保持），空卡且未绑会话的 approve 返回 400/错误。 | `test_parity_init_run_readonly_auto_audit_and_approve_empty_unbound_400` |
| 24 | `test_lock_contract_rejects_empty_cards_and_inserts_zero_messages` | lock_contract 拒绝空 cards/非法元素并返回合法角色清单，不写任何 board message，run 仍 planning。 | `test_parity_lock_contract_rejects_empty_cards_and_inserts_zero_messages` |
| 25 | `test_add_message_deduplicates_consecutive_identical_messages` | 连续相同 author/kind/body（含首尾空白）复用 seq 不重复入库，不同正文正常新增。 | `test_parity_add_message_deduplicates_consecutive_identical_messages` |
| 26 | `test_card_comments_get_and_post_persist_wake_and_isolate_by_card_id` | 卡片评论投递到 live worker+controller 或仅唤醒 controller，GET 按 card_id 严格隔离。 | `test_parity_card_comments_get_and_post_persist_wake_and_isolate_by_card_id` |
| 27 | `test_post_message_from_user_wakes_controller_and_accepts_body_author_aliases` | 用户 board 消息唤醒已绑定 controller（woke_controller），无绑定则 saved；兼容 body/author 字段别名。 | `test_parity_post_message_from_user_wakes_controller_and_accepts_body_author_aliases` |
| 28 | `test_security_and_docs_roles_skills_and_orchestrator` | security/docs 角色注册、只读能力组、技能路由与 lock_contract/post_message 全链路可用。 | `test_parity_security_and_docs_roles_skills_and_orchestrator` |
| 29 | `test_strict_session_isolation_runs_endpoint_and_dual_session_binding` | 按 session_key/session_id 查询 runs 严格隔离无串台，PATCH session 只改 controller_session_id。 | `test_parity_strict_session_isolation_runs_endpoint_and_dual_session_binding` |
| 30 | `test_slash_command_triggers_kickoff_and_pre_llm_call_sustains_orchestrator_context` | /swarm 口令唤起初次 kickoff，同会话后续 pre_llm_call 注入 Architect 上下文，子/无关/已完成会话不注入。 | `test_parity_slash_command_triggers_kickoff_and_pre_llm_call_sustains_orchestrator_context` |
| 31 | `test_real_live_state_for_empty_vs_active_runs` | 空 run 不报 is_live；developing 卡时 is_live/active_workers 正确；review 待审为 pending_review 且 idle。 | `test_parity_real_live_state_for_empty_vs_active_runs` |
| 32 | `test_config_yaml_role_routing_respected` | 配置中 dev_swarm_verifier 的 provider/model 只作用于 verifier，其他角色回退 (None, None)。 | `test_parity_config_yaml_role_routing_respected` |
| 33 | `test_collab_mode_wakes_controller_with_blocker_reasons_when_wave_settles` | collab 模式 wave 结算即使部分失败也唤醒总控，文案含 done/blocked 计数与 BLOCKED 原因。 | `test_parity_collab_mode_wakes_controller_with_blocker_reasons_when_wave_settles` |
| 34 | `test_lock_contract_bumps_dependent_waves_and_dispatch_defers_unfinished_deps` | depends_on 按标题把依赖卡顶到后续 wave，未完成依赖使提前派发 defer，完成后正常派发。 | `test_parity_lock_contract_bumps_dependent_waves_and_dispatch_defers_unfinished_deps` |
| 35 | `test_role_alias_normalization_and_missing_role_guard` | 别名 analyst/ui/be/sec/writer/qa 归一化为 6 个标准角色；非 audit 缺 role 报错、audit 缺省推断 researcher。 | `test_parity_role_alias_normalization_and_missing_role_guard` |

## 门禁与使用方式

- `P0-05`：本表与 `LEGACY_CASES` 一一对应，若源仓新增/删除 `def test_`，`test_legacy_cases_cover_every_source_test` 立即失败。
- `P3-04`：按下表把每一项迁移到 `FakeAgentRuntime` 上实现同名 `test_parity_*`；35 项全绿后本清单继续作为零退化基线保留，禁止删减场景。
- 源文件路径可用环境变量 `DEV_SWARM_REF_REPO` 覆盖；默认指向只读参考仓。
