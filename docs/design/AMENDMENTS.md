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

## A-003 2026-12-02 · 05 文档 P0-06 / ARCHITECTURE §4 · 共享类型契约分层归属

**原因**：`05` 的 `P0-06` 把 Pydantic 权威模型放在 `backend/dev_swarm/api/schemas.py`，但 `ARCHITECTURE.md` §2.1 规定 `core` / `runtime` / `storage` 等下层**不得 import `api`**（`scripts/check_import_layers.py` 会判反向依赖 FAIL）。分层规则是代码必须遵守的硬约束，路径以分层为准。

**决策（2026-12-02，P0-06 施工拍板）**：

| 位置 | 角色 |
|---|---|
| `backend/dev_swarm/schemas.py` | **权威定义**（顶层模块，分层 0：谁都可以 import，它不 import 任何业务层） |
| `backend/dev_swarm/api/schemas.py` | 兼容薄层：仅显式 re-export 常用名，供 `api/routes` / `api/ws` 使用，不持有模型定义 |

**结果**：
- `scripts/check_schema_sync.py` 从 `dev_swarm.schemas` 导出 `model_json_schema()` 校验 `apps/desktop/src/types/swarm.ts`；
- `api/schemas.py` 保留 P0-06 约定的 import 路径，路由无需感知分层调整；
- `ACTIVITY_KIND_BY_TOOL`、全部枚举与 `WsEventEnvelope` 均只在权威模块定义一次，禁止两处复制。

**覆盖**：`docs/ARCHITECTURE.md` §4「前后端类型」权威位置一栏中的 `backend/dev_swarm/api/schemas.py` 按本条解释为 `backend/dev_swarm/schemas.py`。`05` 原文保持只读，以本条为准。

