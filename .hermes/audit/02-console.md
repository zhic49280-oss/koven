# 控制台 / 主工作台 视觉审计（只读，2026-12-05）

基线：`main@fec7591`（工作树 `hermes-subagent/subagent-sa-1-05417ee0`）。
范围：`App.tsx`、`components/chat/{TranscriptFeed,Composer,RunSummary,ContextHealthBar}.tsx`、
`components/team/{TeamPanel,TeamDrawers}.tsx` + `team.css`、
`components/sidebar/{Sidebar,SessionList,ProjectSwitcher,ModeSwitch}.tsx`、
`components/shell/TitleBar.tsx`、`index.css`、`theme/{tokens,scale}.css`。

**没有改任何代码，没有跑 build / installer，没有 git 写操作（除了本报告的 commit）。**

## 方法与局限（先说清楚，后面所有"实测"都按这个口径）

1. **样式表解析**：用脚本按级联顺序（`index.css` 先、`team.css` 后，Vite 的注入顺序就是
   `main.tsx → index.css` 再 `App → TeamPanel → team.css`）展开 `var()`，取每类最后命中的声明。
   这一步给的是"浏览器会算出来的值"，不是猜的，但不是运行时 `getComputedStyle`。
2. **像素实测**：对 `docs/design/od/screenshots/p4-04b-workbench.png`（1440×900）直接读像素，
   用背景色/边框色（`#f7f9fc` / `#ffffff` / `#e2e8f0`）分割卡片。下文标"像素实测"的数字来自这一步。
3. **截图是过期的**：`p4-04b-workbench.png` 最后提交于 `979e49d 2026-12-03`；
   `ModeSwitch` 是 `5b70cf9 2026-12-04` 才加的、`ContextHealthBar` 是 `346e050 2026-12-04`
   才收敛成"标题 + 一个健康点"的。所以**截图里顶栏那排 chip（分支/版本/已读过文件/重新读取/
   从这里新建对话/5 条消息）和缺失的「普通·开发」模式切换行，都与当前代码不符**；
   卡片、工具折叠行、右栏这三部分与代码一致，可以当证据用。
4. 门禁脚本只跑了一次只读检查（`scripts/check_ui_density.py`），输出见 §7.4。

---

## 0. 结论速览

用户说的"变丑了、不如 Antumi"在代码里有四个可量化的成因，都不是"配色不好看"：

| # | 成因 | 关键证据 |
|---|---|---|
| A | **三栏几乎同一个颜色**：浅色主题下 canvas / surface-1 / surface-0 之间只有 1.037–1.094:1 的对比 | `theme/tokens.css:20-25` + 像素实测 |
| B | **右栏是"白卡套白卡"**：`.ds-section` 白底 `#fff` 里再放白底 tile，同色只靠 1px `#e2e8f0` 描边分层；同时唯一的高饱和色（7 套角色精灵调色板）也堆在这里 | `team.css:239-243/339-352` + `index.css:905-914` + `tokens.css:51-76,183-341` |
| C | **每张消息卡底部有约 30px 不可见的操作条**（`opacity:0` 但在流内占位），一屏 5–6 张卡 ≈ 180px 纯空 | `index.css:1788-1800` + 像素实测 |
| D | **几乎没有动效**：整个工作台 `@keyframes` 0 个、`transition` 4 个（全是 120ms 的箭头旋转/淡入），40 条 `:hover` 规则里 39 条是 0ms 硬切 | `index.css:784,1732,1794,2083` |

另外三件必须说的：

- **虚线泛滥**：`dashed` 在 CSS 里 16 处声明，其中 **每次工具调用、每张卡都在用的 `.ds-toolsum` 是虚线的**
  （`index.css:1681`），这是"占位感"最大的单一来源。
- **右栏的密度门禁是关掉的**：`scripts/check_ui_density.py:58-59` 明确 `components/team/**` 跳过
  （"另一张卡负责"）——用户口中的「控制台」正是**唯一没有被 §6 门禁覆盖的区域**。
- **右栏有两个按钮根本没有样式**：`.ds-btn` / `.ds-run-actions` 全仓 0 条 CSS 规则
  （`TeamPanel.tsx:421-441` 用它渲染"启动验收 / 合入 main"），是浏览器原生按钮。

---

## 1. 三栏各自的实际视觉语言

### 1.1 背景层次（`--ds-surface-0/1/2` 到底用在哪）

浅色主题（`theme/tokens.css:20-27`）：`--ds-bg-canvas #f2f5f9`、`--ds-surface-0 #ffffff`、
`--ds-surface-1 #f7f9fc`、`--ds-surface-2 #edf1f7`、`--ds-border #e2e8f0`。

| 层 | 用到的令牌 | 位置 | 像素实测（p4-04b） |
|---|---|---|---|
| 画布 | `--ds-bg-canvas` | `index.css:26`（body）、`index.css:54`（`.ds-app-shell`） | 窗口外圈 `#f2f5f9` |
| 标题栏 36px | `--ds-surface-1` | `index.css:62-75` | `#f7f9fc` |
| **左栏** | `--ds-surface-1` | `index.css:238-247`（`.ds-pane-left`） | x=10..270 全 `(247,249,252)` |
| **中栏** | `--ds-surface-0` | `index.css:445-450`（第二条 `.ds-pane-center`，把第一条的 `padding/gap` 清成 0） | x=272..1067 全 `(255,255,255)` |
| **右栏** | `--ds-surface-1` | `team.css:26`（`.ds-team-panel`，`border-left` 在 `:27`）；`index.css:258-267` 的 `.ds-pane-right` **是死代码**，全仓 `*.tsx` 无引用（`grep ds-pane-right` 只命中 `index.css`） | x=1200 → `(247,249,252)`，卡片内 `#fff` |
| 右栏头部 | `--ds-surface-0` | `team.css:31-39`（`.ds-team-head`） | 头部是白带，下面是灰栏 |

**量化**（相对亮度比，sRGB）：

```
LIGHT: canvas↔surface-1 = 1.037:1   surface-1↔surface-0 = 1.055:1   canvas↔surface-0 = 1.094:1
DARK : canvas↔surface-1 = 1.148:1   surface-1↔surface-0 = 1.074:1   canvas↔surface-0 = 1.069:1
```

也就是说浅色下左栏和右栏的底色差 **3.7%**、和卡片差 **5.5%**——远低于人眼在 1440px 宽、大面积平涂时
能"看出层次"的阈值（业界常用 1.2–1.5:1 做面板分层）。**三栏在浅色下读起来就是一块**，
唯一的层次来自 1px `#e2e8f0` 描边。这正是"看起来平、像线框图"的直接原因；
深色主题同样偏弱（1.07–1.15）。

### 1.2 卡片圆角 / 边框 / 阴影

所有卡片共用一套（`theme/scale.css:33-37, 53-60`）：`--card-r: 10px`、`--card-border: 1px solid var(--ds-border)`、
`--card-shadow: 0 1px 2px rgb(0 0 0 / 0.04)`、`--card-pad: 10px 12px`、`--card-bg: var(--ds-surface-0)`、
`--card-bg-sunken: var(--ds-surface-1)`。

| 元素 | 类名 | 圆角 | 边框 | 底色 | 阴影 |
|---|---|---|---|---|---|
| 项目卡 | `.ds-project` `index.css:296-305` | 10 | 1px `--ds-border` | `surface-0` | 有 |
| 会话卡 | `.ds-session-item` `index.css:489-503` | 10 | 同上 | `surface-0` | 有 |
| 消息块 | `.ds-msg-body` `index.css:696-707` | 10 | 同上 | **`surface-1`**（sunken） | 有 |
| 我的消息 | `.ds-msg.is-user .ds-msg-body` `index.css:741-744` | 10 | `accent 30%` 混色 | `--ds-accent-soft #d6f1ec` | 有 |
| 工具折叠行 | `.ds-toolsum` `index.css:1680-1684` | 6 | **1px dashed** `--ds-border-strong` | `surface-0` | 无 |
| 展开后的明细行 | `.ds-tool-card` `index.css:1746-1750` | 6 | 1px solid | `surface-0` | 无 |
| 阶段结算卡 | `.ds-wave-card` `index.css:1885-1895` | 10 | 1px solid + 3px 左色条 | `surface-0` | 有 |
| 打回卡 | `.ds-rejection-card` `index.css:1815-1830` | 10 | 1px + 3px 左条 `--st-blocked` | `--st-blocked-soft` | 有 |
| 右栏分区 | `.ds-section` `index.css:905-914` + `team.css:239-243` | 10 | 1px solid | **`surface-0`** | 有 |
| 右栏 KPI / 成员格 | `.ds-team-kpi` `team.css:278-287`、`.ds-roster-tile` `team.css:339-352` | 6 | 1px solid | **`surface-0`** | 有（同一条 0 1px 2px） |

**注意 `.ds-section` 被两个文件定义了两次**：`index.css:905-914` 是"卡片"（padding 10/12 + border +
shadow），`team.css:239-243` 只覆盖了 `display/flex-direction/gap`，**没有清掉 padding/border/shadow**。
结果右栏 `.ds-section` 既是卡片又有 8px gap；两个文件谁后加载决定视觉，属于脆弱契约。

### 1.3 消息块与工具折叠行的实现类名 + 实际 padding/height

对话流容器：
- `.ds-feed` `index.css:669-676`：`padding: 12px 16px 6px`（`var(--sp-5) var(--sp-6) var(--sp-2)`），
  `background: var(--ds-surface-0)`；内层 `.ds-feed__inner` `:681-687` `gap: 12px`。
  像素实测：卡与卡之间 **12px**（y=510..521、641..652），与 CSS 一致。

消息块：
- `.ds-msg` `index.css:690-694`：`gap: 6px`（头像 ↔ 卡片）。
- `.ds-msg-body` `index.css:696-707`：`padding: 10px 12px`、`gap: 4px`、`max-width: 680px`、`border-radius: 10px`。
- 头像：`TranscriptFeed.tsx:838` → `RoleAvatar size={24}`；我的消息无头像（`:837` 的 `is-user`）。
- 元信息行 `.ds-msg-role` `index.css:709-717`：10px 等宽、`--ds-text-muted`，含 `#seq` + 相对时间。

**实测卡片高度**（像素，x=700 竖切，卡片底色 `#f7f9fc`、卡间 `#fff`）：

| 卡 | 区间 | 高度 | 拆解 |
|---|---|---|---|
| 架构师 #2（带工具行） | y 212–377 | **166** | 12 文本区 98 + 工具行 27 + **尾部空白 39** |
| 验收 #3（带工具行） | y 390–509 | **120** | 工具行 26 + **尾部空白 39** |
| 后端 #4（带工具行） | y 522–640 | **119** | 同上 |
| 架构师 #5（无工具行，1 行正文） | y 653–740 | **88** | 只应约 57 → **多出 ~31px 空白** |

尾部那 29–31px 不是 padding（底部 padding 只有 10px），是 **`.ds-msg-actions`**：
`index.css:1788-1800` 给它 `margin-top: 4px` + `opacity: 0`，**没有 `display:none` / `height:0`**，
所以每张卡都为它预留一整行，里面只有一个 `⋯` 按钮（`TranscriptFeed.tsx:912-935`）。
一屏 5–6 张卡 ≈ **150–180px 纯空白**（900px 窗口里约 17% 的对话区高度）。

工具折叠行（UI_SPEC §5.2 的实现）：
- 结构：`TranscriptFeed.tsx:467-507` `<details class="ds-toolsum">` → `<summary class="ds-toolsum-row">`
  → `⚙ + 文案 + ›`；明细 `:498` `.ds-tool-rows`，逐条 `:417-451` `.ds-tool-card`。
- 样式：`.ds-toolsum-row` `index.css:1692-1704`：`padding: 6px 8px`、`gap: 6px`、**`font-size: 10px`**、
  等宽字体、`line-height: --lh-tight`。
- 像素实测：整行高 **27px**（y 311–337），od-01 稿实测 25px（`UI_SPEC.md:118`）——尺寸是对的，
  **但边框是 `1px dashed`（`index.css:1681`），展开后才变 solid（`:1686-1690`）**。
- 文案来自 `chat.toolGroup.summary` = 「调用了 {count} 次工具」(`i18n/locales/zh-CN.ts:976`)，
  后面拼 `· 读 2 · 写 1 · 2.8s`（`TranscriptFeed.tsx:489-492`）。

---

## 2. 右栏 TeamPanel（用户口中的「控制台」）与左/中栏是不是一套语言

### 2.1 先说结论

**不是同一套。** 左栏/中栏是"**一层卡片**"（灰底上放白卡），右栏是"**两层白卡**"
（灰底 → 白卡 section → 白卡 tile），并且**全 app 唯一的高饱和色块区**也在这里。
更关键：右栏只在开发模式渲染（`App.tsx:787-789`：`workMode === 'dev' ? <TeamPanel/> : null`），
所以普通模式用户根本看不到它——"控制台丑"只在 dev 模式下成立。

### 2.2 卡片套卡片（同色叠加，只靠 1px 描边分层）

- 外层分区 `.ds-section`：底色 `--card-bg` = `--ds-surface-0` = **`#ffffff`**（`index.css:912`）。
- 内层 KPI `.ds-team-kpi`：`background: var(--ds-surface-0)`（`team.css:285`）——**同色**。
- 内层成员格 `.ds-roster-tile`：`background: var(--ds-surface-0)`（`team.css:348`）——**同色**。
- 内层任务卡 `.ds-task-card`：`background: var(--ds-surface-1)`（`team.css:741`）——这一层才换色。
- 内层合并项 `.ds-merge-item`：`background: var(--ds-surface-0)`（`team.css:562`）——同色。

于是"分区 → KPI/tile"两层之间 **对比度 1.00:1**，只靠 `1px #e2e8f0` 和内层各自那条
`0 1px 2px rgb(0 0 0 / 0.04)` 阴影区分。在 372px 宽的栏里，这就是一屏"白框里画白框"。

而左栏是"灰 `#f7f9fc` 上放白卡"，**只有一层**；中栏是"白 `#fff` 上放浅灰卡"。
三栏因此是**三种不同的分层语法**（灰底白卡 / 白底灰卡 / 白底白卡）。

### 2.3 成员卡片：确实是彩色卡通头像，颜色来自精灵调色板（不是随机色）

- 组件：`TeamPanel.tsx:250-272`，7 个 `.ds-roster-tile`，每个 `<RoleAvatar role size={32} activity>`（`:266`）。
  成员页/卡片抽屉同样是 `RoleAvatar`（`TeamDrawers.tsx:278`）。
- 头像**不是图片资源，是 SVG 像素精灵**：`components/sprites/RoleAvatar.tsx:181-184` 输出
  `data-role` + `data-sprite-theme`，配色由 `theme/tokens.css` 按 `(theme, role)` 注入 `--sp-*`：

  | 角色 | 主色（浅色主题 `--sp-decor`） | 壳色 `--sp-shell` | 定义处 |
  |---|---|---|---|
  | architect 架构师 | `#fbbf24` | `#402404` | `tokens.css:183-191` |
  | researcher 研究员 | `#38bdf8` | `#06303f` | `:193-201` |
  | frontend 前端 | `#f472b6` | `#3d0920` | `:203-211` |
  | backend 后端 | `#a78bfa` | `#240d40` | `:213-221` |
  | security 安全 | `#34d399` | `#06382a` | `:223-231` |
  | docs 文档 | `#60a5fa` | `#0a1c4e` | `:233-241` |
  | verifier 验收 | `#f87171` | `#3d0a0a` | `:243-251` |

  外加 `--role-*` / `-soft` / `-deep` 三色在 `tokens.css:51-76`、`spriteData.ts:67-69`（以及每个角色同构段落）。
- **冲突点**：浅色主题下这 7 套壳色都是**深色高饱和**（`#402404` `#240d40` `#0d0819`…），
  精灵尺寸 32px，铺在 `#ffffff` 的 tile 上——7 个"深色贴纸"在一条几乎无层的灰白栏里，
  视觉重量远超旁边的文字和 1px 边框。这就是为什么右栏"花"，而左栏"素"。
- 运行状态还会给整块 tile 换底色：`team.css:359-367`
  `[data-activity="blocked"]` → `--ds-blocked-soft #fdf0d9` + `#d97706` 边框；
  `[data-activity="done"]` → `--ds-done-soft #d5f2ef` + `#0d9488` 边框。
  截图实测：7 格里 3 格是 mint 底（`(214,241,236)` 附近）+ 绿色勾角标（`.sp-done` `tokens.css:590-620`）。

### 2.4 与 `--st-*` 的矛盾：同一语义有两套色

- `scale.css:40-48` 定义 `--st-live #16a34a`、`--st-idle #94a3b8`、`--st-blocked #d97706`、
  `--st-error #dc2626`、`--st-review #2563eb`，并在 `:63-65` 把 `--st-done/done-soft/idle-soft` 别名到 `--ds-*`。
- `tokens.css:39-50` 又有一套 `--ds-working #059669`、`--ds-done #0d9488`、`--ds-blocked #d97706`、
  `--ds-danger #dc2626`、`--ds-info #2563eb`。
- **左栏用 `--st-*`**：`.ds-session-row::before` `index.css:1113-1151`、`.ds-status-badge` `:1206-1228`。
- **右栏用 `--ds-*`**：`team.css:301-304`（KPI 数字）、`:359-367`（tile 底）、`:392-398`（状态点）、
  `:452-459`（8 种活动标签）。
- 于是"进行中"在左栏是 `#16a34a`、在右栏是 `#059669`、结算卡左条是 `--st-done #0d9488`、
  品牌强调色是 `--ds-accent #0f766e`——**四个绿**（`#16a34a / #059669 / #0d9488 / #0f766e`），
  同一屏里并排出现。琥珀和红则是完全重复定义（`#d97706` / `#dc2626` 两边各写一遍）。

### 2.5 右栏自己的色卡规模

在 372px 宽的一栏里同时存在：4 种 activity 状态点（`team.css:392-398`）、3 种 KPI 色（`:301-304`）、
8 种活动标签底色（`:452-459`：tool-result/tool-start/stale/merge/steer/card/run/wave）、
5 种合并状态（`:592-596`）、5 种 run pill（`:87-116`）、7 套精灵调色板。
**保守计 ≈ 17 组语义色**，而左栏只有 1 个 accent + 1 条状态色条 + 1 个状态徽章（≈ 7 组）。

---

## 3. 虚线框 / 占位感（全仓 `dashed` 清单）

CSS 里 `dashed` 共 **23 处文本命中 / 16 条实际声明**（`grep -rn dashed --include=*.css`）。
TSX 内联样式里没有 dashed（唯一命中是测试快照）。

| 位置 | 选择器 | 用途 | 是否出现在"非空态" | 判定 |
|---|---|---|---|---|
| `index.css:1681` | `.ds-toolsum` | **每一次工具调用折叠行** | **是，每条 agent 消息一条** | **问题最大**：正常内容被画成虚线框 |
| `index.css:992` | `.ds-new-session-lg` | 左栏顶部「新建对话」大按钮 | 是（常驻） | od-01 稿本来就这么画，可接受；但和工具行叠加后"虚线"变成主视觉 |
| `index.css:870` | `.ds-empty` | 左栏/会话空态 | 否（真空态） | 合理 |
| `index.css:876-883` | `.ds-empty-lg` | 中栏空态 | 否 | 已改 solid（说明有人已经在修这条） |
| `team.css:504` | `.ds-team-empty` | 右栏空态（实时动态/规划中） | 否 | 合理，但 `padding: 22px 18px` + `min-height: 160px`（见 §5） |
| `team.css:370` | `.ds-roster-all` | 「全部」成员格 | **死代码**：`ds-roster-all` 在 `*.tsx` 里 0 引用（`a3f59bd` 已把「全部」挪到标题右侧 `ds-sec-link`） | 删 |
| `team.css:852` | `.ds-members-idle-hint` | 成员页"暂无成员"提示 | 半空态 | 可接受 |
| `team.css:1349` | `.ds-comment-empty` | 卡片评论空态 | 否 | 合理 |
| `index.css:1314` | `.ds-git-init` | 新建会话弹窗里的"初始化 git"块 | 是（有内容、可操作） | 建议改 solid + 琥珀边（它是要用户点的，不是占位） |
| `index.css:1243` | `.ds-archived` | 归档区上分隔线 | 是 | 分隔线用 dashed 可以，但和工具行同款 |
| `index.css:774` | `.ds-compaction-rule` | 压缩分隔线 | 条件 | 同上 |
| `index.css:1945` | `.ds-wave-stats` | 结算卡内统计区上边线 | 是 | 同款虚线，叠加后"整个中栏都是虚线" |
| `index.css:1640` | `.ds-msg-markdown hr` | 正文 hr | 条件 | 可接受 |
| `index.css:1533` | `.ds-stale-diff` | 陈旧横幅内文件列表上边线 | 条件 | 可接受 |
| `index.css:383` | `.ds-add-project` | 添加文件夹 | — | **死声明**：`:960-970` 又写了 `border: 1px solid` + `--r-pill`，后者覆盖 |
| `index.css:214` | `.ds-tb-reserved.is-debug` | 标题栏调试预留区 | 仅 debug | 可接受 |

**净结论**：真正"把正常内容画成占位框"的只有两处——`.ds-toolsum`（每条消息）与
`.ds-git-init`（弹窗内可操作块）；但 `.ds-wave-stats` / `.ds-archived` / `.ds-compaction-rule`
三条虚线分隔线让中栏在视觉上"处处是虚线"，放大了工具行的占位感。

---

## 4. 动效现状（数字对比"动态效果十足"）

### 4.1 全仓统计（CSS，不含测试）

| 文件 | 行数 | `transition:` | `animation:` | `@keyframes` | 真正会动的 |
|---|---|---|---|---|---|
| `index.css`（整个工作台外壳） | 2959 | **4** | **0** | **0** | 4 条 120ms |
| `components/team/team.css`（右栏） | 1649 | **0**（只有 `:1610 transition:none`） | 2 | 2 | 任务卡 180ms 淡入 + 成员卡呼吸 1.6s |
| `theme/tokens.css`（角色精灵） | 661 | 0 | 12 | 11 | 8 套 `data-activity` 微动效 |
| `components/settings/settings.css` | 2993 | 6 | 4 | 2 | 配置页 |
| `components/evolution/evolution.css` | 624 | 0 | 0 | 0 | — |
| `components/settings/extensions.css` | 305 | 0 | 0 | 0 | — |
| **合计** | 9257 | **10**（去掉 `none` 后） | 19 | 15 | — |

### 4.2 工作台里的 4 条 transition 是什么

`index.css` 全部 4 条，**没有一条作用在卡片/列表/悬停上**：

```
784:  transition: transform 120ms ease;   /* .ds-compaction-caret 展开箭头 */
1732: transition: transform 120ms ease;   /* .ds-toolsum-caret 展开箭头 */
1794: transition: opacity 120ms ease;     /* .ds-msg-actions 悬停显形 */
2083: transition: transform 120ms ease;   /* .ds-run-summary__caret 展开箭头 */
```

`team.css` 的两条是真动效：`.ds-task-card` 180ms 淡入（`:743-756`）、
`.ds-member-card.is-working` 1.6s 呼吸（`:874-888`）。

### 4.3 有没有统一动效令牌

**没有。** 全仓 CSS `grep --ease-` / `--dur-` / `--motion` 结果为空；令牌层
（`tokens.css` / `scale.css`）里只有颜色、字号、间距、圆角、阴影。
时长是**散的 17 个硬编码值**：`0.1 / 0.12 / 0.15 / 0.16 / 0.18 / 0.5 / 0.7 / 0.9 / 1.0 / 1.2 /
1.4 / 1.6 / 1.8 / 2.0 / 2.4 / 2.6 / 3.2`（s），缓动是 `ease`、`ease-out`、`ease-in-out`
和 3 条手写 `cubic-bezier`，没有语义（"入场/切换/脉冲"）区分。

### 4.4 差多少（给数字）

- **悬停瞬变率**：`index.css` 26 条 `:hover` + `team.css` 14 条 = **40 条**，
  其中**只有 1 条**带过渡（`.ds-msg:hover .ds-msg-actions` 的 `opacity 120ms`，`index.css:1794-1800`），
  其余 **39 条是 0ms 硬切**（卡片描边、tile 底色、按钮态全部瞬变）。
- **工作台动画条数**：`index.css` **0 个 @keyframes**。可对比的是：角色精灵一个 32px 的小图标就有
  **11 个 @keyframes / 8 种活动状态**（`tokens.css:394-620`）——
  **一个头像的动效比整个三栏工作台多 11 倍**。
- **唯一"活"的区域是右栏**（2 条动画），但它在普通模式根本不渲染（`App.tsx:789`）——
  也就是**绝大多数用户看到的主界面是 0 动画的**。
- 要做到"动态效果十足"，缺口不是"再加 3 个 keyframes"，而是缺三样**结构性**东西：
  (1) 入场/列表增量的 stagger（现在新消息直接跳出来，`index.css` 无相关规则）；
  (2) 状态迁移的过渡（`.ds-session-row` 状态色条 `:1113-1151` 是纯色切换，无 transition）；
  (3) 悬停/选中的连续反馈（40 条 hover 全瞬变）。

> 注：`tokens.css:623-661` 与 `team.css:1606-1617` 都有 `prefers-reduced-motion` 兜底，
> 这块是合格的，加动效时不要破坏它。

---

## 5. 信息密度（实测 min-height / padding / gap）

### 5.1 逐元素（样式表解析；括号内为 od-01 稿实测值，来自 `UI_SPEC.md:110-121`）

| 元素 | padding | gap | 其它 | 评价 |
|---|---|---|---|---|
| 左栏 `.ds-pane-left` | `10px 8px` | 10 | width 272 | 与稿一致（稿 272） |
| 项目卡 `.ds-project` | `10px 12px` | 6 | 高 **50**（像素实测；稿 251×53，padding 7/8） | 高度接近，横向 padding 多 4px |
| 会话卡 `.ds-session-item` | `10px 12px` | 4 | 高 ~55（稿 251×59，padding 8/9） | 基本对齐 |
| 卡片间距 `.ds-session-list` | — | `--card-gap 4px` | 项目卡间像素实测 **6px**（4px gap + 两侧 1px 描边/抗锯齿） | 比稿（9px gap）**更紧** |
| 消息卡 `.ds-msg-body` | `10px 12px` | 4 | max-width 680 | 与稿一致（稿 padding 9/12） |
| 工具折叠行 | `6px 8px` | 6 | 高 **27**（稿 25），字号 **10px** | 对齐 |
| 阶段结算卡 | `10px 12px` | 6 | 3 列统计 `gap: 10` `:1940-1946` | 对齐 |
| 输入区 `.ds-composer` | `6px 10px 8px` | 4 | 上有 modes 行、下有 footer 行（`:655`、`:937`） | 比稿（9/14/12）更紧 |
| 输入框 `.ds-input` | `6px 8px` | 6 | `min-height: 52`（稿 73） | **偏矮 21px** |
| 发送键 `.ds-send` | — | — | 28×28 r6 | 与稿一致 |
| 健康条 `.ds-healthbar` | `0 12px` | 6 | `height: 44` | 与稿一致，但**内容只剩 2 个元素**（见 §7.2） |
| 右栏分区 `.ds-section` | `10px 12px` | 8 | 卡片 | 对齐 |
| 右栏 KPI `.ds-team-kpi` | `6px 8px` | 1 | 数字 18px | 紧 |
| 成员格 `.ds-roster-tile` | `7px 2px 5px` | 3 | 32px 头像 + 10px 名字 | 紧 |
| 成员卡 `.ds-member-card` | `8px` | 5 | — | 紧 |
| 活动行 `.ds-activity-row` | `5px 6px` | 6 | 11px | 很紧 |
| 右栏滚动区 `.ds-team-scroll` | `10px 12px 18px` | — | gap 由 `.ds-overview:14px` | 紧 |

### 5.2 20px 级网页留白在哪里

grep `padding: 18–24px` 的结果**只有 2 条**：

- `index.css:409` `.ds-center-body { padding: 24px }` —— **旧骨架残留**（`.ds-center-head/.ds-center-body`
  在当前 `App.tsx` 里已不再使用），属于死代码，不影响现网。
- `team.css:503` `.ds-team-empty { padding: 22px 18px; min-height: 160px }` —— 右栏空态，
  一个"还没有动态"的提示框占 **160px 高**，而它上面 `.ds-section` 已经给了 10/12 padding，
  等于**卡片里套了一张 160px 高的虚线大框**（截图中"实时动态"那块）。

**所以用户感觉到的"空"不是 20px 内边距造成的**——内边距早就压到 10/12 了。真正的空白来源是：

1. 每张消息卡 **~30px 隐形操作条**（§1.3，一屏 ≈180px）；
2. 中栏 796px 宽、消息卡 `max-width:680` → 右侧常驻 **~60–90px** 空带（截图中卡右边到栏边 x≈990→1052）；
3. 健康条 44px 只放「标题 + 一个点」（§7.2）；
4. 三栏底色差 <5%（§1.1）——同样的留白，有层次时读作"呼吸"，无层次时读作"空"。

---

## 6. UI_SPEC §5 三个"必须有"的落实情况

| # | 要求 | 有没有 | 在哪 | 缺口 |
|---|---|---|---|---|
| 1 | **元信息行**（`--fs-meta`/`--fs-eyebrow` 灰字：分支·计数·时间） | ✅ 有 | 项目卡 `.ds-project-meta` `index.css:345-355`（10px 等宽，git/分支/会话数/时间）；会话卡 `.ds-session-meta` `:538-546`（状态徽章 + 分支 chip + 任务计数 + 时间）；消息 `.ds-msg-role` `:709-717`（角色 + `#seq` + 时间）；右栏 KPI 标签 `team.css:289-292` | 会话卡元信息里 4 个 chip 挤在 1 行（`SessionList.tsx:80-98`），1440 宽下会截断；项目卡时间用 `margin-left:auto`（`:375-379`）但分支 `max-width:96px`（`:369-373`）常被截 |
| 2 | **折叠工具行**（「读 6 · 写 3 · 跑 2 · 2m18s」，点击展开） | ✅ 有 | 组件 `TranscriptFeed.tsx:460-508`；样式 `index.css:1680-1737`；文案 `i18n/.../zh-CN.ts:976` + `TranscriptFeed.tsx:487-492` | **边框是虚线**（`:1681`），10px 等宽字，视觉上像"空输入框"而不是"一行统计"；展开后才 solid（`:1686`） |
| 3 | **分区 eyebrow**（10px 大写小标题） | ⚠️ 部分 | 左栏 3 处：`ModeSwitch.tsx:25`、`ProjectSwitcher.tsx:49`、`SessionList.tsx:153`；右栏 4 处：`TeamPanel.tsx:236`（团队成员）、`:276`（实时动态）、`:348`（运行摘要）、`:469`（合并队列） | **右栏第一个分区「RUN 进度」没有 eyebrow**：`TeamPanel.tsx:202-233` 的 `<section aria-label="runProgress">` 直接以 4 个 KPI 数字开头，全文件 `ds-sec-label` 只出现 4 次（236/276/348/469）。而且右栏 eyebrow 的样式与左栏**不是同一套** |

### 6.1 eyebrow 本身的不一致（同 class 两种样子）

| | 左栏 `.ds-sec-label`（`index.css:270-293`） | 右栏 `.ds-sec-label`（`team.css:245-254`） |
|---|---|---|
| 字号 | `--fs-eyebrow` **10px** | `--fs-meta` **11px** |
| 颜色 | `--ds-text-muted`（`#64748b`） | `--ds-text-secondary`（`#3f4c60`） |
| 字重/字距 | 700 / `0.9px` | 700 / `0.05em` |
| padding | `0 4px 4px` | 0 |

UI_SPEC §5.3 写的是"10px 大写小标题"，**右栏 4 个 eyebrow 全部是 11px 且更亮**，
所以右栏的分区标题反而比左栏"重"，进一步加深"两个产品拼在一起"的感觉。

---

## 7. 其他硬伤（不是审美问题，是缺陷）

### 7.1 「启动验收 / 合入 main」按钮没有样式

`TeamPanel.tsx:421-441` 用 `className="ds-btn"` + 容器 `.ds-run-actions`；
全仓 CSS 里 `.ds-btn`（精确匹配，排除 `ds-btn-*`）**0 条规则**，`.ds-run-actions` **0 条**，
`.ds-run-actions__note` **0 条**。渲染结果是浏览器默认 `<button>`（灰底 2px outset 边框），
出现在右栏 run 结束时的主操作位上。

同类未定义样式（同一次扫描）：`ds-msg-menu` / `ds-msg-menu-toggle`（`TranscriptFeed.tsx:914,916`，
靠内联 `MSG_MENU_TOGGLE_STYLE:784-791` 兜住一部分）、`ds-turn-failure`（`:874`，靠内联
`TURN_FAILURE_STYLE:744`）、`ds-send--stop`（`Composer.tsx:912`，停止态与发送态同色）、
`ds-health-popover`（`ContextHealthBar.tsx:228`，靠内联 `POPOVER_STYLE:72-86`）、
`ds-tb-lang`（`TitleBar.tsx:140`，语言切换按钮无样式）。

> 内联样式总量：本次范围内 `style={{...}}` 共 **38 处**（TranscriptFeed 13 / Composer 11 /
> ContextHealthBar 7 / TeamPanel 3 / TitleBar 3 / SessionList 1）。
> 夹在 CSS 体系里做视觉统一时，这些是最容易漏掉的一半。

### 7.2 健康条 44px 里只剩两个元素

`ContextHealthBar.tsx:200-246`：当前只渲染 `.ds-health-title`（标题）+ 一个 6px 圆点的
`.ds-health-pill`（点击开 popover）。分支、版本、已读文件、重新读取、新建对话、消息数
全部塞进 popover（`POPOVER_STYLE` 内联，`:72-86`）。
结果是：**中栏顶部 44px 的横条里，右侧 60% 是空的**（`index.css:599-608` 保持 44px 高、
`0 12px` padding 不变）。截图里那排 chip 是 12-03 的旧版本，**当前代码不是那样**。

### 7.3 三栏宽度与 od-01 基线

像素实测（p4-04b）：左 272 / 中 796 / 右 372（分隔线在 x=271、x=1068），与
`UI_SPEC.md:110`（272 / 794 / 372）一致；`index.css:2840-2844` 用 `--ds-right-w 372px` 固定。
**宽度是对的，问题不在宽度。**

### 7.4 密度门禁的实际输出（只读运行）

```
$ python3 scripts/check_ui_density.py
FAIL [bare-font-size] apps/desktop/src/components/settings/settings.css:206 font-size: 11px
字号种类 5 种：var(--fs-body), var(--fs-display), var(--fs-eyebrow), var(--fs-meta), var(--fs-title)
卡片规则 54 条；status 令牌 11 个
font-size 声明 273 条；扫描 4 个 CSS 文件
FAIL · 1 项不满足（WARN 0 项）   exit=1
```

两个信息：
1. 门禁**当前是红的**（settings.css:206，不属于本卡范围，但主分支现状如此）。
2. `scripts/check_ui_density.py:56-60` 遍历 `components/**/*.css` 时**显式跳过 `components/team/`**，
   "扫描 4 个 CSS 文件"里**不含 372px 宽的右栏**。而 §6 的阈值（≥3 种字号、≥4 状态色、≥6 张卡）
   是**按文件统计**的，右栏完全不参与判定。用户觉得最丑的那一栏，恰好没有门禁。

### 7.5 死代码 / 双写（会让"改一次好一次"失效）

- `index.css:920-944` `.ds-roster / .ds-roster-tile / .ds-roster-name` 整套是**旧右栏实现**，
  现在右栏由 `team.css:333-380` 接管；两份同名类共存，`index.css` 版本被覆盖但仍在维护列表里。
- `index.css:258-267` `.ds-pane-right` 无引用（右栏由 `.ds-team-panel` 自己画 `border-left`，`team.css:27`）。
- `index.css:383` 与 `index.css:960` 对 `.ds-add-project` 各写一次 `border`（dashed → solid）。
- `.ds-section` / `.ds-sec-label` / `.ds-roster*` 在 `index.css` 与 `team.css` **同名双写**。
- `team.css:370` `.ds-roster-all` 无引用。

---

## 8. 如果要"变好看"，按性价比排序（只是建议，未改代码）

**P0（改 3 个地方就能去掉大部分"丑"）**
1. `index.css:1681` `.ds-toolsum` 虚线 → 实线 + `--ds-surface-2` 底 + 无边框 hover
   （或只留 1px `--ds-border`）：一行统计不该长得像占位框。
2. `index.css:1788-1800` `.ds-msg-actions` 改 `height:0; overflow:hidden` 或
   绝对定位到卡片右上角：每卡省 ~30px。
3. `team.css:245-254` 右栏 `.ds-sec-label` 对齐左栏 10px/700/0.9px/muted；
   给「RUN 进度」补一个 eyebrow（`TeamPanel.tsx:202` 前）。

**P1（层次与语言统一）**
4. 右栏去掉"白卡套白卡"：`.ds-team-kpi` / `.ds-roster-tile` 改 `--ds-surface-1`（或 section 改
   `--card-bg-sunken`），保证父/子至少 1.055:1 起，并只保留**一层**阴影。
5. 把 `--st-*` 收敛成 `--ds-*` 的别名（现在 live/done 是两套绿），右栏改用同一套状态令牌。
6. 浅色主题把 `--ds-surface-0` 与 `--ds-surface-1` 拉开（例如 canvas `#eef2f7` / surface-1 `#f6f8fb` /
   surface-0 `#fff`），让三栏 1.037 → ≥1.12。

**P2（动效，缺的是结构不是数量）**
7. 加 `--dur-fast 120ms / --dur-base 180ms / --dur-slow 240ms` + `--ease-out`，
   先给 40 条 `:hover` 全部接上（这一步零风险、观感提升最大）。
8. 消息入场 `@keyframes` + 列表 stagger；状态色条（`index.css:1113-1151`）加
   `transition: background-color var(--dur-base)`。

**P3（清理，防止回退）**
9. 删死代码：`index.css:383`、`index.css:258-267`、`index.css:920-944`、`team.css:370`、
   `index.css:409`。
10. 给 `.ds-btn` / `.ds-run-actions` / `.ds-tb-lang` 补样式，或改用现有 `.ds-team-btn`。
11. `scripts/check_ui_density.py:58-59` 取消对 `components/team/` 的豁免（或加一条
    "eyebrow 覆盖率 / 虚线白名单"检查），否则同类问题一定回来。

---

## 附：本次审计用到的命令（可复现）

```bash
grep -rn "dashed" --include=*.css apps/desktop/src | wc -l          # 23 处文本命中
grep -c "transition" apps/desktop/src/index.css                     # 4
grep -c "@keyframes" apps/desktop/src/components/team/team.css      # 2
grep -rn "var(--ease-\|var(--dur-" apps/desktop/src                 # 空
grep -rn "ds-pane-right" apps/desktop/src --include=*.tsx           # 空（死代码）
python3 scripts/check_ui_density.py                                 # exit=1（settings.css:206）
```
