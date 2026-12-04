# AGENTS.md — 给「改这个仓库的 AI 编码助手」的约定

> 这份文件是**开发期**约定，不是 Koven 产品运行时对终端用户的提示词。
> 产品自己的角色提示词在 `backend/dev_swarm/roles/`，两者不要混。

## 这个仓库是什么

Koven = 本地 AI 开发团队。三层，**CLI 是根本，桌面端只是壳**：

| 层 | 位置 | 职责 |
|---|---|---|
| CLI / 引擎 | `backend/dev_swarm/` | 会话、harness 主循环、工具、搜索降级链、MCP、技能；`koven serve` 提供 HTTP/WS |
| 桌面壳 | `apps/desktop/` | Electron + React，只做界面与引擎进程管理，不自己实现业务 |
| CLI 与壳之间 | `api/` + `apps/desktop/shared/engine.ts` | Bearer 鉴权、探测、健康检查 |

## 提交纪律（血泪教训）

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
- **类型镜像**：`backend/dev_swarm/schemas.py` 的 `MODEL_NAMES` 里每个模型，在 `apps/desktop/src/types/swarm.ts` 必须同名 interface、同字段名与可选性。`scripts/check_schema_sync.py` 会卡。
- **工具名**：对外统一 `web_extract`；`web_fetch` 只是兼容别名，新代码不要再用。
- **迁移**：`core/migrations.py` 只允许追加 `(version, SCHEMA_Vn, description)`，已发布的 SQL 与版本号不可改。

## 测试与门禁

```bash
# 前端（必须带 --prefix；在仓库根跑 vitest 会把 .worktrees/ 的副本也收进来）
npm --prefix apps/desktop run test
npm --prefix apps/desktop run typecheck

# 后端：只跑相关文件，不跑全量
cd backend && .venv/Scripts/python.exe -m pytest tests/test_<相关>.py -q

# 提交前四个门禁全过
python scripts/check_i18n.py --strict
python scripts/check_ui_copy.py
python scripts/check_schema_sync.py
python scripts/check_import_layers.py
```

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
