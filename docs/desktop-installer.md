# 桌面安装：双击 `koven-setup.exe` 或命令行脚本

两种装法装出来的东西完全一样（同一个 CLI、同一个家目录 `%LOCALAPPDATA%\Koven`），
按用户习惯选一种即可：

| 方式 | 适合谁 | 入口 |
|---|---|---|
| 双击引导器 | 不想开终端；只要「装上能用」 | Release 里的 `koven-setup-<版本>-win-x64.zip` → 解压 → 双击 `koven-setup\koven-setup.exe` |
| 命令行脚本 | 已装 Python / 想看清每一步输出 / CI | 仓库里 `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\install.ps1` |

> **没有代码签名**：仓库目前没有证书，`koven-setup.exe` 与 `Koven.exe` 都是未签名产物。
> 第一次运行 Windows 会弹 SmartScreen（「Windows 已保护你的电脑」）：
> 点「更多信息」→「仍要运行」即可。我们**不会**伪造签名，也不会把这一步藏进安装流程。

---

## 1. 双击引导器做什么

窗口按顺序跑六个阶段，每个阶段都有状态、日志和可诊断的失败信息：

| # | 阶段 | 做什么 |
|---|---|---|
| 1 | 准备 uv | 找 `uv`；没有就把官方独立版解到 `%LOCALAPPDATA%\Koven\tools\uv`（不改系统 PATH / 注册表） |
| 2 | 安装 Python 3.12 | `uv python install 3.12`（独立解释器，不碰用户已装的 Python） |
| 3 | 安装 Koven CLI | 从 GitHub Release 下 `dev_swarm_backend-*.whl`，`uv tool install` 装成 `koven` 命令 |
| 4 | 初始化家目录与运行时 | `koven setup --home <家目录> --no-desktop`：家目录布局、`.env`、旧密钥迁移、浏览器运行时（自带 Node 运行时的落地也在 setup 链路里） |
| 5 | 构建或安装桌面壳 | 默认**本地构建**：`npm ci` → `electron-vite build` → `electron-builder`（target: dir）→ `koven desktop install --from .tmp\release\win-unpacked`；`--prebuilt` 时改为下载 Release 的 `koven-desktop-*-win-x64-unpacked.zip` 再 `desktop install --from <zip>` |
| 6 | 创建桌面快捷方式 | `koven desktop shortcut --create`（阶段 5 一律带 `--no-shortcut`，快捷方式只在这一步建，失败点更清楚） |

### 桌面壳：本地构建 vs 预构建

- **默认本地构建**：需要源码树（`apps/desktop/package.json`）和 Node.js（含 npm）。
  引导器会自己找源码树（exe 放在仓库里、或用 `--repo` 指定）。
- **`--prebuilt`**：从 Release 下预构建 zip。**双击用户的常规路径**——exe 单独下发时
  附近没有源码树，引导器会自动退到这条路线，并在日志里写明原因（不会静默换路线）。
- `--local` 强制本地构建；找不到源码树属于**参数错误**，退出码 2，不会跑到一半才红。

### 参数

```text
koven-setup.exe [--home DIR] [--version 0.2.4] [--prebuilt | --local]
                [--repo DIR] [--dry-run] [--no-gui]
```

| 参数 | 作用 |
|---|---|
| `--home DIR` | 数据根，透传成 `koven setup --home` / `koven desktop ... --home`（默认 `%LOCALAPPDATA%\Koven`） |
| `--version 0.2.4` | 指定 Release（`0.2.4` 与 `v0.2.4` 都认），默认 latest |
| `--prebuilt` / `--local` | 桌面壳来源（见上） |
| `--repo DIR` | 本地构建用的源码树 |
| `--dry-run`（也接受 `-DryRun`） | 只打印计划：不联网、不装东西、不开窗口；日志照写 |
| `--no-gui` | 不开进度窗口，直接在终端跑 |

退出码：`0` 成功；`1` 某阶段失败；`2` 参数错误。

### 失败时会看到什么

窗口里显示：

- 失败的阶段名与原因（例如 `npm ci 失败（exit 1）`）；
- **可复制的命令**（上面有「复制失败命令与日志路径」按钮）；
- 日志文件路径。

日志固定写到：

```
%LOCALAPPDATA%\Koven\logs\setup-<yyyyMMdd-HHmmss>.log
```

（`--dry-run` 也写同一份日志，CI 冒烟就是靠它判断「六个阶段都跑到了」。）

---

## 2. 从源码构建 `koven-setup.exe`

```bash
python scripts/build_setup_exe.py            # 建 .tmp/setup-build-venv + PyInstaller + 打包 + 冒烟
python scripts/build_setup_exe.py --dry-run  # 只打印计划
python scripts/build_setup_exe.py --no-smoke # 跳过构建后的 --dry-run 冒烟
```

产物全部在仓库 `.tmp/` 下（绝不写系统临时目录）：

```
.tmp/release/
├── koven-setup/                            # PyInstaller onedir：koven-setup.exe + _internal/
├── koven-setup-<版本>-win-x64.zip          # Release asset（与 onedir 内容一致）
└── setup-manifest.json                     # 版本 / 字节 / sha256 / signed: false
```

### 为什么是 onedir，为什么发 zip

- **onedir 不是单文件**：onefile 每次启动都要解压到临时目录（双击后要等几秒才出窗口，
  用户以为没反应），而且自解压行为容易被杀软误报。
- 所以 onedir 的 `koven-setup.exe` 必须和自己的 `_internal/` 同目录；**分发用 zip**，
  解压后双击 `koven-setup\koven-setup.exe`。不要把 zip 改名成 `.exe`。
- PyInstaller 只装在 `.tmp/setup-build-venv`（脚本自己建），**不会**污染
  `backend/.venv`、也不会往用户机器上装它。

### CI 怎么发

`.github/workflows/release.yml` 的 `build-setup-installer` job（`needs: build-windows`）：

1. tag 推送 / 手动触发都会构建并跑内置 `--dry-run` 冒烟；
2. 产物上传为 workflow artifact `koven-setup-windows`；
3. 打 `v*` tag 时 `gh release upload --clobber` 把 zip 挂到同名 Release
   （排在 `build-windows` 之后，Release 已经存在，不会抢建）。

---

## 3. 排错

| 现象 | 原因 / 处理 |
|---|---|
| 双击后什么都没有 | 确认解压了整个 zip（`_internal/` 与 exe 同级）；看 `%LOCALAPPDATA%\Koven\logs\` 最新日志 |
| SmartScreen 拦下 | 未签名，正常；「更多信息 → 仍要运行」 |
| 阶段 3 下载 403/404 | 仓库私有：设置 `GITHUB_TOKEN`（有仓库读权限）或先 `gh auth login`，再重跑 |
| 阶段 5 报缺 Node | 本地构建需要 Node.js：`winget install -e --id OpenJS.NodeJS.LTS`；或改用 `--prebuilt` |
| 阶段 5 报找不到源码树 | exe 不在仓库里；加 `--repo D:\path\to\koven`，或直接用 `--prebuilt` |
| 想确认会做什么 | `koven-setup.exe --dry-run`（不联网、不改系统） |
