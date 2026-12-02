# Dev Swarm Desktop — 架构交叉评审报告、统一架构总览与用户决策清单

> **文档编号**：`04_review_and_decisions.md`  
> **评审角色**：架构与设计红队评审官（`reviewer`）  
> **评审范围**：  
> - [01_architecture_tech_stack.md](file:///C:/Users/35337/.gemini/antigravity/brain/e4022720-d756-409e-9e87-3473541b198c/scratch/01_architecture_tech_stack.md)（`arch-designer`）  
> - [02_multi_session_anti_hallucination.md](file:///C:/Users/35337/.gemini/antigravity/brain/e4022720-d756-409e-9e87-3473541b198c/scratch/02_multi_session_anti_hallucination.md)（`session-grounding`）  
> - [03_desktop_ui_ux_design.md](file:///C:/Users/35337/.gemini/antigravity/brain/e4022720-d756-409e-9e87-3473541b198c/scratch/03_desktop_ui_ux_design.md)（`ui-designer`）  
> - 产品基线：[HANDOFF_STANDALONE_DESKTOP.md](file:///C:/Users/35337/.gemini/antigravity/brain/c26a43e4-b4f2-4428-9b12-bb17b212789f/HANDOFF_STANDALONE_DESKTOP.md)  
> **纪律核查结果**：已通过 `git status --short` 前后两次比对确认，原始仓库 `E:\vscode\hermes-dev-swarm` 全程只读，**零文件被修改**（仅保留既有 `v1.0.0+` 基线工作区状态）。

---

## 一、红队交叉评审结论（两轮闭环验证）

### 1.1 总体结论：**通过（Approve for M0 Freeze & User Decision）**

三份设计文档均严格基于对 `E:\vscode\hermes-dev-swarm` 现有代码与 OpenDesign 原型资产的实地核验完成，第一轮交叉评审发现的 **11 项跨文档契约冲突、防幻觉漏洞与 Windows 工程陷阱**，已通过一轮精准修补全部闭环对齐。当前三份文档已构成自洽、可直接指导 **M0 OpenDesign 补齐** 与 **M1–M3 工程落地** 的统一技术蓝图。

### 1.2 第一轮红队发现与修补核验矩阵

| 类别 | 第一轮发现的具体问题 | 涉及文档 | 修补与核验结果 |
|---|---|---|---|
| **1. 本地路径与分支命名分裂** | 三份文档分别出现 `%LOCALAPPDATA%\DevSwarmDesktop\`、`DevSwarm\wt\...`、`dev-swarm-desktop\`；分支混用 `devswarm/` 与 `swarm/` | `01`, `02`, `03` | **已对齐**：统一根目录 `%LOCALAPPDATA%\DevSwarmDesktop\`（`DEV_SWARM_HOME` 可覆盖），Worktree 短路径 `wt\<proj_8hex>\<sess_8hex>`，分支 `swarm/<sess_short>` 及 `swarm/<sess_short>/<card_id>`。 |
| **2. REST 前缀与表名冲突** | `01` 用 `/api/v1/...` 与 `session_messages`；`02`/`03` 用 `/api/...` 与 `chat_turns`；`01` 缺内存/锚点/Fork 端点 | `01`, `02`, `03` | **已对齐**：全量 REST 统一 `/api/v1/...` 前缀，表名统一 `chat_turns`，三方端点列表与 `snapshot` / `ws-ticket` 端点完全对齐。 |
| **3. WebSocket 信封、事件名与鉴权漏洞** | `01`/`02` 信封用 `event`、`03` 用 `type`；`llm.delta` vs `architect.token` 命名分裂；未解决浏览器 `WebSocket` 无法带自定义 `Authorization` Header 鉴权问题；未界定高频 delta 与 SQLite 的持久化边界 | `01`, `02`, `03` | **已对齐**：统一信封 `{ seq, ts, project_id, session_id, run_id?, card_id?, actor, type, payload }`；统一 `llm.delta`/`llm.done`、`context.stale.detected`/`grounded`、`board.message.created`、`memory.updated`；新增 `POST /api/v1/auth/ws-ticket` 短效票据握手；明确 `llm.delta` 仅进内存环形缓冲，超窗由 `GET /api/v1/sessions/{id}/snapshot` 校准。 |
| **4. Windows Sidecar TOCTOU 与原生依赖坑** | `01` 原设计先探测 `127.0.0.1:0` 空闲端口再传参启动存在竞态；`DEV_SWARM_TOKEN` 放环境变量易被本机进程探测；`win32-job` 依赖 C++ 编译 | `01` | **已修复**：改由 Python (`uvicorn workers=1`) 直接绑定 `127.0.0.1:0` 并向 stdout 输出 `READY {"port":...}`；Electron 经保持打开的 `stdin` 管道下发 Token 与 `parent_pid`，Python 通过 `stdin` EOF + `ctypes` Win32 Job Object 自托管进程树。 |
| **5. SQLite 异步阻塞与 DPAPI 弹窗风险** | 同步 `sqlite3` 直接在 FastAPI 协程调用会阻塞流式推送；DPAPI 未禁 UI 弹窗；`mcp_servers.json` 敏感 Env 未纳入加密 | `01`, `03` | **已修复**：明确 DB 写操作经 `asyncio.to_thread` + 单写者队列（`BEGIN IMMEDIATE`），严禁持 DB 锁做 LLM/子进程 I/O；DPAPI 强制传 `CRYPTPROTECT_UI_FORBIDDEN (0x01)` 并覆盖供应商/搜索源/MCP 敏感 Env。 |
| **6. Windows `mklink /J` 误删主仓风险** | `02` 原设计对 Worktree 建 `node_modules`/`.venv` Junction，若清理时未剥离可能递归误删主仓依赖，或被 `npm/pip` 写穿污染主仓；永久写 `.git/config` 改 `core.longpaths` | `02` | **已修复**：优先采用 `NODE_PATH` / `VIRTUAL_ENV` 只读环境变量注入；若用 Junction 严禁写操作且清理前强制检测 Reparse Point 并用 `os.rmdir()` 剥离；改用每次 `git -c core.longpaths=true` 命令行参数。 |
| **7. 同会话多卡 `context_anchors` 撞键** | `context_anchors` 唯一索引仅按 `session_id` 键控，同会话多卡启用独立子 Worktree 时同一文件路径内容不同会互相覆盖并误判 `fresh` | `01`, `02` | **已修复**：引入 `workspace_key` 字段纳入 `idx_anchors_dedup` 复合唯一索引与 `ToolSandbox` 写前校验。 |
| **8. `write_file` / `run_command` 绕过 Stale 检查** | `Write-Before-Fresh-Read` 仅拦截 `edit_file`/`apply_patch`，漏掉 `write_file` 覆写与 `run_command` 间接改文件 | `01`, `02` | **已修复**：将 `write_file`（已有文件）纳入 `stale` 硬拦截；`run_command` 完成后自动检测工作区变更文件刷新或标 `stale`。 |
| **9. Evidence Gate 文本正则脆弱性 & 压缩幻觉** | 仅靠 `summary` 中文关键词判断测试宣称易漏判/误判，且未校验 `dod_commands` 覆盖率；压缩期缺少确定性采集机制说明 | `02` | **已修复**：改用结构化交卷工具 `devswarm_submit_card_result`（显式绑定 `evidence_ids`）+ `dod_commands` 覆盖率与时序校对；明确 `working_memory_items` 由 `devswarm_pin_memory` 与 `lock_contract`/`card.done` 确定性采集，折叠期零 LLM 二次摘要；`01` 同步补充 Worker `max_turns=40` 防溢出裁剪与 Architect 响应证据核验。 |
| **10. UI 缺失防幻觉透视抽屉与检查点 Fork** | `02` 定义的 `Memory & Anchors Inspector` 与历史 Turn/Wave「检查点 Fork」在 `03` 组件树与交互流程中缺失 | `03` | **已补齐**：`03` 新增 `MemoryInspectorDrawer`（支持 6 类记忆/锚点/证据查看及废止/置顶/重验），并在 `TranscriptFeed.tsx` 的 `chat_turns` 与 `wave_completed` 卡片补齐「从此检查点 Fork」内联按钮。 |
| **11. 技能预算与权限矩阵微小偏差** | `03` 沿用旧版 `26,000` 字符预算且 `verifier` 联网权限标注与 `01` 略异 | `03` | **已对齐**：改为按角色可配预算（默认 `48,000` 字符），权限矩阵与 `01` 完全一致。 |

---

## 二、Dev Swarm Desktop 统一架构总览（Unified Architecture）

### 2.1 三层系统拓扑与进程边界

```text
+-----------------------------------------------------------------------------------+
| 桌面壳层：Electron Main + React 18/19 + TS + Vite + Tailwind v4 (--ds-*)         |
|  - 三栏主工作台（左：项目/多SwarmSession  中：Architect/健康条  右：3页签+双抽屉）|
|  - 独立配置中心（Providers / 7 Role Profiles / Search & Matrix / Skills & MCP）   |
|  - 主进程能力：原生目录选择、clipboard.readImage() 贴图兜底、启动 Python Sidecar  |
+-----------------------------------------+-----------------------------------------+
                                          | stdin 秘密握手(token/parent_pid) + stdout READY(port)
                                          | HTTP REST (/api/v1/*) + WS (/ws/events?ticket=...)
+-----------------------------------------v-----------------------------------------+
| 本地服务与编排层：FastAPI Local Daemon (uvicorn workers=1, 127.0.0.1:<port>)      |
|  - DevSwarmOrchestrator（复用 core/orchestrator.py + guards.py + merge_queue.py） |
|  - WorktreeManager（短路径隔离、两级串行 Merge Queue、Windows 进程树清理）       |
|  - SwarmDB（SQLite WAL + asyncio.to_thread 单写者队列 + BEGIN IMMEDIATE）         |
+-----------------------------------------+-----------------------------------------+
                                          |
+-----------------------------------------v-----------------------------------------+
| 独立执行引擎层（路线 A：零 Hermes 宿主耦合）                                       |
|  - AgentRuntime（LocalWorkerLoop + 实时图文 Steer 队列 + EventBus 环形缓冲）       |
|  - ToolSandbox（角色硬白名单 + Canonical Containment + Ownership + Fresh-Read门禁）|
|  - LLMGateway（OpenAI兼容 / Anthropic / Gemini 原生轻量适配器）                   |
|  - MCPManager（Stdio / Streamable-HTTP 按角色绑定） & WebSearchRouter             |
|  - DpapiVault（ctypes CryptProtectData + CRYPTPROTECT_UI_FORBIDDEN）              |
+-----------------------------------------------------------------------------------+
```

### 2.2 核心数据模型与隔离边界

系统严格按照五级分层模型组织数据，彻底根除跨项目/跨对话串台：

```text
Project (1)  [projects: root_path, vcs_type, default_base_branch, default_dod_commands]
 └── SwarmSession (N)  [swarm_sessions: workspace_mode, worktree_path, session_branch, grounding_status]
      ├── ChatTurn (N)            [chat_turns: Architect 对话流]
      ├── WorkingMemoryItem (N)   [working_memory_items: pinned_fact | decision | open_question | evidence_ledger]
      ├── ContextAnchor (N)       [context_anchors: (session_id, workspace_key, path, sha256, status)]
      ├── SessionReference (N)    [session_references: 显式只读跨会话快照，零隐式串台]
      └── Run (N)                 [runs: mode, phase, contract_md, budget]
           ├── Wave (N)           [waves: advance_claimed CAS 锁]
           ├── Card (N)           [cards: role, ownership, depends_on, evidence_status]
           ├── ChildRun (N)       [child_runs: 隔离的 Worker/Verifier attempt 上下文]
           ├── BoardMessage (N)   [board_messages: 团队协作板 + 贴图附件 + 证据引用]
           ├── EvidenceRecord (N) [evidence_records: 工具实测命令/exit_code/输出摘要]
           ├── ToolExecutionLog   [tool_execution_logs: 结构化工具调用全轨迹]
           └── MergeQueue (N)     [merge_queue: Level 1 card_to_session + Level 2 session_to_base]
```

### 2.3 五层防上下文幻觉闭环

1. **跨会话零隐式串台**：全部 DAL 查询强制带 `session_id`；跨会话参考仅通过用户显式触发 `session_references` 注入带 `<external_session_reference>` 边界与 `source_commit` 的静态只读摘要。
2. **事实锚点与陈旧门禁**：只读工具自动按 `(session_id, workspace_key, target_path)` 记录 `sha256` + `HEAD SHA`；FS Watcher、同会话写入、`run_command` 变更扫描及跨会话合并自动标 `stale`；`edit_file`/`write_file` 对 `stale` 文件实施写前重读硬拦截。
3. **四分区抗压缩工作记忆**：`pinned_fact`、`decision`（`active -> superseded`）、`open_question`、`evidence_ledger` 独立落库并确定性置顶组装，对话折叠仅折叠 `chat_turns` 而不由 LLM 重写核心事实与决策。
4. **证据驱动汇报与白纸验收**：结构化 `devswarm_submit_card_result` 强绑定 `evidence_records` 与 `dod_commands` 实测结果；`Architect` 响应受 `evidence_ids` 核验约束；`Verifier` 采用白纸对抗视图（屏蔽开发者过程辩解，仅看 Contract + Ownership + 真实 Diff + DoD）。
5. **UI 全景可观测与一键恢复**：中栏顶部 `ContextHealthBar` + `StaleContextBanner` + `MemoryInspectorDrawer`（支持人工废止/置顶/重验），支持对任意历史 `chat_turn` 或 `Wave` 一键「从此检查点 Fork 干净会话」。

### 2.4 统一本地目录与契约基准

- **本地数据目录**：`%LOCALAPPDATA%\DevSwarmDesktop\`（支持 `DEV_SWARM_HOME` 重定向），包含 `config/`（`settings.json`, `providers.json`, `role_profiles.json`, `search.json`, `mcp_servers.json`, `secrets.dpapi`）、`db/swarm.db`、`skills/`、`attachments/`、`wt/<proj_8hex>/<sess_8hex>`（含 `_merge_staging`）、`snapshots/`、`cache/`、`logs/`。
- **Git 分支规范**：会话分支 `swarm/<sess_short>`，卡片可选子分支 `swarm/<sess_short>/<card_id>`。
- **实时同步**：`POST /api/v1/auth/ws-ticket` 换取短效一次性票据连接 `/ws/events`，统一事件信封 `{ seq, ts, project_id, session_id, run_id?, card_id?, actor, type, payload }`。

---

## 三、M1/M2 实施阶段重点工程注意事项（红队提醒）

1. **Windows 进程树与句柄洁净度**：所有子进程（`git`、`pytest`、stdio MCP Server）必须在 Python 自建 Win32 Job Object 内派生，并在清理/删除 Worktree 前严格执行 `cleanup_worktree_processes()`；依赖复用首选 `NODE_PATH`/`VIRTUAL_ENV`，避免未经剥离的 NTFS Junction 导致误删。
2. **依赖兼容性与打包裁剪**：新仓库 `dev-swarm-desktop` 后端采用标准 Python 3.11/3.12+，严禁打包进无用重型依赖；构建阶段验证干净 Windows 10/11 环境冷启动耗时与杀毒误报。
3. **Token 与性能护栏**：`context_anchors` 仅对实际读取/修改的文件增量建立，Pre-LLM 校验先比对 `(mtime, size)`；单会话 `Pinned Facts + Active Decisions` 软上限 `<= 40 条 / <= 4,000 tokens`，超限时在 UI 提示归档。

---

## 四、需要用户最终拍板的决策清单（Decision Checklist）

以下 **12 项决策** 汇总了架构（`D1–D6`）、多会话并发与防幻觉策略（`G1–G2`）及桌面端 UI 偏好（`U1–U4`），**全部已给出推荐方案**，请用户确认或指定调整项后即可进入 **M0 OpenDesign 设计与 M1 开发实施**：

| 编号 | 决策主题 | 备选方案 | 推荐方案 | 核心理由与取舍说明 |
|---|---|---|---|---|
| **D1** | **桌面壳技术栈** | **A.** Electron + React + TS + Vite<br>**B.** Tauri 2 + React + TS + Vite | **推荐 A（Electron）** | 内嵌 ~80–110MB Python Sidecar 后包体优势差距缩小至 ~90MB；Electron 提供 Chromium 100% 一致渲染、主进程 `clipboard.readImage()` 截图无损兜底及零 Rust 编译门槛。 |
| **D2** | **执行引擎路线** | **A.** 独立轻量化 Python `AgentRuntime`<br>**B.** 内嵌/桥接 Hermes Core Headless | **推荐 A（独立 `AgentRuntime`）** | 彻底解耦 Hermes 3.14 锁版本、32K 上限与 `role="leaf"` 限制，对 `card.ownership` 路径沙箱、实时图文 `steer` 队列与多会话隔离拥有 100% 掌控权。 |
| **D3** | **代码仓库组织** | **A.** 新建独立仓库 `E:\vscode\dev-swarm-desktop`<br>**B.** 在 `E:\vscode\hermes-dev-swarm` 原地改 Monorepo | **推荐 A（新建独立仓库）** | 保留原 Hermes 插件仓库纯净可验证状态不受破坏，避免插件验证器与 Electron/Python 打包构建脚本互相摩擦。 |
| **D4** | **多模型底层适配器** | **A.** 三大官方轻量协议适配器（`openai`/`anthropic`/`google-genai`）<br>**B.** 引入 `litellm` 全家桶 | **推荐 A（三大轻量适配器）** | 覆盖 OpenAI/中转站/DeepSeek/OpenRouter/Ollama/Claude/Gemini；流式工具调用与缓存计数完全可控，冷启动快、打包更小。 |
| **D5** | **凭据安全与冷启动导入** | **A.** 独立 Windows DPAPI (`secrets.dpapi`) + 可选「只读导入 `~/.hermes` 配置」向导<br>**B.** 明文 JSON 存储配置 | **推荐 A（DPAPI 加密 + 只读冷启动导入）** | API Key/MCP 敏感环境变量零明文落盘，同时方便已有用户一键迁移配置且不污染外部工具配置。 |
| **D6** | **首期供应商与搜索源** | 确认 M1/M2 原生接入范围 | **模型**：OpenAI 兼容 + Anthropic + Gemini<br>**搜索**：Tavily + Brave + Builtin Fetch/DDG（M2 补 Exa/Firecrawl） | 兼顾高质量 AI 搜索、多模型中转兼容，以及零配置 Key 下的开箱即用基础联网能力。 |
| **G1** | **同项目多写会话默认隔离策略** | **A.** Git 仓库默认 `isolated_worktree` + 两级串行 Merge Queue；非 Git 目录默认 `direct_workspace` 排他锁 + Wave 前增量快照（可选 `mirror_sandbox`）<br>**B.** 所有写会话均直接共用主工作目录 | **推荐 A（默认 Worktree 隔离）** | 彻底解决同项目多会话并发互相踩踏工作区的问题，绝不损坏用户主目录未提交草稿。 |
| **G2** | **防幻觉门禁严格度** | **A.** 默认开启全量硬门禁（Write-Before-Fresh-Read + Evidence Gate 实测核验 + Verifier 白纸独立验收）<br>**B.** 仅软提示、允许子角色自述通过 | **推荐 A（默认开启硬门禁）** | 仅增加极低的文件 `stat` 与结构化交卷开销，即可拦截最致命的陈旧修改、虚报测试与总控脑补问题（仍允许针对纯只读/原型模式按需放宽）。 |
| **U1** | **独立配置中心展现形式** | **A.** 全工作区平滑覆盖视图（左上角一键返回工作台，后台任务不断）<br>**B.** 居中大模态弹窗 | **推荐 A（全工作区覆盖视图）** | 权限矩阵、7 角色档案与 Skills/MCP 绑定信息密度高，全屏视图提供充足表格空间且不影响后台 Swarm 运行。 |
| **U2** | **多 Run 与多 Session 界面层级** | **A.** 左栏只列 `SwarmSession`，右栏顶部保留轻量 `Run` 下拉切换<br>**B.** 左栏直接展开三级树 `Project -> Session -> Run` | **推荐 A（左栏二级列表 + 右栏 Run 切换）** | 更符合对话工作台直觉，避免左栏视觉过深。 |
| **U3** | **窗口标题栏与主题** | **A.** 紧凑自定义顶栏（`36px` 承载项目/分支/引擎灯 + 系统 `- □ ×`）+ Light/Dark 切换<br>**B.** 仅用 Windows 原生标题栏 | **推荐 A（紧凑自定义顶栏）** | 节省纵向空间并将项目分支与引擎连通状态常态可见。 |
| **U4** | **7 角色精灵视觉延续** | **A.** 100% 沿用 `sprites.js` 32×32 像素矢量精灵与 4 态动效<br>**B.** 重绘全新扁平插画头像 | **推荐 A（沿用像素矢量精灵）** | 已通过前期原型验证，辨识度高且可零成本直接迁入 React 组件树。 |
