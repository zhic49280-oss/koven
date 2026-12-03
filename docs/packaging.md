# Windows 打包：CLI wheel + 桌面 dir/zip

> 适用范围：`E:\vscode\dev-swarm-desktop` 的发版产物。
> 现行形态（2026-12-04 起，提交 `414b752`）：backend 打成 **CLI wheel 单独发布**，
> 桌面壳只出 **`win-unpacked/` 目录 + zip**。旧的 PyInstaller sidecar 已删除，
> 见第 7 节。

## 1. 一次打包产出什么

```
.tmp/release/
├── win-unpacked/                                       # electron-builder target: dir
│   ├── Koven.exe
│   └── resources/app.asar
├── koven-desktop-<desktop-ver>-win-x64-unpacked.zip    # 上面目录压成 zip（Release asset）
├── release-manifest.json                               # 产物路径 / 字节 / sha256
└── wheel/
    ├── cli-manifest.json                               # 版本 / console script / sha256
    └── dev_swarm_backend-<ver>-py3-none-any.whl        # CLI 的 Release asset（PEP 427 原名）
```

- 桌面包由 `scripts/build_installer.py` 建：`uv build --wheel` 出 CLI wheel →
  `electron-vite build` → `electron-builder --win`（`win.target: dir`）→ 把
  `win-unpacked/` 压成 zip（有 7z 用 7z，没有就用 stdlib zipfile，内容一致）。
- zip 里保留一层 `win-unpacked/`；`koven desktop install` 的 `_locate_unpacked_root`
  能认出这层。asset 名里的 `win` / `x64` / `unpacked` 是打分加分词，
  `setup` / `portable` / `installer` 是减分词（见 `backend/dev_swarm/cli.py`）。
- wheel 文件名**保持 PEP 427 原名**。改成 `koven-<ver>-py3-none-any.whl` 后 pip/uv 会以
  「dist-info 目录名与文件名不一致」拒装（实测），CLI 的安装命令也就失效了。
- 桌面壳**不带后端**：本地引擎来自用户 `pipx` / `uv tool` 装的 `koven`
  （解析顺序见 `apps/desktop/electron/sidecar.ts`）。

## 2. 构建步骤

```bash
# 在仓库根执行；中间物全部落 .tmp/（gitignore）
uv venv .tmp/build-venv --python 3.11
uv pip install --python .tmp/build-venv/Scripts/python.exe -e backend

# 全量：CLI wheel → renderer build → electron-builder(dir) → zip → release-manifest.json
.tmp/build-venv/Scripts/python.exe scripts/build_installer.py

# 只复用已有产物中的一部分
.tmp/build-venv/Scripts/python.exe scripts/build_installer.py --skip-wheel     # 复用 .tmp/release/wheel
.tmp/build-venv/Scripts/python.exe scripts/build_installer.py --skip-renderer  # 复用 apps/desktop/out
```

铁律（脚本已内置断言）：

- 产物只写仓库 `.tmp/`：`TEMP` / `TMP` / `TMPDIR`、npm 缓存、electron-builder 缓存全部钉在
  `.tmp/`，不往 `%LOCALAPPDATA%\Temp` 丢大文件。
- 打 zip 前必须存在 `win-unpacked/Koven.exe`；打完回读 zip 确认里面真有它。
- `release-manifest.json` 记录每个 asset 的路径 / 字节 / sha256。
- `electron-builder.yml` 只允许 `win.target: dir`；`nsis` / `portable` / `extraResources` /
  `extraFiles` 出现即被 `check_cli_bundle.py` 判红（不再随包 sidecar 或 wheel）。

## 3. 不跑完整打包的自检（几十秒，CI 必跑）

```
python scripts/check_cli_bundle.py             # 必要时现构建 wheel；含 pip/uv --dry-run
python scripts/check_cli_bundle.py --no-build  # 只核对已有 wheel，不构建
python scripts/check_cli_bundle.py --json
```

检查项：pyproject 的 version + `[project.scripts]`；`build_installer.py` 的
wheel → electron-builder → zip 顺序与 zip 命名；`electron-builder.yml` 只有 `dir`
target（无 nsis/portable/extraResources/extraFiles）；`release.yml` 保留自检门禁并上传
`*.zip` + `*.whl`；wheel 的 METADATA/WHEEL/RECORD、版本、`koven` entry point；
`pip install --dry-run`（无 pip 时退回 `uv pip install --dry-run`）；真调用
`_pick_desktop_asset` 确认打分选中 `koven-desktop-<ver>-win-x64-unpacked.zip`。

## 4. 内置只读配置（`config/*.json`）

装完设置页立刻要用的三张表：`provider_presets.json`、`secrets_catalog.json`、
`mcp_catalog.json`。它们有两份副本，**必须逐字节一致**：

| 副本 | 谁在用 |
|---|---|
| `config/*.json`（仓库根） | 源码态运行；`fetch_provider_logos.py`、`verify_mcp_catalog.py`、`check_ui_copy.py` |
| `backend/dev_swarm/config/*.json` | hatchling 默认打进 wheel；`storage/seed.py::bundled_config_dir()` 在 pip 安装布局下读它，再首次播种到 `<home>/config/` |

`backend/tests/test_packaging_config_assets.py` 钉住「两份都在 + 内容一致」，不依赖真构建
wheel。改配置时两份一起改，否则源码跑与 pip 装跑会读到不同预设表。

> 历史教训：2026-12-03 真机装完设置页三个接口全 500/400（`PRESET_CATALOG_INVALID`），
> 根因就是当时 PyInstaller 打包清单漏了 `config/`。换成 wheel 后失效模式变成「包内副本
> 缺失或与仓库根漂移」，所以测试改钉第 4 节这两条。

## 5. ripgrep（现状：不随包）

- 打包版**不再携带** `bin/rg.exe`（以前的 sidecar 会带），`search_code` 的解析顺序实际是：
  `DEVSWARM_RG_PATH` → `PATH` 上的 `rg` → 纯 Python 逐文件扫描（`meta.engine == "python"`）。
- `scripts/fetch_ripgrep.py` 仍然保留，但服务对象只剩 CI 与后端测试
  （`.github/workflows/ci.yml` 会下载真 `rg` 给 `tests/test_builtin_rg.py` 用），与发版无关。
- 代码里的 `sys._MEIPASS` / `sys.frozen` 兼容分支（`find_ripgrep`、`seed.bundled_config_dir`）
  保留，但现行链路不再产生这种冻结产物。

## 6. 精选 MCP 清单与真连验证

`config/mcp_catalog.json`（打包侧清单，4 项必备）：

| id | command / args | 运行时 | 风险 | 实测工具数 |
| --- | --- | --- | --- | ---: |
| playwright | `npx -y @playwright/mcp@latest` | npx（需网络首次下载） | medium | 25 |
| windows-computer-use | `uvx windows-mcp serve` | uvx | high（需 confirm） | 21 |
| python-mcp | `python -m dev_swarm.integrations.builtin_mcp.demo_server` | 内置 Python | low | 3 |
| web-search | `python -m dev_swarm.integrations.builtin_mcp.web_search_server` | 内置 Python | low | 2 |

`python scripts/verify_mcp_catalog.py` 逐条真起子进程跑 `initialize + tools/list`：
任何一条失败 → exit 1 并打印错误码/消息/stderr 尾部；运行期依赖（npx/uvx）缺失直接判失败。
报告写入 `.tmp/mcp_catalog_report.json`。

以及修过的两个真 bug（都有测试）：

- **`.cmd` 无法 spawn**：Windows 的 `npx` 是 `npx.cmd`，`CreateProcess` 直接报
  `WinError 2`。`MCPClient.start()` 现在经 `spawn_argv()` 走 `cmd.exe /d /c`，
  `backend/tests/test_packaging_mcp.py` 用真实 `.cmd` 拉起 MCP server 复现验证。
- **`windows-mcp` 缺子命令**：`uvx windows-mcp` 直接以 `Missing command.` 退出，
  必须 `uvx windows-mcp serve`。

与 UI 精选目录的关系：`backend/dev_swarm/integrations/mcp_catalog.py` 是 P4-01 的安装目录，
同 id 条目的 `command/args` 必须与 JSON 一致（`test_packaging_mcp.py` 守住）；
`web-search` 目前只在打包清单里，UI 目录尚未暴露。

## 7. 已废弃：PyInstaller sidecar（2026-12-04 删除）

`scripts/build_runtime.py`、`scripts/sidecar_entry.py` 已删除，其职责由
**CLI wheel + 桌面 dir/zip** 取代（`414b752` 起桌面壳不再随包后端，sidecar 产物无人消费）。

- 旧脚本做什么：用 PyInstaller `--onedir` 把 `dev_swarm` 冻成 `sidecar.exe`（内嵌 Python 3.11 +
  自带 `bin/rg.exe`），带 `--exclude-module` 剔除表、裸环境冒烟、`runtime-manifest.json`。
- 为什么删：CI（`.github/workflows/*.yml`）已不调用；`electron-builder.yml` 不再有
  `extraResources`；`rg` 全仓只命中测试与文档。留着只会让人误以为发版还要跑它。
- 连带删除：`backend/tests/test_packaging_config_assets.py` 里「加载 build_runtime 模块断言
  `DATA_FILES` / `EXTRA_DATA_DIRS`」的两条测试，已改写为第 4 节的「两份配置副本必须一致」。
- 历史数字（2026-12-02 实测，**仅存档，现行链路无法复现**）：`sidecar/` 119 文件 /
  42.5 MB，其中 `bin/rg.exe` 5.4 MB，运行时本体 37.1 MB；冷启动到 `READY` 约 1.25 s；
  体积红线 125 MB。
- 旧脚本里的剔除表（tkinter / matplotlib / pytest / torch …）与「`opentelemetry` 被
  fastapi 硬依赖、不可剔除」的结论随之作废；wheel 安装由 pip 解析依赖，不再有剔除概念。

## 8. 已知限制 / 后续（P5-04）

- `config/mcp_catalog.json` 的 `web-search` 条目尚未进入 UI 精选目录（P4-01 范围）。
- `/health` 的真实路由是 `/api/v1/health`（Bearer 豁免）；验收里说的「/health 200」请按
  此路径核对。
- 打包后**没有**自动的「解压 → 启动」冒烟：`build_installer.py` 只断言
  `win-unpacked/Koven.exe` 存在、zip 回读含该 exe、`release-manifest.json` 记了 sha256；
  要验「解出来能跑」得手工解 zip，再以 `DEVSWARM_SMOKE=1` 启动 `Koven.exe`
  （本地引擎来自用户机已装的 `koven` CLI，见 `sidecar.ts` 的解析顺序）。
- 浏览器档（playwright）不是 CLI 的默认依赖，只在 `backend/pyproject.toml` 的
  `[project.optional-dependencies].browser` 里；普通 `pipx install` 装出来的 CLI 没有它，
  `capabilities.browser.available` 为 false 并走降级（见 `BACKLOG.md` 的 `B-D17`）。

## 打包后的校验

| 脚本 / 步骤 | 证明什么 | 何时跑 |
|---|---|---|
| `scripts/check_cli_bundle.py` | 发布链路自检：wheel 可装、`electron-builder.yml` 只出 `dir`、wheel → electron-builder → zip 的顺序与 zip 命名、`_pick_desktop_asset` 选中桌面 zip | 打包前 / CI 门禁 |
| `scripts/build_installer.py` 内置断言 | `win-unpacked/Koven.exe` 存在、zip 回读含该 exe、`release-manifest.json` 的路径 / 字节 / sha256 | 每次打包 |
| `scripts/verify_clean_install.ps1` | 真·干净机器（新本地账户 / 另一台机器 / CI windows-latest）：zip 装→查产物/`desktop.json`→（可选）启→清理 | 发版前人工 |

`scripts/verify_clean_install.ps1` 按当前 zip 形态写：`-ZipPath <zip>` 在临时 home 里执行
`koven desktop install --from <zip> --no-shortcut`，断言 `desktop\app\Koven.exe` 存在、
`app\koven-version.json` 版本可读、`desktop.json` 字段齐全（version / source / source_kind /
download_method / installed_at / install_dir / exe），最后清理临时 home。可选 `-Launch` 启动
`Koven.exe` 5 秒后关闭，只验进程起来过（不验 UI）；`-HomeDir <空目录>` 可保留现场排查。
PATH 上没有 `koven` 时脚本直接 FAIL（退出码 2）并说明原因，不伪造通过。退出码：0 全过 /
1 有检查失败 / 2 参数或环境不满足。

### 冒烟约定

- 安装后的 exe **不要**传 `--smoke`（打包版 Electron 判 bad option），只用环境变量 `DEVSWARM_SMOKE=1`。
- 启动前必须剔除 `ELECTRON_RUN_AS_NODE`，否则 electron 会当 node 跑：秒退、`--version` 输出 Node 版本。
