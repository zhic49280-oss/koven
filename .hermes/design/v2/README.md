# Koven 工作区设计稿 v2（Open Design 产出）

来源：Open Design MCP，项目 `koven-workbench-v2`（未触碰已有 `dev-swarm-desktop` 项目）。

## Run 记录

| 项 | 值 |
|---|---|
| 请求 runId（策略链入口） | `01e345e5-1725-4dc5-b28a-8ac7b5021f5a` |
| 实际产出 runId（produce 阶段） | `cc1690c7-2fdb-43d6-939b-1af02775cfc6` |
| agent / 模型 | `hermes` / `default` |
| 结果 | `succeeded`，`deliverableValid: true`，artifact `index.html` |
| 落盘时间 | 2026-12-05 18:07（+08:00） |

失败过的两次（仅记录，非交付物）：

- run `d61dada4-6c9b-467b-8cfe-e86d153138ec`（agent `claude`）：`AGENT_EXECUTION_FAILED` / `auth_required` —
  "Claude Code could not authenticate."
- run `8634e4d5-e87a-4765-9448-b4a82d0af3ff`（agent `amr`，deepseek-v4.1-flash）：
  `AMR_INSUFFICIENT_BALANCE` — 账户余额不足。

## 两版信息架构

**variant-a.html — 对话中枢（conversation-first）**
三栏：左=会话列表（状态过滤/分支/最近活动/任务数）；中=与架构师的对话（工具调用折叠行、事件行、
模型选择器 + 停止/引导 composer、键盘提示）；右=固定抽屉，用页签在 团队 / 派单 / 消息 / 产物 / 用量
之间切换。团队在场状态与每人当前任务常驻右栏顶部。

**variant-b.html — 派单台（orchestration-first）**
同样 1440×900，但把「谁在干什么、依赖谁、谁复核谁」提到首屏：顶部一行会话用量条（上下文占用、
缓存命中、速度、时长、合并进度）；主区是 7 名成员泳道看板，卡片标注 派自 / 依赖 / 复核，并用连线
画出依赖；底部左右分栏为「合并队列」（MR 状态 + 标记通过/合并/等待检查）与「团队消息」（按
问题/回答/交接/阻塞过滤，标出提问者→回答者）；右栏才是与架构师的对话 + composer。

两版共用同一份 `data.js` 数据模型，布局不重复。

## 文件

- `variant-a.html` / `variant-b.html` — 单文件自包含（原 OD 的 `index.html` + `data.js` + `app.js` 已内联），
  双击即可离线打开；文件末尾一小段脚本把该文件固定到对应方案（A 默认即 A，B 会点击方案 B 切换按钮）。
- `variant-a.png` / `variant-b.png` — Playwright + 本机 chromium-1248，1440×900，无 console error。
- `shoot.js` — 生成上面两张截图的脚本（`node shoot.js`）。

## 已知限制

- 文案里的数字均为方案示意（顶栏标注「样例数据」），不是真实测量值；缺数据处显示「未知」。
- UI 未接 Koven 现有 `theme/tokens.css`，属于设计探索稿，落地时需按仓库令牌重写颜色/字号/圆角。

## 会话视图层次化（2026-12-05 第二轮，无 OD run）

用户反馈「会话模式不像看板那样有颜色和层次」。**没有再启动 OD run**（连续 `start_run` 会让 OD 失稳），
直接改 `variant-c.html` 本体；左栏会话列表本轮未动。改动：

| 区域 | 改动 |
|---|---|
| 令牌 | 新增状态别名 `--st-live/-soft`、`--st-review/-soft`、`--st-blocked/-soft`、`--st-idle`、`--st-offline`、`--st-handoff`，全部指向已有色值，颜色只有一个事实源 |
| 中栏消息 | 架构师每条消息左侧 2px 角色色条（`--tone`）；用户气泡改浅绿底 + 绿色左侧条 |
| 工具行 | 按状态整行着色：成功=淡绿+绿条、失败=淡红+红条、运行中=淡蓝+呼吸蓝点（`.tool-live`）、阻塞=淡橙 |
| 事件行 | 派发=蓝、完成=绿、阻塞=橙，统一为「彩色胶囊 + 左侧 2px 条 + 同色图标」 |
| 右栏成员 | 工作整行 `--st-live` 6% 底 + 3px 实心绿条；28px 角色色块头像（12% 底 + 实色图标）；状态拆成胶囊（工作中/已运行/空闲/离线）+ 独立时长 |
| 右栏活动 | 独立 `--surface-2` 容器，1px 分隔 + 24px 间距；时间固定 42px 右对齐、类型彩色胶囊 + 同色 4px 圆点（提问蓝/回答绿/阻塞橙/交接紫） |
| 顶部用量 | 进度条 3px→4px 全圆角；上下文 >80% 时数值与进度条转橙；纯文字值（如「未知」）降为 11px，数字为 13px |

实测（`node shoot-c2.js`，1440×900，无 console error，body 无滚动）：成员 7 行，行内**带底色元素 21 个、
带边框元素 7 个**（改动前为 0）；活动 8 行，时间列实测均 42px。

样例数据说明（仅为让状态可被看见，不是真实测量）：
`S-418` 的上下文占用改为 `172800 / 200000`（86%）以展示 >80% 橙色态；新增一条 `kind: "done"`
的「完成」事件，用于呈现第三种事件色。

已知偏差：本稿 `.role-architect` 是靛蓝 `#3b4ca8`（不是产品令牌里的琥珀），消息色条沿用该值；
若落地按琥珀，只需改 `.role-architect` 一处。`--st-handoff` 紫取自 `.role-docs --tone` 的既有值。

新增文件：`variant-c-rail.png`（右栏 300×900 细节图）、`shoot-c2.js`（同时产出两张图并打印上述计数）。

