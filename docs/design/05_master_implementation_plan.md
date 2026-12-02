# Dev Swarm Desktop — 开发施工步骤书与进度追踪总表

> **文档编号**：`05_master_implementation_plan.md`  
> **基准蓝图**：整合 [01_architecture_tech_stack.md](file:///C:/Users/35337/.gemini/antigravity/brain/e4022720-d756-409e-9e87-3473541b198c/scratch/01_architecture_tech_stack.md)、[02_multi_session_anti_hallucination.md](file:///C:/Users/35337/.gemini/antigravity/brain/e4022720-d756-409e-9e87-3473541b198c/scratch/02_multi_session_anti_hallucination.md)、[03_desktop_ui_ux_design.md](file:///C:/Users/35337/.gemini/antigravity/brain/e4022720-d756-409e-9e87-3473541b198c/scratch/03_desktop_ui_ux_design.md)、[04_review_and_decisions.md](file:///C:/Users/35337/.gemini/antigravity/brain/e4022720-d756-409e-9e87-3473541b198c/scratch/04_review_and_decisions.md) 及用户补充敲定的 4 项产品升级。  
> **目标新仓**：`E:\vscode\dev-swarm-desktop`（原仓库 `E:\vscode\hermes-dev-swarm` 全程保持只读参考，仅一次性拷贝核心模块迁入新仓）。  
> **进度更新铁律**：每完成一个原子步骤并通过其**可执行硬验收标准**后，方可将对应步骤与下方「全局开发进度总览表」中的 `[ ]` 勾选为 `[x]`；严禁提前打勾或以 mock/空壳充数。

---

## 一、全局开发进度总览表（Feature Progress Matrix）

> 本表是整个开发周期的**唯一全局进度仪表盘**。每个功能域必须全部打通「后端实现」「前端实现」「前后端联调」「真实环境实测」四关。

| 功能模块 | 对应施工步骤 | 后端 | 前端 | 联调 | 实测 | 关键交付与闭环标准 |
|---|---|---|---|---|---|---|
| **0. 视觉定稿与新仓初始化** | `P0-01` ~ `P0-06` | [ ] | [ ] | [ ] | [ ] | OpenDesign 全套高保真视图（含 7 角色高辨识度重绘与语义微动效）、新仓初始化、核心迁移基线单测通过 |
| **1. Electron 壳与 Sidecar 托管** | `P1-01` ~ `P1-04` | [ ] | [ ] | [ ] | [ ] | `127.0.0.1:0` 无竞态端口绑定、`stdin` 秘密握手、Win32 Job Object 零孤儿退出、自定义顶栏与窗口状态持久化 |
| **2. 本地数据目录与 DPAPI 凭据库** | `P1-05` ~ `P1-07` | [ ] | [ ] | [ ] | [ ] | `%LOCALAPPDATA%\DevSwarmDesktop\` 独立目录、`CRYPTPROTECT_UI_FORBIDDEN` DPAPI 加密、`ws-ticket` 鉴权 |
| **3. 5 级分层 DB 与并发写队列** | `P2-01` ~ `P2-03` | [ ] | [ ] | [ ] | [ ] | 20 张核心表（含 `chat_turns`/`friction_signals`/`evolution_proposals`）、`asyncio.to_thread` 单写者、`BEGIN IMMEDIATE` |
| **4. 多会话 Worktree 与两级 Merge** | `P2-04` ~ `P2-07` | [ ] | [ ] | [ ] | [ ] | `wt\<proj_8hex>\<sess_8hex>` 短路径、Junction 安全剥离、两级串行 Merge Queue、非 Git 增量快照 |
| **5. 统一 7 角色档案与 Team Preset** | `P3-01` ~ `P3-02` | [ ] | [ ] | [ ] | [ ] | `architect` 作为 #1 号档案平等纳入统一 `role_profiles.json`、Team Preset 团队编制预设一键切换 |
| **6. `AgentRuntime` 与多供应商网关** | `P3-03` ~ `P3-05` | [ ] | [ ] | [ ] | [ ] | OpenAI/Anthropic/Gemini 三大轻量适配器、`LocalWorkerLoop`、`ControllerLoop`、实时图文 `steer` 队列与长循环滑窗裁剪 |
| **7. 极简原子工具与 `ToolSandbox`** | `P3-06` ~ `P3-07` | [ ] | [ ] | [ ] | [ ] | 10 个核心原子工程工具（含 `ripgrep`/`subprocess`）、4 道沙箱防线（路径/Ownership/Fresh-Read/后置重扫） |
| **8. 5 层防幻觉与结构化交卷门禁** | `P3-08` ~ `P3-09` | [ ] | [ ] | [ ] | [ ] | `context_anchors` + FS Watcher、`working_memory_items` 零 LLM 折叠、`devswarm_submit_card_result` 实测核验、Verifier 白纸验收 |
| **9. 精选扩展目录与配置导入** | `P4-01` ~ `P4-02` | [ ] | [ ] | [ ] | [ ] | 一键安装 Playwright / 电脑操控 / GitHub / Context7 MCP & Skills（自动 `npx`/`uvx`）、本机 Hermes/Claude/Cursor 只读导入 |
| **10. 三栏工作台与语义微动效 UI** | `P4-03` ~ `P4-06` | [ ] | [ ] | [ ] | [ ] | 脱 Hermes 独立视觉、7 角色高辨识精灵 + 语义动作微动效、Live Activity 实时原子流、双抽屉、健康条与 `MemoryInspectorDrawer` |
| **11. 无感自进化（软件更新式提案）** | `P4-07` ~ `P4-08` | [ ] | [ ] | [ ] | [ ] | 静默捕捉对话吐槽与高频摩擦、小红点更新提醒、Skill/Prompt/DoD Diff 预览、一键应用与一键回滚 |
| **12. 故障注入、冒烟测试与 Windows 打包** | `P5-01` ~ `P5-05` | [ ] | [ ] | [ ] | [ ] | 断线/崩溃/冲突/越权红队验证、Playwright E2E 冒烟、内嵌 Python + `electron-builder` NSIS 安装包在干净 Win10/11 实测 |

---

## 二、4 项产品升级与现有架构对齐补充规范

在进入施工前，明确将用户新拍板的 4 项产品更新固化为不可偏离的工程规范：

1. **独立视觉、7 角色高辨识度重绘与语义化实时工作动态**：
   - 彻底脱离 Hermes Desktop 视觉风格，采用独立工程品牌视觉（默认极净工程青绿 `--ds-accent` + 石板冷灰层次，无任何 Hermes 标志或宿主条）。
   - **7 角色像素矢量精灵重构（拉大色相与特征物）**：保留 `32×32` `shapeRendering="crispEdges"` 像素矢量美学，但强制拉开色相与剪影辨识度（Light/Dark 对比度均 `>= 4.5:1`）：
     1. `architect`（#1 总控）：**帝王琥珀金 (`#d97706`/`#fbbf24`)** — 高耸王冠 + 指挥权杖轮廓；
     2. `researcher`（#2 侦察）：**冰川青蓝 (`#0284c7`/`#38bdf8`)** — 双目望远镜/雷达天线猫头鹰；
     3. `frontend`（#3 前端）：**霓虹珊瑚洋红 (`#e11d48`/`#fb7185`)** — 棱镜调色盘 + 画笔斜角；
     4. `backend`（#4 后端）：**深邃电光紫 (`#6d28d9`/`#a78bfa`)** — 咬合双齿轮 + 服务器机架灯；
     5. `security`（#5 安全）：**翡翠碧绿 (`#059669`/`#34d399`)** — 菱形护盾 + 锁芯徽记；
     6. `docs`（#6 文档）：**皇家钴蓝 (`#2563eb`/`#60a5fa`)** — 羽毛笔 + 折角卷轴；
     7. `verifier`（#7 验收）：**警示猩红 (`#dc2626`/`#f87171`)** — 红外战术目镜 + 对勾/叉印章。
   - **语义化实时工作动态（取代笼统 `Working`）**：后端 `tool.started`/`tool.completed`/`llm.delta` 映射为 7 种细粒度动作子态 `activity_kind`：`reading`（扫读光束微动效）、`writing`（笔触脉冲微动效）、`running_cmd`（终端闪烁光标/齿轮加速）、`searching`（雷达同心波纹）、`thinking`（脉冲呼吸）、`blocked`（琥珀红告警轻抖）、`idle`（`zZ` 漂浮）/`done`（青绿角标）。右栏 `Overview` 的 `Live Activity` 直接订阅 WebSocket 事件展示实时原子动作流（如 `[F] Frontend · edit_file src/Board.tsx · 142ms`）。
2. **统一 7 角色档案体系 + Team Preset 团队编制预设**：
   - 废除 Hermes `auxiliary.dev_swarm_*` 外部映射；`architect` 作为 7 个角色档案中的 **#1 号档案**，与 `researcher`..`verifier` 共享同一 `RoleProfile` 结构与 UI 编辑页（仅 `ToolSandbox` 不可修改的 Architect Guard 红线保持只读锁定）。
   - 新增 **Team Preset（团队编制预设）** 持久化结构（内置 3 套预设 + 支持用户保存自定义预设），一键批量切换 7 角色的模型配比、推理强度与预算策略。
3. **极简 10 个私有工程原子工具 + 精选一键安装扩展目录**：
   - 内置严格收敛的 **10 个原子工具**（见 `P3-06`），不再依赖任何庞杂宿主工具集。
   - 配置中心新增 **精选 MCP & Skill 一键安装目录（Curated Catalog）**，内置 Playwright 浏览器自动化、Windows 桌面/电脑操控（UI Automation / Computer Use MCP）、GitHub、Context7、SQLite/Postgres 只读查询等精选条目；后端自动完成 `npx`/`uvx` 运行时检测、一键拉起安装、凭据走 DPAPI、工具列表探测并按角色绑定，**零手写 JSON**。
4. **无感自进化（软件更新式体验）**：
   - **彻底取消手动「记痛点」按钮**；后台 `FrictionDetector` 静默监测日常对话吐槽、连续工具报错、高频 `steer` 纠偏与 Verifier 重复打回，聚类生成带版本号的 `EvolutionProposal`（**严格红线：仅允许建议修订 `skills/`、角色 `custom_instructions` 或项目 `default_dod_commands` / `AGENTS.md`，绝对禁止热改 Python/TS 内核代码**）。
   - 前端仅以左栏底部小红点提示「团队有可更新规范」，点击后像软件版本更新一样展示问题根因、**Unified Diff 预览**、一键应用（自动写快照）与一键回滚。

---

## 三、分阶段原子施工步骤书（Phase 0 → Phase 5，共 42 步）

---

### Phase 0：视觉定稿与新仓库初始化（`P0-01` ~ `P0-06`）

- [ ] **P0-01 OpenDesign 7 角色高辨识度重绘与语义微动效规范定稿**
  - **依赖步骤**：无
  - **精确文件路径**：OpenDesign 项目 `dev-swarm-desktop`（资产源参考 `hermes-dev-swarm-panel/sprites.js` 与 `styles.css`），导出定稿规范至 `E:\vscode\dev-swarm-desktop\docs\design\sprite_tokens.md`
  - **具体实现要点与边界处理**：
    - 重绘 7 角色 `32×32` 像素矢量 SVG（`shapeRendering="crispEdges"`），拉开色相（琥珀金 / 冰蓝 / 洋红 / 电光紫 / 翡翠绿 / 钴蓝 / 猩红）并强化轮廓标志物（王冠 / 雷达猫头鹰 / 棱镜画笔 / 齿轮 / 盾牌 / 羽毛卷轴 / 红外目镜），确保与 `All` 徽章在 `24×24`（过滤轨）、`32×32`（Roster）、`48×48`（设置页）尺寸下均不糊边；
    - 定义 7 种语义工作微动效 CSS `@keyframes`（`reading` 扫光线、`writing` 笔触闪烁、`running_cmd` 终端光标跳动、`searching` 波纹扩散、`thinking` 呼吸、`blocked` 轻抖、`idle` `zZ`）及 `@media (prefers-reduced-motion: reduce)` 降级态。
  - **防敷衍红线**：禁止继续复用旧版相近蓝/灰渐变；禁止在无 `prefers-reduced-motion` 降级下只写静态图片。
  - **可执行硬验收标准**：在浏览器/OpenDesign 预览页同时渲染 Light 与 Dark 背景下的 8 枚精灵（All + 7 角色）× 4 关键态，使用 WCAG 对比度检查确认主体轮廓对比度 `>= 4.5:1`。

- [ ] **P0-02 OpenDesign 三栏主工作台、双抽屉、防幻觉与更新流全套高保真视图**
  - **依赖步骤**：`P0-01`
  - **精确文件路径**：OpenDesign 项目 `dev-swarm-desktop`（生成 `OD-01` ~ `OD-07` 共 7 张核心视图并获用户确认）
  - **具体实现要点与边界处理**：
    - 严格按 `03_desktop_ui_ux_design.md` 的 `OD-01`~`OD-06` 绘制独立桌面端全套界面，并新增 `OD-07`「软件更新式团队进化提案弹窗（小红点 + 摩擦原因 + Unified Diff + 应用/回滚）」及「精选 MCP/Skill 一键安装目录卡片页」；
    - 确保完全无 Hermes 品牌/宿主横幅，右栏严格保留 `Overview | Board | Members` 3 页签，且无「批准开干」审批卡点与「手动记痛点」按钮。
  - **防敷衍红线**：禁止跳过设置中心或防幻觉抽屉（`MemoryInspectorDrawer`）只画主界面；禁止在左栏恢复 `Project -> Session -> Run` 三级树。
  - **可执行硬验收标准**：OpenDesign 7 张视图导出截图经用户确认拍板，并核对无一处残留 Hermes `N 个子代理` 横幅或手动记痛点按钮。

- [ ] **P0-03 新建独立仓库与工程脚手架初始化**
  - **依赖步骤**：无
  - **精确文件路径**：`E:\vscode\dev-swarm-desktop\.gitignore`、`E:\vscode\dev-swarm-desktop\README.md`、`E:\vscode\dev-swarm-desktop\backend\pyproject.toml`、`E:\vscode\dev-swarm-desktop\apps\desktop\package.json`、`E:\vscode\dev-swarm-desktop\apps\desktop\tsconfig.json`、`E:\vscode\dev-swarm-desktop\apps\desktop\electron.vite.config.ts`
  - **具体实现要点与边界处理**：
    - 初始化 Git 仓库 `E:\vscode\dev-swarm-desktop`，配置 `backend/`（Python `>=3.11,<3.14`，固定核心依赖 `fastapi`、`uvicorn`、`pydantic>=2`、`httpx`、`openai`、`anthropic`、`google-genai`、`mcp`、`trafilatura`、`watchfiles`、`pytest`、`pytest-asyncio`）与 `apps/desktop/`（`electron`、`electron-vite`、`react`、`react-dom`、`typescript`、`tailwindcss` v4、`@tanstack/react-query`、`zustand`、`lucide-react`）；
    - 验证本机 `E:\vscode\hermes-dev-swarm` 全程未改动。
  - **防敷衍红线**：禁止在 `E:\vscode\hermes-dev-swarm` 内直接改造；禁止 `pyproject.toml` 使用无上界通配或引入 `litellm`/`win32-job`。
  - **可执行硬验收标准**：执行 `python -m pytest --version` 与 `npm --prefix E:\vscode\dev-swarm-desktop\apps\desktop exec tsc -- --noEmit` 均返回退出码 `0`；`git -C E:\vscode\hermes-dev-swarm status --short` 与开工前完全一致。

- [ ] **P0-04 核心后端模块迁移与 Hermes 宿主依赖彻底剥离**
  - **依赖步骤**：`P0-03`
  - **精确文件路径**：`E:\vscode\dev-swarm-desktop\backend\dev_swarm\core\guards.py`、`E:\vscode\dev-swarm-desktop\backend\dev_swarm\core\merge_queue.py`、`E:\vscode\dev-swarm-desktop\backend\dev_swarm\core\skill_loader.py`、`E:\vscode\dev-swarm-desktop\backend\dev_swarm\roles\registry.py`、`E:\vscode\dev-swarm-desktop\backend\dev_swarm\roles\role_skills\**`
  - **具体实现要点与边界处理**：
    - 一次性只读拷贝 `core/guards.py`、`core/merge_queue.py`、`core/skill_loader.py`、`roles/registry.py`、`role_skills/`（含 `LICENSE_NOTICES.md`）及 `skills/dev-swarm/SKILL.md` 到新仓；
    - 彻底删除 `_COMPOSITE_EXPANSION`、`resolve_allowed_toolsets`、`plugins.plugin_storage`、`hermes_cli.*`、`gateway.*`、`agent.subagent_lifecycle` 全部导入；
    - 清理 `SKILL.md` 中的 Hermes 宿主提示词痕迹，保留 `core/guards.py` 6 类危险命令正则与 `core/skill_loader.py` 阶段路由，将默认 `DEFAULT_MAX_CHARS` 调整为按角色可配（默认 `48_000`）。
  - **防敷衍红线**：禁止用 `try: import hermes_cli except ImportError: pass` 蒙混过关，全仓 grep `hermes_cli|subagent_lifecycle|plugin_storage` 必须为 0 命中。
  - **可执行硬验收标准**：运行 `rg -n "hermes_cli|subagent_lifecycle|plugin_storage|gateway\.session_context" E:\vscode\dev-swarm-desktop\backend` 返回空结果（exit code 1）。

- [ ] **P0-05 迁移并重塑核心编排基线测试套件（`FakeAgentRuntime`）**
  - **依赖步骤**：`P0-04`
  - **精确文件路径**：`E:\vscode\dev-swarm-desktop\backend\tests\fakes.py`、`E:\vscode\dev-swarm-desktop\backend\tests\test_core_guards_and_skills.py`、`E:\vscode\dev-swarm-desktop\backend\tests\test_orchestrator_legacy_parity.py`
  - **具体实现要点与边界处理**：
    - 实现严格遵循 `AgentRuntime` 协议的测试替身 `FakeAgentRuntime` 与 `MemoryVault`（替代原 `test_dev_swarm.py` 中的 `_FakePluginContext` / `_FakeLifecycle`）；
    - 在 `P0-05` 先行迁移 `guards`、`skill_loader`、`roles` 单测，并提取原 [tests/test_dev_swarm.py](file:///E:/vscode/hermes-dev-swarm/tests/test_dev_swarm.py) 的 **35 项核心回归用例清单**（覆盖 `try_claim_wave_advance` CAS、DAG `depends_on` 拓扑推波与延迟、`collab`/`audit`/`goal` 三模式、`Architect Read Cap <= 3`、成本与打回熔断器、`reconcile_interrupted_on_startup`）作为 `P3-04` 完成后的零退化基线门禁。
  - **防敷衍红线**：禁止仅保留空测试文件；原有 `guards` / `skill_loader` 全部断言分支必须在本步通过，35 项编排回归矩阵必须全部登记在案并在 `P3-04` 全绿。
  - **可执行硬验收标准**：运行 `pytest E:\vscode\dev-swarm-desktop\backend\tests\test_core_guards_and_skills.py -v` 全量绿灯通过，且输出 `test_orchestrator_legacy_parity.py` 35 项用例清单一一映射表。

- [ ] **P0-06 定义前后端共享类型契约（OpenAPI + TypeScript Event/Model Types）**
  - **依赖步骤**：`P0-03`
  - **精确文件路径**：`E:\vscode\dev-swarm-desktop\backend\dev_swarm\api\schemas.py`、`E:\vscode\dev-swarm-desktop\apps\desktop\src\types\swarm.ts`、`E:\vscode\dev-swarm-desktop\scripts\check_schema_sync.py`
  - **具体实现要点与边界处理**：
    - 统一定义 `Project`、`SwarmSession`、`Run`、`Wave`、`Card`、`ChatTurn`、`BoardMessage`、`ContextAnchor`、`WorkingMemoryItem`、`EvidenceRecord`、`ToolExecutionLog`、`SessionReference`、`MergeQueueItem`、`RoleProfile`、`TeamPreset`、`EvolutionProposal`、`WsEventEnvelope`；
    - 严格冻结统一 WS 信封字段：`{ seq, ts, project_id, session_id, run_id?, card_id?, actor, type, payload }`，以及全部统一 `type` 枚举（补全 `evolution.proposal.ready`、`evolution.proposal.applied`、`evolution.proposal.rolled_back`、`sync.snapshot_required`）；
    - **正式冻结 `activity_kind` 语义枚举与映射**：`ActivityKind = "reading" | "writing" | "running_cmd" | "searching" | "thinking" | "blocked" | "idle" | "done"`，规定在 `tool.started` / `llm.delta` / `card.updated` 的 `payload.activity_kind` 字段显式携带，前后端共用唯一映射表（`read_file`/`list_dir`/`git_inspect` -> `reading`；`write_file`/`edit_file`/`delete_file` -> `writing`；`run_command`/Playwright -> `running_cmd`；`search_code`/`web_search`/`web_fetch` -> `searching`；`llm.delta` -> `thinking`）。
  - **防敷衍红线**：禁止前后端各自定义不一致字段名（如 `event` vs `type`、`session_messages` vs `chat_turns`）；禁止前后端各自猜测 `activity_kind` 映射；禁止使用 `any` 代替联合事件类型。
  - **可执行硬验收标准**：运行 `python E:\vscode\dev-swarm-desktop\scripts\check_schema_sync.py` 导出 Pydantic JSON Schema 并校验与 `swarm.ts` 关键枚举/字段一致，且 `npm --prefix E:\vscode\dev-swarm-desktop\apps\desktop exec tsc -- --noEmit` 零报错。

---

### Phase 1：Electron 桌面壳、Sidecar 生命周期、本地目录与 DPAPI 凭据库（`P1-01` ~ `P1-07`）

- [ ] **P1-01 Python Sidecar 无竞态启动与 Win32 Job Object 自监护**
  - **依赖步骤**：`P0-03`
  - **精确文件路径**：`E:\vscode\dev-swarm-desktop\backend\dev_swarm\server_main.py`、`E:\vscode\dev-swarm-desktop\backend\dev_swarm\runtime\win32_job.py`
  - **具体实现要点与边界处理**：
    - `server_main.py` 启动时使用 `socket.bind(("127.0.0.1", 0))` 获取实际空闲端口并立即将监听 socket 交给 `uvicorn.Server`（强制 `workers=1`、`access_log=False`），彻底消除 TOCTOU 竞态；
    - 启动即从 `stdin` 读取单行秘密握手 JSON `{"token": "<32B_hex>", "parent_pid": <int>}`（超时 10s 未收到即报错退出），校验非空后向 `stdout` 刷出 `READY {"port": <port>, "pid": <pid>}\n`；
    - Windows 下通过 `ctypes` 调用 `kernel32.dll` (`CreateJobObjectW` + `SetInformationJobObject(JobObjectExtendedLimitInformation, JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE)`) 将自身进程及后续所有子进程（`git`/`pytest`/`stdio MCP`）纳入 Job Object；同时启动守护线程阻塞读取 `stdin`，一旦检测到 `stdin` EOF 或 `parent_pid` 退出即触发优雅停机与进程清理。
  - **防敷衍红线**：禁止通过环境变量 `DEV_SWARM_TOKEN` 或命令行参数传递密钥；禁止先探测端口再关闭 socket 重启 uvicorn；禁止使用 `win32-job` 等 Node 原生 C++ 扩展。
  - **可执行硬验收标准**：运行集成测试脚本启动 `server_main.py` 并经 `stdin` 发握手、读取 `READY` 行请求 `/api/v1/health`，随后强杀父测试进程，1 秒内验证 Python 及测试派生子进程均已退出（无进程残留）。

- [ ] **P1-02 Electron 主进程 Sidecar 托管、IPC 桥与随机 Bearer 鉴权**
  - **依赖步骤**：`P1-01`
  - **精确文件路径**：`E:\vscode\dev-swarm-desktop\apps\desktop\electron\main.ts`、`E:\vscode\dev-swarm-desktop\apps\desktop\electron\sidecar.ts`、`E:\vscode\dev-swarm-desktop\apps\desktop\electron\preload.ts`
  - **具体实现要点与边界处理**：
    - 主进程生成 32 字节随机 `token`，以 `windowsHide: true` 与 `stdio: ['pipe', 'pipe', 'pipe']` 派生 Python Sidecar，写完握手 JSON 后**保持 `stdin` 开启**；
    - 解析 `stdout` `READY` JSON 后将 `{ baseUrl, token }` 仅通过受控 `preload` (`contextIsolation: true`, `nodeIntegration: false`) 暴露给渲染进程；
    - 实现 Sidecar 异常退出自动重启（带退避限制，5 分钟内超过 3 次崩溃则弹窗显示 `sidecar-crash.log` 诊断入口）；窗口关闭前发送优雅停机信号并等待子进程退出。
  - **防敷衍红线**：禁止开启 `nodeIntegration: true` 或关闭 `contextIsolation`；禁止将 `token` 写入本地磁盘明文文件。
  - **可执行硬验收标准**：`npm --prefix apps/desktop run dev` 启动 Electron，主窗口打开后控制台确认拿到 `READY` 端口且请求 `/api/v1/health` 返回 `200 OK`；不带 `Authorization: Bearer` 请求 `/api/v1/projects` 返回 `401`。

- [ ] **P1-03 桌面端自定义 36px 标题栏、原生目录选择与 Windows 剪贴板贴图桥**
  - **依赖步骤**：`P1-02`
  - **精确文件路径**：`E:\vscode\dev-swarm-desktop\apps\desktop\electron\ipc_handlers.ts`、`E:\vscode\dev-swarm-desktop\apps\desktop\src\components\shell\TitleBar.tsx`
  - **具体实现要点与边界处理**：
    - 配置 `titleBarStyle: 'hidden'` + `titleBarOverlay`（Windows 原生 `- □ ×` 控件留白适配 Light/Dark 主题），构建 `36px` 紧凑顶栏展示当前项目/分支与后端引擎连通灯；
    - 实现主进程 IPC：`dialog:pickDirectory`（`openDirectory`）、`shell:openInExplorer`、`shell:openInTerminal`、`clipboard:readImageAsPng`（当网页 `paste` 读取 `CF_DIB` 截图为空时，主进程用 `clipboard.readImage().toPNG()` 无损兜底返回 `Uint8Array`）；
    - 持久化窗口尺寸、位置与最大化状态至 `%LOCALAPPDATA%\DevSwarmDesktop\config\window_state.json`（多显示器拔插坐标越界自动归位主屏）。
  - **防敷衍红线**：禁止抽屉打开时遮挡右上角 `- □ ×` 窗口按钮；禁止跳过多屏越界坐标保护。
  - **可执行硬验收标准**：人工/脚本验证：(1) 选文件夹弹窗返回真实路径；(2) 使用 Windows 截图工具 `Win+Shift+S` 复制截图后触发 `clipboard:readImageAsPng` 返回有效 PNG 字节流（`> 0` bytes）；(3) 关闭重开窗口位置还原。

- [ ] **P1-04 FastAPI 鉴权中间件与一次性短效 WebSocket Ticket 机制**
  - **依赖步骤**：`P1-01`
  - **精确文件路径**：`E:\vscode\dev-swarm-desktop\backend\dev_swarm\api\auth.py`、`E:\vscode\dev-swarm-desktop\backend\dev_swarm\api\app.py`、`E:\vscode\dev-swarm-desktop\backend\dev_swarm\api\ws.py`
  - **具体实现要点与边界处理**：
    - 所有 `/api/v1/*`（除 `/api/v1/health`）强制校验 `Authorization: Bearer <stdin_token>`（使用 `hmac.compare_digest`）；
    - 实现 `POST /api/v1/auth/ws-ticket`：签发一次性随机 Ticket（内存表存储，TTL `30s`，`/ws/events?ticket=...` 校验通过后立即消费作废）；
    - 实现 `EventBus`（全局单调递增 `seq`、长度 `2000` 的内存环形缓冲区、订阅分发）；重连携带 `since_seq` 时若在环形窗内则补推增量，否则发送 `{ type: "sync.snapshot_required" }` 触发前端调用 `GET /api/v1/sessions/{id}/snapshot`。
  - **防敷衍红线**：禁止 `ws-ticket` 可重复使用或永不过期；禁止在 `/ws/events` 中放行无票据连接；禁止将高频 `llm.delta` 写入 SQLite。
  - **可执行硬验收标准**：`pytest` 测试：(1) 同一 ticket 第二次连接 `/ws/events` 被 `4001/403` 拒绝；(2) 超过 30s 过期 ticket 被拒绝；(3) 环形缓冲溢出后发送 `sync.snapshot_required`。

- [ ] **P1-05 独立本地数据目录规范化与配置存储 (`AppPaths` & `ConfigStore`)**
  - **依赖步骤**：`P0-04`
  - **精确文件路径**：`E:\vscode\dev-swarm-desktop\backend\dev_swarm\storage\paths.py`、`E:\vscode\dev-swarm-desktop\backend\dev_swarm\storage\config_store.py`
  - **具体实现要点与边界处理**：
    - `AppPaths` 默认根路径为 `%LOCALAPPDATA%\DevSwarmDesktop\`，优先读取环境变量 `DEV_SWARM_HOME`（测试/便携模式完全隔离）；自动创建 `config/`、`db/`、`skills/`、`attachments/`、`wt/`、`snapshots/`、`cache/`、`logs/`；
    - `ConfigStore` 原子写入（写临时文件 + `os.replace`）管理 `settings.json`、`providers.json`、`role_profiles.json`、`search.json`、`mcp_servers.json`、`team_presets.json`；
    - 日志模块配置正则脱敏 Filter，强制对 `sk-*`、`Bearer *`、`AIza*` 等密钥前缀打码后写入 `logs/backend.log`。
  - **防敷衍红线**：禁止直接向 `~/.hermes/` 或 `%APPDATA%\Claude\` 写入任何文件；禁止非原子直写配置文件导致断电损坏。
  - **可执行硬验收标准**：在临时 `DEV_SWARM_HOME` 下执行并发写入测试与日志脱敏测试，`backend.log` 中严禁出现任何完整测试密钥原文。

- [ ] **P1-06 Windows DPAPI 凭据保险库（覆盖 Providers / Search / MCP Env）**
  - **依赖步骤**：`P1-05`
  - **精确文件路径**：`E:\vscode\dev-swarm-desktop\backend\dev_swarm\providers\vault.py`
  - **具体实现要点与边界处理**：
    - 定义 `SecretVault` 抽象协议与两个实现：`DpapiVault`（生产环境，通过 `ctypes` 调用 `crypt32.dll` `CryptProtectData` / `CryptUnprotectData` 传入 `CRYPTPROTECT_UI_FORBIDDEN = 0x01` 并及时调用 `LocalFree` 释放非托管内存）与 `MemoryVault`（单测/非 Windows CI）；
    - 将密文索引持久化为 `config/secrets.dpapi`（原子替换）；统一托管三类凭据引用：`cred:provider:<id>`、`cred:search:<id>`、`cred:mcp:<server_id>:<env_key>`；
    - 提供脱敏辅助函数 `mask_secret(val)` 供所有 REST 响应调用，前端永远只拿到 `has_secret: bool` 与 `secret_preview: "sk-****1234"`。
  - **防敷衍红线**：禁止省略 `CRYPTPROTECT_UI_FORBIDDEN` 标志；禁止遗漏 `LocalFree` 造成内存泄漏；禁止任意 JSON 配置文件或接口响应出现明文 Key。
  - **可执行硬验收标准**：在真实 Windows Python 环境下运行 `test_vault.py`：加密 -> 重建 `DpapiVault` 实例解密还原原文 -> 检查磁盘 `secrets.dpapi` 不含明文子串 -> 验证 `GET /api/v1/providers` 不含明文 Key。

- [ ] **P1-07 本地多模态附件落盘与安全清理（`AttachmentStore`）**
  - **依赖步骤**：`P1-05`
  - **精确文件路径**：`E:\vscode\dev-swarm-desktop\backend\dev_swarm\storage\attachments.py`、`E:\vscode\dev-swarm-desktop\backend\dev_swarm\api\attachments.py`
  - **具体实现要点与边界处理**：
    - 实现 `POST /api/v1/projects/{project_id}/attachments` 与 `GET /api/v1/attachments/{attachment_id}`（仅允许白名单扩展名与魔数校验：`image/png`、`image/jpeg`、`image/webp`、`image/gif`，拒绝 SVG 防 XSS，单图限制 `<= 15MB`）；
    - 按 `attachments/<session_id>/<att_id>.<ext>` 落盘，支持删除 `SwarmSession` 时同步清理对应附件目录，避免 SQLite 被 Base64 撑爆。
  - **防敷衍红线**：禁止将图片 Base64 直接塞进 SQLite `chat_turns`/`board_messages` 表；禁止仅靠文件后缀而不校验二进制魔数。
  - **可执行硬验收标准**：`pytest` 上传伪装成 `.png` 的 SVG/HTML 文本返回 `400`；上传真实 PNG 落盘成功并可通过带鉴权的 `GET` 读取，删除会话后目录被清理。

---

### Phase 2：5 级分层 DB、多会话隔离、Worktree 与两级 Merge Queue（`P2-01` ~ `P2-07`）

- [ ] **P2-01 5 级分层 SQLite Schema 与版本化迁移器**
  - **依赖步骤**：`P1-05`
  - **精确文件路径**：`E:\vscode\dev-swarm-desktop\backend\dev_swarm\core\db.py`、`E:\vscode\dev-swarm-desktop\backend\dev_swarm\core\migrations.py`
  - **具体实现要点与边界处理**：
    - 按 `02` 号文档 DDL 与本施工书补充，落地全套 **20 张表**：`schema_migrations`、`projects`、`swarm_sessions`、`runs`、`waves`、`cards`、`chat_turns`（统一替代 `session_messages`）、`board_messages`、`child_runs`、`context_anchors`（含 `workspace_key` 复合唯一索引 `idx_anchors_dedup`）、`working_memory_items`、`evidence_records`、`tool_execution_logs`、`session_references`、`workspace_locks`、`merge_queue`、`cost_ledger`、`friction_signals`、`evolution_proposals`、`evolution_snapshots`；
    - 保留 `try_claim_wave_advance`、`reconcile_interrupted_on_startup`（启动时同步释放遗留 `workspace_locks` 并将中断卡片置 `interrupted`）、`check_stalled_cards`、`compute_card_counts`、`enrich_run_live_state`。
  - **防敷衍红线**：禁止任何表查询（`list_runs`/`list_cards`/`list_messages`/`list_turns`/`list_memory`）允许不带 `session_id` 的跨会话默认查询；`idx_anchors_dedup` 必须包含 `workspace_key`。
  - **可执行硬验收标准**：`pytest` 验证冷启动建表、幂等重复迁移、两张同会话不同 `workspace_key` 卡片读写同文件路径互不覆盖 `context_anchors`。

- [ ] **P2-02 异步 FastAPI 单写者队列与无锁隔离（Async DB Bridge）**
  - **依赖步骤**：`P2-01`
  - **精确文件路径**：`E:\vscode\dev-swarm-desktop\backend\dev_swarm\core\db_async.py`
  - **具体实现要点与边界处理**：
    - 封装 `AsyncSwarmDB`：所有写操作进入单线程 `ThreadPoolExecutor(max_workers=1)` + `BEGIN IMMEDIATE` 事务（经 `await asyncio.to_thread`），读操作使用 WAL 并发短连接池（只读事务不阻塞写）；
    - 建立静态/运行期检查守则：**严禁在 `tx()` 上下文中调用任何 `await`/HTTP/LLM/`subprocess`**，违者直接抛异常。
  - **防敷衍红线**：禁止在 FastAPI async 路由中直接同步阻塞调用耗时操作或持写锁跨 `await`。
  - **可执行硬验收标准**：编写并发压力测试：8 个协程并发写 `board_messages` + `tool_execution_logs` 同时前端连续读 `snapshot`，1000 次操作零 `sqlite3.OperationalError: database is locked`，事件循环延迟 `< 20ms`。

- [ ] **P2-03 项目管理（Projects）与 Git / Plain 目录探测 API**
  - **依赖步骤**：`P2-02`
  - **精确文件路径**：`E:\vscode\dev-swarm-desktop\backend\dev_swarm\core\project_manager.py`、`E:\vscode\dev-swarm-desktop\backend\dev_swarm\api\projects.py`
  - **具体实现要点与边界处理**：
    - 实现 `GET/POST/DELETE /api/v1/projects`、`GET /api/v1/projects/{id}/git-status`；
    - 添加本地文件夹时规范化路径（Windows 盘符大小写归一化），自动探测 `.git` 判定 `vcs_type`（`git` vs `plain`）、识别当前分支与 `main`/`master` 默认基线分支、工作区脏状态与 `AGENTS.md`/`CLAUDE.md` SHA256；
    - 对不存在路径、无权限目录、空 Git 仓库（无任何 commit 的 `HEAD`）给出明确结构化错误码与引导提示。
  - **防敷衍红线**：禁止删除项目记录时删除用户磁盘源码；空 Git 仓库（unborn HEAD）不得直接崩溃。
  - **可执行硬验收标准**：`pytest` 分别测试：(1) 正常 Git 仓（含 dirty 文件）；(2) 刚 `git init` 尚未 commit 的空仓；(3) 普通非 Git 文件夹；(4) 不存在路径返回 `400`。

- [ ] **P2-04 Windows 安全 Git Worktree 管理器（短路径 + Junction 安全剥离）**
  - **依赖步骤**：`P2-03`
  - **精确文件路径**：`E:\vscode\dev-swarm-desktop\backend\dev_swarm\runtime\worktree_manager.py`
  - **具体实现要点与边界处理**：
    - 在 `%LOCALAPPDATA%\DevSwarmDesktop\wt\<proj_8hex>\<sess_8hex>` 创建会话隔离 Worktree（分支 `swarm/<sess_short>`）及可选卡片级子 Worktree `<sess_8hex>_<card_6hex>`（分支 `swarm/<sess_short>/<card_id>`）；
    - **所有 `git` 命令强制带 `-c core.longpaths=true`**（不改用户全局 `.git/config`）；
    - **依赖复用安全策略**：首选通过子进程环境变量注入 `NODE_PATH` / `VIRTUAL_ENV` 只读引用主仓依赖；若显式启用 Junction 兜底，严禁向 Junction 写入依赖，且在删除/清理 Worktree 前必须：(1) 调用 `cleanup_worktree_processes()` 终止该 Worktree 关联 PID 树；(2) 遍历扫描 `FILE_ATTRIBUTE_REPARSE_POINT` / `os.path.isjunction`，**用 `os.rmdir()` 逐个剥离 Junction 本身后再执行 `git worktree remove --force`**，绝不递归删除主仓 `node_modules`/`.venv`。
  - **防敷衍红线**：禁止将 Worktree 建在项目深层目录；禁止未剥离 Junction 就调用 `shutil.rmtree`；禁止在主工作目录 `projects.root_path` 上切换分支。
  - **可执行硬验收标准**：在 Windows 真实创建带 `node_modules`（含内部测试文件）的主仓与 Worktree（含 Junction 场景）并锁起一个测试子进程，调用 `WorktreeManager.remove_worktree()` 后：(1) 子进程被清理；(2) Worktree 目录彻底删除；(3) 主仓 `node_modules` 内测试文件完好无损。

- [ ] **P2-05 多 SwarmSession 管理、并发锁（`LockManager`）与非 Git 增量快照**
  - **依赖步骤**：`P2-04`
  - **精确文件路径**：`E:\vscode\dev-swarm-desktop\backend\dev_swarm\core\lock_manager.py`、`E:\vscode\dev-swarm-desktop\backend\dev_swarm\core\snapshot_backup.py`、`E:\vscode\dev-swarm-desktop\backend\dev_swarm\api\sessions.py`
  - **具体实现要点与边界处理**：
    - 实现 `GET/POST /api/v1/projects/{project_id}/sessions`、`GET/PATCH/DELETE /api/v1/sessions/{id}`、`GET /api/v1/sessions/{id}/snapshot`；
    - 落地并发兼容性矩阵：`readonly_head` 无限并行；`isolated_worktree` 多写并行（并在 `lock_contract` 时检测跨会话 `ownership` 重叠发出软告警）；非 Git `direct_workspace` 强制 `project_exclusive_write` 互斥锁，且每 Wave 启动前备份目标文件至 `snapshots/<proj_8hex>/<sess_8hex>/wave_<n>/` 支持一键回滚。
  - **防敷衍红线**：禁止非 Git 仓库同时开启两个未加锁的 `direct_workspace` 写会话；禁止删除会话时遗留活跃锁或未清理的 Worktree。
  - **可执行硬验收标准**：`pytest` 验证非 Git 同项目开第 2 个写会话被 `409 Conflict` 拦截（提示只读或排队），Wave 写前备份可完整还原被修改文件。

- [ ] **P2-06 两级串行 Merge Queue（`card_to_session` & `session_to_base`）与陈旧传播**
  - **依赖步骤**：`P2-04`、`P2-05`
  - **精确文件路径**：`E:\vscode\dev-swarm-desktop\backend\dev_swarm\core\merge_queue.py`、`E:\vscode\dev-swarm-desktop\backend\dev_swarm\api\merges.py`
  - **具体实现要点与边界处理**：
    - 升级 `merge_queue.py` 支持 Level 1（`card_to_session`）与 Level 2（`session_to_base`）；
    - Level 2 使用项目专用 `_merge_staging` Worktree 获取项目级 `merge_queue` 锁执行 `rebase base_branch`，**绝不切换用户主工作目录分支**；
    - 只要 `base_branch` 在开发期间前进过（`session.base_commit_sha != current_base_head`），Rebase 后强制重跑 `dod_commands` 验证门禁；
    - Rebase 冲突时 `git -c core.longpaths=true rebase --abort`、标为 `conflict` 并释放队列锁（不阻塞其他会话）；提供 **`POST /api/v1/merges/{merge_id}/notify-architect`** 闭环语义：收集冲突文件清单与 Git 冲突上下文，自动唤醒原 `SwarmSession` 总控 Architect 并在该会话独立 Worktree 内派发冲突修复卡片执行 `rebase` 解决与重测后重新入队；
    - 合并成功后扫描同项目其余活跃会话的 `context_anchors`，凡命中变更文件的锚点一律标 `stale` 并广播 `context.stale.detected`；主目录若处于 `base_branch` 且有未提交脏改动，拒绝覆盖合并并给出安全提示。
  - **防敷衍红线**：禁止跳过 Rebase 后验证门禁直接 `--ff-only`；禁止在用户主目录有未提交草稿时强制 `reset` 或覆盖；禁止「通知 Architect 解决冲突」按钮只发一条纯聊天文本而不带冲突文件列表与重入队路径。
  - **可执行硬验收标准**：在真实临时 Git 仓库构造 2 个并发 `SwarmSession`（Session A 先合入修改 `a.py`，Session B 已读过 `a.py` 并修改 `b.py`）：Session A 合入后验证 Session B 的 `a.py` 锚点自动变 `stale`；Session B 合入时触发重跑 `dod_commands` 后成功快进；另构造同文件冲突验证 `notify-architect` 接口成功向原会话投递带冲突文件列表的唤醒事件。

- [ ] **P2-07 会话 Fork、显式跨会话只读引用与全量 Snapshot 接口**
  - **依赖步骤**：`P2-05`
  - **精确文件路径**：`E:\vscode\dev-swarm-desktop\backend\dev_swarm\core\session_fork.py`、`E:\vscode\dev-swarm-desktop\backend\dev_swarm\api\sessions.py`
  - **具体实现要点与边界处理**：
    - 实现 `POST /api/v1/sessions/{id}/fork`（支持 `from_turn_id` 或 `from_wave` 检查点）：仅复制该检查点之前的 `Pinned Facts` / `Active Decisions` / `Open Questions`，创建新干净 `SwarmSession` 与新 Worktree 分支，并对继承的 `context_anchors` 立即重算最新文件哈希（变动项直接标 `stale`）；
    - 实现 `POST/GET /api/v1/sessions/{id}/references`：凝固生成 `<external_session_reference>` 只读摘要快照，源文件变动自动将引用标 `stale`；
    - 完善 `GET /api/v1/sessions/{id}/snapshot` 返回前后端校准所需的完整会话聚合视图。
  - **防敷衍红线**：禁止 Fork 时把旧会话走偏的 `chat_turns` 全量复制过去；禁止跨会话未授权隐式读取其他会话消息。
  - **可执行硬验收标准**：`pytest` 验证 Fork 后新会话 `chat_turns` 为干净起点、仅继承检查点前的 `Pinned Facts`，且若基线文件在此期间被修改，新会话中对应锚点立即呈 `stale`。

---

### Phase 3：统一 7 角色档案、`AgentRuntime`、10 个原子工具、`ToolSandbox` 与 5 层防幻觉（`P3-01` ~ `P3-09`）

- [ ] **P3-01 统一 7 角色档案配置中心（`architect` 为 #1 号档案）与 Team Preset 团队预设**
  - **依赖步骤**：`P0-04`、`P1-05`
  - **精确文件路径**：`E:\vscode\dev-swarm-desktop\backend\dev_swarm\roles\profiles.py`、`E:\vscode\dev-swarm-desktop\backend\dev_swarm\api\roles.py`
  - **具体实现要点与边界处理**：
    - 将 `architect` 作为 #1 号档案与 `researcher`/`frontend`/`backend`/`security`/`docs`/`verifier` 纳入统一 `RoleProfile` 模型：`provider_id`, `model`, `reasoning_effort` (`low|medium|high`), `max_concurrent`, `timeout_seconds`, `max_turns`, `skill_budget_chars` (默认 `48_000`), `tool_overrides`, `mcp_server_ids`, `custom_instructions`；
    - 强制保留静态安全红线字段（如 `architect` 禁写、`researcher`/`security` 禁写、不可在 `role_profiles.json` 中被覆写突破）；
    - 内置 3 套 `TeamPreset`（「全栈标准均衡队」「旗舰高精度审校队」「只读安全审计队」）并支持 `GET/POST/PUT /api/v1/roles` 与 `/api/v1/team-presets/apply`。
  - **防敷衍红线**：禁止保留 Hermes `auxiliary.dev_swarm_*` 映射；禁止允许通过接口把 `researcher`/`security`/`architect` 的写文件权限打开。
  - **可执行硬验收标准**：`pytest` 校验对 `PUT /api/v1/roles/security` 尝试开启 `write_file` 返回 `400/403`；调用 `apply` 预设后 7 个档案全部原子更新并持久化。

- [ ] **P3-02 多模型供应商网关（`LLMGateway`：三大原生协议 + 连接测试 + Fallback）**
  - **依赖步骤**：`P1-06`
  - **精确文件路径**：`E:\vscode\dev-swarm-desktop\backend\dev_swarm\providers\gateway.py`、`E:\vscode\dev-swarm-desktop\backend\dev_swarm\providers\adapters\openai_compat.py`、`E:\vscode\dev-swarm-desktop\backend\dev_swarm\providers\adapters\anthropic_adapter.py`、`E:\vscode\dev-swarm-desktop\backend\dev_swarm\providers\adapters\gemini_adapter.py`、`E:\vscode\dev-swarm-desktop\backend\dev_swarm\api\providers.py`
  - **具体实现要点与边界处理**：
    - 统一异步流式输出接口 `stream_chat(messages, tools, model_cfg)` -> `AsyncIterator[NormalizedChunk]`（统一 text delta、tool_call 增量拼接、reasoning_content、multimodal image block、精确 `NormalizedUsage` + 缓存 token 统计）；
    - 支持 `429`/`5xx`/网络超时指数退避重试，达到重试上限自动切换至配置的 `fallback_provider_id + fallback_model` 并发射提示事件；
    - 实现 `GET/POST/PUT/DELETE /api/v1/providers`、`POST /api/v1/providers/{id}/test`（发真实 `max_tokens=1` 最小探针并返回延迟 ms 与真实 HTTP 错误码）、`GET /api/v1/providers/{id}/models`。
  - **防敷衍红线**：禁止引入 `litellm`；禁止连接测试假返回 `ok: true` 而不发真实网络请求；禁止丢失流式分片 tool_call 参数拼接边界。
  - **可执行硬验收标准**：使用 `respx`/`httpx.MockTransport`（模拟 OpenAI SSE 流式 tool_call 分片、Anthropic content_block_delta、Gemini 429 自动降级备用模型）通过全量单测，并手工接入真实 API Key 验证 `/test` 返回真实延迟与模型列表。

- [ ] **P3-03 `AgentRuntime` 抽象实现与 `LocalWorkerLoop`（实时图文 `steer` + 长循环防溢出）**
  - **依赖步骤**：`P1-04`、`P2-02`、`P3-01`、`P3-02`
  - **精确文件路径**：`E:\vscode\dev-swarm-desktop\backend\dev_swarm\runtime\interfaces.py`、`E:\vscode\dev-swarm-desktop\backend\dev_swarm\runtime\agent_runtime.py`、`E:\vscode\dev-swarm-desktop\backend\dev_swarm\runtime\worker_loop.py`
  - **具体实现要点与边界处理**：
    - 严格按 `01 §4.2` 实现 `LocalAgentRuntime`：维护每个运行中 Worker 的独立 `asyncio.Task` 与 `steer_queue: asyncio.Queue[SteerPayload]`；
    - **实时图文 `steer`**：每轮 LLM 调用前非阻塞排空 `steer_queue`，将用户在 `CardDetailDrawer` / `MembersTab` 发送的文本与图片 `AttachmentRef` 直接插入对话消息数组；
    - **长循环（`max_turns=40`）上下文滑窗保护**：当估算 token 达到模型窗口 `80%` 时，确定性裁剪早期冗长工具输出为 `[Archived output -> ev-xxxx]` 占位符，**严格保留** `System Context + Card Header + Contract + Pinned Facts/Decisions + 最近 N 轮 + 最新 diff/报错`；
    - 任务超时/取消时触发 `cleanup_worktree_processes()`，结构化回调 `Orchestrator.on_worker_finished(...)`。
  - **防敷衍红线**：禁止忽略图片 `AttachmentRef` 只传文本；禁止 Worker 死循环超过 `max_turns` 不熔断；禁止在持有 DB 锁时 `await stream_chat`。
  - **可执行硬验收标准**：`pytest` 模拟：(1) Worker 运行第 2 轮时注入含图片 `steer_worker()`，断言第 3 轮 LLM 请求包含该图片 block；(2) 构造 35 轮大输出工具调用，断言未超上下文窗口且核心 Contract 未被裁剪。

- [ ] **P3-04 总控 `ControllerLoop`、Anti-Fabrication 证据核验与全量 35+ 核心编排回归迁移**
  - **依赖步骤**：`P3-03`、`P0-05`
  - **精确文件路径**：`E:\vscode\dev-swarm-desktop\backend\dev_swarm\runtime\controller_loop.py`、`E:\vscode\dev-swarm-desktop\backend\dev_swarm\core\orchestrator.py`、`E:\vscode\dev-swarm-desktop\backend\tests\test_orchestrator_legacy_parity.py`
  - **具体实现要点与边界处理**：
    - 改造 `DevSwarmOrchestrator` 彻底脱离 `ctx`，由 `ControllerLoop` 驱动总控（Architect #1 档案）在 `SwarmSession` 内的多轮 Tool-Calling（支持 `/swarm`、`/audit`、`/goal` 快捷指令解析）；
    - 实现 **Anti-Fabrication Gate**：总控生成最终回复前，提取回复中引用的文件路径与 `ev-*` 编号，对照当前会话 `context_anchors` 与 `evidence_records` 核验；若引用未实测的文件/通过数，自动附加警告或要求总控补调 `researcher`/`devswarm_status` 核实；
    - 对话结束将完整 `chat_turns` 写入 SQLite，并更新会话 Token 水位与 `cost_ledger`；
    - 完成 `test_orchestrator_legacy_parity.py`：将原 [tests/test_dev_swarm.py](file:///E:/vscode/hermes-dev-swarm/tests/test_dev_swarm.py) 的 **35+ 核心编排用例**（DAG `depends_on` 拓扑推波、CAS `try_claim_wave_advance`、`collab`/`audit`/`goal` 三模式、Architect Read Cap、成本/打回熔断、中断恢复）全部迁移到 `FakeAgentRuntime` 上跑通。
  - **防敷衍红线**：禁止在总控响应流阻塞时丢弃子成员并发完成唤醒信号（Wave settled 信号需进 session 队列顺序接续）；禁止恢复 `批准开干` 阻塞门禁；禁止删减原有 35+ 核心编排回归场景。
  - **可执行硬验收标准**：`pytest E:\vscode\dev-swarm-desktop\backend\tests\test_orchestrator_legacy_parity.py -v` **35+ 用例 100% 通过**；同时验证流式 `llm.delta` 仅进环形缓冲、总控编造 `ev-fake999` 被核验门禁拦截。

- [ ] **P3-05 联网搜索路由（`WebSearchRouter`）与内置兜底抓取**
  - **依赖步骤**：`P1-06`、`P3-01`
  - **精确文件路径**：`E:\vscode\dev-swarm-desktop\backend\dev_swarm\integrations\web_search.py`、`E:\vscode\dev-swarm-desktop\backend\dev_swarm\api\search.py`
  - **具体实现要点与边界处理**：
    - 统一 `search(query, max_results)` 与 `fetch_url(url, format="markdown")` 接口；
    - 实现适配器：`Tavily`、`Brave Search`、`Exa`、`Firecrawl`、以及 **Builtin 免费兜底（DuckDuckGo HTML + `httpx` + `trafilatura` 正文提取）**；
    - 支持按配置优先级自动主备降级（如 Tavily 429/超时自动回退 Brave 或 Builtin），并遵循角色权限矩阵控制（`verifier` 默认关，可按需开启）；暴露 `/api/v1/search/sources` 与 `/test` 接口。
  - **防敷衍红线**：禁止写死只支持有 Key 搜索而无零配置兜底；禁止抓回原始 2MB HTML 塞爆上下文（必须正文提取并按字符上限截断）。
  - **可执行硬验收标准**：`pytest` 模拟主搜索源超时自动降级到备用源并返回结构化 `SearchResult[]`；联网/mock 验证 `fetch_url` 能清洗 HTML 并截断至预算内。

- [ ] **P3-06 极简 10 个私有工程原子工具集实现（含 `delete_file` 与 `activity_kind` 映射）**
  - **依赖步骤**：`P2-04`、`P3-05`
  - **精确文件路径**：`E:\vscode\dev-swarm-desktop\backend\dev_swarm\tools\builtin_tools.py`、`E:\vscode\dev-swarm-desktop\backend\dev_swarm\tools\swarm_tools.py`
  - **具体实现要点与边界处理**：
    - 严格实现收敛的私有工程原子工具集（并精确绑定 `activity_kind` 到 `tool.started` 事件）：
      1. `read_file(path, start_line?, end_line?)`（`reading`，Python 原生读，带行号与二进制检测，自动写 `context_anchors`）
      2. `write_file(path, content)`（`writing`，原子写，受 `ownership` 与 `stale` 门禁约束）
      3. `edit_file(path, target, replacement)`（`writing`，精确替换 + 多匹配报错，受 `ownership` 与 `stale` 约束）
      4. `delete_file(path)`（`writing`，仅限 `frontend`/`backend` 删除废弃文件，强制受 `Path Containment`、`ownership` 与 `stale` 门禁约束，严禁删除目录）
      5. `list_dir(path, max_depth?)`（`reading`，忽略 `.git`/`node_modules`/`.venv`）
      6. `search_code(query, path?, glob?)`（`searching`，优先调用随包/系统 `rg`，缺失时无缝降级 Python `re`）
      7. `run_command(command, timeout_sec?)`（`running_cmd`，绑定 `worktree_path`、Win32 Job Object 托管、写 `evidence_records` 返回 `ev-*`）
      8. `git_inspect(op, args?)`（`reading`，只读 `status/diff/log/rev-parse`，强制 `-c core.longpaths=true`）
      9. `web_search` / `web_fetch`（`searching`，对接 `WebSearchRouter`）
      10. `devswarm_pin_memory` & `devswarm_submit_card_result` + 总控编排工具（`devswarm_init_run`/`lock_contract`/`dispatch_wave`/`advance`/`card_update`/`post_message`/`status`）。
  - **防敷衍红线**：禁止暴露无限制 `delete_tree` 或主工作区写工具；禁止 `delete_file` 绕过 `ownership`/`stale` 检查；禁止 `read_file` 读取二进制文件崩掉；禁止 `run_command` 失控挂起。
  - **可执行硬验收标准**：`pytest` 逐一验证全部原子工具在 Windows 路径（含中文/空格路径）、`delete_file` 越界拒绝、二进制文件拒绝、超时强杀进程树下的真实表现及 `tool.started` 携带正确 `activity_kind`。

- [ ] **P3-07 角色最小权限工具沙箱（`ToolSandbox` 4 道硬防线）**
  - **依赖步骤**：`P3-01`、`P3-06`
  - **精确文件路径**：`E:\vscode\dev-swarm-desktop\backend\dev_swarm\runtime\tool_sandbox.py`
  - **具体实现要点与边界处理**：
    - **防线 1（角色工具白名单硬裁切）**：LLM 请求前按 `RoleProfile` + 安全红线构建 `tools` Schema，`architect`/`researcher`/`security` 物理上拿不到任何写/删工具声明；
    - **防线 2（Canonical Path Containment）**：`Path(workspace_root, target).resolve(strict=False).is_relative_to(workspace_root_resolved)`，严防 `../`、Windows 盘符切换与 Junction 逃逸；
    - **防线 3（`card.ownership` & `Write-Before-Fresh-Read`）**：`write_file`/`edit_file`/`delete_file` 必须命中 `card.ownership` glob，且对已存在文件查询 `(session_id, workspace_key, rel_path)` 锚点——若为 `stale` 则硬拦截并提示先 `read_file` 重锚；
    - **防线 4（危险命令拦截 + 后置变更重扫）**：`run_command` 前置走 `is_destructive_command`，执行完毕后立即触发工作区变更扫描（`git status --porcelain` / mtime-size），将变更文件锚点刷新或标 `stale` 并推送 WS 事件；同时保留 `Architect Read Cap (<=3)`。
  - **防敷衍红线**：禁止只靠 System Prompt 嘱咐模型“不要改别的文件”；所有拦截必须返回结构化工具错误并记入 `tool_execution_logs(status='blocked')`。
  - **可执行硬验收标准**：`pytest` 红队用例：(1) `frontend` 试图 `write_file("../../outside.txt")`、`delete_file("backend/app.py")` 或写非 ownership 路径被硬拒；(2) 文件外部变更后直接 `write_file`/`edit_file`/`delete_file` 被拦截，重调 `read_file` 后放行；(3) `run_command("echo x > foo.py")` 后 `foo.py` 锚点立即重扫更新。

- [ ] **P3-08 5 层防幻觉基础服务（FS Watcher + 锚点刷新 + 零 LLM 确定性压缩）**
  - **依赖步骤**：`P2-01`、`P3-07`
  - **精确文件路径**：`E:\vscode\dev-swarm-desktop\backend\dev_swarm\runtime\grounding_service.py`、`E:\vscode\dev-swarm-desktop\backend\dev_swarm\runtime\memory_compactor.py`
  - **具体实现要点与边界处理**：
    - 使用 `watchfiles` 对活跃项目/Worktree 目录启用防抖监听（排除 `.git`/`node_modules`/`.venv`/`dist`），外部修改/删除即时标 `stale`/`missing` 并推送 `context.stale.detected` + `context.health.updated`；
    - 实现 Pre-LLM Turn 轻量对账（优先 `stat(mtime, size)`，仅变化时算 SHA256）；
    - 实现 `GET /api/v1/sessions/{id}/grounding`、`POST /reground`、`GET/POST/PATCH /memory`；
    - 实现 `memory_compactor.py`：**零 LLM 二次摘要**，超预算时仅折叠早期 `chat_turns`（`is_compacted=1`）为机械索引，确定性置顶组装 `Active Decisions` + `Fresh/Stale Pinned Facts` + `Open Questions` + `Evidence Ledger`。
  - **防敷衍红线**：禁止对整个仓库全量扫描算 SHA256（仅针对已锚定文件增量校验）；禁止在压缩期调用 LLM 重写工作记忆。
  - **可执行硬验收标准**：`pytest` 测试：(1) 外部修改已锚定文件 500ms 内 `grounding` 变 `stale`；(2) 对话超过 40 轮触发折叠时，断言未发任何额外 LLM 摘要请求且 `Active Decisions` 逐字原样保留。

- [ ] **P3-09 Evidence Gate 硬核验与 Verifier 白纸独立验收流**
  - **依赖步骤**：`P3-06`、`P3-08`
  - **精确文件路径**：`E:\vscode\dev-swarm-desktop\backend\dev_swarm\core\evidence_gate.py`、`E:\vscode\dev-swarm-desktop\backend\dev_swarm\core\orchestrator.py`
  - **具体实现要点与边界处理**：
    - Worker 调用 `devswarm_submit_card_result` 时强制运行 4 项硬核验：(1) `evidence_ids` 真实存在于当前 `(card_id, attempt)` 的 `evidence_records`；(2) `git diff --name-only` 与 `ownership` 一致性核对；(3) 时序新鲜度校验（测试 `evidence_records.created_at >= last_write_ts` 且 `exit_code == 0`）；(4) 若配了 `dod_commands`，检查全部命令均已有成功实测记录；不通过则退回 Worker 补交并标 `evidence_status='missing'|'stale'`；
    - 启动 `verifier` 时强制构造**白纸上下文**（屏蔽开发者过程辩解对话，只给 Contract + Ownership + 真实 Git Diff + DoD + `verifier` 私有技能），实测通过后才推入 Merge Queue。
  - **防敷衍红线**：禁止依赖正则匹配 `summary` 中文“测试通过”字样就放行；禁止把开发者的完整思考/辩解历史喂给 `verifier`。
  - **可执行硬验收标准**：`pytest` 验证：(1) 修改文件后未重跑测试就交卷被 `Modified-After-Test` 拦截；(2) 传入伪造 `ev-fake` 被拦截；(3) 拦截 `verifier` 的 LLM 请求体断言不包含开发 Worker 的历史对话文本。

---

### Phase 4：扩展生态、三栏工作台前端、无感自进化与全栈联调（`P4-01` ~ `P4-08`）

- [ ] **P4-01 Swarm 专属 MCP Client 与「精选一键安装扩展目录」+ 电脑操控安全边界**
  - **依赖步骤**：`P1-06`、`P3-01`
  - **精确文件路径**：`E:\vscode\dev-swarm-desktop\backend\dev_swarm\integrations\mcp_manager.py`、`E:\vscode\dev-swarm-desktop\backend\dev_swarm\integrations\curated_catalog.py`、`E:\vscode\dev-swarm-desktop\backend\dev_swarm\integrations\config_importer.py`、`E:\vscode\dev-swarm-desktop\backend\dev_swarm\api\integrations.py`、`E:\vscode\dev-swarm-desktop\backend\dev_swarm\integrations\builtin_mcps\windows_uia_mcp.py`
  - **具体实现要点与边界处理**：
    - 基于 Python `mcp` SDK 管理 `stdio`（纳入 Win32 Job Object）与 `streamable-http`/`sse` 连接池，按 `RoleProfile.mcp_server_ids` 精确注入对应角色工具集；
    - **精选扩展目录（Curated Catalog，干净 Windows 免外部依赖优先）**：
      - **开箱免装类（随内嵌 Python 运行时或 HTTP/SSE 直接可用）**：内置 Python 实现的 `sqlite-readonly`、`windows-uia-mcp`（基于 `pywinauto`/`ctypes` UIA 的电脑操控）、以及 Python `playwright` / HTTP-SSE 版 `Context7`，确保**在无预装 Node/Python 的干净 Windows 沙箱（`P5-05`）中也能 100% 一键安装跑通**；
      - **外部运行时类（如 Node `npx` 版 Playwright / GitHub MCP）**：安装前先探测 `node`/`npx`/`uvx` 是否存在，若缺失则返回明确诊断与可选内置替代/安装引导，绝不静默假成功；
    - **电脑操控（Windows UIA / Computer Use MCP）安全边界**：默认关闭且仅允许显式授权给 `frontend` / `verifier`（严禁授权 `researcher`/`security`）；强制限定操作窗口白名单（目标开发应用/浏览器调试窗口），硬拦截点击系统关键区、UWP 设置、以及 Dev Swarm 自身配置中心/DPAPI 区域，高危键鼠操作（如 Alt+F4 / 系统快捷键 / 文件管理器删除）需触发二次确认守卫；
    - 实现「从本机只读导入向导」（探测 `~/.hermes/`、`%APPDATA%\Claude\claude_desktop_config.json`、`~/.cursor/mcp.json`），勾选后拷贝进独立数据目录。
  - **防敷衍红线**：禁止一键安装只写假 JSON 而不实际拉起测试连接；禁止让 `P5-05` 干净沙箱因依赖全局 `npx` 而无法跑通一键 MCP 安装；禁止电脑操控 MCP 无窗口作用域限制裸奔；禁止导入向导修改外部源文件。
  - **可执行硬验收标准**：`pytest` 验证：(1) 无 Node 环境下安装内置 Python/HTTP-SSE 精选 MCP 成功连接并列出工具，安装依赖 `npx` 的条目返回结构化缺失提示；(2) 电脑操控 MCP 试图定位 Dev Swarm 自身窗口或系统设置窗口被作用域门禁拦截；(3) 只读导入不修改外部文件。

- [ ] **P4-02 Swarm 专属 Skills 管理器与按角色/阶段路由**
  - **依赖步骤**：`P0-04`、`P3-01`
  - **精确文件路径**：`E:\vscode\dev-swarm-desktop\backend\dev_swarm\core\skill_manager.py`、`E:\vscode\dev-swarm-desktop\backend\dev_swarm\api\skills.py`
  - **具体实现要点与边界处理**：
    - 统一管理内置 `role_skills/` 与用户目录 `%LOCALAPPDATA%\DevSwarmDesktop\skills/`；
    - 实现 `GET/POST/PUT/DELETE /api/v1/skills` 与 `GET /api/v1/skills/budget-preview`（实时计算每个角色在各阶段装配 `Skills + Contract + AGENTS.md` 后的字符占用，超该角色 `skill_budget_chars` 预算即返回预警）；
    - 支持一键安装精选技能模板或导入本地 `.md` 技能文件，绑定到全部团队或指定角色+阶段。
  - **防敷衍红线**：禁止导入非法路径覆盖内置系统目录；禁止硬编码写死 26,000 上限。
  - **可执行硬验收标准**：`pytest` 验证添加自定义前端技能后，仅 `frontend` 的 `build_worker_context` 注入该技能且 `backend` 零污染，预算预览准确计算字符数。

- [ ] **P4-03 前端基础架构：Theme Tokens、7 角色动态精灵与 WS/Query Store**
  - **依赖步骤**：`P0-01`、`P0-06`、`P1-04`
  - **精确文件路径**：`E:\vscode\dev-swarm-desktop\apps\desktop\src\theme\tokens.css`、`E:\vscode\dev-swarm-desktop\apps\desktop\src\components\sprites\spriteData.ts`、`E:\vscode\dev-swarm-desktop\apps\desktop\src\components\sprites\RoleAvatar.tsx`、`E:\vscode\dev-swarm-desktop\apps\desktop\src\api\wsClient.ts`、`E:\vscode\dev-swarm-desktop\apps\desktop\src\stores\workspaceStore.ts`
  - **具体实现要点与边界处理**：
    - 落地 Light/Dark `--ds-*` 变量体系与重绘后的 7 角色+`All` 像素矢量 SVG 组件，严格消费后端事件中的 `payload.activity_kind` 驱动 `reading`/`writing`/`running_cmd`/`searching`/`thinking`/`blocked`/`idle`/`done` 语义微动效；
    - 实现 `wsClient.ts`：先调 `POST /api/v1/auth/ws-ticket` 再连 WS，断线指数退避重连 + `since_seq` 补齐 + 超窗回退 `snapshot` 校准；
    - `workspaceStore.ts` 严格执行「切换 `activeSessionId` 时原子重置局部抽屉与选中态」。
  - **防敷衍红线**：禁止退回定时 `4s` 全量轮询；禁止在 WS 断线重连后丢失中间更新而不调 `snapshot`；禁止前端脱离 `payload.activity_kind` 硬猜动画态。
  - **可执行硬验收标准**：`tsc --noEmit` 通过；前端单测（Vitest）验证切换 `activeSessionId` 后抽屉状态清零、收到各 `activity_kind` 渲染对应动画 CSS class、WS 收到 `sync.snapshot_required` 自动触发 `snapshot` 校准。

- [ ] **P4-04 左栏与中栏实现：多项目/多会话、首次引导(`OD-06`)、健康条、MemoryInspector、检查点 Fork 与贴图输入**
  - **依赖步骤**：`P1-03`、`P2-07`、`P3-04`、`P4-03`
  - **精确文件路径**：`E:\vscode\dev-swarm-desktop\apps\desktop\src\components\sidebar\*.tsx`、`E:\vscode\dev-swarm-desktop\apps\desktop\src\components\architect\*.tsx`、`E:\vscode\dev-swarm-desktop\apps\desktop\src\components\onboarding\EmptyOnboarding.tsx`
  - **具体实现要点与边界处理**：
    - 首次启动空态引导（`OD-06`，当 `projects.length === 0` 或 `providers.length === 0` 时显示）：极简 2 步引导卡（「1. 添加本地项目文件夹」+「2. 配置或从本机 Hermes/Claude/Cursor 只读导入首个 Provider」）；
    - 左栏：项目切换器（Git 分支/脏点 vs `Plain Dir`）、同项目多 `SwarmSession` 列表（状态徽章 + `wt:`/`ro:` 分支标签 + 归档折叠）、新建/Fork 弹窗、底部设置入口与更新小红点占位；
    - 中栏：`ContextHealthBar` + 条件滑出的 `StaleContextBanner`（一键 `reground`/Diff/Fork）+ `MemoryInspectorDrawer`（6 类数据查看 + 人工废止/置顶/重验）+ `TranscriptFeed`（Markdown 流式渲染 + Wave 结算卡 + 历史轮次/Wave 内联「从此检查点 Fork」+ 显式只读跨会话引用胶囊）+ 多模态贴图输入区（`Ctrl+V` 结合 Electron 兜底上传至 `/attachments`）。
  - **防敷衍红线**：禁止出现 Hermes `N 个子代理` 横幅或 `批准开干` 阻断卡；禁止把图片 Base64 直接放进消息文本提交；禁止 0 项目/0 Provider 时显示空白报错屏而无引导。
  - **可执行硬验收标准**：前端交互实测：冷启动 0 项目态完整渲染 `OD-06` 引导卡；新建同项目 2 个会话互不串台；粘贴 Windows 截图显示缩略图并发送至后端；在历史 Turn 点击 Fork 成功派生新干净会话并切换展示。

- [ ] **P4-05 右栏团队协作面板：3 页签、Live Activity 实时动作流、双抽屉与 Merge Queue**
  - **依赖步骤**：`P2-06`、`P3-03`、`P4-03`
  - **精确文件路径**：`E:\vscode\dev-swarm-desktop\apps\desktop\src\components\team-pane\*.tsx`
  - **具体实现要点与边界处理**：
    - 严格保留 `Overview | Board | Members` 3 页签与 `min-width: 22rem` 容器约束；
    - `Overview`：诚实活体胶囊（`0/0` 冷静显示 `Planning`）+ 进度条/4-KPI + 8 精灵阵列（实时反映 `reading`/`writing`/`running_cmd` 等语义微动效）+ **实时原子动作流 `Live Activity`**（直接由 WS `tool.started`/`tool.completed` 驱动，禁止假文案）+ 底部条件显现 `MergeQueueStrip`（展示冲突详情/一键重试/通知 Architect）；
    - `Board`：`Cards | Feed` 切换 + 横向迷你精灵过滤轨 + 状态筛选 + `@all` 广播；`Members`：7 角色卡片 + 归档折叠 + 内联图文 `Steer`；
    - 双抽屉：`CardDetailDrawer (z-30)`（评论贴图实时 `steer` | 运行详情含分支与锚点状态）与 `ToolLogsDrawer (z-40)`（单行摘要绝不出现 `[object Object]`）。
  - **防敷衍红线**：禁止增加第 4 个页签；禁止抽屉盖住应用顶栏；禁止 `0/0` 空状态假亮绿 `Live`。
  - **可执行硬验收标准**：跑通真实一轮 Swarm 任务时，右栏零刷新延迟跳动：精灵呈现对应 `reading`/`writing`/`running_cmd` 动效，`ToolLogsDrawer` 实时滚动结构化 JSON 参数，卡片评论贴图可实时打入运行中 Worker。

- [ ] **P4-06 独立配置中心全视图 UI（7 档案 / Team Preset / 权限矩阵 / 精选一键扩展目录 / 导入）**
  - **依赖步骤**：`P3-01`、`P3-02`、`P3-05`、`P4-01`、`P4-02`、`P4-03`
  - **精确文件路径**：`E:\vscode\dev-swarm-desktop\apps\desktop\src\components\settings\*.tsx`
  - **具体实现要点与边界处理**：
    - 全工作区平滑覆盖视图（左上角 `← 返回工作台` + `Esc`，不断开后台 Run），并与 `OD-06` 首次启动引导卡无缝直达联动；
    - 4 大模块：(1) `Providers`（含「从本机 Hermes/Claude/Cursor 只读导入」弹窗 + 一键连接测试真实延迟诊断）；(2) `7 角色档案 & Team Preset`（`architect` 排第 1 平等编辑 + 一键套用团队预设）；(3) `搜索源与权限矩阵`（Tavily/Brave/Exa/Firecrawl/Builtin 排序测试 + 🔒 锁定红线提示）；(4) `Skills 与 MCP 精选扩展目录`（一键安装卡片 + 缺失 `npx`/`uvx` 引导诊断 + 电脑操控安全范围确认 + 按角色/阶段绑定勾选 + 字符预算进度条）。
  - **防敷衍红线**：禁止在配置页出现未接通后端的假开关或假「连接成功」提示；🔒 红线格必须不可勾选并有 Tooltip 解释。
  - **可执行硬验收标准**：在 UI 内完成「添加中转站 Provider -> 点击测试连接失败/成功诊断 -> 为 #1 `architect` 与 #7 `verifier` 分别指定不同模型 -> 一键安装 Context7 MCP 并仅授权给 `researcher`」，重启应用后全部配置与 DPAPI 凭据完整保留。

- [ ] **P4-07 无感自进化后台引擎（零 LLM 信号捕捉 + 提案生成 + `base_sha256` 乐观锁回滚）**
  - **依赖步骤**：`P2-01`、`P3-04`、`P4-02`
  - **精确文件路径**：`E:\vscode\dev-swarm-desktop\backend\dev_swarm\evolution\friction_detector.py`、`E:\vscode\dev-swarm-desktop\backend\dev_swarm\evolution\proposal_engine.py`、`E:\vscode\dev-swarm-desktop\backend\dev_swarm\api\evolution.py`
  - **具体实现要点与边界处理**：
    - **零 LLM 成本静默信号捕捉**：`FrictionDetector` 纯靠本地规则与信号聚合写入 `friction_signals`（用户吐槽/纠偏关键词与负面 `steer` 模式、`tool_execution_logs(status='blocked'|'error')` 连续失败、Verifier 同因打回 `>=2` 次、同项目重复命令失败），**严禁每轮对话都额外调用 LLM 分类**，零弹窗、零手动按钮；
    - **异步低成本提案提炼**：仅当同簇信号积分达到阈值时，`ProposalEngine` 才异步调用当前配置的轻量模型（如无可用模型则优雅跳过记日志）生成带版本号的 `EvolutionProposal`（含 `target_path`、`base_sha256`、Unified Diff 与风险说明），并推送 `evolution.proposal.ready`；
    - **不可逾越修改边界**：硬校验目标路径只能落在 `skills/*.md`、`role_profiles.json (custom_instructions)` 或项目 `default_dod_commands` / `AGENTS.md`，**严禁修改任何 `.py`/`.ts`/`.tsx` 内核代码**；
    - **`base_sha256` 乐观锁与原子回滚**：`apply` 与 `rollback` 前必须比对目标文件/配置当前 SHA256 与提案/快照记录的期望哈希；若用户期间已手工修改目标文件，返回 `409 Conflict` 提示刷新 Diff，绝不静默覆盖手工规则；应用前将原内容存入 `evolution_snapshots`，支持 `POST /api/v1/evolution/proposals/{id}/apply`、`dismiss`、`rollback`。
  - **防敷衍红线**：禁止在 UI 保留手动「记痛点」按钮；禁止提案修改 Python/TS 源码；禁止忽略 `base_sha256` 盲目覆写/回滚文件；禁止每条对话额外调一次 LLM 做摩擦检测。
  - **可执行硬验收标准**：`pytest` 测试：(1) 注入 2 次同类打回/越权，验证 `FrictionDetector` 期间 `LLMGateway` 调用次数为 `0`，达阈值后 `ProposalEngine` 仅触发 `1` 次异步调用生成提案并推送 `evolution.proposal.ready`；(2) 试图生成修改 `orchestrator.py` 的提案被硬拒；(3) 应用提案后人工篡改目标文件，调用 `rollback` 返回 `409 Conflict`；未篡改时 `rollback` 100% 还原。

- [ ] **P4-08 无感自进化前端体验：左栏小红点与软件更新式 Diff 预览弹窗**
  - **依赖步骤**：`P4-04`、`P4-07`
  - **精确文件路径**：`E:\vscode\dev-swarm-desktop\apps\desktop\src\components\evolution\EvolutionBadge.tsx`、`E:\vscode\dev-swarm-desktop\apps\desktop\src\components\evolution\EvolutionUpdateModal.tsx`
  - **具体实现要点与边界处理**：
    - 仅当存在未处理 `pending` 提案时，在左栏底部配置入口右上角呈现简洁小红点/胶囊「团队更新 (N)」；
    - 点击打开更新弹窗（软件更新式体验）：展示版本号、触发根因摘要（引用的对话/失败记录，不暴露原始噪音）、双栏/红绿行内 **Unified Diff 预览**、一键「应用更新」/「忽略此条」；底部「更新历史」支持查看已应用更新并一键「回滚到上一版本」。
  - **防敷衍红线**：禁止做成打断用户打字的强制模态弹窗；禁止隐藏 Diff 直接静默修改用户规则。
  - **可执行硬验收标准**：前端结合后端联调，触发一条提案后左栏亮起小红点，打开查看红绿 Diff -> 点击应用 -> 刷新配置生效 -> 点击回滚恢复原状。

---

### Phase 5：红队故障注入、端到端冒烟与 Windows 打包发布（`P5-01` ~ `P5-05`）

- [ ] **P5-01 全链路后端集成测试与红队故障注入矩阵**
  - **依赖步骤**：`P4-07`
  - **精确文件路径**：`E:\vscode\dev-swarm-desktop\backend\tests\test_e2e_redteam.py`
  - **具体实现要点与边界处理**：
    - 覆盖 8 大真实故障场景测试：(1) 同项目 2 个写会话 + 1 个只读会话并发、A 合并后 B 精准标 `stale` 并拦截 `write_file`；(2) Worker 运行中收到图文 `steer` 后调整输出；(3) Worker 修改代码后未重测即交卷被 Evidence Gate 拦截；(4) 触发 `max_run_cost_usd` 与 `max_card_rejections` 熔断；(5) Sidecar 运行中模拟崩溃重启后 `reconcile_interrupted_on_startup` 释放锁并恢复卡片；(6) Windows Junction 清理零误删主仓依赖；(7) `stdin` 断开 Sidecar 自动退出；(8) Evolver 越权改 `.py` 被硬拒。
  - **防敷衍红线**：禁止跳过真实 Git 子进程与真实 SQLite 文件（不能全用内存假对象）。
  - **可执行硬验收标准**：`pytest E:\vscode\dev-swarm-desktop\backend\tests -v` 全量通过，`0 skipped`、`0 failed`。

- [ ] **P5-02 真实 LLM 闭环冒烟与 Playwright / Electron E2E 自动化测试**
  - **依赖步骤**：`P4-08`、`P5-01`
  - **精确文件路径**：`E:\vscode\dev-swarm-desktop\apps\desktop\e2e\swarm_smoke.spec.ts`、`E:\vscode\dev-swarm-desktop\apps\desktop\e2e\fixtures\mock_llm_server.py`
  - **具体实现要点与边界处理**：
    - 编写确定性 HTTP SSE 测试固件 `mock_llm_server.py`（实现标准 OpenAI/Anthropic/Gemini 流式 Tool-Call 回放），同时支持环境变量切换真实测试 API Key；
    - 启动真实 Electron 应用 + Python Sidecar，使用 Playwright `_electron.launch` 自动走完：空态 `OD-06` 添加本地测试 Git 仓库 -> 配置 Provider -> 新建会话 -> 发送任务 -> 总控拆卡 -> `researcher`/`backend`/`verifier` 跑通并合并 -> 查看 `ToolLogsDrawer` -> 打开 `MemoryInspectorDrawer` -> 从 Wave 检查点 Fork 新会话 -> 关闭应用验证无后台残留进程。
  - **防敷衍红线**：禁止仅测单页面组件渲染而跳过真实 Electron + Python 进程间通信；禁止 E2E 依赖不可重复的公网/付费 API 才能通过 CI。
  - **可执行硬验收标准**：离线环境下运行 `npx playwright test apps/desktop/e2e/swarm_smoke.spec.ts`（对接 `mock_llm_server.py`）全流程通过，退出码 `0`。

- [ ] **P5-03 Windows 内嵌 Python 运行时裁剪、内置精选 MCP 包与 `ripgrep` 集成**
  - **依赖步骤**：`P5-01`
  - **精确文件路径**：`E:\vscode\dev-swarm-desktop\scripts\build_python_runtime.ps1`、`E:\vscode\dev-swarm-desktop\scripts\package_windows.ps1`
  - **具体实现要点与边界处理**：
    - 基于官方 Windows Embeddable Python（或精简 `venv` 复制+剔除 `__pycache__`/`tests`/文档/未用编译产物）构建独立 `dist/python-runtime/` 目录（体积目标 `<= 125MB`），**同时随包打入内置精选 Python MCP 运行依赖（如 `windows_uia_mcp`、`sqlite_mcp`、Python `mcp` SDK）** 与单文件 `rg.exe`（`ripgrep`）至 `resources/bin/rg.exe`；
    - 处理内嵌 Python 的 `._pth` 路径解析与中文路径 UTF-8 (`PYTHONUTF8=1`)，确保在**无预装 Python 与无预装 Node 的干净 Windows 系统**中既能启动 FastAPI Sidecar，又能跑通内置精选 MCP 一键安装。
  - **防敷衍红线**：禁止在打包脚本里硬编码开发机绝对路径（如 `C:\Users\35337\...`）；禁止使用 PyInstaller `--onefile`；禁止打包产物依赖宿主机全局 Python/Node 才能跑内置基础功能。
  - **可执行硬验收标准**：在临时清空系统 `PATH` 中 Python 与 Node 的隔离环境下，直接运行打包产物内的 `python.exe -m dev_swarm.server_main` 成功输出 `READY` JSON，并能成功拉起内置 `windows_uia_mcp` 列出工具清单。

- [ ] **P5-04 `electron-builder` Windows NSIS 安装包与便携版构建**
  - **依赖步骤**：`P5-02`、`P5-03`
  - **精确文件路径**：`E:\vscode\dev-swarm-desktop\apps\desktop\electron-builder.yml`、`E:\vscode\dev-swarm-desktop\apps\desktop\build\icon.ico`
  - **具体实现要点与边界处理**：
    - 配置 `extraResources` 将裁剪后的 `python-runtime/`、`backend/dev_swarm/`、`rg.exe` 打包进安装目录 `resources/`；
    - 配置 NSIS 安装向导（支持自定义安装路径、桌面快捷方式、卸载时询问是否保留 `%LOCALAPPDATA%\DevSwarmDesktop\` 用户数据与凭据）与 Portable 便携版（便携版自动将 `DEV_SWARM_HOME` 默认指向同级 `data/` 目录）。
  - **防敷衍红线**：禁止打包产物包含 `secrets.dpapi`、开发日志或测试密钥；禁止卸载程序默认静默删光用户项目记忆库而不询问。
  - **可执行硬验收标准**：构建产物 `Dev-Swarm-Desktop-Setup-x.y.z.exe` 与便携版 `.exe` 成功生成，总安装包体积控制在合理范围（`<= 260MB`）。

- [ ] **P5-05 干净 Windows 10/11 沙箱/虚拟机最终开箱实测验收**
  - **依赖步骤**：`P5-04`
  - **精确文件路径**：`E:\vscode\dev-swarm-desktop\docs\release\RELEASE_VERIFICATION_REPORT.md`
  - **具体实现要点与边界处理**：
    - 在无预装 Python、Node、Hermes 的干净 Windows Sandbox / 干净用户账户下运行安装包完成全部冷启动验收：
      1. 首次打开配置向导添加本地项目并配置真实模型 Key；
      2. 运行至少 1 个含代码修改 + 测试 + Verifier 验收 + Merge Queue 合入的真实任务，并并发开启第 2 个只读调研会话；
      3. 验证剪贴板截图贴图 `steer`、在无 Node 环境下成功一键安装 1 个随包内置/HTTP-SSE 精选 MCP（如 `windows_uia_mcp` 或 `sqlite_mcp`）并核验 `npx` 类条目的友好缺失提示、触发并应用/回滚 1 次团队进化提案；
      4. 退出应用后打开任务管理器核验零 `python.exe` / `rg.exe` / `electron.exe` 孤儿进程残留，并将实测结果与版本号记录入报告。
  - **防敷衍红线**：禁止用开发机“带环境跑通”替代干净 Windows 环境实测；任何残留进程或崩溃即视为验收不通过。
  - **可执行硬验收标准**：`RELEASE_VERIFICATION_REPORT.md` 全项实测截图/日志签字通过，且任务管理器核验 0 残留进程。

---

## 四、施工执行红线与防空壳检查规则（每次 PR / 验收必查）

1. **禁止 Mock 替代真实后端**：前端任何视图、连接测试、Live Activity、进化 Diff、Merge Queue 状态均须直连本地 FastAPI + SQLite + WebSocket 真实数据；Mock 仅限后端单元测试替身且严禁出现在生产代码路径。
2. **禁止跳过边界状态**：每个界面与接口必须明确实现空态（`0/0 Planning`）、加载态、断线重连态、超时强杀态、冲突态、路径越权拦截态与 Windows 长路径/锁文件态。
3. **原仓只读纪律**：在全部 Phase 完成前，`E:\vscode\hermes-dev-swarm` 仅作只读参考源，严禁对其提交或修改任何代码。
