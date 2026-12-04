# Koven 多智能体通讯与上下文架构设计

> **历史存档（2026-12-04 设计计划，已完成使命）**：实现已按 [`docs/BACKLOG.md`](../../BACKLOG.md) §F.4 收口；现行架构约束见 [`docs/ARCHITECTURE.md`](../../ARCHITECTURE.md)，事实来源见 [`docs/README.md`](../../README.md)。

> 配套：`2026-12-04-agent-harness-and-extension-center-v2.md`（计划）、`2026-12-04-impl-spec.md`（施工细则）
> 性质：设计文档（架构决策 + 具体数据结构 + 实施顺序）。批准前不动代码。
> 目标：把「团队配合」从概念变成可实现的通讯协议与上下文规则。

---

## 0. 先说三个查证结果（它们决定了怎么设计）

| 事实 | 证据 | 影响 |
|---|---|---|
| **主 agent 没有对话记忆** | `controller_loop.py:241-248`：`messages = [system, 当前这条 user]`，不读历史 turn | 所谓「会话」现在是一次次无状态指令；必须先补历史，才谈压缩 |
| **主 agent 没有上下文压缩** | 只有 `token_watermark` 记账（`controller_loop.py:518-528`），无 prune/fold | 补了历史后必须同时补压缩，否则长会话必爆 |
| **worker 已有完整压缩管线** | `worker_loop.py:667-760`：剪枝 → 折叠 → handoff → 硬裁剪，写 `compaction_runs` 写前日志；`memory_compactor.py` 是零 LLM 折叠（决策逐字保留） | 主 agent 直接复用这套，不重新发明 |

通讯侧的现状是**原语齐、协议缺**：
`board_messages` 已有 `kind`（handoff/question/answer/block/unblock/review_request/review_result/decision/progress/note）、`thread_id`、`to_roles`、`reply_to_seq`、`evidence_refs_json`、`meta_json`；
`child_runs` 已有 `correlation_id`；
但：没有投递语义（谁收到、是否已处理）、没有超时与升级、没有产物仓库（正文靠 body 传）、没有无进展检测。
再加上 `post_message` 的 TypeError（`controller_loop.py:488`），整条链现在是断的。

---

## 1. 设计原则（五条，后面所有细节都由它们推出）

1. **消息只传结论，正文进产物仓库**——消息 ≤2000 字符，长内容用 `artifact_id` 引用。防止互相灌水、防止传话失真、防止上下文爆炸。
2. **上下文是分配出来的，不是继承来的**——子代理只拿「角色 + 契约 + 相关产物切片」，绝不复制父会话全文。这是隔离与降幻觉的核心。
3. **事实与推断分开存**——黑板里每条事实必须有来源（工具证据/文件/URL），推断单独标 `unverified`，下游看到来源再决定信不信。
4. **压缩不产生新事实**——确定性折叠优先；任何 LLM 摘要只能做「索引」，且必须带原文引用，禁止用摘要替代证据。
5. **每个等待都有上限**——任何 handoff 必须有 deadline；超时升级到项目经理，最终升级到用户。系统不允许「静静卡住」。

---

## 2. 通讯模型：三条通道

现实团队不是群聊，是**三种不同性质的沟通**。对应三套机制：

| 通道 | 用途 | 载体 | 语义 |
|---|---|---|---|
| **契约**（contract） | 派活：目标、验收、边界、输入输出 | `cards` + `handoff` 消息 | 单向、结构化、不可协商（要改就重新锁契约） |
| **信箱**（mailbox） | 问答：我问你答、澄清、打回 | `board_messages` 的 `question/answer/review_*` | 点对点、有 `reply_to`、有 `requires_reply` |
| **黑板**（blackboard） | 共享事实：决策、结论、产物索引、未决问题 | `working_memory_items` + `artifacts` | 只追加、可标注 stale/conflict、任何人可读 |

**为什么不用单一消息流**：一条消息流会让「任务」和「聊天」混在一起，模型分不清哪条是指令、哪条是参考。三条通道各有明确读取规则，模型才知道「我现在该看什么」。

---

## 3. 消息信封（协议核心）

### 3.1 结构（扩展现有 `board_messages`，增量列）

```json
{
  "id": "msg-7f3a",
  "seq": 128,
  "ts": "2026-12-04T10:12:33Z",
  "session_id": "sess-a4b5",
  "run_id": "run-e677",
  "card_id": "card-844d",
  "thread_id": "card-844d",

  "from": "architect",
  "to": ["researcher"],
  "correlation_id": "task-9c21",

  "kind": "handoff",
  "subject": "查南昌今天天气",
  "body": "目标：给出南昌今天天气（温度/天气/风力）。验收：必须带来源 URL 与查询时间。边界：只读，不要写文件。",
  "artifacts": ["art-input-1"],
  "evidence_refs": [],

  "requires_reply": true,
  "deadline_at": 1796305200,
  "priority": "normal",
  "status": "queued",
  "reply_to": null
}
```

### 3.2 字段规则

| 字段 | 规则 |
|---|---|
| `kind` | 见 §3.3；写入后不可变 |
| `to` | 空 = 发到 `thread`（相关人可见）；`["researcher"]` = 指定角色；`["agent:sub-12"]` = 指定实例 |
| `correlation_id` | 一次任务从派发到交付共用同一个 id，用于幂等与追踪 |
| `requires_reply` | true 时进入收件人的待办队列；未回则超时升级 |
| `deadline_at` | 必填（handoff 默认 10 分钟，question 默认 5 分钟） |
| `status` | `queued → delivered → working → done / failed / timeout / cancelled` |
| `body` | ≤2000 字符；超了必须拆成 artifact |
| `artifacts` | 引用产物 id，不塞正文 |
| `evidence_refs` | 引用 `ev-*`，供证据门禁校验 |

### 3.3 消息类型语义（每种只允许特定角色发）

| kind | 谁发 | 含义 | 收件人必须做什么 |
|---|---|---|---|
| `handoff` | 项目经理/上级 | 派活（含契约） | 接单 → `working` |
| `result` | 执行者 | 交付（含产物/证据） | 验收或打回 |
| `question` | 任何人 | 需要澄清 | 回答或转交 |
| `answer` | 被问者 | 回答 | 可继续 |
| `block` | 执行者 | 卡住了（缺信息/权限/依赖） | 项目经理决策或升级用户 |
| `unblock` | 项目经理 | 解除阻塞（附新信息） | 继续 |
| `review_request` | 执行者 | 请审查 | 审查者给结论 |
| `review_result` | 审查者 | approve / reject（附理由） | 执行者修或收口 |
| `decision` | 项目经理/用户 | 拍板（记录到黑板） | 全体遵守 |
| `progress` | 任何人 | 进度（不要求回复） | 无 |
| `note` | 任何人 | 备注 | 无 |

### 3.4 投递语义

- **至少一次**：消息入库即视为投递；收件人处理时按 `correlation_id + kind` 幂等（重复不重复执行）。
- **已读/已处理**：`status` 落库；UI 上「未读」= `queued|delivered`。
- **超时**：`deadline_at` 到期且 `requires_reply` → 发 `progress(timeout)` 给上级，并把卡标 `blocked_reason=TIMEOUT`。
- **升级路径**：子代理 → 项目经理 → 用户。最多两级，禁止无限重试。
- **取消**：用户 `interrupt` 时，该 run 下所有 `queued/working` 消息转 `cancelled`，子代理收到取消信号。

### 3.5 防传话失真（实操规则）

1. **转发必须带 refs**：任何「根据 researcher 的结论……」必须附 `artifacts`/`evidence_refs`；没有就视为无来源，verifier 直接打回。
2. **摘要不替代原文**：下级交付时同时给 `摘要（≤500 字）+ artifact_id`；上级需要细节时用 `read_artifact` 取原文。
3. **冲突标记**：同一事实两个来源不一致 → 黑板标 `conflict`，两边 refs 都保留，交给项目经理裁决。

---

## 4. 上下文架构（隔离与压缩）

### 4.1 四层上下文，各层归属明确

```
L0 身份层（长期不变）
   角色档案 + 技能 + 工具白名单 + MEMORY.md/USER.md 切片
L1 任务层（每个任务独立）
   契约：goal / acceptance / ownership / 输入 artifacts / 输出契约 / 截止时间
L2 会话层（本次对话）
   最近 N 轮 turns（压缩候选）
L3 共享层（跨任务）
   黑板：facts / decisions / artifacts 索引 / open questions
```

**派活时的拼装规则（这是隔离的关键）**：

```
子代理 prompt = L0(角色) + L1(契约) + L3 的相关切片
              ≠ 父会话全文
```

L3「相关切片」怎么选（`harness/context.py::select_shared`）：

1. 契约里 `artifacts` 直接给全文（受 token 预算约束）；
2. 同 `card_id` / 同 `thread_id` 的 facts 与 decisions；
3. 最近 10 条全局 decisions（逐字）；
4. 不超过预算的 open questions；
5. 其余一律不给——**不给 = 防幻觉**，模型不会拿无关上下文编故事。

### 4.2 Token 预算分配（默认，可配）

| 区块 | 占比 | 说明 |
|---|---|---|
| system（角色+技能） | 10% | 超了裁技能，不裁角色 |
| 契约 | 10% | 不可裁 |
| 输入产物 | 25% | 按相关度取，超了给摘要 + 路径 |
| facts/decisions | 15% | decisions 逐字优先 |
| 最近 turns | 30% | 压缩候选 |
| 输出预留 | 10% | 不参与拼装 |

### 4.3 压缩：三层，各管一段

| 层 | 触发 | 做法 | 是否用 LLM |
|---|---|---|---|
| **turn 层**（每轮） | 工具输出 > 4000 字符 | 截断 + 全文落盘 + 给路径 | 否 |
| **会话层**（每会话） | 压力 ≥0.8 或 ≥40 轮 | ① 剪枝工具输出 →② 确定性折叠早期 turn（决策逐字保留）→③ 索引 handoff →④ 硬裁剪 | 默认**否**（沿用 `memory_compactor`） |
| **任务层**（每张卡） | 卡收口 | 生成结构化摘要：goal/结论/改动文件/证据/未决问题 → 存 artifact | 否（模板抽取，字段来自真实数据） |
| **跨会话** | 用户手动或每 N 轮 | 写 `MEMORY.md`（事实/决策） | 是（但只写"事实句"，不写叙事） |

**必须补的**：主 agent（chat 模式）现在完全没有会话层压缩。设计上直接复用 worker 的 `guard_context`：把 `harness/context.py` 做成两边共用，主 agent 每轮进模型前调一次。

**压缩后的可解释性**：折叠必须留下
`[compacted: 12 turns folded, 3 anchors stale, re-read required: src/a.py]`，
并且 decisions 逐字保留。模型知道"自己忘过什么、哪些要重读"，这比"无痕摘要"更抗幻觉。

### 4.4 记忆分层

| 层 | 位置 | 生命周期 | 写入者 |
|---|---|---|---|
| 会话记忆 | `chat_turns` + 折叠索引 | 会话 | 系统 |
| 项目记忆 | `working_memory_items`（facts/decisions/open questions） | 项目 | 模型（经工具）+ 系统（证据） |
| 用户记忆 | `MEMORY.md` / `USER.md` | 跨项目 | 模型（`memory_write`）+ 用户手改 |

---

## 5. 角色能力矩阵（你要的「不同人不同模型不同技能」）

```yaml
# config.yaml
roles:
  architect:            # 项目经理：不写代码，只拆解、验收、汇总
    model: { provider: xiaomi, name: mimo-v2.6-pro }
    skills: [planning, decomposition, review]
    tools: [devswarm_*, read_file, list_dir, web_search]
    write: false
  researcher:           # 调研：只读，重搜索
    model: { provider: deepseek, name: deepseek-chat }
    skills: [web-research, source-critique]
    tools: [web_search, web_extract, read_file, list_dir, search_code]
    write: false
  planner:              # 出方案/文档结构
    model: { provider: anthropic, name: claude-sonnet }
    skills: [writing-plans, architecture]
    tools: [read_file, list_dir, search_code, write_file]   # 只写 docs/
    ownership: ["docs/**"]
  writer:
    model: { provider: anthropic, name: claude-sonnet }
    skills: [technical-docs]
    tools: [read_file, write_file]
    ownership: ["docs/**", "**/*.md"]
  frontend:
    model: { provider: xiaomi, name: mimo-v2.6-pro }
    skills: [frontend-design, claude-design]
    tools: [read_file, write_file, edit_file, run_command, browser_*]
    ownership: ["apps/desktop/**"]
  backend:
    model: { provider: deepseek, name: deepseek-reasoner }
    skills: [tdd, systematic-debugging]
    tools: [read_file, write_file, edit_file, run_command]
    ownership: ["backend/**"]
  reviewer:             # 代码审查：只读 + 强推理
    model: { provider: anthropic, name: claude-opus }      # 贵但准
    skills: [code-review, receiving-code-review]
    tools: [read_file, search_code, git_inspect]
    write: false
  verifier:             # 独立验收：白纸复跑
    model: { provider: xiaomi, name: mimo-v2.6-pro }       # 与开发者不同模型，降低同源偏差
    skills: [verification-before-completion, dogfood-qa]
    tools: [run_command, read_file, git_inspect]
    write: false
```

要点：

- **reviewer 和 verifier 必须与被审查者用不同模型**（同模型同偏差，审查等于自证）。
- **技能是「注入的文本」，不是能力**：技能决定"怎么做"，工具决定"能做什么"，模型决定"做得多好"。三者分开配。
- 角色技能放在 `skills/<name>/`，frontmatter 声明 `roles: [reviewer]`，路由自动注入。

---

## 6. 降幻觉：七道闸（现有 3 道 + 新增 4 道）

| # | 闸 | 现状 | 新增/补强 |
|---|---|---|---|
| 1 | 契约可执行验收（DoD 命令） | 有 | 保持 |
| 2 | 证据门禁（`ev-*` + TDD RED→GREEN） | 有（`evidence_gate.py`） | 保持 |
| 3 | verifier 白纸复跑 | 有 | 保持 |
| 4 | **引用校验** | 无 | 任何事实性结论必须带 `artifacts`/`evidence_refs`；verifier 打回 `UNSOURCED_CLAIM` |
| 5 | **冲突检测** | 无 | 黑板同主题两来源不一致 → `conflict` + 升级 |
| 6 | **未验证标注** | 部分 | 子代理输出进黑板默认 `unverified`，verifier 通过才 `verified` |
| 7 | **人类确认点** | 有（plan approval） | 决策类（改需求/花钱/删数据）必须 `decision` 消息 + 用户确认 |

---

## 7. 失控与死锁（系统必须能自己发现）

| 症状 | 检测 | 处理 |
|---|---|---|
| 无进展 | 同一卡连续 3 轮没有新证据/新文件/新消息 | 标 `stalled`，项目经理重派或改契约 |
| 循环依赖 | 卡片 `depends_on` 图有环 | 锁契约时直接拒绝（现有可能没有） |
| 重复劳动 | 两个子代理同 topic 写黑板 | 黑板按 `subject_hash` 去重，保留带证据的那条 |
| 死等 | `requires_reply` 超 deadline | 升级（§3.4） |
| 成本失控 | run 成本超预算 | 中止 + 汇报已花费（现有 `max_run_cost_usd`） |
| 上下文投毒 | 子代理把未验证结论当事实传给下游 | 黑板只收 `verified`；`unverified` 显式标注 |

---

## 8. 三个端到端剧本（验收用）

### 8.1 「南昌今天天气」（轻任务，一个人也够）

```
用户 → PM
PM：判断可直接答？→ 模型不知道实时天气 → 派活
PM --handoff--> researcher：查南昌今天天气，要温度/天气/风力 + 来源 URL + 查询时间
researcher：web_search → web_extract → result(art-weather-1, ev-1)
PM：读 artifact → 一句话回答用户（附来源与时间）
```

验收：用户看到的回复含来源链接与时间；`board_messages` 有 2 条（handoff/result）；无 card 写入。

### 8.2 「做一份调研报告」（分工链）

```
用户 → PM
PM --handoff--> researcher：调研 X 的市场规模/玩家/趋势，输出结构化数据（表格）
researcher --> result(art-data, ev-*)
PM --handoff--> planner：基于 art-data 写报告大纲
planner --> result(art-outline)
PM --handoff--> writer：按大纲写正文（只写 docs/report.md）
writer --> review_request --> reviewer --> review_result(approve)
PM：汇总结论 + 需要用户确认的 3 个决策点
用户确认 → 收口
```

验收：每个 handoff 有 `correlation_id`；writer 只改了 `docs/report.md`（ownership 生效）；reviewer 结论带 refs。

### 8.3 「写一个软件」（并行工程）

```
PM：拆 5 张卡（frontend×2 / backend×2 / docs×1），锁契约（含 DoD 命令）
wave1：frontend-backend 并行（workspace 隔离）
每个卡：dev → review_request → reviewer → review_result
wave1 结算 → verifier 白纸复跑（不同模型）→ 证据门禁
wave2：docs（依赖 wave1 产物）
PM：合并队列 → 用户确认 → 合入
```

验收：卡不会越界写（ownership）；verifier 必须自产证据；合并前 DoD 全绿。

---

## 9. 观测（团队面板显示什么）

用户视角只关心三件事：**谁在干什么、卡在哪、要你决定什么**。

| 区块 | 内容 | 数据来源 |
|---|---|---|
| 消息流 | 按 `thread` 折叠的对话（默认只看 `decision/handoff/result`） | `board_messages` |
| 待办 | `requires_reply` 未回的（按 deadline 排序） | 同上 |
| 依赖图 | 卡片 `depends_on` 拓扑 | `cards` |
| 产物 | artifacts 列表（标题/大小/来源） | `artifacts` |
| 预算 | 成本/轮次/剩余 | `cost_ledger` |
| 需要你 | `decision` 与 `block(needs_user)` | 同上 |

不显示：内部 `correlation_id`、wave 号、attempt 次数、工具参数（这些进「详情」抽屉）。

---

## 10. 实施顺序（在 v2 的 P2 里展开）

### P2a 通讯总线（4 人日）

| ID | 任务 | 验收 |
|---|---|---|
| T2a.1 | 修 `post_message`（v2 T0.1） | 路由级回归 |
| T2a.2 | 迁移：`board_messages` 加 `correlation_id / requires_reply / deadline_at / priority / status` | 迁移幂等 |
| T2a.3 | 投递：`status` 流转 + 幂等（correlation+kind）+ 超时扫描（后台每 10s） | 单测：重复投递只执行一次；超时发出升级 |
| T2a.4 | 路由：`to` 解析（角色/实例/thread） | 单测 |
| T2a.5 | `result` 消息带 `artifacts` 校验 | 单测：无产物/无证据的 result 被拒 |

### P2b 上下文与压缩（5 人日）

| ID | 任务 | 验收 |
|---|---|---|
| T2b.1 | **主 agent 补会话历史**：从 `chat_turns` 取最近 N 轮进 messages | 单测：第二轮能引用第一轮内容 |
| T2b.2 | `harness/context.py` 统一压缩（prune/fold/trim），主 agent + worker 共用 | 单测：0.8 压力触发；决策逐字保留 |
| T2b.3 | 简报拼装 `build_briefing(role, contract, shared)` + token 预算 | 单测：子代理 messages 不含父正文 |
| T2b.4 | 产物仓库 `artifacts` 表（id/path/sha256/size/summary/source） | 单测：写入后可读、hash 校验 |
| T2b.5 | 任务级摘要（卡收口写 artifact） | 单测：字段完整 |
| T2b.6 | `memory_write` + `MEMORY.md` 注入 | 单测 |

### P2c 工作流与失控（5 人日）

| ID | 任务 | 验收 |
|---|---|---|
| T2c.1 | `delegate` 工具（v2 T2.2） | 单测 |
| T2c.2 | 角色能力矩阵进 `config.yaml`（§5） | 单测：角色用对应模型/工具 |
| T2c.3 | 无进展检测 + 依赖环检测 | 单测：3 轮无产物 → stalled |
| T2c.4 | 冲突检测（黑板同主题两来源） | 单测 |
| T2c.5 | 升级路径（子→PM→用户） | 单测：超时只升两级 |
| T2c.6 | 三套工作流模板（问答/调研/软件） | 端到端剧本 |

**P2 从 6 人日扩到 14 人日**（总计划 34 → 42）。

---

## 11. 我主动加的 12 个关注点（你可能还没想到）

1. **消息预算**：每条 2000 字符上限，长内容强制进 artifact——否则团队会互相灌水，上下文一轮就爆。
2. **传话失真防护**：转发必须带 refs，摘要不替代原文。
3. **静默失败防护**：每个 handoff 有 deadline，超时自动升级。
4. **角色越权防护**：工具白名单 + ownership 双闸。
5. **重复劳动防护**：黑板按主题 hash 去重。
6. **上下文投毒防护**：未验证结论不能进 `verified` 区。
7. **模型同源偏差**：reviewer/verifier 必须换模型。
8. **人类注意力保护**：只有 `decision` 和 `needs_user` 会打扰你。
9. **成本可见**：每个角色/每个任务的 token 与费用实时可见，超预算中止。
10. **可回放**：所有消息入库，可按 `correlation_id` 重放一次任务的全过程（排障用）。
11. **会话可导出**：`sessions/<id>.jsonl`，用户能自己 grep。
12. **跨项目记忆隔离**：`MEMORY.md` 全局，但项目 facts 不跨项目（防止 A 项目的结论污染 B 项目）。

---

## 12. 验收标准（不达标就不算做完）

1. 三个剧本都能端到端跑通，且**每一步都有真实产物/证据**（不是"模型说做完了"）。
2. 子代理上下文里**看不到父会话全文**（可用日志断言）。
3. 主 agent 长会话（40 轮）不爆上下文，且能复述 10 轮前的决策。
4. 任一 handoff 超时，5 分钟内出现升级消息。
5. 未带引用的结论被 verifier 打回（`UNSOURCED_CLAIM`）。
6. 两个子代理给冲突事实时，黑板出现 `conflict` 并升级。
7. `koven tools test` / `koven chat` 能复现上述任意一条。
