# Dev Swarm Desktop — 独立桌面端 UI/UX 与前端工程架构设计

> **文档角色**：桌面端 UI 与交互架构设计（03 号文档）  
> **依据基线**：  
> - 产品交接：[HANDOFF_STANDALONE_DESKTOP.md](file:///C:/Users/35337/.gemini/antigravity/brain/c26a43e4-b4f2-4428-9b12-bb17b212789f/HANDOFF_STANDALONE_DESKTOP.md)  
> - 前序规范：[HANDOFF.md](file:///C:/Users/35337/.gemini/antigravity/brain/cea5e627-88f0-415d-b7ef-fa5a95fa8d97/HANDOFF.md)  
> - OpenDesign 原型资产：[index.html](file:///C:/Users/35337/AppData/Roaming/Open%20Design/namespaces/release-stable-win/data/projects/hermes-dev-swarm-panel/index.html)、[styles.css](file:///C:/Users/35337/AppData/Roaming/Open%20Design/namespaces/release-stable-win/data/projects/hermes-dev-swarm-panel/styles.css)、[sprites.js](file:///C:/Users/35337/AppData/Roaming/Open%20Design/namespaces/release-stable-win/data/projects/hermes-dev-swarm-panel/sprites.js)  
> - 现网插件实现与后端契约：[desktop/plugin.js](file:///E:/vscode/hermes-dev-swarm/desktop/plugin.js)、[roles/registry.py](file:///E:/vscode/hermes-dev-swarm/roles/registry.py)、[core/db.py](file:///E:/vscode/hermes-dev-swarm/core/db.py)、[dashboard/plugin_api.py](file:///E:/vscode/hermes-dev-swarm/dashboard/plugin_api.py)  

---

## 一、核心设计原则与交互红线

独立为 **Dev Swarm Desktop** 后，应用不再寄宿于通用聊天平台的 `PANES_AREA` 窄栏中，而是成为面向「AI 开发团队」的专属三栏本地工作台。同时，必须无损继承前序实测已验证的所有正向交互成果：

1. **三栏合一的专属团队体验**：左栏管理「本地项目 + 同项目下多 Swarm 对话」，中栏是纯粹的「你 ↔ 总控 Architect」对话与上下文健康台，右栏是实时响应的团队协作面板。
2. **彻底清除宿主干扰**：
   - **绝不出现**宿主原生 `N 个子代理` 折叠横幅；所有子智能体的派单、状态、尾日志与实时干预统一收口到右栏团队协作面板。
   - **绝不引入** `Swarm 方案确认` / `批准开干` 等阻塞性人工审批卡点；用户发需求即进入总控编排（`collab` / `audit` / `goal` 模式按需切换）。
   - **绝不恢复** `Graph` 节点图谱页签；右栏严格保留 **`Overview` | `Board` | `Members`** 3 个页签。
3. **严格的领域层级与防串台**：
   - 前端状态严格对齐后端层级模型：`Project (1) -> SwarmSession (N) -> Run (N) -> Wave (N) -> Card (N)`。
   - 切换项目或切换同一项目下的不同 `SwarmSession` 时，中栏对话流、上下文健康度条、右栏当前 Run/Card/Member 选择与抽屉状态**原子级同步切换并重置局部抽屉**，杜绝跨项目或跨会话状态残留。
4. **诚实的活体状态层级（Honest Live Hierarchy）**：
   - 继承 `deriveRunLiveSummary` 语义：仅当 `is_live === true` 或 `active_workers > 0`（含 Architect 正在生成拆解）时点亮绿色呼吸 `Live` 徽章；`0/0` 空壳阶段显示冷静的 `Planning` / `Idle` 态，绝不虚假亮绿灯。

---

## 二、整体信息架构与三栏工作台布局

### 2.1 全局窗口骨架（Desktop Frame）

```text
+---------------------------------------------------------------------------------------------------+
| [App Icon] Dev Swarm Desktop   [当前项目: hermes-dev-swarm (feat/ui)]   [Engine: Connected] [- □ ×]|
+-----------------------+-----------------------------------------------+---------------------------+
| 左栏：工作区导航      | 中栏：总控 Architect 对话流                   | 右栏：团队协作面板        |
| (240px–300px 可拖拽)  | (Flex 1, min-width: 420px)                    | (352px–480px, min:22rem)  |
|                       |                                               |                           |
| [项目切换/添加目录]   | [顶部上下文健康与分支条 ContextHealthBar]     | [Run 标题 + Live 状态胶囊]|
| - Project A (Git)     | [防幻觉陈旧提示条 StaleContextBanner (条件)]  | [Run 切换 | 暂停 | Logs]  |
| - Project B (Non-Git) | --------------------------------------------- | [Overview|Board|Members]  |
|                       |                                               |                           |
| [当前项目 Swarm 对话] |  用户消息 / 贴图                              |  Overview:                |
|  [+ 新建 Swarm 对话]  |  Architect 回复 + Wave 结算卡 / Card 锚点     |   - 进度条 + 4 KPI        |
|  - 对话 1 [Live][wt]  |  跨会话显式只读引用胶囊 (按需)                |   - 8 精灵阵列 (All + 7)  |
|  - 对话 2 [Done][main]|                                               |   - Active Workers / Feed |
|  - 对话 3 [Blocked]   |                                               |   - Merge Queue 轻量条    |
|  > 已归档 (N)         |                                               |                           |
|                       | --------------------------------------------- |  Board / Members          |
| --------------------- | [模式: Collab|Audit|Goal] [@引用] [贴图]    |  + 内嵌抽屉:              |
| [底部配置中心入口]    | [多模态输入框 + 发送/停止按钮]                |   - CardDetailDrawer(z-30)|
|  模型与7角色 | 搜索   |                                               |   - ToolLogsDrawer(z-40)  |
|  Skills/MCP  | 主题   |                                               |                           |
+-----------------------+-----------------------------------------------+---------------------------+
```

- **响应式与窗口约束**：
  - 最小支持窗口宽度 `1080px`（`240px + 420px + 352px` 含分隔条），左右两栏支持拖拽调整宽度与一键折叠左栏（快捷键 `Ctrl+B`），右栏严格保证 `min-width: 22rem`（`352px`），与现有 OpenDesign 原型 `22rem` / `26rem` 窄栏契约 100% 兼容。
  - 顶部自定义标题栏（Frameless / TitleBarOverlay，约 `36px` 高）预留系统窗口控制区（Windows 右上角 `- □ ×`），右栏容器内所有抽屉（`z-30` / `z-40`）严格限定在右栏 `relative overflow-hidden` 容器内，**绝对不遮挡顶部标题栏与窗口控制按钮**。

---

### 2.2 左栏：工作区导航（Left Sidebar）

左栏承担「项目边界切换 + 同项目多 Swarm 对话调度 + 配置入口」三大职责，自上而下分为三段：

#### 1. 项目列表区（Projects Section）
- **顶部操作**：`+ 添加本地项目` 按钮（调用原生目录选择器），展示已加入的工作区项目列表（支持收藏/置顶、搜索过滤、右键菜单：`在文件管理器中打开` / `打开终端` / `从列表移除（保留本地代码）`）。
- **项目卡片信息密度（单行/双行紧凑布局）**：
  - 项目名称（文件夹名）+ 路径 tooltip。
  - **Git 状态徽章**：
    - Git 仓库：显示主分支名（如 `main`）+ 工作区脏状态小圆点（clean 绿点 / dirty 琥珀点）+ 活跃 worktree 数量角标。
    - 非 Git 普通目录：显示灰色 `Plain Dir` 徽章（提示仅支持只读调研/文档或无分支隔离运行，写任务前建议初始化 Git）。
  - 实时活跃指示：若该项目下有任意 `SwarmSession` 处于 `Live` 或 `Blocked`，项目左侧显示对应色点。

#### 2. 当前项目下的多 Swarm 对话列表（Swarm Sessions Section）
针对同一项目需要并行或分阶段推进多个独立任务的场景，采用「会话列表 + 一键新建 + 归档折叠」结构：
- **顶部工具条**：标题 `Swarm 对话` + 计数徽章 + **`+ 新建对话` 主按钮**（点击弹出轻量新建Popover或直接进入空白待命会话，支持选项：
  - `工作模式`：`Collab`（默认协作）/ `Audit`（只读审计）/ `Goal`（自主多波次）
  - `分支与隔离策略`：自动创建独立 `git worktree`（推荐，写任务默认）/ 绑定当前分支（仅只读调研）/ 从指定基础分支创建
  - `起点`：全新干净会话 / 从已有会话的 Pinned Facts Fork）。
- **筛选微条**：`全部` / `进行中` / `阻塞` 快捷过滤，支持关键字过滤。
- **单个 Swarm 对话列表项（`SessionListItem`）包含元素**：
  - **会话标题**（默认取首条需求摘要，支持双击重命名）。
  - **状态徽章（Status Badge）**：复用统一状态语义——`Live`（绿脉冲点）、`Planning`（蓝灰点）、`Blocked`（琥珀警示）、`Paused`（琥珀暂停）、`Done`（青绿勾）、`Idle`（灰点）。
  - **分支/隔离标签（Branch Chip）**：等宽字体显示该会话绑定的分支或 worktree 标识（如 `wt: feat/auth`、`ro: main`、`dir`），一眼区分同一项目下不同对话的工作区隔离状态。
  - **活跃度与副行信息**：当前最新 Run 进度（如 `3/7 cards`）+ 相对时间（`2m ago`）；若存在未读阻塞或 Verifier 打回，显示红色/琥珀未读提示点。
  - **项操作菜单（Hover / 右键）**：`重命名`、`Fork 为新干净会话`、`归档 / 取消归档`、`删除会话`（触发二次确认 `ConfirmDialog`，同步清理关联 worktree 可选项）。
- **归档抽屉（Archived Accordion）**：底部默认折叠 `已归档对话 (N)`，点击展开只读回溯或一键恢复，保持活跃列表清爽。

#### 3. 底部配置与状态入口（Sidebar Footer）
收口在左栏最底部（固定 `flex-none`），避免占用中/右栏空间：
- **2×2 快捷配置入口矩阵**（或紧凑图标列表，带当前异常状态小标如“未配置搜索源”）：
  - `模型与供应商`（Providers）
  - `7 角色档案`（Role Profiles）
  - `搜索与权限`（Web Search & Matrix）
  - `Skills 与 MCP`（Swarm-Only Plugins）
- **底部系统条**：`打开配置中心` 按钮 + `Light / Dark` 主题一键切换按钮 + 本地引擎版本号与连接健康指示灯。

---

### 2.3 中栏：总控 Architect 对话流（Center Architect Workspace）

中栏是用户与团队总控（`architect`）交互的主战场，设计重点是 **上下文透明度（Anti-Hallucination Observability）** 与 **多模态低摩擦输入**。

#### 1. 顶部上下文健康与接地状态栏（Context Health & Grounding Header）
固定在对话流顶部（`flex-none`，高约 `44px`，紧凑单行+按需展开详情 Popover）：
- **会话与分支锚点**：
  - 当前会话标题 + 绑定模式胶囊（`Collab` / `Audit` / `Goal` 可点击切换）。
  - **绑定分支与 Commit 锚点胶囊**：如 `⎇ swarm/s9f8e @ 8f3a1c2`（标注 `Worktree 隔离: %LOCALAPPDATA%\DevSwarmDesktop\wt\<proj_8hex>\<sess_8hex>` 或 `Read-Only`，卡片子 Worktree 遵循 `swarm/<sess_short>/<card_id>`），鼠标悬停/点击展开摘要或打开下方记忆透视抽屉。
- **上下文健康度仪表（Context Health Pill）**：
  - 展示形式：`健康度 86% · 18.4k / 128k · Compacted ×1`（绿 `<65%` / 琥珀 `65%-85%` / 红 `>85%` 或锚点过期）。
  - 点击直接打开 **`MemoryInspectorDrawer`（上下文与记忆透视抽屉，中栏右侧滑出或容器内 `z-30` 覆盖）**：
    - 分区查看当前会话的 6 类真实数据：`Pinned Facts`、`Decisions`、`Open Questions`、`Context Anchors`（含 `fresh` / `stale` / `missing` 状态与 `workspace_key`）、`Evidence Ledger`（不可篡改工具实测台账）以及 `External Refs`（`session_references`）。
    - **人工纠偏能力**（调用 `GET/POST/PATCH /api/v1/sessions/{id}/memory` 与 `POST /api/v1/sessions/{id}/reground`）：支持对单条记忆执行 **「废止（Supersede）」**（标记 `superseded` 并阻断旧结论回魂）、**「编辑置顶（Pin）」**、或 **「标记重验（Re-verify）」**，彻底切断错误记忆的滚雪球效应。
- **操作按钮组**：
  - **`记忆透视` 按钮**（或点击健康度胶囊触发 `MemoryInspectorDrawer`）。
  - **`Fork 干净会话` 按钮**：一键调用 `POST /api/v1/sessions/{id}/fork` 派生新 `SwarmSession`，仅继承「项目路径 + 锁定契约 + 已校验的 Pinned Facts / Decisions / Open Questions」，丢弃冗长对话噪音（Fork 时自动重算继承锚点哈希，变动项即时标 `stale`）。
  - **`引用其他会话`（显式只读注入）**：调用 `POST /api/v1/sessions/{id}/references`，允许手动选择同项目下另一会话的**只读结案摘要或事实锚点**注入当前对话（注入后在消息流显示只读引用徽标，绝不自动隐式串台）。

#### 2. 防幻觉陈旧上下文提示条（Stale Context Banner — 条件渲染）
当后端通过文件监听 / Git Hook / 跨会话 Merge Queue 检测到当前会话曾读取锚定的文件或基础分支 `HEAD SHA` 已发生变化时，中栏顶部立即滑出非阻塞警示条：
- **视觉样式**：琥珀警告条（`--ui-status-blocked-bg` + `--ui-status-blocked-border`），不锁死界面但清晰提示风险。
- **展示信息**：「检测到工作区变更（`feat/api` 新增 2 个提交 / `3 个已读锚点文件已过期`）：`core/db.py`, `src/api.ts`…」
- **一键恢复动作**：
  - `重读锚点校准`（触发总控/侦察刷新文件锚点哈希与最新签名）
  - `对比变更 Diff`（轻量弹窗查看变更文件列表）
  - `Fork 新会话继续`（当上下文漂移过大时推荐）

#### 3. 对话流内容区（Architect Transcript Feed）
- **消息气泡体系（对应持久化表 `chat_turns`）**：
  - **用户消息（`chat_turns.role = 'user'`）**：支持文本、粘贴图片缩略图（点击可灯箱放大）、`@file` 文件引用芯片、`[引用会话 #S2 只读摘要]` 标签；Hover/操作菜单提供 **「从此检查点 Fork」** 快捷按钮（调用 `POST /api/v1/sessions/{id}/fork` 携带 `from_turn_id`）。
  - **Architect 总控消息（`chat_turns.role = 'architect'`）**：Markdown 流式渲染（代码块带一键复制与文件路径点击跳转）、内嵌工具摘要折叠条（仅展示 `devswarm_lock_contract` / `devswarm_dispatch_wave` 等总控调度动作，**绝不出现宿主 `N 个子代理` 折叠横幅**），同样在消息操作栏提供 **「从此检查点 Fork」**（`from_turn_id`）入口，支持在任一历史节点一键剥离后续走偏分支。
  - **结构化团队协同事件卡（Inline Swarm Event Cards）**：
    - 当总控完成拆卡（`contract_locked`）、Wave 推进（`wave_dispatched` / `wave_completed`）、发生阻塞（`card_blocked`）或 Verifier 验收打回/通过时，在对话流中插入紧凑的结构化状态卡（带有对应角色的 32×32 SVG 精灵图标），点击卡片上的 `查看任务卡 #C-03` 或 `查看拦截证据` 直接联动打开右栏 `CardDetailDrawer`。
    - **Wave 结算卡内联 Fork**：每个 `wave_completed` 结算卡底部均提供 **`从此 Wave 检查点 Fork`** 按钮（传递 `from_wave`），方便用户从某个稳定里程碑无痛开启新分支探索。
    - **阻塞回复快捷通道**：当卡片因缺少信息阻塞时，事件卡内直接提供「在对话中回复并恢复」或跳转至右栏卡片评论。

#### 4. 多模态贴图与指令输入区（Multimodal Composer）
- **顶部辅助条**：
  - 协作模式选择器：`Collab`（默认，Wave 间协同）/ `Audit`（全局只读侦察审计）/ `Goal`（全自动推进直到 DoD 通过）。
  - 快捷触发器：`+ 贴图`、`@ 引用文件`、`/ 团队指令`（如 `/swarm`、`/audit`、`/fork`、`/compact`）。
- **多模态图片粘贴与拖拽**：
  - 支持 `Ctrl+V` 直接粘贴剪贴板截图、文件拖拽 Dropzone、文件选择按钮（复用 `readImageFiles` 逻辑并升级支持缩略图队列、单图预览与安全校验）。
- **发送与控制**：`Enter` 发送 / `Shift+Enter` 换行；运行中右侧按钮切换为 `停止当前总控输出`（不影响右栏已派发且可独立完成的后台处理，或提供 `暂停整个 Run` 选项）。

---

### 2.4 右栏：团队协作面板（Right Team Panel — 严格继承 OpenDesign 规范）

右栏 1:1 延续 `hermes-dev-swarm-panel`（OpenDesign）与 `desktop/plugin.js` v2.0.0 的视觉结构与交互心智，并适配独立桌面端的多会话与 Merge Queue 能力：

#### 1. 面板头部（Panel Header）
- **顶行**：当前活跃 `Run` 标题（若当前 `SwarmSession` 下有多个历史 `Run`，提供标题下拉切换） + 诚实的 `RunStatusPill`（`Live` / `Planning` / `Paused` / `Blocked` / `Done` / `Idle`）。
- **副行**：等宽字体实时摘要（如 `2 active · 3/7 complete · $0.42` 或 `0/0 · 等待总控拆解`）。
- **快捷操作条**：
  - `Run 选择/批量管理` 按钮（支持多选删除或新建 0/0 Run）
  - `暂停 / 恢复` 按钮（运行/暂停态可见）
  - `Tool Logs` 按钮 + 实时日志计数角标（点击展开 `z-40` `ToolLogsDrawer`）
- **严格 3 页签（3-Tab Bar）**：
  - `Overview` | `Board` (`卡片数`) | `Members` (`活跃成员数`)
  - 下划线指示条（`2px` `--ds-accent`），严禁增加第 4 个页签。

#### 2. 页签一：`Overview`
1. **Run Progress & 4-KPI 矩阵**：
   - 分段进度条（`Done` 青绿 + `Working` 翠绿 + `Blocked` 琥珀）。
   - 4 格 KPI：`执行中` / `阻塞` / `已完成` / `待处理`（`tabular-nums`）。
   - 可展开任务清单（支持多选 Checkbox 批量删除任务卡）。
2. **Swarm Roster（8 枚 32×32 动态 SVG 精灵阵列）**：
   - 首格为 **`全部`（All Constellation Crest 徽章）**，其后为 **7 个预设角色**：`architect`（总控）、`researcher`（侦察）、`frontend`（前端）、`backend`（后端）、`security`（安全）、`docs`（文档）、`verifier`（验收）。
   - 每个精灵严格展示 4 种 CSS `@keyframes` 活体状态：`working`（悬浮呼吸 + 翠绿脉冲环）、`idle`（静息微伏 + 漂浮 `zZ`）、`blocked`（琥珀红告警脉冲 + 轻抖提示）、`done`（青绿底 + 完成角标）。
   - 点击任意角色瓷砖，自动跳转至 `Members` 页签并定位展开该角色。
3. **Active Workers / Honest 0/0 Planning / Live Activity**：
   - 有活跃 Worker 时优先展示 `Active Workers` 卡片（含精灵状态与最新 Tool 动作摘要）；
   - `0/0` 尚无卡片时展示诚实的「待命拆解中 / 总控正在分析目标」空态框；
   - 存在消息时展示最近 4 条 `Live Activity` 协作板动态（点击直接跳对应 `CardDetailDrawer` 或 `Members`）。
4. **Merge Queue 状态轻量条（条件出现）**：
   - 当存在 Git Worktree 分支等待合并或发生合并冲突时，在 `Overview` 底部呈现紧凑的 `Merge Queue` 区块：显示各分支状态（`queued` / `merging` / `merged` / `conflict`），冲突项提供 `查看冲突详情` / `重试合并` / `通知 Architect 解决`。

#### 3. 页签二：`Board`
- **双视图切换**：`Cards (N)` | `Feed (M)` + 搜索框。
- **横向角色精灵过滤器（Role Filter Rail）**：`全部` 徽章 + 7 角色迷你动态精灵（`24×24`）+ 各角色卡片计数徽章，高对比度高亮当前选中角色。
- **状态筛选芯片（仅 Cards 视图）**：`All` / `Working` / `Review` / `Blocked` / `Queued` / `Done`。
- **任务卡列表（`ds-task-card`）**：左侧 `3px` 状态色条 + `CardID · Wave` + 状态点 + 标题 + 摘要 + 角色精灵头像 + 评论计数 `💬 N`。
- **协作板消息流（Feed 视图）**：按 `seq` 展示成员间 `@mention`、契约锁定、交接与验收消息，支持长文折叠、关联 `#CardID` 直达跳转，底部提供 `@all` 广播输入框。

#### 4. 页签三：`Members`
- **成员搜索 + 活跃/待命成员列表 + 可折叠「已完成归档成员」**。
- 每个成员卡片展示：36×36 动态 SVG 精灵 + 中文角色名/英文 `@role` + 实时状态（`Working` / `Blocked` / `Done` / `Waiting`）+ 最近消息 `#seq` + 当前动作线 + 当前绑定模型标签（如 `claude-sonnet` / `继承主模型`）+ 关联任务卡直达链接 + `Logs` 快捷按钮 + **`派话 (Steer)`** 按钮。
- **内联 `Steer` 干预输入框**：支持输入文本 + `Ctrl+V` 贴图/上传截图直接向该成员发送实时调整指令，无需跳离当前面板。

#### 5. 面板内双抽屉（Panel-Scoped Drawers）
- **`CardDetailDrawer`（`absolute inset-0 z-30`）**：
  - 头部：返回箭头 + 角色动态精灵 + 卡片标题 & `#ID · @role` + `Tool Logs` 快捷按钮 + `删除卡片` + 关闭。
  - **2 个抽屉内页签**：
    - **`评论与回执`（默认首选页签）**：展示任务目标 + 卡片关联评论与 Worker 回执时间线（含附图预览）+ 底部支持拖拽/`Ctrl+V` 贴图/上传文件的实时 `steer` 评论编辑器。
    - **`运行详情`（次级页签）**：2×2 KV 网格（状态、角色与波次、**工作分支/Worktree**、尝试/打回次数）+ 文件所有权 `ownership` 标签列表 + **事实锚点校验状态** + 阻塞/最近打回原因警示框 + 执行摘要 + 实时 Tail 输出流。
- **`ToolLogsDrawer`（`absolute inset-0 z-40`）**：
  - 头部：`Tool Logs` + 计数 + 筛选（`全部` / `仅异常` / 按角色筛选）+ `清空` + 关闭。
  - 列表：按时间倒序展示每次工具调用（`devswarm_*`、`read_file`、`write_file`、`terminal`、`web_search`、MCP 工具等），显示状态点、工具名、调用角色、耗时 `ms`、单行格式化摘要（杜绝 `[object Object]`），点击展开格式化 JSON 参数与返回值。

---

## 三、独立配置中心 UI 设计（Settings Center）

配置中心完全独立于外部宿主配置文件，所有配置持久化在 Dev Swarm Desktop 独立本地目录 `%LOCALAPPDATA%\DevSwarmDesktop\`（支持环境变量 `DEV_SWARM_HOME` 重定向），且所有凭据均通过 Windows DPAPI（`secrets.dpapi` + `CRYPTPROTECT_UI_FORBIDDEN`）加密存储，前端仅接收脱敏状态（`has_secret: true` + 掩码提示）。

### 3.1 入口与整体框架
- **打开方式**：点击左栏底部「模型与供应商 / 7 角色档案 / 搜索与权限 / Skills 与 MCP」任意入口，以平滑过渡覆盖主工作台（保留顶栏窗口控件），左上角提供醒目的 **`← 返回工作台`** 按钮与 `Esc` 快捷键，后台运行中的 Swarm 任务不会中断。
- **内部双栏布局**：左侧 `220px` 导航菜单（4 大核心模块 + 1 个通用工作台设置），右侧为宽敞的表单/卡片配置区（支持未保存改动提示或即时校验保存）。

### 3.2 模块一：模型供应商（Providers & Credentials）
解决用户“不依赖外部配置文件、能在桌面端内直接管理多供应商 API 与订阅凭据”的核心诉求：
- **冷启动便利工具条**：顶部提供可选的 `从本机已有环境检测并导入（只读读取）` 按钮（例如探测常见环境变量或本机已有的配置文件，弹窗勾选需要复制进 Swarm 的配置项，**明确声明绝不修改外部源文件**）。
- **供应商列表与类型支持**：
  - 左侧或顶部卡片列表展示已配置的 Provider（状态点：已验证通过 / 未测试 / 配额告警 / 失败）。
  - 支持协议类型：`OpenAI Compatible`（官方 & 各类中转站）、`Anthropic`、`Google Gemini`、`OAuth / 订阅凭据`（支持桌面端浏览器回调授权或 Token 粘贴）。
- **Provider 编辑表单**：
  - 显示名称（如 `DeepSeek 中转`、`OpenAI 官方`）、协议类型、Base URL、API Key（密码掩码 + 显示/隐藏 + 系统级安全存储徽章如 `DPAPI Encrypted`）。
  - **模型清单管理**：支持一键 `拉取远端模型列表` + 手动添加模型 ID（含上下文窗口大小与单价配置，用于准确的成本台账与健康度计算）。
  - **连接测试与诊断面板（Connection Test）**：
    - 点击 `测试连接`，实时发起最小探测请求，返回：`连接成功 (342ms)` + 可用模型验证，或具体错误码/HTTP 响应诊断（如 `401 Invalid Key`、`429 Rate Limit`、`Timeout`）。
  - **备用模型（Fallback）**：支持为任意 Provider 指定限流/故障时的自动回退 Provider + Model。

### 3.3 模块二：7 角色档案（Role Profiles）
为预设的 7 个专业角色提供精细化模型与预算调优：
- **顶部全局默认条**：设置全局默认主模型（`Default Primary Model`）与默认推理强度，未单独覆盖的角色自动跟随此配置。
- **7 角色配置卡片流**（`architect`、`researcher`、`frontend`、`backend`、`security`、`docs`、`verifier`）：
  - 卡片头部：32×32 动态 SVG 精灵头像 + 中文名/英文 ID + 角色定位描述 + 只读/读写属性徽章。
  - 核心配置项：
    1. **模型选择**：下拉框支持 `跟随全局默认` 或指定 `Provider / Model`（例如将 `verifier` 单独指定为高推理模型，将 `researcher` 指定为高性价比长上下文模型）。
    2. **推理强度（Reasoning Effort）**：分段按钮 `Low` / `Medium` / `High`。
    3. **并发与运行护栏**：该角色单波次并发上限（默认遵守全局 `max_concurrent_workers`）、单次调用超时（`timeout_seconds`）、单 Run 预算阈值联动（`max_run_cost_usd`）、最大打回熔断次数（`max_card_rejections`）。
    4. **专属提示词补充（可选）**：查看内置 `boundaries`（只读锁定核心边界），允许追加用户自定义团队规范。

### 3.4 模块三：联网搜索源与角色权限矩阵（Search Sources & Permission Matrix）

#### A. 联网搜索源配置（Web Search Providers）
- 支持添加与排序多个搜索源卡片：`Tavily`、`Brave Search`、`Exa`、`Firecrawl`、`内置 Fetch / DuckDuckGo`（免 Key 兜底）。
- 每个搜索源支持：启用开关、API Key / Endpoint 配置、超时设置、拖拽或上下按钮调整**优先级回退顺序**、`测试搜索` 按钮（输入测试关键词实时验证返回条数与耗时）。

#### B. 角色最小权限矩阵（Role × Capability Matrix）
以高可读性的二维矩阵表格直观展示并管控 7 个角色的工具能力边界：

| 角色 | 文件读 (`read/grep`) | 文件写 (`write/edit`) | 终端执行 (`shell`) | 浏览器验收 (`browser`) | 联网搜索 (`web_search`) | MCP 扩展 | 约束护栏 |
|---|---|---|---|---|---|---|---|
| `architect` 总控 | ✅ (受限次数) | 🔒 强制禁止 | 🔒 强制禁止 | ❌ | ✅ 可配置 | 按需只读 | **Architect Guard 锁定** |
| `researcher` 侦察 | ✅ | 🔒 强制禁止 | ❌ (或只读命令) | ❌ | ✅ 默认开启 | 只读绑定 | **只读锁死** |
| `frontend` 前端 | ✅ (Ownership) | ✅ (Ownership) | ✅ | ✅ | ✅ 可配置 | 按角色绑定 | 仅限认领路径 |
| `backend` 后端 | ✅ (Ownership) | ✅ (Ownership) | ✅ | ❌ | ✅ 可配置 | 按角色绑定 | 仅限认领路径 |
| `security` 安全 | ✅ | 🔒 强制禁止 | ❌ | ❌ | ✅ 可配置 | 只读绑定 | **只读锁死** |
| `docs` 文档 | ✅ | ✅ (仅文档) | ❌ | ❌ | ✅ 默认开启 | 按角色绑定 | 仅限 Markdown/Docs |
| `verifier` 验收 | ✅ | 🔒 禁止静默改码 | ✅ (跑测试) | ✅ | ⚙️ 按需可配（默认关） | 按角色绑定 | 红队独立验收 |

- **交互设计**：🔒 标记项为架构安全红线（不可在普通矩阵中被误勾开启，Hover 显示原因说明，防止越权破坏防线）；`verifier` 联网搜索默认关闭以保证红队本地白纸验收纯粹性，必要时可由用户在矩阵中显式开启；其余可配置项支持复选框即时切换。

### 3.5 模块四：Swarm 专属 Skills 与 MCP Plugins 管理（按角色绑定）
顶部明确提示徽章：**`隔离存储：以下 Skills 与 MCP 仅在 Dev Swarm Desktop 内部生效，绝不写入外部工具配置`**。

#### A. Swarm 专属 Skills 管理
- **来源分类**：`内置预设技能`（如 `role_skills/security/security-audit.md`、`backend/tdd.md` 等，只读查看可复写）与 `自定义导入技能`（支持导入本地 `.md` 文件、文件夹或直接新建编辑）。
- **技能卡片与绑定控制**：
  - 启用/停用总开关。
  - **绑定范围**：`全局团队` 或多选特定角色（`architect` / `researcher` / `frontend` / `backend` / `security` / `docs` / `verifier`）。
  - **阶段路由（Stage Routing）**：选择生效阶段（`develop` / `rejection` / `prototype` / `ui_or_fullstack`）。
  - **上下文预算预估条**：实时显示当前每个角色在对应阶段装配 `Skills + 契约 + AGENTS.md` 后的字符预算占用进度（**按角色可配预算，默认 `48,000` 字符**，可在 Role Profiles 中调高/调低；不再沿用旧版 Hermes 宿主 `26,000` 字符硬限，超预算时发出黄灯提示）。

#### B. MCP Plugins 管理
- **MCP Server 列表与新增表单**：
  - 支持 `Stdio`（Command + Args + Env 环境变量键值；`mcp_servers.json` 中敏感 `env` 字段仅存 `credential_ref`，实际密文统一走 Windows DPAPI `secrets.dpapi` 加密存储，前端脱敏掩码显示）与 `SSE / Streamable HTTP`（URL + Headers，敏感 Header 同样走 DPAPI）。
  - 实时状态与操作：`连接测试 / 刷新工具列表`（列出该 MCP 暴露的 Tool 名称与描述）、`启用/停用`、`查看日志`、`删除`。
- **按角色绑定（Role Binding）**：
  - 每个 MCP Server 详情中提供 **7 角色授权勾选框**（甚至可展开折叠勾选具体允许的工具子集），例如：仅授权 `researcher` 和 `frontend` 使用 `open-design` MCP，仅授权 `backend` 使用 `postgres-readonly` MCP，彻底贯彻最小权限原则。

---

## 四、视觉体系与前端工程规范

### 4.1 继承与升级 `.ds-*` Token 体系（Light & Dark）

直接继承 `hermes-dev-swarm-panel/styles.css` 与 `desktop/plugin.js` 中经过对比度审计（>= 4.5:1）的语义 Token，脱离 Hermes 宿主后，不再依赖 `--ui-*` fallback，而是将 `--ds-*` 提升为独立应用的一等公民 CSS Variables（在 `:root` / `[data-theme="light"]` 与 `[data-theme="dark"]` 下统一定义）：

1. **表面与边框层级（Surface & Border Hierarchy）**：
   - 画布底色 `--ds-bg-canvas`（Light `#f2f5f9` / Dark `#0b0f16`）：用于应用底层外框与左栏背景，形成微弱景深。
   - 面板主面 `--ds-surface-0`（Light `#ffffff` / Dark `#111722`）：中栏对话底面、右栏工作区面板、卡片底面。
   - 区块表面 `--ds-surface-1`（Light `#f7f9fc` / Dark `#161e2c`）：`.ds-section`、配置中心分组面板、左栏项目卡。
   - 交互悬浮/微深层 `--ds-surface-2`（Light `#edf1f7` / Dark `#1d2738`）与 `--ds-surface-3`（Light `#e2e8f0` / Dark `#263347`）。
   - 边框 `--ds-border`（Light `#e2e8f0` / Dark `#253145`）与强边框 `--ds-border-strong`（Light `#c8d3e2` / Dark `#374762`）。
2. **文字与主强调色（Typography & Engineering Teal Accent）**：
   - 文字 `--ds-text` / `--ds-text-secondary` / `--ds-text-muted`。
   - 主题主色 `--ds-accent`（Light `#0f766e` / Dark `#2dd4bf`）、`--ds-accent-hover`、`--ds-accent-soft`、`--ds-accent-fg`。
   - 字体栈：展示标题 `--font-display`（Space Grotesk + Segoe UI Variable）、正文 `--font-sans`（IBM Plex Sans + 微软雅黑/Segoe UI）、等宽数字/代码/Commit `--font-mono`（JetBrains Mono + Cascadia Code）+ 全局 `font-variant-numeric: tabular-nums`。
3. **4 态语义色与扩展徽章色**：
   - `Working`（翠绿 `#059669` / `#34d399`）、`Idle`（石板灰 `#64748b` / `#94a3b8`）、`Blocked`（琥珀 `#d97706` / `#fbbf24` + 危险红 `#dc2626` / `#f87171`）、`Done`（青绿 `#0d9488` / `#2dd4bf`）。
   - 同步保留 `.ds-pane-shell`、`.ds-header`、`.ds-tabs`、`.ds-tab`、`.ds-section`、`.ds-kpi-grid`、`.ds-roster-grid`、`.ds-task-card`、`.ds-member-card`、`.ds-drawer-header`、`.ds-kv-grid` 等命名规范，确保已有原型组件 1:1 平滑迁移。
4. **7 角色动态 SVG 精灵组件规范**：
   - 将 `desktop/plugin.js` 的 `SPRITE_RECTS`（7 角色 + `all` 星座徽章）直接抽离为纯 TypeScript 组件 `<RoleSpriteSvg roleId size />` 与 `<RoleAvatar roleId state size showOverlay />`。
   - 保留 `shapeRendering="crispEdges"` 与 4 套 `@keyframes` 动画（`ds-float-breathe`、`ds-ring-pulse`、`ds-idle-rest` + `ds-zzz-drift`、`ds-alert-pulse` + `ds-blocked-nudge`）及 `@media (prefers-reduced-motion: reduce)` 无障碍降级。

---

### 4.2 React + TypeScript 组件树与目录架构

技术栈推荐 **React 19/18 + TypeScript + Vite + Tailwind CSS v4 (绑定 `--ds-*` 变量) + TanStack Query + Zustand**，脱离原插件单文件 `jsx/jsxs` 限制，采用清晰的分层组件树：

```text
src/
├── main.tsx & App.tsx
├── theme/
│   ├── tokens.css                 # 完整 Light/Dark --ds-* 变量与 @keyframes
│   └── ThemeProvider.tsx          # light | dark | system 监听与持久化
├── types/
│   └── swarm.ts                   # Project, SwarmSession, Run, Wave, Card, ChatTurn, BoardMessage,
│                                  # ContextAnchor, WorkingMemoryItem, EvidenceRecord, SessionReference, Config
├── api/
│   ├── client.ts                  # 本地 FastAPI REST 客户端 (/api/v1/*, 自动注入本地 port + DEV_SWARM_TOKEN)
│   ├── wsClient.ts                # 先调 POST /api/v1/auth/ws-ticket 取票据，再连 WebSocket + last_seq 补齐/snapshot 兜底
│   └── queries.ts                 # TanStack Query hooks (projects, sessions, snapshot, grounding, memory, runs, config)
├── stores/
│   └── workspaceStore.ts          # Zustand UI 局部状态 (activeProjectId, activeSessionId, activeRunId,
│                                  # selectedCardId, memoryInspectorOpen, rightTab, drawerFlags, settingsRoute, paneWidths)
├── components/
│   ├── sprites/
│   │   ├── spriteData.ts          # 7 角色 + All 的 32x32 矢量矩形矩阵与 ROLE_META
│   │   └── RoleAvatar.tsx         # 4 态动效精灵头像组件
│   ├── shared/                    # RunStatusPill, StatusDot, MarkdownRenderer, ImageDropzone, ConfirmDialog
│   ├── shell/
│   │   ├── TitleBar.tsx           # 桌面顶栏 (项目/分支面包屑 + 引擎状态 + 窗口控制区留白)
│   │   └── ThreeColumnLayout.tsx  # 可拖拽分割条的三栏容器 + 折叠状态管理
│   ├── sidebar/
│   │   ├── LeftSidebar.tsx
│   │   ├── ProjectSwitcher.tsx    # 本地项目列表 + 添加文件夹 + Git 状态标识
│   │   ├── SessionList.tsx        # 多 SwarmSession 列表 + 状态徽章 + 分支标签 + 归档折叠
│   │   ├── CreateSessionModal.tsx # 新建/Fork 会话弹窗 (模式/worktree/基线选择)
│   │   └── SidebarFooter.tsx      # 独立配置中心快捷入口 + 主题切换 + 引擎健康灯
│   ├── architect/
│   │   ├── CenterArchitectPane.tsx
│   │   ├── ContextHealthBar.tsx   # 分支/SHA 锚点 + 上下文健康度 + 记忆透视抽屉开关 + Fork 按钮
│   │   ├── StaleContextBanner.tsx # 防幻觉过期提示条 (变更文件列表 + 一键重读校准/Fork)
│   │   ├── MemoryInspectorDrawer.tsx # 上下文与记忆透视抽屉 (Pinned Facts/Decisions/Open Questions/Anchors/Evidence/External Refs + 废止/置顶/标记重验)
│   │   ├── TranscriptFeed.tsx     # chat_turns 对话流 + Wave 结算卡 + 历史轮次/Wave 内联「从此检查点 Fork」+ 只读跨会话引用胶囊
│   │   ├── CrossSessionRefModal.tsx # 显式只读引用其他会话摘要弹窗
│   │   └── MultimodalComposer.tsx # 模式切换 + @文件 + 粘贴/拖拽多图 + 发送/停止
│   ├── team-pane/
│   │   ├── RightTeamPane.tsx      # min-width: 22rem 容器 (relative overflow-hidden)
│   │   ├── TeamPaneHeader.tsx     # Run 切换 + 诚实 LivePill + Pause/Resume + ToolLogs 入口 + 3 Tabs
│   │   ├── OverviewTab.tsx        # 进度条/4KPI + 8精灵阵列 + Active Workers + MergeQueueStrip
│   │   ├── BoardTab.tsx           # Cards/Feed 切换 + 角色精灵过滤轨 + 状态芯片 + 广播底栏
│   │   ├── MembersTab.tsx         # 7 角色列表 + 归档折叠 + 内联贴图 Steer
│   │   ├── CardDetailDrawer.tsx   # z-30 容器内抽屉 (评论与回执 | 运行详情)
│   │   ├── ToolLogsDrawer.tsx     # z-40 容器内抽屉 (结构化工具调用流)
│   │   └── ManageRunsDialog.tsx   # 同会话下多 Run 切换与批量删除
│   └── settings/
│       ├── SettingsCenter.tsx     # 配置中心全屏视图容器
│       ├── ProvidersSettings.tsx  # 供应商管理 + 探测导入 + 连接测试
│       ├── RoleProfilesSettings.tsx # 7 角色模型/推理强度/预算护栏配置
│       ├── SearchAndMatrixSettings.tsx # 搜索源排序测试 + 7 角色最小权限矩阵
│       └── SkillsAndMcpSettings.tsx    # Swarm 专属 Skills 与 MCP 按角色绑定管理
```

---

### 4.3 前后端实时状态同步与数据流设计

#### 1. 双层状态职责划分
- **服务端真实状态（TanStack Query 维护，统一前缀 `/api/v1/...`）**：`projects`、`sessions`、`sessionSnapshot`（`GET /api/v1/sessions/{id}/snapshot`，聚合当前会话的 `chat_turns`、`runs`、`waves`、`cards`、`board_messages`、`merges`、`context_anchors`、`working_memory_items`、`evidence_records`、`session_references`、`grounding` 健康度）、以及 `settings/*`（providers/roles/search/skills/mcp）。
- **客户端 UI 状态（Zustand 维护）**：`activeProjectId`、`activeSessionId`、`activeRunId`、`rightTab`（`'overview' | 'board' | 'members'`）、`selectedCardId`、`logsDrawerOpen`、`memoryInspectorOpen`、`settingsSection`、`composerDraftsBySession`（按会话隔离未发送草稿与待发图片）。
- **原子切换铁律**：监听 `activeSessionId` 变更，自动清空 `selectedCardId`、`logsDrawerOpen`、`memoryInspectorOpen`、`selectedMemberRole`，保证切换对话时局部抽屉不会跨会话残留。

#### 2. 实时同步通道（WebSocket 主推 + Ticket 鉴权 + REST Snapshot 兜底）
放弃原插件的 8s/12s 轮询，改用本地持久化 WebSocket（`POST /api/v1/auth/ws-ticket` 换取短效一次性 ticket 后连接 `ws://127.0.0.1:<port>/ws/events?ticket=...&session_id=...`，彻底规避浏览器原生 `WebSocket` 无法携带自定义 `Authorization` Header 的问题）：
- **核心事件流（Unified Event Envelope）**：
  ```ts
  type SwarmWsEvent = {
    seq: number
    ts: number
    project_id: string
    session_id: string
    run_id?: string
    card_id?: string
    actor: 'architect' | 'researcher' | 'frontend' | 'backend' | 'security' | 'docs' | 'verifier' | 'system' | 'user'
    type:
      | 'llm.delta'
      | 'llm.done'
      | 'session.created'
      | 'session.updated'
      | 'session.forked'
      | 'session.archived'
      | 'run.updated'
      | 'wave.updated'
      | 'card.updated'
      | 'board.message.created'
      | 'tool.started'
      | 'tool.completed'
      | 'merge.updated'
      | 'git.status.changed'
      | 'context.health.updated'
      | 'context.stale.detected'
      | 'context.grounded'
      | 'memory.updated'
    payload: Record<string, unknown>
  }
  ```
- **前端消费策略**：
  1. `llm.delta` / `llm.done` 高频流式增量仅写入前端内存环形缓冲 / 流式草稿区（用 `actor` 区分中栏 `architect` 总控流式输出与右栏 `CardDetailDrawer` 子角色实时 Tail，不落频繁 Query 重绘，保证 60fps 流畅打字体验；`llm.done` 后再与 `chat_turns` 对齐）。
  2. `session.*` / `run.updated` / `wave.updated` / `card.updated` / `board.message.created` / `merge.updated` / `memory.updated` 通过 `queryClient.setQueryData` 原地精准修补缓存，或在 `200ms` 防抖窗口内按 `['session', sessionId]` / `['run', runId]` 精确失效重拉，彻底消除页面闪烁。
  3. `tool.started` / `tool.completed` 实时写入按 `runId` 隔离的环形缓冲队列（上限 300 条，供 `ToolLogsDrawer` 零延迟展示），可展示**所有角色**的文件/终端/搜索/MCP 调用轨迹；历史工具调用记录可从 `GET /api/v1/runs/{run_id}/cards/{card_id}/tool-logs` 回溯。
  4. `context.stale.detected` / `context.grounded` / `context.health.updated` 实时驱动当前会话的 `StaleContextBanner` 与 `ContextHealthBar`（及 `MemoryInspectorDrawer`），并在左栏会话列表中为受影响会话标记轻量提示点。
  5. **断线重连与超窗兜底**：前端记录已处理的最大 `seq`，断线重连时通过 `since_seq` 请求增量补推（后端从内存环形缓冲按 `since_seq` 补发）；若断线期间事件已超出环形缓冲窗口，后端返回超窗指示，前端自动调用一次 `GET /api/v1/sessions/{id}/snapshot` 全量校准当前会话状态。

#### 3. 多模态图片粘贴与本地附件链路
- 中栏对话与右栏 `CardDetailDrawer` / `MembersTab` 共用 `<ImageDropzone />` 逻辑：
  - 支持剪贴板 `Ctrl+V`、`Drag & Drop`、文件选择器（Electron 主进程可提供 `clipboard.readImage()` 兜底）。
  - 前端校验 MIME（仅允许安全位图 `png/jpeg/webp/gif`，若粘贴 SVG 则在前端提示或安全栅格化为 PNG，避免 XSS 风险）与大小上限。
  - 上传至独立桌面后端 `POST /api/v1/projects/{project_id}/attachments`（落盘至 `%LOCALAPPDATA%\DevSwarmDesktop\attachments\` 并返回本地持久化 `attachment_id` 与安全缩略图 URL），随后随 `chat_turns` 或卡片评论一同提交并直接路由给总控/对应子角色视觉输入。

---

## 五、后续 OpenDesign 高保真界面设计清单

在进入代码实现前（M0 阶段收口），建议通过 **Open Design MCP** 补充绘制以下独立桌面端完整高保真设计稿，并由用户最终拍板视觉与偏好项：

### 5.1 需在 OpenDesign 中绘制的核心界面与状态视图

| 编号 | 界面 / 状态视图名称 | 核心展示重点 |
|---|---|---|
| **OD-01** | **主工作台 · 三栏标准运行态（Light & Dark）** | 左栏（多项目 + 当前项目 3 个 Swarm 对话含状态徽章/分支标签 + 归档折叠 + 底部设置入口）；中栏（上下文健康度条 + Architect 对话与内嵌 Wave 结算卡 + 多模态贴图输入）；右栏（直接复用/精修已确认的 3 页签 + 8 枚动态精灵）。 |
| **OD-02** | **主工作台 · 防幻觉警示、记忆透视与 Fork 恢复态** | 展示中栏顶部 `StaleContextBanner` 展开效果（变更文件 + 一键校准/Fork）、`MemoryInspectorDrawer`（`Pinned Facts`/`Decisions`/`Open Questions`/`Context Anchors`/`Evidence Ledger`/`External Refs` 与废止/置顶/重验按钮）、`chat_turns`/Wave 结算卡内联「从此检查点 Fork」、以及 `CreateSessionModal`。 |
| **OD-03** | **右栏 · 双抽屉与 Merge Queue 交互态** | `CardDetailDrawer (z-30)` 默认评论贴图界面、`ToolLogsDrawer (z-40)` 暗色代码级参数高亮、以及 `Overview` 底部的 `Merge Queue` 冲突处理状态条。 |
| **OD-04** | **独立配置中心 · 模型与 7 角色档案页** | Providers 列表与连接测试诊断卡片 + `7 Role Profiles`（32×32 精灵头像 + 模型/推理强度/预算护栏表单）。 |
| **OD-05** | **独立配置中心 · 搜索、权限矩阵与 Skills/MCP** | 搜索源排序测试卡片 + 7 角色最小权限二维锁控矩阵 + Skills 角色/阶段绑定面板 + MCP Server 按角色授权开关。 |
| **OD-06** | **首次启动引导 / 空工作区态（Empty Onboarding）** | 新装打开桌面端尚无项目与模型 Key 时的极简 2 步引导卡（「1. 添加本地项目文件夹」+「2. 配置或检测导入首个模型 Provider」）。 |

### 5.2 需要用户拍板的 UI/UX 偏好决策项

| 决策项 | 可选方案 | 推荐方案与理由 |
|---|---|---|
| **U1. 配置中心展现形式** | **A. 全工作区平滑覆盖视图（推荐）**（左栏/顶栏点击后切入全屏配置，右上/左上角一键返回工作台）<br>B. 居中大模态弹窗（Modal `900×680`） | **推荐 A**：4 类配置（尤其是权限矩阵、7 角色档案与 Skills 编辑）信息密度较高，全工作区视图可提供充足的表单与表格呼吸空间，且不丢失后台运行状态。 |
| **U2. 同项目下「多个 Run」与「多个 SwarmSession」的界面层级** | **A. 左栏只列 `SwarmSession`，右栏顶部保留轻量 `Run` 下拉切换（推荐）**<br>B. 左栏直接展开为 `Project -> Session -> Run` 三级树 | **推荐 A**：90% 情况下一个 `SwarmSession` 对应 1 个活跃目标（Run），左栏保持二级列表（项目 → 对话）最符合聊天工作台直觉；同一对话内发起多轮任务时，在右栏顶部切换历史 Run 即可，避免左栏层级过深。 |
| **U3. 窗口主题与标题栏风格** | **A. 跟随系统 / 手动 Light & Dark 切换，采用紧凑自定义顶栏（推荐）**<br>B. 仅保留 Windows 原生标准标题栏 | **推荐 A**：自定义 `36px` 顶栏可承载当前项目名、分支与后端引擎状态灯，节省纵向空间；同时保留标准 `- □ ×` 交互区域，兼顾美观与 Windows 原生操作习惯。 |
| **U4. 7 角色精灵视觉风格延续度** | **A. 100% 沿用现有 `sprites.js` 32×32 像素矢量风格并微调配置中心大尺寸适配（推荐）**<br>B. 额外重绘一套扁平插画风头像 | **推荐 A**：现有 7 个像素矢量精灵（Command Crown、Owl-Bot、Prism Brush 等）已获前序原型验证且辨识度极高，直接复用可保证零视觉割裂并加速 M1 交付。 |
