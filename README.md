# Koven

**运行在你本机与服务器上的多角色 AI 开发团队。CLI 是核心引擎，提供桌面端与内置浏览器端双入口。**

Koven 可以作为你的本地开发协作者：由主智能体负责沟通拆解与项目追踪，按需协同后端、前端、审核等不同角色并行工作，所有改动与运行结果都在你自己的环境中真实执行。

- **双端一致体验**：Windows 提供原生桌面客户端（Electron + React），同时支持免装 Node 的浏览器 Web UI——在 Linux、macOS 或远程服务器上运行 `koven serve` 即可直接在浏览器中使用完整界面。
- **零环境依赖安装**：内置安装器自动管理独立版本的 `uv`、Python 3.12、Node.js 运行时与内置浏览器，不污染系统全局环境。
- **主流模型全接入**：支持 OpenAI、Anthropic、Gemini、DeepSeek、智谱、小米等云端与兼容接口，也支持直接连接本地模型（如 LM Studio、Ollama）。
- **本地工作区与隐私**：会话记录、项目索引、密钥与运行日志均保存在本地家目录中；API 密钥加密存储。

---

## 快速安装

### Windows

**方式 A：可视化安装器（推荐新手）**

前往 [GitHub Releases 最新版本](https://github.com/zhic49280-oss/koven/releases/latest) 下载 **`koven-setup.exe`**，双击即可向导式完成安装。

**方式 B：PowerShell 一键安装（无需预先安装 Python / Node / uv）**

```powershell
# 安装 CLI + 托管运行时（包含内置 Web UI）
irm https://github.com/zhic49280-oss/koven/releases/latest/download/install.ps1 | iex
```

如需同时安装 Windows 桌面客户端，可下载脚本并加上 `-Desktop`（使用托管 Node 本地构建）或 `-Prebuilt`（直接拉取预构建桌面包）：

```powershell
irm https://github.com/zhic49280-oss/koven/releases/latest/download/install.ps1 -OutFile "$env:TEMP\koven-install.ps1"
& "$env:TEMP\koven-install.ps1" -Prebuilt
```

---

### Linux / macOS（含远程 VPS 无头网关）

```bash
curl -fsSL https://github.com/zhic49280-oss/koven/releases/latest/download/install.sh | bash
```

> Linux 与 macOS 暂不提供桌面客户端，安装时会自动跳过桌面端并配置完整 CLI + Web UI 运行时。

---

## 快速开始

安装完成后在新终端运行：

```bash
# 1. 环境自检（首次运行可检查模型密钥与浏览器/Node 就绪状态）
koven doctor

# 2. 启动本机引擎与 Web UI（默认监听 http://127.0.0.1:8765）
koven serve
```

- 启动 `koven serve` 后，使用浏览器访问终端输出的地址即可进入完整控制台；在地址后附加 `#gateway_token=<你的Token>` 可自动完成鉴权登录（页面会自动保存会话并清除地址栏上的 Token）。
- 如需部署在远程服务器上供本机连接，建议通过 SSH 端口转发（如 `ssh -L 8765:127.0.0.1:8765 your-server`）或按需配合 `--host 0.0.0.0` 与网关 Token 接入。

---

## 日常更新

```bash
koven update
```

- **Windows（已装桌面端）**：自动检查并同步更新 CLI 与桌面客户端；仅装 CLI 时只更新 CLI。
- **Linux / macOS**：仅更新 CLI（含内嵌 Web UI 资源）；当有新版本发布时，桌面端与 Web UI 底部状态栏也会自动显示更新提醒。
- **检查版本而不改动本机文件**：`koven update --check`。

---

## 默认数据目录

- **Windows**：`%LOCALAPPDATA%\Koven`
- **Linux / macOS**：`~/.koven`（也可通过环境变量 `KOVEN_HOME` 或命令行 `--home` 自定义）

---

## 更多文档

- [安装与远程网关配置指南](docs/INSTALL.md)
- [仓库文档索引](docs/README.md)
