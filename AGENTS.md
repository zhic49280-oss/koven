# AGENTS.md — 给「改这个仓库的 AI 编码助手」的约定

> 这份文件是**开发期**约定，不是 Koven 产品运行时对终端用户的提示词。
> 产品自己的角色提示词在 `backend/koven/roles/`，两者不要混。

## 这个仓库是什么

Koven = 本地 AI 开发团队。三层，**CLI 是根本，桌面端只是壳**：

| 层 | 位置 | 职责 |
|---|---|---|
| CLI / 引擎 | `backend/koven/` | 会话、harness 主循环、工具、搜索降级链、MCP、技能；`koven serve` 提供 HTTP/WS |
| 桌面壳 | `apps/desktop/` | Electron + React，只做界面与引擎进程管理，不自己实现业务 |
| CLI 与壳之间 | `api/` + `apps/desktop/shared/engine.ts` | Bearer 鉴权、探测、健康检查 |

> **改名说明（2026-12-04）**：项目已由 `dev-swarm` / `DevSwarmDesktop` 统一更名为
> **koven-agent**——Python 包名 `koven`（`backend/koven/`）、数据目录 `%LOCALAPPDATA%\Koven`、
> 环境变量 `KOVEN_*`、MCP 工具前缀 `koven_*`、npm 包 `koven-desktop`。代码/命令里不该再出现
> `dev_swarm` / `dev-swarm` / `DEV_SWARM` / `devswarm` 字样。
> 例外：`docs/archive/` 与 `docs/baseline/` 是历史存档、`docs/design/01..05_*.md` 是只读设计底稿
> （均保持旧名原样），`hermes-dev-swarm` 是另一个只读参考仓的路径；读到这些旧名按「已更名」理解。

## 子代理协作（开发团队）

主会话只做**编排 / 合并 / 验收**，不自己跑长任务：

| 角色（Hermes profile） | 负责范围 | 必跑 | 禁止 |
|---|---|---|---|
| `koven-backend` | `backend/koven/**`、`backend/tests/**` | `pytest tests -q`（相关文件即可）+ 4 个门禁 | 改 `apps/`、`docs/`、`scripts/` |
| `koven-frontend` | `apps/desktop/**` | `npm --prefix apps/desktop run typecheck` + `test` | 改 `backend/`；跑 `npm run build`（会重写 docs/design 快照） |
| `koven-release` | tag / push / `gh release` / 产物回读 | 回读 Release 资产 + sha256 | 改业务代码 |
| `reviewer` | 独立复核（只读） | 贴证据打回或放行 | 改任何文件 |

派单纪律：

- **超过 60 秒的活一律派子代理**；主会话不 `sleep`、不轮询 CI，靠子代理回报推进。
- 子代理**自报不算证据**：合并前父会话必须自己回读真实命令输出（`git diff --stat`、pytest 结果、Release 资产）。
- 子代理产物按 **commit → 文件级合并**；冲突自己解，不丢给用户；用完立刻 `git worktree remove --force` + 删分支。
- `koven update` / `koven install` / `koven uninstall` **只有用户本人跑**，任何 agent 不得执行（pytest 里对 tmp 目录的单测除外）。

## 提交纪律（血泪教训）

- **不本地构建任何安装包**：`scripts/build_installer.py` / `build_setup_exe.py` / `electron-vite build`
  一律本地不跑；出包只走 GitHub Actions（`git tag` 触发）。本地只做 `tsc --noEmit` + 定向 vitest + pytest。
- **push 前必须用户确认**：本地 commit 可以攒，`git push`（含打 tag）要用户明确说"推/发"。
- **每合并完一批（3–5 个子代理产物 / 一个功能闭环）就提交一次**，不要攒几十个文件再提交：没有提交点 = 没有回退点。
- 里程碑打 `git tag -a <name>`（如 `nightly-2026-12-04`），回退一律用 tag 或 commit hash，不用工作树猜。
- `git reset --hard <sha>` 之前先确认：目标 commit 已在 tag/reflog 上（`git reflog` 可查全部历史）。
- 不 `git push`，不 `push --force`；远端与本地解耦。

## 硬规矩（违反过的都写在这）

1. **开工先看基线**：`git log --oneline -5` + `git status`。仓库常年有大量未提交改动和多条 `hermes-subagent/*` 分支；**不要拿 `e8aeafc` 当现状**——照它写出的结论会和代码相反。
2. **不许自报绿**：报告里贴真实命令与输出。没跑的测试就写「未运行」。
3. **不许碰**：`.env`、`config/secrets.dpapi`、任何密钥值；不许 `git push --force`；不许重写已发布迁移。
4. **只交付能跑的东西**：占位实现、假数据、假绿点一律不做；字段缺失就显示「未知」，不要补 0。

## 契约双写（改了必红）

- **i18n**：`MessageKey = keyof typeof zhCN`，`en-US` 是 `Record<MessageKey, string>`。改文案必须**中英同改**，只**追加**、不重排。合并 i18n 冲突时**按 key 合**，不要整文件覆盖。
- **类型镜像**：`backend/koven/schemas.py` 的 `MODEL_NAMES` 里每个模型，在 `apps/desktop/src/types/swarm.ts` 必须同名 interface、同字段名与可选性。`scripts/check_schema_sync.py` 会卡。
- **工具名**：对外统一 `web_extract`；`web_fetch` 只是兼容别名，新代码不要再用。
- **迁移**：`core/migrations.py` 只允许追加 `(version, SCHEMA_Vn, description)`，已发布的 SQL 与版本号不可改。

## 结构与资源（架构的可执行部分）

目录本身就是架构：`backend/koven` 是引擎、`apps/desktop` 是壳、`docs/design` 只读底稿。
**资源目录同属架构**，一条概念只允许一个落点：

- 桌面表现层唯一入口是 `apps/desktop/src/ui/`（渲染 + 交互）；`main.tsx` 只做组合根。
- `ui/` 只能依赖 `src/api`（REST/WS 适配）、`src/lib`（纯逻辑）、`src/stores`、`src/types`、`src/i18n`；
  禁止 import `src/components`、`electron/`、`backend/`，禁止直接 `fetch`/`new WebSocket`。
- 协议与数据适配放 `src/api` 或 `src/lib`，不得反向依赖 `ui`；旧 `src/components` 目录迁完即删。
- 视觉唯一来源是 `docs/ui-redesign`：`src/ui/design/**` 是生成物，不得手改；
  `scripts/check_ui_design_source.py` 校验哈希，`scripts/check_ui_layers.py` 校验分层；
  `scripts/check_ui_dom_parity.py` 记录设计稿 class 覆盖基线，整块漏渲染会变红。

- 提供方品牌图：`apps/desktop/src/assets/providers/<catalog_id>.<png|ico>`，id 只能来自
  `backend/koven/providers/catalog.py`；国内/国际站共用一张图，不按站点复制。
- 工具图标若与 provider 重复，删掉，用 `logo_id` 指向 providers。
- 产品自身 logo 放 `assets/brand/`（不属于 provider 域）。
- 新增一个概念（provider / 工具 / 设置项 / 列表）时，**先回答三个问题**再动手：
  1. 这个概念还会出现在哪几个页面/端点？
  2. 唯一事实源放在哪一层？
  3. 哪条测试会在它漂移时变红？

## 派单纪律（默认值）

- 审计/扫描跨 2 个以上文件、跨层改动、批量验证 —— **默认派子代理**，不要自己逐个读。
- 主会话只做编排、合并、验收：子代理回报必须自己回读一次真实输出才算证据。
- 每修完一类问题，**必须新增一条会红的检查**（脚本或测试），否则同类问题会回来。

## 测试与门禁

```bash
# 前端（必须带 --prefix；在仓库根跑 vitest 会把 .worktrees/ 的副本也收进来）
npm --prefix apps/desktop run test
npm --prefix apps/desktop run typecheck

# 后端：只跑相关文件，不跑全量
cd backend && .venv/Scripts/python.exe -m pytest tests/test_<相关>.py -q

# 提交前十个门禁全过（CI 里同样跑）
python scripts/check_i18n.py --strict
python scripts/check_ui_copy.py
python scripts/check_schema_sync.py
python scripts/check_import_layers.py
python scripts/check_assets.py              # 图标：一概念一落点、无 md5 重复、别名不漂移
python scripts/check_settings_consumers.py  # 设置页能改的键必须有后端消费点
python scripts/check_doc_refs.py            # 文档里引用的文件/符号必须真实存在
python scripts/check_ui_layers.py           # 新 UI 只依赖 api/lib/stores/types/i18n，无 ds-*
python scripts/check_ui_design_source.py    # ui/design 与 docs/ui-redesign 哈希一致
python scripts/check_ui_dom_parity.py       # 设计稿 class 覆盖，新增缺口即红
```

**新增设置项 = 同时接上消费点**；只写 config 不接线会让 `check_settings_consumers` 变红。

- 分层检查是硬约束：`schemas(0) → storage/providers/integrations/secrets(1) → core/roles(2) → runtime/tools/harness(3) → api(4) → server_main/cli(5)`。`api/` 里不许 `import sqlite3` / `subprocess`。
- JSX 里的**中英注释都会被 `check_ui_copy` / `check_i18n` 扫到**：注释也写英文，或改到 i18n key。

## 合并与 worktree

- 子代理产物按 **commit → 文件级合并**（`git apply --3way` 或 `git checkout <sha> -- <file>`）。合并冲突**自己解**，不要把冲突丢给用户。
- `--3way` 解完冲突必须 `git add`，否则索引里留下 `UU`，后续补丁全报 `does not match index`。
- 用完的 worktree 立刻删（`git worktree remove --force`），磁盘会一直涨。

## 文档入口

- `docs/README.md`：文档索引（哪份是当前事实来源、哪份是历史存档，从这里进）。
- `docs/BACKLOG.md` §F.4：欠账收口表与「仍未验证」清单。
- `docs/BASELINE.md`：首启耗时与体积的实测基线。
- `docs/archive/HANDOFF.md`：架构、命令、文件地图、踩坑（历史存档，事实仍有效；与代码冲突时以代码为准）。
- `docs/INSTALL.md`：安装（CLI / 桌面 / 开发环境）。
- `docs/BACKLOG.md`：技术债编号与验收方式。

## 产品与协作规范（用户可见优先）

**技术栈**：Python 3.11+（uv 管理）/ FastAPI + uvicorn / Electron + React + electron-vite /
Vitest / pytest / PyInstaller（`koven-setup.exe`）。CLI 是本体，桌面端只是壳。

1. **面向用户，不面向开发者**：安装与更新说明写 `README.md` 和 Release notes，不写进终端输出；
   日志用英文 + `→` / `✓` / `✗`，正常路径 ≤ 8 行，子进程输出默认收起、失败才回放。
2. **UI 视觉唯一来源是设计稿**：颜色、字号、圆角、间距、DOM 结构一律搬 `docs/ui-redesign/`
   （HTML 自带 CSS），不得再把设计稿“翻译”成旧令牌。`theme/tokens.css`、`theme/scale.css`、
   `docs/design/design-system.html` 与旧的密度/类名/设计系统门禁已退役，新界面不得引用。
   只有设计稿没覆盖的状态才允许新增令牌，并先写进设计稿。
3. **子代理流水线**：一个子代理回来就立刻合并 + 立刻派下一个，不等整批。任务按文件切开，
   重叠文件由我手工合。
4. **子代理产物要清**：合并并验证后立刻 `git worktree remove --force` + 删分支 + `git worktree prune`；
   未合并的 commit 先记进 `docs/BACKLOG.md`。磁盘不长期挂 `.worktrees/`。
5. **只认真实验证，但别有验证洁癖**：按 [docs/VERIFY.md](docs/VERIFY.md) 的强度表决定跑多少——文案改解析+单测即可，逻辑改一次真机 e2e，发版才构建；沙箱绿点不算交付，没跑的写「未运行」。
6. **一次一条链路**：安装/更新、UI、改名分开提交；每 3–5 个改动提交一次，里程碑打 tag。
7. **发布资产固定命名**：`koven_agent-*.whl` / `koven-desktop-*-win-x64-unpacked.zip` /
   `koven-setup.exe` / `install.ps1` / `install.sh`；版本号中英文档同步。
8. **不擅自 push**：`git push main`、`push --force` 需明确指令；tag 与 Release 由我准备好、用户拍板。

