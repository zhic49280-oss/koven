# 新会话启动提示词（复制整段发给新会话）

我是 Koven 桌面端的开发者，你接手继续修 bug。仓库 `E:\vscode\dev-swarm-desktop`，分支 `main`，
GitHub `https://github.com/zhic49280-oss/koven`（private）。**先读 `docs/HANDOFF-2026-12-03.md`**，
那是本项目的交接真相；本提示词只是索引，冲突时以交接文档和代码为准。

## 项目一句话
Windows 桌面「本地 AI 开发团队」：用户给目标 → 架构师拆卡 → 多角色子代理并行改代码 → 验收 → 合并。
**CLI 是主产物（`koven`），桌面（Electron）只是壳**；Linux 只跑 `koven serve` 无头网关，桌面可远程连。

## 立刻要遵守的规则
1. 中文、简洁、先结论；直接动手，不要长篇计划；**禁止编造命令输出**，失败照实报根因。
2. 测试策略（用户明确要求）：每次改动只跑 `typecheck` + `vitest` + 相关 pytest；
   **Playwright E2E 只在发版前跑一次**（用户会觉得 UI 自动化慢且不准，UI 由他实测反馈）。
3. 打包**不要每改一组就打**：全部改完统一打一次，再升级他机器上的安装。
4. 可以用多个子代理并行（各自独立分支），但**最后由你做 cherry-pick 合并**；
   多卡同时改 `App.tsx`/`Sidebar.tsx`/i18n 必然冲突，按「保留新功能、去掉旧入口」原则解。
5. 不要 `git push --force`、不要改用户已有数据、不要动 `.env`/密钥；`.tmp/` 全部 gitignore。

## 关键命令
```bash
cd E:/vscode/dev-swarm-desktop
npm --prefix apps/desktop run typecheck
npm --prefix apps/desktop run test
cd backend && .venv/Scripts/python.exe -m pytest -q            # 全量 ~2.5min
cd backend && .venv/Scripts/python.exe -m dev_swarm.cli doctor  # CLI 自检
backend/.venv/Scripts/python.exe scripts/check_i18n.py --strict  # 文案门禁
backend/.venv/Scripts/python.exe scripts/build_installer.py      # 发版才打
backend/.venv/Scripts/python.exe scripts/verify_installer.py     # 装/启/卸复验
```

## 已知待修（按优先级，细节见交接文档 §5）
1. 结果卡缺数据源：snapshot 没有 run 级 summary → 结论行常写「本次没有生成总结」，需后端补。
2. 远程引擎健康检查不带 Token（错误 Token 要等首个业务请求才暴露）。
3. 本轮改动后 E2E 还没跑过一次，需要在没人动这台机器时跑 `apps/desktop/e2e/swarm_smoke.spec.ts`。
4. `B-D14`：`tests/test_auth_ws.py` 在机器高负载（同时打包）时偶发超时，空载 698/698 通过。
5. NSIS 静默装 CLI 需要联网；离线只写提示文件。
6. 图标缺口（github/fal/stability/elevenlabs 走 monogram）。
7. Linux 网关实测（B-D15）未做，用户说以后再弄。

## 踩坑速查（别重复犯）
- 环境变量是 `DEV_SWARM_HOME`（下划线），不是 `DEVSWARM_HOME`。
- `create_app()` 必须无副作用；配置播种只能在 `server_main` / CLI 里做。
- argparse help 里的 `%` 要写 `%%`。
- 冻结入口：任何非 `-` 首参数都交给 `cli`，否则未知命令会等 stdin 握手超时。
- 脚本/CLI 输出必须 `reconfigure(encoding="utf-8")`（Windows 控制台 cp936）。
- api 层不许 import `subprocess`/`sqlite3`，下沉到 `storage/*`。
- Electron `titleBarStyle:'hidden'` + `titleBarOverlay`：顶部 36px 是系统区，自绘控件放那儿会被吞或误关窗口。

## 我最近一次实测的结论（可作为起点）
安装包已全绿：`Koven-0.1.0-x64-setup.exe`（132.31 MiB），装/启/卸 + PATH 还原 + 零 TEMP 污染全部通过；
`koven doctor` 除 `.env` 外全 OK；`pip install "git+ssh://git@github.com/zhic49280-oss/koven.git@main#subdirectory=backend"` 可用。

## 现在开始
先读交接文档 → 跑一遍 `typecheck` + `vitest` 确认基线是绿的 → 然后问我这轮要修哪几个 bug（或从我上面列的待修里选）。
不要先动大重构，不要先打包。
