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
