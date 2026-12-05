# UI 实现规范（从 OD-01 反推，供实现与验收共用）

> 这份文件解决一个具体问题：**OD 稿看起来"高级"，实现看起来"空"**。
> 根因不是配色，是**密度与层级**——OD 稿用 9–11px 的元信息 + 8–10px 的内边距把信息压进 1440×900，
> 而实现用了网页式的 14px 字号 + 20px 内边距，于是同样的内容显得松垮、留白过多。
>
> 数值全部来自 `docs/design/od/views/od-01.html` 的实测（grep `font-size/padding/gap` 统计）。

## 1. 字号阶梯（唯一来源：`--fs-*`）

| 令牌 | 值 | 用途 | OD 稿中的出现频次 |
|---|---|---|---|
| `--fs-eyebrow` | 10px / 600 / 0.04em | 分区小标题（"项目"、"RUN 进度"、"LIVE ACTIVITY"） | 10px × 19 |
| `--fs-meta` | 11px | 时间、耗时、分支、计数、次级说明 | 10.5–11px × 11 |
| `--fs-body` | 12.5px | 正文、消息、卡片标题 | 11.5–12px × 6 |
| `--fs-title` | 14px / 600 | 面板标题、会话名 | — |
| `--fs-display` | 18px / 650 | 空态大标题、品牌 | — |

**禁止**：组件里写裸 `font-size: 13px`。所有字号必须走令牌（见 §6 门禁）。

行高：meta 1.45、body 1.6、title 1.3。

## 2. 间距阶梯（`--sp-*`）

`4 / 6 / 8 / 10 / 12 / 16 / 20`（OD 稿实测 gap 主要是 4/5/6/9，padding 7–12）。

- 卡片内边距：**10px 12px**（不是 20px）
- 卡片间距：**8px**
- 分区之间：**16px**
- 列表行高：**28–32px**（`--row-h`）

## 3. 卡片规范（`--card-*`）

| 令牌 | 值 |
|---|---|
| `--card-r` | 10px |
| `--card-border` | 1px solid var(--ds-border) |
| `--card-bg` | var(--ds-surface-1) |
| `--card-shadow` | 0 1px 2px rgb(0 0 0 / 0.04) |
| 卡片标题 | `--fs-body` 600，右侧可放 `--fs-meta` 的计数 |

OD 稿是**卡片套卡片**：左栏项目卡 → 会话卡；中栏消息块 → 工具调用折叠行 → 阶段结算卡；右栏 Run 进度 → 成员网格 → 活动流 → 合并队列。

## 4. 状态色语义（禁止临时挑色）

| 状态 | 令牌 | 表现 |
|---|---|---|
| 运行中 / 已连接 | `--st-live` | 绿点 + 该行左侧 2px 色条 |
| 待办 | `--st-idle` | 灰点 |
| 受阻 / 冲突 | `--st-blocked` | 琥珀点 + 浅琥珀底（卡片级） |
| 失败 / 打回 | `--st-error` | 红点 + 红字 |
| 待验收 | `--st-review` | 蓝点 |

徽章统一 `--r-pill` 圆角、`--fs-eyebrow` 字号、`padding: 1px 7px`。

## 5. 三个"必须有"的信息层（当前实现最缺的）

1. **元信息行**：每个可点对象下方有一行 `--fs-meta` 的灰字（分支 · 计数 · 时间）。空 → 显得空。
2. **折叠工具行**：一次工具调用聚合为一行「读 6 · 写 3 · 跑 2 · 2m18s」，点击展开。禁止把原始日志铺成正文。
3. **分区 eyebrow**：右栏每个区块上方都有一行 10px 大写小标题（`RUN 进度` / `成员` / `实时动态` / `合并队列`）。

## 6. 门禁（`scripts/check_ui_density.py`）

- 组件 CSS/内联样式里出现裸 `font-size: <number>px` → FAIL（必须用 `var(--fs-*)`）；
- 组件 CSS 里出现 `padding: 20px` 这类"网页式"大内边距 → WARN（卡片应为 10–12px）；
- 生成的截图必须含 ≥3 种字号、≥4 种状态色、≥6 个卡片边框；否则 FAIL。

## 7. 验收方式

每次 UI 改动必须附：
1. 1440×900 截图；
2. 与 `od-01` 并排的对比图（`docs/design/od/screenshots/compare-*.png`）；
3. §6 门禁输出。

---

## 8. 界面总账（7 张 OD 稿 ↔ 实现 ↔ 验收）

> 规则：**每一张都按 §1–§7 的同一套规范验收**，不允许"主界面精致、配置页随手写"。

| OD 稿 | 界面 | 实现 | 叠加图证据 | 已知偏差 |
|---|---|---|---|---|
| `od-01` | 三栏工作台 | ✅ | `overlay-od01-vs-impl.png` | 左栏缺筛选行与虚线新建按钮；中栏缺压缩分隔行与打回独立卡 |
| `od-02` | 防幻觉态 | ✅ | 待补 | 无结构偏差（健康条/横幅/抽屉已按稿） |
| `od-03` | 双抽屉 + 合并队列 | ✅ | 待补 | 抽屉层级按稿；合并队列卡在右栏而非独立列 |
| `od-04` | 配置中心·模型与 7 档案 | ✅（**结构待重排**） | `compare-od04-config.png` / `overlay-od04-config.png` | 稿是紧凑表格行 + 独立「连接测试」区块；实现是宽松卡片、缺密钥列与测试区块 → 正在按稿重排 |
| `od-05` | 权限矩阵 / 精选扩展 | ✅ | `compare-od05-config.png` | 稿里搜索源/Skills 单独成块，实现合并在扩展页 |
| `od-06` | 首次引导 | ✅ | 中英双版截图 | 无 |
| `od-07` | 进化提案弹窗 | ✅ | `compare-od07-evolution.png` | 稿是 644px 单列 Unified Diff，实现是 880px 双列（已登记 AMENDMENTS） |

**验收硬要求（每张界面）**：
1. 1440×900 截图，`KOVEN_SMOKE=3` 生成；
2. 与对应 `od-0x` 的 50% 叠加图 + 上下并排图；
3. `check_ui_density.py` PASS（字号种类 ≥3、状态色 ≥4、卡片 ≥6）；
4. `check_i18n.py --strict` 与 `check_ui_copy.py` PASS（中英双份）。

**2026-12-03 复核结论**：od-01/02/03/06 结构对齐；od-04 需按稿重排（表格行 + 连接测试区块），
od-05 缺搜索源/Skills 独立块，od-07 单列→双列已登记。**未对齐的一律写在这里，不许含糊说"已对齐"。**

## 9. P4-04b 实测记录（od-01 → 实现）

> 测量方式：Chromium 1440×900 + `docs/design/od/tokens.css`（本地直开时 `views/*.html`
> 的 `tokens.css` 引用少一层 `../`，测量前需补注入），取 `getBoundingClientRect` +
> `getComputedStyle`。

### 9.1 od-01 实测值

| 区块 | 实测 |
|---|---|
| 窗口 / 三栏 | 1440×900；左 272 / 中 794 / 右 372 |
| 分区 eyebrow | 10.5px、`letter-spacing .9px`、padding `0 6px` |
| 项目卡 | 251×53、padding `7px 8px`、圆角 10、gap 9 |
| 项目元信息 | 10.5px、gap 6 |
| 会话卡 | 251×59、padding `8px 9px`、圆角 10；标题 12.5px、副行 10.5px |
| 健康条 | 高 44、padding `0 14px`、gap 8 |
| 对话流 | padding `14px 18px 6px`、gap 14 |
| 用户气泡 | padding `9px 12px`、圆角 `12 12 12 4`、12.5px |
| 工具折叠行 | 640×25、padding `3px 9px`、圆角 7、10.5px |
| 打回块 | 640×54、padding `8px 10px`、圆角 10 |
| 阶段结算卡 | 3 列（完成 / 打回 / 耗时）、圆角 14 |
| 输入区 | 区 padding `9px 14px 12px`；输入框 padding `9px 11px`、圆角 10、高 73；发送 28×28 圆角 8 |

### 9.2 令牌映射（实现侧）

- 字号：`--fs-eyebrow`(10) 元信息/eyebrow · `--fs-meta`(11) 次级 · `--fs-body`(12.5) 正文与卡片标题
  · `--fs-title`(14) markdown 标题 · `--fs-display`(18) 引导标题。**只有这 5 档**。
- 间距：`--sp-1..7`（4/6/8/10/12/16/20）；卡片 `--card-pad`(10/12)、行内卡 `--card-pad-sm`(6/8)。
- 卡片：`--card-r`(10)、`--card-shadow`、`--card-bg` / `--card-bg-sunken`、`--card-gap`(4)。
- 状态：`--st-live/idle/blocked/error/review/done`（左栏会话卡 2px 左色条 + 状态点 + 徽章）。

### 9.3 区块 → 实现位置

| od-01 区块 | 实现 |
|---|---|
| 左栏分区 eyebrow（项目 / 对话） | `.ds-sec-label`（`components/sidebar/*`） |
| 项目卡（名称 + git + 分支 + 计数 + 时间） | `ProjectSwitcher` `.ds-project` |
| 会话卡（状态点/左色条 + 标题 + 分支 + 时间） | `SessionList` `.ds-session-row/.ds-session-item` |
| 消息块（成员 / 我 两种底色） | `TranscriptFeed` `.ds-msg/.ds-msg-body` |
| 工具折叠行「读 6 · 写 3 · 跑 2 · 2m18s」 | `TranscriptFeed` `.ds-toolsum` + `chat/toolSummary.ts` |
| 阶段结算卡（完成 / 打回 / 耗时） | `TranscriptFeed` `.ds-wave-card` + `chat/waves.ts` |
| 输入区（模式 chips + 附件 + 发送，两行） | `Composer` `.ds-composer-modes` + `.ds-input` |
| 右栏 Run 进度 / 成员 / 实时动态 / 合并队列 | `components/team/TeamPanel`（自带 `team.css`） |

### 9.4 仍未对齐（明确列出，不做模糊结论）

1. 左栏缺 od-01 的「新建对话」虚线大按钮与「全部 / 进行中 / 阻塞」筛选行；目前「新建对话」在分区标题右侧。
2. 左栏底部只有一张设置卡；od-01 是 2×2 配置入口网格 + 主题切换。
3. 中栏缺「更早 N 轮已机械压缩为索引」分隔行；缺 `@file` chip 与截图缩略图行（有附件数据时只渲染附件 chip）。
4. 中栏缺琥珀色「verifier 打回」独立卡片：现有数据没有该聚合字段，打回只体现在工具折叠行的 error 状态与阶段结算卡的「打回 N」。
5. 会话卡没有「3/7 cards」任务计数：`swarm_sessions` 无卡计数，只能等后端补字段。
6. 右栏结构由 `TeamPanel`（Overview / 任务板 / 成员 + 合并队列）决定，与 od-01 的 Threads 视图不同；样式在 `team.css`，本卡不触碰。**2026-12-04 已决策保留现状**：差异清单与理由见 `docs/design/AMENDMENTS.md` A-013（`B-A5`）。

## 文案红线（2026-12-03 用户反馈后新增）

用户明确：说明太多、像写给开发者看。所有设置类页面遵守：

1. **每行不加解释句**。行内只放：名称 / 值（掩码）/ 状态 / 证据 chip / 操作按钮。
2. **证据 chip ≤ 12 字**：`412ms`、`尾号 3f8a`、`12 分钟前`，不写成句子。
3. **分组说明最多 1 行、≤ 18 字**，例如「按顺序回退」「只读本机登录」。
4. 机制解释（DPAPI、回环、额度归属）只保留**页面顶部一句**，或收进 `title` 提示，不铺在每行。
5. 禁止出现：`与…同一条记录`、`只读摘要`、`来自最近一次真实探测`、`不中断任务` 这类开发者叙述。


## 10. 切换器与下拉（2026-12-05 定标准）

> 此前这两类控件只在单个组件里手写过一遍：tab 只有 `team.css:1159` 的 `.ds-drawer-tabs`
> （11px 字、gap 2px、无定高），下拉只有 `composer.css:382` 的 `.ds-model-pop`
> （圆角 10 + `--ds-shadow-2`）。同一个「切视图」在两个面板长得不一样。
> 本节数值全部落在 `theme/scale.css` 末尾的 `--tabs-*` / `--seg-*` / `--dd-*`，组件只允许引用令牌。

### 10.1 什么时候用哪种

| 控件 | 切换的是什么 | 数量 | 反例 |
|---|---|---|---|
| **tab 型**（底部 2px 色条） | 同一个对象的不同**视图**：评论 / 运行 / 证据 / 文件 | 2–7，可横滚 | 放进表单行（像输入控件）；给选中项加底色（像分段） |
| **分段型**（外框 + 内嵌块） | 同一个对象的某个**属性取值**，取值互斥：协作 / 只读 / 自动 | 2–4，超 4 用下拉 | 拿它切视图（像筛选条件）；用 pill 圆角 + 阴影（iOS 风格） |
| **下拉** | 枚举 > 4 项，或需要分组 / 搜索 | 不限 | 用它做二选一（多一次点击） |

### 10.2 tab 型

| 项 | 值 | 令牌 |
|---|---|---|
| 条高 | 32 | `--tabs-h` |
| 文字 | 12.5（≈12；阶梯无 12px 档） | `--tabs-fs` |
| 间距 | 20 | `--tabs-gap` |
| 选中 | 底部 2px 色条 + 字重 600 + `--tabs-fg-active` | `--tabs-bar` |
| 底色 / 圆角 | 无 / 无 | — |
| 禁用 | `opacity:.45` | — |

### 10.3 分段型

外框 1px `--ds-border` + 圆角 `--seg-r`(6) + 内衬 `--seg-pad`(2) + 高 `--seg-h`(28)；
选中项 = `--seg-item-bg`(surface-0) 底 + **1px 边** + `--seg-item-r`(4) 圆角 + 600。
**禁止** `box-shadow`、**禁止** `--r-pill`；未选中项保留 1px 透明边以防宽度跳动。

### 10.4 下拉

trigger 28 高 / 1px `--ds-border-strong` / 圆角 6 / open 态边转 `--ds-accent`；
面板 1px `--ds-border` + 圆角 `--dd-r`(10) + `--dd-shadow`(shadow-1) + 内衬 `--dd-pad`(6)；
选项 `--dd-opt-h`(26) 高 / 4px 圆角 / `--dd-gap`(1) 间隙；
选中 = `--ds-accent-soft` 底 + accent 字 + 600 + ✓，hover = `--ds-surface-2`，禁用 `opacity:.5`。
方向：composer 内向上弹，其它位置向下弹，间距 `--dd-offset`(4)。

### 10.5 规格页与门禁

- 看得见的规格页：`docs/design/design-system.html`（单文件离线，截图 `design-system.png`）；
- 门禁：`python scripts/check_design_system.py` —— 页面内嵌的令牌必须与 `tokens.css` / `scale.css`
  逐值一致；页面里不许出现悬空 `var(--x)`、硬编码色值、外部链接。改令牌后必须同跑。
