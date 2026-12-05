# 前端硬编码 vs 后端事实源 · 只读审计

- 仓库：`koven-agent`，基线 commit `5f9f527`（worktree `subagent-sa-0-1a87e83d`）
- 范围：`apps/desktop/src/**` 的常量/映射表，对照 `backend/koven/{schemas.py, roles/*, providers/*, core/*}`
- 方法：只读（grep / read_file / 门禁脚本），**未改任何代码、未跑 build**
- 结论先行：**P0 = 1 条**（`evidence_status` 词表三处不一致），P1 = 12 条（可归为 9 组），P2 = 18 条

> 先纠正任务里的一个前提：`CardStatus` 实际是 **6** 种（`backend/koven/schemas.py:123-131`），
> 不是 8 种。看板 5 列只吞掉 **1** 种（`interrupted`），不是 3 种。下面按真实数字写。

---

## 1. 数量 / 枚举写死（N ≠ M 或后端可扩展）

| # | 位置 | 前端写死内容 | 后端事实源 | 后果 | 修法 | 优先级 |
|---|---|---|---|---|---|---|
| 1.1 | `apps/desktop/src/components/team/TeamDrawers.tsx:37-42`<br>`apps/desktop/src/stores/teamStore.ts:511` | `READ_STATUS_KEY = {fresh, stale, missing, unknown}`，用来渲染 `card.evidenceStatus` | `cards.evidence_status` 的真实取值由 `backend/koven/core/evidence_gate.py:124-133` 决定：`ok` / `stale` / `missing`（默认 `none`，见 `core/migrations.py:177`）；`schemas.py:298` 注释里写的 `verified` 是**从未被写入**的值 | 验收**通过**的卡（`evidence_status='ok'`）在抽屉里显示「未知」；`missing` 被翻成「文件不见了」（这是上下文锚点语汇，不是证据语汇），语义错位 | 前端映射改为 `ok/none/missing/stale` 四值 + i18n 新 key；后端同步修 `schemas.py:298` 注释并加 `EVIDENCE_STATUSES` 常量供镜像 | **P0** |
| 1.2 | `apps/desktop/src/stores/teamStore.ts:22,29-35,459-474`<br>`components/team/TeamBoard.tsx:89-99` | `BoardColumn` 5 列 `todo/doing/review/done/blocked`，`interrupted` 被并入 `blocked` | `schemas.py:123-131` `CardStatus` 6 种 | 看板上「被打断」与「被阻塞」外观完全一致，用户不点开抽屉无法区分；停止 run 后所有卡落在 blocked 列，看起来像 5 张阻塞卡 | 列由 `CARD_STATUSES` 派生（6 列或 blocked 列头显示 `interrupted` 子计数徽标），映射只留一处 | P1 |
| 1.3 | `apps/desktop/src/stores/teamStore.ts:783-791` | 合并队列状态 5 值：`queued/merging/merged/conflict/failed`（中文文案） | `backend/koven/core/merge_queue.py:69-76` `MERGE_STATUSES` = `queued/rebasing/verifying/merged/conflict/failed`（6 值） | `rebasing`、`verifying` 落到 `default: return status`，中文界面直接显示英文 id；`merging` 是前端臆造、后端永不产生 | 映射表按 `MERGE_STATUSES` 补齐 6 值并走 i18n；`merging` 删除 | P1 |
| 1.4 | `apps/desktop/src/components/settings/settingsModel.ts:265-275` | 协议只有 3 项 `openai_compatible/anthropic/gemini`，未知协议**兜底成**「OpenAI 兼容」 | `backend/koven/providers/store.py:29-36` `PROVIDER_TYPES` 6 值：`openai/anthropic/gemini/openai_compatible/cli_agent/cli_worker` | 本机 CLI 供应商（`type=cli_agent/cli_worker`）和原生 `openai` 供应商在模型页的协议 chip 显示为「OpenAI 兼容」——**错的标签，不是空标签** | `ProviderOut.type` 全量映射；未知类型显示原始 id 而不是假协议；CLI 类型单独一个 i18n key | P1 |
| 1.5 | `apps/desktop/src/components/settings/settingsModel.ts:261`<br>`components/settings/ModelsTab.tsx:47,609-620` | 预设分组 chip 写死 5 个：`all/cn/global/local/custom`，文案走 `settings.preset.group.*` | 后端 `/providers/presets` **已经下发分组清单**（`backend/koven/api/providers.py:480-491`，`providers/presets.py:304-316`），分组白名单 `PRESET_GROUPS` 含 `gateway`（`providers/presets.py:46`） | 后端 `config/provider_presets.json` 一旦增加 `gateway` 分组（白名单已允许），前端没有对应 chip，这些预设只能在「全部」里碰运气找到；下发的 label（中文「国内/国际/本地/自定义」）被完全丢弃 | chip 列表改为消费 `catalog.groups`（`settingsApi.ts:85-88` 已解析），`all` 单独加在最前 | P2（当前 config 无 gateway，属潜伏） |
| 1.6 | `apps/desktop/src/components/settings/settingsModel.ts:28-39`<br>`components/settings/RolesTab.tsx:34,128-150,237-260` | 权限矩阵固定 5 个能力 `read/write/exec/search/web`，每格只映射 1 个工具名 | 后端能力组是 `file/terminal/browser/web/koven`（`roles/registry.py:246-270`，`TOOLSET_TOOL_NAMES:190-193`）；`frontend`、`verifier` 明确持有 `browser` | **`browser` 能力在唯一的权限页面上不可见**：用户无法关闭/打开浏览器工具；`tool_overrides` 里的 `browser_*` 键 UI 完全不认识（改了也看不见） | 能力列表由后端 toolsets 下发（或在 TS 里补 `browser` 一列 + `browser_navigate` 代表工具） | P1 |
| 1.7 | `apps/desktop/src/components/chat/toolSummary.ts:354-359` | 「会写工作区」的工具写死 4 个：`write_file/edit_file/delete_file/run_command` | 后端写工具集合是 `roles/profiles.py:82-105` 的 `WRITE_TOOL_NAMES`（20 个）+ `_WRITE_TOOL_PREFIXES:107-115` 前缀规则 | 后端新增/使用任何其它写工具（`move_file`/`rename_file`/`apply_patch`/`write_files`）时，「停止后文件已保留」提醒**不出现** —— 用户以为没改动 | 前端只保留"读/写/跑/查"分组，写判定改由后端事件里的 `activity_kind === 'writing'` 决定，或镜像 `WRITE_TOOL_NAMES` 并由 `check_schema_sync` 卡住 | P1 |
| 1.8 | `apps/desktop/src/components/settings/AccountTab.tsx:95-97,114-128` | `surfaceRequiresAck` 与分组只认 `subscription_login/official_cli/api_key` 三个值 | `backend/koven/providers/catalog.py:35` `SURFACES` 有 4 个值（含 `local`） | 任何不属于这三类的 surface 在 `groupProviderCatalog` 里被 **静默丢弃**（`local` 目前靠 catalog 不产出才没暴露，见 `catalog.py:136-155` 全填 `api_key`） | 未知 surface 落到「其他」分组并显示原始 id，禁止静默丢 | P2 |
| 1.9 | `apps/desktop/src/components/settings/ModelsTab.tsx:47` + `settingsModel.ts:261` | 分组 chip 常量存了**两份**（组件里一份、纯逻辑里一份） | 同上 | 两份分别演进时界面与过滤逻辑会不一致（现在完全相同，纯冗余） | 只留 `settingsModel.PRESET_GROUP_FILTERS` 一处 | P2 |

---

## 2. 顺序写死

| # | 位置 | 前端写死内容 | 后端事实源 | 后果 | 修法 | 优先级 |
|---|---|---|---|---|---|---|
| 2.1 | `apps/desktop/src/stores/teamStore.ts:29-35` | 列顺序 `todo→doing→review→done→blocked` | `CardStatus` 枚举顺序（`schemas.py:126-131`：contract→developing→review→done→blocked→interrupted） | 顺序与后端一致，但同一顺序在前端是**第二份**；后端调枚举顺序不会传导 | 由 `CARD_STATUSES` 顺序推导列顺序 | P2 |
| 2.2 | `apps/desktop/src/components/settings/settingsModel.ts:277-280` | `sortPresetsForUi` 把 `custom` 强制置顶，其余按后端返回顺序 | `providers/presets.py:136-155` 按文件顺序；`providers/catalog.py:167-169` 按 `(surface, rank, id)` 排序 | 「自定义置顶」是前端产品决策，本身可接受；但 `/providers/catalog` 已经给了排序，两套排序规则并存，Provider 列表与预设列表顺序不同源 | 保留置顶（显式产品决策）但注释说明，并把 backend `groups` 顺序用于 chip | P2 |
| 2.3 | `apps/desktop/src/stores/teamStore.ts:556` | `deriveMembers` 按 `ROLE_IDS` 顺序产出成员 | `roles/profiles.py:67-75` `ROLE_ORDER`（7 个，同序） | 当前一致；若后端 `ROLE_ORDER` 变更而 `RoleId` 不变，成员列表顺序不跟 | 顺序从 `RoleId` 常量派生即可，或让 snapshot.members 直接给顺序 | P2 |
| 2.4 | `apps/desktop/src/components/settings/settingsModel.ts:15-22` | 第三份 `ROLE_IDS`（`types/swarm.ts:75-83` 已有一份） | `schemas.py:134-143` | 三处同名常量，`check_schema_sync` 只保证枚举值一致，不保证复用；改一处漏两处靠人眼 | 直接 `import { ROLE_IDS } from '@/types/swarm'` | P2 |

---

## 3. 映射表重复（同一概念前后端各一份）

| # | 位置 | 前端写死内容 | 后端事实源 | 后果 | 修法 | 优先级 |
|---|---|---|---|---|---|---|
| 3.1 | `apps/desktop/src/stores/teamStore.ts:622-635` | 工具 → 中文动词表 `VERBS`（10 工具 + `llm`），中文硬编码，且不在 i18n | `schemas.py:547-561` `ACTIVITY_KIND_BY_TOOL`、`ATOMIC_TOOL_NAMES:567-578` | ① 后端加工具 → 前端落「正在调用/调用了」并**泄漏中文**到 en-US；② 该表与 `ACTIVITY_KIND_BY_TOOL` 是两套工具清单，只靠人同步 | 删除 `VERBS`，动作文案改为 `activity_kind` → i18n key（`ACTIVITY_LABEL_KEYS` 已有 8 值全套）；工具展示名走 i18n `tool.<name>`，未知回退原名 | P1 |
| 3.2 | `apps/desktop/src/stores/teamStore.ts:710-721` | 看板消息类别 → 中文动词 `MESSAGE_VERBS`（10 值），fallback「留言」 | `schemas.py:78-90` `BoardMessageKind`（10 值） | 当前 10/10 对齐；但后端新增 kind → 静默显示「留言」且中文泄漏；`check_i18n` 因基线豁免不报（见 §6） | 改 i18n `board.kind.<kind>`，未知回退原始 kind | P1 |
| 3.3 | `apps/desktop/src/stores/teamStore.ts:437-446` | `RUN_PHASE_KEYS` 8 值（含 `interrupted`） | 实际写入的 run phase：`planning/contract_locked/running/verifying/paused/completed/interrupted`（`core/orchestrator.py:486,700,761`，`core/db.py:3027`，`api/swarm_service.py:1418`）；`cancelled` 只在 `db.py:1002` 被当终态 | 值基本对齐（多一个 `interrupted` 是真实存在的）；但没有后端 `RUN_PHASES` 常量，两边都靠约定，`check_mode_policy` 也不管 | 后端补 `RUN_PHASES` 常量并纳入 `check_schema_sync` 枚举 | P2 |
| 3.4 | `apps/desktop/src/stores/teamStore.ts:427-434` | `CARD_STATUS_KEYS` 6 值（完整） | `schemas.py:123-131` | 当前 6/6 对齐，**无缺陷**；列出来是因为它是唯一把 6 状态都认识的地方，与 §1.2 的 5 列形成对照 | 保持，列生成复用同一张表 | — |
| 3.5 | `apps/desktop/src/components/settings/settingsModel.ts:42-56` | `LOCKED_CAPABILITIES` + `DEFAULT_OFF` 两份完全相同的手写表（含 `verifier: ['write']`、`docs: ['exec']`） | 后端红线只有 `WRITE_FORBIDDEN_ROLES = architect/researcher/security`（`roles/profiles.py:79`，`registry.py:155`）+ 每个角色 `tool_overrides` 默认值（`profiles.py:238-324`） | ① 前端**自己加了一条后端没有的规矩**：锁死 verifier 的 write，而后端 verifier 是可以写文件的（`desired_toolsets` 含 file/terminal）；② 后端把某角色加入红线时，前端仍可勾选 → 保存 403，用户只看到报错；③ 同一文件里两套默认值（`RolesTab.tsx:130` 用 `?? !locked`，`matrixFromRoles` 用 `DEFAULT_OFF`）已经不一致 | 红线由 `GET /roles` 附带（后端加 `locked_capabilities` 字段）或前端镜像 `WRITE_FORBIDDEN_ROLES` + `check_schema_sync`；删掉 `DEFAULT_OFF`，默认值只来自后端档案 | P1 |
| 3.6 | `apps/desktop/src/theme/tokens.css:51-71`<br>`components/sprites/RoleAvatar.tsx:71-80` | 角色色 `--role-*` 7 个十六进制值硬编码；组件把 role → CSS 变量 | 后端 `roles/profiles.py:249-324` 每个角色有 `accent`，且 **`PUT /roles/{role}` 允许改 accent**（`api/roles.py:44-70` 的 `RoleProfilePatch.accent`）；`docs/design/07*.md:94` 明确「颜色来自角色的 accent」 | ① 用户/接口改了 accent，界面颜色不变（`RoleProfileRecord.accent` 被解析但**从未使用**：`settingsApi.ts:116,277` → 无消费点）；② 三份色表（docs / backend / tokens.css）目前值相同，但 `check_role_palette.py` 只对 backend↔docs，**不校验 tokens.css**，CSS 漂移无人拦 | 角色色改为读 `GET /roles` 的 `accent`（CSS 变量在启动时注入），tokens.css 只留 fallback；`check_role_palette` 增加 tokens.css 校验 | P1 |
| 3.7 | `apps/desktop/src/components/chat/toolSummary.ts:74-81` | 搜索源品牌名 6 个：`Tavily/Brave/Exa/Firecrawl/Builtin/Browser` | `backend/koven/integrations/search_registry.py:84-113` 4 家（`Brave Search` 全名）；`/search/sources` 还会返回 `builtin`/`browser`（`api/search.py:196-205`） | 品牌名与后端 `name` 不一致（`Brave` vs `Brave Search`），新增源直接显示英文 id；工具事件只带 `used_source` id，前端不做映射就没标签，所以属"两份表"而非"编数据" | 后端在 `meta` 里带上 `used_source_name`，前端优先用它，映射表只做兜底 | P2 |
| 3.8 | `apps/desktop/src/components/settings/ModelsTab.tsx:743-761` | 自定义供应商的协议 `<option>` 三个值手写在 JSX 里 | `PRESET_PROTOCOLS`（`providers/presets.py:48`） | 与 `settingsModel.PRESET_PROTOCOL_OPTIONS` 重复，加协议要改两处；`check_ui_copy` 只扫中文，不扫选项值 | `PRESET_PROTOCOL_OPTIONS.map()` 渲染 | P2 |

---

## 4. 后端有数据，前端自己造

| # | 位置 | 前端做法 | 后端事实源 | 后果 | 修法 | 优先级 |
|---|---|---|---|---|---|---|
| 4.1 | `apps/desktop/src/components/team/TeamPanel.tsx:77-91,178-191` | 自己发明 `RunStatus = live/planning/paused/blocked/done/idle`，从**卡片列**推导；`run.phase` 只在含 `paused` 时才被看 | `Run.phase`（`schemas.py:236`）真实值 `planning/contract_locked/running/verifying/paused/completed/interrupted`；`completion` 由后端判定 | 用户停止 run 后卡片变 `interrupted` → 列 `blocked` → 面板顶部徽标永久显示「已阻塞」而不是「已中断」；`verifying` 显示「进行中」；`cancelled` 完全没处理 | `runStatusOf` 以 `run.phase` 为准（映射到现有 6 个 key），卡片只用于 run===null 时的降级 | P1 |
| 4.2 | `apps/desktop/src/components/chat/RunSummary.tsx:22-27,93-96` | `TERMINAL_PHASES = completed/interrupted/blocked/failed` | 真实 run 终态：`completed`、`interrupted`、`paused`（`orchestrator.py:761`）；`blocked`/`failed` 是**卡片/证据**状态，从不是 run phase | `blocked`/`failed` 是死分支；`paused` 不在表里 → 暂停的 run 不出结果卡；将来后端写 `cancelled`（`db.py:1002` 已当终态）时结果卡**整块消失**，且「文件已保留」提示只在 `interrupted` 出现（`:319`） | 改为 `['completed','interrupted','paused','cancelled']` 并抽后端 `RUN_PHASES`；`showRetained` 覆盖所有非 completed 终态 | P1 |
| 4.3 | `apps/desktop/src/components/team/TeamBoard.tsx:29-37`<br>`stores/teamStore.ts:520-542` | 角色计数手工初始化 7 个 key；成员活动状态从卡片列反推（blocked→blocked、doing→writing、todo→thinking） | 后端 `members[]` 只给 `role/presence/last_active_at`（`api/sessions.py:229-241`），活动语义由 `payload.activity_kind` 显式携带（`schemas.py:65-75`） | 没有真实信号时前端**猜**活动：`contract` 卡被猜成 `thinking`，`review` 卡被猜成 `reading`——与 `ACTIVITY_KIND_BY_TOOL` 的合同（"前端不得推断"）相反；新角色加入时 `countsByRole` 在 TS 层会报错（好），但 `activityFromCards` 会静默给出错误活动 | 卡片推导只作为 `presence==='offline'` 时的占位，且文案显示「无实时动作」；不要用列语义冒充 activity_kind | P2 |
| 4.4 | `apps/desktop/src/stores/teamStore.ts:544-580`（`:576`） | `presence: state?.presence ?? 'online'`；快照缺 `members` 时把 7 个角色全当在线 | 后端**总是**下发 7 行，`presence = 'online' if role=='architect' or has_run or agent_mode=='collab' else 'offline'`（`core/session_manager.py:672-687`） | 目前只影响"旧后端/字段缺失"这一路径（已由代码注释显式承认），现网后端不会缺字段；但降级方向选错：应降级为 `offline`（未启用）而不是 `online`（待命），否则纯聊天会话里 6 个角色会显示"待命"假象 | 默认值改 `offline`，与后端缺省一致 | P2 |
| 4.5 | `apps/desktop/src/stores/teamStore.ts:476-491,503` | `evidenceCount` 用 `(card as any).evidence_count ?? 0`，再回退到 `handle_json.evidence_ids / evidence / evidence_records` 的数组长度 | 后端在 snapshot 里**已经算好** `card["evidence_count"]`（`core/session_manager.py:581-584`，聚合自 `core/db.py:2242-2256`）；`handle_json` 只保证有 `changed_files`（`orchestrator.py:580-594`） | ① `Card` TS 接口（`types/swarm.ts:244-276`）没有 `evidence_count` 字段——靠 `as any` 绕过，字段一旦改名前端静默显示 0，`check_schema_sync` 也不会红（它只比 `schemas.py`，而该字段是 `session_manager` 注入的）；② 那三个 `handle_json` 键后端从不写入，是纯臆造兜底 | 把 `evidence_count` 提升进 `schemas.Card` + TS `Card`，删掉 `handle_json` 猜测 | P1 |
| 4.6 | `apps/desktop/src/components/settings/RolesTab.tsx:292-320`<br>`settingsApi.ts:121-126,290-298` | 团队预设只解析 `id/name/description/builtin`，把后端下发的角色配比整块丢弃 | `/team-presets` 返回 `roles: {role: {provider_id, model, reasoning_effort, max_concurrent}}`（`roles/team_presets.py:52-76`） | 用户看到「旗舰高精度审校队」却看不到它会换成哪些模型就一键套用；`roles` 字段被丢掉，属"后端有数据前端不用" | 预设卡片展开显示 7 行 role→model（数据已在响应里，零后端改动） | P2 |
| 4.7 | `apps/desktop/src/components/chat/contextHealth.ts:21-42` | `stale = anchors.stale + (anchors.unknown ?? 0)`；`CONTEXT_STATE_LABELS` 硬编码中文，且无消费点 | `snapshot.anchors` 由 `core/session_manager.py:792-807` 汇总 `fresh/stale/missing/unknown`；`unknown` 的语义是「没有基线 sha256、无法比较，不能谎报 fresh」（`core/session_fork.py:478-486`） | 未知锚点被算成「有文件需要重读」，`stale` 计数与后端不符、健康度百分比失真；导出的中文常量无人使用（死代码），一旦被引用就泄漏中文到 en-US | `unknown` 单独计数并显示「无法比较」；标签改 i18n 或删除死代码 | P2 |
| 4.8 | `apps/desktop/src/types/swarm.ts:476-483` | `TeamPreset.role_profiles?: Record<string, RoleProfile>` | `schemas.py:498-506` 的 `TeamPreset` 确实是 `role_profiles`，但**它没有任何调用方**；真实 API 用的是 `roles/team_presets.py:52-76` 的 `roles` | TS 镜像对一个死模型，谁按这个类型写代码都会读到 `undefined`；`check_schema_sync` 因此**给了假绿**（见 §6） | 二选一：删掉 `schemas.TeamPreset`（并入 `roles/team_presets.py` 的模型），或让 API 返回 `role_profiles`；TS 跟着唯一那份走 | P2 |

---

## 5. 前端有、后端没有（纯前端概念 / 死值）

| # | 位置 | 前端内容 | 后端实际情况 | 后果 | 修法 | 优先级 |
|---|---|---|---|---|---|---|
| 5.1 | `apps/desktop/src/components/team/TeamPanel.tsx:77` | `RunStatus` 里的 `live`、`blocked`、`done`、`idle` | run 没有这些 phase | 见 4.1：状态徽标语义与后端无关 | —（并入 4.1） |
| 5.2 | `apps/desktop/src/stores/teamStore.ts:768` | 合并状态 `merging` | `MERGE_STATUSES` 里没有 | 死分支，掩盖真正缺的 `rebasing/verifying` | —（并入 1.3） |
| 5.3 | `apps/desktop/src/components/chat/RunSummary.tsx:22` | 终态 `blocked`、`failed` | 不是 run phase | 死分支 | —（并入 4.2） |
| 5.4 | `apps/desktop/src/components/settings/settingsModel.ts:28-39` | 能力名 `read/write/exec/search/web` 与「一能力=一工具名」 | 后端是 5 个能力组 + `tool_overrides` 任意工具名（20 个写工具 + browser_* 等） | 一个格子的开关只覆盖一个工具名，其余同类工具不受控（例如关掉 `web_extract` 但 `web_search` 仍可） | —（并入 1.6） |
| 5.5 | `apps/desktop/src/components/settings/settingsModel.ts:48-56` | `DEFAULT_OFF` 里 `verifier: ['write']`、`docs: ['exec']` | 后端默认档案的 `tool_overrides` 并非如此逐项列出（`profiles.py:238-324`），红线也不含 verifier | 前端在被后端拒绝/未下发时给出与后端不一致的默认值 | —（并入 3.5） |
| 5.6 | `apps/desktop/src/stores/teamStore.ts:484-489` | `handle_json.evidence_ids/evidence/evidence_records` 兜底 | 后端 handle 只有 `changed_files` | 永假分支，可能在未来误命中（若 handle 里出现同名键就重复计数） | —（并入 4.5） |
| 5.7 | `apps/desktop/src/api/wsClient.ts:115-141` | `EVENT_TYPE_SET` 手抄 25 个事件类型 | `schemas.py:93-120` `WsEventType` 25 值（当前完全一致） | 后端加事件 → TS 镜像会被 `check_schema_sync` 逼着更新，但这个 Set **不会**跟着变，`isKnownEventType()` 立刻判定新事件「未知」。目前该函数**无调用方**，所以是潜伏 bug 而非现网故障 | `const EVENT_TYPE_SET = new Set(WS_EVENT_TYPES)` | P2 |
| 5.8 | `apps/desktop/src/components/chat/contextHealth.ts:36-40` | `CONTEXT_STATE_LABELS` 中文文案常量 | 无（UI 文案应在 i18n） | 死代码；被引用即中文泄漏到 en-US | 删除或改 i18n | P2 |
| 5.9 | `apps/desktop/src/i18n/locales/*.ts` + `roles/registry.py:33-140` | 角色显示名在前端 i18n（`roles.architect: 架构师/Architect`） | 后端角色元信息 `title/badge/description` 只经 `list_roles_payload()` 暴露，**该函数没有任何路由调用**（`grep list_roles_payload` 只命中定义与 `__all__`） | 不算缺陷：`RoleId` 是契约、显示名是 UI copy。但后端那套 title/badge 是纯死代码，两边一旦都想当"名字的事实源"就会打架 | 保留前端 i18n；后端删除或接上 `list_roles_payload` | P2（清理项） |

---

## 6. 门禁现状（真实输出，解释为什么上面这些还能活着）

```
$ python scripts/check_schema_sync.py
PASS · schema sync OK · 模型 19 / 枚举 7 / 字段 259

$ python scripts/check_i18n.py --strict
i18n 扫描：存量 65 处（已登记基线），新增 0 处
PASS · i18n 一致（zh 1285 keys / en 1285 keys，无新增硬编码中文）
```

- `check_schema_sync` 只比 `backend/koven/schemas.py` ↔ `types/swarm.ts`：
  - 看不到 `session_manager.py:582` 注入的 `evidence_count`（§4.5）；
  - 看不到 API 实际使用的 `roles/team_presets.TeamPreset`（§4.8），于是镜像了错误的 `role_profiles` 也 PASS。
- `check_i18n` 的 65 处存量基线把 `stores/teamStore.ts` 的 **40+ 处中文**（§3.1/3.2 的 `VERBS`/`MESSAGE_VERBS`、合并状态、stale 提示、steer 提示）全部豁免了：
  `scripts/i18n_cn_baseline.json` 里能查到 `teamStore`。也就是说中文泄漏是**已登记债务**，不是新引入。
- `check_role_palette.py` 只对 `roles/profiles.py` ↔ `docs/design/sprite_tokens.md`，**不校验** `theme/tokens.css`（§3.6）。

---

## 7. 已核对、确认对齐（无需改）

| 概念 | 前端 | 后端 | 结果 |
|---|---|---|---|
| `ActivityKind` | `types/swarm.ts:10-19` 8 值 | `schemas.py:65-75` 8 值 | 8/8 |
| `BoardMessageKind` | `:22-33` 10 值 | `schemas.py:78-90` 10 值 | 10/10 |
| `WsEventType` | `:36-62` 25 值 | `schemas.py:93-120` 25 值 | 25/25 |
| `CardStatus` | `:65-72` 6 值 | `schemas.py:123-131` 6 值 | 6/6（问题在列映射，不在枚举） |
| `RoleId` | `:75-83` 7 值 | `schemas.py:134-143` 7 值 | 7/7 |
| `RunMode` / `WorkspaceMode` | `:86-95` 4/4 | `schemas.py:146-165` | 一致 |
| `agent_mode` | `chat/collab`（`types/swarm.ts:184`） | `api/sessions.py:132` `Literal["chat","collab"]` | 一致 |
| `ACTIVITY_KIND_BY_TOOL` | `:98-111` 11 条 | `schemas.py:547-561` 11 条 | 一致 |
| 角色色值 | `tokens.css:51-71` | `profiles.py:249-324` + `sprite_tokens.md` | 当前 7/7 相同（但无门禁保证，见 §3.6） |

---

## 8. 关联发现（后端侧，供 owner 参考，不在本次前端改动范围）

1. `backend/koven/api/providers.py` **重复注册同一路由**：`GET /providers/presets` 出现在 `:480` 和 `:625`，两份实现（第二份 groups 兼容处理更松）。FastAPI 只会命中先注册的那份，后一份是死代码，却同样在维护。
2. `backend/koven/api/swarm_service.py:1405-1410` 停止 run 时按 `{"queued","contract","develop","review","running","verifying"}` 匹配卡片状态，而 `CardStatus` 是 `contract/developing/review/done/blocked/interrupted` —— `developing` 的卡不会被改成 `interrupted`，用户停止后仍有卡停在"开发中"。
3. `backend/koven/schemas.py:298` 的 `evidence_status` 注释（`verified`）与代码实际写入值（`ok`）不一致，是 §1.1 三方词表漂移的源头。

---

## 9. 总结

**真正需要改的 P0：1 条** —— `evidence_status` 词表（前端 `fresh/stale/missing` × 后端 `none/ok/stale/missing` × `schemas.py` 注释 `verified`）。后果是**验收通过的卡片在 UI 上显示「未知」**，属于静默错误，且现有门禁全都发现不了。

P1 十二条（12 行，按修复收益归为 9 组）：
1. **看板**：5 列吞掉 `interrupted`，无法区分「被打断」与「被阻塞」（§1.2）；
2. **run 状态**：面板徽标从卡片反推、忽略 `run.phase`，停止/暂停后显示「已阻塞」（§4.1）；
3. **合并队列**：状态表缺 `rebasing/verifying`、多 `merging`，中文界面落到英文 id（§1.3）；
4. **权限页**：缺 `browser` 能力（§1.6），且前端自加 verifier 写锁、红线表与后端不同源（§3.5）；
5. **动作文案**：`VERBS`/`MESSAGE_VERBS` 中文硬编码 + 与后端枚举两张表（§3.1/§3.2）；
6. **协议标签**：3/6，CLI 与原生 openai 被标成「OpenAI 兼容」（§1.4）；
7. **写工具判定**：4 个 vs 后端 20 个 + 前缀规则，「文件已保留」提示会漏（§1.7）；
8. **结果卡终态**：`TERMINAL_PHASES` 含不存在的 `blocked/failed`、漏 `paused/cancelled`（§4.2）；
9. **证据计数与角色色**：`evidence_count` 未进 schema、靠 `as any` + 臆造兜底（§4.5）；角色 `accent` 被 `tokens.css` 硬编码顶掉且无门禁（§3.6）。

P2 十八条主要是：预设分组不消费后端 `groups`（§1.5）、`surface` 未知值被静默丢弃（§1.8）、分组常量两份（§1.9）、列/角色/预设顺序各写一遍（§2.1-2.4）、`RUN_PHASE_KEYS` 无后端常量（§3.3）、搜索源品牌名两份（§3.7）、协议 `<option>` 手写（§3.8）、成员活动从卡片反推（§4.3）、presence 降级方向（§4.4）、预设 `roles` 被丢弃（§4.6）、`unknown` 锚点当 stale（§4.7）、`TeamPreset` 镜像死模型（§4.8）、`EVENT_TYPE_SET` 手抄（§5.7）、`CONTEXT_STATE_LABELS` 死代码（§5.8）、`list_roles_payload` 死代码（§5.9）。

**建议的一次性止血**（不扩大改动面）：
- 把 §1.1 的 `READ_STATUS_KEY` 改成 `ok/none/missing/stale`（1 处，P0）；
- 把 §1.3/§4.2 的两张状态表按后端常量补齐（2 处）；
- 给 `check_schema_sync` 增加两条断言：`cards.evidence_status` 取值集、`run.phase` 取值集，让同类漂移以后必红。
