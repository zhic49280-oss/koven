# Koven 下一阶段：双模式 + Harness + 设置中心（计划稿）

> 状态：**计划稿，未动工**。等你确认第 6 节的 6 个选择后再排期施工。
> 依据：2026-12-04 用户实测（8 张截图）+ 代码定位（每条都带 `文件:行`）。
> 上一版计划：`.hermes/plans/ui-fix-plan.md`（2026-12-03）里「输入区方式与会话类型解耦」等 3 条**仍未修**，本文件接手并纳入 M1。

---

## 0. 一句话诊断

不是审美问题，是三个结构缺陷叠在一起：

1. **没有「普通对话」这条路**：输入框每次都把内部编排模式（`collab`）随消息发出去，后端于是永远走旧 ControllerLoop，chat harness 形同虚设 → 「发消息没动静」。
2. **模型有三个事实源**：提供方页 7 个、设置→模型 1 个（datalist 过滤）、对话页 N 个，三处规则不同。
3. **设置中心脱离了 UI 手册**：`docs/design/UI_SPEC.md` 的文案红线（每行不加解释、机制解释只在顶部一句）在模型页/账号页被整段违反，视觉也没有 od-10 的侧栏规范。

---

## 0.5 进度快照（2026-12-04 16:0x）

| 项 | 状态 | 证据 |
|---|---|---|
| 非 Git 不再报 Worktree；不传 workspace_mode 时按项目类型选 | 已完成 | `sessions.py` / `session_manager.py`，pytest 4 例 |
| 普通聊天身份改读 `<home>/AGENTS.md` + 工作区 AGENTS.md | 已完成 | `swarm_service.py`，pytest 13 例 |
| 供应商测试结果持久化 `last_test` | 已完成 | `providers/store.py`，UI 显示「成功 · 412ms · 3 分钟前」 |
| 输入框去掉「协作/自动」、单按钮、请求体不带 mode | 已完成 | `Composer.tsx` / `chatApi.ts` |
| 两级模型选择（提供方→模型→思考）三处共用 | 已完成 | `settings/ModelPicker.tsx`，角色卡补思考强度 |
| 提供方页删占位按钮/重复测试卡 | 已完成 | `ModelsTab.tsx` |
| 默认工作区 `id=default` | 已完成 | `project_manager.ensure_default_project` |
| 普通/开发模式切换 | 已完成 | `sidebar/ModeSwitch.tsx` + `workMode.ts` |
| 设置左导航四组 + accent 选中态 | 已完成 | `SettingsDialog.tsx` / `settings.css` |
| 工具与密钥页：能力 chip、删灰测试、保存即验证 | 已完成 | `ToolsTab.tsx` + 目录 `capabilities` |
| 账号页：Hermes 图标、风险收敛、OpenRouter 双入口 | 已完成 | `AccountTab.tsx` + `assets/providers/hermes.png` |
| 扩展页紧凑行 | 已完成 | `ExtensionsTab.tsx` + `extensions.css` |
| 配置接口不再下发开发者话 | 已完成 | `api/system_config.py` |
| 浏览器能力探测假阴性 | 已完成 | `capabilities.py` 加 `<home>/runtime/browser` |
| 开发/发布隔离 | 文档已完成，启动守卫进行中 | `docs/DEV-VS-RELEASE.md` |
| 团队可见性 / 统一确认弹窗 / 压缩与工具注册回归 | 进行中（第三波） | — |

---

## 1. 现象 → 根因 → 证据（全部已定位到代码）

| # | 你看到的 | 根因 | 代码位置 | 严重度 |
|---|---|---|---|---|
| 1 | 发消息没动静，一直「发送中…」 | Composer 默认 `runMode='collab'` 并把它塞进请求；后端见 `mode=collab` 就走旧 ControllerLoop（不是 chat harness），控制器依赖 Run/波次状态，卡住后前端乐观气泡永远不被覆盖 | `Composer.tsx:67,187,480-486`；`swarm_service.py:1131-1150` | P0 |
| 2 | 「非 Git 项目无法创建 Worktree」 | 新建会话不传 `workspace_mode`（前端注释说交给后端默认 chat），后端默认是 `isolated_worktree`；plain 目录直接抛 `WORKTREE_UNSUPPORTED` | `NewSessionDialog.tsx:62`；`api/sessions.py:64`；`session_manager.py:227,199-200`；`worktree.py:102` | P0 |
| 3 | 输入框同时有「暂停」和「发送」 | 两个按钮各自条件渲染，运行中同时出现 | `Composer.tsx:780-805` | P0 |
| 4 | 模型只能选 1 个（明明支持 7 个） | 设置→模型用 `<input list=datalist>`，浏览器按已输入值过滤，只剩当前这一个 | `ModelTab.tsx:307-320` | P0 |
| 5 | 三个地方都能选模型、数量还不一样 | 提供方页读 `provider.models`（7）；设置页 datalist（1）；对话页 `ModelPicker` 汇总所有启用 provider（N）。没有任何单一事实源 | `ModelsTab.tsx:109-121`；`ModelTab.tsx:196`；`ModelPicker.tsx:60-92` | P1 |
| 6 | 设置左栏「非常垃圾，不搭配」 | 侧栏是独立一套 DOM/样式（白底列表 + 绿色描边选中 + 底部存储位置块），没有纳入 UI_SPEC；od-10 只覆盖内容区 | 截图 1–5；`settings.css`；`docs/design/UI_SPEC.md`（无 nav 章节） | P1 |
| 7 | 「保存位置/配置文件」这一块没必要 | 卡片把 `config.yaml` 路径与实现细节暴露给用户 | `ModelTab.tsx:330+`；`ConfigFilesCard` | P1 |
| 8 | 文案像写给开发者 | 「GET 只反映 config.yaml 内容，不含 DEV_SWARM_*…缺失即 null」「每次保存都会重排文件并丢失原注释」「key/token/secret/password 一律拒绝」——违反 UI_SPEC 文案红线 1/4/5 | 截图 2；`zh-CN.ts` `settings.model.fileHint` 等 | P1 |
| 9 | Hermes 图标没拿到 | `assets/providers/` 里没有 hermes 图标；`OAUTH_LOGO_ID` 只映射了 minimax，于是退化两字缩写「HE」 | `AccountTab.tsx:30-37`；`assets/providers/` | P2 |
| 10 | 每个订阅行都重复一整段免责 | 风险说明渲染在每一行，不是页面顶部一句 | `AccountTab.tsx:140-200`；截图 4 | P2 |
| 11 | OpenRouter 被当成「订阅登录 + 风险确认」 | 后端确实按 loopback PKCE 实现（换回普通 API Key），但 UI 把它归进「订阅登录（OAuth）」并要求逐项勾风险；用户预期是「官网拿 key 粘贴」 | `providers/oauth/registry.py:172-182`；截图 4 | P2 |
| 12 | 扩展页「浏览器不可用 / 未安装 Playwright」 | 能力探测只找 `PLAYWRIGHT_BROWSERS_PATH`、`%LOCALAPPDATA%\ms-playwright`、`~/.cache`；实际装在 `<home>\runtime\browser`（browser.json 1.65.3），引擎进程环境里没有该变量 → 假阴性 | `capabilities.py:207-255,292-304`；`koven doctor` 显示浏览器运行时 OK | P1 |
| 13 | 「协作 / 自动」不该让用户选 | 内部编排模式暴露成用户选项；语义也和会话类型混着 | `Composer.tsx:67-68,549-560` | P1 |
| 14 | 工作过程看不到：谁在干活、模型做了什么 | 右栏「实时动态」空；工具信息只有一行「调用了 5 次工具」；没有逐条模型/工具事件流；阶段卡还出现「run_id 冲突未能回写 handoff」 | 截图 6；`TranscriptFeed`；`team` 面板 | P2 |

---

## 2. 模块地图（后续需求按模块挂，不新开平行体系）

### M0 基线清理（收尾中）
- **已做（2026-12-04）**：33 个 `.worktrees/*`（23.2GB）、`.tmp` 1.2GB、`E:\tmp` 767MB、家目录 `*.bak`。worktree 分支与 32 个未合并 commit 已记入 `docs/BACKLOG.md` §F.5。
- **待做**：
  - `api/providers.py` 里 `/providers/presets`、`/providers/from-preset` **各注册了两次**（455/599、469/620），删旧的一份；
  - 旧 `ControllerLoop`（collab）与 chat harness 只能留一条主路径，避免 #1 再犯；
  - `web_fetch` 执行层别名的最后残留确认。
- **验收**：OpenAPI 无重复路由；`pytest` 全量不降。

### M1 双模式会话（最高优先，决定「能不能用」）
- **目标**：普通模式开箱即聊；开发模式才谈项目/团队；两者共用一个输入框、一个发送按钮。
- **设计**：
  1. 新增一等公民 **工作区**：`<home>/workspaces/default`（普通模式默认）。普通模式**不需要**选文件夹。
  2. 普通模式：`agent_mode=chat`、`workspace_mode=direct_workspace`；后端走 `_run_chat_turn`（harness）。
  3. 开发模式：仍以文件夹为入口；**非 Git 目录自动 `direct_workspace`**，不再抛 `WORKTREE_UNSUPPORTED`；需要隔离时给「初始化 Git」按钮（已有 `POST /projects/{id}/init-git`）。
  4. 顶栏模式切换（普通 / 开发），持久化；新建会话继承当前模式。
  5. 输入框：删掉「协作/自动」；`buildTurnBody` 不再发 `mode`（由会话决定）。
  6. 运行中只显示「停止」，空闲只显示「发送」。
- **改动面**：`Composer.tsx`、`NewSessionDialog.tsx`、`sidebarApi.ts`、`stores/sessionStore`、`api/sessions.py`、`session_manager.py`、`swarm_service.py`、i18n。
- **验收**：非 Git 空文件夹 → 建普通会话 → 发「你好」→ 2 秒内出现回复；同目录建开发会话不再报 Worktree；输入框任一时刻只有一个按钮。

### M2 Harness 基础（普通模式的灵魂，对齐 Hermes 体感）
- **身份档案**：家目录 `AGENTS.md` 为默认身份；支持「全局身份 + 会话级覆盖」，UI 可编辑，改完下轮生效。
- **工具调用可见**：每轮一行折叠摘要「调用 3 次工具 · 2.4s」，展开是逐条（工具名 / 参数摘要 / 结果首行 / 耗时 / 错误）。
- **模型动作流**：assistant 文本、思考、工具调用按序进 transcript；WS 事件保序、断线补齐（snapshot 校准）。
- **不在本轮**：多身份切换、身份市场。
- **验收**：普通模式让它「读一下当前目录结构」→ 真的调用 `list_dir`/`read_file`，日志可展开。

### M3 模型与提供方单一事实源
- **事实源**：`config/providers.json` 的 `models` 唯一；后端补 `GET /api/v1/models`（扁平：provider + model + 可用性）。
- **三个入口统一消费**：设置→模型的 `<input list>` 改真 `select`（按 provider 分组 + 「自定义」）；对话页 picker 与提供方页同源。
- **读取**：成功回写并提示条数；失败给可操作错误（缺 key / 网络 / 无权限）。
- **账号分组**：`API Key`（含 OpenRouter，官网取 key 直接粘贴）与 `订阅登录`（xai / minimax）分开；风险说明收敛为顶部一句 + 行内 chip。
- **图标**：补 `hermes` 官方图标（只认官方来源），`OAUTH_LOGO_ID` 补映射；缺图标不再显示两字缩写而是灰底圆点。
- **验收**：三处下拉都是 7 个；切换后三处一致；OpenRouter 不再要求风险勾选。
- **测试结果持久化**：`providers.json` 增 `last_test {at,latency_ms,ok,code,model}`，重开页面显示「成功 · 412ms · 3 分钟前」而不是永远「未测试」；合并掉提供方页底部重复的「连接测试」卡。
- **能力文案**：搜索/抓取按后端矩阵出 chip（`EXTRACT_ENGINE_ORDER=firecrawl/tavily/exa`，无官方接口降级 local），目录不再把计费说明混进能力说明。

### M4 开发团队协作（你描述的「总控拆解」）
- **链路**：用户消息 → 总控（architect 角色）拆解 → 建卡/分派 → 成员执行 → 汇总回话。
- **可见性**：对话流显示「谁接了哪张卡」；右栏实时动态接 board 事件；阶段卡显示真实 run/wave（修 run_id 冲突）。
- **动效**：成员卡呼吸/脉冲、任务卡流入；遵循 `prefers-reduced-motion`。
- **成员模型 + 思考强度**：每个角色可单独配 `provider · model` 与 `low/medium/high`（后端 `PUT /roles/{role}` 已支持，UI 缺思考项）。规格见 `2026-12-04-ui-language-v1.md` §6。
- **验收**：发一条可拆分需求 → 30 秒内看到总控回复 + ≥1 张卡 + 成员状态变化；刷新后状态不丢；改某角色模型/思考后，下一轮派卡请求体带上该值。

### M5 设置中心与 UI 语言
> 详细规范（壳 / 五件套 / 导航态 / 按钮层级 / 状态语言 / 文案分层 / 动效 / 12 个原语 / 11 页改造 / OD 出稿流程）见
> **`.hermes/plans/2026-12-04-ui-language-v1.md`**，本节只留结论。
- **问题定位**：颜色令牌已合格（44 个 `--ds-*`，裸 hex 仅 2 处），缺的是**语法**——设置页自造 `.ds-cfg-btn/row/sec`，与主界面 `.ds-*` 两套并存，导航态与内容区不同源。
- **做法**：先用 Open Design（MCP，项目 `dev-swarm-desktop`）出 3 屏基准稿（设置提供方+模型 / 设置导航+扩展 / 开发模式主界面），定稿后抽 12 个原语，再逐页替换。
- **统一模型选择**：一个 `ModelPicker`（提供方 ▾ → 模型 ▾ → 思考 ▾）供对话页 / 设置 / 角色卡共用；角色卡修掉「只列 `default_model`」的问题（`RolesTab.tsx:108-113`）。
- **按钮清理**：未实现能力不渲染按钮（删「设为默认」disabled 占位）；删提供方底部重复「连接测试」块；角色卡改自动保存；主界面顶部 5 个横排控件收进「详情」；统一词表（保存/应用/取消/重试/删除/清除）。清单见 UI 计划 §3.3。
- **文案**：三层（页面 1 句 / 行内只有值 / 错误=原因+下一步）；后端不再下发机制说明（`api/system_config.py:88-89` 是「开发者话」的源头）。
- **验收**：三屏截图与 OD 稿一致；`check_ui_tokens` + 升级后的 `check_ui_copy` PASS。

### M6 错误与可观测（人话 + 可排障）
- **测试/保存反馈**：任何异步按钮必须有 loading 态（「验证中」+ spinner）；结果落到状态列并持久化，不能只写一小段灰字；失败给原因 + 下一步。行内「测试」按钮按 M3 决策处理（建议删除，改保存即验证）。
- 错误码 → 人话映射（`WORKTREE_UNSUPPORTED` → 「这不是 Git 仓库，已按普通模式打开」；`PROVIDER_NO_KEY` → 「先去设置里填密钥」）。
- 发送失败/超时必须可见 + 一键重试；不再无限「发送中…」。
- 引擎日志可在设置→关于页导出（脱敏，已有诊断包能力）。

### M7 预留扩展位
插件 / 技能 / MCP / 角色编辑 / 记忆查看——按现有设置页 tab 扩展，不新开体系。

### M8 开发项目 ↔ 发布安装 隔离（防止把两套东西弄混）
> 现状：仓库与安装目录**是两套**，靠 `DEV_SWARM_HOME` 决定数据根；但开发态默认不设它，直接 `python -m dev_swarm.server_main`
> 会打开**安装版的家目录**（`%LOCALAPPDATA%\Koven`），读写同一份 `swarm.db` / `config.yaml`。这是真实污染风险，不是理论问题。

**两张表（必须写进文档并加门禁）**

| 东西 | 开发（仓库 `E:\vscode\dev-swarm-desktop`） | 发布（`%LOCALAPPDATA%\Koven`） |
|---|---|---|
| 代码 | `backend/dev_swarm`、`apps/desktop/src` | `<home>\runtime\uv-tools\dev-swarm-backend`（wheel 解包）、`<home>\desktop\app`（Electron 包） |
| 开发约定 | 仓库根 `AGENTS.md`（给 AI 编码助手看，**永不打包**，wheel 只含 `dev_swarm` 包） | — |
| 用户默认身份 | 模板在 `backend/dev_swarm/storage/layout.py:AGENTS_TEMPLATE` | 首次启动播种为 `<home>\AGENTS.md`（用户可改，升级不动） |
| 默认配置 | 模板 `CONFIG_YAML_TEMPLATE`（无注释） | `<home>\config.yaml` |
| 密钥 | 仓库 `.env`（开发用，不入库） | `<home>\.env` + `<home>\config\secrets.dpapi` |
| 数据 | 必须 `DEV_SWARM_HOME=<repo>\.tmp\dev-home` | `<home>\{db,config,sessions,skills,memories}` |
| 构建产物 | `.tmp\release`（zip + wheel） | `koven desktop install --from` / `uv tool install` 装出来的副本 |

**规则（待落地）**
1. 开发态启动脚本/文档统一要求 `DEV_SWARM_HOME=<repo>/.tmp/dev-home`；pytest 一律 `tmp_path`。
2. 加启动守卫：检测到「cwd 在仓库内 + 未设 `DEV_SWARM_HOME` + 目标家目录是 `%LOCALAPPDATA%\Koven`」时打印醒目警告并拒绝启动（或自动改指 `.tmp/dev-home`，二选一，建议拒绝+提示）。
3. 产品默认文件**只**改 `layout.py` 模板与 `dev_swarm/config/*.json`；仓库根 `AGENTS.md` 只写开发约定，两者不得互相复制。
4. 安装目录只由 `koven desktop install` / `uv tool install` 写入，禁止手工改；改代码只改仓库。
5. 新增 `docs/DEV-VS-RELEASE.md`（或并入 `ARCHITECTURE.md`）放上面这张表，并在 `docs/README.md` 登记为「当前有效」。

**验收**：不设 `DEV_SWARM_HOME` 在仓库里启动 → 被守卫拦下；设了之后 DB 落在 `.tmp/dev-home`，安装版数据零变化（对比 `swarm.db` mtime/size）。

---

## 3. 分期与交付物

| 期 | 内容 | 产出 | 预估 |
|---|---|---|---|
| P1 | M0 死路由 + M8 隔离守卫 + M1 双模式 + M3 模型下拉 + M6 错误映射 | 普通模式能对话；非 Git 不再报错；三处模型一致；开发不碰安装数据 | 2–3 天 |
| P2 | M2 身份档案 + 工具/模型事件流 | 普通模式对齐 Hermes 体感 | 2–3 天 |
| P3 | M5 设置中心视觉 + 文案 + 图标 + 浏览器探测 | 「像一个产品」的设置页 | 2–3 天 |
| P4 | M4 团队协作链路与动效 | 开发模式可用 + 工作过程可见 | 3–5 天 |

每期结束：`typecheck` + `vitest` + 相关 `pytest` + 四道门禁 + 一次真实点击验收，然后提交并打 tag。

---

## 4. 明确不做（防止反复讨论）

- 不做多身份/身份市场；不做插件市场；不做非本机的远程协作。
- 不引入新 UI 依赖（不加 antd/MUI/testing-library；测试仍 SSR 或原生 DOM）。
- 不改 `schema.py ↔ types/swarm.ts` 的镜像约定，新字段两边同改。
- 不自动 `git push`、不动 `.env`/密钥/DB。

---

## 5. 验收基线（怎么算这条需求做完了）

- 「发得出、看得到」：发消息 → 首个 token ≤ 2s 出现或在 5s 内给出可读失败原因。
- 「选得对」：任一模型选择入口都列出该 provider 的全部模型，且三处一致。
- 「不吓人」：用户界面不出现 `worktree` / `isolated_worktree` / `run_id` / `GET` / `DEV_SWARM_*`。
- 「看得见在干活」：开发模式下 30s 内出现成员状态变化与至少一张任务卡。

---

## 6. 需要你拍板的 6 件事

1. 普通模式是否允许**不选文件夹**直接聊？（我建议：允许，默认 `<home>/workspaces/default`）
2. 开发模式遇到非 Git 文件夹：**自动按普通目录写**（我建议）还是强制先 `git init`？
3. 身份档案层级：**全局 + 会话覆盖**（我建议）还是项目级？
4. 模型入口保留几个：**设置=默认 + 对话内=本次覆盖**（我建议，去掉提供方页的重复选择）？
5. 账号分组：OpenRouter 移到 **API Key**，订阅登录只留 xai/minimax（我建议）？
6. 设置左栏：**按 od-10 重做**（我建议）还是先只改配色/间距？
7. 「保存位置 / 配置文件」卡片：**整卡删掉**（我建议，路径只留关于页一行），还是保留但重写文案？
8. 行内「测试连接」按钮：**删除**（保存即验证 + 页头「全部重新检查」，我建议），还是保留但补 loading/持久化？

---

## 7. 风险

- M1 动到会话创建契约（前后端 + DB 默认值），必须先加迁移/兼容读，避免旧会话打不开。
- 旧 ControllerLoop 是所有「阶段卡/任务板」数据来源，M1 收敛时不能直接删，先并行再切。
- M4 依赖 board 事件保序，若 WS 丢事件，动效会「假活」；需要 snapshot 兜底。
