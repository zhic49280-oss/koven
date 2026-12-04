# Koven 0.2.15

修 0.2.14 的安装失败：旧发行名 `dev-swarm-backend` 还装着时，`uv tool install koven-agent`
会报 `Executable already exists: koven.exe`——两个发行名提供同一个 `koven.exe` shim。

## 修法

- `install.ps1` / `install.sh`：装之前检测 `dev-swarm-backend`，先 `uv tool uninstall`；
  `uv tool install` 总是带 `--force`（旧 shim / 旧版本都不再挡路）
- `koven update` 的 worker：排队升级前同样先卸旧发行名

## 安装（一条命令，自动完成迁移）

```powershell
irm https://github.com/zhic49280-oss/koven/releases/latest/download/install.ps1 -OutFile "$env:TEMP\koven-install.ps1"
& "$env:TEMP\koven-install.ps1"
```

装桌面：`& "$env:TEMP\koven-install.ps1" -Desktop`

## 验证

`pytest tests/test_cli_update.py tests/test_install_ps1.py` → 39 passed；
`install.ps1` PowerShell 解析 `parse-ok`。
