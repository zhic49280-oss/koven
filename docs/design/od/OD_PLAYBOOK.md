# OD 视觉稿作业手册（OpenDesign 出稿 · worker 执行）

> 适用：`P0-02`（OD-01~OD-07）以及 `P4-03`~`P4-06` 的界面稿迭代。
> 本文是**唯一流程**：worker 照此执行，总控只做派单与验收，不代跑。

## 0. 分工（不得越界）

| 角色 | 做什么 | 不做什么 |
|---|---|---|
| `default`（总控） | 写 brief、冻结 token/精灵资产、定义机检门禁、验收签字 | **不亲自调 `start_run` 出图**、不手改 OD 项目里的资产 |
| `worker` | 同步资产 → 调 OpenDesign MCP 出稿 → 自检 → 交回 runId 与文件 | 不擅自改 `tokens.css`/`sprites.js`/`ui.js`，不换模型 |
| `reviewer` | 复跑 `check_od_views.py` + 逐张看截图 + 对照 05 防敷衍红线 | 不替 worker 改稿 |

## 1. 前置：资产同步（每次出稿前必跑）

```bash
cd E:/vscode/dev-swarm-desktop
python scripts/sync_od_project.py            # 仓库 → OpenDesign 项目
python scripts/sync_od_project.py --check    # 应输出 OK，全部一致
```

同步内容（仓库是唯一事实源，OD 项目里是副本）：

| 仓库路径 | OD 项目路径 |
|---|---|
| `docs/design/od/tokens.css` | `tokens.css` |
| `docs/design/od/ui.js` | `ui.js` |
| `docs/design/sprite_preview/sprite_data.js` | `sprites.js` |
| `docs/design/0[2-5]_*.md` | `brief/*.md` |

## 2. 出稿：`start_run` 参数（照抄，不要自由发挥）

```
mcp__open_design__start_run(
  project   = "dev-swarm-desktop",
  agent     = "hermes",            # 本机 Hermes CLI
  model     = "default",           # → deepseek-v4.1-flash (nous)；用户已明确禁止付费 CLI
  skill     = "frontend-design",
  requestId = "<新 uuid4，每张视图一个>",
  prompt    = <见 §3>
)
```

**硬性禁止**：`agent` 用 `claude` / `codex` / 任何外部付费 CLI；`model` 指定 `claude-*`、`gpt-*`、`gemini-*`。
（历史教训：`agent="claude"` 在本机未登录，17s 后 auth 失败，`artifactCount=0`，白白浪费时间。）

## 3. prompt 模板（每张视图一份，控制在 60 行内）

```
为 Dev Swarm Desktop 绘制 <OD-0X 视图名>，交付为项目根目录 `od-0X.html`。

先读：brief/03_ui.md 的 §一、§二、§4.1；brief/05_plan.md 的「4 项产品升级」第 1 条与 P0-02 硬验收。

已冻结资产（只读，禁止修改）：tokens.css、sprites.js(window.SpriteData)、ui.js(window.UI.sprite(role,{size,activity,theme}))。
引入顺序：tokens.css → sprites.js → ui.js。精灵一律用 UI.sprite() 生成，禁止自己画 SVG。

<本张视图的结构化清单：栏宽、页签、卡片、数据文案、必须出现的元素>

硬约束：无 Hermes 品牌；无「N 个子代理」；无「批准开干」；无「记痛点」；右栏只有 Overview|Board|Members 三页签；右栏 min-width: 22rem。
中文业务文案，不要 lorem。

**必须用文件写入工具直接创建 od-0X.html，然后停止。只输出方案/计划而不落文件视为失败。**
```

最后一句是必需的：Hermes agent 曾在 `status=succeeded` 的情况下只回了实现方案、`artifactCount=0`。

## 4. 轮询与判定

- `get_run(runId)` 每 45–60s 一次，最长等 25 分钟；`status=running` 且 mtime 不变 = 在思考，**不要 cancel**。
- 终态判定：
  - `succeeded` **且** `artifactCount >= 1` → 进入 §5
  - `succeeded` 但 `artifactCount == 0` → 重下一单，prompt 末尾追加「上一轮只输出方案未落文件，本轮必须直接写文件」
  - `failed` → 读 `error` 字段；auth/额度类错误**上报总控**，不要自行换 agent

## 5. 机检（自检 + reviewer 复跑）

```bash
python scripts/check_od_views.py --only od-0X    # 硬红线：禁止词、资产引用、必需要素、3 页签、22rem、精灵数
```

人工补充（截图看）：
1. 右栏 3 页签是否真的只有 3 个，且 `Overview` 有 4 KPI + 8 精灵 + Live Activity；
2. 精灵是否带 `data-activity` 且对应动效 class 生效（`architect=thinking` 等）；
3. 中文文案是否像真实业务（不是 lorem）；
4. 视觉是否仍是「极净青绿 + 石板冷灰」，没有回到 Hermes 观感。

## 6. 交付格式

```
视图：od-0X
runId：<uuid>
artifact：<项目根 od-0X.html，bytes>
check_od_views：exit 0 / N 项 FAIL（贴真实输出）
截图：<路径>
遗留：<无 / 具体项>
```

总控只在 `check_od_views.py` exit 0 且截图人工复核通过后，才更新 `docs/PROGRESS.md` 的 `P0-02`。

## 7. 一致性防线

- 所有 OD 视图共用同一份 `tokens.css` / `sprites.js` / `ui.js`；视图内只允许写**布局/该视图特有样式**，颜色一律用 `var(--ds-*)`、`var(--role-*)`，禁止硬编码 hex。
- 视图之间不允许各自定义新的 section 类名前缀（沿用 `.ds-*`）。
- 角色色值只有一个来源：`sprites.js` 的 `ROLE_CATALOG`（当前 frontend = `#db2777` / `#f472b6`）。
- 出稿后跑 `python scripts/sync_od_project.py --check`，若报 DRIFT 说明有人改了 OD 项目里的资产，**以仓库为准覆盖**。
