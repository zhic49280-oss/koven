# 设置中心（apps/desktop/src/components/settings）只读 UI 审计

- 审计基线：`fec7591`（worktree `subagent-sa-0-b9969f9d`，与 main 同源）
- 范围：`SettingsDialog.tsx` / `SettingsNav.tsx` / `navModel.ts` / `SettingsBits.tsx` / `ConfigPage.tsx` /
  `SettingsConfigRow.tsx` / 15 个 Tab / `settings.css`(2993 行) / `extensions.css`(305 行)，
  以及为验证说法而回读的 `ProviderLogo.tsx`、`providerIcons.ts`、`settingsApi.ts`、
  `i18n/locales/zh-CN.ts`、`theme/scale.css`、`theme/tokens.css`、`backend/koven/config/secrets_catalog.json`、
  `scripts/check_ui_density.py`
- 方法：只读 grep/读文件 + 跑只读门禁脚本；**没有**启动 Electron、没有截图、没有跑 build/installer
- 下文所有"实测值"分两类，已逐条标注：
  - **声明值**：CSS 里写死的值（读文件得到，确定）
  - **推算值**：由声明值 + 1440 窗口宽度算出的布局尺寸（算术推导，非浏览器测量）

## 0. 结论摘要

设置弹窗由 1 套外壳（`.ds-settings*`）+ **4 套互不相同的页面骨架**组成；15 个 Tab 里 8 个用骨架 A、
5 个用骨架 B、1 个用 A/C 混合、1 个用 D。同一"一行一个设置"的诉求出现 **4 种行高**（30 / 约 36 / 40 / 56px）、
**3 种表格列宽模板**（5 列 / 4 列 / 3 列），而设置页 CSS 目前**过不了自己的密度门禁**（`check_ui_density.py` FAIL）。

---

## 1. 结构分裂：4 套骨架，15 页分布

### 1.1 骨架定义（按容器 CSS 家族判定）

| 族 | 容器标记 | 卡片/表头实现 | 行高 | 判定依据 |
|---|---|---|---|---|
| A `ds-cfg-sec` 分区卡片 | `.ds-cfg-page` + 若干 `<section class="ds-cfg-sec">` | `SectionHead`（eyebrow+title+count+hint） | 表格 30px / `ds-cfg-row` ≈36px | `settings.css:412-452`、`SettingsBits.tsx:44-56` |
| B `ds-cfg-configrow` 单卡自动保存页 | `.ds-cfg-page.ds-cfg-config`（或 `.ds-cfg-chat`）+ 1 张 `__card` | 页头只有 `h2` + 「保存后立即生效」 | **56px** | `ConfigPage.tsx:363-368,384`、`settings.css:2643-2707`、`SettingsConfigRow.tsx:2-7` |
| C `ds-extx-*` 扁平分组列表 | `.ds-extx-groups > .ds-extx-group > .ds-extx-list` | 组标题 10px eyebrow + 行 | **56px** | `extensions.css:11-69` |
| D `ds-role-card` 卡片网格 + 原生 `<table>` | `.ds-cfg-roles-grid` / `.ds-cfg-matrix` | 角色卡（左 2px 色条）+ 权限矩阵 | 卡 padding 4/6 | `RolesTab.tsx:515-539,233`、`settings.css:1016-1027,1164-1180` |

### 1.2 逐页清单（容器类名 + 文件:行号）

| # | Tab (nav) | 组件 | 顶层容器类（文件:行） | 骨架 | 卡片数 | eyebrow |
|---|---|---|---|---|---|---|
| 1 | general | `GeneralTab` | `ds-cfg-page ds-cfg-page--general ds-cfg-scroll`（`GeneralTab.tsx:260`） | A | 4 块（`GeneralTab.tsx:261,142,223,290`） | 有（`:262,143,224`） |
| 2 | about | `AboutTab` | `ds-cfg-page ds-cfg-page--about`（`GeneralTab.tsx:300`） | A | 1（`:301`） | 有（`:302`） |
| 3 | models | `ModelTab` | `ds-cfg-page ds-cfg-page--general ds-cfg-scroll`（`ModelTab.tsx:218`） | A | 2（`:219,335`） | 有（`:220,336`） |
| 4 | providers | `ModelsTab` | `ds-cfg-page ds-cfg-page--models`（`ModelsTab.tsx:1216`） | A + 内嵌 3 列表格 | 1–3（预设/供应商/导入：`:1227,1242,1266`） | 顶栏无（`:1217`），导入面板有（`:898`） |
| 5 | tools | `ToolsTab` | `ds-cfg-page ds-cfg-page--tools`（`ToolsTab.tsx:551`） | A | 5 组（`ToolGroupSection` `:429`，`TOOL_GROUPS` 5 项 `:30-40`） | **无**（`:430-436` 手写 `header.ds-cfg-head`） |
| 6 | account | `AccountTab` | `ds-cfg-page ds-cfg-page--account`（`AccountTab.tsx:752`） | A | 3 组（`:767,804,842`） | **无**（`:768-774` 等手写 header） |
| 7 | search | `SearchTab` | `ds-cfg-page ds-cfg-page--general ds-cfg-scroll`（`SearchTab.tsx:193`） | A | **1 张卡装全页**（`:194`） | 有（`:195`） |
| 8 | memory | `MemoryTab` | `ds-cfg-page ds-cfg-page--general ds-cfg-scroll`（`MemoryTab.tsx:78`） | A | **1 张卡装全页**（`:79`） | 有（`:80`） |
| 9 | chat | `AgentChatTab` | `ds-cfg-page ds-cfg-chat ds-cfg-scroll` + `ds-cfg-chat__page`（`AgentChatTab.tsx:229-230`） | B | **1 张卡**（`:251`） | **无**（`:231-233`） |
| 10 | permissions | `AgentPermissionsTab` → `ConfigPageView` | `ds-cfg-page ds-cfg-config ds-cfg-scroll`（`ConfigPage.tsx:363`，调用 `AgentPermissionsTab.tsx:68`） | B | **1 张卡**（`:384`） | **无**（`:365-368`） |
| 11 | delegate | `AgentDelegateTab` | 同上（`AgentDelegateTab.tsx:78`） | B | 1 | **无** |
| 12 | runtime | `AgentRuntimeTab` | 同上（`AgentRuntimeTab.tsx:85`） | B | 1 | **无** |
| 13 | gateway | `GatewayTab` | 同上（`GatewayTab.tsx:60`） | B | 1 | **无** |
| 14 | extensions | `ExtensionsTab` | `ds-cfg-page ds-cfg-page--extensions`（`ExtensionsTab.tsx:1253`） | **A 外壳 + C 内层**（`:1254` 是 `ds-cfg-sec`，里面 `:1264` 四个二级 chips，`:965-1002` 起是 `ds-extx-*`） | 1 外壳卡 + 4 个 extx 组（`:161` `SECTION_IDS`） | 有（`:1255`） |
| 15 | roles | `RolesTab` | `ds-cfg-page ds-cfg-page--roles`（`RolesTab.tsx:515`） | **D** | 1 预设卡（`:516`）+ 角色网格（`:539`）+ 权限矩阵表（`:233`） | 有（`:517,209`） |

### 1.3 分裂的具体表现（不是"风格差异"，是四件事同时不同）

1. **页头不同**：A 族页头是 `SectionHead`（10px eyebrow 在 14px 标题上方，`SettingsBits.tsx:48-49`）；
   B 族页头是 14px 标题 + 右侧 11px "保存后立即生效"（`settings.css:2651-2676`），没有 eyebrow；
   D 族直接把 `SectionHead` 塞进一个**没有阴影的** `.ds-cfg-presets` 卡（`settings.css:937-946`，对比 `:441-452`）。
2. **滚动容器不同**：A 族多数是页面自身 `ds-cfg-scroll`（`GeneralTab.tsx:260`）；ModelsTab 用页面 `overflow-y:auto`
   （`settings.css:420-426`）；ExtensionsTab 用内层 `#ext-panel` 滚动（`ExtensionsTab.tsx:1298`）；RolesTab 用网格滚动（`RolesTab.tsx:539`）。
3. **同一概念两种类名修饰符**：`ModelTab`/`SearchTab`/`MemoryTab` 复用了 `ds-cfg-page--general`
   （`ModelTab.tsx:218`、`SearchTab.tsx:193`、`MemoryTab.tsx:78`），而 Tools/Account/Models 各有自己的修饰符
   （`settings.css:420,2301`）。`--general` 实际含义是"纵向单列卡片页"，名字与用途已脱钩。
4. **Tools/Account 的组头是手写的**，只拼了 `h2 + count + hint`（`ToolsTab.tsx:430-436`、`AccountTab.tsx:768-774`），
   绕开了 `SectionHead`。后果：这两页是"重点页"，却是全站唯一**没有分区 eyebrow** 的卡片页 ——
   UI_SPEC §5.3 的"三个必须有"里，eyebrow 在这两页缺失。

---

## 2. 表格 vs 卡片：三个 `role="table"` 网格，列宽/行高各不相同

设置目录里没有用 `<table>` 做的数据表：3 处数据表都是 `role="table"` 的 div 网格，另有 RolesTab 一处真 `<table>`（权限矩阵）：


| 网格 | 定义 | 列模板（声明值） | 表头高 | 行高 | 分组边界 |
|---|---|---|---|---|---|
| 基础 6 列（默认） | `settings.css:1596-1604` | `minmax(150px,1.1fr) minmax(0,1.7fr) 44px minmax(104px,.9fr) minmax(90px,.7fr) 300px` | 自动 | `min-height: var(--row-h)` = **30px**（`:1617`） | 卡（`ds-cfg-sec`） |
| 工具 5 列 | `settings.css:1632-1638`（ToolsTab 用） | `minmax(196px,1.15fr) minmax(0,1.55fr) minmax(148px,1.1fr) minmax(92px,.62fr) 180px` | 自动 | **30px**（继承 `:1617`） | 卡（`ToolsTab.tsx:429`） |
| 供应商 3 列 | `settings.css:1726-1732`（ModelsTab 用） | `minmax(260px,1.35fr) minmax(238px,1fr) minmax(300px,1.45fr)` | **32px**（`:1735`） | **56px**（`:1747`） | 卡（`ModelsTab.tsx:1242`） |
| 账号 4 列 | `settings.css:2322-2325`（AccountTab 用） | `minmax(196px,1.15fr) minmax(0,1.7fr) minmax(92px,.62fr) 180px` | 自动 | **30px** | 卡（`AccountTab.tsx:767,804,842`） |
| 权限矩阵 | `settings.css:1164-1189`（RolesTab `:233`） | 真 `<table>`，`table-layout:fixed`，首列 170px | 10px eyebrow | padding 2px 4px | 卡 |

- **30px 行高放不放得下**：工具行里同时有 18px 图标、`ds-cfg-chip`（10px 字，`settings.css:625-635`）和
  一个 `password` 输入（`padding:2px 6px` + 11px 字，`settings.css:1927-1937`，推算约 22px 高），
  30px 行里几乎没有余量 —— `ToolsTab.tsx:353-369` 的 Key 列是"贴着上下分隔线"的。
- **供应商表是唯一 56px 行**，同一弹窗内和工具表相差 **+87%**（`settings.css:1747` vs `:1617`）。
  两页在 nav 里还是相邻的（`navModel.ts:31`：`['models','providers','account']`）。
- **中间留白仍在**：工具/账号页没有 `max-width`（`settings.css:2301-2308` 只有 `gap` + `overflow`），
  1440 窗口下按声明值推算：1440-272(左栏 `tokens.css:96`)-24(页面左右 12+12)-24(卡片 12+12)-12(行 6+6)-24(gap 4×6)-180(操作列)
  ≈ 904px 分给 4.42fr → `1fr≈204px` → 能力列 ≈ **317px**，而两个 chip 约 120px（`ds-cfg-chip` 10px 字），
  **每行仍空出约 190px**。UX-02 里"中间大片空白"的结构性原因没消除，只是从"无列宽"变成"列宽过大"。
- **分组边界**：Tools/Account 已经是"每组一张卡 + 组头 + 计数"（`ToolsTab.tsx:429-448`、`AccountTab.tsx:767-800`），
  UX-02 所说的"一张白底长表"**已经不是现状**。

---

## 3. 内部枚举外露：4 个映射函数已建，3 处仍在漏

### 3.1 已有的本地化映射（做对了）

| 枚举 | 映射函数 | 使用点 |
|---|---|---|
| `test_kind`（`http_bearer`/`http_header`/`github_user`/`unsupported`） | `toolKindLabelKey`（`ToolsTab.tsx:69-82`） | `ToolsTab.tsx:291,334`；原始值只进 `data-tool-kind`（`:311`） |
| 能力（`search`/`extract`/`image`/`subscription`） | `toolCapabilityLabelKey`（`ToolsTab.tsx:85-98`，未知返回 `null` 不渲染） | `ToolsTab.tsx:342-348` |
| OAuth flow（`device_code`/`loopback_pkce`/`unsupported`） | `accountFlowLabelKey`（`AccountTab.tsx:45-58`） | `AccountTab.tsx:267` |
| 官方 CLI 状态 | `cliStatusLabelKey`（`AccountTab.tsx:60-66`） | `AccountTab.tsx:407` |

文案键均存在：`zh-CN.ts:756-760`、`:778-780`、`:796-800`。

### 3.2 仍在漏的 3 处（真实外露，非 data-* 属性）

1. **搜索源探测失败**：`probeLabel` 直接拼后端 `error_code`，`settings.search.probeFail = '失败 · {code}'`
   （`SearchTab.tsx:60-68`，文案 `zh-CN.ts:727`）。用户会看到 `失败 · AUTH_FAILED` / `失败 · HTTP_401`。
   同一行还把后端 `probe.message` 原样拼接（`SearchTab.tsx:122-124`）。
2. **供应商"最近一次测试"**：`lastTestText` 用 `last.code || 'FAILED'`，文案 `'失败 · {code}'`
   （`ModelsTab.tsx:164-174`，`zh-CN.ts:1053`）；`lastTestFromResult` 还自己拼 `HTTP_${status}`（`ModelsTab.tsx:182-184`）。
3. **扩展页运行时依赖**：`entry.requires` 以 mono chip 原样显示（`ExtensionsTab.tsx:116`、`:485`），
   值是 `node` / `python`，没有翻译层；`entry.command + entry.args` 也原样铺在行里（`:127-129`）。

> 附带：`settings.account.unsupported.note`（`AccountTab.tsx:893-895`）是 Pill 说明，不是枚举，但同样是"解释型"文案。

---

## 4. 图标：Tools 真的有图标，但三页三套解法

| 页面 | 图标实现 | 证据 |
|---|---|---|
| Tools | `import.meta.glob('../../assets/tools/*.{png,ico}')` → 真图；缺图回落 `ProviderLogo` → 再回落缩写 | `ToolsTab.tsx:104-119,300,317-330` |
| Models(providers) | `ProviderLogo id={provider.id} size={20}` | `ModelsTab.tsx:264` |
| Account | `ProviderLogo`（OAuth/CLI/API Key 三类行都有） | `AccountTab.tsx:263,403,504` |
| Roles | `RoleAvatar`（sprite 图，非文字） | `RolesTab.tsx:81` |
| **Search** | **无图标**：只有一个 `ds-cfg-dot` 状态点 + 名称 | `SearchTab.tsx:97-99` |
| **Extensions** | **字母块**：`initial = Array.from(name)[0]`，渲染首字 | `ExtensionsTab.tsx:271-274`，样式 `extensions.css:79-95` |
| General / About / Memory | 纯文字（合理，无品牌概念） | `GeneralTab.tsx:163-167`、`MemoryTab.tsx:106-116` |

- **覆盖度**：`secrets_catalog.json` 非 model 条目 16 个；`assets/tools` 实有 **10** 张
  （brave/elevenlabs/exa/fal/firecrawl/github/hindsight/replicate/stability/tavily）；
  其余 6 个走 `TOOL_LOGO_ID` 别名（`ToolsTab.tsx:126-136`，5 条）+ `siliconflow` 回落 `assets/providers/siliconflow.png`。
  **结论：Tools 页 16/16 都能出真图，没有纯文字行** —— UX-02「一个图标都没有」已被修掉。
- **`ProviderLogo` 兜底会把字号打到 9px**：`fontSize: Math.max(9, Math.round(size * 0.42))`（`ProviderLogo.tsx:44`），
  size=18 时是 8→9px，低于 UI_SPEC §1 的 `--fs-eyebrow`(10px) 最小档。属"令牌外的字号"。
- **同页三套图标语言**（真图 18px / 色块 20px / 字母块 20px）在同一弹窗里并排出现，是最直观的"不是一个层面"。

---

## 5. 重复组件 / 死代码

### 5.1 `ModelTab` 与 `ModelsTab`：两个都在用，但名字是反的

- 路由：`models` → `ModelTab`（`SettingsDialog.tsx:86-87`），`providers` → `ModelsTab`（`:88-89`）。**两个都是活代码**。
- 语义：`ModelTab` 只写 `model.provider / model.model / model.reasoning_effort` 三个键（`ModelTab.tsx:28-30`）；
  `ModelsTab` 管供应商列表、预设、密钥、每个供应商的模型清单（`ModelsTab.tsx:1242-1270`，`saveProviderModels` 见 `ModelsTab.tsx:16,1149`）。
- 命名漂移：nav 文案 `settings.tab.models='模型'` / `settings.tab.providers='提供方'`（`zh-CN.ts:45-46`），
  但"模型页"的组件叫 `ModelTab`（单数、只管默认模型），"提供方页"的组件叫 `ModelsTab`（复数、名字像模型页）。
  标题也重复：`settings.model.title='团队默认模型'`（`zh-CN.ts:694`）在 `ModelTab.tsx:220`，
  `settings.providers.heading` 在 `ModelsTab.tsx:1219`。**这是最容易让下一个改动接错的点。**
- 选择模型的入口有两处（`ModelTab` 的 `SharedModelPicker` `:257-268`；`RolesTab` 每张卡也有一个 `SharedModelPicker` `:95-112`），
  组件本身复用（`ModelPicker.tsx`），没有第二份实现 —— 这点是好的。

### 5.2 真死代码（0 生产引用）

| 对象 | 证据 | 影响 |
|---|---|---|
| `ExtensionCard` + `.ds-ext-card*`（约 60 行 JSX + 60 行 CSS） | 组件注释自称"旧版目录卡片：仅为历史测试保留"（`ExtensionsTab.tsx:97`），全仓唯一使用方是 `settingsModel.test.tsx:13,285`；`ds-ext-card` 只在 `ExtensionsTab.tsx:109-141` 出现 | 一个死组件拖着 8 条 CSS（`settings.css`/`extensions.css`）+ 一条测试，视觉上随时可能被误用 |
| `LEGACY_PICKS` / `curateExtensions`（"为仍按 4 条断言的历史测试保留"，`ExtensionsTab.tsx:48,68`） | 仅测试引用 | 同上 |
| 连接测试卡 CSS `.ds-cfg-diag-grid/-card/-row*`（**约 145 行**，`settings.css:2127-2270`） | 全仓 tsx 0 引用；反而有一条测试断言它**不该**出现（`providerPresets.test.tsx:290 expect(html).not.toContain('ds-cfg-diag-card')`） | UX-01 的"第三处结果卡"已删，但样式还在，文件头注释（`:15-23`）还宣称"现役连接测试样式是 ds-cfg-diag-card*"——注释与代码相反 |
| `.ds-cfg-preset`（`settings.css:954+`） | tsx 里无 `className="ds-cfg-preset"`（只有 `ds-cfg-preset-row/panel/list`） | 死样式 |
| 基础 6 列表格网格 `.ds-cfg-table__head/.ds-cfg-table__row`（`settings.css:1596-1630`） | 全仓 0 处 `className="ds-cfg-table"`；tools/providers/account 三个表都自带列模板（`:1632,:1726,:2322`） | 死样式，且它设的 `300px` 末列会成为未来误用的默认值 |
| i18n `settings.subtitle.extensions` | `zh-CN.ts:884` 注释自称"旧 key 保留"，`SettingsDialog.tsx:55` 已改用 `.groups` | 死 key（中英各 1 条） |
| `settingsStore.ts:3-5` 注释"标题栏的齿轮、左栏底部的设置" | 左栏底部入口已删（全仓只有 `TitleBar.tsx:153` 一处 `settingsStore.open`） | 陈旧注释，正是 UX-06 的历史残留 |

### 5.3 同概念多份实现（非死代码，但会漂）

- 页头：`SectionHead`（`SettingsBits.tsx:44`）vs 手写 `<header class="ds-cfg-head">`（`ToolsTab.tsx:430`、`AccountTab.tsx:768/805/843`）vs B 族 `__head`（`ConfigPage.tsx:365`）。
- 开关：`SettingsBits.Switch`（`SettingsBits.tsx:65-80`，`.ds-cfg-switch`）vs `ConfigPage` 内联的 `ds-cfg-chat__switch`（`ConfigPage.tsx:270-283`）
  vs `AgentChatTab` 又手搓一遍（`AgentChatTab.tsx:266-284`）。**同一个 26×15 开关有三份标记**（`settings.css:771-800` 与 `:2810+` 两套样式）。
- 表格头：`ToolsTab.tsx:438-444`、`AccountTab.tsx:569-579`、`ModelsTab.tsx:509-513` 三处手写 `columnheader`。

---

## 6. 密度与层级（声明值 + 推算）

### 6.1 令牌事实源

- 字号 5 档、间距 `--sp-1..7`=4/6/8/10/12/16/20、`--row-h:30px`、`--card-pad:10px 12px`、`--card-r:10px`
  （`theme/scale.css:13-17,23-34`）
- 设置弹窗：`--ds-left-w: 272px`（`theme/tokens.css:96`），左栏 272 + 内容区自适应（`settings.css:142-148`）
- 内容区 padding：`8px 12px 10px`（`.ds-cfg-pane`，`settings.css:404-410`）

### 6.2 各页行高 / 间距 / 卡片 padding（声明值）

| 项 | 值 | 证据 |
|---|---|---|
| 页面纵向 gap（骨架 A 默认） | `var(--sp-3)` = **8px** | `settings.css:412-418` |
| 页面纵向 gap（models/tools/account/roles） | `var(--sp-2)` = **6px** | `:420-426`、`:2301-2308`、`:428-430` |
| 卡片 padding（`.ds-cfg-sec`） | `var(--card-pad)` = **10px 12px**（符合 UI_SPEC §2） | `:441-452` |
| 卡片内 gap | 6px；tools/account 收紧到 **4px** | `:441-452`、`:2315-2320` |
| 卡片间距 | 页面 gap 8/6px（UI_SPEC 要求 8px） | 同上 |
| 表格行高 | **30px** | `:1617-1621` |
| 供应商表行高 | **56px**；表头 32px | `:1746-1749`、`:1734-1736` |
| B 族设置行 | **56px**，横向 padding **20px** | `:2703-2707`（`height:56px`，`padding: 0 var(--sp-7)`） |
| 扩展行 | **56px**，padding 0 8px | `extensions.css:58-67` |
| `ds-cfg-row`（General/Model） | 无固定高，`padding-block: 6px` + 12.5px 正文 ≈ **36px** | `:1396-1403` |
| 搜索行 | 无固定高，`padding: 8px 6px` ≈ **40px** | `:2408-2414` |
| 角色卡 | `padding: 4px 6px`，gap 2px | `:1016-1027` |
| 预设卡（`.ds-cfg-presets`） | `padding: 6px 8px`，**无 box-shadow**（与 `.ds-cfg-sec` 不一致） | `:937-946` vs `:441-452` |

**一句话**：同一个弹窗里，"一行一个设置"有 **30 / 36 / 40 / 56** 四种行高，卡片内边距有 10×12 / 6×8 / 0×20 三种。

### 6.3 层级/留白

- B 族 5 页（chat/permissions/delegate/runtime/gateway）内层 `max-width: 760px`、**无 `margin-inline:auto`**
  （`settings.css:2643-2649`）。1440 窗口下内容区约 1144px，卡宽 760 → 右侧固定空出 ≈**380px**，
  而 A 族的卡是撑满的。这 5 页因此看起来"比别的页窄一截"。
- A 族单卡页（Search `SearchTab.tsx:194`、Memory `:79`）是"一张卡装全页"：卡内既有分区标题又有全部行，
  与 Tools/Account 的"每组一张卡"不是同一层级语法。
- 真表只剩权限矩阵（`RolesTab.tsx:233`），它的首列 170px、单元格 padding 2px 4px（`settings.css:1189-1195`），
  是整页密度最高的一块 —— 和它上面 4/6px 的角色卡并排，视觉权重明显失衡。

### 6.4 门禁现状（只读执行，真实输出）

```
$ python scripts/check_ui_density.py
FAIL [bare-font-size] apps/desktop/src/components/settings/settings.css:206 font-size: 11px（改用 var(--fs-*)）
字号种类 5 种；卡片规则 54 条；status 令牌 11 个；font-size 声明 273 条
FAIL · 1 项不满足（WARN 0 项）
```
实际那一行在 `settings.css:232`（`.ds-settings__nav-head`），注释剥离后脚本报 206。
另：
```
$ python scripts/check_ui_copy.py  → PASS（49 个 .tsx / 2 个 locale / 2 个 catalog）
$ python scripts/check_i18n.py --strict → PASS（zh 1129 / en 1129，无新增）
```
**门禁盲区**：`CARD_SELECTORS` 里没有任何 `.ds-cfg-*` 选择器（`scripts/check_ui_density.py:28-40`），
所以设置页的 `padding: 0 20px`（`:2703`）不会被 WARN；`font-size: 11px` 只因为写成了裸值才被抓到。

---

## 7. 用户反馈 5 条的现状

### UX-01「同一个测试结果在三个地方重复展示」——**主体已修，残留 1 处+死样式**

| 原问题 | 现状 | 证据 |
|---|---|---|
| 顶部横幅讲一遍 | 只留结论 `{name} 已添加`，且 6 秒自动消失 | `zh-CN.ts:684`，`ModelsTab.tsx:50-56,1189` |
| 预设行已添加仍显示"测试并保存" | 已改为「更新并测试」 | `ModelsTab.tsx:796-805`，`zh-CN.ts:679` |
| 表格状态 + 底部测试卡重复 | 表格行内单一状态（成功/失败 + 延迟 + 时间） | `ModelsTab.tsx:344-360` |
| 底部"供应商 连接测试"卡 | 组件已删（0 引用） | tsx 无引用；仅剩死 CSS `settings.css:2127-2270` |
| 「状态以刚返回的测试结果为准」开发者文案 | 已删，全库无该句式 | `grep` 无命中 |

残留：横幅（6s）+ 行内状态仍是同一事件的两次陈述；且失败时行内会露原始错误码（见 §3.2 第 2 条）。

### UX-02「工具与密钥页和其他页不是一个层面」——**大部分已修，两点仍在**

| 原差距 | 现状 | 证据 |
|---|---|---|
| 一张白底长表、无分组边界 | 已改 5 张组卡（搜索/代码/图像与语音/其它/订阅提供） | `ToolsTab.tsx:30-40,429-448` |
| 无图标 | 16/16 有真图 | `ToolsTab.tsx:300,317-330` + §4 |
| 灰点+灰字、扫不出轻重 | 有 `--ok/--fail/--warn/--idle` 四态徽章 | `ToolsTab.tsx:371-383`、`settings.css:720-738` |
| 操作是纯文字链 | 主/次按钮 | `ToolsTab.tsx:385-408` |
| 暴露 `http_bearer/unsupported` | 已映射为「Bearer 头/无法测试」 | `ToolsTab.tsx:69-82`、`zh-CN.ts:756-760` |
| **列宽不设限、中间大片空白** | **仍在**：`minmax(0,1.55fr)` 无上限，推算每行空 ≈190px | `settings.css:1632-1638`、`:2301-2308` + §2 |
| 列对齐舒适 | 30px 行 + 5 列挤在一屏 | `settings.css:1617` |
| 组说明过长 | `settings.tools.group.subscription.hint` 36 字，超 UI_SPEC 的 ≤18 字 | `zh-CN.ts:748` |

### UX-03「账号与登录页同样不是一套视觉」——**结构已修，细节仍在**

- 三段已经是三张卡 + 组头 + 计数（`AccountTab.tsx:767,804,842`），不再是"两段表靠一行标题分隔"。
- `device_code` / `loopback_pkce` 已是「设备码」/「本地回环」徽章（`AccountTab.tsx:262-268`，`zh-CN.ts:778-780`）。
- 状态列是彩色徽章而非灰点折行（`AccountTab.tsx:295-307`，`settings.css:700-738`）。
- 操作是按钮（`AccountTab.tsx:308-346`）。
- **仍在**：组头无 eyebrow（`:768-774`）；API Key 行用内联 `style={{display:'flex',gap:6}}`（`:511-514`）
  而不是列网格的子类；页标题与弹窗副标题同名重复（见 §8.1）。

### UX-05「返回工作台 + Esc 文案多余，只留箭头」——**已修**

- 按钮内容只有 `←`，文案进 `aria-label` / `title`（`SettingsDialog.tsx:133-142`，`zh-CN.ts` 的 `settings.back` 不作可见文本）。
- 样式 `32×32` 方按钮（`settings.css:86-101`，`width/height: var(--row-h)`）。

### UX-06「设置入口重复」——**已修**

- 全仓 `settingsStore.open(...)` 只有 `TitleBar.tsx:153` 与 onboarding 的 `App.tsx:596`（后者是空态引导，不是常驻入口）。
- 左栏底部设置卡已不存在（`components/sidebar/*.tsx` 无 settings 关键字）。
- 残留：`settingsStore.ts:3-5` 的注释仍写"左栏底部的设置"；`check_ui_density.py` 的 `CARD_SELECTORS`
  仍列着已删的 `.ds-settings-entry`（`check_ui_density.py:39`）。

### 补充：UX-04（左上角返回点不动）代码层已具备条件，未真机验证

`ds-settings__drag` 是 `z-index:0` 的 36px 拖动条，header 是 `z-index:1` 且按钮 `-webkit-app-region:no-drag`
（`settings.css:43-64`，`SettingsDialog.tsx:131`）。成因是否确为拖动区叠加，本次只读审计**无法确认**（未启动 Electron）。

---

## 8. 其它可直接修的偏差

### 8.1 同一屏里标题重复

弹窗头显示「设置 + 当前页副标题」（`SettingsDialog.tsx:143-146`，`TAB_SUBTITLE` `:40-57`），
页面内又渲染同名标题：

| 页 | 弹窗副标题 | 页内标题 | 结果 |
|---|---|---|---|
| tools | `工具与密钥`（`zh-CN.ts:688`） | `工具与密钥`（`ToolsTab.tsx:554`，`zh-CN.ts:737`） | **字面重复**，同一屏上下两处、无层级区分 |
| account | `登录与订阅`（`:689`） | `登录与订阅`（`AccountTab.tsx:756`，`:772`） | **字面重复** |
| providers | `接入服务与地址；密钥只存本机`（`:690`） | `settings.providers.heading`（`ModelsTab.tsx:1219`） | 语义重复 |
| chat | `对话、压缩与流式`（`:1192`） | `对话与上下文`（`AgentChatTab.tsx:232`） | 近义重复 |

### 8.2 文案超长（违反 UI_SPEC「分组说明 ≤18 字」）

- `settings.tools.group.subscription.hint` = 36 字（`zh-CN.ts:748`）
- `settings.ext2.hint` = 23 字（`zh-CN.ts:891`）
- 其余组说明 ≤16 字，属达标

### 8.3 内联样式与令牌外数值

- `AccountTab.tsx:314,322,430,438,513,523`：`gap:4/6`、`margin:0`、`flex:1` 内联
- `ModelPicker.tsx:173`：`style={{display:'inline-flex',gap:'6px',...}}`
- `ProviderLogo.tsx:44`：`fontSize: Math.max(9, ...)` → 9px，低于最小字号档
- `settings.css:232`：裸 `font-size: 11px`（当前唯一 FAIL）

### 8.4 提案：把"一页一骨架"变回一套（仅结论，未改代码）

1. 抽 `SettingsPage`（页头 = eyebrow + 标题 + 计数 + 一句 hint）+ `SettingsSection`（卡）+ `SettingsRowGrid`（列模板只允许 1 套，列数由 `columns` 变量给）。
2. 决定"设置行"唯一行高：工具/账号/供应商/B 族统一到 `--row-h`(30) 或明确 `--row-h-lg`(56) 并写进 `scale.css`，不要一页一个值。
3. `ModelTab` 与 `ModelsTab` 改名（`ModelDefaultTab` / `ProvidersTab`）或在 nav 上合并，避免下一个改动接到错的组件。
4. 让 `check_ui_density.py` 扫 `.ds-cfg-sec/.ds-cfg-config__card/.ds-cfg-presets`，并加"同一目录内 `min-height` 取值数 ≤2"的检查，
   否则这类漂移不会再变红。

---

## 9. 未验证 / 风险

- **未做浏览器实测**：所有尺寸是 CSS 声明值或算术推算，没有 `getBoundingClientRect`。
  1440 窗口下的 317px / 190px 是推算，误差取决于实际字体度量。
- **未启动 Electron**：UX-04 的点击失效是否仍在，代码层条件已具备但未真机复验。
- **未跑前端测试**：`npm --prefix apps/desktop run test` / `typecheck` 未执行（本次不属验证范围，且会改文档快照）。
- **只看静态资源**：`assets/tools` 的 10 张图未逐张肉眼确认内容是否就是对应品牌。
- 结论只覆盖 `apps/desktop/src/components/settings/**`；`ExtensionPanel`/`EnginePanel`/`ModelPicker` 只在被引用处核对了骨架归属。
