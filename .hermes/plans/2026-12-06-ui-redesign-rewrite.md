# Koven 桌面端 UI 重写施工计划（2026-12-06）

> 唯一视觉规格：`docs/ui-redesign/`（brand-spec.md、handoff.md、settings-ia.md、4 个 HTML 原型、assets/fonts、assets/koven-portraits.js）。
> 用户指令：旧 UI 表现层删掉重写，不沿用旧视觉；保留数据层与业务逻辑。开工后不再向用户提问。

## 0. 总原则

1. **保留数据层**：`src/api/**`、`src/stores/**`（workspaceStore/teamStore/settingsStore/themeStore/evolutionStore）、`src/types/swarm.ts`、i18n 引擎、纯逻辑模块见 §2。
2. **重写表现层**：`App.tsx`、`theme/**`、`index.css`、`components/**` 的渲染组件与 CSS。**不新增依赖**（lucide-react 已有，图标只用它）。
3. **真实数据**：不造假数据、不补 0、不写「已连接/可用」等未探测状态。缺数据显示真实空态或「未知」。
4. **门禁**（每个波次合并前必须真跑并贴输出）：
   - `npm --prefix apps/desktop run typecheck`
   - `npm --prefix apps/desktop run test`
   - `python scripts/check_i18n.py --strict`
   - `python scripts/check_ui_copy.py`
   - `python scripts/check_ui_density.py`
   - `python scripts/check_ui_classes.py`
   - `python scripts/check_assets.py`（只在改动资源时）
5. **不改 backend、不改 stores 契约、不改 `types/swarm.ts`**。需要新字段先写进报告，不擅自动契约。
6. 每张卡完成后 `git add` + `git commit` 到自己的 `hermes-subagent/*` 分支，报告里贴 commit 哈希与真实命令输出。自报不算证据。

## 1. 视觉令牌（唯一事实源：`src/theme/tokens.css`）

设计稿 4 个 HTML 的 `:root` 即权威值（oklch）。深色为默认（`:root`），`[data-theme='light']` 提供日间值。

- 核心：`--bg --surface --surface-2 --surface-3 --fg --muted --muted-2 --border --border-soft --accent --accent-ink --accent-soft --amber --danger --ok`
- 角色：`--role-architect --role-researcher --role-frontend --role-backend --role-security --role-docs --role-verifier`（不要改色值；`check_role_palette.py` 对账）
- 字体：`--font-display: "Space Grotesk", "Microsoft YaHei"`、`--font-body: "IBM Plex Sans", "Microsoft YaHei", "PingFang SC"`、`--font-mono: "JetBrains Mono", ...`；字体文件从 `docs/ui-redesign/assets/fonts/` 复制到 `src/assets/fonts/`，`src/theme/fonts.css` 本地 `@font-face`，无外链。
- 圆角：`--r-panel:14px --r-card:12px --r-ctl:8px --r-chip:6px`
- 字号（**组件 CSS 禁止裸 font-size**，`check_ui_density` 会红）：`--fs-9 --fs-9-5 --fs-10 --fs-10-5 --fs-11 --fs-11-5 --fs-12 --fs-12-5 --fs-13 --fs-14 --fs-15 --fs-16 --fs-18 --fs-22 --fs-28 --fs-32 --fs-40 --fs-44`
- 间距：`--sp-1:2px … --sp-10:32px`；布局：`--titlebar-h:52px --nav-w:248px --rail-w:320px --solo-rail-w:64px --solo-side-w:280px --stream-w:760px`
- 动效：`--dur-1:120ms --dur-2:420ms`；`prefers-reduced-motion` 与 `html[data-motion='off']`（localStorage `koven-motion`）双来源生效。
- 兼容别名：旧 `evolution.css` 仍引用 `--ds-*`，在 tokens.css 末尾把用到的 `--ds-*` 映射到新令牌。
- **类名前缀统一 `kv-`**；`check_ui_classes` 只查 `ds-*`，新代码不得新增 `ds-*` 类。
- 颜色只用令牌，不写 hex；侧栏/面板/卡片层级靠 `--surface-2/3` + 1px 描边，不堆阴影。

## 2. 保留的纯逻辑（不许重写、可复用）

`components/chat/{markdown,slash,toolSummary,sessionUsage,contextHealth,waves,drafts,mentions,locateCard,attachments,attachmentItems,roles,chatApi}.ts`
`components/sidebar/{sidebarApi,workMode,format}.ts`、`components/team/{evidenceStatus,steerTypes}.ts`
`components/settings/{settingsApi,settingsModel,navModel,engineSettings,providerIcons,providerPresets,toolCatalog,toolIcons,searchTrace}.ts`
`stores/**`、`api/**`、`types/swarm.ts`、`theme/themeMode.ts`。

## 3. 数据映射（禁止自造）

| 界面 | 数据源 |
|---|---|
| 主线消息 | `workspaceStore.messages`（ChatTurn，按 seq） |
| 线程卡 / 交接链 / 决策卡 | `workspaceStore.board`（BoardMessage：thread_id/card_id/kind/reply_to_seq） |
| 收口卡 | `runs[].summary/files/dod_commands_json` + `RunSummary` 逻辑（沿用并重绘） |
| 轨迹行 | `ChatTurn.tool_calls_json/segments_json` + `toolSummary.ts` |
| 右栏现场 | `teamStore`（members/cards/activities/toolLogs/run/mergeQueue） |
| 侧卡工作区/最近文件 | `workspaceStore.anchors.items`、`activeSession.workspace_path` |
| 记忆 | `workspaceStore.memory`（四分区） |
| 用量 | `fetchSessionUsage`（真实 token；没有就别显示金额/百分比） |
| 会话状态 | `SwarmSession.status/cards/agent_mode`，状态词 7 个统一：待派/进行中/阻塞/待审/打回/完成/已合并 |

## 4. 切片与文件所有权（同一文件同轮只允许一个 agent）

### W0 `T` 主题/字体/形象/基座
- `src/theme/tokens.css`、`src/theme/scale.css`（追加令牌）、`src/theme/fonts.css`、`src/assets/fonts/**`
- `src/index.css`（重写：reset、排版、滚动条、焦点环、`kv-btn/kv-icon-btn/kv-chip/kv-dot/kv-mono/kv-dim/kv-scroll/kv-focus` 基元样式）
- `src/components/sprites/**`：把 `assets/koven-portraits.js` 的 8 个 symbol 落成 React `Portrait`（props：`role|symbol`、`size:24|40|64`、`activity?`、`dim?`；色相走 `--pt-accent`），保留 `RoleAvatar` 兼容导出（内部改画新形象），删除旧像素精灵依赖。
- 验收：`grep -rn "#[0-9a-fA-F]\{6\}" src/theme src/index.css` 只在 tokens 内有；`check_ui_density` PASS。

### W1 `C` 对话主线渲染层
- `src/components/chat/**`（渲染组件 + `chat.css`；逻辑模块不动）：`TranscriptFeed` 工作日志排版（身份+时间，左侧头像，单列正文）、`ThreadCard`（board 线程聚合、默认 3 跳+展开）、`DecisionCard`（question 浮到主线、≤3 按钮+自由输入）、`TraceLine`、`ClosureCard`（替换 RunSummary 视觉但沿用 `selectFinishedRun` 数据）、`Composer` 保留全部行为（slash/附件/模型/停止/引导）只换外观、`MessageAttachments`、`ModelPicker`。
- 禁止：改 `chatApi.ts` 行为、伪造流式状态；`Composer` 现有测试必须继续通过（按新结构改断言而非删断言）。
- 验收：相关 chat 测试通过 + typecheck。

### W1 `F` 通用状态层与基元
- `src/components/common/**`（+ `common.css`）：`Button`、`IconButton`、`Chip`、`Dot`、`Segmented`、`Field`、`Switch`、`Popover`（贴光标、Esc 关闭、焦点归还）、`Dialog`（modal，Esc + 焦点陷阱 + 遮罩点击可关、破坏性操作二次确认）、`Sheet`（右侧抽屉 352px）、`ToastProvider/useToast`（成功/失败/可撤销/进行中，最多 3 条）、`EmptyState`、`ErrorBanner`、`Skeleton`、`StatusGlyph`（7 状态形状编码）。
- 对应设计：`koven-states.html` 01/08/09/10/11/12/13。
- 验收：纯组件单测（按钮/对话框 Esc 与焦点/Toast 队列）+ typecheck。

### W1 `P` 设置中心重排与换肤
- `src/components/settings/SettingsDialog.tsx`、`SettingsNav.tsx`、`settings.css`（重写）；`navModel.ts` 按 `settings-ia.md` 改为 7 组 14 入口，`SettingsTab` id 全保留；`models` + `providers` 合并为「模型与路由」一屏两视图（本地 `pane: assign|providers`，providers 组件保留）。
- 各 Tab 的**功能与数据调用不动**，只做结构与样式适配；团队组仅工作室可见的规则保留。
- `providers` 页的厂商授权口径照 `handoff.md` 第七节：三类 surface、`supported=false` 不进列表、去重 `(id, auth_kind)`、风险确认、额度显示「未接入读数 / 按 Key 计量 / 按账号计量」，不补百分比金额。
- 验收：settings 相关测试通过（按新结构改断言）+ `check_settings_consumers` 不新增红 + typecheck。

### W2 `S` 日常空间（Solo）
- `src/components/solo/**`（+ `solo.css`）：左轨 64（新对话/历史抽屉/记忆/设置）、主列工作日志（问候标题+建议 chips+消息+轨迹+收口卡+Composer）、右侧卡 280（工作区路径/最近文件=anchors/本轮摘要/记忆），820px 以下侧卡收起。
- 自订阅 `workspaceStore`，动作（发送/停止/新建/记忆）沿用现有 API；不改 App。
- 验收：typecheck + 相关单测 + 空态（无项目/无会话）有下一步。

### W2 `U` 工作室空间（Studio）
- `src/components/studio/**`（+ `studio.css`）：左栏 248（项目头/会话列表带状态与卡进度/视图切换 主线·看板·时间线·合并队列/团队行）、画布（StreamView 复用 chat，BoardView 5 列、TimelineView、MergeQueueView 用 teamStore 真实数据）、右栏 320（正在工作/待命/最近交接/当前任务/运行日志入口抽屉）、会话头（标题/状态 chip/参与成员）。
- Board 使用 teamStore cards/status；不做假拖拽（拖列 S9 本轮不做，报告里注明）；合并动作走 `mergeSession` 并二次确认。
- 验收：typecheck + 单测 + 空态。

### W3 `A` 应用壳与接线（细化）
**文件**：`src/App.tsx`、`src/components/shell/TitleBar.tsx`（+`shell.css`）、`src/components/onboarding/**`（重绘）。
- 启动：沿用现有 effect（projects/providers/sessions/snapshot/git-status/WS）。`providers.length===0` 时显示首启引导（`koven-states.html` 14：3 步、可跳过；第 2 步打开设置-模型；第 3 步团队预设没有写接口时只给「稍后自建」并注明）。
- 标题栏 52px：品牌标记（`assets/brand`）、日常/工作室两段切换（⌘1/⌘2，`aria-selected`）、项目·分支 crumbs、运行状态 chip（来自 activeRun.phase，真实）、来源 popover（`GET /providers/catalog` 真实条数，三类 surface）、设置齿轮、右侧 `WINDOW_CONTROLS_RESERVED_PX` 留白；按钮区不参与 `-webkit-app-region: drag`。
- 空间：`SoloSpace` 与 `StudioSpace` 都挂载、用 `hidden` 切换以保留各自滚动与 Composer 草稿；`workMode` 读写沿用 `workMode.ts`（normal/dev ↔ 日常/工作室）。
- 接线：Fork（会话/本轮/wave）→ `forkSwarmSession`；停止 → `stopRun`（`ConfirmDialog` 说明会中断本轮 worker，无「保留快照/丢弃」选项，因为后端没有该参数）；引导 → `steerActiveRun`；决策卡 `onAnswer` → `steerSession(sessionId, text, question.card_id)`，`ok=false` 时明确提示「当前没有在跑的成员接收」，**不声称已回答**；陈旧上下文 `anchors.stale>0` → 顶部细条 + `regroundSession` 真动作（保留该能力）。
- 全局：`ToastProvider`、错误 banner、设置弹层、`Esc` 关闭浮层；`App.modes.test.tsx` 改写为新结构断言（日常不出现项目导航，工作室出现）。
- 禁止：保留旧 `Sidebar/TeamPanel/RunSummary(旧用法)/ContextHealthBar/TranscriptFeed(旧用法)/MemoryInspectorDrawer`；不新增依赖。

### W4 清理与收口（细化）
1. `grep` 引用后 `git rm`：`components/sidebar/{Sidebar,ModeSwitch,NewSessionDialog,ProjectSwitcher,SessionList}.tsx` 及其测试、`components/team/{TeamPanel,TeamBoard,TeamMembers,TeamDrawers,Stepper}.tsx` 及其旧测试、`components/shell/TitleBar.test.tsx`（旧实现）、`index.css` 的 LEGACY LAYOUT 段、`theme` 的旧 `--ds-*` 兼容层（确认 evolution.css 也已迁移或保留最小别名）。
2. 保留：所有纯逻辑模块与其测试；`components/settings/**` 的业务逻辑。
3. 全量 `typecheck + test + 7 门禁`；`docs/design/design-system.html` 的内嵌 `:root` 同步到新 tokens（否则 `check_design_system` 红）。


## 5. 派单纪律

- 每个子代理在独立 worktree：先 `cmd //c "mklink /J apps\\desktop\\node_modules E:\\vscode\\koven-agent\\apps\\desktop\\node_modules"`（失败再 `npm install --prefix apps/desktop`）。
- 设计稿绝对路径：`E:\vscode\koven-agent\docs\ui-redesign\`（worktree 里没有未跟踪文件时直接读主仓路径）。
- i18n：新增 key **追加**到 `src/i18n/locales/zh-CN.ts` 与 `en-US.ts` 末尾 `} as const` 之前，带 `// --- UI redesign: <domain> ---` 标记；不重排、不改现有 key 值。中文只写在 locale；JSX 里禁止中文字面量。
- 报告格式：改了什么 / 真实命令与输出 / commit sha / 未完成与原因。
