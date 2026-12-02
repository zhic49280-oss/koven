# Dev Swarm Desktop — 独立桌面端架构与技术选型设计文档

> **文档编号**：01（架构与技术栈总设计）  
> **调研基准**：只读审阅 `E:\vscode\hermes-dev-swarm`（`HEAD 3698aee` + `v1.0.0+` 工作区改动）及 [HANDOFF_STANDALONE_DESKTOP.md](file:///C:/Users/35337/.gemini/antigravity/brain/c26a43e4-b4f2-4428-9b12-bb17b212789f/HANDOFF_STANDALONE_DESKTOP.md)  
> **设计原则**：核心编排状态机高比例复用、彻底剥离 Hermes 宿主耦合、支持单项目多会话与防幻觉可观测底座、Windows 本地工程体验优先。

---

## 一、整体架构目标与核心原则

**Dev Swarm Desktop** 的定位是一个**围绕本地文件夹项目组织多角色 AI 开发团队**的独立桌面工作台。脱离 Hermes Gateway 插件体系后，系统由三层构成：

1. **桌面壳层（Desktop Shell + Renderer）**：负责窗口管理、原生文件夹选择、Windows 系统剪贴板图片直读、本地安全凭据加密桥接、以及 Python 后端 Sidecar 进程树生命周期托管；前端渲染三栏工作台 UI 与本地配置中心。
2. **本地服务与编排层（FastAPI Local Daemon + `DevSwarmOrchestrator`）**：运行在 `127.0.0.1:<ephemeral_port>`，承载 REST API 与 WebSocket 实时事件流，管理 `Project -> SwarmSession -> Run -> Wave -> Card` 层级状态机、防越权护栏（Architect Guard / Cost & Rejection Circuit Breakers）以及串行 Git Worktree Merge Queue。
3. **独立执行引擎层（`AgentRuntime` + `ToolSandbox` + `LLMGateway` + `MCP/Search`）**：接管总控（Architect）与 7 类专精成员的 LLM 对话循环、流式输出、实时 `steer` 队列注入、工具沙箱、多模型供应商路由、Swarm 专属 Skills/MCP 与独立搜索源。

---

## 二、现有代码复用 vs 重写精确边界清单

基于对 `E:\vscode\hermes-dev-swarm` 全仓逐文件的只读审查，复用与重写的精确边界如下表所示（**总体复用率约 65%~70% 核心后端逻辑与视觉规范，重写/新增集中在执行引擎抽象、独立配置与桌面前端工程**）：

| 现有文件 / 模块 | 代码规模 | 处理策略 | 精确复用内容 | 必须剥离 / 重写 / 新增的内容 |
|---|---|---|---|---|
| [core/guards.py](file:///E:/vscode/hermes-dev-swarm/core/guards.py) | 92 行 | **100% 直接复用** | `is_destructive_command`（6 类高危命令正则）、`estimate_tokens_cost_usd`、`check_cost_budget`、`check_rejection_limit`。 | 新增支持读取用户在 `providers.json` 中自定义覆盖的模型单价表（`_MODEL_RATES_PER_M` 作为兜底默认值）。 |
| [core/db.py](file:///E:/vscode/hermes-dev-swarm/core/db.py) | 968 行 | **80% 复用 + Schema 演进** | `SwarmDB` 线程安全锁 + SQLite WAL 模式、`try_claim_wave_advance` 原子 CAS、`reconcile_interrupted_on_startup`、`check_stalled_cards`、`compute_card_counts`、`enrich_run_live_state`，以及 `runs`/`waves`/`cards`/`board_messages`/`cost_ledger`/`merge_queue` 核心状态字段。 | 1. **移除** `_open_connection` 中 `plugins.plugin_storage.plugin_db` 与 `~/.hermes/plugin-data/dev-swarm/data.db` 耦合，改为读取独立数据目录 `%LOCALAPPDATA%\DevSwarmDesktop\db\swarm.db`（支持 `DEV_SWARM_HOME`）。<br>2. **演进 Schema**（与 `02` 号文档对齐）：新增 `projects`、`swarm_sessions`、`chat_turns`（废弃 `session_messages`）、`working_memory_items`、`context_anchors`、`evidence_records`、`tool_execution_logs`、`session_references`、`workspace_locks` 表及两级 `merge_queue`；`runs` 增加 `project_id` / `session_id` 外键，剥离 Hermes `controller_session_key`。<br>3. **异步并发改造**：sync `sqlite3` 经由 `asyncio.to_thread` + 单写者队列（`BEGIN IMMEDIATE`）执行，严禁持 DB 锁执行 LLM 请求或子进程 I/O。 |
| [core/merge_queue.py](file:///E:/vscode/hermes-dev-swarm/core/merge_queue.py) | 133 行 | **70% 复用 + Worktree 解耦** | `process_merge_item`（串行 `git rebase` -> `verify_cmd` 门禁 -> `git merge --ff-only`）、`cleanup_worktree_processes`（Windows `taskkill /PID /T /F` 释放文件锁）、`_run_cmd`。 | **重写** `deterministic_branch_candidates` 与 `resolve_branch`：不再猜测 `hermes-subagent/subagent-<id>` 分支，改由 `WorktreeManager` 在短路径 `%LOCALAPPDATA%\DevSwarmDesktop\wt\<proj_8hex>\<sess_8hex>`（含 `_merge_staging`）显式管理分支 `swarm/<sess_short>` 与 `swarm/<sess_short>/<card_id>`；每条 `git` 命令带 `-c core.longpaths=true`，清理前先识别并 `os.rmdir()` 剥离任何 Junction（绝不直接写入或递归删除跨挂载依赖）。 |
| [core/skill_loader.py](file:///E:/vscode/hermes-dev-swarm/core/skill_loader.py) | 182 行 | **75% 复用 + 扩展加载源** | `select_skill_files` 阶段路由、`read_agents_md_excerpt`、`build_worker_context` 的优先级预算裁剪算法（Header -> Contract -> AGENTS.md -> Team Messages -> Skills）。 | 1. **解除** Hermes 32,000 字符上限硬约束（`DEFAULT_MAX_CHARS` 按角色模型上下文窗口配置化，默认可放宽至 `48_000` 字符并保留硬预算防护）。<br>2. 新增从独立数据目录 `%LOCALAPPDATA%\DevSwarmDesktop\skills\` 读取用户导入的 Swarm-Only Skills，并按角色绑定过滤。<br>3. 注入 **Context Anchor & Evidence Protocol** 段落（防上下文幻觉要求）。 |
| [core/orchestrator.py](file:///E:/vscode/hermes-dev-swarm/core/orchestrator.py) | 1539 行 | **65% 复用（核心拆分重组）** | **状态机与工具语义完整复用**：`tool_init_run`、`tool_lock_contract`（含 `depends_on` 拓扑推波）、`tool_approve_run`、`tool_dispatch_wave`、`tool_advance`、`tool_card_update`、`tool_status`、`tool_post_message`、`_normalize_card_role`、`_is_readonly_audit_intent`、Architect Guard（禁写/禁终端/限直读 `_ARCHITECT_READ_LIMIT = 3`）、Wave 终态自动唤醒逻辑。 | **彻底剥离 Hermes 依赖**：<br>1. 删除 `hermes_cli.config.load_config_readonly`、`hermes_cli.plugin_events.broadcast_plugin_event`、`gateway.session_context.get_session_env`、`agent.subagent_lifecycle.SubagentLaunchRequest`、`ctx.subagent_lifecycle`、`ctx.inject_message`、`ctx.post_card`、`ctx.register_hook`。<br>2. 将 `_launch_card_worker`、实时唤醒、成本记账与事件广播全部转为注入 `AgentRuntime` + `ConfigStore` + `EventBus` 依赖接口；新增 `devswarm_submit_card_result`（绑定 `evidence_ids`）与 `devswarm_pin_memory`。<br>3. 将 `handle_slash_command` 改造为总控中栏输入框的指令解析器。 |
| [roles/registry.py](file:///E:/vscode/hermes-dev-swarm/roles/registry.py) & [roles/__init__.py](file:///E:/vscode/hermes-dev-swarm/roles/__init__.py) | 266 + 19 行 | **60% 复用 + 权限重构** | 保留 `RoleSpec` 与 7 个内置角色定义（`architect`/`researcher`/`frontend`/`backend`/`security`/`docs`/`verifier`）、`get_role`、`list_roles_payload`。 | **删除** `_COMPOSITE_EXPANSION`、Hermes `role="leaf"` 说明及 `resolve_allowed_toolsets` 的父会话工具集交集 hack；升级为 `RoleProfile` 动态配置合成器（合并静态角色边界 + 用户配置中心的 Provider/Model/ReasoningEffort/工具权限/MCP 绑定）。 |
| [role_skills/**](file:///E:/vscode/hermes-dev-swarm/role_skills/LICENSE_NOTICES.md) & [skills/dev-swarm/SKILL.md](file:///E:/vscode/hermes-dev-swarm/skills/dev-swarm/SKILL.md) | 12 + 1 文件 | **95% 直接复用** | 11 份精选私有角色技能 Markdown 与 `LICENSE_NOTICES.md` 原样迁入内置只读资源包；`SKILL.md` 作为总控 Architect 的基础系统提示词核心。 | 仅微调 `SKILL.md` 中涉及 Hermes 插件侧边栏/宿主卡片交互的描述，替换为桌面端三栏事件流与事实锚点约定。 |
| [dashboard/plugin_api.py](file:///E:/vscode/hermes-dev-swarm/dashboard/plugin_api.py) | 620 行 | **60% 复用 + 扩充为独立后端 API** | 复用 Run/Card/Message/Comment/Merge/Roles 的 Pydantic 模型与 REST 状态流转逻辑。 | **删除** `_ensure_plugin_package` 动态加载 hack、`_wake_controller` 中 `ctx.inject_message`、`_broadcast_updated` 中的 Hermes 事件回退；升级为 `/api/v1/...` 独立 FastAPI App，新增 `projects`、`sessions`（含 `fork`/`grounding`/`reground`/`memory`/`references`/`evidence`/`snapshot`）、`auth/ws-ticket`、`providers`、`search`、`skills`、`mcp`、`attachments` 及 `/ws/events`。 |
| [desktop/plugin.js](file:///E:/vscode/hermes-dev-swarm/desktop/plugin.js) | 4154 行 | **逻辑参考，工程全量重写** | 提取已验证的前端状态机、`toolLogsByRun` 聚合规范、`readImageFiles` 图片校验逻辑、`formatToolSummary` 摘要规则、以及 `.ds-*` CSS 样式设计规范。 | **废弃**单文件无构建 `jsx`/`jsxs` 写法及所有 `host.request('image.attach_bytes' / 'subagent.steer')` 宿主调用；用 **React + TypeScript + Vite** 模块化重写三栏工作台与配置中心，继承 OpenDesign 原型 `sprites.js` 与 `styles.css` Token。 |
| [__init__.py](file:///E:/vscode/hermes-dev-swarm/__init__.py)、[plugin.yaml](file:///E:/vscode/hermes-dev-swarm/plugin.yaml)、[dashboard/manifest.json](file:///E:/vscode/hermes-dev-swarm/dashboard/manifest.json) | 213 + 61 + 4 行 | **废弃（不迁移）** | 仅作为 Hermes 插件时代历史入口保留在原仓库。 | 独立桌面端不再存在 Hermes 插件注册清单与 `register(ctx)` 入口。 |
| [tests/test_dev_swarm.py](file:///E:/vscode/hermes-dev-swarm/tests/test_dev_swarm.py) | 1672 行 | **70% 迁移重构** | 保留所有 DB WAL、CAS 推波、DAG 依赖、Architect Guard、熔断器、串行 Merge Queue 用例。 | 将 `_FakePluginContext` / `_FakeLifecycle` 替换为 `FakeAgentRuntime`，并新增多会话隔离、ToolSandbox 路径越权拦截、Provider/MCP/Search API 测试。 |

---

## 三、桌面壳技术栈选型对比与明确推荐

针对 Windows 本地开发团队工作台的核心痛点（Python FastAPI Sidecar 生命周期、Windows 剪贴板截图直贴、本地工程目录读写与 Git 操作、打包分发体验），对 **Electron + React/TS/Vite** 与 **Tauri 2 + React/TS/Vite** 进行工程级评估：

### 3.1 关键维度对比

| 评估维度 | Electron + React + TS + Vite | Tauri 2 + React + TS + Vite |
|---|---|---|
| **Windows Python Sidecar 生命周期管理** | **极稳**：Node.js 主进程通过 `child_process.spawn`（`windowsHide: true` + 打开 `stdin` 管道）启动 Python 后端；Python 内部通过 `ctypes` 调用 Win32 Job Object（`CreateJobObjectW` + `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`）并结合 `stdin` EOF 监听线程自监护（**无需引入 Node 原生 C++ 插件如 `win32-job`**），确保主进程关闭或崩溃时，Python FastAPI 及派生的 `git` / `pytest` / `stdio MCP` 整棵子进程树零残留退出。支持目录形态嵌入独立 Python 环境，启动快、无 `--onefile` 解压延迟。 | **中等偏复杂**：`tauri-plugin-shell` 的 `externalBin` 默认假设单文件可执行程序；对携带FastAPI/Pydantic/MCP/Playwright依赖的 Python 后端，PyInstaller `--onefile` 在 Windows 上启动解压慢（2~5s）且极易触发 Windows Defender 误报；改用目录式 Sidecar 需手写 Rust `std::process::Command` + `CREATE_NO_WINDOW` + Win32 Job Object 绑定与心跳自毁逻辑。 |
| **剪贴板贴图（Windows 截图工具/微信/Snipaste）** | **原生兜底能力强**：渲染进程直接复用浏览器 `onPaste` (`clipboardData.files`) + 拖拽上传；对于 Windows 特定截图软件写入的 `CF_DIB` / 无扩展名位图流，**Electron 主进程可通过 `clipboard.readImage().toPNG()` 无损兜底**，直接写入本地 `attachments/` 并返回轻量文件引用 URL（无需 Base64 撑爆内存）。 | **依赖 WebView2**：完全受限于 Edge WebView2 对系统剪贴板格式的支持，遇到部分 Windows 软件的特殊 Bitmap 格式可能读取为空；若需主进程兜底则必须引入额外 Rust 剪贴板 crate（如 `arboard` / `clipboard-rs`）并编写 Tauri Command 桥接。 |
| **本地目录访问与跨进程调试** | 主进程原生 `dialog.showOpenDialog({ properties: ['openDirectory'] })` + `shell.openPath` / `shell.showItemInFolder` 开箱即用；支持在项目设置中一键「在 VS Code / Terminal 中打开」。 | `@tauri-apps/plugin-dialog` 与 `opener` 同等可用，但在定制文件拖放路径解析与本地资源协议（如渲染本地 `attachments/` 图片）上权限配置（Capabilities/ACL）较繁琐。 |
| **WebView 一致性与渲染体验** | 内置固定版本的 Chromium + Blink：CSS Grid、自定义滚动条、像素精灵动画（`image-rendering: pixelated`）、SSE/WebSocket 行为在所有 Windows 10/11 机器上 **100% 一致**。 | 依赖系统安装的 Edge WebView2 Runtime：虽然 Win11 自带，但不同用户的 WebView2 小版本与 GPU 策略不一致，偶发字体渲染/阴影/拖拽事件差异；且需要开发者本机安装 **Rust + MSVC C++ Build Tools** 才可编译。 |
| **打包体积与分发体验** | 较大：Electron 运行时 (~100MB) + 内嵌 Python 运行时 (~70~110MB)，NSIS 安装包约 **180~240MB**（类似 Cursor / VS Code / Obsidian 体积量级）。 | 极小壳体：Tauri 本体 (~10MB) + 内嵌 Python 运行时 (~70~110MB)，安装包约 **85~130MB**。但注意一旦携带 Python 后端，两者整体安装包差异仅 ~90MB，不再是 10x 量级差距。 |

### 3.2 明确推荐：**Electron + React 18/19 + TypeScript + Vite**

**推荐理由**：
1. **带 Python Sidecar 时包体优势被大幅稀释，而工程确定性决定交付速度**：当应用内嵌 Python 后端时，Tauri 无法维持 10MB 极致体积（依然需要 ~100MB Python 依赖）。多 ~90MB 换取 Chromium 全一致渲染、零 Rust 编译门槛、以及 Node.js 主进程对 Windows 剪贴板图片/进程树清理/本地文件协议的成熟控制，ROI 极高。
2. **开发者工具定位与热更新效率**：`Dev Swarm Desktop` 是面向研发的高频工作台（类似 Cursor / Claude Desktop），前后端同为 TypeScript + Python，AI/研发团队迭代速度快，Electron Vite（`electron-vite`）提供毫秒级渲染热更新与主进程重启。
3. **Sidecar 通信、无竞态端口绑定与自毁护栏设计**：
   - **消除 TOCTOU 端口竞态**：禁止「先探测空闲端口再传参启动」。改为 Python Sidecar 固定以 `uvicorn` 单进程模式（`workers=1`）直接 `socket.bind(("127.0.0.1", 0))` 绑定随机可用端口，监听就绪后向 `stdout` 输出单行结构化就绪信号：`READY {"port": 54321, "pid": 12345}\n`，Electron 主进程解析该行后再连接 HTTP/WS。
   - **Stdin 秘密握手（防环境变量泄露）**：随机一次性鉴权 Token（32 字节 hex）**严禁经环境变量或命令行参数传递**（防止被本机其他进程通过 Process Explorer / WMI 读取）。Electron 启动 Python 后立即经 `stdin` 写入单行握手 JSON：`{"token": "<secret>", "parent_pid": 9876}\n` 并**保持 `stdin` 管道打开不关闭**。
   - **双向进程树清理**：Python 侧启动即通过 `ctypes` 创建并自绑定 Win32 Job Object（设置 `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`）以约束其派生的 `git`/`pytest`/`stdio MCP` 子进程树；同时后台守护线程阻塞读取 `stdin`，一旦检测到 `stdin` EOF（Electron 主进程退出或崩溃）或 `parent_pid` 消失，立即取消运行中任务、释放 Worktree 锁并退出。

---

## 四、执行引擎架构详细设计

### 4.1 路线 A vs 路线 B 对比与推荐

我们实地检查了本机 `C:\Users\35337\AppData\Local\hermes\hermes-agent` 源码与 `pyproject.toml`：Hermes Core 是一个包含 Gateway、ACP、TUI、Cron、Docker、PM 包管理与多平台适配器的大型单仓，且强绑定 Python 3.14 精确依赖锁定；其公开 `SubagentLaunchRequest` 硬编码 `role="leaf"`、截断 `context <= 32,000` 字符、且屏蔽自定义 `working_directory` 与细粒度工具沙箱。

| 维度 | 路线 A：独立轻量化 Python `AgentRuntime`（**推荐**） | 路线 B：内嵌 / 桥接 Hermes Core Headless |
|---|---|---|
| **耦合与演进风险** | **零外部宿主耦合**：所有模型调用、工具循环、上下文注入、并发调度完全自主可控。 | **高耦合**：需持续跟随 `hermes-agent` 内部 API、Python 3.14 锁版本与 PM 模块变动，破坏性更新风险大。 |
| **角色沙箱与 Worktree 控制** | **原生强控制**：每个 Card Worker 直接以 `worktree_path` 为 `cwd` 运行，工具沙箱直接在执行前按 `card.ownership` 白名单硬校验路径与角色工具集。 | **受限**：原插件需通过 `resolve_allowed_toolsets` 绕过父会话权限检查，且 `SubagentResult` 丢弃 `worktree` 字段导致分支靠字符串猜测。 |
| **实时 `steer` 与多模态贴图** | **原生支持**：每个运行中的 Worker 持有独立 `asyncio.Queue` 收件箱，用户在 `CardDetailDrawer` 贴图评论时，下一轮 LLM Call 前无缝注入图文消息。 | **依赖宿主**：需通过 `host.request('subagent.steer')` 与 `image.attach_bytes` 跨网关中转，脱离宿主后需重新适配。 |
| **独立数据目录与打包体积** | **精简可控**：仅打包 `fastapi`、`uvicorn`、`pydantic`、`httpx`、官方 LLM SDK、`mcp` 等必要包，体积可控在 ~80MB 内。 | **臃肿**：连带打包 Gateway/TUI/Platform/PM 等大量无关代码与重型依赖，Windows 打包与杀毒拦截风险剧增。 |

**明确结论**：选择 **路线 A（独立轻量化 Python `AgentRuntime`）**。

---

### 4.2 `AgentRuntime` 抽象接口设计

为了确保架构清晰且可测试（`FakeAgentRuntime` 可直接用于单元测试），将 `DevSwarmOrchestrator` 对底层 LLM 与 Worker 生命周期的全部依赖收口到 `AgentRuntime` 抽象协议中：

```python
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Literal, Optional, Protocol

@dataclass(frozen=True)
class AttachmentRef:
    id: str
    mime_type: str              # e.g. "image/png"
    local_path: str             # %LOCALAPPDATA%\DevSwarmDesktop\attachments\...
    width: int = 0
    height: int = 0

@dataclass(frozen=True)
class SteerPayload:
    author: str                 # "user" | "architect"
    text: str
    attachments: tuple[AttachmentRef, ...] = ()
    card_id: str = ""

@dataclass(frozen=True)
class WorkerTaskSpec:
    session_id: str
    run_id: str
    card_id: str
    role: str                   # "researcher" | "frontend" | "backend" | "security" | "docs" | "verifier"
    worker_role: str            # "developer" | "verifier"
    stage: str
    goal: str
    system_context: str         # 由 skill_loader + context_anchor 组装
    working_directory: str      # Git Worktree 路径或只读项目根目录
    ownership_globs: tuple[str, ...]
    provider_id: str
    model: str
    reasoning_effort: Literal["low", "medium", "high"] = "medium"
    allowed_tools: tuple[str, ...] = ()
    mcp_server_ids: tuple[str, ...] = ()
    timeout_seconds: int = 300
    max_turns: int = 40

@dataclass
class AgentHandle:
    handle_id: str              # e.g. "wk_<uuid>"
    session_id: str
    run_id: str
    card_id: str
    role: str
    status: Literal["starting", "running", "succeeded", "failed", "cancelled", "timed_out"]

@dataclass(frozen=True)
class RuntimeEvent:
    seq: int
    ts: float
    project_id: str
    session_id: str
    actor: str                  # "architect" | "researcher" | ... | "system"
    type: str                   # 见 4.7 节统一事件信封契约
    run_id: Optional[str] = None
    card_id: Optional[str] = None
    payload: dict[str, Any] = field(default_factory=dict)

class AgentRuntime(Protocol):
    async def run_controller_turn(
        self,
        *,
        session_id: str,
        user_text: str,
        attachments: tuple[AttachmentRef, ...] = (),
        system_context: str,
        provider_id: str,
        model: str,
        reasoning_effort: str = "high",
    ) -> None:
        """在指定 SwarmSession 中异步启动/接续总控（Architect）一轮或多轮 Tool-Calling 推理。"""
        ...

    async def spawn_worker(self, spec: WorkerTaskSpec) -> AgentHandle:
        """在隔离工作区与 ToolSandbox 中启动一个卡片子成员异步任务。"""
        ...

    async def steer_worker(self, handle_id: str, payload: SteerPayload) -> bool:
        """向正在运行的子成员队列实时注入用户图文评论或总控指令。"""
        ...

    async def cancel_worker(self, handle_id: str, reason: str = "") -> bool:
        """优雅取消子成员并触发 Windows 进程树清理。"""
        ...

    async def cancel_session(self, session_id: str) -> None:
        """停止指定会话下所有在跑总控与子成员（支持多会话独立中断）。"""
        ...

    def subscribe_events(self, session_id: Optional[str] = None) -> AsyncIterator[RuntimeEvent]:
        """订阅实时事件流供 WebSocket 推送至桌面端。"""
        ...
```

**Worker & Architect 内部执行循环（`LocalWorkerLoop` / `ControllerLoop`）核心保护机制**：
1. **实时 `steer` 与图文队列**：维护本地 `messages` 历史，进入每一轮 LLM 调用前检查 `steer_queue`（非阻塞排空并追加为 `[User/Architect Live Steer]` 消息，支持附带图片 `AttachmentRef` 转多模态 Content Block）。
2. **长循环上下文防溢出裁剪（`max_turns=40`）**：当 Worker 单卡调试循环变长、历史工具输出接近模型上下文上限时，自动执行确定性滑窗裁剪——**严格置顶保留** `System Context` + `Card Header` + `Locked Contract` + 会话 `Pinned Facts/Decisions` + 最近 `N` 轮交互与最新报错/diff，将早期冗长 `read_file`/`run_command` 原始输出折叠为带 `evidence_id` 的一行引用摘要，既防止 Token 爆炸溢出又不丢失硬约束。
3. **Architect 响应后证据核验（Anti-Fabrication Gate）**：总控 Architect 输出最终答复、验收结论或跨波次总结前，运行时自动扫描其引用的文件路径、`evidence_id` 与工具结论是否在当前会话 `evidence_records` / `context_anchors` 中有真实记录；若引用了未实际读取/运行过的文件或测试结论，立即拦截或附加 `ungrounded_claim` 警告并打回总控补齐验证。
4. **流式分发与异步 SQLite 隔离**：流式接收 LLM 响应向 `EventBus` 发射 `llm.delta` / `llm.done` / `tool.started` / `tool.completed`；Worker 结束时通过结构化交卷工具 `devswarm_submit_card_result`（显式绑定 `evidence_ids`）与 `Orchestrator.on_worker_finished(...)` 推进状态机。**并发铁律**：FastAPI 异步事件循环中的所有 `sqlite3` 操作统一经 `asyncio.to_thread` 调度至**单写者线程队列**（写事务使用 `BEGIN IMMEDIATE`），**严禁在持有 `SwarmDB._lock` 期间执行任何 LLM HTTP 请求、MCP 通信或子进程 I/O**。

---

### 4.3 多模型供应商接入架构（`LLMGateway`）

支持用户在桌面端配置中心自由管理多套 Provider，**不绑定 Hermes `config.yaml`**：

1. **三类底层协议适配器（覆盖 99% 主流与中转供应商）**：
   - `OpenAICompatAdapter`：基于官方 `openai` AsyncSDK（或 `httpx` + SSE 解析），支持 OpenAI 官方、DeepSeek、OpenRouter、SiliconFlow、Ollama、vLLM 及任意自定义 `base_url` 中转站；支持 `reasoning_effort` 参数与 `usage.prompt_tokens_details` 缓存计数。
   - `AnthropicAdapter`：基于官方 `anthropic` AsyncSDK，支持 Claude 官方与 Anthropic 协议中转站，原生映射 `thinking` budget 与 `cache_read_input_tokens`。
   - `GeminiAdapter`：基于 `google-genai` SDK（或 Google AI Studio / Vertex REST），原生支持多模态图片与 `thinking_config`。
2. **为什么不直接全量引入 `litellm`？**
   - `litellm` 依赖树庞大且含大量无用云厂商适配器、冷启动慢、流式异常栈深且 Windows 打包易出现动态资源文件缺失；采用「3 大官方轻量化协议适配器 + 统一内部 `NormalizedChunk / NormalizedUsage`」总代码量约 500 行，流式 Tool Call 拼接、多模态图片格式转换、自定义 Header 与错误重试（429/5xx 指数退避 + 备用模型 Fallback）完全可控。
3. **订阅 / OAuth 与冷启动导入便利**：
   - 预留 `AuthMode = "api_key" | "oauth_token" | "local_no_auth"`。
   - 首期内置 **API Key + Custom Base URL + 本地模型免 Key**；在配置中心提供「一键连接测试」（发极小 `max_tokens=1` 请求验证连通性与延迟）与「检测并导入本机 `~/.hermes/` 已有配置（只读读取，导入后独立存储）」向导。
   - OAuth 订阅登录流（如通过系统浏览器 PKCE 回调至本地临时端口）在 M2 作为独立 Auth Provider 插件位扩展，存储为受保护的刷新令牌。

---

### 4.4 Swarm 专属 MCP Client 架构

- **协议支持**：基于官方 Python `mcp` SDK，支持 `stdio`（本地 CLI MCP Server，Windows 下自动处理路径空格与环境变量注入，并在关闭时通过进程树清理）和 `streamable-http` / `sse`（远程 MCP 服务）。
- **严格内部隔离与 Env 凭据加密**：配置保存在独立目录 `config/mcp_servers.json`，**绝不读写** Claude Desktop、Cursor 或 Hermes 的全局 MCP 配置（仅提供导入向导）。所有 MCP Server 的敏感环境变量（如 `GITHUB_TOKEN`、`DATABASE_URL`）在配置中仅存 `env_secret_refs`，真实值全部写入 Windows DPAPI 加密库 `secrets.dpapi`，启动子进程时仅注入内存解密值。
- **按角色按需挂载（防 Schema 污染）**：
  - `MCPRegistry` 维护 MCP Server 启停状态与工具列表缓存；
  - 每个 `RoleProfile` 可绑定 `allowed_mcp_servers: list[str]`（甚至精确到工具白名单）。例如只允许 `frontend` 挂载 `playwright/figma-mcp`，只允许 `researcher` 挂载 `context7/github-mcp`，而 `backend`/`security` 保持零无关 MCP Schema 注入，显著降低上下文浪费与幻觉风险。

---

### 4.5 搜索源接入架构（`WebSearchRouter`）

- 统一抽象：`SearchProvider.search(query, max_results, time_range)` 与 `FetchProvider.fetch_url(url, format="markdown")`。
- **内置搜索源适配器**：
  1. **Tavily**（AI 检索首选，返回结构化摘要与相关性分数）；
  2. **Brave Search API**（通用网页与新闻检索）；
  3. **Exa**（语义/技术文档检索）；
  4. **Firecrawl**（深度动态网页抓取转 Markdown，适合 `researcher` / `docs`）；
  5. **零 Key 免费兜底（Builtin Fetch & DDG Lite）**：基于 `httpx` + `trafilatura`（正文提取）+ DuckDuckGo HTML/Instant 接口，确保用户不配任何搜索 Key 也能完成基础技术文档抓取。
- **主备降级与角色权限**：配置中心支持设置主搜索源与备用源（主力限流或超时时自动降级），并遵循角色权限矩阵（默认开放给 `architect`、`researcher`、`docs`，`frontend`/`backend`/`security` 可按需开关）。

---

### 4.6 角色最小权限工具沙箱（`ToolSandbox`）

原插件依赖 Hermes 拦截 `pre_tool_call` 和传递字符串 `allowed_toolsets`。在独立引擎中，所有工具调用必须穿过硬边界 `ToolSandbox`：

1. **工具注册与角色权限矩阵（机制层硬裁切，非仅靠 Prompt）**：

| 角色 ID | 核心原子工具白名单 | 写权限约束 | 终端执行权限 | 浏览器验收 | 网络搜索 |
|---|---|---|---|---|---|
| `architect` | `read_file`, `list_dir`, `grep_search`, `devswarm_*` | **禁止任何写工具** | **禁止** | **禁止** | 可选（默认开） |
| `researcher` | `read_file`, `list_dir`, `grep_search`, `glob_files`, `git_log/diff/status`, `web_search`, `web_fetch`, `devswarm_post_message/status` | **严格只读（零写工具注册）** | **禁止** | **禁止** | **开启** |
| `security` | `read_file`, `list_dir`, `grep_search`, `glob_files`, `git_log/diff/status`, `web_search`, `devswarm_post_message/status` | **严格只读（零写工具注册）** | **禁止**（或仅允许只读依赖审计白名单命令） | **禁止** | 按需 |
| `frontend` | `read_file`, `write_file`, `edit_file`, `delete_file`, `list_dir`, `grep_search`, `glob_files`, `run_command`, `browser_*`, `web_search/fetch`, `devswarm_post_message/status` | **仅限 `card.ownership` 命中路径** | 允许（绑定 `worktree_path` + 危险命令拦截） | **开启** | 按需 |
| `backend` | `read_file`, `write_file`, `edit_file`, `delete_file`, `list_dir`, `grep_search`, `glob_files`, `run_command`, `web_search/fetch`, `devswarm_post_message/status` | **仅限 `card.ownership` 命中路径** | 允许（绑定 `worktree_path` + 危险命令拦截） | 禁止（默认） | 按需 |
| `docs` | `read_file`, `write_file`, `edit_file`, `list_dir`, `grep_search`, `glob_files`, `web_search/fetch`, `devswarm_post_message/status` | **仅限 `card.ownership` 且限文档扩展名/路径** | **禁止**（或按配置开只读校验命令） | 禁止 | **开启** |
| `verifier` | `read_file`, `list_dir`, `grep_search`, `glob_files`, `git_diff/log`, `run_command`, `browser_*`, `devswarm_post_message/status` | **默认禁止修改业务源码**（仅允许向 `.swarm-qa/` 写临时测试报告） | **开启**（用于跑 `pytest`/`build`/E2E） | **开启**（用于 `dogfood-qa`） | 按需 |

2. **四道运行时硬防线（权限 + 路径 + 陈旧锚点 + 进程组）**：
   - **Canonical Path Containment**：对任意文件操作参数路径执行 `Path(base_root, rel_or_abs).resolve(strict=False)`，强制要求 `resolved.is_relative_to(allowed_workspace_root)`，拦截 `../` 越界与 Windows Junction/Symlink 逃逸。
   - **Ownership & Write-Before-Fresh-Read 门禁**：当 `frontend` / `backend` / `docs` 调用 `write_file`、`edit_file` 或 `delete_file` 时：(a) 若 `card.ownership` 非空，必须匹配至少一条 glob 规则；(b) **强制校验 `(workspace_key, file_path)` 在 `context_anchors` 中的状态**（`write_file` 同等纳入拦截，仅创建全新不存在文件可豁免）；若该文件已被外部修改或被其他会话合并标记为 `stale`，直接拒绝写入并要求先执行 `read_file` 重新锚定（`fresh`）后再写。
   - **Command Guard, Post-Command Anchor Rescan & Process Group Tracking**：`run_command` 强制在 `worktree_path` 下执行，前置复用 `core/guards.py` 的 `is_destructive_command`，记录子进程 PID 至活跃表（超时/取消时 `taskkill /PID /T /F` 彻底回收）。**命令执行完毕后**，自动检查工作区变更文件（`git status --porcelain` 与文件 mtime/SHA256 比对），将受影响文件的 `context_anchors` 刷新或标记为 `stale` 并发射 `context.stale.detected` / `context.grounded` 事件。
   - **Architect Read Cap Guard**：继续保留总控 Architect 每轮/每 Run 最多 `3` 次定向只读探路（`read_file`/`list_dir`），超过即拦截并引导派发 `researcher` 卡片。

---

### 4.7 WebSocket 实时事件流与 REST API 契约（彻底取代 4s 轮询）

选型结论：**以 WebSocket（`/ws/events`）为主通道 + `/api/v1/...` HTTP REST 为状态查询/命令入口**。
- 相比 SSE，WebSocket 天然支持全双工（前端可发 `subscribe_session`、`ping`、`cancel_run`、甚至流式取消），在 Electron 固定 Chromium 环境下无代理兼容隐患。
- **WebSocket 鉴权握手（`POST /api/v1/auth/ws-ticket`）**：由于浏览器原生 `WebSocket` API 不支持附带自定义 `Authorization` 请求头，前端在建连前先通过 REST（携带 `Authorization: Bearer <stdin_token>`）调用 `POST /api/v1/auth/ws-ticket` 换取**一次性短时效 Ticket**（TTL 30s、单次使用即作废），再以 `ws://127.0.0.1:<port>/ws/events?ticket=<ws_ticket>` 建立连接，既防止本地未授权进程窃听流，又不泄露主 Token。
- **统一事件信封契约（Event Envelope，三方 100% 对齐）**：

```json
{
  "seq": 1042,
  "ts": 1796189900.123,
  "project_id": "proj_abc123",
  "session_id": "ses_xyz789",
  "run_id": "run-a1b2c3d4",
  "card_id": "card-f1e2d3",
  "actor": "frontend",
  "type": "tool.started",
  "payload": {
    "call_id": "call_991",
    "tool": "edit_file",
    "summary": "path=src/components/Board.tsx",
    "args": { "path": "src/components/Board.tsx" }
  }
}
```

- **统一事件 `type` 枚举**：
  - 流式推理：`llm.delta`、`llm.done`（通过 `actor` 字段区分 `"architect"` 与各子角色；**高频 `llm.delta` 仅写入内存环形缓冲区，不落 SQLite，避免 WAL 写放大**）
  - 会话生命周期：`session.created`、`session.updated`、`session.forked`、`session.archived`
  - 编排与状态流转：`run.updated`、`wave.updated`、`card.updated`、`board.message.created`、`merge.updated`、`git.status.changed`
  - 工具执行：`tool.started`、`tool.completed`（失败时在 `payload` 携带 `error: true` 与 `error_message`；直喂右栏 `ToolLogsDrawer` 并持久化至 `tool_execution_logs`）
  - 防幻觉与记忆：`context.health.updated`、`context.stale.detected`、`context.grounded`、`memory.updated`
- **断线恢复与快照兜底**：前端记录收到的最大 `seq`，重连时发送 `resume_since: seq`；若未超出内存环形缓冲区窗口则直接回放增量事件，若超出窗口则触发 `GET /api/v1/sessions/{id}/snapshot` 一次性全量校准。

- **核心 REST API 路由总表（统一前缀 `/api/v1`）**：
  - **鉴权与健康**：`GET /api/v1/health`、`POST /api/v1/auth/ws-ticket`
  - **项目与工作区**：`GET/POST /api/v1/projects`、`GET/DELETE /api/v1/projects/{id}`、`GET /api/v1/projects/{id}/git-status`
  - **多会话、快照与防幻觉接口**：
    - `GET/POST /api/v1/projects/{id}/sessions`、`GET/PATCH/DELETE /api/v1/sessions/{id}`
    - `POST /api/v1/sessions/{id}/turns`（向总控发送消息+附件）、`POST /api/v1/sessions/{id}/fork`（基于检查点 Fork 干净会话）
    - `GET /api/v1/sessions/{id}/snapshot`（全量状态校准：session + runs + cards + board + grounding + memory）
    - `GET /api/v1/sessions/{id}/grounding`、`POST /api/v1/sessions/{id}/reground`（锚点重校验/刷新）
    - `GET/POST/PATCH /api/v1/sessions/{id}/memory`（读取/置顶/废止 `working_memory_items`）
    - `GET/POST /api/v1/sessions/{id}/references`（显式只读跨会话摘要引用）
    - `GET /api/v1/sessions/{id}/evidence`（证据台账查询与核验）
  - **Run / Card / Board / Merge**：复用并升级原 `plugin_api.py` 语义至 `/api/v1/runs/...`（含 `approve`、`mode`、`pause`、`resume`、`cards`、`comments`、`messages`、`merges/{merge_id}/retry`、`batch-delete`）
  - **独立配置中心与附件**：`/api/v1/providers`（含连接测试与本机 `~/.hermes` 只读导入）、`/api/v1/roles`、`/api/v1/search`、`/api/v1/skills`、`/api/v1/mcp`、`/api/v1/attachments`

---

### 4.8 独立本地数据目录与凭据存储方案

1. **Windows 独立数据目录结构**：
   默认根路径 `%LOCALAPPDATA%\DevSwarmDesktop\`（可通过环境变量 `DEV_SWARM_HOME` 重定向，方便多环境隔离与集成测试）：

   ```text
   %LOCALAPPDATA%\DevSwarmDesktop\
   ├── config\
   │   ├── settings.json           # UI主题、默认模式、并发上限、默认预算、防幻觉严格度
   │   ├── providers.json          # 供应商元数据（id/type/base_url/models/enabled，不含明文 Key）
   │   ├── role_profiles.json      # 7角色配置（provider_id/model/reasoning_effort/tools/mcp_ids）
   │   ├── search.json             # 搜索源配置与优先级（不含明文 Key）
   │   ├── mcp_servers.json        # Swarm专属 MCP Server 列表（敏感 env 存 secret_ref，不存明文）
   │   └── secrets.dpapi           # Windows DPAPI 密文凭据库
   ├── db\
   │   ├── swarm.db                # SQLite WAL 主库（Project/SwarmSession/Run/Wave/Card/ChatTurns/Anchors/Evidence/Cost）
   │   ├── swarm.db-wal
   │   └── swarm.db-shm
   ├── skills\                     # 用户导入的 Swarm-Only Skills（按 global/ 或 <role>/ 组织）
   ├── attachments\                # 剪贴板贴图 & 上传附件落盘目录（按 session_id 分目录）
   ├── wt\                         # Git Worktree 短路径根（规避 Windows MAX_PATH）
   │   └── <proj_8hex>\
   │       ├── _merge_staging\     # 项目级串行两级 Merge Queue 专用 staging worktree
   │       └── <sess_8hex>\        # 会话/卡片级独立 worktree
   ├── cache\                      # 模型列表缓存、MCP 工具 Schema 缓存
   └── logs\
       ├── backend.log             # 滚动日志（脱敏过滤器强制打码 Bearer/API Key）
       └── sidecar-crash.log
   ```

2. **凭据安全存储方案（Windows DPAPI）**：
   - **严禁明文落盘**：`providers.json`、`search.json`、`mcp_servers.json` 中仅保存引用键（如 `credential_ref` / `env_secret_refs`，例如 `"cred:provider:openai_main"`、`"cred:mcp:github:GITHUB_TOKEN"`），**绝对不存明文 API Key、OAuth Token 或 MCP 敏感环境变量**。
   - **安全实现方案**：由 Python 后端通过 `ctypes` 直接调用 Windows DPAPI（`crypt32.dll` 的 `CryptProtectData` / `CryptUnprotectData`），**强制传入 `CRYPTPROTECT_UI_FORBIDDEN` (`0x01`) 标志**（严禁后台线程触发任何系统弹窗卡死 Sidecar），将密文封装写入 `config/secrets.dpapi`（单元测试可注入 `MemoryVault`）。该方案零第三方 C 扩展编译依赖、绑定当前 Windows 用户、无 Electron IPC 往返延迟，且覆盖所有模型供应商、搜索源与 MCP Server 敏感 Env。
   - **前端脱敏**：任何返回给渲染进程的 API（`GET /api/v1/providers` / `GET /api/v1/mcp` 等）仅返回 `has_secret: true` 和掩码提示 `sk-****a9f2`，永不把明文密钥传回前端状态树。

---

## 五、代码组织方式建议与分期架构演进（M0 → M3）

### 5.1 代码组织方式对比与推荐

| 维度 | 选项 A：新建独立仓库 `dev-swarm-desktop`（**推荐**） | 选项 B：在 `E:\vscode\hermes-dev-swarm` 原地改 Monorepo |
|---|---|---|
| **与原插件的冲突风险** | **零冲突**：`E:\vscode\hermes-dev-swarm` 保持为纯净、已通过 35/35 单测与 `hermes plugins validate` 的 Hermes 插件历史版本；独立仓库自由演化多会话、DPAPI 凭据库、Electron 工程。 | **高摩擦**：Hermes 插件验证器会扫描根目录结构；同时保留 Hermes 插件入口（`__init__.py`、`plugin.yaml`、`desktop/plugin.js`）与独立引擎会导致双套配置与双套生命周期维护成本。 |
| **依赖与构建隔离** | 独立 `pyproject.toml`（Python 3.11/3.12+ 通用兼容，无需绑死 Hermes 的 3.14 精确锁）+ 独立 `package.json`（Electron/React/Vite/TS）。 | 需要处理根目录与子目录多语言构建、测试与打包脚本混杂。 |
| **迁移成本** | 一次性精确拷贝 `core/`、`roles/`、`role_skills/`、`tests/` 启动迁移（约 15 分钟），随后按需演进。 | 需拆目录并重写现有插件测试路径。 |

**明确推荐**：**新建独立仓库 `E:\vscode\dev-swarm-desktop`**，一次性迁入核心资产并保持原 `E:\vscode\hermes-dev-swarm` 仓库只读封存（或仅做插件时代维护）。

#### 推荐独立仓库目录结构

```text
dev-swarm-desktop/
├── apps/
│   └── desktop/                    # Electron + React + TypeScript + Vite 前端工程
│       ├── electron/               # Electron 主进程（窗口、Sidecar 托管、JobObject、DPAPI/剪贴板兜底）
│       ├── src/                    # React 三栏工作台、OpenDesign 精灵、设置中心、WS Store
│       └── package.json
├── backend/                        # 独立 Python FastAPI + AgentRuntime 后端
│   ├── dev_swarm/
│   │   ├── api/                    # FastAPI 路由（projects/sessions/runs/providers/mcp/search/ws）
│   │   ├── core/                   # 迁入并演进：db.py, orchestrator.py, guards.py, merge_queue.py, skill_loader.py
│   │   ├── runtime/                # 新增：AgentRuntime, LocalWorkerLoop, ToolSandbox, EventBus, WorktreeManager
│   │   ├── providers/              # 新增：LLMGateway (OpenAI/Anthropic/Gemini), DpapiVault
│   │   ├── integrations/           # 新增：MCPManager, WebSearchRouter (Tavily/Brave/Exa/Firecrawl/DDG)
│   │   ├── roles/                  # 迁入并演进：registry.py, role_skills/
│   │   └── storage/                # 新增：AppPaths, ConfigStore, AttachmentStore
│   ├── tests/                      # 迁入并扩充的 pytest / unittest 全量套件
│   └── pyproject.toml
├── scripts/                        # 开发联调脚本、Windows Python 内嵌打包与 electron-builder 配置
└── README.md
```

---

### 5.2 分期架构演进路线（M0 → M3）

| 阶段 | 核心架构目标 | 关键交付物 | 架构门禁 / 验证标准 |
|---|---|---|---|
| **M0：架构定型与界面设计** | 冻结 01/02/03 号架构契约；完成独立桌面端全套 OpenDesign 设计稿并确认决策项。 | - 拍板 D1–D6 架构决策<br>- 冻结 REST + WS 事件 Schema 与 SQLite Schema<br>- 完成 OpenDesign 三栏 + 配置中心高保真设计稿 | 设计师与评审官确认无跨文档契约冲突；用户批准架构决策清单。 |
| **M1：最小闭环骨架（MVP）** | 跑通 Electron 壳 + Python Sidecar + Project/Multi-Session + `AgentRuntime` + 总控与 7 角色协作。 | - Electron 主进程 Sidecar 启停/清理（Win32 Job Object）<br>- `AppPaths` + `DpapiVault` + `ProviderRegistry`（OpenAI兼容/Anthropic/Gemini）<br>- `AgentRuntime` + `ToolSandbox`（基础读写/终端/权限隔离）<br>- FastAPI + WS 事件流驱动 React 三栏 UI（Overview/Board/Members + 精灵） | 本地打开一个 Git 项目，新建 2 个独立 SwarmSession，配置好模型档案，总控能拆卡调度 `researcher`/`backend`/`verifier` 跑通完整一轮且右栏实时刷新。 |
| **M2：能力扩展与防幻觉全量落地** | 补齐外部工具生态、剪贴板贴图 `steer`、Worktree 并发 merge 与 5 层防幻觉底座。 | - `WebSearchRouter`（Tavily/Brave/Builtin Fetch）与 `MCPManager`（按角色绑定）<br>- Swarm-Only Skills 导入与角色绑定<br>- 剪贴板贴图落盘 + `CardDetailDrawer` 实时 `steer`<br>- `WorktreeManager` + 跨会话串行 `MergeQueue`<br>- `ContextAnchor` 过期检测与 `context.stale` 告警（对齐 `02` 号文档） | 贴图可直达运行中 Worker；并发多会话写冲突被 Worktree/MergeQueue 安全拦截；代码外部变更后 UI 准确提示上下文陈旧。 |
| **M3：Windows 打包、稳定性与交付** | 工程硬化、崩溃自愈与开箱即用 Windows 分发包。 | - 内嵌 Python 环境裁剪与 `electron-builder` NSIS / Portable 打包<br>- Sidecar 异常重启恢复（`reconcile_interrupted_on_startup`）与日志脱敏巡检<br>- 完整后端单元测试 + Playwright/Electron E2E 冒烟测试 | 干净 Windows 10/11 机器（无预装 Python/Node/Hermes）双击安装包即可运行；关闭应用后零残留后台进程。 |

---

## 六、需要用户最终拍板的架构决策项清单

以下 **6 项核心架构决策** 需由用户最终确认（均已给出工程推荐方案及依据）：

| 编号 | 决策项 | 备选方案 | 推荐项 | 推荐理由与若选备选方案的权衡 |
|---|---|---|---|---|
| **D1** | **桌面壳技术栈** | A. Electron + React + TS + Vite<br>B. Tauri 2 + React + TS + Vite | **A（Electron）** | 携带 ~100MB Python Sidecar 时，Tauri 的极小体积优势已大幅削弱；Electron 在 Windows 进程树托管、剪贴板原生图像兜底、Chromium 渲染一致性与全 TS 开发效率上最稳健。若选 B 需额外维护 Rust 构建链与目录式 Sidecar 封装。 |
| **D2** | **执行引擎路线** | A. 独立轻量化 Python `AgentRuntime`<br>B. 内嵌/桥接 Hermes Core Headless | **A（独立 `AgentRuntime`）** | 彻底摆脱 Hermes 3.14 锁版本、32K context 上限、`role="leaf"` 硬编码及复杂网关包袱，实现 100% 可控的角色路径沙箱、实时图文 `steer` 与多会话隔离。选 B 将长期受制于上游内部 API 变更。 |
| **D3** | **代码组织方式** | A. 新建独立仓库 `dev-swarm-desktop`<br>B. 在 `hermes-dev-swarm` 原地改 Monorepo | **A（新建独立仓库）** | 保留 `E:\vscode\hermes-dev-swarm` 现有已验证插件状态不受污染；独立仓库彻底解耦 Hermes 插件校验规范与 Electron/Python 打包工程。 |
| **D4** | **多模型供应商底层适配器** | A. 三大原生协议轻量化适配器（`openai`/`anthropic`/`google-genai`）<br>B. 引入 `litellm` 全家桶 | **A（三大轻量协议适配器）** | 覆盖 OpenAI/中转站/DeepSeek/OpenRouter/Ollama/Claude/Gemini；流式 Tool Call、缓存计费与 Reasoning Effort 可控，Windows 打包体积更小、启动更快。若选 B 则包体与冷启动时间显著增加且调试链路变深。 |
| **D5** | **本地凭据存储与冷启动导入** | A. 独立 Windows DPAPI (`secrets.dpapi`) + 可选「只读导入本机 `~/.hermes` 配置」向导<br>B. 纯明文本地 JSON 配置 | **A（Windows DPAPI 加密 + 可选冷启动导入）** | 满足 API Key 零明文落盘安全基线，同时兼顾老用户开箱即用体验（仅单向只读导入，绝不回写外部工具配置）。 |
| **D6** | **首期内置供应商与搜索源清单** | 需确定 M1/M2 原生内置优先级 | **供应商**：OpenAI 兼容（覆盖官方/DeepSeek/OpenRouter/中转/Ollama）、Anthropic、Google Gemini。<br>**搜索源**：Tavily + Brave Search + Builtin 免费 Fetch/DDG 兜底（M2 补齐 Exa / Firecrawl）。 | 该组合已覆盖当前主流开发模型的 API 接入方式与「有 Key 高质量检索 + 无 Key 零门槛兜底」的完整体验。 |
