# 设计文档修订记录（AMENDMENTS）

> `docs/design/01`~`05` 为定稿蓝图，只读（`chmod a-w`），**不就地修改**。任何经用户拍板的偏离，逐条登记在此，作为施工依据的正式补丁。
> 编号规则：`A-<序号> <日期> <涉及文档/章节>`

## A-001 2026-12-02 · 05 文档「4 项产品升级」第 1 条 · frontend 角色色相

**原因**：05 定稿的 `frontend #e11d48 / #fb7185` 与 `verifier #dc2626 / #f87171` 色相仅差 **13.2°**，达不到同一条款自己要求的「拉开色相 ≥20°」，属文档内部数学冲突；`P0-01` 硬验收（7 角色高辨识度）无法据此通过。

**用户决策**（2026-12-02，选项 A）：`frontend` 主色改为 **`#db2777`**，辅助色改为 **`#f472b6`**。

**结果**：`frontend ↔ verifier` 13.2° → **26.7°**；`frontend ↔ backend` 69.9°；7 角色两两色相间距全部 ≥20°，门禁例外列表为空（21/21 对通过）。

**落地位置**：
- `docs/design/sprite_preview/sprite_data.js`（ROLE_CATALOG + 像素块）
- `docs/design/sprite_preview/preview.css`（`--role-frontend*`）
- `docs/design/sprite_tokens.md`（色表与色相分离表）
- `docs/design/od/tokens.css`（`--role-frontend` / `--role-frontend-soft`）
- 门禁：`scripts/check_sprite_contrast.py`（`HUE_RULES.exceptions = []`）

**未改**：`docs/design/05_master_implementation_plan.md` 原文保持只读，以本条为准。

---

## A-002 2026-12-02 · 交互与通信（新增 06 号文档）

**用户原话要点**：UI 风格认可；但「谁在工作 / 智能体之间怎么互动」看不出来；对话框要简洁，工具调用与命令要隐藏；**通信最重要，必须做好**。

**用户拍板的 4 项**（全部按建议方案）：

| # | 决策 | 结果 |
|---|---|---|
| Q1 | Work Strip 位置 | **A：右栏面板头下方常驻一行**，只列正在工作/阻塞的角色 |
| Q2 | 互动可视化 | **A：`Board` 增加第三视图 `Threads`（按卡片聚合的交接线）** |
| Q3 | `board_messages` 结构化 | **加** `to_roles` / `reply_to_seq` / `thread_id` / `meta_json`，`kind` 收紧为固定枚举 |
| Q4 | 中栏工具信息 | **A：单行统计 + 点击跳右栏 ToolLogs**，不在中栏展开 |

**新增施工文档**：`docs/design/06_interaction_and_comms.md`（通信协议 8 条硬规则、线程规则、事件与接口增补、8 条可执行验收）。

**对既有文档的覆盖**：
- `02` 号 §2.3 的 `board_messages` DDL：追加 4 列 + 3 个索引（**在 `P2-01` 建表前生效，不产生迁移成本**）。
- `03` 号 §2.3（中栏工具摘要折叠条）→ 改为「单轮一行统计，点击跳 ToolLogs」。
- `03` 号 §2.4（Board 双视图）→ 改为三视图 `Cards | Feed | Threads`。

**影响范围**：`P2-01`（DDL）、`P3-04`（编排触发规则）、`P3-06`（`devswarm_post_message`）、`P4-04`（中栏折叠）、`P4-05`（Work Strip + Threads）、`P5-01`（验收）。

---

## A-003 2026-12-02 · 类型定义的权威位置（`P0-06`）

**冲突**：`05` 指定 `backend/dev_swarm/api/schemas.py`，但 `ARCHITECTURE.md` §2.1 规定 `core` 不得 import `api`；若 `core`/`runtime` 引用类型会立刻触发分层门禁 FAIL。

**决策**：权威定义放 **`backend/dev_swarm/schemas.py`（顶层模块，分层 0）**；`api/schemas.py` 仅做 re-export 薄层供路由使用。

**理由**：类型是横切契约，必须位于依赖图最底层（谁能 import 它，它不 import 任何人）。

---

## A-004 2026-12-02 · 老仓迁移策略定为「方案 A（选择性迁移）」

**用户确认**：默认方案 A，不把 `guards` / `skill_loader` 改为重写。

**范围**（详见 `docs/ARCHITECTURE.md` §8）：迁移 `guards.py`(92) / `merge_queue.py`(133) / `skill_loader.py`(182) / `registry.py`(266) / `role_skills`+`SKILL.md`(12 文件 1941 行) / 35 条用例清单；**不迁** `orchestrator.py`(1539) / `db.py`(968) / `desktop/plugin.js`(4154) / `dashboard/plugin_api.py`(620)——合计 7,281 行重写。

**判据**：能脱离宿主单独讲清楚的"知识"才迁；需要宿主上下文才成立的"实现"一律重写。每个迁移项必须在 `PROGRESS.md` 留下平价证明。

---

## A-005 2026-12-02 · 角色可配置 + 预设精灵库；`batch` 模式延后

**用户决策**：

| 问题 | 决定 |
|---|---|
| 角色能否增删调整 | **能**——角色从代码常量改为配置数据，内置 7 个作只读基线，可 clone 自定义 |
| 新角色外观 | **提供常见精灵预设供选择**（用户从预设库挑，不自己画），再选色相，三步完成 |
| `batch` 模式（定时导入/批处理） | **本轮不做**，后续可加 |

**新增规范**：`docs/design/07_role_catalog.md`——角色 JSON 模型、能力标签体系、软删生命周期、12 枚预设精灵清单、色相候选与门禁、Team Preset 关系、`batch` 扩展点。

**关键设计**：安全不变量跟着「能力标签」（`readonly`/`judge`/`orchestrate`）走，不跟着角色名走——新增角色即使忘了设限制也不会越权；颜色只来自 `accent`，预设精灵只提供几何，因此 12 枚预设 × 任意合规色相即可覆盖新增角色。

**`batch` 延后的代价控制**：`P2-01` 的 `runs.mode` 保持 `TEXT`；`P3-04` 编排层禁止 `if mode == "collab"` 硬编码，改读 `MODE_POLICY` 表——后续加 `batch` 只是新增一条 policy，不返工。

**交付状态（2026-12-02 当日）**：
- 12 枚预设精灵已产出（`PRESET_SPRITES`，几何不含颜色，每枚含 24px compact 版），门禁从 780 项扩到 **1463 项**（新增 683 项预设检查：双画布对比度、compact 每块 ≥2 单位、rect ≤60%、body 禁止 `#hex` 字面量）。
- 负向测试：把 gear 的 compact 主壳从 18 宽改成 1 → `[preset] gear: compact rect 1x18 at 7,7 below 2x2 units`，exit 1。
- 预览页新增「预设精灵库（12）」区块：每枚演示 3 种 accent（青/琥珀/紫）× 24/32/48 三尺寸。
- `batch` 已由 A-006 提前纳入范围（枚举 + `MODE_POLICY` + 防硬编码门禁已落地）。

---

## A-006 2026-12-02 · `07` §7 / A-005 · `batch` 模式纳入本轮范围

**用户决策**（2026-12-02）：`batch` 模式**现在纳入范围**（不是延后）。本条推翻 **A-005** 中「`batch` 模式（定时导入/批处理）本轮不做，后续可加」的结论。

**范围切分**：

| 内容 | 落地时点 |
|---|---|
| `RunMode` 枚举加 `batch` + TS `RUN_MODES` 同步 | **本轮**（契约层） |
| `core/mode_policy.py` 的 `ModePolicy` / `MODE_POLICY` / `policy_for()` | **本轮** |
| `scripts/check_mode_policy.py`（枚举↔策略对应 + 禁止硬编码模式分支） | **本轮** |
| `batch` 执行器（定时导入/批处理） | `P3-04`（依赖 LLM 网关与工具沙箱） |
| CLI 入口 `devswarm run --mode batch` | `P3-04` |

**四条策略**（`backend/dev_swarm/core/mode_policy.py`）：

| mode | isolated_worktree | requires_verifier | requires_merge | requires_ui | allows_parallel_cards | max_cards_default |
|---|---|---|---|---|---|---|
| `collab` | ✅ | ✅ | ✅ | ✅ | ✅ | 8 |
| `audit` | ❌ | ❌ | ❌ | ❌ | ❌ | 1 |
| `goal` | ✅ | ✅ | ✅ | ✅ | ✅ | 24 |
| `batch` | ❌ | ❌ | ❌ | ❌ | ❌ | 1 |

**约束**：`MODE_POLICY` 必须与 `RunMode` 一一对应；`policy_for()` 对未知模式抛 `ValueError`，禁止默认回落；编排代码只读策略表，不得写死模式分支（门禁 `scripts/check_mode_policy.py` 强制）。

**影响范围**：`docs/design/07_role_catalog.md` §7、`docs/PROGRESS.md` 的 `P3-04` 备注；`P2-01` 的 `runs.mode` 仍为 `TEXT`，无需迁移。



---

## A-007 2026-12-02 · `05` P2-04 文件路径 · Worktree 管理器落在 `core/worktree.py`

**偏差**：`05` P2-04 写的是 `backend/dev_swarm/runtime/worktree_manager.py`；实际交付为 `backend/dev_swarm/core/worktree.py`。

**理由**：

1. Worktree 管理是纯 Git 域同步逻辑，与已合并的 `core/project_manager.py` 同层，二者共用 `WorktreeError` / 路径归一化；
2. 依赖方向决定归属：`runtime`（层 3）依赖 `core`（层 2），若放在 `runtime`，则 `core` 的会话/编排代码要反向 import `runtime`，会形成环；
3. `scripts/check_import_layers.py` 通过（36 模块 / 11 层），`core` 未 import `runtime`/`api`。

**影响范围**：`05` P2-04 的「精确文件路径」失效，其余要求（短路径 <90、junction 复用、unlink 不跟随、remove 后 prune）全部照做。后续 `05` 若再引用 `runtime/worktree_manager.py`，以 `core/worktree.py` 为准。

---

## A-008 2026-12-02 · `05` P3-03 · 新增独立 `token_meter` 服务，取代"估算 token 达 80%"

**依据**：`PARITY_AUDIT.md` §1 面 2。P3-03 原文写"当**估算** token 达到模型窗口 `80%` 时"，但仓库内 `token_meter|count_tokens|tiktoken` **零命中**（`rg` 实测），即这句话在施工时无从执行；参照实现 `dsh` 的 `ctx.tokenMeter` 是独立服务：usage 锚点 + 增量重定价 + 每 surface node 单价 + `logRevision`。

**改动**：
1. 新增 `backend/dev_swarm/core/token_meter.py`：
   - `measure(session_id, request_header?) -> TokenMeasurement`，字段至少含 `based_on_seq`（测量所依据的会话最大 seq）、`total_tokens`、`surface_tokens`、`nodes[]`；
   - 估算规则**必须 CJK 感知**（中文/日文/韩文按字符近似 `1 char ≈ 1 token`，ASCII 按 `4 chars ≈ 1 token`）；禁止直接抄 dsh 的 4 字符/token（其 README 自认低估 CJK）；
   - 能拿到 provider 真实 usage 时以 usage 为锚点，只对锚点之后的增量重定价。
2. P3-03 的 80% 判断改为 `token_meter.measure(...).total_tokens >= 0.8 * context_window`，`context_window` 来自 provider 配置（缺失时按 provider 默认值并在事件里标注 `estimated`）。
3. 硬验收追加：`pytest tests/test_token_meter.py` 断言 ①中英混排 1000 字估算不偏离真实 usage 25% 以上 ②`based_on_seq` 随会话增长单调不减 ③窗口 8k 时构造 35 轮大输出必须触发裁剪且 `Contract` 段逐字保留。

**代价**：多一个服务与一份估算误差预算；不做则 P3-03/P3-08 的预算全是空话。

---

## A-009 2026-12-02 · `05` P3-03 / P3-08 · 压缩改为写前日志事务，且顺序固定「剪枝 → 折叠 → 摘要」

**依据**：`PARITY_AUDIT.md` §1 面 2。`dsh` 的 `compaction/start → summary → end` 让崩溃留下**可检测的孤儿锁**，且其 `toolResultPruner` 在摘要前做确定性裁剪，**能剪到阈值内就不发生摘要**（省一次调用，更关键：不产生 checkpoint 从而不破坏主对话的 prefix cache）。

**改动**：
1. 迁移 **v5** 新增表 `compaction_runs`：`id / session_id / run_id / wave_no / reason(pressure|overflow|manual) / stage(started|pruned|summarized|committed|failed) / shadowed_from_seq / shadowed_to_seq / freed_tokens / started_at / ended_at / error_code / meta_json`；**孤儿锁判定** = 存在 `stage='started'` 且 `ended_at IS NULL` 超过 10 分钟的记录，启动时清理并记事件。
2. P3-03 长循环处理顺序固定为：**① 工具输出剪枝（确定性，无模型调用）→ ② 重新计量 → ③ 仍超阈值才折叠早期 turn → ④ 仍超阈值才摘要**；每一步都写 `compaction_runs.stage`。
3. P3-08 的 `memory_compactor` 必须在事务内运行：进入前写 `stage='started'`，完成写 `stage='committed'`，异常写 `stage='failed'` + 回滚未提交的消息替换。
4. 硬验收追加：①在折叠/摘要中途 `kill -9` 模拟崩溃 → 重启后孤儿锁被清理且**消息未被半替换**（断言行数与折叠前一致）；②剪枝后已低于阈值时**零摘要调用**（用 mock LLM 计数 = 0 断言）。

**代价**：多一张表与两阶段提交逻辑；不做则压缩崩溃会留下"半折叠"状态，且永远无法自证。

---

## A-010 2026-12-02 · `05` P3-02 / P3-04 · LLM 错误归一化 + `llm_requests` 落库（成本与回放的唯一来源）

**依据**：`PARITY_AUDIT.md` §1 面 5/6。我方 `cost_ledger` 的 `add_cost_entry` **零调用方**、`cache_read|cached_tokens` 零命中、无 LLM 错误分类；`dsh` 把 provider 错误归一化为 `CONTEXT_WINDOW_EXCEEDED` 等类型供策略判定，并把 usage 随消息落库。

**改动**：
1. `providers/gateway.py` 新增 `LLMErrorCode` 枚举（至少：`CONTEXT_WINDOW_EXCEEDED`、`RATE_LIMITED`、`AUTH_FAILED`、`MODEL_NOT_FOUND`、`NETWORK_TIMEOUT`、`UPSTREAM_5XX`、`MALFORMED_STREAM`、`UNKNOWN`），**按类型而非文案**做重试/降级决策。
2. 迁移 **v5** 新增 `llm_requests`：`id / session_id / run_id / card_id / provider / model / purpose(chat|compaction|probe) / prompt_tokens / completion_tokens / cached_tokens / latency_ms / error_code / attempt_no / created_at`；每次调用（含失败）写一行。
3. `cost_ledger` 由 `llm_requests` 聚合写入（`add_cost_entry` 获得真实调用方）；新增 `GET /api/v1/projects/{id}/costs` 返回按会话/卡片的汇总。
4. 失败的模型尝试**不写 `chat_turns`**（不污染历史），只写 `llm_requests` + 事件。
5. 硬验收：`pytest` 断言 ①模拟 429 → `RATE_LIMITED` 且退避重试，最终 fallback 记录两条 `llm_requests` ②模拟超窗 → `CONTEXT_WINDOW_EXCEEDED` 触发压缩路径而非直接失败 ③`costs` 端点金额与 `llm_requests` 聚合一致。

**代价**：多一张表与一次写；不做则成本面板永远是空壳，且"为什么这次失败了"只能靠翻日志。

---

## A-011 2026-12-02 · `05` P3-08 · 锚点增加 append-only 事件流（表仍是投影）

**依据**：`PARITY_AUDIT.md` §1 面 1。`dsh` 的会话是 append-only，任何"改历史"表现为追加 `surfaceOp: replace`，因此可回放；我方 `context_anchors` 是 `UPDATE` 就地改状态，**无法回答"这个锚点什么时候变成 stale 的、谁改的"**。

**改动**：
1. 迁移 **v5** 新增 `anchor_events`：`id / session_id / workspace_key / target_path / anchor_type / event(fresh|refreshed|stale|missing|unknown) / old_sha256 / new_sha256 / reason / source(session|card:<id>|merge|fork|watcher) / merge_id / seq / created_at`；`context_anchors` 继续作为**当前状态投影**（读写路径不变，避免返工）。
2. 每次 `upsert_context_anchor` / 标记 stale / fork 重算 / merge 传播 stale，都必须在同一事务内追加一条 `anchor_events`。
3. 新增只读接口 `GET /api/v1/sessions/{id}/anchors/{path}/history`，返回该路径的状态变迁时间线。
4. 硬验收：`pytest` 断言 ①A 会话 merge 后 B 的 `a.py` 由 fresh→stale，`anchor_events` 恰有 1 条 `merge` 来源记录且 `merge_id` 对齐 ②fork 重算产生 `fork` 来源记录 ③历史接口按时间正序返回且不含未发生的状态。

**代价**：每锚点变更多一次 insert；不做则"防幻觉审计"缺最后一环——能看当前状态，看不到演变。

---

## A-012 2026-12-02 · `05` P3-08 · 压缩形态 = 确定性折叠底座 + 可选 LLM handoff（且向模型公开压缩事实）

**依据**：`PARITY_AUDIT.md` §1 面 2 与 §2。`dsh` 用一次带 8 段模板（Primary Request / Key Technical Concepts / Files and Code / Errors and Fixes / Pending Jobs / Current Work / Next Step / Critical Context）的模型调用生成 checkpoint，并明令**不得提及压缩发生过**；其社区故障（#7650 不触发、#3201 摘要被 `maxTokens` 截断导致永不完成）说明"纯 LLM 摘要"不可验证也不可靠。

**改动**：
1. P3-08 的默认路径保持**零 LLM 确定性折叠**（四分区：`Active Decisions / Fresh|Stale Pinned Facts / Open Questions / Evidence Ledger`），不产生任何模型调用。
2. 新增**可选** `handoff` 步骤：仅当①折叠后仍超阈值 且 ②总控配置开启了 `handoff_enabled` 时触发；输入**只允许**折叠后的索引（分区文本 + 锚点表 + 证据编号），**禁止重放原始历史**；输出按 `dsh` 的 8 段模板，并标注对应的 `ev-*`/锚点路径以便核对。
3. 压缩产物向模型**公开**：注入 `[compacted: N turns folded, M anchors stale, re-read required]` 提示（与 `dsh` 的隐瞒策略相反），并列出 stale 锚点路径。
4. 硬验收：①折叠路径 `mock LLM` 调用计数 **= 0** ②`Active Decisions` 逐字保留 ③开启 handoff 后输入不含任何 `chat_turns` 原文（断言输入字符串不含旧 turn 的正文片段）④提示语包含 stale 路径列表。

**代价**：多一条可选路径与一份模板；不做的代价是"意图"在折叠后丢失（模型知道做过什么，不知道为什么）。

---

## A-013 2026-12-04 · `od-01` 右栏（Work Strip / Board Threads）· BACKLOG `B-A5`

**对象**：`docs/design/od/views/od-01.html` 右栏（第 644–924 行）vs 实现 `apps/desktop/src/components/team/TeamPanel.tsx`（686 行）、`TeamBoard.tsx`（143 行）、`team.css`（1528 行）。

**决策（2026-12-04）**：**保留现状**。右栏维持 `Overview | Board | Members` 三页签、「五列任务板（todo/doing/review/done/blocked）+ 角色筛选条」与「待合并队列」；**不**按 od-01 的 `Cards | Feed | Threads` 三视图和 Work Strip 改结构。od-01 稿与 `OD_VIEW_SPECS.md` 的 Work Strip / Threads 机检契约**保留为设计目标**，不删稿、不改 `scripts/check_od_views.py`（它们校验的是稿本身，不是实现）。

**理由**：

1. 用户已多次明确「不擅改界面结构」——结构类改动必须由用户在场拍板，本轮不满足前提；`B-A5` 原文也给的是二选一，本卡选「保留现状 + 登记」。
2. 不是换一个组件：Threads 需要 Board 增加视图切换 + 按 `card_id` 聚合跳（hop）链。前端 `stores/teamStore.ts` **没有** thread/hop 派生（`types/swarm.ts:339` 只有可选 `thread_id?`，快照与事件都不给 hop 序列）；后端写入侧已有 `thread_id` / `to_roles` / `reply_to_seq`（`tools/swarm_tools.py:614-615, 776-827`），但读侧无按线程聚合的接口 → 要跨前端 store、快照契约、后端读取三层新增，不属于「收口」量级。
3. 回归面：`TeamPanel.test.tsx` **23 例** + `TeamPanel.snapshot.test.tsx` **1 例**（含「严格三页签、绝不出现 Graph」断言）会直接红；且 `B-A4` / `B-A6` 同轮在改中栏，右栏结构改动与它们的冲突成本高于收益。
4. Work Strip 的信息需求已被 Overview 的 7 角色阵列 + 实时动态**部分覆盖**，差别只在「只列忙碌角色 + 动作/目标/计时」；这部分可单独立卡，不必捆绑右栏结构重做。

**差异清单（稿 vs 实现，逐项）**：

| # | od-01 稿 | 现状实现 | 处置 |
|---|---|---|---|
| 1 | 面板头 `Live` 徽章（647-649） | 状态胶囊，六态 `live/planning/paused/blocked/done/idle` + 连接灯（`TeamPanel.tsx:596-630`） | 接受，实现信息更全 |
| 2 | **Work Strip**：`data-ds="work-strip"` 一行，只列 3 个工作中 + 1 个阻塞角色，chip 带 动作/目标/计时（654-684） | **无 Work Strip** | 接受差异；如要做，单独立卡（见「后续」） |
| 3 | 面板动作行有 `暂停` 按钮（687） | **无暂停**；推进/合并在 Overview 底部 `RunActions`（启动验收 / 合入 main，`TeamPanel.tsx:333-398`，B-D12） | 接受：无暂停后端接口，不做假按钮 |
| 4 | `Tool Logs` 计数入口（688） | 有，`data-testid="open-tool-logs"` + 条数（`TeamPanel.tsx:617-629`） | 一致 |
| 5 | 三页签 `Overview / Board(7) / Members(3)`（692-696） | 三页签同名 + 计数（Board=卡片总数，Members=有卡角色数，`TeamPanel.tsx:567-575, 632-650`） | 一致 |
| 6 | Board 内视图切换 `Cards \| Feed \| Threads` + meta「2 条交接线 · 1 未回答」（702-708） | **无视图切换**；Board 只有五列看板 + 7 角色筛选条（`TeamBoard.tsx:56-142`） | 接受差异（结构改动，本轮不做） |
| 7 | **Threads 卡片列表**：卡 id/标题/状态徽章/N 跳/hop 链（`from ─kind→ to` + 时间 + note）/未回答 question 琥珀点/「展开更早 N 跳」/「打开卡片」（710-811） | **无 Threads**；同类信息只散落在「实时动态」行与卡片抽屉 | 接受差异（依赖第 2 条的读取路径） |
| 8 | Overview 进度条 4 段（完成/执行中/阻塞/待处理）+ 图例 + `7 cards`（817-837） | 3 段（done/working/blocked）+ 4 KPI + 「第 N 轮 · done/total」行（`TeamPanel.tsx:190-221`） | 部分差异：无「待处理」段与图例，接受 |
| 9 | Swarm 阵列含「全部」tile（843-846） | 7 角色 tile 无「全部」tile；「全部 ›」在分区标题右侧、点击跳 Members（`TeamPanel.tsx:223-261`） | 接受（入口存在，位置不同） |
| 10 | Live Activity 行字段：角色 / 工具 / 目标 / 耗时（880-905） | 时间 / 类型标签 / 摘要；**无耗时字段**（`TeamPanel.tsx:273-299`） | 接受：事件流不带耗时 |
| 11 | Merge Queue 在页签容器**外**常驻面板底部（910-922） | `MergeQueueStrip` 只在 Overview 页签内，且队列为空时整块不渲染（`TeamPanel.tsx:327, 400-470`） | 差异：切到 Board/Members 看不到合并队列；接受 |
| 12 | Merge Queue 三个按钮：查看冲突详情 / 重试合并 / 通知 Architect（917-921） | 两个按钮：重试合并 / 通知架构师（`TeamPanel.tsx:442-463`） | 缺「查看冲突详情」；接受（抽屉内已有冲突文件列表） |
| 13 | 状态用中文徽章 `Conflict`（914） | 直接渲染 `item.status` 原始值（`TeamPanel.tsx:434`） | **文案缺口**，非结构问题，记入后续小修 |
| 14 | Members 页签只声明、**无 pane 内容**（`od-01.html:695`） | 完整成员卡（7 角色 + 状态 + 当前动作 + 内联 steer + 归档折叠，`TeamMembers.tsx` 203 行） | 稿未画，无法逐项比对；实现超出稿，接受 |
| 15 | Board `Cards` 态未导出（稿只落 Threads 态） | 五列 todo/doing/review/done/blocked（`TeamBoard.tsx:88-142`） | 列布局无法逐项比对；与 `OD_VIEW_SPECS.md` 通用约束不冲突 |
| 16 | 右栏宽 372px（`UI_SPEC.md` §9.1 实测） | `--ds-right-w: 372px` / `--ds-right-min: 22rem`（`theme/tokens.css:93-94`） | 一致 |

**不做的事**：不改任何 `.tsx` / `.css` / `od-01.html`；不删 `check_od_views.py` 里的 work-strip / threads 检查（稿仍是目标态）；不新建 `REVIEW-*` 卡。

**后续（不在本卡）**：① `Merge Queue` 状态文案改中文徽章（第 13 条，1 处渲染 + i18n 双写）；② Work Strip 若做，先只读一行、只列 `doing/blocked` 角色，再考虑计时；③ Threads 若做，先补按 `thread_id` 聚合的读取路径（后端接口 + `teamStore` 选择器），再动 UI。

**影响**：`docs/BACKLOG.md` 的 `B-A5` 关闭为「已决策：保留现状 + AMENDMENTS 登记」；`docs/design/UI_SPEC.md` §9.4 第 6 条加指针。
