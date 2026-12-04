# 安装后「什么都看不到」——结构差距分析（2026-12-03）

> **历史存档（2026-12-03 快照，已过期）**：差距项已按 [`docs/BACKLOG.md`](../BACKLOG.md) §F.4 立项并收口；现行安装布局见 [`docs/INSTALL-LAYOUT.md`](../INSTALL-LAYOUT.md)。

> 性质：**只记录、不施工**。用户要求先当项目经理把问题讲清楚，后续还会有新问题。
> 本文件不新增 `B-*` 编号；要立项时再按 `docs/BACKLOG.md` 规则登记。

## 0. 结论

不是「文件丢了」，是**三种不同的问题混在一起**：

| 类型 | 含义 | Koven 的情况 |
|---|---|---|
| ① 不存在 | 这个机制压根没做 | 插件/市场（plugins、marketplace）、用户技能播种、`.env` 加载器 |
| ② 存在但藏起来 | 做了，但装完在用户摸不到的地方 | 内置 config、内置 role_skills、sidecar CLI、日志目录（全在 `resources/sidecar/_internal/` 或空目录里） |
| ③ 契约断裂 | 文件/接口在，但没人读或没人调 | `.env`（doctor 要求、无人加载）、`config.yaml`（CLI 写、引擎不读）、`/system/open-dir`（后端有、前端 0 处调用） |

用户看到的 `D:\ruanjian\Koven` 是**裸 Electron 目录**（Chromium 的 dll/pak），这本身正常；
问题在于「该给用户看的那一层」既没有播种成可读文件，也没有 UI 入口把用户送过去。

---

## 1. 参照物实测（本机真实结构）

### 1.1 Hermes —— 单目录、全可见、全可改

根：`%LOCALAPPDATA%\hermes\`（**47 个顶层目录 + 70 个顶层文件**）

| 用户关心的东西 | Hermes 的实际位置 |
|---|---|
| 密钥 | `hermes\.env`（明文，用户可编辑）+ `.env.bak-*` |
| 配置 | `hermes\config.yaml`（明文，含 7 个历史备份）+ `auth.json` |
| 技能 | `hermes\skills\`、`hermes\skill-backups\` |
| 插件 | `hermes\plugins\`、`hermes\desktop-plugins\`、`hermes\plugin-data\`、`hermes\plugin-update-checks\` |
| 人格/规则 | `hermes\SOUL.md` |
| 可执行文件 | `hermes\bin\hermes.exe`（CLI 真入口，不是 shim 转发） |
| 状态/日志 | `logs\`、`sessions\`、`state.db`、`gateway_state.json`、`gateway-service\` |
| 运行扩展 | `mcp-servers\`、`hooks\`、`cron\`、`kanban.db`、`profiles\` |

特征：**一个目录说清全部**，装完就能进目录改东西；CLI 与桌面共享同一份目录。

### 1.2 Codex —— 单目录、TOML 为中心、插件有市场

根：`C:\Users\35337\.codex\`

| 用户关心的东西 | 实际位置 |
|---|---|
| 配置 | `.codex\config.toml`（TOML，可手改；`[marketplaces.*]`、`[plugins.*]`、`[mcp_servers.*]`、`[features]` 全是明文段） |
| 密钥 | `.codex\auth.json`（登录态文件） |
| 技能 | `.codex\skills\`（实测 1 个：`hatch-pet`） |
| 插件 | `.codex\plugins\` + 目录：`cache`、`marketplaces`、`visualizations`、`computer-use`、`browser` |
| 规则 | `.codex\AGENTS.md` |
| 会话/记忆 | `sessions\`、`archived_sessions\`、`memories_1.sqlite`、`state_5.sqlite` |

### 1.3 Claude —— 单目录、settings.json + 插件市场

根：`C:\Users\35337\.claude\`

| 用户关心的东西 | 实际位置 |
|---|---|
| 配置 | `.claude\settings.json`（+ `.bak`）、`.claude\mcp.json`、`.claude\servers.json` |
| 规则 | `.claude\CLAUDE.md` |
| 技能 | `.claude\skills\` |
| 子代理 | `.claude\agents\`（当前 0 个文件，但目录在） |
| 插件 | `.claude\plugins\{marketplaces,cache,data,installed_plugins.json,known_marketplaces.json,plugin-catalog-cache.json}` |
| 其他 | `projects\`（按项目分目录存会话）、`sessions\`、`hooks\`、`teams\`、`daemon\` |

### 1.4 三家的共同点（这就是用户的心智预期）

1. **一个根目录**：`.codex` / `.claude` / `hermes`，装完就能看到，不需要找。
2. **明文可编辑的配置单文件**：`config.toml` / `settings.json` / `config.yaml`。
3. **密钥文件独立存在**：`.env` / `auth.json`（至少是"能看见有这个文件"）。
4. **插件与技能是目录，且用户在 UI 里有入口**（Codex/Claude 有 plugins 市场页；Hermes 有技能页）。
5. **行为定义文件可见**：`AGENTS.md` / `CLAUDE.md` / `SOUL.md`。

---

## 2. Koven 实测结构

### 2.1 安装目录 `D:\ruanjian\Koven\`（用户截图看到的）

```
Koven.exe (250 MB)  *.dll  *.pak  icudtl.dat  locales\  resources\  bin\
resources\
  app.asar                       ← 渲染层，打包不可读
  cli\dev_swarm_backend-0.1.0-py3-none-any.whl   ← CLI wheel（随包）
  sidecar\sidecar.exe            ← 引擎（冻结的 PyInstaller 包）
  sidecar\bin\rg.exe
  sidecar\_internal\             ← 全部内置资产都在这里，用户不可读
    config\{mcp_catalog,provider_presets,secrets_catalog}.json
    dev_swarm\skills\dev_swarm\SKILL.md
    dev_swarm\roles\role_skills\{architect,backend,docs,frontend,researcher,security,shared,verifier}\*.md
bin\koven.cmd                    ← CLI shim（转发到 sidecar.exe）
```

判断：**正常**。Electron 应用安装目录就该是这样。用户在这里找不到 `.env`/`config`/`skills` 是因为它们本来就不该在这。

### 2.2 数据目录 `%LOCALAPPDATA%\Koven\`（该看的那一层）

实测 **9 个文件**，全部清单：

```
config\mcp_catalog.json        3.5 KB   内置 MCP 清单（seed 自 resources）
config\provider_presets.json  35.5 KB   内置提供方预设（seed）
config\secrets_catalog.json   12.7 KB   密钥目录元数据（seed）
config\providers.json            533 B   ← 用户唯一"看得懂"的配置（小米 MiMo 一条）
config\secrets.dpapi             442 B   ← 密钥实体，DPAPI 密文，不可读不可改
config\window_state.json         127 B   窗口位置
db\swarm.db (+ -wal/-shm)                会话/运行/卡片
attachments\  cache\  logs\  skills\  snapshots\  wt\   ← 6 个空目录
```

对比 Hermes 的 47 个目录 + 70 个文件 —— 差一个数量级。

### 2.3 目录归属对照表

| 能力 | Hermes | Codex | Claude | **Koven 现状** |
|---|---|---|---|---|
| 密钥文件 | `.env` 明文 | `auth.json` | `settings.json` + 环境 | **无 `.env`**；`config/secrets.dpapi`（密文，442 B） |
| 主配置 | `config.yaml` | `config.toml` | `settings.json` | 6 个 JSON，其中 4 个是内部格式；**首次安装时 `settings.json`/`role_profiles.json`/`search.json`/`mcp_servers.json`/`team_presets.json`/`skills.json` 一个都不存在**（ConfigStore 懒创建） |
| 技能 | `skills\` 有内容 | `skills\` 有内容 | `skills\` | `skills\` **空**；内置技能在 `_internal` 里只读 |
| 插件 | `plugins\`+`plugin-data\` | `plugins\`+`marketplaces` | `plugins\`+`marketplaces\` | **没有 plugins 概念**，只有只读 `mcp_catalog.json` |
| 行为规则 | `SOUL.md` | `AGENTS.md` | `CLAUDE.md` | `role_profiles.json`（懒创建）+ `_internal` 里只读 `role_skills\` |
| CLI | `bin\hermes.exe` | 应用内 CLI | `claude` | `bin\koven.cmd` shim → `sidecar.exe`（可用，已实测 `doctor` 跑通） |
| 日志 | `logs\` 有内容 | `logs_2.sqlite` | `sessions\` | `logs\` **空** |
| UI 打开目录入口 | 有 | 有 | 有 | **无**（见 §3.3） |

---

## 3. 逐条问题 + 证据

### 3.1 `.env` 根本不存在，而且"即使手建也不会被读"（①+③，最严重）

- `koven doctor` 实测输出：
  `[FAIL] .env 密钥文件：C:\Users\35337\AppData\Local\Koven\.env 不存在（离线/本地模型可忽略；在线模型需要配置密钥）`
  证据：`backend/dev_swarm/cli.py:533-534`（`_check_env_file`）、`cli.py:617`（注册检查项）。
- CLI 还告诉用户「密钥请放 .env」：`cli.py:68`、`cli.py:249-258`（拒绝 `config set env.*` 时提示）。
- **但全仓没有任何 `.env` 加载器**：`grep -rn "dotenv" backend --include=*.py` 在业务代码里 0 命中
  （只有 `.venv` 里别的包带的副本）；`backend/pyproject.toml` 无 `python-dotenv`。
- 真实密钥路径是 DPAPI：`backend/dev_swarm/secrets/service.py`、`config/secrets.dpapi`。

结论：`.env` 是**遗留/误导性契约**。用户按 Hermes 习惯去建 `.env` 也不会生效，doctor 还会一直红。

### 3.2 `koven config set` 写的 `config.yaml` 引擎不读（③）

- `config.yaml` 只出现在 `backend/dev_swarm/cli.py`（`CONFIG_YAML_NAME`，line 59/203/224），
  引擎侧（`storage/config_store.py` 白名单：`settings.json / providers.json / role_profiles.json /
  search.json / mcp_servers.json / team_presets.json / skills.json`）**没有 config.yaml**。
- 表现：CLI 改了"配置"，桌面端行为不变。两套配置源，用户会以为 CLI 能配桌面。

### 3.3 有 `/system/paths` + `/system/open-dir` 接口，但界面没有入口（②+③）

- 后端已有：`backend/dev_swarm/api/system.py:21-27`（白名单 config/skills/logs/db/home）、
  `:51`（GET paths）、`:67`（POST open-dir）。
- 前端调用数：**0**。`grep -rn "system/paths|open-dir" apps/desktop/src` 无结果。
- 渲染层只在两处**静态打印**路径字符串：`SettingsDialog.tsx:134`、`GeneralTab.tsx:65`
  （`settings.storagePath` → 字面量 `%LOCALAPPDATA%\Koven\`），不可点击。
- Electron 侧 `openInExplorer` 已在 `preload.ts:11`、`ipc_handlers.ts:167` 实现，渲染层**未使用**。

结论：接口和 IPC 都做完了，就差一个按钮。这是最便宜的修复（不新增依赖、不新增 API）。

### 3.4 技能：目录在，是空的；内置技能在只读包内（②）

- 用户可写目录存在且 `skills_manager` 会扫它：`core/skills_manager.py:505`
  （`self.skills_root = self.paths.skills_dir`）、`:554`（遍历用户目录）、`:567`（遍历内置目录）。
- 但装完 `%LOCALAPPDATA%\Koven\skills\` **是空目录**，没有任何播种/示例。
- 内置资产只读：`resources\sidecar\_internal\dev_swarm\skills\dev_swarm\SKILL.md`（1 个）、
  `roles\role_skills\{architect,backend,docs,frontend,researcher,security,shared,verifier}\*.md`（10 个）。
- 对照：Hermes `skills\` 直接可用可改；Codex/Claude 同理。

### 3.5 插件：概念级缺失（①）

- Koven 只有 `config\mcp_catalog.json`（只读精选清单，seed 到数据目录），**没有**
  `plugins\` 目录、`marketplaces`、`installed_plugins.json`、安装/更新/禁用机制。
- 对照：Hermes `plugins\ desktop-plugins\ plugin-data\ plugin-update-checks\`；
  Codex `plugins\` + `[marketplaces.*]`；Claude `plugins\{marketplaces,installed_plugins.json}`。
- 影响：用户"Hermes 有插件文件夹"的预期无法满足；这属于产品方向决策，不是 bug。

### 3.6 首次安装的 config 目录"看起来是空的"（②）

`ConfigStore` 白名单 6 个文件全部懒创建（`storage/config_store.py:36-45`），
装完只有 3 个 seed 的内部目录 + `providers.json` + 二进制 `secrets.dpapi`。
用户视角：**没有一个是"我能打开读懂的配置文件"**。

### 3.7 旧数据目录仍在，新目录并存（③，体验）

- `%LOCALAPPDATA%\Koven\`（新，9 文件）与 `%LOCALAPPDATA%\DevSwarmDesktop\`（旧，含 db/config/skills/snapshots/wt）**同时存在**。
- `storage/toolchain.py:131` 仍兜底 `AppData/Local/DevSwarmDesktop`（cache 根），改名漏网。
- 用户装完看到旧目录"还在"、新目录"空的"，自然判断"数据没了"，实际是没迁移（HANDOFF §5.6 已登记）。

### 3.8 命名/文案残留（打磨）

- `bin\koven.cmd` 内部变量仍叫 `DEVSWARM_HOME_DIR / DEVSWARM_APP / DEVSWARM_SIDECAR / DEVSWARM_RG`，
  注释还写 `Koven CLI shim (P5-04)`（用户会看到 `P5-04` 这种内部编号）。
- 实测 `koven doctor` 首行有乱码/解析错误输出（`'...不会出现「装了桌面但命令不可用」...' 不是内部或外部命令`）：
  shim 里中文 `rem` 注释在 cp936 下被 cmd 当成命令解析 —— 属于 shim 编码问题，可复现。

### 3.9 CLI 装没装（澄清，不是 bug）

- `HKCU\Environment\Path` 已含 `D:\ruanjian\Koven\bin`（安装器写入成功）。
- 当前 bash 会话 PATH 里没有它 → 因为 shell 在安装前启动，需新开终端（不是产品问题）。
- `%LOCALAPPDATA%\Koven\cli` 不存在 → 本次没装独立 Python CLI venv（安装器策略：检测不到 koven 才建 venv，且是可选件）。
- `bin\koven.cmd doctor` 直接调用可用，输出 5 通过 1 失败（失败项就是 §3.1 的 `.env`）。

---

## 4. 需要用户拍板的问题（先讨论，不动手）

1. **密钥要给用户看什么？**
   a) 维持 DPAPI 密文 + 只在 UI 填/掩码显示（现状，安全但"看不见"）；
   b) 增加一份**配置模板** `config\providers.example.json` / `config\README.md`，说明密钥走 UI；
   c) 真做 `.env` 支持（加密落盘 + 启动加载），并让 doctor 不再误报。
2. **配置文件形态**：保持多 JSON，还是收敛成一份用户可读的 `config.yaml`（CLI 与引擎共读）？
3. **`config.yaml` 双源**：让引擎认它，还是删掉 CLI 这条写路径（只保留 `config get` 只读）？
4. **技能**：首次启动把内置 role_skills 播种到 `skills\`（可改可回滚）？还是保持只读、只给 UI 浏览？
5. **插件**：做不做（目录 + 清单 + 启用/禁用）？这是产品方向，不是 bug 修复。
6. **入口**：设置页加「打开数据目录 / 打开技能目录 / 打开日志目录」三个按钮（后端接口已就绪）。

## 5. 本轮明确不做

- 不动任何代码、不打包、不改 `.env`、不动用户已有数据。
- 不新增 `B-*` 编号（等用户确认方向后再按 BACKLOG 规则登记）。
