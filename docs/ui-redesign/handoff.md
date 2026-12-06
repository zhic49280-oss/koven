# 交给 AI 落地：交付说明与任务切片

> 这套原型的用法不是「照着截图抄」，而是**把它当规格**：AI 读文件拿令牌、结构、状态，自己写 React 组件。
> 目标仓库：`E:\vscode\koven-agent`（桌面端在 `apps/desktop/`）。

## 一、怎么交给 AI（三种，按推荐顺序）

### A. 直接读仓库里的原型（现在就能用）

原型已经写进仓库，不需要再复制：

```
koven-agent/docs/ui-redesign/
  index.html
  koven-workspace.html
  koven-settings.html
  koven-states.html
  brand-spec.md
  settings-ia.md
  koven-ui-redesign-analysis.md
  handoff.md          ← 本文件
  assets/…            ← 字体 + 8 枚形象
```

然后把下面这段直接发给 Codex / Hermes / Claude Code：

```
读 docs/ui-redesign/ 下的文件，按 handoff.md 里的切片顺序实现。

规则：
1. 先读 brand-spec.md，把令牌落到 apps/desktop/src/theme/tokens.css，
   不要新造色值。字体文件照 assets/fonts/ 的方式本地化。
2. 参照 *.html 的 DOM 结构与命名，但输出的是 React + TypeScript 组件，
   不要整段粘贴 HTML，不要引入新的 UI 库。
3. 每完成一个切片就停下，跑 typecheck + vitest，把结果贴出来。
4. 遇到手稿里没画的状态，不要自己发明视觉，先列出来问我。
5. 不改 backend，不改 RoleId 契约（见 handoff.md 第六节），需要动的地方标注 TODO。
```

### B. 一次只给一个切片（最稳）

把「二、任务切片」里的一张卡复制给 AI，卡里已经写清范围、参照文件、验收。适合 Codex 这种上下文会滚动的 agent，也方便你逐屏验收。

### C. 只给提示词不给文件（不推荐）

模型会凭记忆重画一套近似物，令牌、角色色、交接线都会走样。至少要把 `brand-spec.md` + 对应那一个 html 给它。

## 二、任务切片（按依赖顺序）

| 卡 | 范围 | 参照 | 验收 |
|---|---|---|---|
| **S0 令牌与字体** | `tokens.css` 六枚核心 + 派生 + 7 角色色 + 四档圆角；字体本地化 | `brand-spec.md` | 全站无裸 hex；`grep -r "#[0-9a-f]\{6\}" src/theme` 为空 |
| **S1 壳与模式切换** | 标题栏、日常/工作室整壳切换、⌘1/⌘2、运行状态点 | `koven-workspace.html` | 切模式换整个工作区（不只是新建会话），刷新后保持 |
| **S2 主线消息类型** | 用户块 / 队长结论 / 线程卡 / 决策卡 / 收口卡 / 工具行 | `koven-workspace.html` | 6 种消息各有独立组件；一条运行能完整回放 |
| **S3 角色形象** | 8 形态组件，24/40/64 三档，色相注入 | `assets/koven-portraits.js` | 24px 可辨；同一形态换色只变 `--pt-accent` |
| **S4 现场栏与全宽视图** | 在场列表、交接链抽屉、看板/时间线/合并队列全宽 | `koven-workspace.html` | 320px 栏不出现横向滚动；看板列不挤压 |
| **S5 设置重排** | 7 组 14 入口，models+providers 合一屏两视图 | `settings-ia.md` + `koven-settings.html` | `SettingsTab` id 全保留；团队组仅工作室可见 |
| **S6 状态层** | 7 类弹窗 + 抽屉 + Toast + 4 空态 + 4 错误 | `koven-states.html` 01–13 | 每个弹窗 Esc 可关、焦点归还、破坏性操作需二次确认 |
| **S7 契约改造（阻塞）** | `RoleId` 联合类型 → `string` + 角色注册表 | 无稿，需后端一起定 | 能加载第 8 个角色且不报类型错 |
| **S8 边界状态** | 首启 3 步、更新（下载/安装分离）、厂商授权中途态（设备码等待/被拒/过期/state 不匹配/续期失败/Key 401）、附件拖拽、多选批量、窄窗三档 | `koven-states.html` 14–19 + `koven-workspace.html` 标题栏 | 窄窗 820 无横向滚动；被拒与过期都能原地重发码、不重启应用；401 留在行内不弹窗；安装必须显式点 |
| **S9 桌面交互** | 右键菜单（会话/成员/卡片/分支，含一层钻入）、看板拖列（含拒绝规则）、改动审阅（文件清单 + 统一 diff + 已读门禁）、渲染进程崩溃三段兜底、减少动效接线 | `koven-states.html` 20–24 + `koven-workspace.html`（看板/合并队列/改动审阅） | 右键能用 Shift+F10 打开、Esc 逐层退；拖到「完成」被拒并说明缺验收；批准在未全部已读时 disabled；崩溃第 2 次进安全模式、第 3 次只给诊断；开减少动效后交接线不动 |
| **S10 浅色主题** | 72 枚语义令牌的双主题取值；`html[data-theme="light"]` 覆盖；`assets/theme.js` 三态解析；标题栏/入口页/状态页切换控件；设置页主题卡与角色色板重绘 | `tokens.css` + `brand-spec.md` 浅色章节 + 四个 html | 切到浅色后无一处仍用深色底/亮字；`--fg`≥19:1、角色色≥6:1 on `#fff`；`--scrim` 独立于 `--bg`；刷新后保持；`system` 跟随系统实时变；角色色板在切主题后重绘 |

**S0 → S1 → (S2/S3 并行) → S4 → S5 → S6 → S8 → S9 → S10**。S7 独立，别和 UI 混在一个 PR。
S10 依赖 S0（令牌先落 `src/theme/tokens.css`），其余卡片若先做，请按语义名引用而不是照抄稿里的深色值。

## 三、保真度分级（避免 AI 过度发挥或过度简化）

- **必须 1:1**：令牌与色、壳的尺寸（248/760/320）、6 种消息类型、8 种形象、弹窗尺寸与层级、焦点与 Esc 规则。
- **可近似**：图表、看板卡片密度、时间线刻度——结构对即可，像素不必对齐。
- **可以不做**：原型里的演示数据（RUN 03、7 个文件改动）、假头像姓名。

## 四、状态清单（这一版补了什么）

| 层 | 状态 | 已画 |
|---|---|---|
| 模态 | 删除会话（输入名字解锁）、移除成员（任务转交）、命令审批（三选项 + 作用域）、中断运行（保留快照/丢弃）、新建成员（形象+色相门禁）、合并门禁（强制输入）、预算预警 | ✅ `koven-states.html` 02–07 |
| 非模态 | 成员快速卡、通知抽屉、Toast 四态（含撤销） | ✅ 08 |
| 空 | 无会话 / 无成员 / 搜索无结果 / 无通知 | ✅ 09 |
| 加载 | 首启骨架、流式光标、多步任务步骤条 | ✅ 10 |
| 错误 | 断连 banner（自愈）、401 行内卡、工具超时重试、上下文超限 | ✅ 11 |
| 表单 | default / hover / focus / error / disabled | ✅ 12 |
| 键盘 | Esc / Tab 循环 / ⌘1 ⌘2 ⌘K ⌘. | ✅ 13 |
| 首启 | 3 步引导（工作方式 / 模型 / 团队预设），可跳过、退出重进从头开始 | ✅ `koven-states.html` 14 |
| 更新 | 标题栏琥珀角标 + popover + 安装弹窗（下载与安装分离，运行中会话暂停而非杀掉） | ✅ 15 + `koven-workspace.html` 标题栏 |
| 授权 | 标题栏「已连接来源」popover；设备码等待（真倒计时 + 轮询 + 复制）、被拒、过期、state 不匹配、续期失败、CLI 未检测到、CLI 读取确认弹窗、Key 401 行内错误 | ✅ 16 + `koven-workspace.html` 标题栏 |
| 附件 | 拖入覆盖层、附件条（普通 / 失败 / 超量）、限额说明 | ✅ 17 |
| 批量 | 多选态、批量条、运行中不可删、Esc 退出多选 | ✅ 18 |
| 窄窗 | 1440 / 1200 / 820 三档可切换模拟 + 断点规则表 | ✅ 19 |
| 右键 | 会话 / 成员 / 任务卡 / 分支四套菜单；键盘 Shift+F10 打开，↑↓ 走项，Esc 逐层退（钻入「转交给…」再退一层） | ✅ 20 |
| 拖列 | 拖起降透明度 + 虚框、合法落点青色虚线、拖到「完成」因缺验收证据被拒并给原因、松手后列计数更新 | ✅ 21（工作台看板同步可拖） |
| 审阅 | 左侧文件清单（+/−、已读、请求修改）、右侧双栏行号统一 diff、上下文折叠可展开、批准需全部已读且无未解决修改 | ✅ 22 + `koven-workspace.html` 合并队列「查看改动」 |
| 崩溃 | 第 1 次自动重载 + 恢复 banner、第 2 次安全模式、第 3 次只给导出诊断与错误 ID | ✅ 23 |
| 动效 | 全局 1ms 兜底 + 交接线/脉冲/Toast 静止终态；系统偏好与设置开关两条来源都生效（共用 `localStorage['koven-motion']`） | ✅ 24 + 设置页「通用与外观 › 减少动效」真接线 |
| 主题 | 深色工坊 / 浅色工作室 / 跟随系统三态；72 枚语义令牌双取值；四页共用 `koven-theme`；设置页主题卡 + 角色色板随主题重绘；`--scrim`、`--shadow-ink` 与 `--bg` 解耦 | ✅ `tokens.css` + 四个 html 标题栏/入口页/状态页 |

**仍未画**：从系统拖文件进窗口（需 Electron `webUtils.getPathForFile`）、附件上传进度、长列表虚拟滚动、多窗口。看板/状态页里的拖列现在是真实 HTML5 拖放，不是按钮模拟；跨窗口拖拽才属于 Electron 层。落地时这些状态先列出来问，不要自己发明视觉。

## 五、验收（AI 交付时要它贴这些）

```bash
cd apps/desktop
pnpm typecheck
pnpm vitest run
# 令牌守门：不允许裸色值
grep -rn "oklch(\|#[0-9a-f]\{6\}" src --include="*.tsx" --include="*.css" | grep -v tokens.css
```

人工只看八条：
1. 切模式，工作区真的换了；
2. 一轮跑完，主线有收口卡；
3. 点删除/审批/中断，三个弹窗都能 Esc 关且焦点回到原按钮；
4. 24px 头像在成员列表里还能认出是谁；
5. 把窗口拉到 820，主线不出横向滚动条，现场栏变抽屉；
6. 右键会话行 / 任务卡，菜单贴着光标出现，Shift+F10 也能打开，Esc 逐层退到关闭；
7. 在看板把「待审」拖到「完成」，列变红并说缺验收，松手不动；拖到「进行中」能落下且计数更新；
8. 设置里打开「减少动效」，交接线停在中段、脉冲不再扩散，工作台与状态页同时生效；
9. 切到「浅色工作室」，逐屏看有没有还留着深底或亮字：过程栏、看板、弹窗、右键菜单、Toast、diff 双栏；
10. 切到「跟随系统」，改系统外观，界面跟着变；刷新后三档选择都还在。

## 六、已知阻塞

`RoleId` 目前是 7 值联合类型（前端）+ 枚举（后端），`role_profiles` 只覆盖内置 7 人。原型里的「新建成员」是可点通的设计目标，落地必须先把 id 换成 `string` 并加角色注册表，否则第 8 个角色会在类型与配置两处同时失败。这条不做，S5 的角色页只能做成只读。

另外两处是纯前端状态，落地要等后端能力：
- **更新**：需要发布清单（版本、签名、增量包）；安装动作要调系统安装器，按项目规则由用户本人执行。
- **额度读数**：后端没有账单/配额接口（只有 `GET /sessions/{id}/usage` 的实测 token）。所以「订阅额度 / 搜索额度 / 图像额度」三行一律显示「未接入读数 / 按 Key 计量 / 按账号计量」，**不要**在实现时补上百分比或金额，那会是编造的数据。真要读数，得先有厂商账单适配层。

## 七、账号口径（这一版纠正的错误）

早期原型把「账号」画成了 Koven 自有账号（邮箱、Pro 套餐、设备列表、退出登录、切账号重载工作区）。**这是错的**：Koven 没有登录体系，`backend/koven/api/auth.py` 只是本地 API 的 bearer token，跟用户身份无关。

真正的模型是**厂商授权**，代码里的唯一事实源是 `backend/koven/providers/catalog.py` + `GET /api/v1/providers/catalog`，它把三类来源读成一份 `ProviderEntry`：

| surface | 含义 | 现有条目 | 后端 |
|---|---|---|---|
| `subscription_login` | 在厂商页面授权（设备码 / 回环 PKCE） | Nous Portal、xAI Grok、MiniMax（OpenRouter 换回的是 Key，归下一栏） | `providers/oauth/{registry,service,flows}.py` |
| `official_cli` | 只读官方 CLI 已写下的令牌 | Codex CLI、Qwen Code、Claude Code | `secrets/cli_import.py`（`confirm=true` 才写库） |
| `api_key` | 厂商官网生成的 Key | OpenRouter 及 60+ 预设 | `PUT /api/v1/secrets/{id}` |

三条硬约束，实现时必须照做：

1. **订阅登录与官方 CLI 必须逐项勾选风险确认**才放行（后端 `accept_risk=true` / `confirm=true`，默认拒绝）。
2. **`supported=false` 的来源不进入列表**（Gemini CLI、GitHub Copilot），只留能操作的入口——列表里出现不可点的行就是制造信息。
3. **同一个 provider 允许出现两次**（xAI 订阅 + xAI Key），去重键是 `(id, auth_kind)`，不是 `id`。

能力归属：连上订阅不只换到模型，`secrets_catalog.json` 里 `hermes-image / codex-image / google-image-sub` 带 `capabilities: ["image","subscription"]`，这是「会员还带生图额度」的代码依据；搜索额度则是 `search_registry.py` 四家 Key 的事。两处都在「工具与密钥」统一管理，**不要在连接页再抄一份清单**。
