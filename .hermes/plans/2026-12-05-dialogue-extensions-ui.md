# 规划：对话消息 UI + 扩展中心 UI + 会话用量状态

日期：2026-12-05（rev3，一致性审查后重构分批）· 状态：**待审批，不动手**

## 0. 这份计划怎么读（防冲突规则）

1. **本文件是执行唯一事实源**。`.hermes/audit/2026-12-05-ui-audit.md` 与 `docs/ui-feedback.md` 是诊断输入，不再单独排期。
2. **审计报告 P0 的 5 条已并入本文件**（对照见 §H），不重复执行。
3. **一个组件只在一个批次里改**：Composer 的全部改动集中在批次 2；团队面板集中在批次 1；设置/扩展集中在批次 3。
4. **需要后端的项标 `[后端]`**，不在前端批次里假装完成。
5. 编号固定为 A–J，新增内容用子编号（如 A7），不重排已有编号。

**边界（用户明确）**
- ✅ 可以改：`apps/desktop/**` 的 UI、样式、渲染结构
- ❌ 不碰：`backend/koven/roles/**` 的任何提示词（architect 话术另行走方案评审）
- ❌ 不碰：`BoardMessageKind` 枚举（已有 `decision` / `question` / `answer`，够用）
- `[后端]` 项（presence / last_active_at）由后端子代理另开，不在本文件的前端批次内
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

### A1. 元信息（批次1）

- 删 `#seq`，改为 `角色 · 相对时间`
- 时间分级：`<1h` → `8 分钟前`；`≥1h` → `14:32`；跨天 → `昨天 14:32`
- 同一条消息内只出现一次身份，不重复「你 / 架构师」

**改动**：`TranscriptFeed.tsx:840-848` + `chat/format.ts`（若已有时间函数则扩展它）
**验收**：截图里三条消息不再出现「#1 #2 #3」，时间至少两种表达。

### A2. 密度（批次1）

- 正文 `--fs-body`(12.5) / `--lh-body`(1.6→1.5)
- 卡片 padding 收到 `--card-pad`(10/12)
- 正文宽度 680px，卡内左对齐（现在卡满宽、短内容右侧大片空白）
- **超过 3 行折叠**：显示 3 行 + 「展开」，用 CSS `line-clamp` + 一个按钮，不改数据结构
- `.ds-msg-actions` 改 `position:absolute` + 右下角，脱离文档流

**改动**：`index.css` 的 `.ds-msg*` 段 + `TranscriptFeed.tsx:913`
**验收**：1440×900 下中栏可见 ≥6 条消息。

### A3. 工具行文案（批次1）

- 折叠行默认 **solid**，只有真空态用 dashed
- 文案从 `其他 1` 改成 `读取 2 · 搜索 1 · 3.4s`：
  - 复用 `chat/toolSummary.ts` 的动词映射
  - 按 `ToolCallView` 分组计数（读/写/跑/搜/其它）
  - 右侧加总耗时
- 展开后仍显示逐条调用

**改动**：`TranscriptFeed.tsx:460-508` + `toolSummary.ts` + `index.css:1681`
**验收**：不再出现「其他 N」；行内至少有 2 个动词 + 1 个耗时。

### A4. 决策卡（批次1，复用已有枚举）

后端 `schemas.py:79` 的 `BoardMessageKind` **已有 `decision`**，不需要扩展契约。

- `turn.kind === 'decision'` 时渲染成卡：标题 + 2–3 个选项按钮
- 点按钮 = 发一条回复（走现有 `sendTurn`），不用打字
- 没有 `decision` kind 的消息保持普通文本

**改动**：`TranscriptFeed.tsx` 增加 `kind === 'decision'` 分支 + `index.css` 新增 `.ds-msg-decision`
**风险**：需要确认后端真的会产出 `decision` 消息；不产出时该分支自然不生效，不会报错。
**验收**：手工构造一条 decision turn 的测试用例，点按钮能触发发送。

### A5. 空态（批次1）

现在是「说说你的目标，或粘贴一张截图…」一句。改为：
- 一句标题 + 3 个示例目标（可点击填入输入框）
- 示例不超过 18 字

**改动**：`TranscriptFeed.tsx` 空态段 + i18n 新增 4 个 key（中英同改）

### A6. 停止 / 引导（批次2，需确认接口）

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

### B2. 行结构（批次3）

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

### B3. 分组与布局（批次3，二选一：走分组）

- 6 行后 400px 空白 → 分「可用 / 已关闭」两组，各带 eyebrow
- 每组内按类别排（文件 / 网络 / 执行 / 其他）
- **不做 2 列网格**（与 56px 行高、单行省略冲突，且会让状态列对不齐）
- 顶部标题「扩展中心 扩展 27 项」→「扩展中心 · 27 项」

**改动**：`ExtensionsTab.tsx` 的分组容器 + `extensions.css`

### B4. 与工具页统一（批次3）

- 扩展页复用 `ToolsTab.tsx:101-122` 的 `toolLogoSrc()`，抽到 `settings/toolIcons.ts` 共用
- 删除 `ExtensionsTab.tsx:271` 的 `initial`

**验收**：扩展页 27 项里，有品牌图的显示真图；其余显示类型图标；全页 **0 个汉字方块**。

---

## C. 会话用量（usage API）→ 输入框状态行

### C0. 后端已就绪，前端只有 `/usage` 的一行文本

| 事实 | 证据 |
|---|---|
| 路由已注册 | `api/app.py:41,108` → `api/session_usage.py:112` `GET /sessions/{session_id}/usage` |
| **是当前会话数据** | `core/db.py:2614` `WHERE session_id = ?`；`core/session_usage.py:129` `require_session_id(sid)` |
| 只取成功行 | `db.py:2595-2603`，`error_code=''` 才参与，失败不参与 |
| HEAD 比给的契约新 | `8c25ee7` 新增 `context.baseline`（`estimated`/`usage`）与 `context.anchored_at_seq` |

**结论：后端有数据；前端只有 `/usage` 命令（`slash.ts:413`）把它打成一行文本，没有常驻状态行、没有可视化。**

### C1. 契约（以 HEAD `8c25ee7` 为准）

```jsonc
{
  "context": {
    "used_tokens": 343000, "window": 1000000, "ratio": 0.343,
    "baseline": "usage",        // estimated → UI 加 ~
    "anchored_at_seq": 42       // 仅 baseline=usage 时有值
  },
  "cache": { "prompt_tokens": 12000, "cached_tokens": 12000, "hit_ratio": 1.0 },
  "speed": { "completion_tokens": 640, "latency_ms": 10000, "tokens_per_second": 64.0 },
  "model": { "provider": "nous", "model": "…" },
  "updated_at": "2026-12-05T12:30:00+08:00",
  "sources": { "window": "model_catalog", "usage": "llm_requests" }
}
```

### C2. 渲染规则（null 一律显示"未知"，**不补 0**）

| 后端 | UI |
|---|---|
| `used_tokens=null`（还没 turn） | 不渲染上下文段（整条隐藏），不显示 `0/0` |
| `window=null` + `sources.window=unavailable` | `上下文 未知`（不加分母、不猜窗口） |
| `baseline=estimated` | `~335k / 1M`（波浪号前缀） |
| `hit_ratio=null` | 不显示缓存段（不是 `0%`） |
| `hit_ratio=0.0`（prompt>0 但 cached=0） | `缓存 0%`（真 0，如实显示） |
| `tokens_per_second=null` | 不显示速度段 |
| 全部 null（新会话） | 整条状态行隐藏 |
| `updated_at=null` | 不显示"更新于" |

### C3. 落点与刷新

- **新增** `apps/desktop/src/api/sessionUsage.ts`（组件不直接 fetch，遵守前端分层）
- Query key：`['session', sessionId, 'usage']`，`staleTime: 0`
- 刷新时机：turn 完成事件 / 切换会话 / 手动点开详情；**不轮询**
- 404 `SESSION_NOT_FOUND` → 静默隐藏；limit 前端固定 50，不暴露控件

### C4. 展示位置

1. **输入框下方状态行**（主入口）：`模型名 · 上下文 335k/1M (32%) · 缓存 100% · 64 t/s`
   - **模型名取 Composer 当前选择**（即时、可能还没调用过），不取 `usage.model`
   - `usage.model` 只在详情弹层显示为「上次调用」
2. **点状态行 → 详情弹层**：prompt/cached 明细、completion/latency、model、updated_at、来源
3. 窗口未知时：`上下文 未知`，详情里注明「模型窗口不在目录中」
4. 该弹层与 E3 的 `/usage` 共用同一个组件，不重复实现

**明确不做**：缓存 TTL（「缓存有效 · 21m」）——后端无可靠数据源，前端不编。

---

## D. 输入框重设计（参考 Hermes 的模型弹层）

### D0. 现状（截图 12-05 11:23）

底部两行控件：`模型 [小米 MiMo] [m00-v2.6-flash] 思考 [低][中][高] ... 中/英`。问题：

- 两个下拉框并排，用户分不清 provider vs model
- 三个「思考」档位常驻，占一行高度
- 语言切换常驻输入区（应该在设置）
- 输入区总高 ~120px，挤掉消息区
- 模型弹层没有分组/倍率/价格，选项平铺

### D1. 目标结构

```
┌──────────────────────────────────────────────┐
│ [+]  说说你的目标…                    [↑ 发送] │   ← 1–8 行自适应
├──────────────────────────────────────────────┤
│ 小米 MiMo · 上下文 335k/1M (32%) · 缓存 100% · 64 t/s │   ← 状态行，可点
└──────────────────────────────────────────────┘
```

- 输入区折叠态总高 **≤96px**
- 模型选择收成一个按钮（显示当前模型），点开浮层
- 思考档位、语言切换移入弹层/设置

### D2. 模型弹层（按 Hermes 截图结构）

- 分组：`推荐` / `其他模型`
- 每行：模型名 + 右侧标签（`12×` 倍率 / `免费` / `HIGH` 档位）
- 底部：`刷新模型` / `添加自定义模型…` / `编辑模型…`
- 宽度 320–360px、圆角 10、带 shadow；点外部关闭

**改动**：`chat/Composer.tsx` + 抽共用 `ModelPicker` + `index.css`
**注意**：不改后端 `/models` 契约；倍率/免费标签若数据里没有，先不显示，不编。

### D3. 与 usage 的关系

状态行是 usage 的下游消费方——**先做 C 的数据层，再做 D 的视觉**，避免来回改同一区域。

---

## E. Slash 命令结果的展示（注册表已有，出口只有一根管）

### E0. 现状（回读代码，修正 C0）

| 事实 | 证据 |
|---|---|
| 注册表已有 10 条命令 | `slash.ts:410-418`：`new / model / clear / usage / models / refresh / export / compact / prune` |
| 统一结果只有一行文本 | `SlashResult { ok, message }` |
| 唯一出口 | `Composer.tsx:596` → `onLocalLine({text, ok})` |
| 存放 | `App.tsx:772` 写进 `commandLines: Record<sessionId, SlashLine[]>`，**每会话最多 20 条，纯内存** |
| 渲染位置 | `TranscriptFeed.tsx:1154` `.ds-command-log`（pending 之后、rejections 之前），样式 `index.css:747-780` |

**修正**：C 节原写"前端一条都没接"不准确——`/usage` 已存在（`slash.ts:413` → `formatUsage`），但只是打一行文本；**无常驻状态行、无可视化**。

### E1. 压缩显示在哪（两处，一强一弱）

| 位置 | 内容 | 持久 |
|---|---|---|
| `chat.compaction.divider`「更早 {n} 轮已压缩为索引」 | 历史里被折叠的轮次分隔行 | ✅ 来自后端 turn |
| `/compact` 结果 | 「压缩前 X → 压缩后 Y，折叠 N 轮，保留 M 轮」 | ❌ 只在 `.ds-command-log` 一行，刷新即丢 |

### E2. 问题

1. **不持久化**：压缩这种改变上下文的操作，刷新/重启后没有留痕
2. **一根管道**：`/model` 的确认、`/compact` 的数字、`/usage` 的指标，全是一行灰字
3. **没有执行态**：`/compact` 可能耗时，执行中无任何反馈
4. **成功/失败只差 `·` / `!`**，颜色差异小
5. **`/usage` 已有结构化数据，却退化成文字**

### E3. 目标：按"是否改变上下文"分流

| 命令 | 展示 | 理由 |
|---|---|---|
| `/usage` | 更新状态行 + 打开详情弹层 | 已有结构化数据，不该打印 |
| `/compact` `/prune` | **持久系统消息卡**（前后数字 + 可展开明细） | 改变上下文，必须留痕 |
| `/model` `/new` `/clear` `/export` | 轻量 toast，1.5s 消失 | 瞬时反馈，不进对话流 |
| 失败 | 红色 toast + 原因 | 不静默 |
| 执行中 | 输入框上方「压缩中…」+ 禁用发送 | 防重复触发 |

**持久化原则**：不从前端造持久状态。后端压缩时已写 `compacted_group_id`，优先把压缩前后数字挂到那条分隔行上；只有后端确实没有字段时才退回前端内存。

### E4. 验收

- `/compact` 后刷新页面，压缩记录仍可见（来自后端 turn）
- `/usage` 不再往 `.ds-command-log` 打日志
- 命令执行中发送键禁用，结束后恢复
- `.ds-command-log` 只保留真正的错误输出

---

## F. 团队面板（谁在工作、干了什么）

### F0. 现状与根因

截图（12-05 12:57）：7 个角色卡片全部 Zzz + 灰点，架构师也在睡。

| # | 证据 | 事实 |
|---|---|---|
| 1 | `teamStore.ts:538` `ROLE_IDS.map(...)` | 7 个角色**无条件全渲染**，没有"在不在编" |
| 2 | `teamStore.ts:542-543` `activity = signal?.activity ?? detected.activity` | 无 WS 信号、无卡 → 落 `idle` |
| 3 | `RoleAvatar` | `idle` → **Zzz 睡觉动画 + 灰点**；而 i18n `activity.idle` = 「待命」 |
| 4 | `RoleAvatar.tsx:7` 注释 | 写"前端不推断状态"，但 `activityFromCards` 实际在推断——注释与实现矛盾 |

**结论：不是状态错，是"待命"被画成了"睡觉"，且卡片不承载"干了什么"。**

### F1. 状态模型：拆成 presence × activity

现在只有 `activity`（8 种，含 idle），缺 `presence`：

| 维度 | 取值 | UI |
|---|---|---|
| `presence` | `online` / `offline` | 决定颜色与 Zzz |
| `activity` | reading/writing/thinking/…/idle | 决定动作行文案与动画 |

| 组合 | 呈现 |
|---|---|
| `online + idle` | **待命**：实心点（`--ds-text-muted` 实心，非灰底）、无 Zzz、静态 |
| `online + 非 idle` | **工作中**：左侧 2px `--st-live` 色条 + 状态点 1.8s 呼吸 + 精灵动画 |
| `offline` | **未启用**：灰点 + 头像 40% 透明 + Zzz |

**Zzz 只允许出现在 `offline`。** 这一条改完，"架构师在睡觉"消失。

### F2. 卡片规格（对齐 tokens，不新造尺寸）

```
┌────────────────────────────┐  自适应列宽（2 列，每列 ≥164px）
│ [32 头像]  架构师      ●   │  radius 10，border 1px --ds-border
│            待命 · 2 分钟前  │  padding 8px 10px，gap 8
└────────────────────────────┘
```

> 尺寸修正：右栏实际宽 372px（减 padding 后约 344），2 列各约 168px；**不是 251px**（251 是 od-01 左栏项目卡尺寸，照抄会溢出）。

- 头像 32px（现有 `RoleAvatar size=32`，不改）
- 名称 `--fs-body`(12.5) 600
- 动作行 `--fs-meta`(11) muted，单行 ellipsis
- 状态点 6px（`--dot-size` 已有）
- 工作中左色条 `2px --st-live` + 卡片底色 `--st-live-soft` 4%
- hover：`translateY(-1px)` + shadow 加深，80ms
- 点击：打开该角色活动流（复用 `TeamDrawers`，不新建）

### F3. 第二行必须写"干了什么"

| 状态 | 第二行 | 数据来源 |
|---|---|---|
| 工作中 | `读 4 · 写 2 · 1m` | **未验证**：`signal` 当前只有 activity/action/cardId；若不带工具计数，从 `toolLogs` 聚合，仍无则只显示 `action`，不编数字 |
| 待命 | `待命 · 2 分钟前` | `last_active_at`（`[后端]`） |
| 未启用 | `本会话未启用` | `presence=offline`（`[后端]`） |

禁止出现 `待命中` 硬编码中文（`teamStore.ts:543` 现在写死，要改走 i18n）。

### F4. 排序与折叠（不删结构，只分层）

1. 排序：**工作中 → 在线待命 → 未启用**（同一档内保持 ROLE_ORDER，不随机）
2. 未启用默认折叠成一行：`3 个未启用 →`（28px 行高），点开展开
3. 保留"7 个角色"计数与"全部 >"入口（现有结构不变）

**注意**：用户明确不擅改卡片布局，这里是"排序 + 折叠离线"，不减少角色、不改卡片网格。

### F5. 空态

- 全部待命：`7 位成员待命，任务拆好后自动分配`（`team.membersIdle` 已有），**不再显示 7 个 Zzz**
- 无会话：沿用现有空态

### F6. 需要后端补两个字段（前端先做视觉，字段到了再接）

1. `members[].presence`：`online | offline`（本会话绑定的角色集合）
2. `members[].last_active_at`：epoch 秒或 ISO，用于"2 分钟前"

架构师在 chat 模式下应恒为 `online`——这是后端行为，前端不猜。

### F7. 验收（可截图对比）

1. 1440×900 截图中，工作时角色 ≤1 眼可辨（有 2px 色条 + 呼吸点）
2. 待命角色不出现 Zzz
3. 未启用折叠为一行，展开后仍是 7 个
4. 卡片第二行一定有内容（不允许只有名字）
5. `grep -c "待命中" teamStore.ts` = 0（走 i18n）

---

## G. 架构对齐（硬约束）

| 项 | 要求 |
|---|---|
| 改动范围 | 只动 `apps/desktop/src/components/**` + `index.css` + `extensions.css` + `assets/**` |
| 新增样式文件 | 批次 2 的输入区样式新建 `chat/composer.css`，不与 `index.css` 抢同名类 |
| 颜色/字号 | 只走 `var(--ds-*)` / `var(--fs-*)` / `var(--sp-*)`，禁止裸 hex / 裸 px 字号 |
| 状态色 | 直接用 `--st-*`，**不等**审计 P1-7 的"`--ds-status` 迁移"（否则要改两遍） |
| 数据来源 | 组件不直接 `fetch`；沿用 `chatApi.ts` / `api/*` |
| 契约 | 不改 `schemas.py`；`decision` 复用已有枚举 |
| i18n | 新增文案中英同改，只追加不重排 |
| 提示词 | **零改动**（`backend/koven/roles/**` 不碰） |
| `[后端]` | F6 的 presence / last_active_at 不在本文件范围，由后端子代理另开 |

## H. 分批与验收（按"改哪组文件"分，不按文档章节）

> **为什么改分批方式**：上一版按 A/B/C 章节分批，会让 `Composer.tsx` 在 3 个批次里被改 3 次、`index.css` 被 2 个批次抢。这一版按文件归属分，**批次之间文件不重叠**。

| 批次 | 只碰这些文件 | 内容 | 依赖 | 验收 |
|---|---|---|---|---|
| **1 对话流 + 团队状态** | `chat/TranscriptFeed.tsx`、`chat/format.ts`、`chat/toolSummary.ts`、`stores/teamStore.ts`、`sprites/RoleAvatar.tsx`、`index.css`（消息/团队段） | A1 A2 A3 A4 A5 F0 F1 | 无 | 一屏 ≥6 条；无 `#seq`；待命无 Zzz；decision 卡可发送 |
| **2 输入区一体** | `chat/Composer.tsx`、`chat/ModelPicker.tsx`、`chat/composer.css`（新）、`api/sessionUsage.ts`（新）、`chat/slash.ts` | C D E A6 | 确认 `cancel` 路由 | 状态行生效；输入区 ≤96px；`/usage` 不打日志 |
| **3 设置/扩展 + 审计 P0** | `settings/ExtensionsTab.tsx`、`settings/ToolsTab.tsx`、`settings/toolIcons.ts`（新）、`settings/extensions.css`、`settings/settings.css`、`team/TeamPanel.tsx` | B1-B4 + 审计 P0-1/4/5 | 无 | 0 汉字方块；`check_ui_density` 回绿 |
| **4 门禁** | `scripts/check_ui_*.py`、`scripts/check_css_*.py`（新）、`.github/workflows/ci.yml` | §I 的 5 条 | 批次 1-3 完成 | 新增检查能红 |
| **5 `[后端]`** | snapshot 组装处（`api/` + `core/`） | F6 presence / last_active_at | 后端 | 字段返回到 snapshot |

**并行性**：批次 1 与 3 可并行（文件不重叠）；批次 2 只依赖"输入区位置"确定，`api/sessionUsage.ts` 可以先写。

**审计 P0 对照**（确保不重复、不遗漏）：

| 审计 P0 | 本计划位置 |
|---|---|
| `.ds-btn` 原生按钮 | 批次 3（`TeamPanel.tsx:424,433`） |
| `.ds-msg-actions` 隐形占位 | A2 / 批次 1 |
| `.ds-toolsum` 虚线 | A3 / 批次 1 |
| `settings.css:232` 裸字号 | 批次 3 |
| 760px 不居中 | 批次 3 |

**估算改为相对量**：1 = M，2 = L（组件最多），3 = M，4 = S。不给"1.5 天"这种假精确。

每批必须附：`typecheck` + 相关 vitest + 一张 1440×900 截图 + `check_ui_density.py` 输出。

## I. 门禁补充（防回归）

本次审计已证明这类问题会反复出现，建议同步补：

1. **className 零命中**：TSX 里 `className="ds-xxx"` 在 CSS 中无对应规则 → FAIL（能拦住 `.ds-btn` 原生按钮）
2. **跨文件同名选择器**：`index.css` 与 `team.css`/`settings.css` 重复定义 → FAIL（能拦住 9 个类被覆盖）
3. **禁止首字母图标**：`Array.from(name)[0]` 作为图标 → FAIL（能拦住本次 B0）
4. `check_ui_density.py` 取消 `components/team/**` 排除 + 修行号漂移
5. **usage null 规则单测**：状态行格式化纯函数覆盖 8 种 null 组合，断言输出里不出现 `0`/`NaN`

## J. 明确不做

- 不改 architect / 任何角色提示词
- 不新增后端消息类型
- 不重画 OD 设计稿
- 不引入图表库/动画库（动效只用 CSS transition）
- 不做缓存 TTL 显示（无数据源）
- 不在前端补 0 或估算窗口（后端 null 就显示"未知"）
- 不在本次改 `AGENTS.md`（合并后单独提交）
