# Koven 0.2.14

发行名 `dev-swarm-backend` → **`koven-agent`**；`koven update` 重做并改成英文精简输出。

## `koven update`

```
$ koven update
Koven update
→ CLI: 0.2.13 (uv tool)
  ✓ upgrade scheduled after this process exits
    log: C:\...\Koven\logs\cli-upgrade.log
→ Desktop: 0.2.11
  ✓ updated 0.2.11 → 0.2.14
✓ Update complete
```

修的三个真问题：

| 问题 | 修法 |
|---|---|
| 本地 `<home>\updates` 里的旧包被无条件优先，导致**降级**（0.2.13 被装成 0.2.11） | 只有本地包版本**高于已装版本**才采用，否则忽略并提示 |
| 排队升级用 `cmd.exe` 批处理（`tasklist \| find`）执行，会弹控制台窗口，关掉即静默失败 | 改为分离的 `python -m dev_swarm.cli _upgrade-worker`，`DETACHED_PROCESS`，不生成 `.cmd` |
| 收尾输出是开发者旁白 + 中文全量路径 | 英文、`→`/`✓`/`✗` 单行，正常路径 4–6 行；细节只在失败时回放 |

日志与 `upgrade-result.json` 全英文；失败结果会在下次任何 `koven` 命令启动时提示一次。

## 改名

- 发行名：`koven-agent`（uv tool 目录、`uv tool list`、wheel 文件名都用新名）
- wheel：`koven_agent-0.2.14-py3-none-any.whl`
- 命令名不变：`koven`
- 老机器：`CLI_LEGACY_DIST_NAME = "dev-swarm-backend"` 仍能识别，安装器会先卸载旧发行名再装新名

## 安装

```powershell
# 只装 CLI
irm https://github.com/zhic49280-oss/koven/releases/latest/download/install.ps1 -OutFile "$env:TEMP\koven-install.ps1"
& "$env:TEMP\koven-install.ps1"

# 连桌面一起（本机托管 Node 构建）
& "$env:TEMP\koven-install.ps1" -Desktop
```

或双击 `koven-setup.exe`（默认 CLI + 桌面）。
