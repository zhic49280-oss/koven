# Koven Agent — 实现架构契约（代码必须遵守）

> 设计蓝图见 `docs/design/01_architecture_tech_stack.md`（选型/接口）、`docs/design/02_multi_session_anti_hallucination.md`（数据模型）、`docs/design/03_desktop_ui_ux_design.md`（UI）、`docs/design/06_interaction_and_comms.md`（通信协议）。
> **本文件是"写代码时的规矩"**：分层、依赖方向、单一事实源、扩展点、反模式、门禁。与设计文档冲突时，设计文档优先；本文件负责把它落成可执行约束。
> 本文件里的每个路径/符号都由 `scripts/check_doc_refs.py` 校验——写进反引号的路径必须真实存在。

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

层号越小越底层；**只能向上 import 下层**：

```
 5  server_main / cli / mcp_launcher     ← 组合根（进程生命周期，只有它们能 import 全部）
 4  api                                 ← 只做 HTTP/WS 适配
 3  runtime / harness / tools / evolution
 2  core / roles / skills
 1  storage / providers / integrations / secrets
 0  schemas                             ← 唯一横切层：谁都可以 import，它不 import 任何人
```

层内职责（目录即架构）：

```
api (4)           routes · deps · ws 适配 · models（模型元数据入口）

runtime (3)       agent_runtime · worker_loop · controller_loop · tool_sandbox
                  verifier_flow · event_bus · interfaces

harness (3)       loop · tools(REGISTRY) · executor · guardrails · delegation
tools (3)         builtin_tools · web_tools · disabled（tools.disabled 生效值）

core (2)          db · migrations · orchestrator · mode_policy · session_manager
                  merge_queue · evidence_gate · skill_loader · lock_manager · worktree
                  token_meter · memory_compactor · session_export
                  四道防线：path_guard · ownership · write_guard · tool_guard · guard_errors

storage (1)       paths · app_config · model_catalog · layout · runtime_settings
providers (1)     vault · gateway · catalog · model_metadata · reasoning · adapters/
integrations (1)  web_search · mcp_catalog · mcp_client · browser_runtime · browser_engine
secrets (1)       catalog · service · probe · cli_import

schemas (0)       唯一横切层：谁都可以 import，它不 import 任何人
```

### 2.1 依赖规则（`scripts/check_import_layers.py` 强制）

| 层 | 目录 | 允许 import | 禁止 import |
|---|---|---|---|
| 5（组合根） | `server_main` / `cli` / `mcp_launcher` | 全部 | 被任何层 import |
| 4 | `api` | 其余全部 | — |
| 3 | `runtime` / `harness` / `tools` / `evolution` | 0–3 层 | `api`；`harness` 只允许 `runtime.interfaces` 契约，不得 import runtime 具体实现 |
| 2 | `core` / `roles` / `skills` | `storage`, `schemas`, `providers`（仅 vault 抽象） | `api`, `runtime`, `tools`, `harness` |
| 1 | `storage` / `providers` / `integrations` / `secrets` | `schemas`（+ 同层按需） | `core`, `roles`, 3 层以上 |
| 0 | `schemas` | 仅 stdlib + pydantic | 其余内部模块 |

**任何环依赖一律 FAIL**（`core → runtime → core` 这类必须在接口层打断，用 Protocol / 回调注入）。

> 包根进程入口 `backend/koven/server_main.py` 是**组合根（第 5 层）**：允许 import 所有层，
> 但任何层反向 import 它都算违规。它只负责进程生命周期（握手、端口、Job Object），
> 不放业务逻辑。
>
> `harness` 与 `runtime` 同为第 3 层，但**互相不 import**：两者只共享
> `runtime/interfaces.py` 的数据契约与 `core/` 的防线实现，由组合根注入具体实现。

### 2.2 硬性约定

- `api/*` **不允许**出现 SQL、`subprocess`、LLM 调用、文件读写；只能调 `core`/`runtime` 的对外门面。
- `core/*` **不允许** `await` LLM 或子进程；它是同步、可单测的领域逻辑。
- 写库只走 `core/db.py` 与 `core/migrations.py`；任何模块不得自建 sqlite 连接（`storage/paths` 除外）。
- 所有 LLM 调用只走 `providers/gateway.py`；任何适配器不得被 `runtime` 直接 import（只允许 `stream_chat` 接口）。
- 运行时设置的生效值只经 `backend/koven/storage/runtime_settings.py` 读取（terminal / browser /
  `web.extract.char_limit` / `tools.disabled` / `plugins.enabled`）；工具与集成层不再各留一份默认值。
- 浏览器候选与降级只在 `backend/koven/integrations/browser_engine.py` 一份：搜索的 browser 档与
  内置 MCP 浏览器都调它，`browser.engine`（`auto` / `chromium` / `chrome` / `msedge`）的语义不在两处各写一遍。
- **工具执行的拦截逻辑不在 `tools/`，也不各写一份**：四道防线（ownership 判定 / Write-Before-Fresh-Read /
  canonical 路径围禁 / 执行后重扫）的唯一实现在 `core/`——
  `backend/koven/core/path_guard.py`、`backend/koven/core/ownership.py`、
  `backend/koven/core/write_guard.py`、`backend/koven/core/tool_guard.py`（门面）与
  `backend/koven/core/guard_errors.py`（`GuardBlocked` + 稳定错误码）。
  `backend/koven/runtime/tool_sandbox.py` 与 `backend/koven/harness/executor.py` **共用同一份实现**：
  执行前 `check_target()`，执行后 `sync_after_write()` / `scan_changes()`；
  `tools/` 只声明 schema 与 `activity_kind`，不写拦截。
- 密钥明文只在 `secrets/service.py` → `secrets/probe.py` 的内存路径上流动；对外只给掩码，
  写路径一律委托 `providers/vault.py`（DPAPI），任何模块不得自行解密。

---

## 3. 前端分层与依赖方向

```
apps/desktop/electron/      (main, preload, sidecar, ipc_handlers)
   │  contextBridge 暴露 window.ds = { baseUrl, token, pickDirectory, openInExplorer, readClipboardImage }
   ▼
apps/desktop/src/api/       (client.ts, wsClient.ts)      ← 唯一允许 fetch/WebSocket 的地方
   ▼
apps/desktop/src/stores/    (workspaceStore.ts, …)        ← 唯一允许保存跨组件 UI 状态的地方
   ▼
apps/desktop/src/ui/         (shell, workbench, settings, states, assets, primitives)
   ▼
apps/desktop/src/ui/styles/tokens.css + apps/desktop/src/types/ + apps/desktop/src/i18n/
```

- 组件**不得**直接 `fetch` 或 `new WebSocket`；一律通过 `apps/desktop/src/api/client.ts` 与 `apps/desktop/src/api/wsClient.ts`。
- 组件**不得**跨 feature 直接 import 内部子组件；共享件提升到 ui/primitives 或 ui/shell，不复制一份。
- 服务端状态归 TanStack Query / store，UI 状态归 external store；**同一份数据不得两处缓存**。
- 颜色/字号/间距只允许 `docs/design-system-v5/DESIGN.md` 与 `docs/design-system-v5/tokens.css` 导出的变量；新 UI 不得引用退役的 `--ds-*`。
- 桌面表现层唯一入口是 `apps/desktop/src/ui/`；它只能依赖 `src/api`（REST/WS 适配）、`src/lib`（纯逻辑）、`src/stores`、`src/types`、`src/i18n`，禁止 `src/components`、`electron/`、`backend/`，禁止直接 `fetch`/`new WebSocket`。`scripts/check_ui_layers.py` 守这条线。
- 所有角色肖像通过 `apps/desktop/src/ui/assets/RoleAvatar.tsx` 渲染（符号来自 Precision Foundry v5 assets），禁止在视图里手绘 SVG。
- 提供方图标**不得**在前端手写 id → 图片映射：`providerIcons.ts` 由 `providers/catalog.py` 的 `logo_id` 生成，
  门禁见 §4.3。

---

## 4. 单一事实源（改一处必须同步另一处，且有门禁）

| 契约 | 权威位置 | 镜像 | 门禁 |
|---|---|---|---|
| 前后端类型 | `backend/koven/schemas.py`（Pydantic，第 0 层） | `apps/desktop/src/types/swarm.ts` | `scripts/check_schema_sync.py`（`P0-06`） |
| 数据库结构 | `backend/koven/core/migrations.py` | `docs/design/02_multi_session_anti_hallucination.md` 的 DDL（只读基线 + `AMENDMENTS`） | 迁移幂等测试（`P2-01`） |
| WS 事件 | `backend/koven/schemas.py` 的 `WsEventType` / `WsEventEnvelope` | `apps/desktop/src/types/swarm.ts` 联合类型 + `wsClient` reducer | `scripts/check_schema_sync.py` |
| 提供方入口 | `backend/koven/providers/catalog.py` 的 `ProviderEntry` | 前端只消费 `GET /api/v1/providers/catalog` | `scripts/check_assets.py`（`logo_id` ↔ 图标文件） |
| 模型上下文窗口 | `backend/koven/storage/model_catalog.py`（`<home>/model_catalog.json`） | 无（运行时单点查询） | `pytest backend/tests/test_model_catalog.py` |
| 运行时设置生效值 | `backend/koven/storage/runtime_settings.py`（`describe_runtime_settings`） | 启动日志 / 工具 / 浏览器 / 插件加载 | 各消费点单测 + `scripts/check_settings_consumers.py` |
| 搜索降级轨迹 | `backend/koven/integrations/web_search.py` 的 `SearchOutcome` | `POST /api/v1/search` 原样返回 `source` / `degraded` / `attempt_details` / `failures` / `skipped` | 搜索路由与 UI 轨迹单测 |

> 通信协议的权威定义在 `docs/design/06_interaction_and_comms.md`；`board_messages` 的 `kind` 枚举在 `schemas.py` 与 DB CHECK 约束两处必须一致。

### 4.1 提供方目录（`providers/catalog.py`）

同一条「Codex」曾经在三个页面呈现三种状态，根因是三处各有一份清单。现在只有一份：

- **唯一事实源**：`backend/koven/providers/catalog.py` 的 `build_catalog()` 把
  OAuth 订阅（`providers/oauth/registry.py`）、官方 CLI 登录（`backend/koven/secrets/cli_import.py`）、
  API Key 预设（`backend/koven/config/provider_presets.json` + `backend/koven/config/secrets_catalog.json`）
  读成同一份 `ProviderEntry` 列表；同一 id 只保留一条（优先级 oauth > cli > subscription > api_key > local）。
- **`auth_kind` 与 `surface` 必须分开**：`auth_kind` 是「怎么拿到凭据」（`oauth` / `cli` /
  `subscription` / `api_key` / `local`），`surface` 是「用户在哪一栏看到它」
  （`subscription_login` / `official_cli` / `api_key` / `local`）。反例：OpenRouter 的 OAuth 换回来的是
  普通 API Key——`auth_kind=oauth` 但 `surface=api_key`，放进「登录与订阅」就是在骗用户。
- **端点**：`GET /api/v1/providers/catalog`（`backend/koven/api/oauth.py`）。前端不允许再写清单或 id 映射。
- **`logo_id`**：图标文件名等于 `logo_id`（允许同品牌多入口共用一张图，见 §4.3）。

### 4.2 模型元数据（窗口只在 `model_catalog`）

压缩阈值要按「真实窗口」算比例，之前没有任何窗口来源，只能拿供应商类型默认值估算。现在：

- **唯一事实源**：`backend/koven/storage/model_catalog.py`，落点 `<home>/model_catalog.json`
  （与 `config.yaml` 同级；`key = "<provider_id>/<model>@<base_url>"`），原子写 + 跨进程锁；
  读不到就是空表，**未知模型返回 `None`，绝不编默认窗口**。
- **采集**：`backend/koven/providers/model_metadata.py` 只在这里发网络请求——
  供应商 `/models` 元数据 + `https://models.dev/api.json`（4 小时缓存，`KOVEN_MODELS_DEV_URL` 可指镜像）。
  拿不到就把原因带回，不写脏数据。
- **入口**：`GET /api/v1/models/meta` / `POST /api/v1/models/refresh`（`backend/koven/api/models.py`）；
  CLI `koven models list` / `koven models refresh`。
- **取值优先级**（`backend/koven/runtime/agent_runtime.py`）：`spec.context_window` →
  `model_catalog`（真实来源，可参与折叠）→ `config.agent.context_window` → 供应商类型默认值（估算，不折叠）。

### 4.3 资源目录（一个概念一个落点）

- 提供方品牌图：`apps/desktop/src/assets/providers/<catalog_id>.<png|ico>`，id 只能来自
  `backend/koven/providers/catalog.py`；国内/国际站、`-openai` 兼容端点共用一张图，不按站点复制。
- 工具图标若与 provider 重复，删掉，用 `logo_id` 指向 providers；跨 `tools/` 与 `providers/` 的同一张图算违规。
- 产品自身 logo 放 `apps/desktop/src/assets/brand/`（不属于 provider 域）。
- 门禁：`scripts/check_assets.py`——文件名必须是 catalog id、内容不得重复（md5）、
  缺图必须显式走 monogram 豁免、`providerIcons.ts` 的别名表必须与 `logo_id` 完全一致。

### 4.4 资源与元数据的唯一事实源

同一个概念只允许一个落点；下面四类东西改之前先对照，别在 `api/`、前端或工具层再复制一份：

- **提供方目录与品牌图**：目录唯一事实源是 `backend/koven/providers/catalog.py`（`build_catalog()` 产出
  `ProviderEntry`），图标是 `apps/desktop/src/assets/providers/<catalog_id>.<png|ico>`，文件名必须等于
  `logo_id`；前端 `providerIcons.ts` 是生成物，不手写 id → 图片映射。门禁 `scripts/check_assets.py`。
- **模型窗口**：唯一事实源是 `backend/koven/storage/model_catalog.py`，落点 `<home>/model_catalog.json`，
  key 为 `<provider_id>/<model>@<base_url>`；采集只发生在 `backend/koven/providers/model_metadata.py`
  （供应商 `/models` + models.dev，4 小时缓存），入口 `backend/koven/api/models.py` 与 `koven models` 子命令。
  未知模型返回 `None`，**不补「差不多」的默认窗口**。
- **运行时设置**：`backend/koven/storage/runtime_settings.py` 是唯一读取口径——默认值、越界夹紧、
  `browser.engine` 旧值别名都在这里；启动时 `describe_runtime_settings` 打印实际生效值。
  `backend/koven/storage/app_config.py` 只负责 schema / 默认模板，不算消费点。
- **插件启停**：界面开关持久化在 `<home>/config/plugins.json`；`config.yaml` 的 `plugins.enabled` 是
  加载白名单，两者是**交集**，互不覆盖。

新增一个概念（provider / 工具 / 设置项 / 列表）前先回答三个问题：还会出现在哪些页面/端点；
唯一事实源放哪一层；哪条测试或门禁会在它漂移时变红。

### 4.5 搜索降级轨迹（`POST /api/v1/search`）

搜索不再用 5xx 表示「全挂了」。全部源失败时返回 200 + 空 `results`，并带上可解释的轨迹：

- `source` / `used_source`：真正命中的源（回退后也能看出是哪一家，不是只看首选）；
- `degraded`：本次是否发生过回退；
- `attempt_details`：每档一条 `{source, ok, count, latency_ms, ...}`；
- `failures`：失败源的结构化 `{source, code, message, status_code, latency_ms}`；
- `skipped`：配置态跳过（`DISABLED` / `MISSING_KEY`），不是运行时失败。

实现入口是 `backend/koven/integrations/web_search.py` 的 `SearchOutcome`；`backend/koven/api/search.py`
只做 HTTP 映射。前端搜索页与聊天工具行直接展示这份轨迹，不自行推断「为什么没结果」。

---

### 4.6 上下文与压缩（**agent 的核心**，改动前先读这一节）

上下文 = 每次请求真正发出去的 `messages`。它不是一个池子，而是**两条流合并**：

| 流 | 权威位置 | 谁维护 |
|---|---|---|
| 对话正文 | `chat_turns.content` | `_chat_history`（`api/swarm_service.py`） |
| 工具调用与结果 | `chat_turns.segments` + `tool_execution_logs.result_summary` | 同上，`role=tool` + `tool_calls` 成对注入 |

- **工具结果必须跨轮保留**：只回传正文等于让 agent 忘掉自己查过什么（会重复搜索、结论失真）。
  注入时读的是 `result_summary`，所以被 `/prune` 换成占位行的，下一轮注入的就是占位行。
- **体积上限三层**（对齐 Hermes 的工具结果管理实现）：
  1. 单条工具输出 100,000 字符、单轮合计 200,000，按窗口 15%/30% 缩放（下限 8k/16k）；
  2. 超限写 `<home>/cache/spillover/<sha1>.txt`，结果里换成「已落盘 + 路径 + 头尾预览 + `read_file` 续读」；
  3. 注入预算是 `CHAT_TOOL_HISTORY_CHARS = 60000`，超了**成对淘汰最旧工具消息**（assistant.tool_calls 与 role=tool 必须一起删，否则 provider 400），正文不截。
- **token 口径以 provider 为锚**：`providers/gateway.py` 拿到真实 `prompt_tokens` 后经
  `providers/usage_hooks.py` 交给 `core/token_meter.record_provider_usage`，锚点带内容指纹
  （seq + role + content + is_compacted + 长度）。历史被压缩/裁剪/重生成 → 指纹不匹配 → 锚自动失效，
  退回估算（`baseline="estimated"`），绝不会拿旧的 `prompt_tokens` 覆盖已经变短的历史。
- **压缩只有两条腿，顺序固定**：
  1. `POST /api/v1/sessions/{id}/prune`：裁「可重放」的旧工具输出（`tools/prune_policy.py` 从注册表按
     `activity_kind ∈ {reading, searching}` 推导），保留最近 3 轮、失败结果、`run_command`（DoD 证据）、
     `koven_*` 与 `memory` 一律不动；每次裁剪写 `tool_prune_runs` 审计表。
  2. `POST /api/v1/sessions/{id}/compact`：`fold(force=True)` 折叠早期正文（`core/memory_compactor.py`），
     窗口只认 `model_catalog`，查不到时 `window=null` 且不给百分比。
- **不许静默**：两个接口都返回真实 `before/after`；`pruned_items=0` 必须带 `reason`；
  手动与自动共用同一套算法，差别只是触发时机。
- **会话用量**：`GET /api/v1/sessions/{id}/usage`（`api/session_usage.py`）返回
  `context{used_tokens,window,ratio,baseline,anchored_at_seq}` / `cache{prompt_tokens,cached_tokens,hit_ratio}` /
  `speed{completion_tokens,latency_ms,tokens_per_second}`。**没有数据就是 `null`**，窗口查不到时
  `sources.window="unavailable"`，UI 必须显示「未知」而不是 0%。
- 排查工具：`python scripts/dump_prompt.py "<一句话>"` 会按真实装配链路打印某条消息完整的 payload
  （`messages` + `tools`），想核对「到底发给了什么」只看它。

## 5. 扩展点手册（加东西时照这个改，不要另起炉灶）

### 5.1 加一个角色（如 `mobile`）
1. `backend/koven/roles/profiles.py` → 加 `RoleProfile` 默认值（含 `accent`/`tools`/`skills`）。
2. `backend/koven/roles/registry.py` → 只读角色加进 `WRITE_FORBIDDEN_ROLE_IDS`；`role_toolsets()` 决定工具集。
3. `docs/design/sprite_preview/sprite_data.js` → 加 `ROLE_CATALOG` 条目 + `SPRITE_BODIES` 几何 → 跑 `scripts/check_sprite_contrast.py`。
4. `backend/koven/roles/role_skills/<id>/*.md` 阶段技能。
5. 前端无需改：阵列与 Members 由 `ROLE_CATALOG` 驱动。
6. 门禁：`scripts/check_sprite_contrast.py` + `scripts/check_role_palette.py` + `pytest backend/tests/test_role_profiles.py`。

### 5.2 加一个模型供应商
1. `backend/koven/providers/adapters/<name>.py` 实现 `stream_chat(...) -> AsyncIterator[NormalizedChunk]`。
2. `backend/koven/providers/gateway.py` 注册协议类型。
3. `backend/koven/providers/catalog.py` 加条目：`id` / `logo_id` / `auth_kind` / `surface`（见 §4.1）——
   **不要**在 `api/schemas.py` 里再加 `ProviderType` 枚举，前端也不写清单。
4. 图标放 `apps/desktop/src/assets/providers/<catalog_id>.png`（§4.3）。
5. 窗口数据走 `koven models refresh`（§4.2），不要手填。
6. 门禁：`scripts/check_assets.py` + `respx` 流式工具调用分片单测（`P3-02`）。

### 5.3 加一个 MCP
1. `backend/koven/integrations/mcp_catalog.py` 的 `CATALOG` 加条目（`transport`/`command`/`needs_runtime`）。
2. `backend/koven/integrations/mcp_client.py` 自动探测运行时；缺 `npx`/`uvx` 必须返回结构化诊断，不许静默失败。
3. 前端目录页由 `GET /api/v1/mcp/catalog`（`backend/koven/api/mcp.py`）驱动，无需改组件。

### 5.4 加一个原子工具
1. `backend/koven/tools/builtin_tools.py` 定义 schema + `activity_kind` 映射；`backend/koven/harness/tools.py`
   的 `REGISTRY` 登记同一实现（harness 与 runtime 共用）。
2. **不要**在工具里写拦截：路径/Ownership/Fresh-Read/危险命令由 `core/` 的四道防线统一处理（§2.2）；
   新工具只是「路径参数名字」需要登记到 `backend/koven/core/path_guard.py` 的 `PATH_ARG_TOOLS` / `WRITE_PATH_TOOLS`。
3. `backend/koven/schemas.py` 的 `ActivityKind` 若要扩展，前后端同步（`check_schema_sync.py`）。
4. 门禁：工具单测（含越界、二进制、超时）+ `scripts/check_settings_consumers.py`（若新增设置开关）。

### 5.5 加一个 WS 事件
1. `backend/koven/schemas.py` 的 `WsEventType` 加常量（带 `payload` schema）。
2. `apps/desktop/src/types/swarm.ts` 联合类型加分支 + `apps/desktop/src/api/wsClient.ts` reducer。
3. 前端消费方必须**只读 payload**，不得自行推断状态。
4. 门禁：`scripts/check_schema_sync.py`。

### 5.6 Worktree 生命周期（`backend/koven/core/worktree.py`，`P2-04`）
1. 路径只用 `<KOVEN_HOME>/wt/<proj_8hex>/<sess_8hex>`，`short_path()` 断言总长 `< 90`；别在项目深层建 worktree，也别为省事放宽上限。
2. 顺序固定：`create` →（可选）`link_deps` 用 junction 只读复用主仓 `node_modules`/`.venv`/`.next`/`target` → `remove` 内部先 `unlink_deps`、再 `git worktree remove --force`、最后 `git worktree prune`；删除会话前一律走 `remove()`。
3. **禁止**复制依赖、在 worktree 内 `npm install`，**禁止**对 junction 递归删除（必须 `os.rmdir` 摘链接本身）；`shutil.rmtree` 看似安全也只是当下实现细节，别押注。
4. 门禁：`pytest backend/tests/test_worktree.py`（真 git：体积 `< 1MB` 证明未复制、unlink 后主仓文件仍在、幽灵条目 prune 后消失）。

---

## 6. 反模式（每条都写明"为什么"，不是禁令清单）

| 反模式 | 为什么不行 |
|---|---|
| `api` 层里写 SQL / 调 LLM | 无法单测、事务边界失控、以后换存储要改路由 |
| `core` 里 `await` 网络 | 会持有 DB 锁或事件循环，导致 WS 卡顿（`P2-02` 的核心约束） |
| 组件直接 `fetch` | 绕过鉴权/ticket/重试策略，断线重连逻辑会分叉 |
| 前端自己推 `activity_kind` | 动作状态必须以后端事件为准，否则 UI 与真实状态漂移 |
| 两处各写一份类型 | 字段名漂移（`event` vs `type`）是 `04` 号评审里的头号问题 |
| 视图里手绘 SVG / 硬编码色 | 角色色相与对比度由门禁统一保障 |
| 在前端或 `api/` 里再写一份 provider 清单 | 同一 provider 三个页面三种状态，就是清单分叉造成的（§4.1） |
| 给未知模型补一个"差不多"的窗口 | 压缩阈值按假窗口算，等于悄悄丢上下文（§4.2） |
| 在 Worktree 里 `npm install` | 重复依赖会写穿主仓、清理时误删（见铁律） |
| 把日志塞进 `board_messages` | 通信板会被淹没，`Threads` 不可读 |

---

## 7. 门禁清单（何时跑）

**提交门禁共七条**（下表前七行，CI 同样全跑）；其余脚本按需手动跑。

| 脚本 | 作用 | 何时 |
|---|---|---|
| `scripts/check_i18n.py` | 中英 key 集合一致；`--strict` 额外扫硬编码中文 | 改文案（七门禁之一） |
| `scripts/check_ui_copy.py` | 用户可见文案不得是工程黑话（含 JSX 注释） | 改 UI 文案（七门禁之一） |
| `scripts/check_schema_sync.py` | Pydantic ↔ TS 契约（枚举/字段/可选性） | 改 `schemas.py`（七门禁之一） |
| `scripts/check_import_layers.py` | 后端分层与环依赖 | 改后端代码（七门禁之一） |
| `scripts/check_settings_consumers.py` | 设置页能改的键必须有运行时消费点 | 新增/改动设置项 |
| `scripts/check_assets.py` | 图标 = catalog `logo_id`、无重复图片、无静默缺图 | 改 provider / 图标 |
| `scripts/check_doc_refs.py` | 本文与 `INSTALL.md` 的路径/符号必须存在 | 改这两份文档 |
| `scripts/check_mode_policy.py` | `RunMode` ↔ `MODE_POLICY` 一一对应，禁硬编码模式分支 | 改运行模式 |
| `scripts/check_role_palette.py` | `RoleProfile.accent` ↔ 冻结色表 | 改角色 |
| `scripts/check_sprite_contrast.py` | 精灵色相/对比度/compact 几何 | 改精灵或 tokens |
| `scripts/check_od_views.py` | 设计稿硬约束 + 交互契约 | 改设计稿 |
| `scripts/sync_od_project.py` | 仓库 → OpenDesign 项目资产同步/漂移检测 | 出稿前 |
| `scripts/check_cli_bundle.py` | CLI wheel 与桌面 zip 的发布链路自检 | 改发布脚本 |

`scripts/` 下其余脚本不是提交门禁，按需手动跑：`scripts/build_installer.py` /
`scripts/build_setup_exe.py`（只在 GitHub Actions 出包时用，本地一律不跑）、
`scripts/e2e_real_llm.py` / `scripts/e2e_resume.py`（真机 e2e，发版前）、
`scripts/verify_mcp_catalog.py`、`scripts/measure_baseline.py`、`scripts/run_eval.py`、
`scripts/fetch_provider_logos.py` / `scripts/fetch_ripgrep.py` / `scripts/make_icon.py`（一次性资源生成）。

**提交前最小集合**（与 `AGENTS.md` 一致）：**七条门禁全过**——
`check_i18n.py --strict`、`check_ui_copy.py`、`check_schema_sync.py`、`check_import_layers.py`、
`check_assets.py`、`check_settings_consumers.py`、`check_doc_refs.py`；再跑相关 pytest。
CI 跑同一组，任何一条红都不合并。改设置项必须同时接消费点，改 provider/图标同步 `logo_id` 与图片，
改本文/`INSTALL.md` 要保证路径引用仍能落地。

> **新增设置项必须同时有消费点**：写进设置页/白名单的键，必须在 `core/ runtime/ harness/ tools/`
> 里有真实读取处；否则 `check_settings_consumers.py` 会红。`api/system_config.py`、
> `storage/app_config.py`、`storage/layout.py` 只是定义/校验/模板，不算消费点。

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
