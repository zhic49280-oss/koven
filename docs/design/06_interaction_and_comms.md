# Dev Swarm Desktop — 智能体通信协议与交互可视化规范（06 号文档）

> **性质**：施工补充规范。`01`~`05` 为定稿蓝图（只读），本文件补齐其中**缺失的「成员通信协议」**，并固化 2026-12-02 用户拍板的 4 项交互决策（`AMENDMENTS.md` A-002）。
> **优先级**：与 01/02/03 冲突时以本文件为准；本文件覆盖 `P2-01`（DDL）、`P3-03/P3-04`（编排与 steer）、`P4-05`（右栏）、`P4-04`（中栏）的实现口径。
> **一句话**：`board_messages` 是团队唯一的对讲机；没有协议的通道等于没有沟通。

---

## 一、现状与根因（为什么现在"看不出谁在和谁说话"）

`02` 号文档 §2.2 已规定：`frontend`/`backend`/`docs` **互不共享推理过程，只能通过 `board_messages` 通信**。这个方向是对的，但落地结构不足：

| 现状 | 后果 |
|---|---|
| `board_messages` 只有 `author`，**没有 `to_roles`** | 无法知道这条消息发给谁，只能从正文 `@xxx` 正则猜 |
| `kind` 是自由文本，默认 `'progress'` | 无法区分"派单/提问/打回/公告"，UI 不能按语义渲染 |
| 没有 `reply_to_seq` / `thread_id` | 无法把"提问 → 回答"连成线，Feed 只能当流水账 |
| 派单、阻塞、打回没有强制内容要求 | Agent 会写"我做完了"这种无法核验的消息，甚至干脆不沟通 |
| 中栏把工具调用一条条铺开 | 对话被日志淹没，用户看不到"团队在干什么" |

**结论**：通道有了，缺三样东西 —— **结构化边**（发给谁、回哪条）、**消息类型**（语义）、**触发规则**（什么时机必须发）。本节之后逐条补齐。

---

## 二、数据层：`board_messages` 扩展（`P2-01` DDL 修订）

```sql
CREATE TABLE IF NOT EXISTS board_messages (
    seq            INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id     TEXT NOT NULL REFERENCES swarm_sessions(id) ON DELETE CASCADE,
    run_id         TEXT NOT NULL DEFAULT '',
    card_id        TEXT NOT NULL DEFAULT '',            -- 除 broadcast 外必填
    thread_id      TEXT NOT NULL DEFAULT '',            -- = card_id；session 级为 'session'
    author         TEXT NOT NULL,                       -- role id | 'user' | 'system'
    to_roles       TEXT NOT NULL DEFAULT '[]',          -- JSON 数组，如 ["backend","verifier"]
    kind           TEXT NOT NULL DEFAULT 'progress',    -- 见 §2.2 枚举
    reply_to_seq   INTEGER,                             -- 回答/跟进时指向被回复的 seq
    body           TEXT NOT NULL,
    attachments_json TEXT NOT NULL DEFAULT '[]',
    evidence_refs_json TEXT NOT NULL DEFAULT '[]',
    meta_json      TEXT NOT NULL DEFAULT '{}',          -- open_question_id / failing_items / reason_code
    created_at     REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_msgs_session_seq ON board_messages(session_id, seq);
CREATE INDEX IF NOT EXISTS idx_msgs_thread      ON board_messages(session_id, thread_id, seq);
CREATE INDEX IF NOT EXISTS idx_msgs_card        ON board_messages(card_id, seq);
```

### 2.1 `kind` 固定枚举（不得扩展为自由文本）

| kind | 语义 | 谁可以发 | 必带字段 |
|---|---|---|---|
| `handoff` | 派单/交接 | architect | `to_roles`、`card_id`、`meta.contract_ref`、`meta.ownership`、`meta.dod_commands` |
| `question` | 向人提问 | 任意 worker / verifier | `to_roles`、`meta.open_question_id` |
| `answer` | 回答问题 | 任意角色 / user | `reply_to_seq`、`meta.open_question_id` |
| `block` | 声明阻塞 | 任意 worker / verifier | `meta.reason_code` ∈ `missing_info｜missing_tool｜conflict｜permission｜test_failed` |
| `unblock` | 解除阻塞 | 阻塞发起者 / architect | `reply_to_seq` |
| `review_request` | 交卷待审 | worker | `to_roles=["verifier"]`、`evidence_refs` 非空 |
| `review_result` | 验收裁决 | verifier | `meta.result` ∈ `pass｜reject`；reject 时 `meta.failing_items[]` 非空 |
| `decision` | 契约/方案锁定公告 | architect | `meta.decision_id`（对应 `working_memory_items.id`） |
| `progress` | 低频进度 | 任意 | —（**默认不进中栏**） |
| `note` | 人工评论 | user | 可带 attachments |

### 2.2 线程规则

- `thread_id = card_id`：所有围绕一张卡的沟通落在同一条线上；`broadcast/decision` 落 `thread_id='session'`。
- `reply_to_seq` 只允许指向**同 session、同 thread** 的既有 seq（DB 层校验，跨卡回复直接拒绝）。
- 一张卡的线可以被多个角色接续（`architect → backend → verifier → backend`），`Threads` 视图即按 `thread_id` 聚合。

---

## 三、协议：什么时机必须发什么（这是"沟通做好"的核心）

> 没有触发规则的通道，Agent 会退化成"各干各的"。以下为硬性要求，由 `Orchestrator` 与 `ToolSandbox` 共同保证。

1. **派单必发 `handoff`**：`devswarm_dispatch_wave` 内为每张卡写一条，含 contract 摘要、ownership glob、DoD 命令。同一 `(card_id, attempt)` 重复派单**幂等合并**，不产生第二条。
2. **阻塞必发 `question` 或 `block`**：Worker 无法继续时必须二选一（缺信息 → `question`；缺工具/权限/冲突 → `block`），并在 `meta` 挂 id/原因码。**禁止静默卡住**：卡片超过 `timeout_seconds` 无任何消息 → 自动标 `stalled` 并发提醒给 architect。
3. **回答必须闭环**：任意 `answer` 必须带 `reply_to_seq` 与 `open_question_id`；落库后由 Orchestrator **自动**将该 `working_memory_items` 置 `resolved`，并向提问方的 `steer_queue` 注入一条结构化上下文（不是重发全文）。
4. **交卷必走 `review_request` + 证据**：`devswarm_submit_card_result` 生成 `review_request`，`evidence_refs` 必须非空且时序新鲜（沿用 `P3-09` 硬核验）。
5. **裁决必给失败项**：`review_result(reject)` 必须带 `failing_items[]`（每条含 `file`/`expected`/`actual`/`evidence_id`），Worker 据此返工，不允许"再改改"式打回。
6. **公告只由 architect 发 `decision`**；`broadcast` 仅 architect，且 `thread_id='session'`。
7. **消息体预算**：`body` ≤ 2000 字符；超长内容走 `attachments_json` 或 `evidence_refs_json` 引用，**禁止把整段日志塞进消息**。
8. **时效**：`question` 若 10 分钟无 `answer`，向 architect 推送 `board.question.overdue`；同一卡片同一问题不得重复发（幂等按 `open_question_id`）。

---

## 四、UI：三处让"谁在工作 / 谁在和谁说话"变得可读

### 4.1 Work Strip（工作带，常驻右栏面板头下方）

```
● 验收 verifier  blocked  C-03 缺 DoD 命令 · 42s
◐ 后端 backend   edit_file src/api/session.ts · 12s
◐ 侦察 researcher web_search "oauth pkce" · 4s
```

- **只列正在工作/阻塞的角色**，空闲者不出现（不是 8 个都亮着）。
- 每 chip：16px 精灵 + 中文角色 + `activity_kind` 动词 + 目标 + 计时；颜色取 `--role-*`。
- 点击 chip → `Members` 定位并展开该角色；右键 → 打开 `ToolLogs` 并预过滤该角色。
- 数据源：`tool.started` / `tool.completed` / `llm.delta`（activity）+ `card.updated`（状态）；**禁止前端自行推断**。
- 与 4-KPI 同源同计数：KPI「执行中 N」= Work Strip 中 `working` 数量。

### 4.2 Threads（交接线，`Board` 页签第三个视图：`Cards | Feed | Threads`）

```
C-03  会话存储并发写            [blocked]
architect ──handoff──▶ @backend  (12:04:11)   契约+ownership+DoD
@backend  ──question──▶ architect (12:06:02)  缺：会话表唯一索引定义
architect ──answer───▶ @backend  (12:07:40)   已补：UNIQUE(session_id, turn_no)
@backend  ──review_request──▶ @verifier (12:11:22)  ev-8f21, ev-8f22
@verifier ──review_result(reject)──▶ @backend (12:13:05) 缺 DoD 命令实测
@backend  ──review_request──▶ @verifier (12:18:40)  ev-9a10
@verifier ──review_result(pass)──▶ @architect (12:20:02) 已入 Merge Queue
```

- 一行一张卡；箭头表示 `to_roles`，标签显示 `kind`，右侧显示时间/证据数。
- 折叠规则：默认显示最后 3 跳 + `展开全部 N 条`；`question` 未回答的线程在行首标琥珀点。
- 点击任一跳 → 打开 `CardDetailDrawer` 的「评论与回执」并定位该 seq。

### 4.3 中栏对话流（只留四类内容）

**允许出现**：用户消息 / Architect 结论 / Wave 结算卡 / 阻塞卡（需要用户回话的）。

**工具调用一律折叠成一行统计**（每轮一条，灰字，可点）：

```
⚙ 14 次调用 · 读 6 写 3 跑 2 · 3 个文件 · 2m18s        ›
```

- 点击**不在中栏展开**，跳到右栏 `ToolLogs` 并按 `(run_id, turn_id)` 预过滤。
- 工具运行期间，中栏只显示一条 `工作中…` 状态行（含当前角色 + 动词），结束后替换为上面的统计行。
- Architect 的中间台词（"我先派 researcher 查一下"）不写 `chat_turns`，写 `board_messages(kind='progress')`，只在右栏可见。
- `llm.delta` 上的流式文本仍实时显示，但只显示最终结论；结论完成前不落库 `chat_turns`。

---

## 五、事件与接口增补

| 项 | 内容 |
|---|---|
| WS 事件 | 新增 `board.thread.updated`（payload: `{card_id, thread_id, last_seq, open_questions, state}`）与 `board.question.overdue`（`{card_id, seq, waited_sec}`） |
| REST | `GET /api/v1/sessions/{id}/threads`（按 card 聚合，含每跳 `{seq, author, to_roles, kind, reply_to_seq, created_at, evidence_count}`）；`GET /api/v1/sessions/{id}/threads/{card_id}` |
| 工具 | `devswarm_post_message(kind, to_roles, card_id, body, meta, reply_to_seq)` 暴露给所有角色；`devswarm_answer_question` 为 architect 专用便捷封装 |
| 快照 | `GET /api/v1/sessions/{id}/snapshot` 增加 `threads` 摘要与 `work_activity[]`（供 Work Strip 首帧渲染，避免首屏空白） |

---

## 六、验收（写成可执行测试，`P3-04` / `P5-01` 必跑）

1. 同一 `(card_id, attempt)` 重复 `handoff` → 库里只有 1 条。
2. `question` 无 `answer` 且超 10 分钟 → 产生 `board.question.overdue` 事件，且不重复产生。
3. `answer` 落库 → 对应 `open_question` 变 `resolved`，提问方 `steer_queue` 收到结构化注入（断言 payload 无全文复读）。
4. `review_result(reject)` 缺 `failing_items` → DB/服务层拒绝写入（400）。
5. `reply_to_seq` 指向其它卡片的 seq → 拒绝（400）。
6. `Threads` 接口对一张卡返回的跳数与 `board_messages` 计数一致，顺序按 `seq` 升序。
7. 中栏渲染断言：单轮 14 次工具调用 → `chat_turns` 里只有 1 条用户消息 + 1 条 architect 结论 + 1 条统计行（`tool_summary_json`），不产生 14 条消息。
8. Work Strip 与 4-KPI 计数一致；空闲角色不出现。

---

## 七、落地顺序（不跳步）

| 步骤 | 改动 | 依赖 |
|---|---|---|
| `P2-01` 前置 | 采用 §2 的 DDL（含 `to_roles/reply_to_seq/thread_id/meta_json` 与三个索引） | 无 |
| `P3-04` | Orchestrator 实现 §3 的 8 条触发规则 + 自动 resolve/unblock | `P2-01` |
| `P3-06` | 新增 `devswarm_post_message` / 便捷封装；`submit_card_result` 产出 `review_request` | `P3-04` |
| `P4-05` | Work Strip + Threads 视图 + Live Activity 区分 handoff/review | `P3-04` |
| `P4-04` | 中栏工具折叠成单行统计 + 跳转 ToolLogs | `P4-05` |
| `P5-01` | 跑 §6 的 8 条验收 | 以上全部 |
