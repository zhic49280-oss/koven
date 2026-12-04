# ~~Koven 0.2 开发计划：扩展中心 + 能力补齐 + 会话模型~~

> **历史存档（v1，已作废）**：已被 `2026-12-04-agent-harness-and-extension-center-v2.md` 取代，不要据此施工。现行事实来源见 [`docs/README.md`](../../README.md)。

> ⚠️ **本文件已作废（v1，2026-12-03）。**
> 方向性问题：漏了 agent harness 内核与家目录结构，且把「会话 = 主 agent + 团队」误写成单 agent。
> 现行计划：**`docs/plans/2026-12-04-agent-harness-and-extension-center-v2.md`**
> 保留本文件仅为追溯，不要据此施工。

---

## 1. 目标与非目标

### 1.1 一句话目标

让 Koven 从「界面像 agent、链路跑不通」变成**能用的一条真链路**：
用户开口 → 模型决定用工具还是派团队 → 真的执行 → 结果可回看。

### 1.2 本轮必须交付（用户已明确的）

| # | 交付物 | 用户原话 |
|---|---|---|
| G1 | 扩展中心：技能 / 插件 / MCP 同一页签，内部 tab | 「就把技能，插件，mcp 放到同一个地方，用 tab 分类」 |
| G2 | 内置能力不可关闭：文件读写、终端、无头浏览器 | 「读写操作，终端操作都是必须的，而且是不能管的」 |
| G3 | 内置 computer-use（可开关） | 「要内置一些比如 computer-use」 |
| G4 | 搜索降级链：无搜索 Key 时走浏览器搜 | 「如果没有 web 搜索模型应该是会用到浏览器去搜吧，这些有做到吗」 |
| G5 | `.env` 明文密钥 + `config.yaml` 单一配置 | 「.env 明文可以」「配置用 config.yaml」 |
| G6 | 会话是普通对话；无项目也能建；不再有「只读会话」「自动 git 分支」 | 上轮已明确，不再确认 |
| G7 | 输入区：选模型、思考等级、附件收进菜单 | 「输入框也要改一下」「添加图片也不要单独写出来」 |
| G8 | 工具图标全部真图 | 「全部要拿到 logo」 |

### 1.3 非目标（本轮不做，写清防止反复讨论）

- 插件市场 / 远程下载插件（v1 只支持本地目录安装）。
- Linux 桌面产物（`B-D15` 已定为无头网关）。
- 自动更新（`B-B5`）。
- 多模态视频/音频生成接线（只保留密钥入口）。
- 评测集（`B-B2`，等链路稳定后再做）。

---

## 2. 现状审计（都是实测，不是推测）

### 2.1 阻断级（不修则本计划全部无法验收）

| 缺陷 | 证据 | 后果 |
|---|---|---|
| `devswarm_post_message` 恒 TypeError | `runtime/controller_loop.py:488` 把 `**data`（含 `run_id`/`body`/`to_roles`）塞进 `orchestrator.post_message()`（签名要 `content`/`to_role`，`core/orchestrator.py:1497`） | 派单 100% 失败，卡永远 `contract`，run 永远 `planning` |
| 对话历史读错表 | `snapshot.messages` = `db.list_messages()` = `board_messages`（`core/db.py:1003-1014`），真实对话在 `chat_turns` | 刷新后「0 条消息」 |
| 结果卡无数据源 | `runs` 表无 summary 列（`core/migrations.py:109-132`） | 永远显示「本次没有生成总结」 |
| 工具失败不落库 | `_persist_turn` 只存 `name/args/ok`（`controller_loop.py:530`） | 事后无法诊断 |
| `init_run` 无幂等 | 用户库中 2 个同标题 run 相隔 5 秒 | 双 run 抢同一会话 |

### 2.2 能力层现状

| 能力 | 现状 | 证据 |
|---|---|---|
| 内置工具 | `read_file / write_file / edit_file / delete_file / list_dir / search_code / run_command / git_inspect` + `web_search / web_fetch` | `tools/builtin_tools.py:114-219`、`tools/web_tools.py:58/81` |
| 浏览器 | **没有任何内置浏览器工具**。`browser` 只是角色 toolset 名（`roles/registry.py:69,129`），实际要靠装 Playwright MCP | `grep -rn "browser" backend/dev_swarm/tools` 无实现 |
| MCP 目录 | 代码里 **9 条**：playwright / windows-computer-use / python-mcp / web-search / filesystem / git / fetch / sqlite-readonly / github | `integrations/mcp_catalog.py`（实测打印 9 条） |
| MCP UI | 只展示 **4 条**精选（`CURATED_EXTENSION_IDS`，`ExtensionsTab.tsx:17-22`），其余 5 条用户看不到 | 截图 1：只有 4 张卡 |
| computer-use | `uvx windows-mcp serve`（第三方，Windows UIA） | `mcp_catalog.py:95` |
| 搜索源 | `tavily / brave / exa / firecrawl / builtin(DDG)`（`integrations/web_search.py:92-97`） | 后端口径 |
| 搜索降级 | 只在**搜索源之间**降级；**没有**降到浏览器的路径（`web_tools.py:246-286` 失败即返回错误） | 实测 |
| 技能 | API 齐全（list/route/enable/disable，`api/skills.py`），**UI 0 入口**；用户目录 `skills/` 空 | 上轮实测 |
| 插件 | 不存在（无目录/无接口/无 UI） | 上轮实测 |

### 2.3 配置层现状

| 项 | 现状 |
|---|---|
| `config.yaml` | 只有 CLI 读写（`cli.py:59/203/224`），引擎不读 |
| `.env` | doctor 检查（`cli.py:533/617`），**无加载器**，`pyproject.toml` 无 dotenv |
| 密钥实体 | `config/secrets.dpapi`（DPAPI 密文） |
| 用户配置 | 6 个 JSON 懒创建，装完实际只有 `providers.json` |

---

## 3. 设计决策（ADR）

### ADR-1 内置能力 = 代码内工具，不进 MCP 目录

**决策**：文件读写、终端、代码搜索、`web_fetch`、**无头浏览器**属于「应用本体」，在扩展页只展示不可关闭（`disableable: false`）；不允许通过配置禁用。
**理由**：用户明确要求不可管；MCP 子进程会崩、会被卸载，核心能力不能依赖它。
**代价**：浏览器必须由我们自己实现（见 ADR-2）。

### ADR-2 内置无头浏览器 = Electron 隐藏窗口 + CDP 桥

**决策**：不下载 Chromium、不依赖 Node/npx。Electron 主进程按需创建隐藏 `BrowserWindow`，用
`webContents.debugger`（CDP）执行 navigate / click / type / snapshot / screenshot，通过
**本机回环 HTTP + 一次性 token** 暴露给 sidecar 的内置 MCP `browser_server`。
**理由**：Electron 自带 Chromium（已随包 132MB，零新增体积）；不引入第二套浏览器内核；离线可用。
**代价**：主进程多一个模块（约 250 行），需要处理 token 与生命周期。
**拒绝的方案**：`npx @playwright/mcp`（要 Node + 网络 + 首次下载浏览器，和不装 Node 的干净机冲突）。

### ADR-3 搜索降级链：配置源 → 内置 DDG → 无头浏览器

**决策**：`web_search` 的顺序固定为
`search.primary 配置源` → 其余已配置源 → `builtin(DDG)` → `browser`（用内置浏览器打开必应/百度搜索结果页并抽取标题+链接）→ 返回可执行指引。
每次返回 `meta.used_source` 与 `degraded=true/false`，UI 与日志都显示实际来源。
**理由**：用户明确要求「没有 web 搜索也要能用浏览器搜」；模型不该因为没填 Key 就完全失去联网能力。
**代价**：浏览器抽取选择器易变，需兜底与超时（8s）。

### ADR-4 会话 = 普通对话（默认），Swarm 是可选模式

**决策**：
- 新会话默认 `mode=chat`：单 agent 循环，**全量内置工具**，不建 Run、不建卡。
- 用户或模型显式需要团队时，才 `devswarm_init_run` 进入 swarm 模式（现有链路保留）。
- 删除用户可见的「只读 / 独立分支」选择；`workspace_mode` 从会话字段降级为 Run 的 `audit` 模式。
- 无项目会话自动建工作区 `%LOCALAPPDATA%\Koven\workspaces\<session_id>\`（不 git init、不建分支）。
**理由**：用户原话「会话就是单纯的会话」；只读应是工具级权限，不是会话属性。
**代价**：`run_turn` 需要新增 chat 分支；前端 `workspaceMode` 相关代码要整体删除（约 6 个文件）。

### ADR-5 `.env` 是密钥唯一输入口，`config.yaml` 是配置唯一事实源

**决策**：
- `<home>/.env` 明文 UTF-8，UI 与文件双向同步；掩码只用于**回显**，不回写掩码值。
- 启动时解析 `.env`，仅把 `*_API_KEY` / `*_TOKEN` / `*_SECRET` 注入进程环境。
- `config.yaml` 由引擎加载（新增 loader），CLI 与桌面共读共写；现有 6 个 JSON 只保留**内部状态**（`skills.json`、`mcp_servers.json`、`team_presets.json` 等），用户可改项全部进 yaml。
- 首次启动把 `secrets.dpapi` 迁移进 `.env` 并改名 `.dpapi.bak`，写 `migration.json` 防重复。
**理由**：用户要求 .env 明文 + config.yaml；Hermes/Codex 同构，用户能直接改文件。

### ADR-6 「插件」的定义（避免做虚）

**决策**：插件 = 一个目录包

```
plugins/<id>/
  plugin.json          # {id,name,version,description,author,skills:[],mcp:[],prompts:[]}
  skills/*.md          # 与 skills/ 同 frontmatter 规范
  mcp.json             # 可选，声明要注册的 MCP server
  prompts/*.md         # 可选
```

安装 = 校验 → 复制到 `plugins/<id>` → 注册其中 skills/MCP → 启用。
v1 入口只有「从本地文件夹安装」和「从 zip 安装」；**不做市场**。
**理由**：用户要「插件」这个层级，但当前没有生态；先给出可离线使用的最小定义，后续市场只是加一个下载器。

---

## 4. 阶段与任务

> 依赖顺序：P0 → P1 → P2 → P3；P4 与 P2 可并行（文件不重叠）；P5 依赖 P4；P6 独立可随时做。
> 每个任务都必须同时交付：代码 + 单测 + 门禁通过。**不做「先合代码后补测试」。**

### 阶段 P0 · 修通链路（2 人日）

| ID | 任务 | 改动文件 | 验收 |
|---|---|---|---|
| T0.1 | 修 `post_message` 传参 | `runtime/controller_loop.py:487-488`（显式映射：`content=data["body"]`、`to_role=(data.get("to_roles") or [""])[0]`、去掉重复 `run_id`） | 新增 `backend/tests/test_controller_tools.py`：调 `dispatch_controller_tool("devswarm_post_message")` 断言 `ok=True` 且 `board_messages` 有 1 行；**这条用例必须先在旧代码上红、新代码上绿** |
| T0.2 | 工具失败原因落库 | `controller_loop.py:530` 存 `error` 字段；`chat_turns.tool_calls_json` 允许 `error` | 断言失败调用在 DB 里能看到 `error` 文本 |
| T0.3 | `init_run` 幂等 | `core/orchestrator.py:376-425` 增加 `idempotency_key`（默认 `session_id+goal` hash）：同 key 且 run 未 completed 时返回已有 run，不新建 | 同参数连调两次 → `runs` 只有 1 行 |
| T0.4 | 对话历史回显 | `core/session_manager.py:403` 的 `messages` 改为 `chat_turns`（保留 `board` 字段给团队面板）；`apps/desktop/src/api/messageCompat.ts` 同步 | 刷新后 user+architect 两条都在；`board_messages` 另走 `GET /sessions/{id}/board` |
| T0.5 | 结果卡数据源 | 迁移加 `runs.summary_json`；`orchestrator.py:1201`、`batch_runner.py:181` 收口时写 `{summary, files, error_code}` | 真跑一轮后结果卡显示结论；无结论时仍显示「没有生成总结」 |
| T0.6 | 角色清单一致 | architect 的 system prompt 注入 `CARD_ROLES` 实际值（现在模型会编 `auditor`） | 模型不再产出非法角色；`_normalize_role` 的报错附合法值 |

**阶段出口**：用户在一个无 Key 依赖的 mock 场景下发一条「分析目录结构」，能走完
architect → researcher 卡 → 证据 → 结果卡；`pytest` 全量绿。

---

### 阶段 P1 · 配置与密钥（3 人日）

| ID | 任务 | 改动文件 | 验收 |
|---|---|---|---|
| T1.1 | `.env` 解析器 | 新增 `storage/dotenv.py`（parse/dump/原子写/保留注释/掩码辅助） | 单测：注释保留、引号、`export ` 前缀、重复 key 后者覆盖 |
| T1.2 | 启动加载 | `server_main.main()`、`cli.main()` 播种阶段后调用 `load_dotenv_env()`，仅注入白名单前缀 | 单测：注入后 `os.environ` 有值；非白名单 key 不注入 |
| T1.3 | 密钥读写改走 `.env` | `secrets/service.py`：PUT 写 `.env`；GET 回掩码；DPAPI 作为迁移源与 MCP env 存储 | 单测：PUT 后文件含 key、GET 不回明文；`secrets.dpapi` 未被改写 |
| T1.4 | 迁移 | 新增 `storage/migration.py`：`secrets.dpapi` → `.env`，成功后改名；写 `<home>/migration.json` | 单测：有 dpapi 无 env → 迁移；两者都有 → 不覆盖、记录跳过 |
| T1.5 | `config.yaml` 引擎加载 | 新增 `storage/app_config.py`（schema + 默认值 + 点路径读写）；`server_main` 启动加载；`GET/PUT /api/v1/config` | 单测：yaml 覆盖默认值；CLI `config set` 后 API 立刻可见；非法值回 422 |
| T1.6 | 边界收敛 | `ConfigStore` 白名单保留内部状态文件；用户可改项（模型默认、搜索主源、工具开关、外观）只走 yaml | 单测：写 yaml 改 search.primary → 搜索路由顺序变化 |
| T1.7 | doctor 修真 | `.env` 检查变成「存在 + 含哪些 key（只列名）」；`config.yaml` 检查加入 | `koven doctor` 不再误报；新 home 只报「.env 未创建」一条且带指引 |
| T1.8 | 设置页展示路径 | 设置→通用：显示 `.env` / `config.yaml` / 数据目录三个真实路径 + 「打开」按钮（复用 `/system/open-dir`） | 点按钮真的打开资源管理器（用 `shell.openPath`） |

**阶段出口**：手动在 `.env` 写 Key → 重启 → 模型可用；改 `config.yaml` 的搜索主源 → 搜索页显示变化。

---

### 阶段 P2 · 扩展中心（5 人日）

**页面结构**（设置 → 扩展）：

```
[ 内置能力 ]  [ MCP 服务器 ]  [ 技能 ]  [ 插件 ]
```

#### T2.1 内置能力 tab（1 人日）

- 数据：`GET /api/v1/capabilities` → `{builtin:[{id,name,desc,tools[],enabled:true,disableable:false}], mcp:[...], skills:[...], plugins:[...]}`。
- 内容：文件读写、终端命令、代码搜索、网页抓取、**无头浏览器**、computer-use（可关）。
- UI：卡片 + `必选` 徽章；开关置灰并给 tooltip「核心能力，不可关闭」。

验收：SSR 测试断言 6 张卡、`disableable=false` 的开关 `disabled`。

#### T2.2 MCP 服务器 tab（1.5 人日）

- 移除 `CURATED_EXTENSION_IDS` 截断：展示目录全部 9 条 + 已安装 + 自定义。
- 分组：`Browser / Computer use / Web / VCS / Files / Database / Builtin`。
- 每条：名称、真实命令（`npx …`）、运行时状态（`npx`/`uvx` 是否存在）、风险级别、启用/禁用/卸载、日志入口。
- 禁用 = 从 `mcp_servers.json` 移除并停子进程，不删目录。

验收：`GET /mcp/catalog` 返回 ≥9 条；UI 渲染 9 张卡；禁用后模型工具列表少该项（断言 `tools/list`）。

#### T2.3 技能 tab（1 人日）

- 数据：`GET /skills`（已有）+ 新增 `POST /skills`（新建，写 `<home>/skills/<name>/SKILL.md`）+ `POST /skills/{id}/open`（打开目录）。
- 展示：用户技能（可编辑/启停/删除）与内置角色技能（只读、标记「内置」）分区。
- 首次启动播种 2 个示例技能到 `<home>/skills/examples/`（`write-minimal-diff.md`、`review-checklist.md`），可删。

验收：新建技能后出现在列表并可路由（`GET /skills/route?role=backend` 命中）；删除后消失。

#### T2.4 插件 tab（1.5 人日）

- 新增 `core/plugins.py`（扫描/校验/安装/启停/卸载）+ `api/plugins.py`（`GET /plugins`、`POST /plugins/install{path|zip,confirm}`、`POST /plugins/{id}/enable|disable`、`DELETE /plugins/{id}`）。
- 作用于：插件内 skills 注入 `skills_manager` 扫描根；插件内 `mcp.json` 合并进 `mcp_servers.json`。
- UI：安装按钮打开系统目录选择（Electron `dialog.showOpenDialog`，走 IPC，不在渲染层直接碰 fs）。

验收：用一个含 1 个 skill + 1 个 MCP 的样例插件，安装后两处都能看到；卸载后干净移除（含 `plugins/` 目录与注入项）。

**阶段出口**：四个 tab 全部有真实数据；`check_i18n`、`check_ui_copy` 通过；没有任何 tab 显示「即将开放」。

---

### 阶段 P3 · 能力补齐（8 人日）

#### T3.1 内置无头浏览器（4 人日）

- **主进程**：`apps/desktop/electron/browser_host.ts`
  - 懒创建 `BrowserWindow({show:false, webPreferences:{offscreen:true}})`；
  - CDP 动作：`navigate / snapshot(可访问性树+文本) / click(selector或x,y) / type / scroll / screenshot / evaluate(受限)`；
  - 暴露 `http://127.0.0.1:<随机端口>` + 一次性 token（每次 sidecar 启动重新生成，只写内存 + 传给 sidecar env，不落盘）。
- **后端**：`integrations/builtin_mcp/browser_server.py`（MCP stdio server，转发到上面的回环接口）；工具名 `browser_navigate / browser_snapshot / browser_click / browser_type / browser_screenshot`。
- **角色**：`browser` toolset 从「靠 Playwright MCP」改为「内置 MCP 提供」，`roles/registry.py` 不用改（toolset 名不变）。
- **打包**：无需新依赖；`build_runtime.py` 不加 data file；`check_cli_bundle.py` 增加断言「browser_server 模块在 wheel 内」。

验收（真跑，不是单测）：
1. 干净模式下 `browser_navigate https://example.com` 返回标题 `Example Domain`；
2. `browser_snapshot` 返回含 `Example Domain` 文本；
3. `browser_screenshot` 产出 PNG ≥10KB；
4. 关闭主窗口后浏览器进程不残留（`tasklist` 检查）。

#### T3.2 搜索降级链（2 人日）

- `integrations/web_search.py` 新增 `BrowserSearchSource`（走 T3.1 的 MCP 工具：打开 `https://www.bing.com/search?q=`，抓 `.b_algo` 标题/链接；失败再试 `https://www.baidu.com/s?wd=`）。
- `WebSearchRouter.search_detailed` 顺序：`primary → 其他配置源 → builtin(DDG) → browser`；每步记录 `attempts`。
- `web_search` 工具 meta 增加 `used_source`；无任何结果时 hint 文案改成「已尝试 X/Y/Z」。
- **必须保留**：不把 Key 塞进 MCP 配置；浏览器搜索不带任何凭据。

验收：
- 无任何 Key 时 `web_search("python asyncio 教程")` 返回 ≥1 条且 `used_source="browser"`；
- 配置 firecrawl Key 后 `used_source="firecrawl"`；
- 全链路失败时返回结构化错误 + 已尝试列表（不假成功）。

#### T3.3 computer-use 接入（2 人日）

- 现状：`uvx windows-mcp serve`（第三方，UIA，风险高）。
- 新增第二选项 `cua-driver`（本机已有 `cua-driver` 工具链）作为目录条目，二选一启用。
- 默认**关闭**；启用需二次确认（已有 `risk_level=high` 机制）。
- 工具门禁：`computer_use` 只对 `frontend` / `verifier` 角色开放（沿用现有 toolset 授权），architect 仍不可直连。

验收：启用 windows-mcp 后，`GET /mcp/servers` 显示 running；模型可调用 `screenshot` 工具；禁用后工具消失。

---

### 阶段 P4 · 会话模型（6 人日）

| ID | 任务 | 改动 | 验收 |
|---|---|---|---|
| T4.1 | `mode=chat` 单 agent 循环 | `swarm_service.run_turn`：`chat` 时不建 Run，直接 `AgentRuntime` 多轮工具循环；Swarm 工具仍注册但模型不强制用 | 单测（mock LLM）：chat 会话一轮成功、`runs` 0 行、`chat_turns` 2 行 |
| T4.2 | 工作区 | 迁移 `swarm_sessions.workspace_path`；无项目会话创建 `workspaces/<session_id>/`；`run_command` 的 cwd 用它 | 新建无项目会话 → 目录存在；`pwd` 返回该目录 |
| T4.3 | 删除会话级只读 | 前端删 `workspaceMode` 全部引用（`App.tsx:149`、`Composer.tsx:25/70`、`NewSessionDialog.tsx:41/99/144-147`、`format.ts:17`、相关测试）；后端 `workspace_mode` 字段保留兼容但不再参与决策 | `typecheck` 绿；新建会话不再出现只读选项 |
| T4.4 | 只读降级为 Run 模式 | `init_run(mode="audit")` 已经是只读派单，architect 在 audit 下禁止写（现有 `AUDIT_FORBIDDEN_TOOLS`） | 单测：audit run 下 architect 调 `write_file` 被拒 |
| T4.5 | 新建会话点击即建 | 已实现「点一下即建」，补：自动标题（首条消息前 20 字）+ 重命名入口（双击标题） | 组件测试：标题随首条消息变化 |
| T4.6 | 相对路径/项目可选 | 侧栏「新建会话」不再强制选项目；项目分组保留 | 截图 + 组件测试 |

**阶段出口**：无项目 → 新建会话 → 直接对话 → 模型自己读文件/跑命令 → 回答；不出现「只读」「分支」。

---

### 阶段 P5 · 中栏与输入区（4 人日）

| ID | 任务 | 验收 |
|---|---|---|
| T5.1 | 顶部只留会话名（+ 可选徽章折叠进「详情」气泡） | 截图：标题行只有名称；`ContextHealthBar` 的 5 个胶囊移入气泡 |
| T5.2 | 输入区模型选择器 | 下拉读 `/providers` 真实模型列表（见 T5.5），切换即生效（本轮消息用所选模型） |
| T5.3 | 思考等级 | `low/medium/high` 三档，写进请求参数；provider 不支持时置灰并说明 |
| T5.4 | 附件菜单 | `+` 菜单：文件 / 文件夹 / 图片 / 粘贴 / URL；移除独立「添加图片」按钮与底部快捷键说明 |
| T5.5 | 模型列表改探测 | 保存 provider 后调 `GET /providers/{id}/models`，写回 `models`；失败保留原值并提示 | 
| T5.6 | 空态与计数 | 「0 条消息」删除；空会话显示一句引导 |

验收：`Composer` SSR 测试覆盖菜单项与模型下拉；真实截图由用户在装机后反馈。

---

### 阶段 P6 · 图标与文案（2 人日）

| ID | 任务 | 细节 |
|---|---|---|
| T6.1 | 12 个工具图标落地 | brave/github/elevenlabs（Simple Icons 矢量）、firecrawl/tavily/exa/fal/stability（官方 favicon 128）、openai-image/gemini-image（复用现有）；逐张 vision 复核 |
| T6.2 | replicate.jpg 换矢量 | Simple Icons `replicate` 可用（实测 200） |
| T6.3 | brv / hindsight | 无公开品牌 → 保留 monogram，并在页面 hover 说明「自托管服务」 |
| T6.4 | 开发者文案清理 | 工具页列头/说明、`仅登记来源`/`不做假绿点`/`每次测试消耗 1 条额度`、卡片空标签、输入区快捷键说明 |
| T6.5 | 门禁补词表 | `check_ui_copy.py` 增加本轮清理的词（`http_bearer`、`额度`、`端点`、`假绿点`…） |

---

## 5. 接口契约（新增/变更）

### 5.1 REST

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/capabilities` | `{builtin[], mcp[], skills[], plugins[]}` 聚合（扩展中心一次拉齐） |
| GET/PUT | `/api/v1/config` | 读写 `config.yaml`（点路径可选 `?path=search.primary`） |
| GET | `/api/v1/sessions/{id}/board` | 团队协作板消息（从 snapshot 拆出） |
| POST | `/api/v1/skills` | 新建用户技能 |
| GET/POST/DELETE | `/api/v1/plugins`、`/plugins/install`、`/plugins/{id}/enable|disable` | 插件管理 |
| GET | `/api/v1/providers/{id}/models` | **已有**，前端接上 |
| POST | `/api/v1/system/open-dir` | **已有**，前端接上（config/skills/plugins/logs/workspaces） |

### 5.2 数据迁移（`core/migrations.py`）

```sql
ALTER TABLE runs ADD COLUMN summary_json TEXT NOT NULL DEFAULT '{}';
ALTER TABLE swarm_sessions ADD COLUMN workspace_path TEXT NOT NULL DEFAULT '';
ALTER TABLE swarm_sessions ADD COLUMN agent_mode TEXT NOT NULL DEFAULT 'chat';
```

（SQLite 不支持 `ADD COLUMN IF NOT EXISTS`，按现有 `migrations.py` 的版本表方式执行。）

### 5.3 文件格式

`.env`（明文，注释保留）：
```
# 模型
XIAOMI_API_KEY=sk-...
# 搜索（未填则自动降级到内置搜索/浏览器）
FIRECRAWL_API_KEY=
```

`config.yaml`：
```yaml
version: 1
app: { language: zh-CN, theme: system }
engine: { mode: local, url: '', token: '' }
agent: { default_mode: chat, max_rounds: 30 }
providers: { default_id: xiaomi, default_model: mimo-v2.6-flash }
search: { primary: firecrawl, order: [firecrawl, tavily, brave, exa, builtin, browser] }
tools: { web_search: true, browser: true, computer_use: false }
```

---

## 6. 测试与门禁（每阶段都要跑）

| 层 | 命令 | 频率 |
|---|---|---|
| 前端 | `npm --prefix apps/desktop run typecheck && npm --prefix apps/desktop run test` | 每批改动 |
| 后端 | `cd backend && .venv/Scripts/python.exe -m pytest -q`（基线 ≥698，只增不减） | 每阶段 |
| 门禁 | `check_i18n.py --strict` / `check_ui_copy.py` / `check_import_layers.py` / `check_cli_bundle.py` | 每阶段 |
| 真链路 | `scripts/e2e_resume.py`（mock 模式，0 额度） | P0 出口、P4 出口 |
| 装机 | `build_installer.py`（内置 `win-unpacked/Koven.exe` + zip 回读断言）→ `koven desktop install` 实装 → `DEVSWARM_SMOKE=1` 启动 `Koven.exe` | **全部阶段结束后一次** |
| E2E | `apps/desktop/e2e/swarm_smoke.spec.ts` | 发版前一次 |

新增测试清单（最低要求）：

1. `test_controller_tools.py`：`post_message` 路由级回归（T0.1）。
2. `test_dotenv.py`：解析/注入/掩码/原子写（T1.1-1.2）。
3. `test_app_config.py`：yaml 优先级、点路径、非法值（T1.5）。
4. `test_migration.py`：dpapi → env 一次性迁移（T1.4）。
5. `test_plugins.py`：安装/启停/卸载 + skill/MCP 注入（T2.4）。
6. `test_capabilities.py`：内置能力 `disableable=false`（T2.1）。
7. `test_search_fallback.py`：四段降级链 + `used_source`（T3.2）。
8. `test_browser_bridge.py`：CDP 桥的鉴权与超时（T3.1，mock HTTP）。
9. `test_chat_mode.py`：chat 会话不建 Run（T4.1）。
10. 前端：`ExtensionsTab.test.tsx`（四 tab + 9 条 MCP）、`Composer.test.tsx`（模型/思考/附件菜单）。

---

## 7. 风险与回滚

| 风险 | 影响 | 对策 |
|---|---|---|
| Electron CDP 桥在部分机器上无法隐藏窗口 | 浏览器不可用 | 桥启动失败 → `GET /capabilities` 标记 `browser: degraded`，搜索降级跳过 browser 并说明；不阻断其他功能 |
| 浏览器搜索页选择器变更 | 搜索返回 0 条 | 双引擎（bing + baidu）+ 8s 超时 + 结构化失败；`used_source` 如实上报 |
| `.env` 明文泄露（截屏/备份） | 密钥风险 | UI 掩码、`doctor` 不打印值、日志脱敏；`.env` 不随诊断包导出；文档明示 |
| `config.yaml` 覆盖用户已改的 JSON | 用户配置丢失 | 首次加载：yaml 不存在 → 从 JSON 生成；存在 → 只读不迁移；冲突时 yaml 优先并写 `.bak` |
| 删除 `workspace_mode` 破坏旧会话 | 旧数据打不开 | 字段保留、读时映射（`readonly_head` → `mode=chat` + 只读提示一次性展示） |
| 阶段间互相踩文件 | cherry-pick 冲突 | 文件所有权：P2 只碰 `components/settings/*`；P4 只碰 `App.tsx/Composer/NewSessionDialog`；P3 只碰 `electron/*` 与 `integrations/*` |

回滚：每阶段单独分支 + 独立 commit；P0-P3 都可单独 revert（无 schema 破坏，除 T0.5/T4.2 的 `ALTER TABLE` 是增量列）。

---

## 8. 排期

| 阶段 | 人日 | 可并行 | 交付判定 |
|---|---|---|---|
| P0 修通链路 | 2 | — | 一条消息能跑完一个只读分析 |
| P1 配置密钥 | 3 | — | `.env` 写 Key 即可用；`config.yaml` 生效 |
| P2 扩展中心 | 5 | 与 P1 尾、P4 头可并行 | 四个 tab 有真数据 |
| P3 能力补齐 | 8 | P3.2 依赖 P3.1 | 无 Key 能搜、能开浏览器 |
| P4 会话模型 | 6 | 与 P2 并行 | 普通对话可用，无只读/分支 |
| P5 中栏输入区 | 4 | 依赖 P4 | 输入框可选模型/思考等级 |
| P6 图标文案 | 2 | 任意 | 14 项图标全部真图或已说明 |
| **合计** | **30 人日** | | 全部完成后**统一打包一次**并升级安装 |

建议按 P0 → P1 →（P2 ∥ P4）→ P3 → P5 → P6 推进；每个阶段结束给一次可验收的演示，不打包。

---

## 9. 明确不做（本轮）

- 插件市场、远程插件下载、插件版本升级。
- 云端同步会话、多设备。
- Linux 桌面端。
- 自动更新。
- 把 `board_messages` 与 `chat_turns` 合并成一张表（先按 T0.4 分两个接口，够了再谈）。
- 评测集与真实多模型对比。

---

## 10. 需要用户点头的两处（其余按本文件执行）

1. **无头浏览器方案**：Electron 隐藏窗口 + CDP（零新增体积、离线可用）——批准则按 T3.1 做；若你希望直接用 Playwright MCP（要 Node，首次要下 Chromium），改走那条。
2. **computer-use 默认关闭**：启用需二次确认，只有前端/验收角色能用。如果你希望装完即开，告诉我，我改默认值。
