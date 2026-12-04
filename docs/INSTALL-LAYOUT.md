# Koven 安装后文件都在哪（Python / Node / 浏览器 / 桌面壳）

> 一句话：**运行时不放在「安装目录」里**，而是分成两个根——
> ① CLI 的 Python 由 uv 托管（`%APPDATA%\uv\python\`）；
> ② 引擎自带的运行时与数据在 Koven 家目录（`%LOCALAPPDATA%\Koven\`）。
> 桌面端只是家目录里的一个子目录，不存在单独的「安装目录」。

## 1. 路径总表（Windows）

| 东西 | 路径 | 说明 |
|---|---|---|
| `koven` 命令（shim） | `%USERPROFILE%\.local\bin\koven.exe` | uv tool 生成的入口，PATH 里就是它 |
| **CLI 的 venv**（装了 fastapi 等依赖） | `%APPDATA%\uv\tools\dev-swarm-backend\` | 依赖只在这里，不污染系统 Python |
| **CLI 用的 Python 3.12** | `%APPDATA%\uv\python\cpython-3.12.13-windows-x86_64-none\python.exe` | `uv python install` 下载的独立解释器，**不是**系统 Python |
| **自带 Node** | `%LOCALAPPDATA%\Koven\runtime\node\node.exe` | 版本记录在同目录 `node.json`（含 sha256） |
| **自带 Chromium**（浏览器档） | `%LOCALAPPDATA%\Koven\runtime\browser\` | 清单 `browser.json` |
| **桌面壳** | `%LOCALAPPDATA%\Koven\desktop\app\Koven.exe` | 由 `koven desktop install` 解包，记录 `desktop.json` |
| 桌面快捷方式 | `%USERPROFILE%\Desktop\Koven.lnk` | 指向上面那个 `Koven.exe` |
| 数据（DB / 会话 / 技能 / 记忆） | `%LOCALAPPDATA%\Koven\{db,skills,memories,attachments,...}` | 卸载桌面壳不会删它 |
| 配置 | `%LOCALAPPDATA%\Koven\{config.yaml,.env,config\}` | `.env` 只放本地密钥 |
| 日志 | `%LOCALAPPDATA%\Koven\logs\` | `setup-*.log`、`cli-upgrade.log`、引擎日志 |

Linux / macOS 对应关系：

| 东西 | 路径 |
|---|---|
| shim | `~/.local/bin/koven` |
| CLI venv | `${UV_TOOL_DIR:-~/.local/share/uv/tools}/dev-swarm-backend` |
| Python | `${UV_PYTHON_INSTALL_DIR:-~/.local/share/uv/python}/cpython-3.12.*/bin/python3` |
| 家目录 | `${DEV_SWARM_HOME:-~/.koven}`（Node 在 `<home>/runtime/node/bin/node`） |

## 2. 为什么 Python 不在 Koven 家目录里

Python 解释器是 **uv 的托管资产**：同一个版本可以被多个工具复用，也由 uv 自己升级/清理。
Koven 只声明「我需要 3.12」，由 uv 把它下载到自己的目录，再基于它建 venv。

如果你希望「连 Python 也放进 Koven 家目录」，可以在安装前设：

```powershell
$env:UV_PYTHON_INSTALL_DIR = "$env:LOCALAPPDATA\Koven\runtime\python"
```

之后 `install.ps1` / `koven-setup.exe` 下载的解释器就落在 `%LOCALAPPDATA%\Koven\runtime\python\`。
（默认不改，是为了跟本机其它 uv 工具共用同一份解释器，省一份几百 MB。）

## 3. 怎么验证「用的是我们自带的那份」

```powershell
koven --version                      # CLI 版本
koven doctor                         # 数据目录 / 配置 / rg / git 逐项检查
koven desktop status                 # 桌面壳版本 + 构建时间 + 路径
```

```powershell
# CLI 跑的到底是哪个 Python（应指向 %APPDATA%\uv\python\cpython-3.12...）
(Get-Content "$env:APPDATA\uv\tools\dev-swarm-backend\pyvenv.cfg") -match 'home'

# Node 是不是我们那份（应输出 v26.x）
& "$env:LOCALAPPDATA\Koven\runtime\node\node.exe" --version
```

引擎内部一律走 `storage/toolchain.py::child_env()`：把 `<home>\runtime\node` 排在系统 PATH
之前；`resolve_node()` 只认托管/随包的那份，**不会回退到系统 Node**。

## 4. 卸载要删哪些

| 想删的东西 | 删哪 |
|---|---|
| CLI + 它的 venv | `uv tool uninstall dev-swarm-backend` |
| 桌面壳 | 删 `%LOCALAPPDATA%\Koven\desktop\` + 桌面快捷方式 |
| 全部（含数据！） | 删 `%LOCALAPPDATA%\Koven\` |
| uv 托管的 Python | `uv python uninstall 3.12`（本机其它工具也用它，确认后再删） |

## 5. 与 Hermes 的对照（避免混淆）

- Hermes 把整个源码 checkout + venv + 构建产物都放在 `%LOCALAPPDATA%\hermes`，所以看起来「什么都在一个目录」。
- Koven 的 CLI 是 pip 包（wheel），交给 uv 管理；只有引擎运行时与数据放在 `%LOCALAPPDATA%\Koven`。
  桌面端是其中 `desktop\app` 一个子目录。
