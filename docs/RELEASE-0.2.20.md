# Koven 0.2.20 — 全量更名

项目名从 `dev-swarm` / `DevSwarmDesktop` 统一为 **koven-agent**。这是一次**破坏性**变更：
数据目录、环境变量、Python 模块名、MCP 工具名全部改了，**不能原地升级**，需要重新安装。

## 改名对照

| 旧 | 新 |
|---|---|
| Python 包 `dev_swarm` | `koven`（`backend/koven/`，entry point `koven.cli:main`） |
| 数据目录 `%LOCALAPPDATA%\DevSwarmDesktop` | `%LOCALAPPDATA%\Koven` |
| 环境变量 `DEV_SWARM_HOME` | `KOVEN_HOME`（`DEV_SWARM_*` / `DEVSWARM_*` 一律变 `KOVEN_*`） |
| MCP 工具 `devswarm_init_run` / `devswarm_advance` / `devswarm_status` … | `koven_init_run` / `koven_advance` / `koven_status` … |
| npm 包 `dev-swarm-desktop` | `koven-desktop` |
| CLI wheel `dev_swarm_backend-<v>` | `koven_agent-<v>` |

## 旧名兼容代码已删除

- `CLI_LEGACY_DIST_NAME` / `_uninstall_legacy_cli_dist` / `install.ps1` 的 `Get-LegacyToolVersion`
  全部删除：不再自动识别、卸载旧发行名 `dev-swarm-backend`。装过旧版的机器请**先手动卸载**
  `uv tool uninstall dev-swarm-backend`（或 `pipx uninstall dev-swarm-backend`），再装新版。

## 保持原样的地方

- `docs/archive/`、`docs/baseline/`：历史存档快照。
- `docs/design/01..05_*.md`：5 个只读设计底稿（chmod 444），未随更名改动。
- `hermes-dev-swarm`：另一个只读参考仓库的路径，保留。

## 验证

- 4 个门禁：i18n / ui_copy / schema_sync / import_layers 全 PASS
- 后端 `pytest`：1408 passed, 1 skipped
- 前端 `vitest`：633 passed；`tsc --noEmit` 无错
- `scripts/check_cli_bundle.py`：wheel 结构 / entry point `koven` 通过
- `scripts/install.ps1`：PowerShell 解析 parse-ok

## 安装

```powershell
irm https://github.com/zhic49280-oss/koven/releases/latest/download/install.ps1 -OutFile "$env:TEMP\koven-install.ps1"
& "$env:TEMP\koven-install.ps1"
```

装桌面：`& "$env:TEMP\koven-install.ps1" -Desktop`
