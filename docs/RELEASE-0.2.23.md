# Koven 0.2.23

修「一键安装最后一步失败」和「升级时桌面在跑会把 CLI 装坏」。

## 修了什么

- **安装器给 `desktop install` 加 `--force`**：真机上一键安装跑到最后一步报
  `已安装 0.2.21，拒绝用 install 覆盖为 0.2.22`——安装器语义就是「把这一版装上」，
  现在 prebuilt 与本机构建两条路都显式 `--force`（`install.ps1` + 引导器同步改）
- **桌面壳在跑时拒绝升级 CLI**：`uv tool install --force` 要删同一个 venv 的 `Scripts`，
  引擎进程占着就报 `os error 5`，装到一半会让 `koven.exe` 变成
  `ModuleNotFoundError: No module named 'koven'`，桌面再也连不上本地服务。
  现在 `koven update` 先查 `Koven.exe`，在跑就直接拒绝并让你先退出桌面；
  后台 worker 的 `exit 2` 也翻译成「环境被占用」
- 桌面同版本不再重复下载 150MB（0.2.22 已修，这里一并带上）

## 升级顺序（重要）

先退出 Koven 桌面，再升级；`koven update` 会拦住你，但别硬来。

## 验证

- `pytest tests/test_install_ps1.py` → 10 passed
- `pytest tests/test_cli_update.py tests/test_cli_uninstall.py` → 43 passed
- `install.ps1` PowerShell 解析 → 0 errors
