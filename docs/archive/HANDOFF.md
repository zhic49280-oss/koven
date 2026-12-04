# HANDOFF — 下次开工从这里读

> **历史存档（2026-12-03 快照，已过期）**：当前事实来源见 [`docs/README.md`](../README.md)、[`docs/BASELINE.md`](../BASELINE.md) 与 [`docs/BACKLOG.md`](../BACKLOG.md) §F.4。本文仅用于追溯当时的决策与实测证据，其中的脚本名、安装包形态与 worktree 清单均已失效。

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
| `P5-04` 安装包 | `.tmp/release/*.exe`、`docs/packaging.md` | 静默装/启/卸；`resources/sidecar/sidecar.exe` + `bin/rg.exe` 存在；`koven --version/doctor` 可用；**PATH 前后 diff 只增删我们自己那段** |
| ~~OAuth 统一引擎~~ ✅ 已合并 | `providers/oauth/*`、`api/oauth.py` | nous/xai/minimax/openrouter 可登录；codex/qwen 标 unsupported（端点未核实）；anthropic 走 CLI 复用 |
| `B-D1b` 预设提供方 | `config/provider_presets.json`、模型页列表 | 22+ 预设、分组 chips、就地展开、**base_url/模型可改**、`custom` 自定义项、真测试不乐观置绿 |

**合并纪律**：多张卡都改 `i18n/locales/*.ts`，两边都往末尾追加会冲突；解法是保留两侧区块再拼（不要丢任何一边）。合并后必须重跑 i18n 门禁。

## 4. 凭据与合规

- 小米 MiMo Key 在 **`.tmp/secrets/xiaomi.env`**（`.gitignore` 已覆盖，**永不提交、永不打印全文**，日志只许 `sk-…j9kr` 掩码）。
- 可用模型：`mimo-v2.6-flash`（便宜，E2E 用）、`mimo-v2.6-pro`。
- Nous 原生 OAuth：**按 B-D9 已关闭**，不再默认或可选 `hermes-cli`（属冒用他人 client_id）。请用 API Key，或走 `B-D3` 复用本机已登录的 CLI 凭据。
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
   脚本已就绪：`scripts/verify_clean_install.ps1 -ZipPath <zip>`，在临时 home 里跑
   `koven desktop install --from <zip> --no-shortcut`，断言 `app\Koven.exe`、`koven-version.json`
   版本与 `desktop.json` 字段，跑完清理；`-Launch` 可再验主程序能起。输出逐项 PASS/FAIL 与退出码。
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
| `P5-04` 安装包 + devswarm 命令 | `hermes-subagent/subagent-sa-1-2de6646f` | `.worktrees/subagent-sa-1-2de6646f`<br>**已 WIP 提交 `441fb10`**：`electron-builder.yml` + `build/installer.nsh` + `build/devswarm.cmd.in` + `scripts/{build_installer,verify_installer,make_icon}.py` + `sidecar.ts` 资源路径 + `package.json`。**未实测打包/装/卸**，合并前必须先真打一次包并跑 `verify_installer.py`。**（历史记录：`installer.nsh` 与 `verify_installer.py` 已在 `414b752` 删除，产物改为 dir + zip）** |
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

- **OD 是活的**：本机 9012/9013/9014 的 `GET /api/mcp/install-info` 均返回 200，
  `mcp__open_design__*` 22 个工具可直接调用，项目 `dev-swarm-desktop` 在列。
  （早前一轮我探测到无响应就下了「未运行」的结论，那是错的，已在此更正。）
- 设计稿现状：`od-01..od-07` 在库里，`od-04` 已按现状重排（表格行 + 连接测试区块 + 就地预设列表）。
- **仍缺 3 张稿**（新功能没有对应设计）：
  - `od-08` 提供方与密钥（表格行 + 连接测试成功/失败 + 预设列表就地展开）
  - `od-09` 工具与密钥（搜索源 / 代码托管 / 多模态分类，掩码 + 测试连接）
  - `od-10` 账号与登录（OAuth 各厂商状态、CLI 导入、`risk_note`）
- 生成约束：一次一张、`agent=hermes` + `model=default`、共享 `tokens.css` 只读、1440×900、出图后量 `scrollWidth/Height`。
