# Dev Swarm Desktop — 实现架构契约（代码必须遵守）

> 设计蓝图见 `docs/design/01_architecture_tech_stack.md`（选型/接口）、`02`（数据模型）、`03`（UI）、`06`（通信协议）。
> **本文件是"写代码时的规矩"**：分层、依赖方向、单一事实源、扩展点、反模式、门禁。与设计文档冲突时，设计文档优先；本文件负责把它落成可执行约束。

---

## 1. 一句话

**Electron 只做壳与系统能力，所有业务在一个本地 Python 进程里，前端只通过 REST + WebSocket 与它对话。** 没有第三方服务、没有宿主框架、没有隐式全局状态。

```
┌──────────────────────── Electron 主进程（Node） ────────────────────────┐
│ 窗口/标题栏 · 原生目录选择 · clipboard 兜底 · Sidecar 生命周期 · IPC 白名单 │
└───────────────┬──────────────────────────────────────────────┬─────────┘
                │ child_process + stdin/stdout 握手              │ contextBridge (preload)
┌───────────────▼──────────────────────────────┐   ┌────────────▼─────────┐
│ Python Sidecar（uvicorn workers=1, 127.0.0.1:0）│   │ Renderer（React）    │
│ FastAPI REST + WS + AgentRuntime + SQLite     │◀──│ 只读 window.ds.* API │
└───────────────┬──────────────────────────────┘   └──────────────────────┘
                │ 子进程（git / pytest / rg / stdio MCP）
         Win32 Job Object 兜底，父进程退出即全灭
```

---

## 2. 后端分层与依赖方向（**强制**）

```
                    ┌───────────── api ─────────────┐   ← 只做 HTTP/WS 适配
                    │  routes, schemas, deps, ws    │
                    └───────┬───────────────┬───────┘
                            │               │
        ┌───────────────────▼───┐     ┌─────▼──────────────┐
        │      runtime          │     │      tools         │   ← 只被 runtime/api 调用
        │ agent_runtime,        │     │ builtin_tools,     │
        │ worker_loop,          │     │ swarm_tools        │
        │ controller_loop,      │     └─────┬──────────────┘
        │ tool_sandbox,         │           │
        │ grounding_service,    │           │
        │ memory_compactor,     │           │
        │ worktree_manager,     │           │
        │ event_bus             │           │
        └───────┬───────────────┘           │
                │                           │
        ┌───────▼───────────────────────────▼───────┐
        │              core                          │  ← 纯业务逻辑，无 IO 细节
        │ db, migrations, orchestrator, guards,      │
        │ merge_queue, skill_loader, skill_manager,  │
        │ evidence_gate, lock_manager, snapshot,     │
        │ project_manager, session_fork              │
        └───────┬───────────────────┬───────────────┘
                │                   │
    ┌───────────▼──────┐   ┌────────▼─────────┐   ┌──────────────┐
    │    storage       │   │    providers     │   │ integrations │
    │ paths, config,   │   │ vault, gateway,  │   │ mcp_manager, │
    │ attachments      │   │ adapters/*       │   │ web_search,  │
    └──────────────────┘   └──────────────────┘   │ curated,     │
                                                  │ importer     │
                                                  └──────────────┘
                            │
                    ┌───────▼────────┐
                    │  schemas/types │  ← 唯一横切层：谁都可以 import，它不 import 任何人
                    └────────────────┘
```

### 2.1 依赖规则（`scripts/check_import_layers.py` 强制）

| 层 | 允许 import | 禁止 import |
|---|---|---|
| `api` | 其余全部 | — |
| `tools` / `evolution` | `core`, `runtime`, `storage`, `providers`, `integrations`, `schemas` | `api` |
| `runtime` | `core`, `storage`, `providers`, `integrations`, `schemas` | `api`, `tools` |
| `core` | `storage`, `schemas`, `providers`(仅 vault 抽象) | `api`, `runtime`, `tools` |
| `roles` / `skills`（与 `core` 同为第 2 层） | 同 `core` | `api`, `runtime`, `tools` |
| `storage` | `schemas` | 其余业务层 |
| `providers` / `integrations` | `storage`, `schemas` | `core`, `runtime`, `api` |
| `schemas` | 仅 stdlib + pydantic | 其余内部模块 |

**任何环依赖一律 FAIL**（`core → runtime → core` 这类必须在接口层打断，用 Protocol / 回调注入）。

> 包根进程入口 `dev_swarm/server_main.py` 是**组合根（第 5 层）**：允许 import 所有层，
> 但任何层反向 import 它都算违规。它只负责进程生命周期（握手、端口、Job Object），
> 不放业务逻辑。

### 2.2 硬性约定

- `api/*` **不允许**出现 SQL、`subprocess`、LLM 调用、文件读写；只能调 `core`/`runtime` 的对外门面。
- `core/*` **不允许** `await` LLM 或子进程；它是同步、可单测的领域逻辑。
- 写库只走 `core/db.py` 与 `core/migrations.py`；任何模块不得自建 sqlite 连接（`storage/paths` 除外）。
- 所有 LLM 调用只走 `providers/gateway.py`；任何适配器不得被 `runtime` 直接 import（只允许 `stream_chat` 接口）。
- 所有工具执行只走 `runtime/tool_sandbox.py`（4 道防线在这里，不在 `tools/`）。

---

## 3. 前端分层与依赖方向

```
electron/  (main, preload, sidecar, ipc_handlers)
   │  contextBridge 暴露 window.ds = { baseUrl, token, pickDirectory, openInExplorer, readClipboardImage }
   ▼
src/api/      (client.ts, wsClient.ts, queries.ts)   ← 唯一允许 fetch/WebSocket 的地方
   ▼
src/stores/   (workspaceStore.ts)                    ← 唯一允许保存跨组件 UI 状态的地方
   ▼
src/components/  (shell, sidebar, architect, team-pane, settings, sprites, evolution)
   ▼
src/theme/ + src/types/
```

- 组件**不得**直接 `fetch` 或 `new WebSocket`；一律通过 `api/queries.ts` 与 `api/wsClient.ts`。
- 组件**不得**跨 feature 直接 import 内部子组件（`team-pane/*` 不能被 `sidebar/*` 引用）；共享件放 `components/shared/`。
- 服务端状态归 TanStack Query，UI 状态归 Zustand；**同一份数据不得两处缓存**。
- 颜色只允许 `var(--ds-*)` / `var(--role-*)`；`src/**` 内出现 `#rrggbb` 视为违规（`tokens.css` 与 `sprites.ts` 除外）。
- 所有精灵通过 `UI.sprite()` 等价组件渲染，禁止在视图里手绘 SVG。

---

## 4. 三个单一事实源（改一处必须同步另一处，且有门禁）

| 契约 | 权威位置 | 镜像 | 门禁 |
|---|---|---|---|
| 前后端类型 | `backend/dev_swarm/api/schemas.py`（Pydantic） | `apps/desktop/src/types/swarm.ts` | `scripts/check_schema_sync.py`（`P0-06`） |
| 数据库结构 | `backend/dev_swarm/core/migrations.py` | `docs/design/02` 的 DDL（只读基线 + `AMENDMENTS`） | 迁移幂等测试（`P2-01`） |
| WS 事件 | `runtime/event_bus.py` 的 `EVENT_TYPES` 枚举 | `types/swarm.ts` 联合类型 | 同 `check_schema_sync.py` |

> 通信协议的权威定义在 `docs/design/06_interaction_and_comms.md`；`board_messages` 的 `kind` 枚举在 `schemas.py` 与 DB CHECK 约束两处必须一致。

---

## 5. 扩展点手册（加东西时照这个改，不要另起炉灶）

### 5.1 加一个角色（如 `mobile`）
1. `roles/registry.py` → 加 `RoleProfile` 默认值（含 `accent`/`silhouette`/`tools`/`skills`）。
2. `docs/design/sprite_preview/sprite_data.js` → 加 `ROLE_CATALOG` 条目 + `SPRITE_BODIES` 几何 → 跑 `check_sprite_contrast.py`。
3. `role_skills/mobile/*.md` 阶段技能。
4. 前端无需改：阵列与 Members 由 `ROLE_CATALOG` 驱动。
5. 门禁：`check_sprite_contrast.py` + `pytest test_roles.py`。

### 5.2 加一个模型供应商
1. `providers/adapters/<name>.py` 实现 `stream_chat(...) -> AsyncIterator[NormalizedChunk]`。
2. `providers/gateway.py` 注册协议类型。
3. `api/schemas.py` 的 `ProviderType` 枚举 + 前端下拉。
4. 门禁：`respx` 流式工具调用分片单测（`P3-02`）。

### 5.3 加一个 MCP
1. `integrations/curated_catalog.py` 加条目（`transport`/`command`/`needs_runtime`）。
2. `mcp_manager` 自动探测运行时；缺 `npx`/`uvx` 必须返回结构化诊断，不许静默失败。
3. 前端目录页由 catalog 驱动，无需改组件。

### 5.4 加一个原子工具
1. `tools/builtin_tools.py` 定义 schema + `activity_kind` 映射。
2. `runtime/tool_sandbox.py` 加白名单与门禁（路径/Ownership/Fresh-Read/危险命令）。
3. `schemas.py` 的 `ActivityKind` 若要扩展，前后端同步。
4. 门禁：工具单测（含越界、二进制、超时）。

### 5.5 加一个 WS 事件
1. `runtime/event_bus.py` 的 `EVENT_TYPES` 加常量（带 `payload` schema）。
2. `types/swarm.ts` 联合类型加分支 + `wsClient` reducer。
3. 前端消费方必须**只读 payload**，不得自行推断状态。
4. 门禁：`check_schema_sync.py`。

### 5.6 Worktree 生命周期（`core/worktree.py`，`P2-04`）
1. 路径只用 `<DEV_SWARM_HOME>/wt/<proj_8hex>/<sess_8hex>`，`short_path()` 断言总长 `< 90`；别在项目深层建 worktree，也别为省事放宽上限。
2. 顺序固定：`create` →（可选）`link_deps` 用 junction 只读复用主仓 `node_modules`/`.venv`/`.next`/`target` → `remove` 内部先 `unlink_deps`、再 `git worktree remove --force`、最后 `git worktree prune`；删除会话前一律走 `remove()`。
3. **禁止**复制依赖、在 worktree 内 `npm install`，**禁止**对 junction 递归删除（必须 `os.rmdir` 摘链接本身）；`shutil.rmtree` 看似安全也只是当下实现细节，别押注。
4. 门禁：`pytest tests/test_worktree.py`（真 git：体积 `< 1MB` 证明未复制、unlink 后主仓文件仍在、幽灵条目 prune 后消失）。

---

## 6. 反模式（每条都写明"为什么"，不是禁令清单）

| 反模式 | 为什么不行 |
|---|---|
| `api` 层里写 SQL / 调 LLM | 无法单测、事务边界失控、以后换存储要改路由 |
| `core` 里 `await` 网络 | 会持有 DB 锁或事件循环，导致 WS 卡顿（`P2-02` 的核心约束） |
| 组件直接 `fetch` | 绕过鉴权/ticket/重试策略，断线重连逻辑会分叉 |
| 前端自己推 `activity_kind` | 七种动作状态必须以后端事件为准，否则 UI 与真实状态漂移 |
| 两处各写一份类型 | 字段名漂移（`event` vs `type`）是 `04` 号评审里的头号问题 |
| 视图里手绘 SVG / 硬编码色 | 7 角色色相与对比度由门禁统一保障 |
| 在 Worktree 里 `npm install` | 重复依赖会写穿主仓、清理时误删（见铁律） |
| 把日志塞进 `board_messages` | 通信板会被淹没，`Threads` 不可读 |

---

## 7. 门禁清单（何时跑）

| 脚本 | 作用 | 何时 |
|---|---|---|
| `scripts/check_sprite_contrast.py` | 精灵色相/对比度/compact 几何（780 项） | 改精灵或 tokens 后 |
| `scripts/check_od_views.py` | 7 张设计稿硬约束 + v2 交互契约 | 改设计稿后 |
| `scripts/sync_od_project.py` | 仓库 → OpenDesign 项目资产同步/漂移检测 | 出稿前 |
| `scripts/check_import_layers.py` | 后端分层与环依赖 | 每次提交前后端代码 |
| `scripts/check_schema_sync.py` | Pydantic ↔ TS 契约 | `P0-06` 起，每次改 schema |

**提交前最小集合**：`check_import_layers.py` + 相关 pytest；改契约再加 `check_schema_sync.py`。

---

## 8. 老仓迁移白名单（唯一的合法迁移来源）

老仓 `E:\vscode\hermes-dev-swarm` **只有下列内容允许迁入**，其余一律重写，禁止"顺手拿过来"：

| 迁移项 | 行数 | 为什么可以迁 | 迁移后必须证明 |
|---|---|---|---|
| `core/guards.py` | 92 | 6 条危险命令正则 + 判定函数，是**领域知识**，与宿主架构无关 | 正则与源仓逐字符 diff 相同；6 命中 / 9 零误报 |
| `core/merge_queue.py` | 133 | git 命令序列与失败回滚，属于"怎么操作 git"的知识 | 在真实临时仓库跑 clean/conflict/abort 三态 |
| `core/skill_loader.py` | 182 | 7 角色 × 阶段路由 + 技能预算装配规则 | 350 组路由全等、`build_worker_context` 逐字节相同 |
| `roles/registry.py` | 266 | 角色边界、读写锁、工具组等**产品定义** | 7 角色齐全、只读角色写工具硬禁 |
| `roles/role_skills/**` + `skills/**/SKILL.md` | 12 文件 / 1941 行 | 纯 Markdown 提示词内容，是本产品的核心资产 | 与源仓 `diff -r --strip-trailing-cr` 一致 |
| `tests/test_dev_swarm.py` 的用例清单 | 35 例 | 旧实现沉淀的**行为语义规格**（不是代码） | 提炼为矩阵，`P3-04` 逐条重写为真测试 |

**明确不迁（全部重写）**：

| 文件 | 行数 | 不迁理由 |
|---|---|---|
| `core/orchestrator.py` | 1539 | 深度绑定 Hermes `ctx` / 插件钩子 / 单会话模型，正是"效果不好"的根源 |
| `core/db.py` | 968 | 单会话、无 `workspace_key`、无 20 表模型，schema 已重新设计 |
| `desktop/plugin.js` | 4154 | 宿主面板单文件实现，已由 React + OpenDesign 设计稿取代 |
| `dashboard/plugin_api.py` | 620 | 宿主 dashboard 适配层，无对应物 |

> 判据：**能脱离宿主单独讲清楚的"知识"才迁；需要宿主上下文才能成立的"实现"一律重写。**
> 每迁一个文件，必须在 `docs/PROGRESS.md` 留下平价证明（diff / 等价测试），否则不予打勾。
