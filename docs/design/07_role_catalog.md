# Dev Swarm Desktop — 角色编制与精灵预设规范（07 号文档）

> 回答两个产品问题：**角色能不能增删调整**（能）与**新角色用什么外观**（从预设精灵库选，不让用户自己画）。
> 与 `01`/`03` 冲突时以本文件为准；`P2-01`（建表）、`P3-01`（角色档案）、`P4-05`/`P4-06`（阵列与配置中心）按此实现。

---

## 1. 角色 = 配置数据，不是代码常量

内置 7 角色降级为**只读基线**（`builtin: true`），用户可 `clone` 出 `custom` 角色并改：

```jsonc
{
  "id": "data-entry",              // slug，唯一；内置为 architect/researcher/frontend/backend/security/docs/verifier
  "name": "数据录入",
  "title": "Data Entry",
  "builtin": false,
  "archived": false,               // 软删，见 §3
  "sprite": "table",               // 预设精灵库 id，见 §4
  "accent": "#0891b2",             // 从候选板选，见 §5
  "capabilities": ["read_file", "write_file", "run_command"],
  "stage_skills": { "develop": ["data-entry/import.md"] },
  "model": { "provider_id": "deepseek", "reasoning_effort": "medium" },
  "max_concurrent": 2,
  "timeout_seconds": 600,
  "max_turns": 30,
  "skill_budget_chars": 48000,
  "mcp_server_ids": [],
  "custom_instructions": ""
}
```

存储：`%LOCALAPPDATA%\DevSwarmDesktop\config\role_profiles.json`（原子写，DPAPI 不涉及——这里没有密钥）。
**代码里不再有角色名单**：`roles/registry.py` 只保留"读取配置 + 校验 + 提供默认基线"，名单来自 JSON。

---

## 2. 安全不变量跟着「能力标签」，不跟着角色名

角色可以改名/新增/删除，但下面四条由代码强制，任何 JSON 都改不动：

| 不变量 | 判定依据 | 实现位置 |
|---|---|---|
| 只读角色物理上拿不到写工具 | `capabilities` 含 `readonly` 或缺少 `write_file` → 构建 tools schema 时剔除 | `P3-07` ToolSandbox 防线 1 |
| `verifier` 白纸上下文 | `capabilities` 含 `judge` → 屏蔽开发过程对话，只给 Contract + Diff + DoD | `P3-09` |
| 写操作受 ownership + stale 门禁 | 所有含 `write_file` 的角色 | `P3-07` 防线 2/3 |
| Architect read cap ≤ 3 | `capabilities` 含 `orchestrate` | `P3-07` 防线 4 |

> 关键：**新增一个自定义角色，即使忘了设限制，也不会越权**——因为能力来自白名单标签，而不是"角色名在黑名单里"。

内置 7 角色的能力基线（写死在代码 `BUILTIN_CAPABILITIES`，不可通过 JSON 放宽）：

| 角色 | capabilities |
|---|---|
| architect | `orchestrate, read_file, web_search`（无 write/run） |
| researcher | `readonly, read_file, search_code, web_search, web_fetch` |
| frontend / backend | `read_file, write_file, run_command, search_code` |
| security | `readonly, read_file, search_code` |
| docs | `read_file, write_file`（仅 `docs/**`、`*.md`） |
| verifier | `judge, read_file, run_command, web_search, web_extract, browser_*`（禁静默改码） |

---

## 3. 角色生命周期

- **clone**：从任意角色复制为新 `custom`（新 id 必填），可改一切非不变量字段。
- **archive（软删）**：`archived: true`。历史 `cards.role` / `board_messages.author` / `threads` 全部照旧可解析——**禁止物理删除**，否则历史交接链断裂。
- **重建**：`builtin` 角色可 `reset` 回出厂值（保留用户 clone 出来的副本）。
- **Team Preset** 引用 `role ids`，角色归档后预设里自动标灰并提示替换，不静默失效。

---

## 4. 预设精灵库（用户从这里选，不自己画）

新增 `PRESET_SPRITES`（`docs/design/sprite_preview/sprite_data.js`），与 7 个内置角色同一套 32×32 几何规范（`shapeRendering="crispEdges"`、整数 rect、双主题极性、24px compact 版本）。

| id | 名称 | 剪影 | 适合角色 |
|---|---|---|---|
| `gear` | 齿轮 | 单大齿轮 + 中心轴 | 构建/CI、运维 |
| `terminal` | 终端 | 方屏 + `>_` 光标 | 脚本、命令行 |
| `database` | 数据库 | 三层柱体 + 连接线 | 数据、迁移 |
| `table` | 表格 | 网格 + 表头高亮 | 数据录入、报表 |
| `magnifier` | 放大镜 | 圆镜 + 斜柄 | 检索、审计 |
| `cloud` | 云 | 云轮廓 + 下行箭头 | 部署、同步 |
| `cube` | 立方体 | 等轴立方 + 高光面 | 架构、模块 |
| `flask` | 烧瓶 | 锥形瓶 + 气泡 | 实验、测试 |
| `megaphone` | 喇叭 | 锥形喇叭 + 声波 | 通知、运营 |
| `clipboard` | 剪贴板 | 板 + 夹 + 三行勾 | 流程、验收 |
| `wrench` | 扳手 | 开口扳手 + 螺母 | 修复、维护 |
| `robot` | 机器人 | 方头 + 天线 + 单眼 | 通用自定义 |

规则：
1. 每个预设必须过 `check_sprite_contrast.py` 的同一套门禁（双画布对比度 ≥4.5、decor ≥3、24px compact 每块 ≥2 单位）；
2. 颜色不写死在预设里——预设只提供**几何**，颜色来自角色的 `accent`（见 §5），因此一个预设可配任意色相；
3. 配置中心的"添加角色"向导：**选预设精灵 → 选色相 → 填名字与能力**，三步完成，实时预览 24/32/48 三种尺寸。

---

## 5. 色相候选与门禁

`GET /api/v1/roles/color-candidates` 返回一组候选（HSL 均分 24 段，过滤掉与现有角色色相 <20° 的）：

- 前端展示为色块，悬停显示与最近的已有角色的角度差；
- **保存时后端再校验一次**（不能只靠前端）：与所有启用角色色相 ≥20°、对两种画布对比度 ≥4.5:1；
- 不合格返回 `409` 并给出建议值（最近的合规色相）。

新角色不需要新像素图：同一套几何 + 不同 accent 就能区分（这也是 §4 让预设"只提供几何"的原因）。

---

## 6. 与 Team Preset 的关系

`TeamPreset` 保存的是 `role_id → {model, reasoning_effort, max_concurrent, budget}` 的映射，**不复制角色定义**。因此：

- 换预设不改变角色能力，只换模型配比与预算；
- 角色增删后，预设里缺失的 id 在 UI 标灰并可一键"选择替代角色"。

---

## 7. `batch` 模式：已纳入范围（枚举 + 策略本轮落地，执行器随 `P3-04`）

2026-12-02 决策变更（`AMENDMENTS.md` **A-006**，推翻 A-005 的“延后”）：**`batch` 已纳入范围**，不再作为“后续可加”的候选。

**本轮已落地（契约层）**：

1. `RunMode` 枚举为 `collab | audit | goal | batch`；`apps/desktop/src/types/swarm.ts` 的 `RUN_MODES` 同步，`scripts/check_schema_sync.py` 强制前后端一致。
2. `backend/dev_swarm/core/mode_policy.py` 提供 `ModePolicy` 与 `MODE_POLICY` 四条策略：`collab`（worktree✅ / verifier✅ / merge✅ / ui✅）、`audit`（全 False，只读）、`goal`（同 `collab`，卡片上限更大）、`batch`（worktree❌ / verifier❌ / merge❌ / **ui❌**，串行，`max_cards_default=1`）。`policy_for()` 对未知模式抛 `ValueError`，不默认回落。
3. `scripts/check_mode_policy.py` 强制枚举与策略表一一对应，并禁止编排层出现 `if mode == "collab"` 一类硬编码分支（`core/mode_policy.py` 与 `tests/` 除外）；新增模式只加 policy，不返工。
4. `runs.mode` 列保持 `TEXT`，加枚举值不需要迁移。

**后续落地（`P3-04`）**：`batch` 执行器（定时导入/批处理）依赖 LLM 网关与工具沙箱，随 `P3-04` 实现；CLI 入口 `devswarm run --mode batch` 同样在 `P3-04` 实现。

---

## 8. 施工影响

| 步骤 | 改动 |
|---|---|
| `P0-01`（追加） | 新增 `PRESET_SPRITES` 12 枚几何 + 门禁覆盖 + 预览页"预设库"区块 |
| `P2-01` | 新增 `role_profiles` 表（`id, builtin, archived, config_json, updated_at`）；`runs.mode` 保持 TEXT |
| `P3-01` | 改为"读 JSON + 内置基线 + 校验器"；`WRITE_FORBIDDEN_ROLE_IDS` → `capabilities` 标签体系；新增 `roles/color_candidates` 接口 |
| `P3-07` | 防线 1 改为按 `capabilities` 生成 tools schema（不再按角色名白名单） |
| `P4-05` | roster 阵列按启用角色渲染（内置 7 + 自定义），>8 个时横向滚动，"全部"徽章聚合计数 |
| `P4-06` | 角色配置页新增"添加角色"三步向导（选精灵/选色相/填能力）+ 归档/复位 |
