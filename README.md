# Dev Swarm Desktop

独立桌面端「AI 开发团队」工作台：Electron + React + TypeScript + Vite 前端外壳，
本地轻量化 Python `AgentRuntime`（FastAPI + WebSocket）执行引擎，零 Hermes 宿主耦合。

## 文档（唯一事实来源）

| 文档 | 内容 |
|---|---|
| [`docs/design/01_architecture_tech_stack.md`](docs/design/01_architecture_tech_stack.md) | 架构与技术栈、`AgentRuntime` 接口、LLM 网关、MCP、沙箱、WS 契约 |
| [`docs/design/02_multi_session_anti_hallucination.md`](docs/design/02_multi_session_anti_hallucination.md) | 五级数据模型、20 张表 DDL、多会话隔离、5 层防幻觉 |
| [`docs/design/03_desktop_ui_ux_design.md`](docs/design/03_desktop_ui_ux_design.md) | 三栏工作台、配置中心、视觉 Token、组件树 |
| [`docs/design/04_review_and_decisions.md`](docs/design/04_review_and_decisions.md) | 交叉评审结论、统一架构总览、已拍板决策 |
| [`docs/design/05_master_implementation_plan.md`](docs/design/05_master_implementation_plan.md) | **施工总表**：`P0-01` ~ `P5-05` 共 42 步 + 硬验收标准 |
| [`docs/PROGRESS.md`](docs/PROGRESS.md) | **全局唯一进度仪表盘**（未经 reviewer 验证不得打勾） |
| [`docs/INSTALL.md`](docs/INSTALL.md) | 安装与首次启动：CLI / 桌面 / 开发环境、家目录与 `.env`/`config.yaml`、FAQ |

`docs/design/` 为只读副本（`chmod a-w`），与源设计稿 SHA256 一致，请勿就地修改。

## 目录结构

```text
backend/            # Python 3.11+ FastAPI Sidecar（dev_swarm 包）
  dev_swarm/        # core / runtime / api / providers / tools / storage / roles / integrations / evolution
apps/desktop/       # Electron 主进程 + React 渲染进程（electron-vite）
  electron/         # main.ts / preload.ts / sidecar.ts / ipc_handlers.ts
  src/              # theme / types / api / stores / components
docs/               # 设计文档（只读）、PROGRESS.md、release/
scripts/            # 构建、打包、契约校验脚本
.tmp/               # 全部临时文件与测试产物（已 gitignore）
```

## 环境铁律

1. **默认运行数据根在 E 盘**：`DEV_SWARM_HOME=E:\dev-swarm-data`（应用设置内可改盘符）。严禁向 `C:\Users\...\AppData\Local\Temp` 写大文件或临时 Git 仓库。
2. **pytest 必须** `--basetemp=./.tmp/pytest`。
3. **Worktree 内禁止** `npm install`、禁止复制 `node_modules`/`.venv`；用 `NODE_PATH` / `VIRTUAL_ENV` 只读复用。
4. **Python Sidecar 打包强制 `--onedir`**，严禁 `--onefile`。
5. **任务收尾**：`git worktree prune` + 清理 `./.tmp/`，确认无 `uvicorn` / `vite` / `electron` / `node --test` 残留进程。

## 后端开发（Python 3.11/3.12，uv 管理）

```bash
cd backend
uv venv --python 3.11 .venv
uv pip install -e ".[dev]" --python .venv/Scripts/python.exe
.venv/Scripts/python.exe -m pytest --basetemp=../.tmp/pytest
```

## 前端开发（Node 24 / npm 11）

```bash
cd apps/desktop
npm install                      # 缓存请重定向：npm_config_cache=../../.tmp/npm-cache
npm run typecheck                # tsc --noEmit
npm run dev                      # electron-vite dev
```

两个与构建相关的注意点（踩过坑，写在这里免得再踩）：

- **Electron 二进制安装**：`npm install` 的 postinstall 在部分环境会被跳过，导致 `node_modules/electron/dist` 缺失、`npm run dev` 直接报 "Electron failed to install correctly"。补装：
  ```bash
  node apps/desktop/node_modules/electron/install.js
  ```
  ⚠️ electron 45 的 `install.js` **不认 `ELECTRON_CACHE`**，会把 ~150MB zip 写到 `%LOCALAPPDATA%\electron\Cache`。装完请移到仓库内并删除 C 盘副本：
  ```bash
  mkdir -p .tmp/electron-cache && mv "$LOCALAPPDATA/electron/Cache"/* .tmp/electron-cache/ && rm -rf "$LOCALAPPDATA/electron/Cache"
  ```
- **根目录 `tsconfig.json` 的用途**：仅为了让 `npm --prefix apps/desktop exec tsc -- --noEmit`（`P0-03` 的验收命令，cwd 在仓库根）能解析到项目；真正的编译配置以 `apps/desktop/tsconfig.json` 为准。改配置时两处保持一致，或直接跑 `npm --prefix apps/desktop run typecheck`。
- **根目录跑单测**：`npm test`（等价 `npx vitest run`）走根级 `vitest.config.mts`，只收 `apps/desktop/src/**/*.test.{ts,tsx}`，并显式 exclude `**/.worktrees/**`、`**/out/**`、`**/dist/**`。仓库根下常并存几十个 `.worktrees/<task>/` 副本，没有这份根配置时默认 include 会把它们的测试全收进来（实测 1011 个文件、865 个因 `@` 别名缺失假红）。根级脚本复用 `apps/desktop` 已装的 vitest，无需在仓库根再装依赖；`npm --prefix apps/desktop run test` 仍用 `apps/desktop/vitest.config.mts`，行为不变。

## 只读参考资产

- 原 Hermes 插件仓库：`E:\vscode\hermes-dev-swarm`（**全程只读，禁止任何修改/提交**）
- 原 OpenDesign 原型：`C:\Users\35337\AppData\Roaming\Open Design\namespaces\release-stable-win\data\projects\hermes-dev-swarm-panel\`
