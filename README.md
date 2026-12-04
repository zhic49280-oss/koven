# Koven

**本地 AI 开发团队。CLI 是本体，桌面端只是壳。**

Koven 在你自己的机器上跑一支 AI 开发小队：一个主 agent 负责对话与拆活，需要时派
architect / backend / frontend / verifier 等角色并行干活，每张卡都必须拿**可复核的证据**
（真跑过的 DoD 命令、真实 diff）才算完成——模型自己说「做好了」不算。

- **CLI（本体）**：纯 Python，`pipx` / `uv tool` 安装；`koven serve` 可当无头网关跑在服务器上
- **桌面端（壳）**：Electron + React，只做界面与进程管理，不实现业务逻辑
- **数据全在本地**：会话、密钥、日志都落在家目录；密钥用 DPAPI 加密，诊断包导出前脱敏

## 安装

Windows（PowerShell，一条命令；**不需要预装 Python / Node / uv**）：

```powershell
irm https://github.com/zhic49280-oss/koven/releases/latest/download/install.ps1 -OutFile "$env:TEMP\koven-install.ps1"
& "$env:TEMP\koven-install.ps1"            # 只装 CLI
& "$env:TEMP\koven-install.ps1" -Desktop   # 连桌面端一起装（本机托管 Node 构建）
```

不想开终端：下载 `koven-setup.exe` 双击（默认 CLI + 桌面端）。

装上之后：

- 所有运行时都在 `%LOCALAPPDATA%\Koven`（`runtime\uv`、`runtime\python`、`runtime\node`、
  `runtime\browser`、`bin`、`desktop`、`logs`、`db`），不写系统 Python、不装全局 npm
- 只写一条 **HKCU 用户 PATH**（`%LOCALAPPDATA%\Koven\bin`），不动系统 PATH
- 装完 `koven doctor` 自检，`koven serve` 起本机引擎

## 更新

```powershell
koven update
```

- 装了桌面端：CLI 与桌面端一起更新；只装 CLI：只更新 CLI
- 不做降级：本地包或 Release 版本不高于当前就跳过
- 当前版本正在运行时，CLI 的替换会在本进程退出后由后台 worker 完成；日志在
  `%LOCALAPPDATA%\Koven\logs\cli-upgrade.log`
- `koven update --check` 只看版本与安装方式，零副作用

## 主要能力

| 能力 | 说明 |
|---|---|
| 会话即对话 | 普通对话流；需要时在同一会话里派团队，工具调用与结论都落库 |
| 角色分工 | architect / backend / frontend / verifier 等，工具白名单按角色裁切；verifier 只审不改 |
| 证据门禁 | 卡片的 DoD 由 Koven 自己重跑，模型自述与伪造证据不采信 |
| 扩展中心 | 能力探测给出真实 available/degraded + 原因、MCP 启停写盘、技能 CRUD、插件同步 |
| 搜索降级链 | 已配置搜索源 → 内置抓取 → 浏览器（Playwright），每档失败原因结构化返回 |
| 模型接入 | OpenAI / Anthropic / Gemini / OpenAI 兼容端点 / 本机已登录 CLI（单轮、无工具） |
| 远程引擎 | 桌面端可连本机或远程 `koven serve`，启动前两段式鉴权探测（连不上 / 401 / 通过） |
| 排障 | 设置里一键导出诊断包（系统信息、能力探测、日志尾部；不含密钥与会话内容） |

## 文档

| 文档 | 内容 |
|---|---|
| [`docs/INSTALL.md`](docs/INSTALL.md) | 安装（CLI / 桌面 / 开发环境 / VPS 无头网关）、家目录布局、FAQ |
| [`docs/README.md`](docs/README.md) | **文档索引**：每份文档的职责与状态（当前有效 / 历史存档 / 只读设计稿），接手先读这份 |
| [`docs/packaging.md`](docs/packaging.md) | 发布形态：CLI wheel + 桌面 dir/zip，CI 构建与产物断言 |
| [`docs/BACKLOG.md`](docs/BACKLOG.md) | 欠账清单与收口记录（§F.4 为当前状态） |
| [`docs/BASELINE.md`](docs/BASELINE.md) | 首启耗时与安装体积实测基线 |
| [`docs/design/`](docs/design/) | 设计文档（只读副本，勿就地修改） |

## 目录结构

```text
backend/            # Python 3.11+：CLI 与引擎（dev_swarm 包）
  dev_swarm/        # core / runtime / api / providers / tools / storage / roles / harness / integrations
apps/desktop/       # Electron 壳 + React 渲染进程（electron-vite）
  electron/         # main.ts / preload.ts / ipc_handlers.ts
  src/              # theme / types / api / stores / components
docs/               # 安装、交接、发布、欠账、基线、设计（只读）
scripts/            # 构建、发布、门禁脚本（install.ps1 / build_installer.py / check_*.py）
.tmp/               # 临时文件与构建产物（已 gitignore）
```

## 开发

```bash
# 后端：只跑相关文件（必须 cd 进仓库，否则 import 到别处的旧副本）
cd backend && .venv/Scripts/python.exe -m pytest tests/test_<相关>.py -q

# 前端（必须带 --prefix）
npm --prefix apps/desktop run test
npm --prefix apps/desktop run typecheck

# 提交前四道门禁
python scripts/check_i18n.py --strict     # 中英 key 一致 + 无新增硬编码中文（含 .ts）
python scripts/check_ui_copy.py           # 用户界面无工程黑话
python scripts/check_schema_sync.py       # schemas.py 与 types/swarm.ts 字段镜像
python scripts/check_import_layers.py     # 分层与环依赖
```

开发约定见 [`AGENTS.md`](AGENTS.md)：每合并完一批就提交、里程碑打 tag、不许自报绿、
密钥不进文档与提交、`git push --force` 禁用。

### 已知的构建坑（踩过，写在这里免得再踩）

- **Electron 二进制**：`npm install` 的 postinstall 在部分环境会被跳过，导致
  `node_modules/electron/dist` 缺失、`npm run dev` 报 "Electron failed to install correctly"。补装：
  ```bash
  node apps/desktop/node_modules/electron/install.js
  ```
  electron 45 的 `install.js` 不认 `ELECTRON_CACHE`，会把 ~150MB zip 写到
  `%LOCALAPPDATA%\electron\Cache`；装完请移到仓库内并删除 C 盘副本。
- **根目录跑 vitest**：`npm test` 走根级 `vitest.config.mts`，只收
  `apps/desktop/src/**/*.test.{ts,tsx}` 并 exclude `**/.worktrees/**`。仓库根常并存多个
  `.worktrees/<task>/`，没有这份根配置会把副本测试全收进来（实测 1011 文件、865 个因
  `@` 别名缺失假红）。根级脚本复用 `apps/desktop` 已装的 vitest，无需在根再装依赖。

## 许可

内部项目（private），未开源。
