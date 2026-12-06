# 新 UI 实现与缺口

> 唯一视觉源：`docs/ui-redesign/`。实现全部在 `apps/desktop/src/ui/`；
> `ui/design/**` 是从设计稿生成的，不得手改（`scripts/check_ui_design_source.py`）。
> 本文只记两件事：**哪些设计能力后端还不支持**、**哪些设计稿没有但后端已有**。

## 已实现

| 设计稿 | 位置 | 真实数据/接口 |
|---|---|---|
| 工作台（日常 / 工作室 / 看板 / 时间线 / 合并队列 / 命令面板） | `ui/workspace/**` | projects / sessions / snapshot / git-status / WS；⌘K 面板已接 |
| 设置中心 14 屏（深/浅/system，含新建成员/断开连接 modal、preset-strip） | `ui/settings/**` | config / providers / oauth / presets / tools |
| 首启三步 | `ui/FirstRun.tsx` | providers / team-presets |
| 状态层 01–13（弹窗/抽屉/Toast/空态/错误/骨架/表单/状态图形） | `ui/states/**` | 设计稿 DOM/class，含真实删除/中断/合并回调 |
| 业务弹窗 02–07（删除/移除成员/审批/中断/新建成员/合并门禁/预算） | `ui/states/dialogs/**` | 见下表 |
| 边界 S8（更新/授权六态/附件拖拽/批量/窄窗） | `ui/boundary/**` | 授权、附件、批量删除/归档已接线 |
| 桌面 S9（右键/拖列/diff/崩溃/减少动效） | `ui/desktop/**` | 复制、删除、崩溃日志已接线 |

## 设计有、后端无（UI 保留，`data-wired="false"`）

| 能力 | 现状 |
|---|---|
| 更新通道（检查/下载/安装/重试） | 无端点；不显示版本号，按钮 disabled |
| 命令审批 | 无审批端点；三选项与作用域保留 |
| 移除成员 / 新建成员 | `roles.py` 只有单人 GET/PUT，无增删；RoleId 仍 7 值枚举 |
| 合并门禁的类型检查/测试结果 | 只有冲突文件是真实数据；不伪造 pass |
| 预算预警 | 无账单端点；只显示真实 `estimated_cost_usd / max_run_cost_usd`，缺失显示未知 |
| 看板拖列后的状态写回 | 无卡片状态变更端点；拖起→回弹并提示 |
| 改动审阅的接受/拒绝 | 无 diff 端点；diff 行只来自宿主，按钮 disabled |
| 会话右键：打开/重命名/分叉/归档 | 无对应端点；复制 ID、删除已接线 |
| 消息右键：引用/重跑/查看改动/删除 | 无端点；复制已接线 |
| 文件右键：打开/显示/改动/丢弃 | 文件写回未接线；复制路径已接线 |
| 会话批量端点 | 逐条串行 DELETE / PATCH 归档 |
| 附件服务端删除 | 发送前本地撤销，引擎无 DELETE |

## 后端有、设计稿没有入口

| 能力 | 建议 |
|---|---|
| `POST /sessions/{id}/export` | 会话导出，设置/右键可加入口 |
| `POST /sessions/{id}/compact`、`/prune`、`/reground` | 目前只在旧 API/CLI；新 UI 未暴露 |
| `GET /sessions/{id}/usage` | 日常侧卡已用部分字段，明细页未做 |
| `POST /runs/{id}/advance` | 看板推进动作没有设计入口 |
| `POST /auth/ws-ticket` | 已用于 WS；无 UI 入口（正常） |

## 验证边界

- 单元/组件测试覆盖新 UI 行为；未做 Electron 端到端自动化（右键/拖拽需前台窗口）。
- 深浅两套已在真机切换验证；设置、工作台、工作室截图见交付记录。
