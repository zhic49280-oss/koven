# Koven 产品评审记录（2026-12-03 第二轮 · 用户实测反馈）

> **历史存档（2026-12-03 快照，已过期）**：本文件只记录当轮评审，不施工。已立项项的处理结果见 [`docs/BACKLOG.md`](../BACKLOG.md) §F.4。

> 性质：**只记录、不施工**。用户要求「记录并分析，不要操作」。
> 上一份结构差距分析见 `docs/INSTALL-LAYOUT-GAPS-2026-12-03.md`。
> 本文件不新增 `B-*` 编号；立项时再按 `docs/BACKLOG.md` 规则登记。

---

## 0. 本轮用户拍板的方向（已确认，待立项）

| # | 决策 | 用户原话要点 |
|---|---|---|
| D1 | **配置用 `config.yaml`** | 「配置用 config.yaml」 |
| D2 | **密钥用 `.env`** | 「.env 这种方式挺好的」（放弃纯 DPAPI 黑盒） |
| D3 | **技能、插件都要做** | 「技能插件都要做」 |
| D4 | **技能 / 插件 / MCP 合并到设置的一个页签，内部再用 tab 分类** | 「就把技能，插件，mcp 放到同一个地方，用 tab 分类就可以了」 |
| D5 | **会话是普通对话**，项目可选，无项目也要有工作区 | 「会话就是单纯的会话啊，我和模型对话」「可以加项目也可以不加」 |
| D6 | **只读不该默认**：权限由总控判断后派给成员 | 「不应该是说总控了解到需要读取文件…然后让对应的团队成员去只读，然后给出分析报告」 |
| D7 | **不要自动 git 分支** | 「你好像还弄了什么自动 git 分支，我就不能开启普通对话吗」 |
| D8 | **模型列表从 URL 返回**，不要写死 | 「从 url 返回什么模型就显示什么模型」 |
| D9 | **输入框要有模型 / 思考等级选择**，附件不要单独写出来 | 「输入框也要改一下，要可以选择模型，思考等级这样」 |
| D10 | **所有工具都要真 logo** | 「最好是全部要拿到 logo，也是必须要拿到的啊，怎么会拿不到呢」 |
| D11 | **搜索源要有默认源 + 登录即用**（默认改 firecrawl，登录会员可用 Nous 搜索） | 「hermes 上是登录就会提供的…把那个 nous 改成 firecrawl」 |
| D12 | **GitHub 要提供「登录」而不只是 Token** | 「github 提供密钥和登录两种使用方式，这里为什么不妨登录选项呢」 |

---

## 1. 【P0 阻断】协作板 `post_message` 100% 失败 —— 这就是「发一条消息就失败」

### 1.1 现场证据（用户机器 `%LOCALAPPDATA%\Koven\db\swarm.db`，只读查询）

| 表 | 实测 |
|---|---|
| `runs` | 2 条，**同一标题**，created_at 相差 5 秒，phase 都是 `planning` |
| `cards` | 1 条 `card-844d5f`，role=researcher，status=`contract`，attempt=`0` |
| `board_messages` | **0 行** |
| `chat_turns` | 2 行（user「分析一下项目的目录结构给我看看」+ architect 结论） |
| `tool_execution_logs` | 0 行 |
| `llm_requests` | 7 条，全部 `error_code=''`（模型侧是通的，小米 MiMo 正常返回） |

architect 自己那条 turn 的原话（`chat_turns.content`）：

> 「已创建只读 audit Run（run-e67755fb，wave 1 / researcher 卡片待扫描），但消息派发接口报 run_id 冲突未能回写 handoff，目录结构分析报告尚未产出。」

工具调用记录（`chat_turns.tool_calls_json`）：

| # | 工具 | ok | 参数要点 |
|---|---|---|---|
| 0 | `devswarm_init_run` | **false** | `cards[0].role="auditor"` |
| 1 | `devswarm_init_run` | true | 改成 `role="researcher"` → 建出第二个 run |
| 2 | `devswarm_status` | true | — |
| 3 | `devswarm_post_message` | **false** | `run_id/body/kind/to_roles` |
| 4 | `devswarm_post_message` | **false** | 同上（去掉 to_roles 再试仍然失败） |

### 1.2 根因（已定位到行）

`backend/dev_swarm/runtime/controller_loop.py:487-488`：

```python
if name == "devswarm_post_message":
    return {**self.orchestrator.post_message(session_id=session_id, run_id=rid, **data), "text": "message posted"}
```

而 `DevSwarmOrchestrator.post_message`（`core/orchestrator.py:1497`）的签名是
`(*, session_id, run_id, author, kind, content, to_role, card_id, thread_id, …)`。

`data` 里带的是模型工具 schema 的字段：`run_id`、`body`、`kind`、`to_roles`、`card_id`
（schema 见 `tools/swarm_tools.py:262-287`）。所以：

1. `run_id=rid` 与 `**data` 里的 `run_id` **重复传参** → `TypeError: got multiple values for keyword argument 'run_id'`；
2. 即使去掉重复，`body` / `to_roles` 也不是 `post_message` 的参数 → 仍然 `TypeError`。

异常被 `except Exception` 捕获成 `{"ok": False, "error": "TypeError: …"}`（`controller_loop.py:492-493`），
**所以这个工具永远返回失败，与内容、角色、Run 都无关。**

### 1.3 影响链（为什么整条产品链是断的）

```
architect 发 handoff（post_message）
   → 恒失败（TypeError）
     → card 永远停在 contract / attempt=0
       → worker 从未启动，tool_execution_logs=0，evidence=0
         → run 永远停在 planning
           → UI 展示「运行中/失败/0 条消息」，用户看到「任务失败」
```

旁证：`board_messages` 为 0 行，所以中栏「0 条消息」不是前端没刷新，是**真的没有一条协作消息落库**。

### 1.4 连带发现的三个独立缺陷

| # | 缺陷 | 证据 |
|---|---|---|
| a | 角色 `auditor` 不合法，但模型第一轮就用它，说明 **system prompt/角色清单与 `CARD_ROLES` 不一致**（`orchestrator.py:_normalize_role` 只认 CARD_ROLES，否则 ValueError） | `init_run` 第一次 ok=false |
| b | `init_run` **无幂等**：模型重试即多建一个 run（现场 2 个同标题 run 并存） | `runs` 2 行、相隔 5 秒 |
| c | 工具失败原因**不落库**：`_persist_turn` 只存 `name/args/ok`，丢掉 `error`（`controller_loop.py:530`）→ 事后无法从 DB 诊断「为什么失败」 | `tool_calls_json` 里 `result: null` |

### 1.5 为什么一直没被发现

`backend/tests` 里 `post_message` 的用例集中在 `db.post_message`、orchestrator parity、worker 权限，
**没有一条覆盖 `ControllerLoop.dispatch_controller_tool("devswarm_post_message")` 这条真实路由**
（`grep -rn "dispatch_controller_tool" backend/tests` 为空）。单测绿、链路断。

---

## 2. 【P0 阻断/正确性】对话历史读的是另一张表

- 后端 `snapshot.messages` = `db.list_messages()` = **`board_messages`**（`core/db.py:1003-1014`）。
- 真实对话在 **`chat_turns`**（user 提问 + architect 回答）。
- 前端 `client.ts:359` 把 `snapshot.messages` 经 `toChatTurns()` 交给中栏。
- 现场：`board_messages=0`、`chat_turns=2` → 界面「0 条消息」，刷新后对话历史消失。

这是 `docs/BACKLOG.md` 里 `B-B3`（`messageCompat.ts` 兼容层）的真实后果：**契约没统一，读错了源**。
（本轮未改；需要确认是否所有会话都这样，还是只有本会话——建议下次用两个已知会话对比验证。）

---

## 3. 会话模型：用户预期 vs 现状

| 维度 | 用户预期 | 现状（证据） |
|---|---|---|
| 会话本质 | 普通对话，我跟模型说话 | 每条消息都进 `Architect` 控制器循环（`swarm_service.run_turn` → `ControllerLoop.run_turn`，`swarm_service.py:549-577`）；没有「纯聊天」通道 |
| 项目 | 可挂可不挂；不挂也要有工作区 | 新建会话必须选项目分支；非 git 项目 → `workspace_mode='readonly_head'`（`NewSessionDialog.tsx:41`） |
| 只读 | 不该是会话属性；是「总控派成员去读」的工具级权限 | 只读是**会话级开关**，`Composer` 里 `readOnly = workspace_mode==='readonly_head'`（`Composer.tsx:70`），并把 mode 强制成 audit |
| git 分支 | 不要自动建分支 | 新建会话默认 `isolated_worktree`（git 项目），`NewSessionDialog.tsx:99` |
| 权限模型 | 总控判断 → 派成员执行 → 回报 | 现在 architect 自己就被 `WRITE_TOOLS/EXEC_TOOLS` 挡住（`orchestrator.py:pre_tool_call`），但派发又断了（§1）→ 两头都走不通 |

结论：**「只读/独立分支」是工程实现泄露到用户概念层**。用户要的是「会话 = 对话 + 需要时团队介入」，
而现在是「会话 = 一次 Swarm Run 的容器」。

---

## 4. 中栏与输入区（用户点名「一连串没用的功能」）

### 4.1 现在的元素（截图 1/4 对照代码）

| 位置 | 元素 | 代码 |
|---|---|---|
| 会话标题右侧 | `只读` `版本 —` `还没读过文件` `重新读取` `从这里新建对话` `0 条消息` | `ContextHealthBar.tsx`（标题/分支/sha/健康胶囊/reground/fork）、`StaleContextBanner.tsx`、`TranscriptFeed.tsx`（从这里新建对话） |
| 输入区上方 | `只读` `+ 添加图片` `Enter 发送 · Shift+Enter 换行 · Ctrl+V 粘贴图片` | `Composer.tsx` + `i18n zh-CN.ts:119-121, 251-255, 746` |
| 卡片上 | `受原因:` `退回原因:`（空值也显示） | 右栏任务卡 |

用户要求：**顶部只留会话名**；中间对话；底部输入框（可选模型 + 思考等级）；附件收进 `+` 菜单（截图 8 已经有一个「附加」菜单：文件/文件夹/图片/粘贴图片/URL/提示词片段 —— 但这个菜单属于 Hermes，佐证目标形态是图标化）。

### 4.2 需要新增的能力（目前完全没有）

| 能力 | 现状 |
|---|---|
| 输入框选模型 | 无。模型选择只在设置→模型里设默认 |
| 思考等级（reasoning effort） | 无。Hermes 底部就有 `High`（截图 6） |
| 附件统一入口 | 只有「添加图片」按钮 + 粘贴；无文件/文件夹/URL |
| 会话名可改 | 无入口（新建即「新对话」） |

---

## 5. 设置信息架构

### 5.1 现状

`SettingsDialog.tsx:22` 页签：`general / models / tools / account / roles / extensions / about`。

- `extensions`（扩展，4）= **MCP 精选目录**（`ExtensionsTab.tsx`：playwright / windows-computer-use / python-mcp / web-search），安装走 `POST /mcp/servers/{id}/install`。
- **技能没有设置入口**：`grep skills apps/desktop/src/components/settings` = 0；技能只在 `_internal` 只读。
- **插件不存在**。
- 「打开数据目录」入口不存在（接口有、前端 0 调用，见上一份文档 §3.3）。

### 5.2 用户要的形态

一个页签（如「扩展」），内部 tab 分类：**技能 / 插件 / MCP**，每类可浏览、启用/禁用、打开目录。

---

## 6. 配置与密钥（D1/D2 的落地方案）

### 6.1 实测现状

| 项 | 现状 |
|---|---|
| `config.yaml` | **只有 CLI 读写**（`cli.py:59/203/224`）；引擎的 `ConfigStore` 白名单里**没有** `config.yaml`（`storage/config_store.py:36-45`）→ CLI 改完桌面不变 |
| 用户配置 | 6 个 JSON 懒创建：`settings/providers/role_profiles/search/mcp_servers/team_presets/skills`，装完实际只有 `providers.json` |
| `.env` | **不存在**；`doctor` 检查它（`cli.py:533/617`）并提示「密钥请放 .env」，但全仓**无 dotenv 加载**（`pyproject.toml` 无依赖） |
| 密钥实体 | `config/secrets.dpapi`（DPAPI 密文，442 B） |

### 6.2 建议方案（待用户确认细节）

1. **单一事实源 = `<home>/config.yaml`**：引擎启动读它（新增 `ConfigStore` 之外的 yaml 加载层），CLI 与桌面共读共写；点路径读写保留。
2. **`.env` 作为密钥唯一输入口（像 Hermes）**：
   - 明文 UTF-8，`#` 注释保留，原子写；
   - 启动时加载进进程环境（仅限 `*_API_KEY` / `*_TOKEN` 白名单），再分发给 provider/secrets 解析层；
   - UI 的「密钥输入框」落盘到 `.env`（掩码回显），不再写 DPAPI；
   - DPAPI 降级为 MCP 子进程 env 注入的加密存储（可选保留）；
   - `doctor` 的 `.env` 检查随之变成真检查（有内容/含哪些 key，绝不打印值）。
3. **兼容**：已有 `secrets.dpapi` 首次启动迁移进 `.env`，迁移后写 `migration.json` 标记，不重复执行。

---

## 7. Logo 缺口（已实测可拿到，不是「拿不到」）

### 7.1 现状

- 设置→工具与密钥共 **17 项**，工具侧代码复用 `assets/providers/<id>.png`，没有就退两字 monogram（`ToolsTab.tsx:81`）。
- 实测缺失（`assets/providers/` 只有 60 个模型厂商图标）：

| 工具 id | 现状 | 可用来源（本轮实测 HTTP） |
|---|---|---|
| firecrawl | MISSING | Simple Icons **404**；favicon `firecrawl.dev` **200** PNG 547B |
| tavily | MISSING | Simple Icons **404**；favicon `tavily.com` **200** PNG 1116B |
| brave | MISSING | **Simple Icons 200（矢量，首选）** |
| exa | MISSING | Simple Icons **404**；favicon `exa.ai` **200** PNG 309B |
| github | MISSING | **Simple Icons 200（矢量）** |
| fal | MISSING | Simple Icons **404**；favicon `fal.ai` **200** PNG 1178B |
| stability | MISSING | Simple Icons `stabilityai`/`stability-ai` 均 **404**；favicon `stability.ai` **200** PNG 12007B |
| elevenlabs | MISSING | **Simple Icons 200（矢量）** |
| openai-image | MISSING | **零成本**：复用已有 `openai.ico` |
| gemini-image | MISSING | **零成本**：复用已有 `gemini.png` |
| replicate | 有 `replicate.jpg` | 建议换成 Simple Icons 的矢量版（当前 jpg 在浅色卡片偏糊） |
| siliconflow | 有 `siliconflow.png` | 可保留 |
| brv | MISSING | 自托管/内部服务，**无公开品牌**（需用户确认是否跳过） |
| hindsight | MISSING | 自托管记忆服务，**无公开品牌**（同上） |

结论：**14 个缺口里 12 个能拿到真图**（6 个矢量 + 5 个官方 favicon + 2 个复用现有）；
只有 `brv` / `hindsight` 这类自托管服务需要确认是否允许 monogram。

### 7.2 建议采集顺序（写进流程，避免再出现「拿不到」）

1. 官方 press/brand 页的 SVG（最清晰，优先）；
2. Simple Icons（CC0 矢量，`cdn.jsdelivr.net/npm/simple-icons@latest/icons/<slug>.svg`）；
3. 官方 favicon（`https://www.google.com/s2/favicons?domain=<d>&sz=128`，**必须 -L 跟随 301**）；
4. 兜底 monogram（仅限自托管/无公开品牌的条目，并在汇报里点名）。

每张落盘前用 vision 复核「是不是这个品牌」（踩过的坑：github.com 的 favicon 给的是平台标）。

---

## 8. 模型列表写死 2 个（D8）

- `providers.json` 里 `models` 是**保存时写死的数组**（当前 `["mimo-v2.6-flash","mimo-v2.6-pro"]`）。
- UI 只显示 `provider.models.length`（`ModelsTab.tsx:87-88`）。
- 后端**已经有**探测接口：`GET /api/v1/providers/{id}/models`（`api/providers.py:411-431` → `gateway.list_models` → `GET {base}/v1/models`）。
- **前端从未调用这个接口**（`settingsApi.ts` 无对应函数）。
- 目标：保存成功后探测一次，把真实列表写回并展示；输入框的模型选择器也读这份列表。

---

## 9. 面向开发者的文案（用户点名）

| 位置 | 当前文案 | 问题 |
|---|---|---|
| 工具与密钥 | 列头「端点 / 说明」；副标题「只填密钥，保存在本机」 | 开发者口径 |
| 工具与密钥 | 「搜索 + 抓取一体」「AI 原生搜索（每次测试消耗 1 条额度）」「仅登记来源」「官方没有可校验的端点，只做登记来源，不做假绿点」 | 全是工程决策，用户不需要 |
| 输入区 | 「只读」「添加图片」「Enter 发送 · Shift+Enter 换行 · Ctrl+V 粘贴图片」 | 操作说明应图标化/悬浮提示 |
| 中栏 | 「还没读过文件」「重新读取」「从这里新建对话」「0 条消息」 | 内部状态外露 |
| 任务卡 | 「受原因:」「退回原因:」（空值仍显示标签） | 半截文案 + 空行噪音 |
| 设置 | 「Providers」「BASE URL」「encrypted」 | 中英混排 + 内部值 |

对齐原则（已有门禁 `check_ui_copy.py`，但显然没覆盖这些）：**界面上不出现内部枚举、协议名、调用次数、工程取舍说明**。

---

## 10. GitHub：只要 Token 没有「登录」（D12）

- 现状：工具与密钥里 GitHub 一行只有「粘贴 Token」+「测试连接」；账号页的登录是**模型厂商 OAuth**（`/oauth/providers`），不含 GitHub。
- 已在的底座：`/import/sources` 能读本机 `gh` 登录态（**只读导入**，`B-D3`）。
- 目标：GitHub 行提供「使用 GitHub 登录」（device flow，复用 `B-D6` 的 loopback/device 引擎），登录后该行直接显示「已连接 · <账号>」。

---

## 11. 搜索源：缺「默认源 + 登录即用」（D11）

- 现状：4 个源（Firecrawl / Tavily / Brave / Exa）平铺，都要 Key，**没有主源概念，也没有回退顺序的 UI**。
- 后端其实已有回退链与 `used_source`（`B-D1` 已交付：主源失败自动回退）。
- 用户方案：默认走 Firecrawl；登录了有会员的账号（如 Nous）则可直接用自带搜索；填 Firecrawl Key 即切换。
- 需要补：`search.json` 的 `primary` 字段暴露到 UI + 登录态驱动的「可用来源」列表。

---

## 12. 「功能都是表面的」——逐项审计（用户质疑的正面回答）

| 功能 | 判定 | 证据 |
|---|---|---|
| 工具与密钥保存 / 测试连接 | **真** | `PUT /secrets` 写 DPAPI；`POST /secrets/test` 真发请求；现场 `llm_requests` 有真实 probe 记录 |
| 模型保存 / 测试 | **真** | 同上，小米探测 543ms 成功 |
| 模型数量列表 | **假** | 写死 2 个，探测接口未被调用（§8） |
| MCP 扩展安装 | **接口真、未验证** | `POST /mcp/servers/{id}/install` 存在；本轮没点过安装 |
| 技能 | **无入口** | 设置 0 处引用；`skills/` 空目录 |
| 插件 | **不存在** | 无目录、无接口、无 UI |
| 发送消息 → 团队执行 | **断** | `post_message` TypeError（§1） |
| 对话历史 | **断** | 读 board_messages 而非 chat_turns（§2） |
| 停止 / 引导 | **真** | `interrupt_run` / `steer_run` 有实现与用例；引导「0 个成员」时如实返回 0 |
| 结果卡 | **半断** | UI 已做，run 无 summary 字段（HANDOFF §5.1） |
| 只读 / 独立分支 | **概念错位** | 会话级开关，不是工具级权限（§3） |
| 外观三态 | **未做** | `B-A7`，`settings.appearanceHint` 写「即将开放」 |

结论：不是「全部表面」，而是**核心闭环（派单）断了，导致所有下游看起来都假**。
优先级应是「先修 §1 + §2，让一条消息能真的跑完一个只读分析」，再谈 UI 重排。

---

## 13. 待用户确认（按决策成本排序）

1. `.env` 明文是否可接受（Hermes 同款）？DPAPI 是否保留给 MCP？
2. `config.yaml` 与现有 6 个 JSON 的边界：全部收敛进 yaml，还是 yaml 只放「用户可改项」（模型/搜索/外观），内部状态仍用 JSON？
3. 会话改造范围：是否允许「无项目会话」直接连本地默认工作区？默认工作区目录放哪（`%LOCALAPPDATA%\Koven\workspaces\`）？
4. 只读改法：删除会话级 `workspace_mode`，还是保留但默认「可写」、只读变成 Run 的 mode？
5. `brv` / `hindsight` 允许 monogram 吗？
6. 技能/插件/MCP 合并页签的命名（「扩展」还是「能力」）？
7. GitHub 登录是否本轮就做（依赖 device flow，工作量中等）？

---

## 14. 本轮明确不做

- 不改任何代码、不打包、不改用户数据库、不写 `.env`。
- 不新增 `B-*` 编号（等 §13 确认后统一登记）。
