# Koven 0.2.21

普通模式与开发模式真正分家，设置页按 Hermes 的方式重做登录入口，Nous 订阅可以点一下登录了。

## 普通模式 vs 开发模式

- 普通模式：**只有对话**。右侧团队面板不再渲染，侧栏不出现「默认工作区」，也不再有项目列表
- 开发模式：只列**你添加的项目**（默认工作区永远不算项目）；没选项目显示 `选一个项目看它的对话。`
- 一个项目都没有时显示 `还没有项目。添加一个文件夹。`
- 会话列表的「全部 / 进行中 / 阻塞」筛子删掉了；会话行上的状态徽章保留

## 会话与输入框

- 点哪个项目，下面就是**那个项目下的会话**（走后端 `/projects/{id}/sessions`）
- 输入框内容**按会话隔离**：A 输一半、切到 B 是空的、切回 A 还在
- 输入 `/` 出命令菜单：`/new`、`/model <名字>`、`/clear`（只清本地草稿与待发附件）

## 设置 · 登录与订阅

按 Hermes 的语义分成三组：

| 组 | 谁能用 | 怎么登 |
|---|---|---|
| 订阅登录 | Nous Portal、xAI Grok、MiniMax、OpenRouter | 点一下 → 浏览器/设备码 |
| 官方 CLI 登录 | Codex、Qwen、Claude | 先在终端跑官方 CLI（`codex login` / `qwen login` / `claude setup-token`），再点读取 |
| API Key | Fireworks、DeepSeek、OpenAI… | 贴 key |

- **Nous Portal 现在能直接登录**：设备码流程，`client_id=hermes-cli`，登录前必须勾选风险确认
- Claude 走 `claude setup-token` 生成的官方令牌（`CLAUDE_CODE_OAUTH_TOKEN`），不抓登录态
- Gemini / Copilot 标为不支持（官方禁止第三方直连），不提供导入入口
- Cursor / Windsurf 入口删除（品牌已并入 Grok Build / Devin）
- 提供商 logo 补齐：Nous、xAI、MiniMax、OpenRouter、Codex、Qwen、Claude、Gemini 都是真实 logo；Copilot 保持字母块

## 设置 · 角色与团队

角色 / 团队预设 / 权限矩阵**只在开发模式**出现；普通模式里没有这套东西（一个 agent，跟随主模型）。

## 其他

- 全仓品牌收尾：界面与提示词里的 `Dev Swarm` 改成 `Koven`（AI 不再自称「Dev Swarm 的 main 角色」）

## 验证

- 后端 `pytest`：1409 passed / 1 skipped
- 前端 `vitest`：669 passed；`tsc --noEmit` 无错
- 4 个门禁：i18n / ui_copy / schema_sync / import_layers 全 PASS

## 安装 / 更新

```powershell
irm https://github.com/zhic49280-oss/koven/releases/latest/download/install.ps1 -OutFile "$env:TEMP\koven-install.ps1"
& "$env:TEMP\koven-install.ps1"
```

已装 CLI：`koven update`；装桌面壳：`koven desktop install`
