# 设置信息架构（重排后）

> 目标：不动功能，只换分组与入口。原 15 个 tab 合并为 14 个入口、7 个分组。
> 口径修正：**没有 Koven 账号**，`account` 页 = 厂商授权（订阅登录 / 官方 CLI / API Key 三类入口）。详见文末。
> 现有实现见 `apps/desktop/src/components/settings/navModel.ts` 与 `stores/settingsStore.ts`。

## 映射表

| 新分组 | 新入口 | 对应原 tab | 说明 |
|---|---|---|---|
| 工作台 | 通用与外观 | `general` | 主题、字号、语言、启动恢复、更新通道、数据目录、诊断 |
| 工作台 | 网关与连接 | `gateway` | 端口、自动启动、局域网、访问令牌、允许来源、连接日志 |
| 能力来源 | 模型与路由 | `models` + `providers` | **合并为一屏两视图**：模型分配 / 来源与模型；来源状态决定模型能否被选 |
| 能力来源 | 连接与授权 | `account` | 三类入口（订阅登录 / 官方 CLI / API Key）+ 风险确认 + 连接后能力 + 额度归属 |
| 智能体 | 对话与上下文 | `chat` | 系统提示、上下文上限、压缩、流式、温度、轨迹显示 |
| 智能体 | 权限与工作区 | `permissions` | 四能力三态、工作区模式、危险命令、允许目录、合并门禁 |
| 智能体 | 记忆 | `memory` | 开关、自动写入、检索条数、条目、导出/清空 |
| 团队（仅工作室） | 角色与预设 | `roles` | 成员列表 + 形象/职责/模型三步 + 色相门禁 + 团队预设 + 新建成员 |
| 运行环境 | 终端与浏览器 | `runtime` | shell、工作目录、超时、浏览器、无头、代理 |
| 运行环境 | 子代理 | `delegate` | 并发、默认模型、超时、委派边界、重试 |
| 运行环境 | 搜索 | `search` | 提供方、密钥、条数、抓正文、安全搜索、站点规则 |
| 工具与扩展 | 工具与密钥 | `tools` | 8 个原子工具开关、4 个密钥、命令允许名单 |
| 工具与扩展 | 扩展 | `extensions` | 已安装列表、权限、启停、安装、安全策略 |
| 关于 | 关于与更新 | `about` | 版本、更新通道、变更记录、许可、诊断、重置 |

## 重排依据

1. **合并重复入口**：`models` 与 `providers` 原本是两个 tab、同一件事，现在一屏两视图，切换不丢状态。
2. **按任务分组，而不是按系统**：终端/浏览器/子代理/搜索同属「跑起来要用的环境」；工具与密钥/扩展同属「能力」。
3. **团队保留模式过滤**：`navGroupsForMode` 的 `team` 规则不变，普通模式仍不出现；入口上加「仅工作室」标记，避免用户以为丢了。
4. **顺序即键盘顺序**：分组重排会改变 Tab 键遍历，实现时以本表顺序为准。

## 实现注意

- `SettingsTab` id 全部保留，只改 `NAV_GROUPS` 的 `tabs` 归属与分组 label；不需要迁移配置数据。
- `models` 屏加一个 `pane: 'assign' | 'providers'` 的本地状态，`providers` tab 从导航移除但保留组件与测试。
- 角色页把「团队预设」并入 `roles`，不再单独占一个 tab；`PresetList` 直接复用。
- 色相门禁只是提示，不阻断保存；后端保存时仍需二次校验（前端不能作为唯一防线）。
- 「添加成员」依赖 `RoleId` 从联合类型改为 `string` + 角色注册表，属于 P4 契约改动；当前原型里的新建入口是设计目标，未接后端。

## 账号口径（重要）

`account` 页原来叫「登录与订阅」，画的是自有账号（邮箱、Pro、设备、退出登录）。**Koven 没有账号体系**，这个页面必须按厂商授权重做：

- 唯一事实源是 `GET /api/v1/providers/catalog`（`backend/koven/providers/catalog.py`），前端**不允许**再维护一份清单；
- 三类 `surface`：`subscription_login`（Nous / xAI / MiniMax）、`official_cli`（Codex / Qwen / Claude）、`api_key`（OpenRouter + 预设）；
- 去重键是 `(id, auth_kind)`：xAI 可以同时有订阅登录和 Key，两行都要留；
- `supported=false`（Gemini CLI、GitHub Copilot）不进列表，只出现在说明里；
- 订阅登录与官方 CLI 每项都要勾选风险确认，按钮才解锁（后端 `accept_risk` / `confirm` 默认拒绝）；
- 额度不在本地：只有 `GET /sessions/{id}/usage` 的实测 token。页面显示「未接入读数 / 按 Key 计量 / 按账号计量」，不补百分比与金额。

命名：nav 分组 `能力来源`，两个入口 `模型与路由`、`连接与授权`；`SettingsTab` id 仍是 `models` / `account`，不改 id 就不会碰配置迁移。
