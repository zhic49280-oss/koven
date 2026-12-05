# Koven 开发模式 · OpenDesign 提示词

## 用法

1. 在 OD 里打开项目 `koven-workbench-v2`（或新建一个），**确认项目里有 `assets/roles/` 8 个 SVG**
2. 模型选 **Claude Haiku 5.5**（便宜、够用）
3. 把下面「提示词正文」整段粘进 OD
4. 如果挂了技能，**在提示词末尾补一句**：
   > 开工前先读 `.od-skills/` 目录下所有 `SKILL.md`（尤其 high-end-visual-design 和 emil-design-eng），按里面的原则做，不要只按模板填空。

---

# 提示词正文（从下一行开始复制）

设计 Koven 桌面应用的「开发模式」工作区页面，1440×900，全新设计。

## Koven 是什么

本地 AI 开发团队工具。用户和"架构师"对话，架构师把任务拆成卡片派给 7 个角色，用户能看到团队怎么干活。

**两种工作模式**（每条对话的属性，可切换）：
- **普通**：一个默认工作区里直接对话，界面不显示工作区，单 agent
- **开发**：用户自己选文件夹作为项目，交给开发团队协作

本次只做**开发模式**。

## 设计目标：必须一眼能答三个问题

1. 现在**谁在干活**？
2. **谁卡住了**，卡在什么？
3. **要我决定什么**？

## 后端真实数据（只能展示这些；没有的字段显示「—」，绝不编）

### 项目 Project
| 字段 | 含义 |
|---|---|
| `name` | 项目名，如 pay-gateway |
| `root_path` | 本地路径，如 D:\Projects\pay-gateway（可中间截断） |
| `vcs_type` | 版本控制类型，通常 `git` |
| `default_base_branch` | 基线分支，如 `main` |
| `default_dod_commands_json` | 完成定义命令列表（可选） |

**实时探测**（ProjectGitStatus）：`current_branch` 当前分支、`is_dirty` 是否有未提交改动、`head_sha`、`unborn_head`（尚无 commit）

### 会话 SwarmSession
| 字段 | 含义 |
|---|---|
| `id` / `title` | 会话 |
| `project_id` | 所属项目 |
| `status` | 状态字符串 |
| `agent_mode` | `chat`（普通）/ `collab`（协作）|
| `session_branch` / `base_branch` | 会话分支 / 基线分支 |
| `workspace_path` | 工作区路径 |

### 卡片 Card（任务）
| 字段 | 含义 |
|---|---|
| `id` | 卡号，如 T-104 |
| `title` / `goal` | 标题 / 目标 |
| `role` | 负责人：architect / researcher / frontend / backend / security / docs / verifier |
| `status` | **6 种，互斥**：`contract`（锁契约）/ `developing`（开发中）/ `review`（待审阅）/ `done`（完成）/ `blocked`（阻塞）/ `interrupted`（中断）|
| `blocked_reason` | **阻塞原因**（可选，阻塞时有值）|
| `last_rejection_reason` | 上次被打回的原因（可选）|
| `attempt` / `rejections` | 第几次尝试 / 被打回次数 |
| `ownership_json` | 负责的文件列表（可选）|
| `depends_on_json` | 依赖的卡号列表（可选）|
| `evidence_status` | 证据状态：`ok` / `stale` / `missing` |
| `worktree_branch` / `base_commit_sha` / `head_commit_sha` | 分支与提交 |
| `created_at` / `updated_at` | 时间戳（epoch 毫秒）|

### 团队成员
| 字段 | 含义 |
|---|---|
| `role` | 7 个角色之一 |
| `presence` | `online` / `offline` |
| `activity` | `reading` / `writing` / `running_cmd` / `searching` / `thinking` / `blocked` / `idle` / `done` |
| `last_active_at` | 最后活跃时间（epoch，可选）|

### 协作板消息 BoardMessage
`kind` 取值：`handoff`（交接）/ `question`（提问）/ `answer`（回答）/ `block`（阻塞）/ `unblock`（解阻）/ `review_request`（请求复核）/ `review_result`（复核结果）/ `decision`（决策）

字段：`seq`、`author`、`to_roles`、`body`、`created_at`

### 会话用量
| 字段 | 含义 |
|---|---|
| `context.used_tokens` / `context.window` / `context.ratio` | 上下文已用 / 窗口 / 比例 |
| `cache.hit_ratio` | 缓存命中率 |
| `speed.tokens_per_second` | 生成速度 |
| `model.provider` / `model.model` | 模型来源 |

**null 规则（重要）**：会话没调用过模型时这些字段是 `null`，界面显示「未知」，**不要补 0**。窗口查不到时也显示「未知」。

## 角色头像资产

`assets/roles/` 下有 8 个 32×32 像素精灵 SVG，已内联颜色：

| 文件 | 角色 |
|---|---|
| `architect.svg` | 架构师（总控、派活）|
| `researcher.svg` | 研究员（查资料）|
| `frontend.svg` | 前端 |
| `backend.svg` | 后端 |
| `security.svg` | 安全 |
| `docs.svg` | 文档 |
| `verifier.svg` | 验收 |
| `all.svg` | 团队总览 / 项目标记 |

用 `<img src="assets/roles/architect.svg">` 引用，**必须加 `image-rendering: pixelated`**。

## 硬边界（只有这 7 条）

1. **信息不重复**：同一个信息只能出现在一个区域。时间轴回答「发生了什么」，右栏回答「现在怎样」，看板回答「全局结构」。
2. **主对话只显示架构师**，只允许 `派发 / 完成 / 阻塞` 三类事件进入时间轴；成员之间的对话（question/answer/handoff）不进主对话。
3. **不编数据**：字段没有就显示「—」，不要补 0、不要造时间戳。
4. 不许 emoji、不许汉字/字母方块当图标（角色头像除外）。
5. 必须可离线打开，不引外部 CDN。
6. 中文界面，所有小字对比度 ≥ 4.5:1。
7. 开发模式下必须能看出**当前是哪个项目、哪个分支、有没有未提交改动**。

## 设计自由（没有任何比例规定）

栏宽、行高、密度、字号、间距、圆角、色板、图形表达、动效、折叠策略——**全部由你定**。

按你自己的判断做比例和节奏，不要照抄任何模板或框架。你做的每个选择，理由应该是「它能回答上面三个问题」，而不是「别人都这么写」。

## 交付

1. `DESIGN.md`：信息架构表（每个区域负责什么、**故意不放什么**）+ 设计决策与理由 + 数据缺口
2. `index.html`：1440×900 单文件，内联样式，离线可开
3. 自检并报告：三个问题分别靠什么设计手法回答、哪些信息你故意没放及理由、所有文字对比度
