# BACKLOG — 0.2.0 清欠单

> 42 步计划（P0–P5）只保证「能装、能跑、有防幻觉、有界面」。下面这些是**计划外欠账**，
> 按「用户能不能感知」分级。每条都要能被验证，不允许写「优化一下体验」这种空话。

## A. 用户可感知（先做）

| ID | 欠账 | 现状 / 根因 | 验收方式 |
|---|---|---|---|
| `B-A1` | 左栏缺「新建对话」虚线大按钮与「全部 / 进行中 / 阻塞」筛选行 | P4-04b 重做时只做了分区标题右侧按钮 | 1440×900 截图 + 点击筛选后列表条数变化（组件测试断言） |
| `B-A2` | 中栏缺「更早 N 轮已压缩为索引」分隔行 | 压缩（`memory_compactor`）只写库，没进对话流 | 造 40 轮会话 → 分隔行出现且数字 = 被折叠轮数 |
| `B-A3` | 会话卡缺「3/7 任务」计数 | `swarm_sessions` 无卡计数字段，前端不造假所以没显示 | 新增只读聚合查询（不改表）→ 卡片显示真实计数，0 时不显示 |
| `B-A4` | 中栏缺琥珀色「打回」独立卡 | 只有工具行 error 与结算卡「打回 N」 | 快照补 `rejections` 聚合 → 独立卡显示「谁打回 / 原因 / 时间」，点击跳到任务卡 |
| `B-A5` | 右栏结构与 OD 稿 Threads 视图不同 | TeamPanel 是 Overview/任务板/成员 + 合并队列 | **已决策 2026-12-04：保留现状 + AMENDMENTS 登记**。不改 TeamPanel 结构（理由与 16 项差异清单见 `docs/design/AMENDMENTS.md` A-013）；od-01 的 Work Strip / Threads 保留为设计目标，未删稿、未改 `check_od_views.py` |
| `B-A6` | 消息附件只有 chip，没有缩略图行 / `@file` 提及 | 附件只落盘 + 显示文件名 | 图片附件显示 32px 缩略图，点击预览；`@` 触发文件补全 |
| `B-A7` | 设置面板「外观」显示「即将开放」 | 只跟随系统 | 三态：跟随系统 / 浅色 / 深色，切换即时生效并持久化 |

## B. 工程债（P5 收口后立刻排）

| ID | 欠账 | 为什么必须做 |
|---|---|---|
| `B-B1` | 真实 LLM 闭环的成本/重试/降级策略 | P5-02 第一次真跑会暴露 429、上下文超限、工具调用格式错误；没有策略就是线上事故 |
| `B-B2` | 评测集：同一任务跑 20 次看稳定性 | 一直是最弱环节。没有它，「改提示词后变好了」无法证伪 |
| `B-B3` | `api/messageCompat.ts` 兼容层上移为后端契约 | 现在 `snapshot.messages` 返回 board_messages 行（author/body），前端靠改名层兜底；契约统一后可整份删除 |
| `B-B4` | 崩溃上报与「导出诊断日志」 | 用户机器上没有终端，出问题现在只能让他翻 `%LOCALAPPDATA%` |
| `B-B5` | 自动更新（差分） | 桌面应用不更新等于只发布一次 |
| `B-B6` | 首启时间与安装包体积实测基线 | P5-03/04 出包后要有数字，否则无法判断回归 |

## C. 明确不做（附理由，防止反复讨论）

| 项 | 理由 |
|---|---|
| `Graph` 视图页签 | 与「面向用户、不暴露内部结构」的产品方向冲突，已列入禁用词机检 |
| 自进化热改内核代码 | 只允许改规则文本（`skills/**/*.md`、`role_profiles.json` 的 `custom_instructions`、`AGENTS.md`、DoD 命令），代码路径硬拒 `EVOLUTION_TARGET_FORBIDDEN` |
| 手动「记痛点」按钮 | 与「无感自进化」方向相反，信号必须自动采集 |
| 在 UI 暴露 worktree / 锚点 / Wave / ownership 等内部术语 | 已由 `check_ui_copy.py` 机检拦截 |

## D. 平台接入：模型 / 密钥 / 工具服务（用户在用的 Hermes 有，我们没有）

> 设计依据见 `docs/design/08_providers_secrets_and_tools.md`。**不新开 Phase，编号一律用 `B-D*`。**

| ID | 欠账 | 现状 | 验收方式 |
|---|---|---|---|
| `B-D1` | 模型 Provider 只有 `openai/anthropic/gemini` 三种 | 国内 API（DeepSeek/小米/Moonshot/OpenRouter/Ollama）接入不了 | 加 `openai_compatible` + 自定义 `base_url`；用真实端点跑一次 200 与一次 401 |
| `B-D2` | 没有统一密钥中心 | 只有零散搜索 key，18 类工具服务无处填 | `GET /secrets` 只回掩码；`PUT` 写 DPAPI；`POST /test` 真发请求，失败回真实码 |
| `B-D3` | 没有 CLI 登录态导入 | Codex / Qwen / Claude / Gemini / gh / Hermes 的登录文件都闲着 | 只读扫描 8 个来源 → 返回「检测到 N 项」→ `confirm:true` 才写，源文件 sha256 不变 |
| `B-D4` | 搜索源用户看不到也选不了 | 后端已支持 firecrawl/tavily/brave/exa，前端无入口 | 设置页可选主源；未配置的源不可选；主源失败自动回退并在结果里带 `used_source` |
| `B-D5` | 设置里没有「模型 / 提供方 / 工具与密钥 / 搜索」四个页面 | 现有设置只有「通用」 | 对齐 Hermes 信息密度；Key 只显示掩码；每项带「测试连接」 |
| `B-D6` | 没有原生 OAuth 登录（浏览器授权 + 回环回调） | **已实现 2026-12-04**：loopback PKCE 真监听 `127.0.0.1:0` + 设备码；nous 按 B-D9 标 unsupported | 通用 loopback PKCE + 设备码引擎；只接有公开 client_id 的厂商；无文档的一律不做 |
| `B-D7` | 订阅模型复用的合规提示缺失 | 有技术路径但没说清风险 | 导入前必须显示 `risk_note`；默认关闭；诊断包与日志不含凭据 |
| `B-D8a` | 没有「CLI 作为单轮推理后端」（问答/摘要/评审打分） | 只有 HTTP API；没有 Key 就用不了 | `cli_agent` 单轮模式：扫描 7 种 CLI、显示版本、prompt 走 stdin、超时杀进程树；该模式下**明确无工具**，只借模型能力 |
| `B-D8b` | 没有「CLI 作为卡片执行器」（worker 兜底） | 订阅模型无法参与真正的编码任务 | 卡片 → 独立 worktree → CLI 执行 → **我们跑 DoD + 证据门禁验收**，CLI 自述不参与判定。**已交付 2026-12-04**：`type=cli_worker` + `CliWorkerRunner`（超时杀进程树、不可写/未安装显式失败）；`tests/test_cli_worker.py` 11 passed（含假 CLI 说谎路径） |
| `B-D9` | Nous Portal 无法原生登录 | 实测 `client_id=koven-desktop` → **HTTP 400**，`hermes-cli` → 200，Portal 校验注册 | 走 `B-D8b`（把卡片交给已登录的 `hermes` CLI 执行，我们用证据门禁验收）而不是冒用 `hermes-cli` |
| `B-D11` | `researcher` 角色档案禁止 `run_command`（`WRITE_FORBIDDEN`），而证据门禁只认命令证据 | researcher 卡**永远无法合法交卷**，E2E 只能跑 architect → backend → verifier | 给只读角色开放「只读白名单命令」（`git log`/`grep`/`cat`）或引入 `read_evidence` 类型证据（阅读即证据），不放开写 | **已修复 2026-12-03**：只读角色保留 run_command，但调用期只放行只读白名单（git status/log/diff/show、rg、grep、ls、cat/head/tail/wc/find/tree/pwd/echo），其余 `READONLY_COMMAND_DENIED`；`tests/test_tool_sandbox.py` 24 passed |
| `B-D12` | advance / merges 在渲染层没有 UI 控件 | 用户只能靠自动推进，无法手动「启动验收 / 合入」 | 在 Wave 检查点面板加 `启动验收`、在卡详情加 `合入 main`，都走既有 REST | **已修复 2026-12-03**：团队面板新增「启动验收 / 合入 main」按钮，走既有 advance 与 merges 接口，失败原地显示错误码 |
| `B-D13` | 看板卡的 `evidenceCount` 恒为 0 | 证据门禁与 ToolLogs 都证明真实执行了，卡片上仍显示「依据 0」 | snapshot 回填 `evidence_records` 计数（按 card_id + attempt） | **已修复并验证 2026-12-03**：`evidence_counts(session, run_id)` 聚合正常（实测 `{'card-b54932': 5}`），E2E 看板截图显示卡上「依据 1」，不再是 0 |
| `B-D14` | `test_auth_ws.py` 在全量跑时偶发 `concurrent.futures.TimeoutError` | 实测：单文件连跑 12 次全过；**空载全量连跑 2 次 698/698 全过**（159s / 164s）；此前 3 次失败都发生在后台同时有 NSIS 打包/前端构建的时候（耗时 168s+）。异常来自 starlette `TestClient` 的 portal（`Future.result()`），属**负载下的超时敏感**，不是逻辑错误 | **已修复 2026-12-04**：根因是 `WebSocketTestSession.__exit__` 依次 `close()` → `portal.call(cs.cancel)` → `fut.result()`，GIL 争用下取消投递抢在 `CancelScope` 吸收之前落到 asyncio Task 上，task 以 cancelled 结束 → `fut.result()` 抛 `concurrent.futures._base.CancelledError`（3.11 里与 `TimeoutError` 同族，与「调大超时」无关）。改法：HTTP 走 `httpx.ASGITransport`，WS 用测试内事件循环直驱 ASGI app（`AsgiWebSocket`，无线程/无 portal/无隐式超时）。实测：56 路 CPU 满载下旧版 12 跑 3 红，新版 10/10 全绿（14.8–22.8s/次）；空载 10/10（0.70–0.76s/次） |



## E. 已交付（保留记录，便于回溯）

| ID | 内容 | 交付证据 |
|---|---|---|
| `B-D1` | `openai_compatible` 类型 + 18 项密钥目录 + DPAPI 掩码 + 真连通测试 + 8 源 CLI 登录态只读导入 + 搜索源注册表与回退 | `pytest test_secrets.py(27) + test_search_registry.py(9)`；`GET /secrets` 无明文；github 测试真实 401；搜索 500 → 回退 `used_source=brave` |
| `B-D8` 前置 | 终端环境：pwsh → powershell → cmd 解析、PS5.1 `&&` 降级、引号路径 `&` 规范化 | `tests/test_shell_env.py` 12 例；`meta.shell` 有记录 |
| `B-D9` 前置 | 自带运行时隔离：清 `PYTHONHOME/PYTHONPATH`、随包 runtime 前插 PATH、冻结后 `--mcp` 子命令 | `tests/test_toolchain.py` 8 例；`check_import_layers` PASS |

## 排期建议

1. **P5 收口后第一轮**：`B-A1`、`B-A2`、`B-A3`、`B-A7`（都是小改动、用户每天都在看）。
2. **并行推进**：`B-D1`→`B-D2`→`B-D3`→`B-D4`（后端先行，`B-D5` 前端紧随；`B-D8a`/`B-D8b` 排在其后，避免与 `providers/` 冲突）。
3. **第二轮**：`B-B1` + `B-B2`（先有真实跑通和评测集，后面所有优化才有依据）。
4. **第三轮**：`B-A4`、`B-A6`、`B-B3`、`B-D6`（`B-A5` 已于 2026-12-04 决策：保留现状，见 `docs/design/AMENDMENTS.md` A-013，无需排期）。
5. **上线前**：`B-B4`、`B-B5`、`B-B6`、`B-D7`。
| `B-D15` | ~~Linux 桌面产物~~ → **改为 Linux 无头网关**（用户 2026-12-03 决定：Linux 不做桌面端） | 已完成（2026-12-04）：`serve` 支持 `--host/--port/--token-file`，非回环地址无 token 直接 exit 2；桌面「本地 / 远程」切换，远程不 spawn，baseUrl+token 注入渲染层；启动前两段式探测已接；Windows Server / VPS 安装与隧道步骤见 `INSTALL.md` §1.6。**真实 VPS 上的 7×24 常驻未实测** | 1) `koven serve --host --port --token-file`（显式端口 + 固定 token，拒绝无 token 对外监听）；2) 桌面端加「引擎：本地 / 远程」，远程时跳过 spawn，直接把 baseUrl+token 注入渲染层；3) 安全：默认只建议 Tailscale / SSH 隧道，HTTP 不做裸公网；4) VPS 用 `pipx install` 或 venv 装 CLI（纯 Python，无 Electron）。验收：`test_cli_commands.py` / `test_gateway_mode.py` / `engineHost.test.ts` / `client.engine.test.ts` 全绿；实机 VPS 待跑 |

## F. 2026-12-04 同步（追加，不改 A–E 的判断）

> 写入时点为 2026-12-04。本轮是文档卡：未跑测试、未打包；下面「已交付」只以代码/迁移为准，不以本轮实测为准。
> 详细文件清单见 `docs/archive/HANDOFF-2026-12-03.md` §9（历史存档）。库版本上限现为 **10**（`backend/koven/core/migrations.py`）。

### F.1 已交付（从欠账表移出，保留记录）

| 项 | 交付物 |
|---|---|
| 迁移 v8 | `runs.summary_json`（`{summary, files, error_code}`），写入侧在 `core/orchestrator.py` / `core/batch_runner.py`；**读侧未接**（见 `docs/archive/HANDOFF-2026-12-03.md` §9 P0-1，历史存档） |
| 迁移 v9 | 协作板投递信封五列 + `(session_id, status, deadline_at)` 索引；`core/board.py` 超时扫描 + ack 幂等 |
| 迁移 v10 | `swarm_sessions.agent_mode`（默认 `chat`）+ `workspace_path` |
| chat 模式默认 | `api/swarm_service.py` 按模式分流；`harness/loop.py` 多轮全文；前端删「只读 / 自动」入口 |
| koven_delegate | `harness/delegation.py` + `tools/swarm_tools.py`，默认只读、禁止递归 |
| 搜索降级链 | `integrations/web_search.py` + `integrations/browser_runtime.py`（Playwright 搜索/提取）+ `web_extract`（1..5 URL） |
| 工具白名单 | `roles/registry.py` toolsets 映射 + `runtime/tool_sandbox.py` 二次裁切 |
| 能力真实探测 | `api/capabilities.py`：playwright / 浏览器 / UIA 真探测，缺失给 `degraded` + 中文 reason |
| MCP 启停 | `api/mcp.py` enable/disable + `core/plugins.py` 真写 `config/mcp_servers.json` |
| 扩展中心四页签 | `components/settings/ExtensionsTab.tsx` + `settingsApi.ts` + 双语 key |
| 技能 CRUD | `api/skills.py` + `core/skills_manager.py`（新建 / 删除 / 打开目录，内置只读） |
| `B-B2` 评测集骨架 | `eval/cases/*.json`（5 类可判定用例：改函数 / 跑命令 / 找代码 / 拒绝伪造 / 工具选择）+ `eval/fixtures/` 真实工作区 + `scripts/run_eval.py`（重复 N 次统计通过率与耗时；`--dry-run` 不调模型做判定器自检；`--provider` 走已配置供应商）+ `eval/README.md`。判定只读四类证据：DoD 命令输出 / sha256 内容快照 / 产物文件 / harness `tool_result` 轨迹，不解析模型正文。dry-run 5/5 可判定（baseline 必红、gold 必绿、cheat 必红）；`backend/tests/test_run_eval.py` 9 passed；真实跑 5 用例各 1 次均通过（mimo-v2.6-flash，见 `eval/README.md`） |

### F.2 本轮新增欠账

| ID | 欠账 | 现状 / 根因 | 验收方式 |
|---|---|---|---|
| `B-D16` | verifier 无 web 工具（待定） | `roles/registry.py` 里 verifier 的 `desired_toolsets` 只有 file / terminal / browser / koven，没有 `web`；只能 `browser_*` 看页面，拿不到 `web_search` / `web_extract` 的结构化信源与 `used_source` | 二选一：给 verifier 补 `web` 组，或明确「verifier 只走 browser」并写进角色边界；用一张 verifier 卡验证信源证据可审计 |
| `B-D17` | playwright 未随包 | playwright 只在 `backend/pyproject.toml` 的 `[project.optional-dependencies].browser` 里，不是默认依赖 → 普通 `pipx install` 装出来的 CLI `get_browser_adapters()` 恒为 `(None, None)`，降级链 browser 档不可用（`python -m playwright install chromium` 也救不了，因为环境里没有 playwright 包）。sidecar 已删，随包问题现在是「wheel 默认依赖带不带」 | 决定随包或明确降级；随包需验安装后 `capabilities.browser.available=true` 且 `web_search` 的 attempts 里出现 browser 档 |
| `B-D18` | `web_fetch` 别名残留 | 规范名已是 `web_extract`，但后端 `tools/base.py`、`schemas.py`（`ACTIVITY_KIND_BY_TOOL` / `ATOMIC_TOOL_NAMES`）、`roles/registry.py` 仍登记旧名；前端 `TranscriptFeed.tsx`、`settingsModel.ts`、`stores/teamStore.ts`、`types/swarm.ts`、i18n `tools.web_fetch` 也在用 | 定保留窗口：先把 UI 全部归一到 `web_extract`，再删后端登记；删完跑工具白名单与文案测试。**已修复并验证 2026-12-04**：注册表/原子清单/活动映射只留 `web_extract`，`web_fetch` 仅 `web_tools.execute` 入参别名（结果标 `web_extract`，模型侧 `TOOL_NOT_FOUND`）；前端 `canonicalToolName` 归一历史记录，i18n 只留 `tools.web_extract`「网页提取」；后端 20 passed、前端定向 69 passed |
| `B-D19` | `.worktrees` 下测试被 vitest 误收 | 主仓 `.worktrees/` 检查时有 37 个 worktree 副本；`.gitignore` 只挡 git。`apps/desktop/vitest.config.mts` 的 include 只在 apps/desktop 为 root 时生效，仓库根无 vitest 配置/exclude，从根跑 `npx vitest` 会收进副本且缺 `@` 别名 | 根加 `exclude: ['.worktrees/**']`（或 vitest workspace 只含 apps/desktop）；验收：根跑 vitest 不出现 `.worktrees` 路径 |
| `B-D20` | i18n 门禁不扫 `.ts` | `scripts/check_i18n.py --strict` 只 `SRC.rglob("*.tsx")`，硬编码中文在 `.ts`（toolSummary.ts / settingsModel.ts / stores）不被拦 | 扩到 `.ts` 并排除 `*.test.ts` 与 `i18n/`；先跑一次统计存量，再决定是否直接进 `--strict` |

### F.3 排期增量

1. ~~**下一轮 P0**：结果卡读 `summary_json`、远程引擎探鉴权端点~~ → **已闭环（F.4）**。
2. ~~**发版前**：`B-D17`、`B-D19`、`B-D20`~~ → **已闭环（F.4）**。
3. ~~**可排后**：`B-D16`~~ → **已闭环（F.4）**。

### F.4 2026-12-04 收口（全部欠账关闭）

> 本节只记录**已合并到 main 并有测试证据**的项；「未验证」写在各条的括号里，不当成已完成。

| ID | 结论 | 证据 |
|---|---|---|
| `B-A1` | 左栏虚线大按钮 + 全部/进行中/阻塞筛选 | `d2fcf92`/`7b70216`，vitest 324 |
| `B-A2` | 对话流「更早 N 轮已压缩为索引」，摘要只挂组首轮 | `4ee3c1b`，vitest 348 |
| `B-A3` | 会话卡真实 `3/7 任务`（单查询聚合，total=0 不渲染） | `d85f8f6`，schema_sync PASS |
| `B-A4` | 中栏琥珀「打回」卡 + **迁移 v12** `card_rejections` | `ced69f8`，迁移 `[1..12]` 连续 |
| `B-A5` | 右栏保留现状，16 项差异登记 `AMENDMENTS` A-013 | `d9af1e5`，零 `.tsx` 改动 |
| `B-A6` | 图片附件 32px 缩略图 + 预览遮罩 + `@file` 补全（SVG 拒绝） | `e44a196`，pytest 19 / vitest 425 |
| `B-A7` | 外观三态（跟随系统/浅色/深色），即时生效 + 持久化 | `5c3a031`，vitest 343 |
| `B-B1` | 429/5xx 退避带抖动、超窗压缩重试、工具参数纠错 | `be84e35` |
| `B-B2` | 评测集 5 类可判定用例 + `run_eval.py`（判定只看证据） | `b2675fc`，dry-run 5/5 |
| `B-B3` | `snapshot.messages` 契约上移，删 `messageCompat` 兼容层 | `fbecd3f` |
| `B-B4` | 诊断包导出（脱敏、不含凭据）+ 渲染层崩溃本地日志 | `454d4b6` |
| `B-B5` | 自动更新：`koven update` 一条命令换 CLI + 桌面壳 | `30ddd41`，见 `docs/packaging.md` |
| `B-B6` | 首启/体积基线：`--version` 367ms、zip 155.42MiB、解压 359.23MiB/73 文件 | `74a6702` + `docs/BASELINE.md` |
| `B-D5` | 设置四页（模型/提供方/工具与密钥/搜索） | `593a468`，i18n 900 keys |
| `B-D6` | 回环 PKCE 真监听 + 设备码；**Nous 按 B-D9 关停**（不冒用他人 client_id） | `2838a03` |
| `B-D7` | 订阅/CLI 导入必须显式确认，**后端也拒**未确认请求 | `afc14e0` |
| `B-D8a` | CLI 单轮推理（`tools_allowed=False`） | `5c294e6` |
| `B-D8b` | CLI 作卡片执行器，验收权在 Koven（自述不算证据） | `95fb5c8` |
| `B-D14` | WS 测试负载下 `CancelledError` 根治（根因是 TestClient 跨线程取消竞态） | `4c55036`，56 路满载 10/10 |
| `B-D15` | 无头网关安全边界 + VPS/Windows Server 安装文档 | `fa590b8`/`6ebb156` |
| `B-D16` | verifier 补 `web` 组，且写/删工具默认关闭（只审不改） | `6c89209` |
| `B-D17` | playwright 不随 wheel：由 `koven setup` 安装到 `<home>/runtime/browser`，实测 `available=true` | `d3a3529` + Release 产物实跑 |
| `B-D18` | 工具名统一 `web_extract`，旧 `web_fetch` 仅执行别名 | `1484a4b` |
| `B-D19` | 根 vitest 不再收 `.worktrees` | `616b734` |
| `B-D20` | i18n 门禁扫 `.ts`，存量 124 处登记基线、新增即红 | `616b734` |
| P0-1 | 结果卡读 `runs.summary_json`，未收口不渲染假摘要 | `1d120bc` |
| §5-2 | 远程引擎两段式鉴权探测（连不上/401/通过） | `a522c74` |

**仍未验证（不许当已完成）**：真实订阅凭据跑 `cli_worker` 写盘任务、真实厂商 OAuth 端点、VPS 7×24 常驻、Electron 窗口人工点测。

### F.5 清理记录：`.worktrees/` 残留 worktree（2026-12-04）

> 处理方式：`git worktree remove --force` 删目录，**保留** `hermes-subagent/*` 分支（commit 仍可从分支取）。
> 下表是删除前每个分支相对 `main` 的未合并 commit，作为回退索引。

| worktree | 分支 | 未合并 commit（相对 main） |
|---|---|---|
| `subagent-sa-0-019faba2` | `hermes-subagent/subagent-sa-0-019faba2` | `82ed0f0 fix(cli): koven update 的 CLI 自升级改为退出后由分离进程完成` |
| `subagent-sa-0-1a165fc5` | `hermes-subagent/subagent-sa-0-1a165fc5` | `32a99fa feat(install): 工具链全部收进 <home>（uv / Python / venv / koven shim）` |
| `subagent-sa-0-2330f5fa` | `hermes-subagent/subagent-sa-0-2330f5fa` | `c3773a7 feat(install): scripts/install.ps1 一键装 CLI + koven setup` |
| `subagent-sa-0-29bcd993` | `hermes-subagent/subagent-sa-0-29bcd993` | `717f373 feat(chat): 附件缩略图预览与 @file 补全（B-A6）` |
| `subagent-sa-0-3455e0a6` | `hermes-subagent/subagent-sa-0-3455e0a6` | `d7896f3 fix(cli): desktop.json 记录快捷方式意图，--no-shortcut 后 update 不再偷建 lnk` |
| `subagent-sa-0-48bdff52` | `hermes-subagent/subagent-sa-0-48bdff52` | `899371b feat(install): 安装器改 uv-first 自带 Python，新增 Linux install.sh` |
| `subagent-sa-0-7e3e918f` | `hermes-subagent/subagent-sa-0-7e3e918f` | `6ddb076 fix(oauth): 回环 code 回调强制 state，拒绝无 state 的成功回调`<br>`d1dd2d4 feat(oauth): loopback PKCE 随机端口监听 + 设备码引擎收口，Nous 按 B-D9 关闭` |
| `subagent-sa-0-84e635bc` | `hermes-subagent/subagent-sa-0-84e635bc` | `10a87af feat(installer): 新增 koven-setup.exe 双击引导器（六阶段 + onedir 打包 + CI 附件）` |
| `subagent-sa-0-9546db51` | `hermes-subagent/subagent-sa-0-9546db51` | `5cd364b feat(chat): 结果卡读取 runs.summary_json 收口摘要（P0-1）` |
| `subagent-sa-0-ffbfa4d9` | `hermes-subagent/subagent-sa-0-ffbfa4d9` | `a2bfd1f feat(account): 订阅/CLI 导入风险确认与后端拒绝（B-D7）` |
| `subagent-sa-1-0294b25e` | `hermes-subagent/subagent-sa-1-0294b25e` | `0a5efdf feat(providers): LLM 重试抖动 + 超窗压缩重试 + 工具调用纠错（B-B1）` |
| `subagent-sa-1-770755e9` | `hermes-subagent/subagent-sa-1-770755e9` | `9affcdf feat(cli-worker): CLI 作卡片执行器 + 我们重跑 DoD 验收（B-D8b）` |
| `subagent-sa-1-99fc09c2` | `hermes-subagent/subagent-sa-1-99fc09c2` | `943baaf feat(runtime): 自带 Node 运行时（setup 默认装 + koven setup-node）` |
| `subagent-sa-1-ad6f9655` | `hermes-subagent/subagent-sa-1-ad6f9655` | `3b002a6 feat(engine): 远程引擎两段式鉴权探测，区分连不上/401/鉴权通过（HANDOFF §5-2）` |
| `subagent-sa-1-c56ec218` | `hermes-subagent/subagent-sa-1-c56ec218` | `ccf51b4 docs: 建 docs/README 索引并归档过期文档；删零引用截图脚本；修正 NSIS/PyInstaller 过期描述` |
| `subagent-sa-1-f359a6d4` | `hermes-subagent/subagent-sa-1-f359a6d4` | `d2fcf92 feat(desktop): 左栏新建对话虚线大按钮 + 全部/进行中/阻塞筛选（B-A1）` |
| `subagent-sa-2-349d866c` | `hermes-subagent/subagent-sa-2-349d866c` | `08944ce feat(diagnostics): 诊断包导出 + 渲染层崩溃本地日志（B-B4）` |
| `subagent-sa-2-39c24f3b` | `hermes-subagent/subagent-sa-2-39c24f3b` | `1719f74 feat(eval): 评测集骨架 + 稳定性跑法（B-B2）` |
| `subagent-sa-2-8c9e60e4` | `hermes-subagent/subagent-sa-2-8c9e60e4` | `dc6c9db feat(desktop): 对话流显示已压缩轮次分隔行（B-A2）` |
| `subagent-sa-2-f5a4e3fc` | `hermes-subagent/subagent-sa-2-f5a4e3fc` | `6ebb156 docs(gateway): Windows Server / VPS 无头网关安装与隧道步骤（B-D15）`<br>`5be4e3d test(engine): 远程引擎注入与 serve 安全边界用例（B-D15）` |
| `subagent-sa-3-2c08c43f` | `hermes-subagent/subagent-sa-3-2c08c43f` | `8b40b69 feat(session-card): 会话卡显示真实任务计数 3/7（B-A3）` |
| `subagent-sa-3-5a32f67a` | `hermes-subagent/subagent-sa-3-5a32f67a` | `bb5a70e feat(providers): 本机 CLI 单轮推理后端（7 种扫描 / stdin / 杀进程树 / 明确无工具）（B-D8a）` |
| `subagent-sa-3-664613c1` | `hermes-subagent/subagent-sa-3-664613c1` | `163e43b feat(baseline): 首启时间与安装体积实测脚本 + 真数字基线（B-B6）` |
| `subagent-sa-3-f74bfa12` | `hermes-subagent/subagent-sa-3-f74bfa12` | `d9af1e5 docs(design): B-A5 收口——右栏保留现状，登记 A-013 差异清单` |
| `subagent-sa-4-74ebe8fc` | `hermes-subagent/subagent-sa-4-74ebe8fc` | `7f7cafa feat(desktop): 设置外观三态（跟随系统/浅色/深色）立即生效并持久化` |
| `subagent-sa-4-add4b087` | `hermes-subagent/subagent-sa-4-add4b087` | `a8d2466 feat(snapshot): snapshot.messages 契约上移后端，删除 messageCompat 兼容层（B-B3）` |
| `subagent-sa-5-8e609dfb` | `hermes-subagent/subagent-sa-5-8e609dfb` | `7ddb848 chore(tools): B-D18 收口——web_extract 文案统一「网页提取」，补历史别名回归` |
| `subagent-sa-5-9d702598` | `hermes-subagent/subagent-sa-5-9d702598` | `a440d04 feat(settings): 补模型/提供方/工具与密钥/搜索四页（B-D5）` |
| `subagent-sa-6-7ecb3abf` | `hermes-subagent/subagent-sa-6-7ecb3abf` | `0080c5c chore(ci): 根 vitest 作用域收敛 + i18n 门禁扩到 .ts（B-D19/B-D20）` |
| `subagent-sa-7-565c6d7c` | `hermes-subagent/subagent-sa-7-565c6d7c` | `cc687de feat(desktop): B-A4 中栏琥珀打回卡 + 打回事件聚合` |

合计 30 个 worktree / 32 个未合并 commit；分支保留，worktree 目录删除。

#### F.5.1 三个「未注册」残留目录（`.git` 已丢失，删除前记录）

> 这 3 个目录不在 `git worktree list` 里（`.git` 已不存在，目录残缺：相对分支树缺 212 个文件），
> 内容不可靠；对应分支仍在仓库里，commit 未进 main。

| 目录 | 分支 | commit |
|---|---|---|
| `.worktrees/subagent-sa-0-5a26eaf9` | `hermes-subagent/subagent-sa-0-5a26eaf9` | `1510a84c` feat(chat): 停止后说明已改文件保留在工作区 |
| `.worktrees/subagent-sa-0-24fbb505` | `hermes-subagent/subagent-sa-0-24fbb505` | `f47c43b5` chore(packaging): 删除按 setup.exe 找产物的死脚本，清理 NSIS/installer.nsh 旧说法 |
| `.worktrees/subagent-sa-0-fc6c54a4` | `hermes-subagent/subagent-sa-0-fc6c54a4` | `86918ea8` refactor(tools): 收敛 web_fetch 别名为执行层输入，注册表只保留 web_extract |

分支保留，目录删除（2026-12-04）。

## §F.6 子代理分支与 worktree 清理（2026-12-04 晚）

以下分支的改动已按文件级合并进 main（逐个 `git checkout <branch> -- <files>`，见对应 commit），
worktree 已删除；分支本身保留作为回退线索。

| 分支 | 最新提交 |
|---|---|
| `hermes-subagent/subagent-sa-0-0533a34c` | 8e81a6b feat(config): 设置页可写配置键 8 -> 26，新增 float 类型与范围/枚举校验 |
| `hermes-subagent/subagent-sa-0-0a789290` | 0e134cf fix(sessions): 未指定 workspace_mode 时按项目类型选隔离策略 |
| `hermes-subagent/subagent-sa-0-5d0fe307` | be9fad6 feat(providers): expose key source (vault/.env) in API and models table |
| `hermes-subagent/subagent-sa-0-b05370bc` | fdd281e feat(settings): 左导航按通用/模型与账号/能力/团队/关于重排，账号页改名登录与订阅 |
| `hermes-subagent/subagent-sa-0-f2e6dcba` | 4425b55 feat(settings): 对话与上下文页落地 — 四行真实配置 + 高级折叠 + chat 页签 |
| `hermes-subagent/subagent-sa-1-47c9e7dc` | 0da7a5e style(ui): 细节收口 — send hover、工具行合一、圆角/字号/遮罩令牌化 |
| `hermes-subagent/subagent-sa-2-096d55d3` | 8d3af95 feat(providers): 持久化上次连接测试结果 last_test |
| `hermes-subagent/subagent-sa-3-0e7a9e6f` | f409279 feat(tools): 能力字段与真实校验状态，去掉 unsupported 测试按钮 |
| `hermes-subagent/subagent-sa-3-2d32e96b` | dc72229 test(audit): 回归覆盖 chat 工具集 / prompt 预算截断 / 压缩保留窗口 |
| `hermes-subagent/subagent-sa-3-603a9308` | f1a87df fix(settings): 设置页文案第二遍清理，行内解释句只留名称/值/操作 |
| `hermes-subagent/subagent-sa-3-ca975c66` | 1b2d3e5 fix(composer): 移除运行方式 pill；运行中只留停止按钮；turn 请求体不再带 mode |
| `hermes-subagent/subagent-sa-5-958be797` | 8931fd9 feat(providers): 状态列落行内上次测试，删除占位按钮与重复诊断区 |

## 2026-12-04 全量更名

项目由 `dev-swarm` / `DevSwarmDesktop` 统一更名为 `koven-agent`。

**已改**
- Python 包名 `dev_swarm` → `koven`（`backend/koven/`，wheel 名 `koven_agent-<version>-py3-none-any.whl`，entry point `koven.cli:main`）。
- 环境变量 `DEV_SWARM_HOME` → `KOVEN_HOME`，`DEV_SWARM_*` → `KOVEN_*`，`DEVSWARM_*` → `KOVEN_*`（CI 的 `KOVEN_RG_PATH` 同步）。
- 数据目录 `DevSwarmDesktop` → `Koven`；示例路径 `E:\dev-swarm-data` → `E:\koven-data`。
- 旧发行名兼容代码删除：`CLI_LEGACY_DIST_NAME`、`_uninstall_legacy_cli_dist`、`scripts/install.ps1` 的 `Get-LegacyToolVersion` 与迁移块；不再自动卸载 `dev-swarm-backend`。
- 脚本 / CI / 引导器中的包名、模块名、产物名残留统一为 `koven`；`release.yml` 的 CLI wheel 名改为 `koven_agent-<version>-py3-none-any.whl`。

**未改（有意保留）**
- `docs/archive/`、`docs/baseline/`：历史存档快照，保持旧名原样。
- `docs/design/01..05_*.md`：5 个只读设计底稿（chmod 444），未随更名改动。
- 字符串 `hermes-dev-swarm`：另一个只读参考仓库的路径，保留原样。

**验证方式**
- 四个门禁：`check_i18n.py --strict`、`check_ui_copy.py`、`check_schema_sync.py`、`check_import_layers.py`。
- 脚本自检：`check_cli_bundle.py --no-build`、`check_mode_policy.py`、`check_od_views.py`、`verify_mcp_catalog.py --help`、`install.ps1` PowerShell 解析。
- 回归：后端 `pytest`、前端 `vitest`、`typecheck`。


### F.6 更名批次子代理提交（2026-12-04，已文件级合并）

| 分支 | commit | 内容 | 合并方式 |
|---|---|---|---|
| `hermes-subagent/subagent-sa-0-2cec3e10` | `7080ffd` | `test_cli_uninstall.py` 的 `from koven import cli` | 手工应用同一行 |
| `hermes-subagent/subagent-sa-1-d7ff7d1e` | `3138f03` | `apps/desktop` 6 处收尾（品牌 / 数据家目录 / sidecar 测试隔离） | `git checkout 3138f03 -- <6 files>` |
| `hermes-subagent/subagent-sa-2-3a7fb53e` | `6277d10` / `90b2ea2` | `scripts/`、CI、`docs/BACKLOG.md`、README/INSTALL 旧名清理 | 4 个文件 checkout，其余与主树已一致 |

worktree 已删、分支已删；上表 hash 即回退索引。

### F.7 桌面端分家批次（2026-12-05，已合并）

| 分支 | commit | 内容 | 合并 |
|---|---|---|---|
| `hermes-subagent/subagent-sa-0-e8ec9231` | `ec2d534` | P1/P2：侧栏按模式分家、团队面板仅 dev、删「全部/进行中/阻塞」、§4 空态文案（14 文件） | main `3f41f05` |
| `hermes-subagent/subagent-sa-1-c7e59387` | `346030a` | P6：backend 内 `Dev Swarm` → `Koven`（19 文件 / 26 处） | main `378229b` |
| `hermes-subagent/subagent-sa-0-95616ebd` | `e892cbe` | 12 家订阅认证调研矩阵 | main `a54ebcd` |

合并后自测：vitest 635 passed / tsc 无错 / node 12 项 15 passed / 4 门禁 PASS；后端全量 pytest 由父会话复核。
worktree 与分支已删（`sa-0-e8ec9231` 目录因被占用残留，下次清理）。

### 2026-12-05 真机问题记录

见 `.hermes/plans/BUGS-2026-12-05.md`：

- 开发模式对话 500（`Internal Server Error`）——已加引擎 5xx 日志（`<home>/logs/engine.log` + `detail.hint`），**根因待查**
- 会话缺「删除 / 归档」入口——后端 `PATCH/DELETE /api/v1/sessions/{id}` 已有，前端未接

### 2026-12-05 全仓审计汇总

后端一致性、前端（图标 / 清单 / 拖动 / 状态）、文档 vs 代码三条审计线的真实输出汇总在
[`.hermes/audit/2026-12-05-consolidated.md`](../.hermes/audit/2026-12-05-consolidated.md)
，按「P0 必须修 / P1 该修 / P2 文档 / 待决定」分组，每条带 `file:line`。
后续收口时以该文件的条目标记为索引，在这里或对应卡片上更新状态。
