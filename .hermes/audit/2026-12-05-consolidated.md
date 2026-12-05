# Koven 全仓审计（2026-12-05，只读三个子代理的真实输出汇总）

审计基线 `main@2e9c431`。三条审计线：后端一致性、前端（图标/清单/拖动/状态）、文档 vs 代码。
下面按“必须修 / 该修 / 待决定”分组；每条都有 `file:line`，原始报告见
`cache/delegation/live/deleg_a1608bd8/task-{0,1,2}.log`。

---

## P0 必须修（会直接骗到用户或改坏东西）

### 1. catalog 去重吞掉了 API Key 入口（已在本批修掉）
- 原实现按 `id` 去重，实测 `anthropic` 只剩 cli、`xai` 只剩 oauth、`openrouter` 只剩 OAuth，
  三家的 Key 入口从统一目录消失（`providers/catalog.py:149-157`）。
- 已改为按 `(id, auth_kind)` 去重：70 条，`anthropic`=api_key+cli、`xai`=api_key+oauth、`openrouter`=api_key+oauth。
- 测试 `tests/test_provider_catalog.py` 10 passed。

### 2. 聊天主链路绕过 ToolSandbox（安全）
- `docs/ARCHITECTURE.md:92` 写“所有工具执行只走 `runtime/tool_sandbox.py`（4 道防线）”。
- 实际：`api/swarm_service.py:1195-1214` 注释明说“用 harness 的注册表，不是 ToolSandbox”，
  `:1260-1280` 交给 `harness.loop.run_turn`，`harness/executor.py:334-379` 直接构造 ToolContext 调 handler。
- 后果：chat 路径没有 ownership / Write-Before-Fresh-Read / 路径围禁 / 后置重扫，
  只剩两条相对路径 + 危险命令检查，而 `ownership=("**",)`（`swarm_service.py:1230-1232`）等于全放行。

### 3. 17 个设置在 UI 上可调、运行时完全没人读
证据在 `api/system_config.py` 白名单 vs 全仓 grep：
`streaming.enabled`、`compression.max_context_ratio`、`compression.keep_recent_turns`、
`model.reasoning_effort`、`approvals.destructive_commands`、`delegation.*`(4)、
`terminal.shell` / `terminal.timeout_s`、`browser.headless` / `browser.timeout_s`、`tools.computer_use`。
- 其中 `compression.max_context_ratio` UI 默认 0.75，运行时固定 0.80（`runtime/interfaces.py:47`）；
  保留轮次 UI 12 / `worker_loop.py:87` 常量 10 / `memory_compactor.py:53` 默认 8 —— 三个数。
- `approvals.destructive_commands` 是硬编码：`Guardrails(policy, approvals="deny")`（`swarm_service.py:1262`）。

### 4. 状态造假（“已连接 / 已登录 / 已配置”）
- 标题栏“已连接”只在启动时算一次，引擎中途挂掉仍显示已连接（`App.tsx:98-102,217,224`）。
- OAuth“已登录”只看内存 session，引擎重启后即使 `provider_ready=true` 仍显示“未登录”（`service.py:470,478,762`）。
- 密钥 `configured=true` 但 `masked=""`：解密失败被吞（`secrets/service.py:76-96`）。
- 三张订阅图卡（`secrets_catalog.json:299-335`）的 ref 无任何写入者，状态永远“未配置”，也不能删除。
- `capabilities` 的 files/terminal/search 恒为 `available=True`，只有 browser/computer_use 有真探针（`api/capabilities.py:57,339-342`）。

### 5. 角色模型路由是死的
- `RoleProfile.provider_id/model` 可写，但 `KovenOrchestrator` 构造时从未注入 `role_routing`
  （`swarm_service.py:1000-1015`），`resolve_role_route` 只读空表（`core/orchestrator.py:1907-1922`）。
- 团队预设用 `provider="google"`（`roles/team_presets.py:113`、`roles/profiles.py:287`），
  而目录里只有 `gemini`（`provider_presets.json:473`）。

---

## P1 该修（同一概念多份清单）

| 概念 | 份数与位置 | 冲突 |
|---|---|---|
| 官方 CLI 源 | `cli_import.py:164-231` 5 源 / `cli_agent.py:112-223` 7 个 CLI_SPECS / `catalog.py:109-113` 3 行硬编码 | `claude` vs `anthropic` 两套 id；gemini/copilot 一处 unsupported 一处可用 |
| 模型清单 | `provider_presets.json`(63 preset/68 models) / `roles/profiles.py:233-320` / `roles/team_presets.py:103-145` / 实时 `/providers/{id}/models` | `gpt-5`、`claude-opus-4-1` 在预设里 0 命中 |
| 搜索源 | `search_registry.py:84-113`(4) / `web_search.py:136-142`(5) / `app_config.py:63-70`(6) | `/search/providers` 只认 4 家；主源还双写 `config/search.json` 与 `config.yaml` |
| MCP 服务器 | `mcp_catalog.py:77-208`(10) / `config/mcp_catalog.json`(5) / `mcp_launcher.py:15-19`(3) | JSON 自己注释要求同 id，实际差 5 条 |
| 工具清单 | `TOOL_ACTIVITY` 21 / `ATOMIC_TOOL_NAMES` 10 / 各模块 SPECS / capabilities 6 组 | 两表已漂移（`koven_delegate` 只在 base） |
| 配置默认值 | `app_config.py:73-134` / pydantic 默认 / `layout.py` 两套 YAML 模板 | 同一默认值 3 份，只能手工同步 |
| 图标 | `assets/providers`(62) / `assets/tools`(12) / `assets/brand`(1) | 4 组 md5 相同（moonshot、minimax、openai.ico、gemini.png） |

## P2 文档

- `ARCHITECTURE.md` 7 条空话：TanStack Query 从未使用、`src/api/queries.ts` 不存在、`ROLE_CATALOG` 不存在、
  “没有隐式全局状态” 与 `swarm_service.py:773` 单例矛盾、“最小集合 check_import_layers + pytest” 与 AGENTS 四门禁冲突。
- 扩展点章节大面积指错文件：`curated_catalog.py` / `mcp_manager` / `EVENT_TYPES` / `ProviderType` / `test_roles.py` 都不存在。
- 未记载的事实标准：`providers/catalog.py`、`harness/` 层、`secrets/` 层、`core/db_async.py`、`window.ds` 实际 12 个方法。
- DB 镜像缺 5 张表 DDL：`friction_signals` / `evolution_proposals` / `evolution_snapshots` / `role_profiles` / `card_rejections`。
- api 层违反自己的规约：`api/providers.py:265-266,280-281,557,618,690` 直接 httpx + gateway；`api/app.py:70-78` 写日志文件。

---

## 本批正在做的修复（子代理，未合并）

1. 设置页三栏消费 `/providers/catalog`（按 surface 分组，允许同一 provider 两栏出现）
2. 图标统一到 `assets/providers/<id>`：删 4 组重复、抓图脚本按 catalog、新增 `scripts/check_assets.py`
3. `scripts/check_settings_consumers.py`：UI 有、运行时无消费点 → 构建红
4. 后端接线：`streaming.enabled` 真生效；压缩阈值/保留轮次接到 `worker_loop` 的真实判定点

## 待你决定

- 17 个假开关里，哪些要**接线**、哪些要**从 UI 删掉**（我建议：streaming/compression 接线；terminal/browser/delegation/approvals 四项要么接要么删，别留着）
- `harness` 绕过 ToolSandbox：是把 chat 改回走 sandbox（安全但要改执行路径），还是把 sandbox 的四道防线下沉进 harness？这属于架构决定，需要你拍板。
