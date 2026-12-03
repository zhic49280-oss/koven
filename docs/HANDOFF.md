# HANDOFF — 下次开工从这里读

> 生成于 2026-12-03 00:26。目的：换一个会话/换一个人也能在 10 分钟内接上。

## 1. 现在在哪

- 仓库：`E:\vscode\dev-swarm-desktop`，分支 `main`
- 42 步计划：**40 / 42**（`docs/PROGRESS.md` 是唯一权威，只认 `[x]` + 实测证据）
- 已完成：Phase 0–4 全部、`P5-01` 故障注入、`P5-03` 运行时裁剪
- 未完成：`P5-02`（真实 LLM 闭环）、`P5-04`（安装包）、`P5-05`（干净机器实测）

## 2. 下次第一条命令

```bash
cd E:/vscode/dev-swarm-desktop
git status --short          # 应为空
git log --oneline -5
```

然后跑一遍门禁（**同一时间只允许一个 pytest**，两个并发会串 `.tmp/pytest`）：

```bash
npm --prefix apps/desktop run typecheck && npm --prefix apps/desktop run test && npm --prefix apps/desktop run build
backend/.venv/Scripts/python.exe scripts/check_i18n.py --strict
backend/.venv/Scripts/python.exe scripts/check_ui_copy.py
backend/.venv/Scripts/python.exe scripts/check_ui_density.py
backend/.venv/Scripts/python.exe scripts/check_role_palette.py
backend/.venv/Scripts/python.exe scripts/check_schema_sync.py
python scripts/check_import_layers.py
cd backend && .venv/Scripts/python.exe -m pytest -q
```

基线（2026-12-03 最新）：后端 **661 passed**、前端 **163 passed**、分层 **112 模块 / 12 层**。
低于这些数字 = 删了断言，不允许签收。

## 3. 收工时仍在跑的任务（回来先收这些）

| 任务 | 交付物 | 验收要点 |
|---|---|---|
| `P5-02` 真实 LLM 闭环 | `scripts/e2e_real_llm.py`、`p5-02-e2e.png` | 真实请求 **≤12 次**；`git diff` 非空；证据记录存在；失败要贴真实错误码 |
| `P5-04` 安装包 | `.tmp/release/*.exe`、`docs/packaging.md` | 静默装/启/卸；`resources/sidecar/sidecar.exe` + `bin/rg.exe` 存在；`devswarm --version/doctor` 可用；**PATH 前后 diff 只增删我们自己那段** |
| ~~OAuth 统一引擎~~ ✅ 已合并 | `providers/oauth/*`、`api/oauth.py` | nous/xai/minimax/openrouter 可登录；codex/qwen 标 unsupported（端点未核实）；anthropic 走 CLI 复用 |
| `B-D1b` 预设提供方 | `config/provider_presets.json`、模型页列表 | 22+ 预设、分组 chips、就地展开、**base_url/模型可改**、`custom` 自定义项、真测试不乐观置绿 |

**合并纪律**：多张卡都改 `i18n/locales/*.ts`，两边都往末尾追加会冲突；解法是保留两侧区块再拼（不要丢任何一边）。合并后必须重跑 i18n 门禁。

## 4. 凭据与合规

- 小米 MiMo Key 在 **`.tmp/secrets/xiaomi.env`**（`.gitignore` 已覆盖，**永不提交、永不打印全文**，日志只许 `sk-…j9kr` 掩码）。
- 可用模型：`mimo-v2.6-flash`（便宜，E2E 用）、`mimo-v2.6-pro`。
- Nous 登录：`client_id` 默认 `hermes-cli`，**可配置**（`config/providers.json` 的 `nous_oauth.client_id`）。已实测：自造 ID → 400，`hermes-cli` → 200。用户已知悉封号风险并使用专用账号。
- 订阅复用一律默认关闭 + `risk_note` + 显式确认。

## 5. 五个已经踩过的坑（别再踩）

1. **PowerShell 引号路径**：`"C:\...\python.exe" -c "..."` 必须加调用运算符 → `& "..."`。`shell_env.py` 已做规范化；DoD 命令大量是这种形态。
2. **`run_command` 的 shell**：默认 `auto` = pwsh(7) → powershell(5.1) → cmd；PS5.1 遇 `&&` 自动降级 cmd 并在 meta 里写 `shell_note`。
3. **冻结后不能 `-m module`**：内置 MCP 走 `sidecar.exe --mcp <id>`；`python` 占位在开发环境用 `sys.executable`，冻结时用自身 exe。
4. **子进程环境必须隔离**：清 `PYTHONHOME/PYTHONPATH/PYTHONSTARTUP`、`PYTHONNOUSERSITE=1`、随包 runtime 前插 PATH、npm/uv/pip 缓存指向应用数据目录（`storage/toolchain.py`）。
5. **`.ds-feed` 不要用 `justify-content:flex-end`**：会吃掉顶部滚动；贴底交给内层 `min-height:100%`。

## 6. 下一步优先级（BACKLOG 已在仓库里）

1. 收掉上表四张卡 → 打勾 `P5-02` / `P5-04`。
2. `P5-05`：**不需要 Windows Sandbox**。三条路任选：
   - 本机新建一个本地 Windows 账户（5 分钟，验证 PATH/权限/数据目录/卸载残留）；
   - 另一台电脑（最真）；
   - GitHub Actions `windows-latest`（真干净 VM，需把安装包传到仓库 artifact）。
   脚本已就绪：`scripts/verify_clean_install.ps1 -Installer <path>`，一键装→启→查→卸→出 JSON 报告。
3. `docs/BACKLOG.md` 的 A 组（用户每天看得见的欠账），再 B 组（评测集、真实 LLM 成本策略）。

## 7. 文档地图

| 文件 | 作用 |
|---|---|
| `docs/design/0*.md` | 定稿设计（**只读**，偏离登记 `AMENDMENTS.md`） |
| `docs/PROGRESS.md` | 42 步进度 + 每步实测证据 |
| `docs/BACKLOG.md` | 计划外欠账（A 用户可感知 / B 工程债 / C 不做 / D 平台接入） |
| `docs/design/08_providers_secrets_and_tools.md` | 模型接入、密钥、OAuth、CLI 复用的现状与施工依据 |
| `docs/design/UI_SPEC.md` | 字号/间距/卡片/状态色令牌 + 7 张界面的验收总账 |
| `docs/packaging.md` | 运行时裁剪、安装包、已知限制 |


## 8. 本轮被主动中断的任务（额度原因）与恢复方式

> 注：OAuth 引擎已跑完并合并（`983ea5b`），下表里它只留作历史记录。

场地都还在磁盘上，**不用重做，先看 worktree 再决定**：

| 任务 | 分支 | worktree |
|---|---|---|
| `P5-02` 真实 LLM 闭环 | `hermes-subagent/subagent-sa-0-14b0a3ac` | `.worktrees/subagent-sa-0-14b0a3ac`<br>**已 WIP 提交 `1cf17ce`**：`scripts/e2e_real_llm.py`(770) + `api/swarm_service.py`(591) + `api/turns.py`(117) + `test_turns_api.py`(403) + `worker_loop`/`openai_compat`/`skill_loader` 改动。**未验证、未跑真实 LLM**，合并前先跑 `pytest` 与一次 ≤12 请求的真跑 |
| `P5-04` 安装包 + devswarm 命令 | `hermes-subagent/subagent-sa-1-2de6646f` | `.worktrees/subagent-sa-1-2de6646f`<br>**已 WIP 提交 `441fb10`**：`electron-builder.yml` + `build/installer.nsh` + `build/devswarm.cmd.in` + `scripts/{build_installer,verify_installer,make_icon}.py` + `sidecar.ts` 资源路径 + `package.json`。**未实测打包/装/卸**，合并前必须先真打一次包并跑 `verify_installer.py` |
| `B-D1b` 预设提供方 UI | `hermes-subagent/subagent-sa-0-cee539b1` | `.worktrees/subagent-sa-0-cee539b1`<br>**已 WIP 提交 `4ea1e0d`**：26 条预设 + `providers/presets.py`(212 行) + `from-preset` 端点(+46 行)。**尚未做**：前端列表 UI、测试、`xiaomi` 拆成 plan/direct 两条、`custom` 自定义项。**勿直接合并**——合并前先补这四项并跑全量 |
| OAuth 统一引擎 | `hermes-subagent/subagent-sa-0-4d734a5f` | `.worktrees/subagent-sa-0-4d734a5f`（已跑完，等收结果） |

恢复步骤：

```bash
cd .worktrees/subagent-sa-0-cee539b1
git status --short && git log --oneline -3     # 有提交就直接合并，没提交就先看 diff
```

```bash
# 合并（在主仓）
git merge --no-edit hermes-subagent/<branch>
```

合并后照旧：跑全量 pytest + 前端三件套 + 四个门禁；locale 冲突保留两侧区块。

## 9. 给下一次的“第一件事”

打开会话先做这两件，别急着写代码：

1. 读本文件 + `docs/PROGRESS.md` 尾部的证据表；
2. 跑门禁拿基线（后端应 ≥629、前端应 ≥163）；数字对不上先查是不是合并丢了断言。

## 10. Open Design 的可用性与「稿够不够用」

- 本机 OD **当前未运行**：9012/9013/9014 上 `GET /api/mcp/install-info` 都无响应，当前会话也没有 `open_design` 工具。
- 要用 OD 重新设计：先启动 Open Design，再按 `open-design-integration` 技能走「扫端口 → 取 install-info → 注册 → `/reload-mcp`（新会话才出现工具）」。
- **现有 7 张稿不够覆盖新功能**：密钥中心、工具与密钥、搜索源选择、CLI 登录态导入、预设提供方列表、OAuth 登录态这 6 块在 od-01..07 里没有。建议补 3 张：
  - `od-08` 提供方与密钥（表格行 + 连接测试成功/失败区块 + 预设列表就地展开）
  - `od-09` 工具与密钥（搜索源 / 代码托管 / 多模态分类，掩码 + 测试连接）
  - `od-10` 账号与登录（OAuth 各厂商状态、CLI 导入、`risk_note`）
- 生成约束：一次一张、`agent=hermes` + `model=default`、共享 `tokens.css` 只读、1440×900、出图后量 `scrollWidth/Height`。

## 11. 打包/安装验证踩过的坑（P5-04）

1. **`ELECTRON_RUN_AS_NODE=1` 泄漏**（本会话里就有，来自其它 MCP 配置）：electron.exe 会当普通 node 跑，
   表现是「装好后双击 0.2s 退出、`--version` 输出 Node 版本、未知参数报 bad option」。
   验证脚本必须 `env.pop("ELECTRON_RUN_AS_NODE")`；`devswarm open` 也先 `set "ELECTRON_RUN_AS_NODE="` 再启动。
2. **NSIS 把 warning 当错误**：自定义 `installer.nsh` 里未调用的函数触发 6010 → `nsis.warningsAsErrors: false`。
3. **shim 里不能写中文 `rem`**：cmd 会把截断后的残句当命令执行，stderr 出现乱码报错；注释一律 ASCII。
4. **uv 构建的 Python 在 Windows 上 `platform.machine()` 返回空串**：ripgrep 拉取会误判平台，
   回退到 `PROCESSOR_ARCHITECTURE` 并接受空串。
5. **安装后应用的冒烟不能传 `--smoke`**：打包版 Electron 判 bad option，只能靠 `DEVSWARM_SMOKE=1` 环境变量。
