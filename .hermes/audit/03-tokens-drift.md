# 03 · Koven 桌面端设计系统漂移审计（只读）

> 审计对象：`apps/desktop/src`（tokens / scale / themeMode / 7 个 CSS / 全仓 `var(--*)` 引用）
> 审计方式：只读脚本解析 + 源码断言，**未跑 build、未改业务代码、未做 git 写操作**（仅本报告提交到子代理分支）。
> 数据文件：`.hermes/audit/raw.json`（机器可读原始结果）；脚本：`.hermes/audit/analyze.py`。
> 提交基线：`fec7591`（worktree `subagent-sa-2-5930da7b`）。

## TL;DR

1. **色板本身没有漂移**：`docs/design/od/tokens.css` 与 `src/theme/tokens.css` 的 56 个 light 令牌、31 个 dark 令牌**逐值一致，0 处不一致**（脚本 diff）。问题不在颜色值，而在「令牌之上的结构层」。
2. **同一语义有两套并行令牌**：`--st-*`（scale.css，12 个）与 `--ds-working/idle/blocked/danger/done/info`（tokens.css，12 个）并存，共 294 次引用；`working/live`、`idle` 两组**颜色值不同**。卡片/圆角/边框也各有 `--card-*` 与 `--ds-*` 两套。
3. **暗色只覆盖了 `--ds-*` 色板**：light `:root` 75 个令牌，dark 块仅 32 个（两套 dark 块逐值一致）。`--st-*` 12 个状态色**没有任何 dark 版本**，其中 30 处 `--st-*-soft` 在暗色下仍是浅色底；`--role-*-deep` 被当作设置页图标前景，在暗色上对比度仅 **1.6–2.0:1**。
4. **CSS 加载顺序把 `team.css` 的设计覆盖掉了**：`index.css` 在 `main.tsx` 最后 import（第 10 行），而它内部第 1–3 行 `@import tailwindcss/tokens/scale`；组件 CSS 先加载。9 个类名在 `index.css` 与 `team.css` 重复定义（`.ds-roster-tile`、`.ds-section`、`.ds-drawer-*` 等），同权重下 **index.css 胜出**，TeamPanel 实际渲染的是 index.css 里的旧版样式，team.css 中这 9 个类的设计是死代码。
5. **字号体系被压平成 5 档**：设计底稿有 12 种字号（9–17px），`scale.css` 只有 5 个令牌（10/11/12.5/14/18px）；全仓 349 条 `font-size` 中 **277 条（79%）落在 10px/11px**。设计底稿 body 是 13px/1.55，落地是 12.5px/1.5。
6. **动效完全没有令牌**：0 个 `--dur-*` / `--ease-*`；6 个文件里 17 种时长、8 种 easing 硬编码；`prefers-reduced-motion` 只有 4 个局部块，`index.css` 的 4 条 transition 完全不受 reduced-motion 约束。
7. **门禁只覆盖了最表层**：`check_ui_density.py` 只扫 4 个 CSS（**显式排除 team.css**），只查裸 `font-size`、hex、卡片 padding≥20(WARN)。且它把注释整段删除导致行号漂移——`settings.css` 真实 232 行被报成 **206 行（差 26 行）**。
8. **真正绕开令牌的地方在 TSX**：`Composer.tsx:98` 内联 `fontSize: 16`、`borderRadius: '999px'`；`providerIcons.ts` 3 个 provider 兜底 hex。CSS 门禁完全看不到。

---

## 方法与可复现命令

```bash
# 工作目录：.worktrees/subagent-sa-2-5930da7b
python .hermes/audit/analyze.py          # 产出 .hermes/audit/raw.json
python scripts/check_ui_density.py       # 门禁现状
```

核心统计口径：

- 定义：CSS 规则体内 `--x: value;`（已排除 `.ds-cfg-btn--danger:hover` 这类伪类选择器误判，前置字符必须是空白/`{`/`;`）。
- 引用：全部 `*.css` + `*.tsx` + `*.ts` 中的 `var(--x)`，共 **2,777 次**，分布 17 个文件。
- 注释在行号计算时按等量换行替换，因此本报告行号是**源文件真实行号**（与门禁不同）。

---

## 1) 令牌定义 vs 实际使用

### 1.1 规模与分组

| 组 | 唯一令牌 | 说明 |
|---|---:|---|
| `--ds-*` 颜色/阴影/布局 | 47 | 含 3 个 radius、7 个布局尺寸、5 个语义微动效别名 |
| `--role-*` 角色色 | 26 | 7 角色 ×3 + all ×3 + silhouette ×2 |
| 精灵调色板 `--sp-shell/deep/edge/decor/decor2/detail/glint` | 7 | 16 个 `[data-role]` 选择器重复声明 |
| 精灵尺寸 `--sprite-size` | 1 | |
| `--fs-*` 字号 | 5 | |
| `--lh-*` 行高 | 5 | |
| `--sp-*` 间距 | 7 | 4/6/8/10/12/16/20 |
| `--card-*` 卡片 | 11 | |
| `--st-*` 状态色 | 12 | |
| `--r-*` 圆角 | 2 | `--r-xs` 4px、`--r-pill` 999px |
| `--font-*` 字体 | 3 | |
| 其他 | 4 | `--dot-size`、`--row-h`、局部 `--nav-hue`、`--nav-hue-fg` |
| **合计** | **130** | 319 条声明（tokens.css 262 / scale.css 43 / settings.css 12 / team.css 2） |

引用量前列：`--sp-2` 215、`--fs-eyebrow` 187、`--sp-1` 177、`--ds-text-muted` 171、`--ds-border` 131、`--font-mono` 115、`--ds-accent` 101。

### 1.2 死令牌（定义后全仓 0 引用，共 5 个）

| 令牌 | 定义位置 | 备注 |
|---|---|---|
| `--ds-radius-lg` | `theme/tokens.css:90` | 设计底稿的 14px 圆角，落地改用了 `--card-r`(10px)，令牌成孤儿 |
| `--role-silhouette` | `theme/tokens.css:75/137/175` | 明暗各定义一次，但组件只用 `-deep` |
| `--st-done-soft` | `theme/scale.css:64` | 状态色软底唯一 0 引用项（`--ds-done-soft` 有 6 次） |
| `--ds-drawer-safe-top` | `components/team/team.css:16` | 注释称「审计用安全区令牌」，但没有任何样式消费 |
| `--ds-drawer-safe-right` | `components/team/team.css:17` | 同上 |

> 另有 3 个「假死」是脚本过滤掉的伪类选择器误判（`--danger`/`--primary`/`--danger-solid` 来自 `.ds-cfg-btn--danger:hover`），不是真实令牌。

### 1.3 悬空引用（引用了但没定义）

- **产出 CSS 中为 0**。逐文件解析后，所有 `var(--x)` 都能在 tokens.css / scale.css / 局部选择器里找到定义。
- 仅 2 类非真实命中：
  - 模板拼接前缀：`var(--role-${role})`（RolesTab.tsx:76、TeamPanel.tsx:14）、`var(--sp-${part})`（RoleAvatar.tsx:5、spriteData.ts:6）——运行时才拼成完整名，且对应的完整令牌都有定义。
  - 测试内示例：`--x`（tokens.test.ts:5）、`--ds-font-ui`（TeamPanel.snapshot.test.tsx:187，带 fallback）。
- **但防线只覆盖 index.css**：`theme/tokens.test.ts:49` 只断言 `index.css` 的引用可解析；`settings.css` / `team.css` / `extensions.css` / `evolution.css` 新增悬空引用时**没有任何测试会红**。今天没坏，不等于以后不坏。

---

## 2) 同一语义多套变量 / 直写颜色

### 2.1 重复语义令牌（19 个）

| 语义 | 令牌 A（tokens） | 引用 | 令牌 B（scale） | 引用 | 值是否相同 |
|---|---|---:|---|---:|---|
| 卡片底 | `--ds-surface-0` | 60 | `--card-bg` | 25 | 别名 |
| 下沉卡片底 | `--ds-surface-1` | 48 | `--card-bg-sunken` | 13 | 别名 |
| 边框 | `--ds-border` | 131 | `--card-border` | 24 | 别名 |
| 强边框 | `--ds-border-strong` | 53 | `--card-border-strong` | 2 | 别名 |
| 大圆角 | `--ds-radius` 10px | 3 | `--card-r` 10px | 23 | 同值双名 |
| 小圆角 | `--ds-radius-sm` 6px | 41 | `--card-r-sm` 6px | 45 | 同值双名 |
| 紧凑行高 | `--lh-title` | 13 | `--lh-tight` | 14 | 别名 |
| 完成色 | `--ds-done` | 16 | `--st-done` | 8 | 颜色同值（light） |
| 完成软底 | `--ds-done-soft` | 6 | `--st-done-soft` | 0 | 别名（未被使用） |
| 空闲软底 | `--ds-idle-soft` | 1 | `--st-idle-soft` | 3 | 别名 |
| 运行中 | `--ds-working` #059669 | 20 | `--st-live` #16a34a | 27 | **不同值** |
| 空闲 | `--ds-idle` #64748b | 12 | `--st-idle` #94a3b8 | 7 | **不同值** |
| 阻塞 | `--ds-blocked` | 39 | `--st-blocked` | 29 | 同值 |
| 危险 | `--ds-danger` | 20 | `--st-error` | 26 | 同值 |
| 评审 | `--ds-info` | 5 | `--st-review` | 6 | 同值 |
| 运行软底 | `--ds-working-soft` | 9 | `--st-live-soft` | 10 | 不同语法 |
| 阻塞软底 | `--ds-blocked-soft` | 15 | `--st-blocked-soft` | 11 | 不同语法 |
| 危险软底 | `--ds-danger-soft` | 8 | `--st-error-soft` | 10 | 不同语法 |
| 评审软底 | `--ds-info-soft` | 2 | `--st-review-soft` | 4 | 不同语法 |

状态两套合计 **294 次引用**（ds 153 / st 141），不是「少数遗留」。

### 2.2 两套令牌按文件分裂（引用次数）

| 文件 | `card-*` | `ds-radius/r-*` | `st-*` | `ds-status` |
|---|---:|---:|---:|---:|
| index.css | 104 | 35 | 49 | 37 |
| team.css | 11 | 37 | **0** | **88** |
| settings.css | 51 | 17 | 67 | 13 |
| evolution.css | 2 | 11 | 12 | 6 |
| extensions.css | 2 | 2 | 10 | 0 |

→ team.css 只认 `ds-status`，settings/index 主要认 `st-*`；圆角也按文件分裂（index 用 `card-*`、team/evolution 用 `ds-radius-*`）。改一处令牌无法全局生效，正是「同一产品两种观感」的机制。

### 2.3 直接写颜色（绕开令牌）

| 文件 | hex | rgb/rgba | color-mix | hsl | 备注 |
|---|---:|---:|---:|---:|---|
| index.css | 0 | 0 | 22 | 0 | 全部基于 `var(--*)` 混合 |
| settings.css | 0 | 0 | 2 | 0 | |
| team.css | 0 | 0 | 0 | 0 | |
| evolution.css | 0 | 0 | 2 | 0 | |
| extensions.css | 0 | 0 | 0 | 0 | |
| theme/scale.css | **5** | **5** | 0 | 0 | 5 个 `--st-*` 基色 + 4 个软底 rgb + `--card-shadow` |
| theme/tokens.css | 223 | 12 | 0 | 0 | 调色板事实源，合理 |
| **TSX（非测试）** | **3** | 0 | 0 | 0 | `providerIcons.ts:38-40` 的 provider 兜底主色 |

组件 CSS 的颜色纪律确实做到了「零 hex / 零 rgb」；但 **scale.css 把状态色写死成了只适用于 light 的值**，而它被门禁排除，所以这条最容易漂移的链路没有检查。TSX 里还有内联字号/圆角：

- `components/chat/Composer.tsx:92-99`：`fontSize: 16`（98 行）、`borderRadius: '999px'`（96 行）（应走 `--fs-*` / `--r-pill`）。
- `components/settings/ProviderLogo.tsx:44`：`fontSize: Math.max(9, Math.round(size * 0.42))` 计算值。

---

## 3) 暗色模式

### 3.1 切换机制

- `themeStore` 读取 `localStorage['ds.theme']`（`system|light|dark`），`applyResolvedTheme()` **始终写显式 `data-theme="light|dark"`** 并同步 `color-scheme`（themeMode.ts:86-95）。
- `tokens.css` 有三段：`:root`（light）、`@media (prefers-color-scheme: dark) :root:not([data-theme="light"])`、`[data-theme="dark"]`。由于 JS 首帧前就写入显式值，媒体查询段实际只在无 JS 的极短窗口生效。
- 选择器不存在 `[data-theme]` 之外的组件级暗色覆盖（`grep data-theme` 仅 tokens.css 命中）。

### 3.2 覆盖数量

| 块 | 令牌数 |
|---|---:|
| `:root`（light） | 75 |
| `@media (prefers-color-scheme: dark)` | 32 |
| `[data-theme="dark"]` | 32 |
| 两个 dark 块 | **集合与值完全一致（0 diff）** |

43 个 light 令牌未在 dark 重声明，构成：
- 24 个 `--role-*` 身份色（`--role-silhouette{,-deep}` 两个例外已有 dark 值，见 3.3 的用法问题）；
- 5 个别名（`--ds-beam/ring/cursor/warn/done-fg`，随主题变量解析，安全）；
- 14 个纯几何/字体令牌：`--font-*` 3、圆角 4（`--ds-radius` / `-sm` / `-lg` + `--r-xs`）、布局 7（titlebar 高/窗口控件宽/z/左宽/右宽/右最小宽/中最小宽）；
- 合计 24 + 5 + 14 = 43。

**结论：`--ds-*` 的 30 个具体颜色全部有暗色值；真正缺暗色的是 `scale.css` 的 12 个 `--st-*`。**

### 3.3 不随主题变的颜色（实测）

1. `--st-*` 全部 12 个只在 `scale.css :root` 定义，无任何 dark 覆盖，共 141 次引用。
2. 其中 **30 处是 `--st-*-soft` 作为背景**（live-soft 8、blocked-soft 8、error-soft 8、review-soft 3、idle-soft 3），暗色下仍是 `#d9f4e7/#fdf0d9/#fde4e4/#e0eaff/#e9edf3` 浅色块——暗色界面里会出现亮色 chip。
3. `settings.css:340-347` 把 `--role-*-deep` 用作设置页图标前景（`--nav-hue-fg`），这些深色是给浅底设计的，暗色下对比度：

| 前景 | 暗色底 `#111722` 对比度 | 判定 |
|---|---:|---|
| `--role-backend-deep` #4c1d95 | **1.64:1** | 几乎不可见 |
| `--role-researcher-deep` #0c4a6e | **1.90:1** | 不可见 |
| `--role-architect-deep` #78350f | **1.98:1** | 不可见 |
| `--st-error` #dc2626 | 3.72:1 | 小字不达 AA |
| `--st-review` #2563eb | 3.47:1 | 不达 AA |
| 状态色在各自浅色 soft 底上 | 2.18–4.28:1 | 多数不达 AA |

4. `providerIcons.ts` 的 3 个 hex 兜底色不随主题调整。

---

## 4) 字号 / 间距违规

### 4.1 字号

- 全仓 `font-size` 声明 **349 条**（index 122 / settings 113 / team 73 / evolution 30 / extensions 8 / tokens 3）；门禁只看到其中 273 条。
- 裸值 **4 条**：
  - `components/settings/settings.css:232` `font-size: 11px` —— 唯一真实组件违规（注释掉的 `--fs-meta` 本应使用）。
  - `theme/tokens.css:573/574/599` 精灵 `9px/12px/9px` —— 动效内部尺寸，可接受但属例外。
- `var(--fs-*)` 全部指向 scale.css 已定义的 5 个令牌，**不存在自造字号变量**（`fs_fake = []`）。
- TSX 内联字号 2 处：`Composer.tsx:98` 16px、`ProviderLogo.tsx:44` 计算值（见 2.3）。
- 结构性问题：设计底稿 **12 种字号**（`9, 9.5, 10, 10.5, 11, 11.5, 12, 12.5, 12.8, 13, 15, 17`），落地只剩 5 档；使用分布 `--fs-eyebrow`(10px) 187、`--fs-meta`(11px) 90、`--fs-body`(12.5) 61、`--fs-title`(14) 6、`--fs-display`(18) 5 → **79% 的声明是 10/11px**。设计稿里 13px 正文变成 12.5，10.5/11.5 的层级差被抹平成 10/11。

### 4.2 padding / height 裸 px（>16px）

筛选规则：`padding* | height | min-height | max-height` 的值含 >16px 的裸 px（不含 `var()`/`calc()` 内的非 px）。共 **64 条**：padding 4 条、height 系 60 条（按文件：index 27、settings 20、team 8、evolution 4、extensions 4、tokens 1）。

4 条 padding 违规（真正的留白漂移）：

| 位置 | 值 | 选择器 |
|---|---|---|
| `index.css:409` | `24px` | `.ds-center-body` |
| `index.css:1532` | `6px 0 0 26px` | `.ds-stale-diff` |
| `components/team/team.css:230` | `var(--sp-4) var(--sp-5) 18px` | `.ds-team-scroll` |
| `components/team/team.css:503` | `22px 18px` | `.ds-team-empty` |

height 系中值得注意的是「同一控件高度三种值」：`--row-h` 定义为 30px 却只在 settings.css 用 5 次，而 index/team/settings 里大量出现 28/32/56px 的裸高度（`.ds-settings__search:28`、`.ds-cfg-table__head:32`、`.ds-extx-row:56`、`.ds-cfg-configrow__main:56`）。另有 3 个装饰性大高度：`.ds-onb-glow-a:660`、`.ds-onb-glow-b:560`、`.ds-evo max-height: calc(100vh - 108px)`。

完整 64 条清单见附录 A。

---

## 5) CSS 加载顺序与覆盖

### 5.1 import 链（均为静态 import，启动即加载）

| CSS | 由谁 import | 行号 |
|---|---|---|
| `index.css`（内部第 1–3 行再 `@import` tailwindcss / tokens.css / scale.css） | `main.tsx` | 10（`App` 4、`SettingsDialog` 6 之后） |
| `evolution.css` | `EvolutionDialog.tsx` | 35 ← `TitleBar.tsx:22` ← `App.tsx:14` |
| `team.css` | `TeamPanel.tsx` | 63 ← `App.tsx:55` |
| `settings.css` | `SettingsDialog.tsx` | 38 ← `main.tsx:6` |
| `extensions.css` | `ExtensionsTab.tsx` | 45 ← `SettingsDialog.tsx:22` |

ESM 求值顺序：`App` 子树（evolution → team）→ `SettingsDialog` 子树（settings → extensions）→ **index.css 最后**。index.css 是唯一带 `@import "tailwindcss"` 的文件，tokens/scale 也随它最后注入。**同权重规则 index.css 必胜**（生产构建未跑，Vite 通常保持同一模块序；如需 100% 确认应由父会话跑一次构建读产物顺序）。

### 5.2 跨文件重复选择器（9 个，全部是 index.css 胜出）

| 选择器 | index.css | team.css | 差异要点 |
|---|---:|---:|---|
| `.ds-roster-tile` | 926 | 339 | index：`background: surface-1`、无 cursor；team：`surface-0` + `box-shadow` + `cursor:pointer` + `border: card-border` + 不同 padding → **team 版全部失效** |
| `.ds-roster` | 920 | 333（+1602 响应式） | gap 6px vs `--sp-2`(6px)，恰好等价；team 的 1602 行响应式覆盖部分生效 |
| `.ds-roster-name` | 937 | 373 | index 加 `font-family: mono` + color；team 的 line-height/nowrap 失效 |
| `.ds-section` | 905 | 239 | index 是完整卡片（padding/border/radius/bg/shadow）；team 只想 `flex column` → **TeamPanel 每节被套上卡片外壳** |
| `.ds-sec-label` | 270 | 245 | index：`--fs-eyebrow` 10px + muted + space-between；team：`--fs-meta` 11px + secondary → team 版失效 |
| `.ds-sec-label b` | 284 | 267 | 同上，index 胜 |
| `.ds-drawer-head` | 2127 | 1193 | index padding 12/14px；team padding 8px → **抽屉头部实际是 12/14** |
| `.ds-drawer-title` | 2138 | 1202 | index `display:block; fs-body; 700`；team 想要的 flex/min-width 失效 |
| `.ds-drawer-body` | 2150 | 1263 | index padding `10px 14px 16px`；team `9px` → 实际取 index |

这些类并非无人使用：`.ds-roster*` 在 `TeamPanel.tsx`，`.ds-drawer-*` 在 `TeamDrawers.tsx` / `MemoryInspectorDrawer.tsx`，`.ds-sec-label` 在 7 个组件里。**index.css 里其实复制了 TeamPanel 的一组核心旧样式**（`index.css:926` 的 `.ds-roster-tile` body 与设计底稿 `docs/design/od/tokens.css:241` 几乎逐字一致），team.css 是后改的设计稿却永远被压住——这是「UI 后来没按设计稿走」最直接的一处机制。

### 5.3 同文件重复选择器

- 跨文件重复 9 个（上表）。
- 同文件重复 **65 个选择器**，经抽查绝大多数是响应式/状态覆盖（如 `.ds-pane-center` 3 次、`.ds-settings__tab[data-nav-hue=…]` 基础色 + 前景色各一次），属正常用法；但 `team.css` 的 `.ds-roster`(333/1602) 与 `.ds-board-column`(677/1603) 说明同文件内也已有两套布局逻辑。
- 全仓 `!important` 仅 tokens.css 3 处（reduced-motion），组件 0 处——级联本身没有靠 `!important` 打架，问题纯粹是**同名类跨文件双写**。

---

## 6) 动效体系

### 6.1 分布

| 文件 | `@keyframes` | `animation:` | `transition:` |
|---|---:|---:|---:|
| theme/tokens.css（精灵 8 种 activity） | 11 | 12 | 1 |
| settings.css | 2 | 4 | 6 |
| team.css | 2 | 3 | 1 |
| index.css | 0 | 0 | 4 |
| evolution.css | 0 | 0 | 0 |
| extensions.css | 0 | 0 | 0 |
| **合计** | **15** | **19** | **12** |

### 6.2 令牌化程度：0

- 定义中 **0 个** `--dur-*` / `--duration-*` / `--ease-*` / `--motion-*`；引用中 0 次。
- 实际写死的时长共 **17 种**：`120ms`、`150ms`、`160ms`、`180ms`、`0.15s`、`0.18s`、`0.5s`、`0.9s`、`1s`、`1.2s`、`1.4s`、`1.6s`、`1.8s`、`2s`、`2.4s`、`2.6s`、`3.2s`。
- easing 共 **8 种**：`ease`、`ease-out`、`ease-in-out`、`linear`、`steps(1, end)`、`cubic-bezier(0.4,0,0.6,1)`、`cubic-bezier(0.2,0.8,0.3,1)`、`cubic-bezier(0.2,0.9,0.3,1.4)`（另有设计底稿的 ring-pulse 未落地）。
- 连「120ms 的按钮过渡」也是 4 份复制（index.css:784/1732/1794/2083），改节奏必须逐处改。

### 6.3 reduced-motion

- 4 个块：tokens.css:623（覆盖全部精灵）、settings.css:1916/2975（只覆盖 2 个 skeleton/pulse 动画）、team.css:1606（覆盖 2 个卡片动画 + roster/activity transition）。
- **未覆盖**：index.css 的 4 条 transition、settings.css 的 6 条 transition、team.css 的 1 条（除 roster 外）、evolution/extensions 无动效但无全局兜底。没有 `*, *::before, *::after` 级别的统一关闭规则。

---

## 7) 门禁缺口

### 7.1 `scripts/check_ui_density.py` 实际检查什么

读源码（137 行）确认：

1. **扫描范围**：`src/index.css` + `src/components/**/*.css`，**显式跳过 `components/team/**`**（第 56-60 行，注释「另一张卡负责」），`theme/*.css` 排除。→ 每次只扫 **4 个文件**（index/settings/extensions/evolution）。
2. **FAIL**：裸 `font-size: <n>px`（除 `inherit/initial/unset/1rem/0`）；硬编码 hex。
3. **WARN**：仅 12 个 `CARD_SELECTORS` 的 padding 分量 ≥20px。
4. **阈值 FAIL**：字号种类 <3、status 令牌 <4、卡片规则 <6。
5. 打印统计。

当前实跑：`FAIL [bare-font-size] settings.css:206`（真实 232）；字号 5 种；卡片 54 条；font-size 声明 273。

### 7.2 漏掉的维度（有实例）

| 漏洞 | 现有实例 |
|---|---|
| 整个 `team.css` 不扫 | `.ds-team-empty padding:22px 18px`、`gap:6px`、54px 裸高；以及 9 个跨文件重复类 |
| 不查 `rgb()/rgba()/color-mix()/命名色` | scale.css 5 个 hex + 5 个 rgb 状态值；TSX 3 个 provider hex |
| 不查 padding/height 裸 px（只查 card 且仅 WARN） | 64 条 >16px；`.ds-center-body padding:24px` 不在卡片名单 |
| 不查暗色覆盖 | `--st-*` 12 个无 dark；role-deep 前景对比度 1.64:1 |
| 不查悬空引用（只靠 tokens.test 的 index.css） | settings/team/extensions/evolution 无防线 |
| 不查重复选择器/多套令牌 | 9 个跨文件重复；`--card-*` vs `--ds-*` 双写 |
| 不查动效令牌 / reduced-motion | 17 时长、9 easing、0 令牌 |
| 不查 TSX 内联样式 | `Composer.tsx` fontSize 16 / 999px |
| 行号不可信 | `strip_comments` 用空串替换注释，删掉换行；232→206（漂移 26 行） |

### 7.3 建议新增的 5 条检查

1. **`check_css_token_refs.py`**：解析全部 CSS + TSX 内联 `var(--*)`，与 tokens/scale/局部定义求差；悬空即 FAIL。把 `tokens.test.ts:49` 的现有逻辑从 index.css 扩到全 `src`（含 team）即可，成本最低。
2. **`check_theme_parity.py`**：`:root` 里每个颜色令牌必须出现在 `[data-theme="dark"]`，白名单仅允许「身份色/别名/几何」；`--st-*` 这类新增状态色若没有 dark 版本直接 FAIL（或强制写成 `var(--ds-*)` 别名）。
3. **`check_selector_ownership.py`**：同一类名在 >1 个 CSS 文件定义即 FAIL（可用注释白名单豁免）。当前 9 个重复会立刻变红，直接锁死 index.css/team.css 互相覆盖。
4. **`check_motion.py`**：`transition/animation` 的时长与 easing 必须走 `var(--dur-*)` / `var(--ease-*)`（先在 scale.css 定义 3 档时长 + 2 档曲线）；并断言每个 `@keyframes` 都有 reduced-motion 关闭路径。
5. **`check_geometry.py`**：padding/height/min-height 的裸 px 超过 16 且不在「控件尺寸白名单」内即 FAIL；同时扫 TSX 的 `fontSize/borderRadius/padding` 字面量。

另修 1 个 bug：`strip_comments` 改成按注释内换行数补 `\n`，否则所有 FAIL 行号都指错位置。

---

## 附录 A：padding/height 裸 px >16px 全量清单（64 条）

| 位置 | 属性 | 值 | 选择器 |
|---|---|---|---|
| `components/evolution/evolution.css:16` | `max-height` | `calc(100vh - 108px)` | `.ds-evo` |
| `components/evolution/evolution.css:140` | `height` | `20px` | `.ds-evo__pager-btn` |
| `components/evolution/evolution.css:339` | `height` | `19px` | `.evo-diff__grid` |
| `components/evolution/evolution.css:351` | `min-height` | `19px` | `.evo-diff__cell` |
| `components/settings/extensions.css:63` | `height` | `56px` | `.ds-extx-row` |
| `components/settings/extensions.css:82` | `height` | `20px` | `.ds-extx-row__icon` |
| `components/settings/extensions.css:160` | `height` | `18px` | `.ds-extx-chip` |
| `components/settings/extensions.css:282` | `min-height` | `56px` | `.ds-extx-row` |
| `components/settings/settings.css:176` | `height` | `28px` | `.ds-settings__search` |
| `components/settings/settings.css:355` | `height` | `20px` | `.ds-settings__tab-icon` |
| `components/settings/settings.css:902` | `max-height` | `74px` | `.ds-cfg-import-items` |
| `components/settings/settings.css:1118` | `min-height` | `22px` | `.ds-role-card__instructions textarea` |
| `components/settings/settings.css:1119` | `height` | `22px` | `.ds-role-card__instructions textarea` |
| `components/settings/settings.css:1230` | `height` | `20px` | `.ds-mx-cell` |
| `components/settings/settings.css:1735` | `height` | `32px` | `.ds-cfg-table--providers .ds-cfg-table__head` |
| `components/settings/settings.css:1736` | `min-height` | `32px` | 同上 |
| `components/settings/settings.css:1747` | `height` | `56px` | `.ds-cfg-table--providers .ds-cfg-table__row` |
| `components/settings/settings.css:1748` | `min-height` | `56px` | 同上 |
| `components/settings/settings.css:1851` | `height` | `28px` | `.ds-cfg-table--providers .ds-cfg-btn…` |
| `components/settings/settings.css:1860` | `height` | `18px` | `.ds-cfg-table--providers .ds-cfg-chip` |
| `components/settings/settings.css:2626` | `max-height` | `240px` | `.ds-cfg-memory__preview` |
| `components/settings/settings.css:2703` | `height` | `56px` | `.ds-cfg-configrow__main` |
| `components/settings/settings.css:2763` | `height` | `28px` | `.ds-cfg-chat__num` |
| `components/settings/settings.css:2812` | `height` | `28px` | `.ds-cfg-chat__switch` |
| `components/settings/settings.css:2824` | `height` | `18px` | `.ds-cfg-chat__switch-track` |
| `components/settings/settings.css:2873` | `height` | `20px` | `.ds-cfg-chat__adv-toggle` |
| `components/settings/settings.css:2937` | `height` | `28px` | `.ds-cfg-config__select` |
| `components/settings/settings.css:2962` | `height` | `18px` | `.ds-cfg-skel--control` |
| `components/team/team.css:230` | `padding` | `var(--sp-4) var(--sp-5) 18px` | `.ds-team-scroll` |
| `components/team/team.css:406` | `max-height` | `320px` | `.ds-activity` |
| `components/team/team.css:502` | `min-height` | `160px` | `.ds-team-empty` |
| `components/team/team.css:503` | `padding` | `22px 18px` | `.ds-team-empty` |
| `components/team/team.css:723` | `min-height` | `54px` | `.ds-board-column-body` |
| `components/team/team.css:1044` | `height` | `24px` | `.ds-team-btn--icon` |
| `components/team/team.css:1104` | `height` | `42px` | `.ds-steer-attachment` |
| `components/team/team.css:1335` | `height` | `54px` | `.ds-comment-attachment img` |
| `index.css:95` | `height` | `18px` | `.ds-tb-logo` |
| `index.css:314` | `height` | `24px` | `.ds-project-icon` |
| `index.css:382` | `height` | `26px` | `.ds-add-project` |
| `index.css:409` | `padding` | `24px` | `.ds-center-body` |
| `index.css:604` | `height` | `44px` | `.ds-healthbar` |
| `index.css:819` | `min-height` | `52px` | `.ds-input` |
| `index.css:849` | `height` | `28px` | `.ds-send` |
| `index.css:1379` | `height` | `22px` | `.ds-icon-btn` |
| `index.css:1478` | `height` | `18px` | `.ds-stale-icon` |
| `index.css:1532` | `padding` | `6px 0 0 26px` | `.ds-stale-diff` |
| `index.css:1777` | `max-height` | `220px` | `.ds-tool-json` |
| `index.css:2289` | `min-height` | `24px` | `.ds-composer-modes` |
| `index.css:2348` | `min-height` | `52px` | `.ds-input-drop` |
| `index.css:2354` | `min-height` | `34px` | `.ds-input-area` |
| `index.css:2355` | `max-height` | `160px` | `.ds-input-area` |
| `index.css:2389` | `height` | `24px` | `.ds-draft-thumb` |
| `index.css:2399` | `height` | `24px` | `.ds-draft-fallback` |
| `index.css:2493` | `height` | `660px` | `.ds-onb-glow-a` |
| `index.css:2501` | `height` | `560px` | `.ds-onb-glow-b` |
| `index.css:2584` | `height` | `44px` | `.ds-onb-mark` |
| `index.css:2652` | `height` | `22px` | `.ds-onb-num` |
| `index.css:2748` | `height` | `26px` | `.ds-onb-pick` |
| `index.css:2772` | `height` | `26px` | `.ds-onb-quiet` |
| `index.css:2856` | `height` | `32px` | `.ds-attachment-thumb` |
| `index.css:2872` | `height` | `32px` | `.ds-attachment-thumb-img` |
| `index.css:2901` | `height` | `32px` | `.ds-attachment-preview-close` |
| `index.css:2924` | `max-height` | `220px` | `.ds-mention-menu` |
| `theme/tokens.css:559` | `height` | `22px` | `.sp-zzz` |

## 附录 B：与设计底稿的令牌 diff

```
design :root 56 / app :root 75 / shared 56 / value mismatch 0
app-only 19：--ds-beam/--ds-cursor/--ds-done-fg/--ds-ring/--ds-scrim/--ds-warn/
  --ds-window-controls-w/--ds-z-titlebar/--r-xs + 7 个 --role-*-deep + --role-all{,-soft,-deep}
dark: shared 31 / mismatch 0；app-only --ds-scrim
```

→ **调色板忠实于设计底稿；漂移发生在 `scale.css`（设计稿没有这一层）、双套语义令牌、暗色只覆盖一半、以及 index.css/team.css 的级联覆盖。**

## 限制

- 未跑 `npm run build`（按仓库纪律本地不构建），因此生产 CSS 的最终拼接顺序为**基于 ESM/Vite 的推断**；开发态顺序由 import 图确定（index.css 最后）。
- 未做浏览器渲染截图比对；对比度按 WCAG 公式对令牌值计算，未考虑叠层透明度（`color-mix` 结果）。
- 行号基于当前 worktree 文件；与主仓若有未合并改动会偏移。
