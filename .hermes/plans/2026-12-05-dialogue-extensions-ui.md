# 规划：对话消息 UI + 扩展中心 UI

日期：2026-12-05 · 状态：**待审批，不动手** · 依据：用户实测截图（12-05 11:23 / 11:48）+ 代码实测

**边界（用户明确）**
- ✅ 可以改：`apps/desktop/**` 的 UI、样式、渲染结构
- ❌ 不碰：`backend/koven/roles/**` 的任何提示词（architect 话术问题另行走方案评审）
- ❌ 不碰：`BoardMessageKind` 枚举（已有 `decision` / `question` / `answer`，够用）
- ⏸ 执行时机：另一个会话（config 接线）收工后

---

## A. 对话消息 UI

### A0. 现状证据

截图（12-05 11:23）：3 轮对话 0 进展、一屏只见 2 条、`#1/#2` 序号、三条都是「1 小时前」、工具行「调用了 1 次工具 · 其他 1」。

| 位置 | 现状 | 问题 |
|---|---|---|
| `TranscriptFeed.tsx:846` | `<span className="ds-msg-seq">#{seq}</span>` | 内部序号给用户看，无意义 |
| `TranscriptFeed.tsx:847` | `timeLabel(turn.created_at)` | 全部渲染成「1 小时前」 |
| `index.css:1788-1800` | `.ds-msg-actions { opacity:0 }` 仍在文档流 | 每张卡底部吃 ~30px |
| `index.css` 消息卡 | padding 偏大、行高 1.6 | 一屏 2 条 |
| `TranscriptFeed.tsx:460-508` | 工具折叠行 `1px dashed` | 看着像未完成的占位框 |
| `toolSummary.ts` | 已有 `web_extract → 提取网页` 等映射 | 但文案出口是「其他 1」 |

### A1. 元信息（P0）

- 删 `#seq`，改为 `角色 · 相对时间`
- 时间分级：`<1h` → `8 分钟前`；`≥1h` → `14:32`；跨天 → `昨天 14:32`
- 同一条消息内只出现一次身份，不重复「你 / 架构师」

**改动**：`TranscriptFeed.tsx:840-848` + `chat/format.ts`（若已有时间函数则扩展它）
**验收**：截图里三条消息不再出现「#1 #2 #3」，时间至少两种表达。

### A2. 密度（P0）

- 正文 `--fs-body`(12.5) / `--lh-body`(1.6→1.5)
- 卡片 padding 收到 `--card-pad`(10/12)
- 正文宽度 680px，卡内左对齐（现在卡满宽、短内容右侧大片空白）
- **超过 3 行折叠**：显示 3 行 + 「展开」，用 CSS `line-clamp` + 一个按钮，不改数据结构
- `.ds-msg-actions` 改 `position:absolute` + 右下角，脱离文档流

**改动**：`index.css` 的 `.ds-msg*` 段 + `TranscriptFeed.tsx:913`
**验收**：1440×900 下中栏可见 ≥6 条消息。

### A3. 工具行文案（P0）

- 折叠行默认 **solid**，只有真空态用 dashed
- 文案从 `其他 1` 改成 `读取 2 · 搜索 1 · 3.4s`：
  - 复用 `chat/toolSummary.ts` 的动词映射
  - 按 `ToolCallView` 分组计数（读/写/跑/搜/其它）
  - 右侧加总耗时
- 展开后仍显示逐条调用

**改动**：`TranscriptFeed.tsx:460-508` + `toolSummary.ts` + `index.css:1681`
**验收**：不再出现「其他 N」；行内至少有 2 个动词 + 1 个耗时。

### A4. 决策卡（P1，复用已有枚举）

后端 `schemas.py:79` 的 `BoardMessageKind` **已有 `decision`**，不需要扩展契约。

- `turn.kind === 'decision'` 时渲染成卡：标题 + 2–3 个选项按钮
- 点按钮 = 发一条回复（走现有 `sendTurn`），不用打字
- 没有 `decision` kind 的消息保持普通文本

**改动**：`TranscriptFeed.tsx` 增加 `kind === 'decision'` 分支 + `index.css` 新增 `.ds-msg-decision`
**风险**：需要确认后端真的会产出 `decision` 消息；不产出时该分支自然不生效，不会报错。
**验收**：手工构造一条 decision turn 的测试用例，点按钮能触发发送。

### A5. 空态（P1）

现在是「说说你的目标，或粘贴一张截图…」一句。改为：
- 一句标题 + 3 个示例目标（可点击填入输入框）
- 示例不超过 18 字

**改动**：`TranscriptFeed.tsx` 空态段 + i18n 新增 4 个 key（中英同改）

### A6. 停止 / 引导（P2，需确认接口）

- 发送后按钮变「停止」，调后端取消（`swarm_service.py:1212` 有 `cancel_session`，需确认 HTTP 端点）
- 运行中显示「引导」输入（复用右侧 `SteerComposer` 已有逻辑）

**改动**：`Composer.tsx` 发送按钮区 + 一行新 API 调用
**前置**：确认 `cancel_session` 的对外路由存在；不存在则本项延后，不做前端假按钮。

---

## B. 扩展中心 UI

### B0. 现状证据

`ExtensionsTab.tsx:271`：

```ts
const initial = Array.from(name.trim())[0] ?? '?'
```

而 `ToolsTab.tsx:101-122` 已有三级兜底：`assets/tools/<id>.png` → `assets/providers/<id>.png` → monogram。
`assets/tools/` 已有 10 个真图（firecrawl/tavily/exa/brave/github/fal/replicate/stability/elevenlabs/hindsight）。

**结论：不是没有 logo，是扩展页自己写死首字母，没复用那条链。**

### B1. 图标规则（设计决策，需拍板）

**规则：图标表达"类别/来源"，个体靠名字。**

| 类型 | 图标 | 兜底 |
|---|---|---|
| 外部厂商（有品牌） | `assets/tools/<catalog_id>.png` → `assets/providers/<catalog_id>.png` | 类型图标 |
| 内置能力（文件/终端/搜索/浏览器/电脑） | 一套线性功能图标（新增 `assets/capabilities/*.svg`） | 类型图标 |
| 技能 / 插件 | 来源图标：内置 / 市场 / 本地 / 团队（4 个） | — |
| 永远不用 | 首字母方块 / 汉字方块 | 禁止 |

**这样做的好处**：新增 100 个技能时，视觉不裂；"没有 logo"成为正常状态，而不是缺陷。

### B2. 行结构（P1）

现在是：`图标 + [名称 + 徽章] + [工具名列表] + 状态 + 开关` 全挤一行。

改为：

```
[28×28 图标]  名称（13.5/600）  [徽章]                    [状态] [开关]
              工具名 · 工具名 · 工具名（11px 灰，单行省略）
```

- 徽章不再和名称挤在同一行基线，改为名称右侧固定 8px
- 描述/工具名独占第二行，`--fs-meta`、`--ds-text-muted`、`text-overflow: ellipsis`
- 行高 56px 保持不变（触控友好）

**改动**：`ExtensionsTab.tsx:262-292` + `extensions.css`

### B3. 分组与布局（P1）

- 现在 6 行后 400px 空白 → 分「可用 6 / 已关闭 21」两组，各带 eyebrow
- 每组内按类别排（文件 / 网络 / 执行 / 其他）
- 或者 2 列网格（≥1200px 时），让 27 项铺满
- 顶部标题「扩展中心 扩展 27 项」→「扩展中心 · 27 项」

**改动**：`ExtensionsTab.tsx` 的分组容器 + `extensions.css`

### B4. 与工具页统一（P1）

- 扩展页复用 `ToolsTab.tsx:101-122` 的 `toolLogoSrc()`，抽到 `settings/toolIcons.ts` 共用
- 删除 `ExtensionsTab.tsx:271` 的 `initial`

**验收**：扩展页 27 项里，有品牌图的显示真图；其余显示类型图标；全页 **0 个汉字方块**。

---

## C. 架构对齐（硬约束）

| 项 | 要求 |
|---|---|
| 改动范围 | 只动 `apps/desktop/src/components/**` + `index.css` + `extensions.css` + `assets/**` |
| 颜色/字号 | 只走 `var(--ds-*)` / `var(--fs-*)` / `var(--sp-*)`，禁止裸 hex / 裸 px 字号 |
| 数据来源 | 组件不直接 `fetch`；沿用 `chatApi.ts` / `api/*` |
| 契约 | 不改 `schemas.py`；`decision` 复用已有枚举 |
| i18n | 新增文案中英同改，只追加不重排 |
| 提示词 | **零改动**（`backend/koven/roles/**` 不碰） |

## D. 分批与验收

| 批次 | 内容 | 预估 | 验收 |
|---|---|---|---|
| **P0** | A1 元信息 / A2 密度 / A3 工具行 | 1 天 | 一屏 ≥6 条；无 `#seq`；工具行含动词+耗时；1440×900 截图 |
| **P1** | A4 决策卡 / A5 空态 / B1-B4 扩展中心 | 1.5 天 | decision 卡点击可发送；扩展页 0 汉字方块；空态 3 示例 |
| **P2** | A6 停止/引导 | 1 天 | 需先确认 `cancel_session` 路由；不存在则不做 |

每批必须附：`typecheck` + 相关 vitest + 一张 1440×900 截图 + `check_ui_density.py` 输出。

## E. 门禁补充（防回归）

本次审计已证明这类问题会反复出现，建议同步补：

1. **className 零命中**：TSX 里 `className="ds-xxx"` 在 CSS 中无对应规则 → FAIL（能拦住 `.ds-btn` 原生按钮）
2. **跨文件同名选择器**：`index.css` 与 `team.css`/`settings.css` 重复定义 → FAIL（能拦住 9 个类被覆盖）
3. **禁止首字母图标**：`Array.from(name)[0]` 作为图标 → FAIL（能拦住本次 B0）
4. `check_ui_density.py` 取消 `components/team/**` 排除 + 修行号漂移

## F. 明确不做

- 不改 architect / 任何角色提示词
- 不新增后端消息类型
- 不重画 OD 设计稿
- 不引入图表库/动画库（动效只用 CSS transition）
- 不在本次改 `AGENTS.md`（合并后单独提交）
