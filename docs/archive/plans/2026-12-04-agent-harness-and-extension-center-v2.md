# Koven 0.2 开发计划 v2：Hermes 同构的 Agent 内核 + 扩展中心

> **历史存档（2026-12-04 计划，已完成使命）**：本计划条目已按 [`docs/BACKLOG.md`](../../BACKLOG.md) §F.4 收口；现行事实来源见 [`docs/README.md`](../../README.md)。保留作施工追溯，不再维护。

> 版本：v2（2026-12-04），**替代** `2026-12-04-extension-center-and-agent-core.md`（v1 已作废）。
> 施工细则（接口/请求/断言级别）：**`docs/plans/2026-12-04-impl-spec.md`** —— 本文只讲「做什么/为什么」，
> 具体代码规格、降级矩阵、测试用例都在细则里。
> 多智能体通讯与上下文架构：**`docs/plans/2026-12-04-multi-agent-communication-design.md`** —— P2 的实现依据。
> CLI/桌面拆分（CLI 独立安装、桌面只是壳）：**`docs/plans/2026-12-04-cli-desktop-split.md`** —— 发版与启动依据。
> 性质：**施工文档**，批准前不动代码。
> v1 的问题：只写了「配置/密钥/若干 UI」，没讲清 agent 内核、家目录结构、调用层（tool invocation），
> 且把「会话 = 主 agent + 团队」误写成「单 agent、团队可选」。v2 以本机 Hermes 实际安装结构为模板重写。
> 编号：`T<阶段>.<序号>`；需要进欠账清单的落地时再按 `docs/BACKLOG.md` 登记。

---

## 0. 先纠正三个方向性错误

| v1 的错误 | v2 的正确做法 |
|---|---|
| P1 只讲「config.yaml + .env」 | P1 是**整套家目录结构 + agent harness 内核 + CLI**：客户端只是壳，装在 `D:\ruanjian\Koven`，数据与运行时全在 `%LOCALAPPDATA%\Koven\`，与 Hermes 一一对应 |
| P4 写成「单 agent，团队可选/去掉」 | **会话 = 主 agent（总控）+ 可派子代理（团队）**。团队就是 delegation 层，只是角色化、通信更丰富。**不删，改写** |
| 浏览器用 Electron CDP 自造 | 按你的要求：**Playwright / Chromium**，随包携带，离线可用 |

另外两条：

- **搜索是两个工具**：`web_search`（搜）+ `web_extract`（提取正文），Hermes 就是这个形状；现在的 `web_fetch` 只抓 HTML，没有正文提取。
- **图标 14/14**：`hindsight` 已实测拿到（`hindsight.ai/favicon.ico` 7,589 B，或 `github.com/vectorize-io.png` 1,910 B）；`brv` 这条**疑似上一轮按设计稿编的**（`docs_url` 空、`test_kind=unsupported`），实测唯一同名产品是 `brvteck.ai`（15,406 B favicon）。处理见 T6.4。

---

## 1. 架构总览（照 Hermes 抄）

```
┌──────────────────────────────────────────────────────────────┐
│  koven CLI（纯 Python，pipx / 随包 shim）                      │
│    koven serve   起引擎（本机 sidecar 或 Linux 网关）           │
│    koven chat    终端里直接开会话（不依赖桌面）                  │
│    koven doctor / config / skills / plugins / mcp             │
└───────────────┬──────────────────────────────────────────────┘
                │ HTTP + WS（127.0.0.1 或远程）
┌───────────────▼──────────────────────────────────────────────┐
│  引擎（FastAPI）                                               │
│   ├─ harness/         ← 本轮要建的内核（见 §4）                 │
│   │    loop / tools / executor / guardrails / context /       │
│   │    memory / delegation / session                          │
│   ├─ providers/       模型网关（OpenAI 兼容 / Anthropic / …）    │
│   ├─ integrations/    web_search / web_extract / mcp / search │
│   ├─ roles/           角色档案（团队）                          │
│   └─ api/             REST + WS                               │
└───────────────┬──────────────────────────────────────────────┘
                │ spawn + stdin 握手（本地）/ URL+Token（远程）
┌───────────────▼──────────────────────────────────────────────┐
│  desktop（Electron 壳，只做 UI 与窗口）                         │
└──────────────────────────────────────────────────────────────┘
```

原则：**客户端只是壳；家目录是产品；CLI 与桌面共用同一套引擎与同一份数据。**

---

## 2. 家目录结构（Hermes → Koven 对照）

Hermes 实测：47 个顶层目录 + 70 个顶层文件；`config.yaml` 40+ 段；`agent/` 398 个 Python 模块；
`skills/` 50 个；`plugins/` 8 个；`memories/MEMORY.md + USER.md`；`bin/hermes.exe`。

Koven 目标（`%LOCALAPPDATA%\Koven\`）：

| 路径 | 作用 | Hermes 对应 | 现状 |
|---|---|---|---|
| `config.yaml` | 唯一用户配置（模型/agent/搜索/工具/外观/网关） | `config.yaml` | 只有 CLI 读写，引擎不读 |
| `.env` | 密钥（明文，UI 双向同步） | `.env` | 不存在，无加载器 |
| `AGENTS.md` | 全局行为规则，注入 system prompt | `AGENTS.md` / `SOUL.md` | 无 |
| `memories\MEMORY.md` | 长期记忆（跨会话） | `memories\MEMORY.md` | 无（只有工作记忆表） |
| `memories\USER.md` | 用户画像 | `memories\USER.md` | 无 |
| `skills\<name>\SKILL.md` | 用户技能 | `skills\`（50 个） | 空目录 |
| `plugins\<id>\plugin.json` | 插件（skills + mcp + prompts） | `plugins\`（8 个） | 不存在 |
| `mcp-servers\*.json` | 自定义 MCP 定义 | `mcp-servers\` | 只有内置 catalog |
| `sessions\` | 会话导出 / 请求转储 | `sessions\` | 无 |
| `logs\` | 引擎与工具日志 | `logs\` | 空目录 |
| `cache\` | 模型/工具缓存 | `cache\` | 有目录 |
| `attachments\` | 附件 | `attachments\` | 有 |
| `workspaces\<session_id>\` | 无项目会话的工作区 | `sandboxes\` | 无 |
| `db\swarm.db` | 会话/运行/卡片/证据索引 | `state.db` | 有 |
| `gateway\state.json` | 远程网关状态 | `gateway_state.json` | 无（未跑过 serve） |
| `bin\koven.cmd` | CLI shim | `bin\hermes.exe` | 有（转发 sidecar） |
| `profiles\` | 多套配置档案 | `profiles\` | 本轮不做 |

---

## 3. 现状审计（实测）

### 3.1 阻断级

| 缺陷 | 证据 | 后果 |
|---|---|---|
| `devswarm_post_message` 恒 TypeError | `runtime/controller_loop.py:488` 把 `**data`（`run_id`/`body`/`to_roles`）传给 `orchestrator.post_message()`（要 `content`/`to_role`，`core/orchestrator.py:1497`） | 派单 100% 失败 → 卡永远 `contract` → run 永远 `planning` |
| 对话历史读错表 | `snapshot.messages` = `board_messages`（`core/db.py:1013`），真实对话在 `chat_turns` | 刷新后「0 条消息」 |
| 结果卡无数据 | `runs` 无 summary 列 | 永远「没有生成总结」 |
| 失败不落库 | `controller_loop.py:530` 只存 `name/args/ok` | 无法诊断 |
| `init_run` 无幂等 | 用户库 2 个同标题 run 相隔 5 秒 | 双 run 抢同一会话 |

### 3.2 内核现状（比 v1 描述的完整，但不成体系）

| 已有 | 位置 | 缺失 |
|---|---|---|
| 控制器多轮循环 + 流式 delta + 工具块 | `runtime/controller_loop.py:260-330`（`max_rounds` 默认 6） | 与 worker 循环重复；无统一 guardrails |
| worker 多轮 + 压缩 + steer + 预算 | `runtime/worker_loop.py:392-445`（`max_turns`、`guard_context`、`_drain_steers`） | 不能作为「主 agent」直接驱动会话 |
| 工具注册表 | `tools/swarm_tools.py`、`builtin_tools.py`、`web_tools.py` | 无统一 `harness/tools.py`；权限散在 orchestrator |
| 模型网关 + 流式 | `providers/gateway.py:220` | 无 reasoning effort 透传 |
| 记忆 | `working_memory_items` 表 | 无 `MEMORY.md` / `USER.md`，无跨会话注入 |
| 子代理 | 卡片 worker（`LocalAgentRuntime.run`） | 只能由「派卡」触发，主 agent 无法直接 delegate |
| 会话 | `chat_turns` 表 | 无标题生成、无导出、无 resume 语义 |

### 3.3 能力现状

| 能力 | 现状 |
|---|---|
| 内置工具 | `read_file / write_file / edit_file / delete_file / list_dir / search_code / run_command / git_inspect / web_search / web_fetch` |
| 浏览器 | **没有实现**（`browser` 只是角色 toolset 名） |
| 搜索 | 5 个源（tavily/brave/exa/firecrawl/builtin DDG）；**无正文提取**；**无浏览器降级** |
| MCP 目录 | 代码 9 条，UI 只展示 4 条 |
| 技能 | API 齐全，UI 0 入口 |
| 插件 | 不存在 |

---

## 4. 设计决策（ADR）

### ADR-1 家目录是产品，安装目录只是壳

引擎、CLI、桌面读同一份 `%LOCALAPPDATA%\Koven\`。安装目录只放 Electron 与随包运行时；
任何用户可改的东西不允许只存在于 `resources\sidecar\_internal\`。
首次启动播种：`config.yaml`、`.env`（模板 + 注释）、`AGENTS.md`、`memories\{MEMORY,USER}.md`、`skills\examples\`、`workspaces\`。

### ADR-2 抽一个 harness 内核，三种调用复用它

```
harness/loop.py       run_turn(messages, tools, policy) → TurnResult
harness/tools.py      注册表：schema + 权限 + activity_kind + 是否写
harness/executor.py   单轮工具执行：并行、超时、结果截断与分类
harness/guardrails.py 重复调用检测、轮次/成本上限、危险命令
harness/context.py    token 计量 + 压缩（复用 worker_loop 的 CompactionPolicy）
harness/memory.py     MEMORY.md / USER.md 注入与写回
harness/delegation.py 子代理：spawn / wait / steer / collect
harness/session.py    会话读写、标题、resume、导出
```

三种调用：
1. **chat**：会话主 agent（全量工具，含 `delegate`）；
2. **worker**：卡片子代理（角色工具集 + ownership 限制）；
3. **delegate**：主 agent 运行时派生的子代理（团队），带角色档案。

`controller_loop` / `worker_loop` 先适配到 harness（行为不变），后续再删重复实现。

### ADR-3 会话 = 主 agent + 团队（不删团队）

- 新会话默认 `mode=chat`：主 agent 直接对话、用工具；需要分工时调用 `delegate(role=…, task=…)`。
- 团队 = `delegate` 的角色化封装：`roles/registry.py` 的 7 个角色档案直接作为子代理配置（模型、工具集、只读白名单、技能）。
- 通信：主 agent ↔ 子代理（handoff/result）、子代理 ↔ 子代理（协作板）、用户 steer 直投。
- 「只读」不是会话属性：子代理默认只读；写权限 = ownership + 角色白名单；主 agent 写由 `agent.allow_writes` 控制。
- 无项目会话：自动建 `workspaces\<session_id>\`，不 git init、不建分支。

### ADR-4 内置能力不可关闭

文件读写、编辑/删除、目录列举、代码搜索、终端命令、`web_extract`、浏览器 属于应用本体，
`GET /capabilities` 返回 `disableable:false`，UI 开关置灰。MCP 与插件是可选项。

### ADR-5 浏览器：Playwright / Chromium（用户指定）

- **Python Playwright**：`pip install playwright` + `playwright install chromium`，**打包时**把 Chromium 装进
  `resources\runtime\browser`，运行时设 `PLAYWRIGHT_BROWSERS_PATH`，用户机器零下载、离线可用。
- 以 `integrations/builtin_mcp/browser_server.py` 暴露为内置 MCP：
  `browser_navigate / snapshot / click / type / press / scroll / screenshot / eval`。
- 体积代价：安装包约 +150 MB（132 MB → ~280 MB），发版说明写明；`build_runtime.py` 提供
  `--without-browser` 降级构建（此时能力标记 degraded）。

### ADR-6 搜索是两个工具（照 Hermes）

| 工具 | 职责 | 实现 |
|---|---|---|
| `web_search` | 查：title / url / snippet | 配置源（firecrawl/tavily/brave/exa）→ 内置 DDG → Playwright 打开 bing/baidu |
| `web_extract` | 取：URL 列表 → 正文 markdown + 图片链接 | 标准库 HTML→文本（`web_fetch` 升级）；403/JS 页面自动降级 Playwright 渲染后提取 |

两者都返回 `used_source` / `degraded` / `attempts`，不假成功。`web_fetch` 保留为别名一个版本。

### ADR-7 `.env` 明文 + `config.yaml` 单一事实源

`.env` 只放密钥；`config.yaml` 放所有可改配置；6 个内部 JSON 只保留内部状态
（`skills.json`、`mcp_servers.json`、`team_presets.json`）。
首次启动把 `secrets.dpapi` 迁进 `.env` 后改名，写 `migration.json` 防重复。

### ADR-8 插件定义（避免做虚）

```
plugins/<id>/
  plugin.json   {id,name,version,description,author,skills:[],mcp:[],prompts:[]}
  skills/*.md   与 skills/ 同 frontmatter
  mcp.json      可选
  prompts/*.md  可选
```

v1 只支持本地文件夹/zip 安装：校验 → 复制 → 注册 skills/MCP → 启用。不做市场。

---

## 5. 阶段与任务

> 顺序：P0 → P1 → P2 → P3 → P4 → P5 → P6。每阶段单独分支，结束跑门禁并给你演示，不打包。

### P0 · 修通链路（2 人日）

| ID | 任务 | 文件 | 验收 |
|---|---|---|---|
| T0.1 | 修 `post_message` 传参 | `runtime/controller_loop.py:487-488`：显式映射 `content=data["body"]`、`to_role=(data.get("to_roles") or [""])[0]`，去掉重复 `run_id` | 新增 `tests/test_controller_tools.py`：旧码红、新码绿；`board_messages` +1 行 |
| T0.2 | 工具失败落库 | 同上 + `_persist_turn:530` 存 `error` | DB 里能看到失败原文 |
| T0.3 | `init_run` 幂等 | `core/orchestrator.py:376` 增加 `idempotency_key` | 同参连调 2 次 → 1 个 run |
| T0.4 | 对话历史回显 | `core/session_manager.py:403` 的 `messages` 改回 `chat_turns`；新增 `GET /sessions/{id}/board` | 刷新后历史在 |
| T0.5 | 结果卡数据源 | 迁移 `runs.summary_json`；`orchestrator.py:1201` / `batch_runner.py:181` 写入 | 结果卡有结论 |
| T0.6 | 角色清单注入 | architect prompt 注入真实 `CARD_ROLES` | 模型不再产出 `auditor` |

### P1 · 家目录 + harness 内核 + CLI（6 人日）

| ID | 任务 | 细节 | 验收 |
|---|---|---|---|
| T1.1 | 家目录播种 | `storage/layout.py`：建 `AGENTS.md` / `memories\{MEMORY,USER}.md` / `skills\examples\` / `workspaces\` / `logs\` / `sessions\`；`config.yaml` 模板带注释 | 新 home 目录齐全；`doctor` 逐项 OK |
| T1.2 | `config.yaml` 加载 | `storage/app_config.py`：schema（§6.1）、默认值、点路径、原子写；`server_main` 与 `cli.main` 启动加载 | 改 yaml → 重启生效；非法值 422 |
| T1.3 | `.env` 解析与注入 | `storage/dotenv.py`（注释保留/引号/重复 key）；启动注入 `*_API_KEY/*_TOKEN/*_SECRET` | 单测覆盖；密钥只回掩码 |
| T1.4 | 密钥迁移 | `secrets.dpapi` → `.env`（一次性，写 `migration.json`） | 有 dpapi 无 env → 迁移；两者都有 → 跳过并记录 |
| T1.5 | `harness/tools.py` | 合并 builtin/web/swarm 三处 spec 成一张表（name → spec + handler + 权限 + activity） | 单测：按角色/模式返回工具集，与 `tools/list` 一致 |
| T1.6 | `harness/executor.py` | 单轮执行：并行、超时（120s）、结果截断（4000 字符）、错误分类、事件上报 | 单测：3 个并行工具不串行；超时结构化错误 |
| T1.7 | `harness/guardrails.py` | 重复调用（同参 3 次）、轮次上限、成本闸、危险命令 | 单测：重复调用被拒并给 hint |
| T1.8 | `harness/loop.py` | 统一循环：流式 delta、工具块、收口；chat/worker/delegate 复用 | controller/worker 变适配器后全量测试仍绿 |
| T1.9 | `harness/memory.py` | 启动注入 `MEMORY.md`/`USER.md`；`memory_write` 工具追加 | 单测：写后下一轮 prompt 含该条 |
| T1.10 | `harness/session.py` | 标题（首条消息 20 字）、resume、导出 `sessions\<id>.jsonl` | 单测：标题自动生成 |
| T1.11 | CLI 命令面（**主交付**） | `koven serve --stdio-handshake`（桌面握手入口）、`koven chat`（终端流式对话 + 工具）、`koven tools test <tool>`、`koven setup-browser`、`koven plugins list`、`koven mcp list`；`doctor` 加家目录与浏览器检查 | 终端 `koven chat` 读文件并回答；`koven serve --stdio-handshake` 打出 `READY {...}` |

**出口**：家目录与 Hermes 对齐；`koven chat` 在工作区读文件并回答；桌面与 CLI 共用同一份会话数据。

### P2 · 会话、团队与通讯（14 人日，详见 `2026-12-04-multi-agent-communication-design.md`）

> P2 拆三段：P2a 通讯总线（4d）→ P2b 上下文与压缩（5d）→ P2c 工作流与失控（5d）。
> 下表是总览；每个任务的数据结构、消息信封、预算算法、验收剧本都在设计文档里。

| ID | 任务 | 细节 | 验收 |
|---|---|---|---|
| T2.1 | `mode=chat` 主 agent + **补会话历史** | `swarm_service.run_turn` 走 `harness.loop`；messages 从 `chat_turns` 取最近 N 轮（现在完全不读历史，见设计 §0） | 单测：第二轮能引用第一轮内容；`runs=0` |
| T2.2 | `delegate` 工具 | `harness/delegation.py` + `devswarm_delegate(role, task, ownership?, wait?)`：spawn 子代理、可选等待、结果回填 | 单测：delegate 到 researcher 拿到结果，子代理上下文不含父正文 |
| T2.3 | 团队 = 角色化 delegation | 卡片 worker 改为 delegate 的封装；保留卡片/证据/验收（团队可见） | 现有 swarm 测试全绿（行为不回退） |
| T2.4 | 通讯总线 | `board_messages` 加 `correlation_id/requires_reply/deadline_at/priority/status`；投递幂等、超时升级、按角色/实例路由 | 单测：重复投递只执行一次；超时 5 分钟内升级 |
| T2.5 | 工作区 | 迁移 `swarm_sessions.workspace_path`；无项目会话建目录；`run_command` cwd 指向它 | 新建会话目录存在；`pwd` 正确 |
| T2.6 | 删会话级只读 | 前端删 `workspaceMode` 引用（`App.tsx:149`、`Composer.tsx:25/70`、`NewSessionDialog.tsx:41/99/144-147`、`format.ts:17`） | `typecheck` 绿；新建会话无只读项 |
| T2.7 | 只读下沉为子代理属性 | 子代理默认只读；写权限 = ownership + 角色白名单；主 agent 写由 `agent.allow_writes` 控制 | 单测：只读角色写文件被拒；主 agent 可写 |
| T2.8 | 上下文压缩统一 | 主 agent 复用 worker 的 prune/fold/trim 管线；压力 ≥0.8 或 ≥40 轮触发 | 单测：40 轮不爆；决策逐字保留 |
| T2.9 | 黑板与产物仓库 | `artifacts` 表 + facts/decisions 分区 + 未验证标注 + 冲突检测 | 单测：无 refs 的结论进不了 verified 区 |
| T2.10 | 角色能力矩阵 | `config.yaml` 的 `roles:`（模型/技能/工具/ownership）；reviewer/verifier 用不同模型 | 单测：角色用对应模型 |
| T2.11 | 失控检测 | 无进展（3 轮无新产物）、依赖环、预算中止、升级两级 | 单测：stalled / conflict 事件 |

**出口**：无项目 → 新会话 → 直接对话 → 主 agent 自己读文件 → 需要时派 researcher → 拿报告 → 继续对话；
三个剧本（天气/调研/软件）端到端跑通。

### P3 · 扩展中心（5 人日）

页面：设置 → 扩展，四个 tab `内置能力 / MCP / 技能 / 插件`。

| ID | 任务 | 细节 | 验收 |
|---|---|---|---|
| T3.1 | `GET /capabilities` | 聚合 builtin（`disableable:false`）+ mcp（9 条全量）+ skills + plugins | 单测：内置项不可关 |
| T3.2 | 内置能力 tab | 8 项卡片 + 必选徽章；computer-use 可关（默认关） | SSR 测试 8 张卡 |
| T3.3 | MCP tab | 展示全部 9 条（去掉 `CURATED_EXTENSION_IDS` 截断）+ 已安装 + 自定义 + 运行时状态 + 启停/卸载 | 渲染 9 张卡；禁用后工具列表少项 |
| T3.4 | 技能 tab | 用户技能（新建/编辑/启停/删除/打开目录）+ 内置角色技能（只读区） | 新建后 `GET /skills/route` 命中 |
| T3.5 | 插件 tab | `core/plugins.py` + `api/plugins.py`；本地目录/zip 安装；启用时注入 skills + MCP | 样例插件装/启/卸全绿 |
| T3.6 | 打开目录 | 复用 `/system/open-dir`，白名单加 `plugins` / `workspaces` | 点按钮真的打开 |

### P4 · 能力补齐（9 人日）

| ID | 任务 | 细节 | 验收 |
|---|---|---|---|
| T4.1 | 浏览器运行时（Chromium，装依赖时装） | `playwright` 进 `pyproject.toml` 的 `browser` extra；Chromium 在**安装阶段**装（桌面自动安装 CLI 时立刻 `playwright install chromium`；CLI 走 `koven setup`），首次使用仅兜底；Edge/Chrome 只作最后兜底并在 meta 标实际引擎 | 桌面装完即可 `browser_navigate`；`koven setup` 一条命令装完；`koven doctor` 显示引擎与版本 |
| T4.2 | 浏览器 MCP | `integrations/builtin_mcp/browser_server.py`：navigate/snapshot/click/type/press/scroll/screenshot/eval | 真跑 example.com：标题、正文、PNG ≥10KB |
| T4.3 | `web_extract` | 标准库 HTML→markdown（标题/正文/图片链接/链接保留），`char_limit` 与落盘全文 | 单测 + 抓 3 个真实页面 |
| T4.4 | 搜索降级链 | `web_search`：配置源 → DDG → Playwright(bing/baidu)，返回 `used_source` | 无 Key 时 ≥1 条且 `used_source=browser` |
| T4.5 | 提取降级 | `web_extract` 遇 403/JS 页面自动 Playwright 渲染再提取 | 抓一个 JS 站点成功 |
| T4.6 | computer-use | 目录条目 `windows-mcp`（uvx）与 `cua-driver` 二选一，默认关、二次确认 | 启用后可截图；禁用后工具消失 |

### P5 · 设置与输入区（4 人日）

| ID | 任务 | 验收 |
|---|---|---|
| T5.1 | 设置「通用」显示家目录树 + 打开按钮 | 点开对应目录 |
| T5.2 | 中栏顶部只留会话名（其余折叠进「详情」） | 截图 |
| T5.3 | 输入区：模型选择（真实列表）+ 思考等级（low/med/high → `reasoning_effort`） | SSR 测试 + 真跑一次 high |
| T5.4 | 附件菜单：文件/文件夹/图片/粘贴/URL | SSR 测试 |
| T5.5 | 模型列表改探测 | `GET /providers/{id}/models` 写回；失败提示 |
| T5.6 | 开发者文案清理 | `check_ui_copy` 词表扩充 |

### P6 · 图标与文案（2 人日）

| ID | 任务 | 细节 |
|---|---|---|
| T6.1 | 12 个 | brave/github/elevenlabs（Simple Icons 矢量）；firecrawl/tavily/exa/fal/stability（官方 favicon 128）；openai-image/gemini-image（复用现有） |
| T6.2 | replicate 换矢量 | Simple Icons `replicate`（实测 200） |
| T6.3 | hindsight | `hindsight.ai/favicon.ico` 7,589 B（或 `github.com/vectorize-io.png` 1,910 B） |
| T6.4 | brv | **已删除**（2026-12-04）：两份 `secrets_catalog.json` 同步移除，`test_secrets` 34 passed；`hindsight` 保留并已拿到官方图标 |
| T6.5 | 逐张 vision 复核 | 按「是不是这个品牌」过一遍，错图删掉 |

---

## 5.5 并行执行方式（10 路子代理，一次派满）

用户要求：多开子代理并行、减少总耗时。规则：**按文件所有权切分**，同一文件同一批只允许一个 worker 改；
每个 worker 独立分支提交，主会话统一 cherry-pick（冲突自己解，不丢给用户）。

### 第一批（P0 + P1，10 路并行）

| Worker | 任务 | 独占文件 |
|---|---|---|
| W1 | `post_message` 修复 + 失败原因落库 + 角色清单注入 | `runtime/controller_loop.py`、`tests/test_controller_tools.py` |
| W2 | `init_run` 幂等 + run summary 写入 | `core/orchestrator.py`、`core/batch_runner.py`、`core/migrations.py` |
| W3 | 对话历史改回 `chat_turns` + `/sessions/{id}/board` | `core/session_manager.py`、`api/sessions.py` |
| W4 | 家目录播种 + `config.yaml` loader + `.env` 解析 + 迁移 | `storage/layout.py`、`storage/app_config.py`、`storage/dotenv.py`、`storage/migration.py` |
| W5 | harness 基础：类型 + 工具注册表 | `harness/__init__.py`、`harness/types.py`、`harness/tools.py` |
| W6 | harness 执行器 + 守卫 | `harness/executor.py`、`harness/guardrails.py` |
| W7 | harness 主循环 + controller/worker 适配 | `harness/loop.py`、`runtime/controller_loop.py`（**与 W1 冲突，改排在第二批**） |
| W8 | harness 记忆 + 会话（标题/导出） | `harness/memory.py`、`harness/session.py` |
| W9 | CLI：`serve --stdio-handshake`、`chat`、`tools test`、`setup-browser` | `dev_swarm/cli.py`、`server_main.py`、`tools/cli_tools.py` |
| W10 | 图标资源落地（12 项，含 hindsight）+ 文案词表 | `apps/desktop/src/assets/tools/*`、`scripts/check_ui_copy.py` |

调整：W7 依赖 W5/W6 的接口，排到**第二批**；第一批实际 9 路（W1-W6、W8-W10）。
第二批：W7（循环适配）、W11（桌面引擎解析 + 自动安装 CLI）、W12（前端 `workspaceMode` 清理）。

### 交付与合并纪律

1. 每个 worker 报告：改了哪些文件、`git diff --stat`、**自己跑的相关用例输出**（3–20 秒那种），不许只写"已完成"。
2. 主会话收单：`git cherry-pick` → 冲突自解（原则：保留新功能、去掉旧入口）→ 全部合并完再跑一次全量。
3. **测试节奏按用户要求**：子代理只跑本文件相关用例；**全量 `pytest + vitest + typecheck` 在全部合并后跑一次**。
4. **打包**：本轮不做；桌面 UI 改完（P3/P5）后才打一次。
5. **工作区卫生**：每个子代理在自己的 `hermes-subagent/*` worktree 里干活；收单合并后
   `git worktree remove <path>`（**分支保留**，代码不丢），不要把 40 多个 worktree 留在磁盘上。
   子代理结束时会自动生成 `hermes worktree archive: <id>` 提交——收单必须用
   `git log --all | grep "worktree archive: <id>"` 找到它再 `git checkout <sha> -- <files>`，
   不要以为 worktree 目录消失就等于工作丢了；同时要求子代理**自己 commit**，双保险。

---

## 6. 契约

### 6.1 `config.yaml`（照 Hermes 分段）

```yaml
_config_version: 1
model:
  provider: xiaomi
  model: mimo-v2.6-flash
  reasoning_effort: medium        # low | medium | high
agent:
  max_turns: 30
  allow_writes: true              # 主 agent 是否可直写
memory:
  enabled: true
  user_profile_enabled: true
  memory_char_limit: 8000
  user_char_limit: 4000
delegation:
  max_concurrent_children: 6
  max_iterations: 30
  default_readonly: true
  worktree_isolation: false       # 用户要求：不自动建分支
terminal:
  shell: auto                     # pwsh → powershell → cmd
  timeout_s: 120
browser:
  engine: playwright
  headless: true
  timeout_s: 30
web:
  search:
    primary: firecrawl
    order: [firecrawl, tavily, brave, exa, builtin, browser]
  extract:
    char_limit: 15000
    save_full_text: true
tools:
  computer_use: false
  disabled: []
compression:
  max_context_ratio: 0.75
  keep_recent_turns: 12
streaming:
  enabled: true
approvals:
  destructive_commands: ask       # allow | ask | deny
sessions:
  auto_title: true
  export_jsonl: true
gateway:
  host: 127.0.0.1
  port: 8765
plugins:
  enabled: []
```

### 6.2 `.env`

```
# 模型（按 provider id）
XIAOMI_API_KEY=
# 搜索（留空则自动降级到内置搜索 / 浏览器）
FIRECRAWL_API_KEY=
TAVILY_API_KEY=
BRAVE_API_KEY=
EXA_API_KEY=
# 代码托管
GITHUB_TOKEN=
```

### 6.3 REST

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/capabilities` | builtin / mcp / skills / plugins 聚合 |
| GET/PUT | `/api/v1/config` | `config.yaml` 读写（`?path=` 点路径） |
| GET | `/api/v1/sessions/{id}/board` | 协作板（从 snapshot 拆出） |
| POST | `/api/v1/skills` | 新建用户技能 |
| GET/POST/DELETE | `/api/v1/plugins*` | 插件管理 |
| GET | `/api/v1/providers/{id}/models` | 已有，前端接上 |
| POST | `/api/v1/system/open-dir` | 已有，白名单加 plugins/workspaces |

### 6.4 DB 迁移（增量列）

```sql
ALTER TABLE runs ADD COLUMN summary_json TEXT NOT NULL DEFAULT '{}';
ALTER TABLE swarm_sessions ADD COLUMN workspace_path TEXT NOT NULL DEFAULT '';
ALTER TABLE swarm_sessions ADD COLUMN agent_mode TEXT NOT NULL DEFAULT 'chat';
ALTER TABLE chat_turns ADD COLUMN metadata_json TEXT NOT NULL DEFAULT '{}';
```

---

## 7. 测试节奏（按用户要求压缩）

| 时点 | 跑什么 | 说明 |
|---|---|---|
| 子代理交卷前 | **只跑自己改到的用例**（`pytest tests/test_x.py -q` 或单个 vitest 文件） | 3–20 秒；防止把明显坏的代码合进来 |
| 全部合并后 | **一次全量**：`pytest -q` + `vitest` + `typecheck` + 四项门禁 | 只跑这一次 |
| 真链路 | `scripts/e2e_resume.py`（mock，0 额度） | 合并后一次 |
| 打包 | **本轮不做** | 桌面 UI 改完才打 |
| E2E | 发版前一次 | 不变 |

不做「每批改完全量回归」「每阶段重新打包」——那两个是之前慢的主因。

新增测试（最低）：
`test_controller_tools.py`、`test_app_config.py`、`test_dotenv.py`、`test_migration.py`、
`test_harness_tools.py`、`test_harness_executor.py`、`test_harness_guardrails.py`、`test_delegation.py`、
`test_chat_mode.py`、`test_capabilities.py`、`test_plugins.py`、`test_web_extract.py`、`test_search_fallback.py`、
`test_browser_server.py`（真跑 example.com，标 `@pytest.mark.network`）。

---

## 8. 风险与回滚

| 风险 | 对策 |
|---|---|
| Playwright + Chromium 使安装包 +150 MB | 发版说明写明；提供 `--without-browser` 降级构建（能力标 degraded） |
| harness 抽取改变 controller/worker 行为 | 先适配器化不删旧实现；`pytest` 基线守门；每阶段真跑一次 mock 链路 |
| `.env` 明文 | UI 掩码、日志脱敏、诊断包排除 `.env`；文档明示 |
| 删除 `workspace_mode` 影响旧会话 | 字段保留只读兼容，读时映射为 chat |
| `delegate` 与卡片 worker 两套语义 | T2.3 用同一实现，卡片 = 带 ownership 的 delegate；旧 API 保留 |
| 与 Hermes 同构后数据混淆 | 目录名不同（`Koven`），绝不读写 `hermes\` |

回滚：每阶段独立分支与 commit；DB 迁移均为增量列，向后兼容。

---

## 9. 排期

| 阶段 | 人日 | 交付判定 |
|---|---|---|
| P0 修通链路 | 2 | 一条消息能跑完一个只读分析 |
| P1 家目录 + harness + CLI | 6 | `koven chat` 可用；家目录对齐 Hermes |
| P2 会话、团队与通讯 | 14 | 普通对话可用；主 agent 能派 researcher 并收报告；三个剧本跑通 |
| P3 扩展中心 | 5 | 四个 tab 真数据 |
| P4 能力补齐 | 9 | 无 Key 能搜；浏览器随包可用 |
| P5 设置与输入区 | 4 | 模型/思考等级/附件菜单 |
| P6 图标与文案 | 2 | 14 项全部真图或删除该条目 |
| **合计** | **42 人日** | 完成后统一打包一次 |

---

## 10. 明确不做（本轮）

- 插件市场与远程下载、插件版本升级。
- 多套 profile（`profiles\`）。
- 云端同步、多设备。
- Linux 桌面端（只做无头网关）。
- 自动更新。
- 评测集（`B-B2`）。
- 合并 `board_messages` 与 `chat_turns`（先按 T0.4 拆两个接口）。

---

## 11. 只有一处需要你拍板

**`brv` 这条密钥目到底指哪个产品？**
- 若是 BRV Technologies（`brvteck.ai`），我用其官方图标并补 `docs_url`；
- 若不该有这条，我直接删，`secrets_catalog.json` 从 17 项变 16 项。

其余（含 Playwright 随包 +150 MB、computer-use 默认关）按本文件执行，不再逐条确认。
