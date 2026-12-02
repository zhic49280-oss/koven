# OD 视图施工规格（od-02 ~ od-07）

> 与 `docs/design/03_desktop_ui_ux_design.md` §5.1 的 OD-02~OD-06 对应，OD-07 为用户新增。每张图单独一次 `start_run`，文件落在 OpenDesign 项目根，命名 `od-0X.html`。

> **⚠️ v2 交互增量（2026-12-02 用户拍板，优先于下文任何冲突描述）** —— 详见 `docs/design/06_interaction_and_comms.md`：
> 1. **Work Strip（工作带）**：右栏面板头下方常驻一行，只列**正在工作/阻塞**的角色（16px 精灵 + 角色 + 动作动词 + 目标 + 计时），空闲角色不出现；点击跳 Members / 右键开 ToolLogs 过滤。→ 影响 **od-01 / od-02 / od-03**
> 2. **Board 第三视图 Threads（交接线）**：`Cards | Feed | Threads`，按卡片聚合成 `architect ─handoff→ @backend ─question→ architect ─answer→ …` 的箭头链，标签显示 kind，未回答的 question 行首琥珀点。→ 影响 **od-01（Board 页可见 Threads 页签）/ od-02**
> 3. **中栏只留四类内容**：用户消息 / Architect 结论 / Wave 结算卡 / 阻塞卡。工具调用聚合成**一行灰字统计** `⚙ 14 次调用 · 读6 写3 跑2 · 3 个文件 · 2m18s`，点击跳右栏 ToolLogs，**不在中栏展开**。→ 影响 **od-01 / od-02**
> 4. 版本号必须用 Dev Swarm 自己的（`v0.1.0-dev`），**禁止出现 `v0.23.5` 等 Hermes 版本号**。→ 影响 **od-06**
>
> **机检契约（必须照此写 data 属性，否则 `check_od_views.py` 直接 FAIL）**：
> - Work Strip 容器：`<div data-ds="work-strip">`，内部每个角色 chip 带 `data-work-role="<roleId>"`，至少 2 个，且**不得**包含空闲角色；
> - 中栏工具统计行：`<div data-ds="tool-summary">`，且中栏内不允许出现多于 1 个 `data-ds="tool-row"`（工具明细必须收进右栏 ToolLogs）；
> - Threads 视图：`<section data-ds="threads">`，每张卡一个 `data-thread-card="<cardId>"`，卡内至少 3 个 `data-thread-hop` 且每个带 `data-kind="handoff|question|answer|review_request|review_result|block|unblock|decision|broadcast"`。
> 共用资产：`tokens.css` / `sprites.js` / `ui.js`（引入顺序即此）。视图内只写布局与视图特有样式，颜色一律 `var(--ds-*)`、`var(--role-*)`。
> 通用硬约束：无 Hermes 品牌、无「N 个子代理」、无「批准开干」、无「记痛点」、右栏仅 `Overview|Board|Members` 三页签、右栏 `min-width: 22rem`、中文业务文案不写 lorem、`1440×900` 桌面窗口、浅色主题（OD-03 的 ToolLogs 抽屉用深色代码面板）。

---

## od-02 主工作台 · 防幻觉与检查点恢复态

**画面**：在 od-01 的三栏骨架上叠加四层"上下文治理"元素，中栏不锁死、可继续对话。

**必含**
1. 中栏顶部 `StaleContextBanner`（琥珀）：`检测到工作区变更（feat/api 新增 2 个提交 / 3 个已读锚点文件已过期）：src/api/auth.ts、src/api/session.ts、docs/contract.md`，右侧三个动作 `重读锚点校准` / `对比变更 Diff` / `Fork 新会话继续`。
2. `MemoryInspectorDrawer`（中栏右侧滑出，`z-30`）：6 个分区 —— `Pinned Facts`(4)、`Decisions`(3，含 1 条 `superseded` 划线态)、`Open Questions`(2)、`Context Anchors`(6，标 `fresh`/`stale`/`missing` 与 `workspace_key`)、`Evidence Ledger`(4 条 `ev-xxxx`，带 `exit_code=0`)、`External Refs`(1 条 `<external_session_reference>`)；每条右侧有 `废止` / `置顶` / `重验` 三个小按钮。
3. 中栏历史 Turn 的消息操作栏出现 `从此检查点 Fork`；Wave 结算卡底部也有 `从此 Wave 检查点 Fork`。
4. `CreateSessionModal`（居中浮层）：`工作模式` Collab/Audit/Goal 分段、`隔离策略` 独立 Worktree（推荐）/ 绑定当前分支 / 从基础分支创建、`起点` 全新干净会话 / 从已有会话 Fork，底部 `创建会话`。
5. 右栏保持 Live 态：2 active · 3/7 complete。

**机检关键词**：`Pinned Facts`、`Context Anchors`、`Evidence`、`Fork`、`Stale`

---

## od-03 右栏 · 双抽屉与 Merge Queue 冲突处理

**画面**：只画右栏（宽 372px）+ 其左侧一小条中栏对话作为背景衬底，突出抽屉层级。

**必含**
1. `CardDetailDrawer`（`z-30`，覆盖右栏）：头部 `← 返回` + 角色精灵 + `C-03 · @backend 会话存储并发写` + `Tool Logs` 按钮 + 删除 + 关闭；两个页签 `评论与回执`(默认) | `运行详情`。
   - 评论页签：任务目标段 + 3 条时间线（成员评论带附图缩略图 / Worker 回执 / Verifier 打回原因 `缺少 DoD 命令实测记录`）+ 底部贴图评论编辑器（`Ctrl+V 贴图` 提示 + 发送）。
2. `ToolLogsDrawer`（`z-40`，覆盖在 CardDetailDrawer 之上，深色代码面板）：头部 `Tool Logs · 42` + 筛选 `全部|仅异常|按角色`；列表行形如 `read_file @researcher src/api/session.ts · 61ms`、`edit_file @backend connect.ts · 142ms`、`run_command @verifier pnpm test · 1.8s · exit 0`、`write_file @backend BLOCKED stale anchor`（红色行），点击行展开格式化 JSON 参数（`{ "path": "...", "target": "...", "workspace_key": "s9f8e" }`），绝不出现 `[object Object]`。
3. 底部 `MergeQueueStrip`：`conflict · swarm/s9f8e → main`、冲突文件 `src/api/auth.ts`、按钮 `查看冲突详情` / `重试合并` / `通知 Architect 解决`（后者带说明：投递冲突文件清单并在会话 Worktree 内派发修复卡）。

**机检关键词**：`Tool Logs`、`ownership`、`conflict`

---

## od-04 配置中心 · 模型供应商与 7 角色档案

**画面**：全工作区覆盖视图（左 216px 导航 + 右侧内容），顶栏保留 `← 返回工作台`。

**必含**
1. 导航 5 项：`模型与供应商`(当前) / `7 角色档案` / `搜索与权限` / `Skills 与 MCP` / `工作台设置`。
2. Providers 区：3 张卡片 —— `DeepSeek 中转`（OpenAI 兼容，已验证 342ms）、`Anthropic 官方`（未测试）、`Gemini`（429 配额告警）；每张带 `DPAPI Encrypted` 徽章、模型数、`测试连接` 按钮。
3. 连接测试诊断卡：`连接成功 (342ms) · 12 个模型可用`，或失败态 `401 Invalid Key`（两种都画，并排两个状态卡更直观）。
4. 7 角色档案卡（`architect` 排 #1，标 `#1 总控`）：每张 32px 精灵 + 中文名/@role + 模型下拉（`继承全局` / `deepseek-v4.1` / `claude-sonnet`）+ 推理强度 `Low|Med|High` 分段 + 并发/超时/预算护栏 + 只读徽章（architect/researcher/security 显示 `只读锁死`）。
5. 顶部 `从本机 Hermes / Claude / Cursor 只读导入` 次级按钮（带"绝不修改源文件"说明）。

**机检关键词**：`Provider`、`测试连接`、`Reasoning`

---

## od-05 配置中心 · 搜索源、权限矩阵、Skills 与 MCP 精选目录

**必含**
1. 搜索源：5 张可排序卡片 `Tavily`(1, 有 Key) / `Brave`(2) / `Exa`(3) / `Firecrawl`(4) / `内置 DuckDuckGo 兜底`(5, 免 Key)，每张有开关、优先级拖拽把手、`测试搜索`（显示 `12 条 · 480ms`）。
2. **7 角色最小权限二维矩阵**：列 = 文件读 / 文件写 / 终端 / 浏览器 / 联网搜索 / MCP；`architect`、`researcher`、`security` 的写列必须是 🔒 锁定态（不可勾选 + tooltip 说明），`verifier` 联网默认关（⚙️）。
3. Skills 区：内置技能卡（`security/security-audit.md`、`backend/tdd.md`）+ 阶段路由 `develop|rejection|prototype|ui_or_fullstack` 勾选 + **字符预算进度条**（如 `38.2k / 48k`，>90% 变琥珀）。
4. MCP 精选一键安装目录：卡片 `Playwright`(需 npx) / `windows-uia-mcp`(随包内置) / `Context7`(HTTP-SSE) / `GitHub`(需 npx)，各带 `一键安装` 与运行时探测状态（`已就绪` / `缺少 npx · 安装引导`）。
5. 电脑操控安全边界提示：`默认关闭，仅可授权 frontend / verifier，窗口作用域白名单`。

**机检关键词**：`权限矩阵`、`Skills`、`MCP`

---

## od-06 首次启动 · 空工作区引导

**画面**：无项目、无 Provider 的全新安装态，极简 2 步引导，**不得出现报错屏或空白页**。

**必含**
1. 居中卡：品牌标 + `Dev Swarm Desktop` + 一句定位（`本地 AI 开发团队工作台 · 全部数据留在本机`）。
2. 步骤 1：`添加本地项目文件夹` + 说明（自动识别 Git / 普通目录，写任务默认独立 Worktree 隔离）+ `选择文件夹` 主按钮。
3. 步骤 2（禁用态 + 提示先完成步骤 1）：`配置或导入首个模型 Provider` + 三个次按钮 `手动添加` / `从本机 Hermes 导入` / `从 Claude 导入`。
4. 右下角小字：`数据目录 E:\dev-swarm-data · 可更改`、引擎版本与连通灯。
5. 三步之后的小提示条：`添加项目后，左侧会出现「+ 新建 Swarm 对话」`。

**机检关键词**：`添加本地项目`、`Provider`

---

## od-07 无感自进化 · 软件更新式团队进化提案

**画面**：主工作台之上浮出"软件更新"式弹窗（非强制模态，背景工作台可见且可继续操作）。

**必含**
1. 左栏底部配置入口右上角小红点 + 胶囊 `团队更新 (2)`。
2. 弹窗头部：`团队规范更新 · v1.4.2` + 生成时间 + `基于最近 7 天 3 次同类摩擦`。
3. 触发根因摘要卡（3 条，引用真实记录而非噪音）：`Verifier 因「缺少 DoD 命令」打回 2 次（C-03 / C-05）`、`backend 连续 422 后 steer 纠偏 1 次`、`write_file 因 stale 锚点被拦截 3 次`。
4. **Unified Diff 预览**：红绿行内 diff，目标 `role_skills/backend/tdd.md`，示例增行 `+ 修改文件后必须先跑 pnpm test 再交卷，evidence_ids 需绑定本次执行`，删行 `- （旧）提交前请确保测试通过`；左上角显示 `base_sha256: 9f2c…a41`。
5. 底部按钮 `应用更新`（主）/ `忽略此条`（次）/ 右下 `更新历史` 链接（可展开 2 条历史版本，各带 `回滚`）。
6. 红线声明一行小字：`仅可修改 Skills / 角色提示词 / DoD 与 AGENTS.md，绝不改内核代码`。

**机检关键词**：`Diff`、`回滚`
