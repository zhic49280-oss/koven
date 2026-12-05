# 安装与首次启动

## 一键安装（推荐）

安装器是 **uv-first**：不要求系统里有可用的 Python，也不用 pipx。它先就绪 uv
（没有就用官方安装器装），再让 uv 下载托管的 CPython 3.12，然后用
`uv tool install` 装 CLI，装完直接跑 `koven setup`
（家目录 / `.env` / 浏览器 / 桌面壳一次到位）。

Windows（在仓库根执行这一条）：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\install.ps1
```

Linux / macOS / WSL：

```bash
bash scripts/install.sh
```

常用参数（都可省略；两个脚本参数一一对应，POSIX 下用 `--参数`）：

| 参数 | 作用 |
|---|---|
| `-Home D:\koven-data` / `--home ~/.koven` | 数据根，透传给 `koven setup --home`（默认 `%LOCALAPPDATA%\Koven`） |
| `-Version 0.2.4` / `--version 0.2.4` | 指定 Release（默认最新 tag） |
| `-WheelPath .\koven_agent-0.2.4-py3-none-any.whl` / `--wheel` | 离线：直接用本地 wheel |
| `-Python 3.12` / `--python 3.12` | uv 托管解释器版本（默认 3.12，只收 3.11–3.13） |
| `-NoDesktop` / `--no-desktop` | 只建家目录 / 装浏览器，暂不装桌面壳 |
| `-SkipSetup` / `--skip-setup` | 只装 CLI，不跑 `koven setup` |
| `-Force` / `--force` | 已装同版本也重装 |
| `-DryRun` / `--dry-run` | 只探测并打印计划，不动系统 |

脚本按固定顺序执行，任何一步失败都会打印**可复制的手动命令**并以非 0 退出
（参数错 exit 2，安装失败 exit 1）：

1. 就绪 uv：只认 `<home>\runtime\uv\uv.exe`；不存在就下载官方独立版 zip
   （`uv-x86_64-pc-windows-msvc.zip`）解到该目录。**不调用 winget / astral 安装脚本**
   （那些都会写到用户级 `%USERPROFILE%\.local\bin`）；Linux / macOS 同样下官方 tar.gz；
2. `uv python install --no-bin 3.12`（uv 自己下载 CPython 到 `<home>\runtime\python`，
   **不碰系统 Python**），再在该目录里扫描解释器路径（不用 `uv python find`：它会搜到
   用户级旧解释器）；
3. 装 CLI：`uv tool install --python <解释器绝对路径> --from <wheel 或 git 地址> koven-agent`，
   所有 uv 命令都带 `UV_PYTHON_INSTALL_DIR` / `UV_TOOL_DIR` / `UV_TOOL_BIN_DIR` /
   `UV_CACHE_DIR` 全套变量，全部指向 `<home>`；
   wheel 优先 GitHub Release（`gh` → `GITHUB_TOKEN` → 匿名），拿不到退回
   `git+ssh://git@github.com/zhic49280-oss/koven.git@main#subdirectory=backend`；
4. 已装同版本跳过，旧版加 `--force` 原地升级（幂等，重复跑安全）；
5. 跑 `koven setup`（`-Home` → `--home`，`-NoDesktop` → `--no-desktop`）；
6. 验收 `koven --version`，并提示 `koven doctor` / `koven serve`。

> 仓库是私有的：Release 资产需要本机 `gh auth login` 或 `GITHUB_TOKEN`（有仓库读权限），
> 都没有时脚本自动走 git+ssh（要求 SSH key 可用）。还没 clone 就先
> `gh repo clone zhic49280-oss/koven`，再进仓库执行上面的命令。
> `koven` 命令落在 `<home>\bin\koven.exe`（Linux / macOS `<home>/bin/koven`），
> 安装器会把这个目录**幂等写进 HKCU 用户 PATH**（不写系统 PATH）；新终端即可直接 `koven`。
> 工具链四条路径（uv / Python / tool venv / koven 命令）用 `koven doctor` 即可核验。

---

## 手动路线：选哪条

> 三条路线选一条，别同时装两套引擎（用上面的一键脚本就不用看这里）。
> **CLI 是主产物，桌面只是壳**：两种装法共用同一个家目录、同一份 `config.yaml` / `.env`。
> 安装包**不带浏览器**，Playwright 也不随包，浏览器运行时由 `koven setup-browser` 单独装；
> 同理，npx 型 MCP 用的 Node 便携版由 `koven setup-node` 装进 `<家目录>/runtime/node`
> （`koven setup` 默认就装，`--no-node` 可跳过）。两者都不写系统目录、不改系统 PATH。

| 你的情况 | 走哪节 | 装完得到什么 |
|---|---|---|
| 只要命令行 / 局域网或 VPS 网关 / 桌面连远程 | §1 只装 CLI | `koven` 命令 + 本机引擎（`koven serve`） |
| 要图形工作台 | §2 装桌面壳 | Electron 壳；复用 §1 装好的 CLI / 本机引擎 |
| 改代码、跑测试、打包 | §3 开发环境 | `backend/.venv` + `apps/desktop` |

共同前提：Windows 10/11（桌面端）；CLI 是纯 Python，Windows / Linux 都能跑；
**不需要预装 Python**——安装器用 uv 下载托管的 CPython 3.12
（`requires-python = ">=3.11,<3.14"`，只收 3.11–3.13，系统里只有 3.14 也能装）。

---

## 1. 只装 CLI

### 1.1 前置

- **不需要预装 Python**：解释器由 uv 下载并托管（默认 3.12，与
  `requires-python = ">=3.11,<3.14"` 一致）；只有 Python 3.14 的机器也能装。
- uv：没有时安装器会装（Windows `winget` → 官方 `install.ps1`；
  Linux / macOS 官方 `install.sh`）。
- Git，且对私有仓库 `github.com/zhic49280-oss/koven` 有访问权限（默认 SSH key；走 HTTPS 则要 token）
- 联网：装 uv / 下载 Python / 从 PyPI 拉依赖；`koven setup` 还要下载 Chromium

### 1.2 装

首选一键脚本：Windows 用 `scripts\install.ps1`，**Linux / macOS / WSL 用
`scripts/install.sh`**（两者逻辑一致：uv → `uv python install 3.12` →
`uv tool install` → `koven setup`）。

手动装时顺序相同，别 pipx 和 uv tool 各装一份：

```bash
# 1) uv：下载官方独立版到 <home>/runtime/uv（不跑 astral 安装脚本、不写 ~/.local/bin）
KOVEN_HOME="${KOVEN_HOME:-$HOME/.koven}"
mkdir -p "$KOVEN_HOME/runtime/uv" && cd "$KOVEN_HOME/runtime/uv"
curl -fsSL -o uv.tar.gz https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-unknown-linux-gnu.tar.gz
tar -xzf uv.tar.gz --strip-components=1 && rm uv.tar.gz

# 2) 全套 uv 变量：解释器 / venv / 命令目录 / 缓存全在 <home>（每条 uv 命令都要带）
export UV_PYTHON_INSTALL_DIR="$KOVEN_HOME/runtime/python"
export UV_TOOL_DIR="$KOVEN_HOME/runtime/uv-tools"
export UV_TOOL_BIN_DIR="$KOVEN_HOME/bin"
export UV_CACHE_DIR="$KOVEN_HOME/cache/uv"

# 3) uv 托管的 CPython（不依赖系统 Python），然后在该目录里找解释器
"$KOVEN_HOME/runtime/uv/uv" python install --no-bin 3.12
PY="$KOVEN_HOME/runtime/python/cpython-3.12.16-linux-x86_64-gnu/bin/python3"

# 4) 装 CLI
"$KOVEN_HOME/runtime/uv/uv" tool install --python "$PY" \
  --from "git+ssh://git@github.com/zhic49280-oss/koven.git@main#subdirectory=backend" \
  koven-agent
```

离线 / 内网时把 `--from` 换成本地 wheel：

```bash
"$KOVEN_HOME/runtime/uv/uv" tool install --python "$PY" \
  --from ./koven_agent-0.2.4-py3-none-any.whl koven-agent
```

两条路装出的是同一个 console script `koven`（`[project.scripts] koven = "koven.cli:main"`），
落在 `<home>/bin`（`UV_TOOL_BIN_DIR`）——Windows 是 `<home>\bin\koven.exe`，安装器会把它
幂等写进 HKCU 用户 PATH。升级用 `koven update` 或同一命令加 `--force` 重装。

仓库是私有的：URL 里的 `git+ssh://` 换成 `git+https://` 也能装，但需要能通过 HTTPS 认证。

### 1.3 初始化

```bash
koven setup
```

按固定顺序做这些事：

1. 建家目录（`config.yaml` / `AGENTS.md` / `memories/` …，**只补缺失，不覆盖**）；
2. 读 `<家目录>/.env`，只注入白名单内的密钥名（已存在的环境变量优先）；
3. 旧版 DPAPI 密钥库一次性迁移到 `.env`（`best-effort`，失败只警告）；
4. 解析并校验 `config.yaml`（**语法**错会中止，语义校验错回退默认值继续）；
5. 装浏览器运行时：Playwright + Chromium 落到 `<家目录>/runtime/browser`。
6. 装 Node 运行时（npx 型 MCP 的硬依赖）：官方 Node LTS 便携版落到
   `<家目录>/runtime/node`，清单写 `<家目录>/runtime/node.json`（version / source / sha256）；
   解压后**真跑** `node --version` 校验才算装好。同版本已装直接跳过；`--no-node` 跳过，
   `koven setup-node` 单独补装 / 换版本（`--version 22.11.0`、`--force`）。

第 5 步失败、或第 4 步遇到 `config.yaml` **语法**错，都会以 exit 1 结束；
其余失败只打警告（含第 6 步 Node 下载失败：旧运行时不动，打印 `koven setup-node` 重试）。
只想补浏览器 / 补 Node（不动别的）：

```bash
koven setup-browser
koven setup-node
```

### 1.4 验收

```bash
koven --version      # 有版本号
koven doctor         # 逐项自检，见 §5-2
koven status         # 引擎没起时输出「未运行」并 exit 0（状态文件坏了才会非 0）
koven serve          # 起本机引擎；Ctrl-C 停止
```

`koven serve` 的几个真实行为：

- 默认监听 `127.0.0.1`，端口 0 = 由内核分配；
- 回环启动且没给 `--token-file` 时，CLI 生成一次性 token 写进
  `<家目录>/gateway/state.json`（写盘后尽力把文件权限收紧到 0600）；
- 非回环监听**必须**带 `--token-file`，否则 exit 2；
  文件内容必须是 ≥32 位、偶数长度的 hex。

```bash
koven serve --host 0.0.0.0 --port 8765 --token-file ~/.koven/token
```

> 远程模式建议配 Tailscale / SSH 隧道，不要裸公网 HTTP。Windows 服务器 / VPS 的
> 完整步骤（uv、令牌、隧道、自启、桌面端连接）见 §1.6。

### 1.5 命令面（全部子命令）

`run`、`status`、`doctor`、`config get|set`、`skills list`、`models list|refresh`、`tools test`、
`sessions export`、`setup`、`setup-browser`、`setup-node`、`serve`、`desktop`、`update`、`uninstall`
（完整参数见 `koven --help`）。常用：

```bash
koven config get model.provider
koven config set agent.max_turns 40
koven skills list
koven tools test web_search --query "python asyncio"
```

### 1.6 Windows 服务器 / VPS：无头网关（桌面连远程）

适用场景：一台常开的 Windows Server 或云主机只跑引擎，不装桌面端；日常在自己的
电脑上用桌面端连过去。服务器上装的是同一个 CLI，只是启动时显式给地址、端口和令牌。

#### 1.6.1 前置

- Windows Server 2019/2022 或 Windows 10/11（64 位）；
- **不需要预装 Python**：安装器让 uv 下载托管 CPython 3.12；
- Git：在线安装需要；离线装 wheel 则不需要；
- 一个固定端口，下文用 8765。

#### 1.6.2 装 uv 和 CLI

服务器与普通机器同一套：先就绪 uv，再用 uv 托管解释器装 CLI。可以直接跑一键脚本
（`-NoDesktop` 跳过桌面壳）：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\install.ps1 -NoDesktop
```

手动装（脚本内部也是这几条）：

```powershell
# 一键脚本会把 uv / Python / venv / koven 全装进 <home>；手动等价：
$home = "$env:LOCALAPPDATA\Koven"
New-Item -ItemType Directory -Force "$home\runtime\uv" | Out-Null
Invoke-WebRequest "https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip" -OutFile "$home\cache\uv.zip" -UseBasicParsing
Expand-Archive "$home\cache\uv.zip" -DestinationPath "$home\runtime\uv" -Force
$env:UV_PYTHON_INSTALL_DIR = "$home\runtime\python"
$env:UV_TOOL_DIR = "$home\runtime\uv-tools"
$env:UV_TOOL_BIN_DIR = "$home\bin"
$env:UV_CACHE_DIR = "$home\cache\uv"
& "$home\runtime\uv\uv.exe" python install --no-bin 3.12
$py = (Get-ChildItem "$home\runtime\python" -Recurse -Filter python.exe | Select-Object -First 1).FullName
& "$home\runtime\uv\uv.exe" tool install --python $py --from "git+https://github.com/zhic49280-oss/koven@main#subdirectory=backend" koven-agent
& "$home\bin\koven.exe" --version
```

服务器不能直连 GitHub 时，把同版本的 wheel 拷过去离线装（wheel 在发版产物
`.tmp/release/wheel/` 里，见 [`packaging.md`](packaging.md)）：

```powershell
uv tool install --python (uv python find 3.12) --from .\koven_agent-0.2.4-py3-none-any.whl koven-agent
```

#### 1.6.3 初始化（跳过桌面壳）

```powershell
koven setup --no-desktop
koven doctor
```

家目录默认在 `C:\Users\<账号>\AppData\Local\Koven`；模型密钥写进该目录的 `.env`，
也可以改用系统环境变量。`--no-desktop` 只跳过桌面壳，家目录、`.env`、浏览器运行时
照常准备。

#### 1.6.4 生成访问令牌并限制权限

令牌必须是 **≥32 位、偶数长度的十六进制**（`secrets.token_hex(32)` 出来的就是 64 位；
用 uv 托管的解释器生成，不依赖系统 Python）：

```powershell
$dir = "C:\ProgramData\Koven"
New-Item -ItemType Directory -Force $dir | Out-Null
uv run --no-project --python 3.12 python -c "import secrets; print(secrets.token_hex(32))" | Out-File -Encoding ascii -NoNewline "$dir\token"
icacls "$dir\token" /inheritance:r /grant:r "$($env:USERNAME):(R)"
Get-Content "$dir\token"    # 记下来：桌面端要填同一串
```

令牌是明文文件，只给运行引擎的账号读权限；不要写进仓库、聊天或工单。

#### 1.6.5 启动服务并当场验收

推荐只监听本机，再通过隧道访问：

```powershell
koven serve --host 127.0.0.1 --port 8765 --token-file C:\ProgramData\Koven\token
```

控制台会打印 `Koven 引擎已启动：http://127.0.0.1:8765（pid=…，Ctrl-C 停止）`。
另开一个窗口验收（`system/ping` 是需要令牌的端点，用来区分“地址不通”和“令牌不对”）：

```powershell
curl.exe http://127.0.0.1:8765/api/v1/health
# {"status":"ok"}
curl.exe http://127.0.0.1:8765/api/v1/system/ping
# 401（没带令牌，属于正常表现）
curl.exe -H "Authorization: Bearer <刚才记下的令牌>" http://127.0.0.1:8765/api/v1/system/ping
# {"ok":true,...} 200
```

只有确有必要才直接对外监听：

```powershell
koven serve --host 0.0.0.0 --port 8765 --token-file C:\ProgramData\Koven\token
```

`--host` 不是回环地址（`0.0.0.0`、`::`、局域网 IP、主机名都算）又没给
`--token-file` 时，命令会直接拒绝启动并以 exit 2 结束。这是有意的安全边界，不要绕过。
直接对外监听还要同时做两件事：

```powershell
# 防火墙只放行你的来源地址，不要对整个公网开放
New-NetFirewallRule -DisplayName "Koven 引擎 8765" -Direction Inbound -Protocol TCP `
  -LocalPort 8765 -Action Allow -RemoteAddress <你的固定 IP 或 Tailscale 网段>
```

- 外面加 TLS（反向代理或 Tailscale），不要让令牌走明文公网；
- 换令牌后重启 `koven serve` 才生效。

#### 1.6.6 隧道（二选一）

**方式 A：SSH 隧道**（服务器继续只监听 127.0.0.1）

在自己电脑上执行：

```bash
ssh -N -L 8765:127.0.0.1:8765 <用户>@<服务器地址>
```

桌面端地址填 `http://127.0.0.1:8765`。

**方式 B：Tailscale**

服务器和桌面端加入同一个 Tailscale 网络。服务器可以继续监听 127.0.0.1，再用
`tailscale serve --bg 8765` 把它发布到网络内（以本机 `tailscale serve --help` 为准）；
也可以直接监听 Tailscale 地址（`koven serve --host <100.x.y.z> --token-file ...`，
此时同样必须带令牌）。桌面端填 Tailscale 主机名或地址。

#### 1.6.7 开机自启（Windows Server）

任务计划程序 → 创建任务：

- 常规：勾选「不管用户是否登录都要运行」「使用最高权限运行」；
- 触发器：启动时；
- 操作：程序填 `koven.exe` 的完整路径（`where koven` 查；uv tool 默认在
  `C:\Users\<账号>\.local\bin\koven.exe`），参数填
  `serve --host 127.0.0.1 --port 8765 --token-file C:\ProgramData\Koven\token`；
- 设置：失败后每隔 1 分钟重启，最多 3 次。

#### 1.6.8 桌面端连远程

桌面端：设置 → 通用 → 引擎 → 选「远程」→ 填地址（例如 `http://127.0.0.1:8765`）
和访问令牌 →「测试连接」看到「连接正常」→「保存并重连」。

- 远程模式下桌面端**不会**启动本机引擎，所有请求都发往你填的地址；
- 项目路径是**服务器上的**路径，建项目/开会话时按服务器的文件系统来；
- 提示「服务可达，但访问令牌无效或缺失」= 地址对了、令牌错；提示「连不上服务」
  = 地址/端口/隧道不通，先按 §1.6.5 在服务器本机用 `curl` 验一遍。

#### 1.6.9 Linux VPS 速查

步骤相同，换成 bash（用 `scripts/install.sh`，不需要系统 Python）：

```bash
bash scripts/install.sh --no-desktop
# 手动等价：uv 下到 ~/.koven/runtime/uv，四条 UV_* 变量都指向 ~/.koven，
#           koven 落 ~/.koven/bin（见 §1.2 手动路线）
mkdir -p ~/.koven && openssl rand -hex 32 > ~/.koven/token && chmod 600 ~/.koven/token
~/.koven/bin/koven serve --host 127.0.0.1 --port 8765 --token-file ~/.koven/token
```

常驻用 systemd（`/etc/systemd/system/koven.service`，`User=` 换成你的账号）：

```ini
[Unit]
Description=Koven gateway
After=network-online.target

[Service]
User=koven
ExecStart=/home/koven/.koven/bin/koven serve --host 127.0.0.1 --port 8765 --token-file /home/koven/.koven/token
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload && sudo systemctl enable --now koven
```

---

## 2. 装桌面端（壳）

### 2.1 装

桌面壳通过 `koven desktop install` 安装：**先按 §1 装好 CLI**，然后：

```bash
koven desktop install                 # 取 GitHub Release 的最新版本
koven desktop install --version 0.1.0 # 指定版本
koven desktop update                  # 升级已装的壳（失败保留旧版）
koven desktop status                  # 看装了没有、什么版本
koven desktop path                    # 打印安装路径
```

它从 Release 下载 `koven-desktop-<版本>-win-x64-unpacked.zip`（electron-builder 的
`win-unpacked` 目录压缩包），整目录解到 `%LOCALAPPDATA%\Koven\desktop\app`，并在桌面 /
开始菜单建快捷方式（加 `--no-shortcut` 跳过）。

`--no-shortcut` 是**持久意图**：会记进 `desktop.json` 的
`shortcut: {requested: false, path: null}`，之后的 `koven update` / `koven desktop update`
都不会再补建；需要时用 `koven desktop shortcut --create` 补建、`--remove` 删除（两者都会同步
`desktop.json`）。`koven desktop status` 只把**真实存在**的 `.lnk` 报成快捷方式。

Release 页面上**没有** `setup.exe` / portable 安装器：桌面产物只有这个 zip，
安装/升级/卸载都走 `koven desktop`。仓库是私有的，所以先设 `GITHUB_TOKEN`
（有仓库读权限）；也可以 `koven desktop install --from <本地 zip 或 win-unpacked 目录>`
离线装。

### 2.2 引擎从哪来

桌面壳不打包后端（没有 sidecar、没有内置 Python），只是 CLI 的客户端：

1. CLI 由你自己装（§1 的 `uv tool`），装完有 `koven` 命令 + 本机引擎；
2. 壳启动时按顺序找引擎，前一个没有才看下一个：

```
KOVEN_CLI 环境变量
  → PATH 上的 koven
  → %LOCALAPPDATA%\Koven\cli\Scripts\koven.exe（旧安装器遗留的用户级 venv）
```

找不到就明确报错并指向「先装 CLI」，不会静默起一个残缺引擎。

### 2.3 验收

- 工作台能打开、能新建对话；
- 命令行里 `koven --version`、`koven doctor` 有输出（与桌面共用同一套 CLI / 家目录）。

### 2.4 注意

- 桌面和 CLI 必须指向**同一个**家目录；不要只给桌面单独设 `KOVEN_HOME`，
  否则会出现「桌面看不到 CLI 那边配置的模型」。
- 桌面包不带浏览器，也**不会**自动执行 `setup-browser`。要浏览器档：
  先 `koven setup-browser`，再让引擎进程带上 `PLAYWRIGHT_BROWSERS_PATH`（见 §4.5 / §5-1）。
- 壳和数据目录是分开的：`koven desktop` 管壳，卸载壳不删家目录；CLI 是独立产品，可继续用。

---

## 2.5 更新（CLI 与桌面壳一起）

```bash
koven update          # 一条命令：CLI 升到 Release 最新 + 桌面壳换版，不询问
koven update --check  # 只看版本与安装方式，不动任何文件
koven update --desktop-only
```

判定逻辑（三档，别只看「命令没报错」）：

| 情形 | 行为 |
|---|---|
| CLI 已是最新（版本与 latest wheel 相同） | 直接跳过，**不执行** `--force`，不碰环境 |
| 当前进程跑在受管的 uv tool / pipx 环境里 | wheel 落 `<home>/cache/cli-upgrade/`，生成 helper，**退出本进程后**由分离进程安装；结果写 `<home>/logs/cli-upgrade.log` |
| 其它环境（例如系统 env） | 就地强制安装 |

为什么要「退出后安装」：在 Windows 上 `uv tool install --force` 会先删正在运行的
`Lib/` 目录，命中「拒绝访问 (os error 5)」，会把装好的环境写成半残
（`ModuleNotFoundError: No module named 'koven'`）。所以受管环境内只排队、不就地装。

升级完成后自查：

```bash
koven --version                 # CLI 版本
koven desktop status            # 壳版本 + 构建时间 + git short
tail -20 <home>/logs/cli-upgrade.log   # 排队安装的真实结果
```

> **从 0.2.1 及更早版本升级的一次性动作**：那几版还没有「退出后安装」的保护，
> 直接跑 `koven update` 会命中上面那个自毁问题。请先从环境外手动替换一次 CLI：
>
> ```bash
> uv tool install --force --from <Release 里的 koven_agent-x.y.z-py3-none-any.whl> koven-agent
> # 或：pipx install --force <同一个 wheel>
> ```
>
> 之后 `koven update` 就能正常把 CLI 与桌面壳一起升了。

---

## 3. 开发环境（源码）

### 3.1 前置

- Python 3.11 / 3.12（`requires-python = ">=3.11,<3.14"`）
- [uv](https://docs.astral.sh/uv/)（后端依赖与虚拟环境）
- Node ≥ 20（CI 固定 20；README 记录本机开发用的是 Node 24 / npm 11）
- Git；可选 ripgrep（`rg`，没有时 `search_code` 降级为 Python 扫描）

### 3.2 后端

```bash
cd backend
uv venv --python 3.11 .venv
uv pip install -e ".[dev]" --python .venv/Scripts/python.exe
.venv/Scripts/python.exe -m pytest --basetemp=../.tmp/pytest
.venv/Scripts/python.exe -m koven.cli doctor
```

Linux/macOS 把 `.venv/Scripts/python.exe` 换成 `.venv/bin/python`。

### 3.3 前端

```bash
cd apps/desktop
npm install
npm run typecheck
npm run dev
```

### 3.4 数据隔离

`KOVEN_HOME` 非空时**完全**以它为准（默认 `%LOCALAPPDATA%\Koven`）。
跑测试、多环境、便携使用时指到独立目录，避免污染日常数据：

```bash
export KOVEN_HOME=E:/koven-data
```

### 3.5 打包

只在发版时做，产物落 `.tmp/release/`，见 [`packaging.md`](packaging.md)：

```bash
uv venv .tmp/build-venv --python 3.11
uv pip install --python .tmp/build-venv/Scripts/python.exe -e backend
.tmp/build-venv/Scripts/python.exe scripts/check_cli_bundle.py   # 发布链路自检
.tmp/build-venv/Scripts/python.exe scripts/build_installer.py     # 目录 + zip + wheel
```

产物是 `.tmp/release/win-unpacked/` 与其压缩包
`koven-desktop-<版本>-win-x64-unpacked.zip`，外加 CLI wheel
`.tmp/release/wheel/koven_agent-<版本>-py3-none-any.whl`。不发 NSIS 安装器。

E2E 不在每次改 UI 后跑，策略见 [`testing-policy.md`](testing-policy.md)。

---

## 4. 家目录、`.env`、`config.yaml`

### 4.1 家目录结构

默认根：`KOVEN_HOME` → `%LOCALAPPDATA%\Koven`（Linux/macOS 若设了
`XDG_DATA_HOME` 则用 `$XDG_DATA_HOME/Koven`）。

```text
<home>/
  config.yaml              用户配置（唯一可写的 YAML；改完重启引擎生效）
  model_catalog.json       模型窗口目录（`koven models refresh` 采集；key = <provider_id>/<model>@<base_url>）
  .env                     密钥（唯一可写的密钥文件；不进 config.yaml）
  AGENTS.md                全局规则模板（播种用，见下方说明）
  memories/
    MEMORY.md              长期记忆模板（播种用）
    USER.md                用户画像模板（播种用）
  config/                  provider_presets.json / secrets_catalog.json / mcp_catalog.json
                           （内置只读 JSON，缺了启动会自动播种）
  db/swarm.db              SQLite 主库（会话 / 卡 / 证据 / 事件）
  logs/backend.log         引擎日志
  skills/                  用户技能（<name>/SKILL.md；koven skills list 会列出来）
  skills/examples/         示例技能
  workspaces/              会话工作区（新建会话不指定路径时自动建 workspaces/<session_id>）
  sessions/                预留目录（当前没有写入方）
  exports/                 会话导出输出（koven sessions export 默认写 exports/sessions-<时间戳>/）
  attachments/             附件文件根目录
  wt/                      git worktree（<proj>/<sess>）
  snapshots/               文件快照（<proj>/<sess>/wave_<n>）
  cache/                   工具结果全文、网页提取全文
  runtime/
    browser/               Chromium（koven setup-browser 装到这里）
    browser.json           浏览器清单（version / path / installed_at；doctor 据此判断）
    node/                  Node LTS 便携版（koven setup-node / setup 装到这里；npx 型 MCP 用）
    node.json              Node 清单（version / source / sha256 / installed_at）
  gateway/state.json       引擎运行态（serve 写，status/doctor 读）
  cli/                     旧安装器遗留的 CLI venv（`koven desktop` 不再写这里）
  CLI-INSTALL.txt          旧安装器遗留的 CLI 安装提示（新版本不再生成）
```

哪些**真的被读**：`config.yaml`、`model_catalog.json`、`.env`、`db/swarm.db`、`logs/`、`skills/`、
`runtime/browser.json`、`gateway/state.json`。
`AGENTS.md`、`memories/*.md` 目前只是播种模板：引擎读的是**项目仓库根**的
`AGENTS.md`，家目录这两处的注入还没接线。`workspaces/`、`snapshots/`、`wt/`、
`attachments/` 按功能用到时才写。

### 4.2 `.env` 放哪、怎么写

路径固定为 `<家目录>/.env`，不存在就自己新建。支持：

```dotenv
OPENAI_API_KEY=<你的 Key>
export ANTHROPIC_API_KEY="<你的 Key>"
DEEPSEEK_API_KEY='<你的 Key>'
# 注释行
```

规则（按代码行为）：

- 只注入**白名单**内的变量名（白名单来自 `config/secrets_catalog.json`，外加内置兜底名单）；
  名单外的键会被忽略，`koven setup` 会打印被忽略的**键名**；
- 空值不注入（等于没配）；
- **已存在的环境变量优先**：先 `export` / 系统环境变量里设过的，不会被 `.env` 覆盖；
- 只打印键名，从不打印值；
- 旧版 DPAPI 密钥库会在 `setup` / 启动时迁移进 `.env`；`.env` 已存在则跳过，不覆盖。

密钥**只能**放 `.env`。`koven config set` 会直接拒绝 `env`、`*_api_key`、`*_token`、
`*_secret`、`*_password` 之类的键。

### 4.3 `config.yaml` 能改什么（按运行时真实读取点标注）

下表每一行都有运行时消费点（`scripts/check_settings_consumers.py` 会核对设置页里的键），
默认值来自 `storage/app_config.py` 的 `DEFAULT_CONFIG`。读它的位置在代码里，不在本文；
「改完哪里生效」以这一列为准。写入后需重启引擎/桌面 App 才生效。

| 键 | 默认 | 实际作用 |
|---|---|---|
| `model.provider` | `xiaomi` | 默认模型路由用的 provider id（要存在于已配置的 provider 里，否则告警并回退到第一个启用的 provider） |
| `model.model` | `mimo-v2.6-flash` | 上面那个 provider 下用的模型名；留空则用 provider 默认模型 |
| `model.reasoning_effort` | `medium` | `low` / `medium` / `high`；由 `providers/reasoning.py` 映射成各协议的真实参数（OpenAI 系顶层字段、推理模型的 thinking 预算等），端点不支持时自动不传 |
| `agent.max_turns` | `30` | 主会话单轮最多工具循环次数 |
| `agent.allow_writes` | `true` | 设 `false` 后 worker 侧物理裁掉写/执行工具（只读沙箱） |
| `agent.context_window` | `0` | 压缩窗口的**兜底**来源：优先查模型窗口目录（`koven models list` 里那些），再退到这一项；`0` = 没配置，查不到真实窗口就不启用会话折叠（不拿估算值冒充） |
| `memory.enabled` | `true` | 记忆总开关；关掉后 system prompt 不注入长期记忆与画像 |
| `memory.user_profile_enabled` | `true` | 只控制画像（`memories/USER.md`）是否注入，不影响长期记忆 |
| `memory.memory_char_limit` | `8000` | 长期记忆注入的字符预算 |
| `memory.user_char_limit` | `4000` | 画像注入的字符预算 |
| `delegation.max_concurrent_children` | `6` | 同时最多几个子代理；与角色档案的并发上限取**较小值** |
| `delegation.max_iterations` | `30` | 子代理轮次上限；与角色预算取**较小值**，被这项截断时结果标 `max_iterations(config)` |
| `delegation.default_readonly` | `true` | 派单没显式给 ownership 时是否只读；只读 = 子代理工具集里物理裁掉写/执行 |
| `delegation.worktree_isolation` | `false` | `true` 时给子会话建独立 git worktree；非 git 仓或建失败会回落并说明 |
| `terminal.shell` | `auto` | 命令跑在哪个 shell：`auto` / `pwsh` / `powershell` / `cmd`；优先级 工具入参 > `KOVEN_SHELL` > 这一项 > 自动探测（pwsh → powershell → cmd） |
| `terminal.timeout_s` | `120` | 单条命令的默认超时秒数（工具入参可覆盖） |
| `browser.engine` | `auto` | 自动化用哪个浏览器二进制：`auto` = 自带 Chromium → 系统 Chrome → 系统 Edge；`chromium` = 只用自带 Chromium（缺失时装一次）；`chrome` / `msedge` = 只用对应系统通道，起不来才回落 `auto` 并报原因。旧值 `playwright`（框架名）按 `auto` 处理。搜索的 browser 档与内置 MCP 浏览器共用 `integrations/browser_engine.py` 这一份选择/降级 |
| `browser.headless` | `true` | 浏览器是否无头运行；想在桌面看页面就设 `false` |
| `browser.timeout_s` | `30` | 页面导航与操作的超时秒数 |
| `web.search.primary` | `firecrawl` | 搜索首选源；合法值只有 `firecrawl` / `tavily` / `brave` / `exa` / `builtin` / `browser` |
| `web.search.order` | 同上的完整顺序 | `primary` 提到第一位后的其余顺序（去重） |
| `web.extract.char_limit` | `15000` | `web_extract` 未显式传 `char_limit` 时的正文预算；越界夹到 `2000`–`500000`，类型非法回落默认值。工具入参始终优先；全文总会落盘到 `cache/`，不靠配置开关 |
| `tools.computer_use` | `false` | 是否在能力清单里放开「操作鼠标键盘」；只翻开关，不安装任何依赖，真实后端仍按探测结果 |
| `tools.disabled` | `[]` | 全局工具黑名单：列出的工具在 schema 层不展示、执行层也直接拒绝（harness 与 runtime 两条路径共用 `tools/disabled.py`）。未知工具名只 warning 并忽略，不会静默「看似禁用」 |
| `plugins.enabled` | `[]` | 插件加载闸门：只有同时「在这里列出」且「`config/plugins.json` 里已启用」的插件才真正加载；空清单 = 不额外限制，仍以界面开关（plugins.json）为准 |
| `compression.max_context_ratio` | `0.75` | 上下文占用达到窗口的这个比例就触发压缩/折叠（实际生效值会记进压缩日志） |
| `compression.keep_recent_turns` | `12` | 折叠时保留最近多少条消息原样 |
| `streaming.enabled` | `true` | 设 `false` 后不再逐块推 delta，每轮只发一条完整文本（工具事件与 `turn.end` 不变） |
| `approvals.destructive_commands` | `ask` | `allow` / `ask` / `deny`；无人值守路径（chat / headless）没有人能点「允许」，`ask` 会降级为 `deny` 并在拦截事件里标明 `ask->deny(no_operator)` |
| `sessions.auto_title` | `true` | 首条用户消息自动生成会话标题（本地启发式，不调模型；用户手动改过标题就不覆盖） |
| `gateway.host` | `127.0.0.1` | `koven serve` / `status` / `doctor` 共用的监听地址：**`koven serve` 未显式传 `--host` 时读它**；非回环地址必须配 `--token-file` |
| `gateway.port` | `8765` | 同上：**未显式传 `--port` 时读它**（显式 `--port 0` = 让内核分配）；`status` / `doctor` 的端口检查也用同一个解析 |

桌面壳走的是 `koven serve --stdio-handshake`，端口由内核分配（`--port 0`），不读 `gateway.*`。

写法限制（内置的是标准库 YAML 子集，不是完整 YAML）：

- 只能空格缩进，**Tab 直接报错**；
- 不支持锚点、多行字符串、flow mapping（`{a: 1}`）；
- `koven config set` 会把**整个文件重写**（旧文件备份为 `config.yaml.bak`），
  **注释会丢**；想保留注释就手工编辑。

模板与设置页里的键都在上表，写进去就有运行时读取点。两个**没有真实消费点**的旧键已经删除：
`web.extract.save_full_text`（全文始终落盘，不需要开关）与 `sessions.export_jsonl`
（导出改为用户主动执行的命令，见 §4.4）。删掉后若旧 `config.yaml` 里还留着它们，
解析会忽略未知键，不影响启动。

另外支持环境变量覆盖（双下划线分段、段名小写），优先级高于 `config.yaml`：

```bash
export KOVEN__WEB__SEARCH__PRIMARY=builtin
```

### 4.4 会话导出（`koven sessions export`）

导出是用户主动执行的命令，不是配置项（旧键 `sessions.export_jsonl` 已删除）：

```bash
koven sessions export <session-id>                    # 单个会话
koven sessions export --all                           # 全部会话（含已归档）
koven sessions export --all --out ./sessions --format md
```

- `<session-id>` 与 `--all` **二选一**，同时给或都不给都是用法错误（exit 2）；
- `--format` 只有 `jsonl`（默认）/ `md`；`--out DIR` 覆盖默认输出目录；
- 默认输出 `<家目录>/exports/sessions-<YYYYmmdd-HHMMSS>/`，每次新建时间戳目录，不覆盖上一次；
- 每个会话一个文件：`<session_id>.jsonl` / `<session_id>.md`。jsonl 第一行是会话头
  `{"type":"session", ...}`，之后每轮一行 `{"type":"turn", ...}`（`id` / `seq` / `role` /
  `content` / `created_at`，有工具调用时带 `tool_calls`）；md 是 `# 标题` + 元信息 +
  每轮一个 `## <序号>. <role>`；
- 只读：不改库、不动会话 `updated_at`；没有任何会话时只打印「没有会话」，**不建空文件**；
- 完成时逐行打印真实落盘路径与轮数，最后一行是「共导出 N 个会话（M 轮）→ 目录」。

### 4.5 可选依赖：搜索与浏览器

| extra | 内容 | 不装的后果 |
|---|---|---|
| `search` | `trafilatura`（正文提取） | 回退 stdlib `html.parser` 提取，仍可用，质量略差 |
| `browser` | `playwright`（Python 包） | 搜索的 browser 档、`web_extract` 的浏览器渲染不可用 |

`browser` extra 只装 Python 包，**不装 Chromium**（pip 没有 post-install 钩子）。
Chromium 必须由 `koven setup-browser` 下载，落到 `<家目录>/runtime/browser`。
开发环境装 extra：

```bash
cd backend
uv pip install -e ".[browser]" --python .venv/Scripts/python.exe
uv pip install -e ".[search]"  --python .venv/Scripts/python.exe
```

引擎报浏览器不可用时，代码给出的手动修复提示是（仓库根执行）：
`pip install -e "backend[browser]"`，然后 `koven setup-browser`。

`setup-browser` 装包本身有三级兜底：`python -m pip` → `python -m ensurepip --upgrade`
后再 pip → `uv pip install --python <当前解释器>`（uv 建的 venv 常常没有 pip）。
三条都失败才 exit 1，并打印三条可复制命令。

装完之后启动引擎要带上浏览器目录，否则 Playwright 会去自己的默认目录找：

```bash
export PLAYWRIGHT_BROWSERS_PATH="$LOCALAPPDATA/Koven/runtime/browser"
koven serve
```

Windows cmd：`set "PLAYWRIGHT_BROWSERS_PATH=%LOCALAPPDATA%\Koven\runtime\browser"`。
`setup-browser` 结束时会打印这一句。桌面壳当前不会替引擎设置这个变量，
所以桌面端要用浏览器档时，把它设成用户环境变量再重启 App。

---

## 5. FAQ

### 1) 没装 Playwright / 没装浏览器，会怎样？

搜索和提取照常工作，只是少了最后一档：

- 搜索仍有零配置的 `builtin` 档（DuckDuckGo HTML + `httpx`），没有 Key 也能出结果；
- `web_extract` 仍走本地提取（`trafilatura` 或 stdlib），只是 SPA / 反爬页面抽不出正文；
- `browser` 档被跳过，`GET /api/v1/capabilities` 里浏览器能力标 `degraded`；
- 服务启动不受影响。

要补：`koven setup-browser`，并给引擎进程设 `PLAYWRIGHT_BROWSERS_PATH`（§4.5）。

### 2) `koven doctor` 的 9 项是什么？

| # | 检查项 | 查什么 | FAIL 时怎么办 |
|---|---|---|---|
| 1 | 数据目录可写 | 建受管目录并写探针文件 | 查目录权限 / 盘符是否存在 |
| 2 | 内置配置文件 | `<home>/config/` 下 3 个 JSON 是否齐全 | 跑一次 `koven setup` 或启动引擎会播种 |
| 3 | 家目录文件 | `config.yaml` 必需；`.env` / `AGENTS.md` / `memories` 只显示有无 | `koven config set` 或 `koven setup` 建 `config.yaml` |
| 4 | `config.yaml` | 能否解析 + 打印生效字段 | 按报错改语法（Tab、锚点、flow mapping 都不支持） |
| 5 | `.env 密钥文件` | 文件是否存在（内容不读不打印） | 在线模型需要；离线/本地模型可忽略 |
| 6 | ripgrep | 能否找到 `rg` | 没有也还能用，`search_code` 降级为 Python 扫描 |
| 7 | git | PATH 上有没有可执行的 git | worktree / merge 需要 |
| 8 | 端口 | `gateway.port`（默认 8765）或 state 里的端口能否 bind | 换 `koven serve --port <端口>`，或腾出该端口 |
| 9 | 浏览器运行时 | `runtime/browser.json` 存在且登记的目录还在 | `koven setup-browser`（删过浏览器就重装） |

注意：`doctor` **不是只读命令**，它会先按启动链补齐家目录 / `.env` / 密钥迁移。

### 3) 为什么 doctor 有 FAIL，退出码还是 0？

`doctor` 正常跑完就是 0，某一项 FAIL 也不影响退出码（参数/用法错误才是 2）。
**看输出里的 `[FAIL]` 行，不要看退出码。** `--json` 时看 `ok` 字段和 `checks[].status`。

### 4) 桌面提示「CLI 自动安装没有成功」

先看 `%LOCALAPPDATA%\Koven\CLI-INSTALL.txt`，里面是失败原因 + 可复制命令。手动装：

```powershell
# Windows：用安装器自管 uv（下载到 <home>\runtime\uv），失败原因看安装器输出
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\install.ps1 -SkipSetup
```
```bash
# Linux / macOS：scripts/install.sh --skip-setup（uv 下到 <home>/runtime/uv）
```

然后重启 App。也可以设 `KOVEN_CLI` 指向已有的 `koven.exe` 让它直接用。
自动安装同一台机器只尝试一次；装好后如果 App 还是找不到，重开终端/App 让 PATH 快照刷新。

### 5) 8765 端口被占用，改 `config.yaml` 有用吗？

分情况：

- 命令行 `koven serve`（**不传/未显式传 `--port`**）→ 读 `config.yaml` 的 `gateway.port`，
  改成别的端口重启即可；传了 `--port` 就以参数为准（`--port 0` 交给内核分配）。
- 桌面 App → 走 `koven serve --stdio-handshake`，端口由内核分配，**不受** `gateway.port` 影响；
  它有自己的一套端口选择逻辑。
- `koven doctor` 用同一份解析检查端口占用，所以改完配置后 doctor 报的端口也会跟着变。

### 6) `koven config set` 之后注释全没了？

正常行为：写盘会整文件重写，旧文件备份成 `config.yaml.bak`。想保留注释就手工改文件。

### 7) `.env` 里配了 Key，为什么没生效？

按顺序排查：

1. 键名必须在白名单里（`config/secrets_catalog.json`；`koven setup` 会打印被忽略的键名）；
2. 值不能是空；
3. 同名环境变量已经存在时，**环境变量优先**，`.env` 不会覆盖它；
4. 改完要重启引擎（或重跑 `koven setup`）才会重新注入。

### 8) 想把数据放到别的盘？

设 `KOVEN_HOME`（例如 `E:\koven-data`），CLI 和桌面都要设成同一个值。
非空时完全以它为准，不会再把数据写回 `%LOCALAPPDATA%\Koven`。

### 9) 为什么有的会话是只读的？

会话默认 `agent_mode=chat`；「只读」不是全局设置，是**委派子代理的属性**：
委派阶段为只读且没有 ownership 时，子代理的 schema 里根本没有写/执行工具。
主 agent 的写权限由 `agent.allow_writes` 控制（见 §4.3）。

### 10) 浏览器装好了，工具还是说不可用？

两个独立条件都要满足：

1. `playwright` 能 import（`koven setup-browser` 会装；也可 `pip install -e "backend[browser]"`）；
2. 引擎进程能找到 Chromium：设 `PLAYWRIGHT_BROWSERS_PATH=<home>/runtime/browser`，
   或让 Playwright 默认目录（`%LOCALAPPDATA%\ms-playwright` 等）里有 chromium / chrome / msedge。

用哪一类由 `browser.engine` 决定（§4.3）：`chrome` / `msedge` 只用系统已装浏览器，不需要下载
Chromium；`chromium` 只认 `koven setup-browser` 装的那份；`auto` 按「自带 → Chrome → Edge」回落。

`runtime/browser.json` 只用于 doctor 与能力上报，不会自动改环境变量。
