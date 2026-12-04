# Koven 安装后文件都在哪（uv / Python / CLI / Node / 浏览器 / 桌面壳）

> 一句话：**运行时与工具链全部收在 Koven 家目录里**（`%LOCALAPPDATA%\Koven` 或
> `DEV_SWARM_HOME`）：uv 本体、它下载的 Python、CLI 的 venv、`koven` 命令、Node、
> Chromium、桌面壳都在 `<home>` 下。用户机器上只需要网络，**不预装任何东西**，
> 也不写系统 PATH、不碰 `%APPDATA%\uv`、`~/.local/bin`。

## 1. 路径总表（Windows）

| 东西 | 路径 | 说明 |
|---|---|---|
| **uv 本体** | `%LOCALAPPDATA%\Koven\runtime\uv\uv.exe` | 安装器下载官方独立版 zip 后解到这里 |
| **CLI 用的 Python 3.12** | `%LOCALAPPDATA%\Koven\runtime\python\cpython-3.12.*\python.exe` | `uv python install --no-bin`，`UV_PYTHON_INSTALL_DIR` |
| **CLI 的 venv**（装了 fastapi 等依赖） | `%LOCALAPPDATA%\Koven\runtime\uv-tools\dev-swarm-backend\` | `UV_TOOL_DIR`，不污染系统 Python |
| `koven` 命令 | `%LOCALAPPDATA%\Koven\bin\koven.exe` | `UV_TOOL_BIN_DIR`；安装器把它幂等写进 **HKCU 用户 PATH** |
| uv 缓存 | `%LOCALAPPDATA%\Koven\cache\uv\` | `UV_CACHE_DIR` |
| **自带 Node** | `%LOCALAPPDATA%\Koven\runtime\node\node.exe` | 版本记录在同目录 `node.json`（含 sha256） |
| **自带 Chromium**（浏览器档） | `%LOCALAPPDATA%\Koven\runtime\browser\` | 清单 `browser.json` |
| **桌面壳** | `%LOCALAPPDATA%\Koven\desktop\app\Koven.exe` | 由 `koven desktop install` 解包，记录 `desktop.json` |
| 桌面快捷方式 | `%USERPROFILE%\Desktop\Koven.lnk` | 指向上面那个 `Koven.exe` |
| 数据（DB / 会话 / 技能 / 记忆） | `%LOCALAPPDATA%\Koven\{db,skills,memories,attachments,...}` | 卸载桌面壳不会删它 |
| 配置 | `%LOCALAPPDATA%\Koven\{config.yaml,.env,config\}` | `.env` 只放本地密钥 |
| 日志 | `%LOCALAPPDATA%\Koven\logs\` | `setup-*.log`、`cli-upgrade.log`、引擎日志 |

Linux / macOS 对应关系（`<home>` = `${DEV_SWARM_HOME:-~/.koven}`）：

| 东西 | 路径 |
|---|---|
| uv | `<home>/runtime/uv/uv` |
| Python | `<home>/runtime/python/cpython-3.12.*/bin/python3` |
| CLI venv | `<home>/runtime/uv-tools/dev-swarm-backend` |
| shim | `<home>/bin/koven` |
| 家目录 | `${DEV_SWARM_HOME:-~/.koven}`（Node 在 `<home>/runtime/node/bin/node`） |

## 2. 为什么全部收进家目录

前提是「用户机器上除了网络什么都不预装」，做法与 Hermes 一致：运行时全在自己的家目录。
uv 本体也由安装器下载（官方独立版 zip / tar.gz），不跑 winget、也不跑 astral 的安装
脚本——那两条都会写到用户级目录。

所有 uv 命令（安装器、`koven update`、`koven setup` 里的 playwright 安装）都带同一套
环境变量，缺一个就会写回用户目录：

| 变量 | 指向 |
|---|---|
| `UV_PYTHON_INSTALL_DIR` | `<home>\runtime\python` |
| `UV_TOOL_DIR` | `<home>\runtime\uv-tools` |
| `UV_TOOL_BIN_DIR` | `<home>\bin` |
| `UV_CACHE_DIR` | `<home>\cache\uv` |

注意：解释器路径是**从 `<home>\runtime\python` 目录扫描**出来的，**不能用
`uv python find`**——它会搜到用户级 `%APPDATA%\uv\python` 里的旧解释器，结果就是
「以为装在家目录、实际仍在用用户环境」。`uv tool install` 必须收到解释器**绝对路径**。

## 3. 怎么验证「用的是我们自带的那份」

```powershell
koven --version                      # CLI 版本
koven doctor                         # 打印四条工具链路径：uv / Python / tool venv / koven 命令
koven desktop status                 # 桌面壳版本 + 构建时间 + 路径
```

```powershell
# CLI 跑的到底是哪个 Python（应指向 %LOCALAPPDATA%\Koven\runtime\python\...）
Get-Content "$env:LOCALAPPDATA\Koven\runtime\uv-tools\dev-swarm-backend\pyvenv.cfg" | Select-String home

# Node 是不是我们那份（应输出 v26.x）
& "$env:LOCALAPPDATA\Koven\runtime\node\node.exe" --version
```

引擎内部一律走 `storage/toolchain.py::child_env()`：把 `<home>\runtime\node` 排在系统 PATH
之前，并强制写入上面四个 `UV_*` 变量；`resolve_node()` 只认托管/随包的那份，
**不会回退到系统 Node**。

## 4. 卸载要删哪些

| 想删的东西 | 删哪 |
|---|---|
| 全部（含数据！） | 删 `%LOCALAPPDATA%\Koven\`（uv、Python、venv、koven 都在里面） |
| 只删 CLI | `<home>\runtime\uv\uv.exe tool uninstall dev-swarm-backend`，再删 `<home>\bin` 与 `<home>\runtime\uv-tools` |
| 桌面壳 | 删 `%LOCALAPPDATA%\Koven\desktop\` + 桌面快捷方式 |
| 用户 PATH 条目 | 删掉 HKCU Path 里的 `<home>\bin`（系统 PATH 从未被改过） |

## 5. 与 Hermes 的对照（避免混淆）

- Hermes 把源码 checkout + venv + 构建产物都放在 `%LOCALAPPDATA%\hermes`。
- Koven 现在同样把 uv / Python / venv / 命令都放在 `%LOCALAPPDATA%\Koven\runtime` 与
  `%LOCALAPPDATA%\Koven\bin`；桌面端是其中 `desktop\app` 一个子目录。
