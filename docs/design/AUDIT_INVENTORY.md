# 能力面实现盘点（只读，2026-12-02）

> **来源**：Phase 3 前置审计的只读盘点任务（`rg`/`wc`/`pytest --collect-only` 取证）。
> **校对**：总控抽查 4 项与盘点结论一致 —— ①`token_meter|memory_compactor|count_tokens` **零命中** ②`.publish(` 仅 `api/merges.py:163` ③`UPDATE chat_turns|UPDATE board_messages` **零命中** ④`pytest --collect-only -q` = **194 tests**。
> **用途**：供 `PARITY_AUDIT.md` 的"我方现状"列引用；本文**不评价好坏、不给建议**，只陈述事实。

---

## 一、八面现状

| 能力面 | 现有文件（行数） | 入口函数/接口 | 测试覆盖 | 证据（命令 + 关键输出） |
|---|---|---|---|---|
| 1 会话日志与投影 | `core/db.py`(2004)、`core/migrations.py`(652)、`core/session_manager.py`(544)、`core/session_fork.py`(729) | `SwarmDB.post_message:849`、`add_chat_turn:939`、`list_turns:983`、`list_recent_turns:1010`；`SessionManager.snapshot_tree:403`；`SessionForker.read_external_turns:625` | `test_db_schema.py`(16)、`test_db_async.py`(10)、`test_session_fork.py`(6) | `rg "UPDATE chat_turns\|UPDATE board_messages" backend/dev_swarm` → **rc=1 零命中**；`rg "surfaceOp\|projection" backend/` → **rc=1 零命中** |
| 2 上下文计量与压缩 | `core/guards.py`(104)、`core/skill_loader.py`(221)、`core/protocols.py`(45) | `guards.estimate_tokens_cost_usd:71`、`skill_loader.resolve_max_chars:89`、`protocols.ContextBudget.max_chars:44` | `test_core_guards_and_skills.py`：`resolve_max_chars` 6 例、`estimate_tokens_cost_usd` 1 例 | `rg "token_meter\|memory_compactor\|count_tokens\|tiktoken" backend/dev_swarm` → **rc=1**；`runtime/memory_compactor.py` → **不存在** |
| 3 工具协议 | `schemas.py`(565，仅枚举)、`core/protocols.py`(45)、`tests/fakes.py`(503，测试替身) | `schemas.ATOMIC_TOOL_NAMES:58`、`ACTIVITY_KIND_BY_TOOL:506`、`protocols.ToolsetProvider:23`；**无执行实现** | 2 例（作用于 `tests/fakes` 假运行时，如 `test_stream_chat_replays_scripted_chunks_and_mirrors_events:560`） | `rg "tool_result\|TOOL_CALL_MALFORMED" backend/` → **rc=1**；`runtime/tool_sandbox.py` → **不存在** |
| 4 权限与审批 | `core/guards.py`(104)、`storage/paths.py`(194)、`storage/attachments.py`(510)、`roles/registry.py`(240)、`core/lock_manager.py`(574) | `is_destructive_command:60`、`AppPaths.resolve_inside:163`、`PathEscapeError:47`、`registry.role_toolsets:166`、`LockManager._ownership_warnings:518` | 破坏性命令 3 例、`role_toolsets` 4 例、`test_storage.py`(8) 覆盖路径逃逸 | `rg "approval\|approve_dangerous\|confirm_command" backend/dev_swarm` → 1 命中且为**技能 Markdown 文本**；`DESTRUCTIVE_PATTERN_COUNT == 6` |
| 5 错误分类与重试 | `core/worktree.py`(783)、`core/lock_manager.py`(574)、`core/merge_queue.py`(1307)、`api/*.py`（`_http_error` 3 处） | `WorktreeError.to_detail:123`、`LockError.to_detail:95`、`MergeError.to_detail:140`；`MergeQueue.retry:451` | `test_merge_queue.py` 6 例（含 `test_dod_failure_rolls_back_and_retry_succeeds:614`）、`test_worktree.py`(7)、`test_sessions_locks.py`(11) | `rg "ErrorCode\|error_code" backend/dev_swarm` → **零命中**；只有 `MERGE_*`/`LOCK_*`/`WORKTREE_*` 等模块内字符串 |
| 6 成本 | `core/db.py`(2004)、`core/migrations.py`(652，`cost_ledger` DDL :385)、`core/guards.py`(104) | `SwarmDB.add_cost_entry:1580`（同时 `UPDATE runs.estimated_cost_usd`）；**无 API/编排调用方** | `add_cost_entry` **无测试**；仅 `estimate_tokens_cost_usd` 1 例 | `rg "add_cost_entry" backend` → 仅 `db.py:1580` 定义、**零调用**；`rg "cache_read\|cached_tokens"` → **rc=1** |
| 7 并发与隔离 | `core/worktree.py`(783)、`core/lock_manager.py`(574)、`core/merge_queue.py`(1307)、`core/snapshot_backup.py`(668)、`core/session_fork.py`(729)、`core/session_manager.py`(544) | `WorktreeManager.create:318`/`remove:498`/`prune:570`/`list_orphans:624`；`LockManager.acquire:220`/`heartbeat:381`/`release:407`；`MergeQueue.enqueue_card_to_session:325`/`enqueue_session_to_base:254`/`process:383`/`notify_architect:730`；`SnapshotBackup.backup:204`/`restore:351`；`SessionForker.fork:173` | worktree 7 / sessions_locks 11 / merge_queue 6 / session_fork 6 / storage 8 | `pytest --collect-only` 按文件统计：7 / 11 / 6 / 6 |
| 8 可观测性与评测 | `runtime/event_bus.py`(203)、`api/ws.py`(100)、`api/app.py`(58)、`schemas.py`(565) | `EventBus.publish:110`、`EventBus.subscribe`、`/ws/events`（ticket + `since_seq`）、`GET /sessions/{id}/snapshot:315` | `test_auth_ws.py`(9)，含 `test_ring_window_snapshot_and_replay:165`、`test_subscribe_replays_backlog_then_streams_live:208` | `rg "\.publish\(" backend/dev_swarm` → **仅 `api/merges.py:163` 一处生产调用**；`rg "def replay\|replay_run\|stability"` → **rc=1** |

## 二、六个"完全没有"的能力面（零命中）

1. **面 1 投影/重建**：`surfaceOp`、`projection`、`project_message` 全零命中；无 prompt 组装；无接口返回 `chat_turns` 正文（仅 ≤120 字摘要）。
2. **面 2 上下文计量与压缩**：`token_meter` / `count_tokens` / `tiktoken` 零命中；`memory_compactor.py` 不存在；无 40 轮折叠、无 token 窗口预算（仅**字符**预算）。
3. **面 3 工具协议**：`tool_result` / `TOOL_CALL_MALFORMED` 零命中；`runtime/tool_sandbox.py` 不存在；无 tool_call/tool_result 配对、无生产流式拼接、无并发工具调用。
4. **面 5 错误归一化**：无统一错误码枚举/中央注册表；`CONTEXT_WINDOW_EXCEEDED` 零命中；无 LLM 错误分类、无退避重试策略（仅人工 `merge retry`）。
5. **面 6 成本统计**：`cost_ledger` 唯一写入方 `add_cost_entry` **零调用者**；无 usage / `cache_read` / `cached_tokens` 统计；无成本查询端点。
6. **面 8 评测**：无 replay 工具/CLI；无 benchmark/stability/golden 评测集；无同一任务重复跑的稳定性用例。

## 三、总量

- `pytest --collect-only -q` → **194 tests collected**（2026-12-02）。
- 最低依赖层：`core/` 不含 `subprocess` 限制仅对 `api/` 生效（`scripts/check_import_layers.py`）。
