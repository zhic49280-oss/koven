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
| **S2 主线消息类型** | 用户块 / 架构师结论 / 线程卡 / 决策卡 / 收口卡 / 工具行 | `koven-workspace.html` | 6 种消息各有独立组件；一条运行能完整回放 |
| **S3 角色形象** | 8 形态组件，24/40/64 三档，色相注入 | `assets/koven-portraits.js` | 24px 可辨；同一形态换色只变 `--pt-accent` |
| **S4 现场栏与全宽视图** | 在场列表、交接链抽屉、看板/时间线/合并队列全宽 | `koven-workspace.html` | 320px 栏不出现横向滚动；看板列不挤压 |
| **S5 设置重排** | 7 组 14 入口，models+providers 合一屏两视图 | `settings-ia.md` + `koven-settings.html` | `SettingsTab` id 全保留；团队组仅工作室可见 |
| **S6 状态层** | 7 类弹窗 + 抽屉 + Toast + 4 空态 + 4 错误 | `koven-states.html` 01–13 | 每个弹窗 Esc 可关、焦点归还、破坏性操作需二次确认 |
| **S7 契约改造（阻塞）** | `RoleId` 联合类型 → `string` + 角色注册表 | 无稿，需后端一起定 | 能加载第 8 个角色且不报类型错 |
| **S8 边界状态** | 首启 3 步、更新（下载/安装分离）、厂商授权中途态（设备码等待/被拒/过期/state 不匹配/续期失败/Key 401）、附件拖拽、多选批量、窄窗三档 | `koven-states.html` 14–19 + `koven-workspace.html` 标题栏 | 窄窗 820 无横向滚动；被拒与过期都能原地重发码、不重启应用；401 留在行内不弹窗；安装必须显式点 |
| **S9 桌面交互** | 右键菜单（会话/成员/卡片/分支，含一层钻入）、看板拖列（含拒绝规则）、改动审阅（文件清单 + 统一 diff + 已读门禁）、渲染进程崩溃三段兜底、减少动效接线 | `koven-states.html` 20–24 + `koven-workspace.html`（看板/合并队列/改动审阅） | 右键能用 Shift+F10 打开、Esc 逐层退；拖到「完成」被拒并说明缺验收；批准在未全部已读时 disabled；崩溃第 2 次进安全模式、第 3 次只给诊断；开减少动效后交接线不动 |
| **S10 浅色主题** | 72 枚语义令牌的双主题取值；`html[data-theme="light"]` 覆盖；`assets/theme.js` 三态解析；标题栏/入口页/状态页切换控件；设置页主题卡与角色色板重绘 | `tokens.css` + `brand-spec.md` 浅色章节 + 四个 html | 切到浅色后无一处仍用深色底/亮字；`--fg`≥19:1、角色色≥6:1 on `#fff`；`--scrim` 独立于 `--bg`；刷新后保持；`system` 跟随系统实时变；角色色板在切主题后重绘 |
| **S11 模型选择器** | 输入区模型 chip 改为按钮 + 向上弹出的分组选择器（来源分组、搜索、↑↓/⏎/Esc、窗口真值、空/加载/错误/无结果四态、底部作用范围说明）；标题栏与侧栏的设置图标换成齿轮 | `koven-workspace.html`（两个 composer）+ `koven-states.html` 25 | 数据只来自 `GET /providers`；窗口查不到写「未知」不补 200k；选中后两个 composer 的 chip 同步；点击外面/Esc 都关且焦点回按钮；空态有「去连接来源」 |
| **S13 连接与授权重排 + 桌面菜单惯例** | 设置页「连接与授权」从文档式改成结论式（一个状态条 + 三组压缩清单 + 条款折叠）；右键二级菜单改悬停展开；「队长」统一回到后端术语「架构师」；左栏底部账号感入口改为运行状态条 | `koven-settings.html`（连接与授权）、`koven-workspace.html`、`koven-states.html` 20 | 每行只用两段文本（名称+状态事实）；面板说明 ≤28 字；技术标签不进 DOM；相关系数只出现在状态条；悬停「转交给…」即展开、Esc 逐层退；全库无「队长」字样 |
| **S12 用量读数** | 输入区一行：上下文占比（含压缩阈值刻度）/ 缓存命中 / 生成速度 + 点开的详情卡（token 明细、耗时、上次调用、更新时间、来源）；null 规则与琥珀/危险态 | `koven-workspace.html` + `koven-states.html` 26 | 字段与 `GET /sessions/{id}/usage` 一一对应；`used_tokens` 为 null 时整行不渲染；`window` 为 null 显示「窗口未知」；`baseline=estimated` 加 `~`；阈值读 `compression.max_context_ratio` 而非写死 80% |

**S0 → S1 → (S2/S3 并行) → S4 → S5 → S6 → S8 → S9 → S10 → S11 → S12**。S7 独立，别和 UI 混在一个 PR。
S11 只是前端外观就能做完，但「选了模型真的换模型」要等第八节的契约补齐；先做 UI 时把选择结果写到 composer 状态里，标注 TODO 指向第八节。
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
| 模型选择 | 按来源分组、搜索、键盘三键、窗口真值/未知、当前项勾选、底部作用范围；读取中 / 无来源 / 目录失败 / 搜索无结果 | ✅ 25 + `koven-workspace.html` 两个 composer |
| 用量 | 正常 / 估算 `~` / 窗口未知 / 接近阈值（琥珀）/ 超出窗口（危险）/ 新会话不渲染；详情卡 6 行读数 | ✅ 26 + `koven-workspace.html` 两个 composer |
| 授权页信息密度 | 一个结论（已连接 N/9 + 可用模型数 + 三类分项条），条款默认折叠，每行两段文本，技术标签只做 `title` | ✅ 设置页「连接与授权」 |
| 二级菜单 | 悬停即展开、贴主菜单右侧浮出、父项高亮、→ 进入 / ← 或 Esc 退层 | ✅ 工作台 + `koven-states.html` 20 |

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
11. 点输入框左侧的模型 chip：面板向上弹出、贴在 chip 上，搜索「deep」只剩 DeepSeek 两行；↑↓ 走项、⏎ 选中后 chip 文字变了；Esc 关闭且焦点回到 chip；点面板外面也关；
12. 点用量那一行：详情卡向上弹出，六行数字与接口对得上；点「刷新」数字重算不跳位；切到一个窗口未知的模型后，「27%」变成「窗口未知」，条变成虚纹。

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

## 八、输入区：模型选择与用量读数（S11 / S12 的实现口径）

这一节是给实现的人看的，原型里点得通的部分都对应下面的真实接口。

### 8.1 模型清单从哪来

| 用途 | 接口 | 关键字段 |
|---|---|---|
| 来源与模型 | `GET /api/v1/providers` | `id / name / type / enabled / models[] / default_model / credential_kind / has_key / key_source / last_test` |
| 单来源的实时模型列表 | `GET /api/v1/providers/{id}/models` | `provider_id / models[]`（真打供应商 `/models`，失败返回原因） |
| 窗口 | `GET /api/v1/models/meta?provider=&model=` | `context_window`（可能为 `null`，此时 `reason:"unknown"`，不许补默认值） |
| 刷新目录 | `POST /api/v1/models/refresh` | `updated / providers[] / errors[]`（逐 provider 的真实失败原因） |

规则：

1. **只列 `enabled=true` 的来源**，模型取 `models[]`；`default_model` 只用来决定首次选中的那一项，不参与渲染成第二行。
2. 分组标题就是来源名，右侧小标签写 `credential_kind` 对应的入口（订阅 / 官方 CLI / API Key）——和设置页「连接与授权」的口径一致。
3. **窗口查不到就写「未知」**。这是原型里刻意保留的 `na` 样式，因为 Windows 上很多 CLI 来源没有 `model_catalog` 记录；给个 200k 会让上下文占比变成假数。
4. 列表顺序：当前选中 → 最近使用 → 其余按来源顺序。**不要**按字母排，用户找的是「我上次用的那个」。

### 8.2 选了之后真的换模型吗（当前是断的）

- `POST /api/v1/sessions/{session_id}/turns` 的 body 里**没有** `provider_id` / `model` 字段；
- `swarm_sessions` 表也**没有**这两个列；
- 实际调用时 `runtime/agent_runtime.py` 取的是 `provider.default_model`（约 459 行）；
- 前端 `Composer.tsx` 里 chip 注释写得很直白：`the picker itself is not wired yet (data-wired="false")`，点它只是往输入框塞 `/model `。

所以现状是：**chip 是只读装饰，`/model` 只改本地状态**。S11 要把面板做出来，必须先补一条契约，二选一：

- **会话级（推荐）**：`swarm_sessions` 加 `provider_id` / `model` 两列 + `PATCH /api/v1/sessions/{id}`；选择器写一次，后续每一轮都读它。UI 上「只作用于本会话」这句话才成立。
- **单轮级**：`turns` body 加 `provider_id` / `model`，随每次发送带上；适合做「这一轮临时换个便宜模型」的快捷键，但会让每一轮都得记住当前选择。

两条都不做就把面板上线，等于装了一个不接线的旋钮——这是必须提前跟用户说清的。

### 8.3 用量从哪来

`GET /api/v1/sessions/{session_id}/usage?limit=50`，响应（`api/session_usage.py` 的 `SessionUsageOut`）：

```json
{
  "context": { "used_tokens": 53600, "window": 200000, "ratio": 0.268,
               "baseline": "usage", "anchored_at_seq": 12 },
  "cache":   { "prompt_tokens": 52400, "cached_tokens": 15720, "hit_ratio": 0.3 },
  "speed":   { "completion_tokens": 1180, "latency_ms": 25200, "tokens_per_second": 46.827 },
  "model":   { "provider": "anthropic", "model": "claude-opus-4-5" },
  "updated_at": "2026-12-06T04:41:00Z",
  "sources": { "window": "model_catalog", "usage": "llm_requests" }
}
```

渲染规则（原型已按此实现，**实现时不要放宽**）：

| 情况 | 显示 |
|---|---|
| `context.used_tokens = null` | 整行不渲染（新会话），不是 `0/0` |
| `context.window = null` | 「窗口未知」，不给分母、不画百分比，条改虚纹 |
| `context.baseline = "estimated"` | 百分比与 token 数前加 `~` |
| `ratio > 1` | 写「超出」，条画满，详情里给「超出 N token」，不要写 190% |
| `cache.hit_ratio = null` | 不渲染缓存段（`0` 是真 0，照实显示） |
| `speed.tokens_per_second = null` | 不渲染速度段 |
| 全部为 null | 整行隐藏 |

- **阈值不是 80%**：读 `compression.max_context_ratio`（`storage/app_config.py` 默认 `0.75`，API 允许 `0.1–0.95`，设置页给的是 `0.8 / 0.95` 两档）。条上的竖线就是这个值，改设置要跟着动。
- **刷新时机**：打开面板时读一次 + 每轮 run 结束（WS 完成事件）读一次。**不要**挂 `setInterval` 轮询——这个接口每次都开一次 DB 连接（`api/session_usage.py` 的 `_load_usage`）。
- 已经有一半了：`apps/desktop/src/lib/chat/sessionUsage.ts` 的 `formatUsageLine / usageDetailRows` 就是这套规则的纯格式化，目前只被 `/usage` 命令用。S12 应该**复用这两个函数**渲染常驻行与详情卡，不要再写一遍数字格式化。

### 8.4 视觉上的两条硬约束

1. **一个输入区只有一处主操作**：发送键是实心 teal，chip 和用量都是 `--surface-2` 的弱按钮，`aria-expanded` 时换成 `--ac-tint` + `--ac-line`。不要给 chip 也上实心色。
2. **两个浮层都向上弹、都贴着自己的触发器**：选择器 `left:0`，详情卡 `right:0`，底部 `calc(100% + 8px)`。不要做成居中模态——这两个都是「边看边选」的工具，不是要打断的动作。

## 九、文案契约（这条不写，AI 一定照抄稿里的说明文字）

### 9.1 为什么会被照抄

设计稿里的文字没有「等级」。稿子里 `<p>` 既可能是产品要显示的副标题，也可能是给人看的解释，实现时看到 `<p>` 就搬 `<p>`——于是设置页 9 行里 9 条使用说明全进了产品。

**稿里的文案是「示意」，不是「交付物」。** 实现时唯一来源是 `apps/desktop/src/i18n/zh-CN.ts`（没有就新建），一行文案一个 key。

### 9.2 三条预算（超了就拆，不是缩字号）

| 位置 | 上限 | 只允许写 |
|---|---|---|
| 页面 `desc`（标题下） | 28 字 | 这个页面在做什么 |
| `panel-head` 说明 | 28 字 | 为什么要这样设计 |
| 列表行副标题 | 22 字 | 事实（状态、到期、路径、探测码） |
| 按钮 | 6 字 | 动词 |
| 技术信息（API 路径、OAuth 流程名、字段名） | 不进 DOM | `title` / hover / 文档 |

**禁止**：>=2 句的段落出现在设置列表里；同一个事实在同一屏说两遍（页面 desc 说一次、panel 说一次、行里再说一次，就是三遍）。

### 9.3 长文案去哪

按信息价值分三档，不要一律删：

1. **操作必需** → 留在行内（比如「确认风险」勾选、设备码倒计时）。
2. **会让人后悔的边界条件** → 折叠进一个 `?` 或「条款与风险」按钮后，默认收起。
3. **解释性背景** → 移出产品，写进文档；产品里只留一句结论。

### 9.4 连接与授权页的对照（已落到稿里）

| 旧 | 新 | 旧文案的去向 |
|---|---|---|
| 顶部「三种入口，按你手上有的东西选」+ 3 列说明 + `GET /providers/catalog` 标签 | 一个状态条：`6/9 来源已连接` + `101 个模型可用` + 三条分项进度 | 三条路径的差异靠分项名自己说清，技术标签降级为 `title` |
| 黄框整段条款（80+ 字） | 默认收起，「条款与风险」按钮展开 3 条短句 | 完整条款进文档 |
| 每组 `h2 + 说明 + 技术标签` 三段式 | 组标题 + `2/3` 计数 + 6 字提示 | 说明去文档 |
| 行内 `名称 + 流程标签 + 长状态 + 能力 chips` | `名称 + 能力标签` / `一句状态事实` | 流程标签进 `title`，长状态拆成 brief |

### 9.5 给实现 AI 的固定段（贴在 S5 / S13 卡片开头）

```
这个稿子的文案是示意，不是交付文本。
1. 所有用户可见文案从 src/i18n/zh-CN.ts 取，禁止从 HTML 直接复制字符串。
2. 设置列表行：名称 + 一行事实，不超过 22 字；成段解释不要进 DOM。
3. 面板说明不超过 28 字；超出就拆成 `?` 折叠。
4. 技术标识（API 路径、OAuth 流程名、字段名）只放 title 或注释。
5. 改完自检：`grep -rE '<p>[^<]{40,}</p>' src` 应为空。
```


## 十、排版契约（设置页 v2 改的就是这一层）

上一版被说「像后台模板」，原因不在配色，在版式：十几处字号全挤在 9.5–13px 之间，每个分区又都包一张圆角卡片，于是满屏是同等重量的灰字和白框。v2 把「卡片」换成「手册」：一条发丝线分区，序号挂在左侧栏沟，正文从同一条竖线起排。

### 10.1 四条硬规则

| # | 规则 | 为什么 |
|---|---|---|
| 1 | 字号只有四级：26（页标题）/ 15（分区标题）/ 12.8（行标签）/ 10.5（事实与注释） | 三级以内才叫层级；9.5/10/10.5/11/11.5/12/12.5/13 这种差 0.5px 的堆叠等于没有层级 |
| 2 | 分区不包卡片，只留一条 `1px` 上边线 + 24px 内距 | 卡片一多，用户就在读「框」，不在读「设置」 |
| 3 | 行是 `172px 标签列 + 1fr 控件列`，控件左对齐 | 右贴边会让眼睛在宽行上来回跑；固定标签列让所有控件落在同一条竖线上 |
| 4 | 分区序号 `01/02/03` 用 mono 挂在栏沟里（`left:-34px`），正文 `padding-left:34px` | 让「第几块」可数，也给左侧留出对齐锚点 |

### 10.2 v3 追加：删掉第二行解释

上一版每行标签下面还有一句小字，页标题下面还有一句副标题，读起来像说明书。v3 的处理是「结构上不留位置」：

| 位置 | v2 | v3 |
|---|---|---|
| 页标题下 | `<h1>` + 一句副标题（`desc`） | 只有 `<h1>`，字段 `desc` 从数据结构里删掉，渲染层也不留 `<p>` |
| 分区头 | 标题 + 一句解释 | 标题 + 右侧 mono 计数/路径（`6 / 9 来源`、`/sessions/{id}/usage`） |
| 行 | 标签 + 副标题 + 控件 | 标签 + 控件 + `.rnote` 事实注记（≤ 8 字，只放数据：`重启生效`、`秒`、`不含密钥`） |
| 分组头（订阅/CLI/Key） | 标题 + 计数 + 一句提示 | 标题 + 计数 |

结果：设置页 13 屏可见文字合计 2910 字（单屏最长 682，是模型下拉的选项名）；行里不再有第二行句子。角色页的向导提示也一并压到 8–12 字（`形态共用，颜色跟角色`、`与已有角色至少相差 20°`）。

判断标准只有一条：**这句话删掉，用户会不会做错操作？** 不会删，会就改成 8 字以内的值。

### 10.3 明确禁止（实现时不要「加回来」）

- 不要用组件库的 `Card` 包设置分区——一个 Card 就让第 2 条失效。
- 不要用字母方块当品牌标识（`C` / `Q` / `A`）：那是加载失败的占位图长相。要么用真品牌 mark，要么只写名字。
- 状态不要用带底色的胶囊（`已连接` 外面上绿底圆角）：`6px` 方块 + 词，颜色只承担语义。
- 一个视口内只允许一个实心主按钮；行内动作一律 ghost（文字按钮）。
- 不要给每个标题配图标。
- 解释性句子不写进 `<p>`（见第九节）。

### 10.4 三处必须照抄的数值

- 行：`padding:9px 0`；两行内容的行约 53px，单行约 36px。
- 发丝线用 `--rule`（深 `oklch(29.5% .03 261)` / 浅 `oklch(86% .008 261)`）。不要用 `--line-soft`：浅色下它在白底上只有 1.1:1，等于没画。
- 小字颜色下限：深色主题 `--fg-3`（4.86:1）以上；`--fg-4` / `--fg-5` 只能画线，不能写字。

### 10.5 自检

```
grep -c "border-radius:1[0-9]px" src/settings/**/*.tsx   # 分区不该再有圆角容器
grep -rnE "font-size: *(9\.5|10\.5)px" src/settings      # 只允许出现在 mono 注释位
```

### 10.6 三个文件的对应关系

| 稿 | 落地 |
|---|---|
| `koven-settings.html` 的 `/* 排版 v2 */` 段 | 直接成为 `src/theme/settings.css`，不要在组件里写内联间距 |
| `.meter` 分段进度条 | 4 行能力共用同一个组件，宽度由 `ratio` 决定，不用 `<progress>` |
| `.conn` 四列（22 logo / 名称+事实 / 76px 状态 / 动作） | 状态列定宽是关键，否则 9 行的状态词对不齐 |

### 10.7 服务商标识：用真 logo，不要字母方块

真资产在仓库里：`apps/desktop/src/assets/providers/*.{png,ico}`（60 余个）与 `apps/desktop/src/assets/tools/*.png`。稿里已把它们统一成 96×96 的 PNG 放在 `assets/providers/` 与 `assets/tools/`：

- **透明底图形**：合成到 66% 内边距的圆角底板上；墨色浅（亮度 > 170）用深板 `#141B26`，墨色深用白板 `#FFFFFF`。这样浅色主题的 `Anthropic` 白 mark 和深色主题的 `GitHub` 黑 mark 都不会消失。
- **自带满底图形的**（`openrouter` / `tavily` / `firecrawl` / `fal` / `xai`）：只做圆角裁切，保留原底色。
- 渲染尺寸 22px（连接行 / 密钥行）与 26px（标题栏连接 popover）；`object-fit:contain`，外圈 `1px` 描边 `color-mix(in oklab, var(--fg-max) 13%, transparent)`，保证深底上的深色标仍有边缘。

**禁止**：字母方块（`N` / `C` / `Q` / `A` / `通`）、用角色色给服务商上色、用 `flag`/emoji 代替。落地时从 `assets/providers/<id>.png` 引用，不要在 React 里再画一次。
