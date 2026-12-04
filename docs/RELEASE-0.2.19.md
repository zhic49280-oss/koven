# Koven 0.2.19

修 0.2.18 的卸载，并收拾旧版本遗留的「关不掉的终端窗口」。

## 卸载（修 0.2.18）

- **受管环境（uv tool / pipx）在 Windows 上改为「本进程退出后卸载」**：
  要删的 venv 正被 `koven` 自己占用，就地 `uv tool uninstall` 必报 `os error 5`。
  现在交给系统 PowerShell 等本进程退出后完成（隐藏窗口，输出写
  `<home>/logs/cli-uninstall.log`），`--purge` 也会在最后删 `<home>`。
- **修 `Path("")` 事故**：没记快捷方式时以前会去 `unlink(".")`，报
  `[WinError 5] 拒绝访问。: '.'` 并让卸载以失败收场。

## 升级

- **旧 helper 收尸**：0.2.14 之前的 `koven update` 会用 `cmd.exe` + `tasklist | find`
  轮询父进程，并开一个可见控制台；升级完成后没人回收，会出现一个关不掉的终端窗口。
  现在任何 `koven` 命令启动、以及下次 `koven update`，都会杀掉残留进程并删脚本。
- **升级锁真的起作用了**：锁里记后台 worker 的 PID；已有升级在跑时不重复排队
  （两个 uv 同时改同一个 venv = 半残环境），worker 崩溃留下的残锁会被清掉。
- 删掉 0.2.14 之前那套 helper 脚本生成器（约 200 行死代码，含 `tasklist | find` 轮询）。

## 安装

```powershell
irm https://github.com/zhic49280-oss/koven/releases/latest/download/install.ps1 -OutFile "$env:TEMP\koven-install.ps1"
& "$env:TEMP\koven-install.ps1"
```

已有安装：

```bash
koven update
```

## 验证

- `pytest tests/test_cli_update.py tests/test_cli_uninstall.py` → 39 passed
- 4 个门禁（i18n / ui_copy / schema_sync / import_layers）全过
- 真机 smoke：受管环境卸载（假 uv）确认「等退出 → 执行 uninstall → 删桌面壳」，
  `--purge` 确认 home 被删干净
