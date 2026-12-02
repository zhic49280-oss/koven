# 对照审计：DeepSeek Harness（dsh）↔ Dev Swarm Desktop

> **性质**：施工期工作文档（非冻结设计稿）。冻结稿 `00`–`07` 只读，任何**实质改动**一律登记到 `AMENDMENTS.md`，本文只负责"事实对照 + 决定"。
>
> **参照实现**：`https://github.com/deepseek-ai/deepseek-harness`（MIT，TypeScript，2026-08 起，developer preview）。本文事实取自该仓库 `docs/architecture.md`、`docs/subsystems/{core,session,tools,token-meter,compaction}.md`、`packages/compaction/compaction-basic/README.md`、`SAFETY.md`，以及 Discussions #7650 / #3201（压缩故障报告）。
>
> **我方事实**：`docs/design/AUDIT_INVENTORY.md`（只读盘点，带 `rg`/`wc`/`pytest` 证据；总控已抽查 4 项一致：`token_meter|memory_compactor|count_tokens` 零命中、`.publish(` 仅 `api/merges.py:163`、`UPDATE chat_turns|board_messages` 零命中、`pytest --collect-only` = **194**）。
>
> **审计日期**：2026-12-02（Phase 2 收口、Phase 3 开工前）。

---

## 一、八面事实对照

| # | 能力面 | dsh 的做法（机制） | 我们的现状（证据） | 差距性质 | 决定 |
|---|---|---|---|---|---|
| 1 | **会话日志与投影** | append-only `SessionEvent` 日志；模型历史由 `deriveMessages()` **推导**，从不另存；`request/header` 快照让每次请求可重建；Fork = `inheritedEventCount` + `session/end-seed{inherited:true}` 前缀继承 | `chat_turns`/`board_messages` 只追加（`UPDATE` 零命中 ✅），但**无投影层**：`surfaceOp/projection` 零命中，无"消息组装"函数；锚点是 `UPDATE` 就地改状态 | 结构性：**可回放性缺失** | **部分采纳**（A-011 先补锚点事件流；prompt 组装随 P3-03 落地） |
| 2 | **上下文计量与压缩** | ①`ctx.tokenMeter`：usage 锚点 + 增量重定价 + 每节点单价；②剪枝优先（确定性 head/middle/tail，无模型调用）；③阈值 `floor(min(0.8W, W−O−65k))`；④摘要 = 一次带 8 段模板的模型调用，**逐字节重放前缀以命中 KV cache**；⑤`compaction/start→summary→end` 写前日志事务，崩溃留孤儿锁；⑥溢出恢复 + 换模型预检 | **零**：`token_meter|count_tokens|tiktoken` 零命中、`memory_compactor.py` 不存在；P3-03 的"80%"与 P3-08 的"折叠"目前**没有测量依据**；`guards.estimate_tokens_cost_usd` 只做粗估 | 缺失（计划有意图、无基建） | **分解采纳**（A-008 计量、A-009 事务与顺序、A-012 摘要形态） |
| 3 | **工具协议** | `tools/pre-execute`(allow/deny/ask) → `execute` → `post-execute` → `tool/result`；canonical output schema 强校验；`isConcurrencySafe` 控制并行；`presentCall/presentResult` 必须**纯函数**（回放也调用）；`timeoutMs` 由策略包包装 | 只有枚举与映射（`ATOMIC_TOOL_NAMES`/`ACTIVITY_KIND_BY_TOOL`）；`tool_result|TOOL_CALL_MALFORMED` 零命中；`runtime/tool_sandbox.py` 不存在 | 未开工（P3-06/P3-07 才做） | **对齐契约**（A-010 的 canonical/纯展示约束并入 P3-06/P3-07 验收） |
| 4 | **权限与审批** | `SAFETY.md` 明确"未审计、不能作为唯一安全控制"；审批策略属 `dsh-base`；沙箱 seam 在 spawn 前包装 argv；`tools/pre-execute` 可 `ask` | 有路径逃逸防护（`AppPaths.resolve_inside`）、破坏性命令模式（6 条）、角色 toolset 白名单、锁；**无审批流**（`approval|confirm_command` 仅命中技能 Markdown） | 部分（静态防护有、运行时审批无） | **按计划走**（P3-07 四道防线），补"SAFETY 式边界声明"到 README |
| 5 | **错误分类与重试** | provider 错误归一化（`CONTEXT_WINDOW_EXCEEDED` 等），策略只认类型；失败尝试落 `assistant/attempt`（**不污染模型历史**）；重试保留 assembly 与 ToolStep | 模块内错误码字符串（`MERGE_*/LOCK_*/WORKTREE_*`，带 `code/message/hint`）但**无统一枚举**、无 LLM 错误分类；重试只有人工 `merges.retry` | 缺失（LLM 侧） | **采纳**（A-010：`LLMErrorCode` + 失败尝试记录） |
| 6 | **成本** | `tokenMeter` 统一计价；usage 随 `assistant/message` 落库；无独立 usage 表 | `cost_ledger` 表在，但 `add_cost_entry` **零调用方**；`cache_read/cached_tokens` 零命中；无查询端点 | 空壳 | **采纳**（A-010：`llm_requests` 落库 → `add_cost_entry` 有来源） |
| 7 | **并发与隔离** | 单会话为主；子代理 provider、Agent Teams（实验）；**无 Worktree/Merge Queue** | Worktree（<90 字符 + junction）、三类锁、两级串行 Merge Queue（staging rebase + 强制重跑 DoD）、增量快照、Fork 重锚；**38 个相关用例**（worktree 7 / sessions_locks 11 / merge_queue 6 / session_fork 6 / storage 8） | **我们领先** | **保持并作为差异点**（不引入其单会话假设） |
| 8 | **可观测性与评测** | 每个决策落日志可 replay；无"语料化调参依据"（自认） | `EventBus` + WS `since_seq` 补推/超窗 `sync.snapshot_required`；但**生产只有 1 处 `publish`**（`api/merges.py:163`），无 replay CLI、无稳定性评测集 | 部分（管道有、事件稀疏） | **补两件**（A-009 压缩事件、审计后新增 P5 稳定性评测） |

---

## 二、我们**刻意不照抄**的三件事

1. **不做"单会话中心"**：dsh 的会话模型假设"一个 agent 一条时间线"。我们的核心价值是**同项目多会话 + 隔离 + 合并**，因此 `Project → SwarmSession → Run → Wave → Card` 的分层必须保留，不能为对齐 dsh 而扁平化。
2. **压缩不隐瞒**：dsh 的摘要指令明令"Do NOT mention that the context was compacted"。我们反过来——**必须告诉模型"这里折过、哪些锚点 stale、请重读"**。幻觉来自"以为自己记得"，隐瞒会放大它。
3. **真相层不交给模型**：dsh 的摘要本身不可验证（同输入两次输出不同）。我们的 `context_anchors` + `evidence_records` 是**可校验的物理事实**（sha256/行号/重跑输出），压缩只能折叠"叙事"，不能折叠"证据"。

---

## 三、决定清单（已登记 AMENDMENTS）

| 编号 | 决定 | 落点 |
|---|---|---|
| **A-008** | 新增独立 `token_meter` 服务；P3-03 的"80% 窗口"改由它计算；CJK 感知；记录测量所依据的 `session_seq` | `backend/dev_swarm/core/token_meter.py`、P3-03 |
| **A-009** | 压缩改为**写前日志事务**（`compaction_runs`，迁移 v5）+ 顺序固定 **剪枝 → 折叠 → 摘要**（能剪枝到阈值内就不摘要） | 迁移 v5、P3-03、P3-08 |
| **A-010** | 新增 `LLMErrorCode` 归一化枚举 + `llm_requests` 落库（provider/model/tokens/cache/延迟/错误码），失败尝试单独记录不污染历史；`cost_ledger` 由此获得写入方 | P3-02、P3-04 |
| **A-011** | 锚点表保持"当前状态投影"，另加 **append-only `anchor_events`**（谁、何时、从什么状态变为什么），可回放锚点失效时点 | 迁移 v5、P3-08 |
| **A-012** | 压缩形态 = **确定性折叠底座（零 LLM）+ 可选 LLM handoff**（只喂折叠后的索引，不喂原始历史）；handoff 产物必须能对锚点核对 | P3-08 |

---

## 四、审计未覆盖（明确留白）

- **UI/交互层**（`03`、OD-01…07）：本轮只审后端能力面，前端交互不在此列。
- **打包与运行时**（P5-03/04/05）：dsh 的 Electron 打包方式未对标（其桌面端另有实现），留到 P5 前再评估。
- **插件/扩展模型**：dsh 是"everything is a plugin"（Cordis），我们是分层 + 服务接口。是否引入插件注册表属产品方向问题，**不在本轮决定**。
