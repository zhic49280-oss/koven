# Windows 打包：内置 Python 运行时（P5-03）

> 适用范围：`E:\vscode\dev-swarm-desktop` 的后端 sidecar 产物与随包二进制。
> 结论先行：**必须 `--onedir`，严禁 `--onefile`**；产物只写仓库 `.tmp/`；构建脚本自带
> 裸环境冒烟与体积/僵尸自查，跑不过就不算构建成功。

## 1. 一次构建产出什么

```
.tmp/dist-runtime/
├── runtime-manifest.json            # 版本号 / 文件数 / 总字节 / 逐文件 sha256 / 剔除表
└── sidecar/                         # 直接交给 electron-builder extraResources
    ├── sidecar.exe                  # PyInstaller 引导程序（PYZ 内嵌全部纯 Python 模块）
    ├── bin/
    │   ├── rg.exe                   # 官方 ripgrep 14.1.1（Windows x64 静态版）
    │   └── COPYING                  # ripgrep 双许可（MIT/Unlicense），随包必须保留
    └── _internal/
        ├── python311.dll            # 内嵌解释器（用户机器无需装 Python）
        ├── _internal 依赖 DLL/pyd    # ssl / sqlite3 / crypto / watchfiles …
        ├── dev_swarm/roles/role_skills/   # 角色技能正文（.md，运行期按路径读取）
        ├── dev_swarm/skills/dev_swarm/    # 内置协调者 SKILL.md
        └── pydantic_core / websockets / win32 …（被真实 import 的扩展）
```

实测（Python 3.11.15 / PyInstaller 6.22.3，2026-12-02）：

| 指标 | 数值 |
| --- | --- |
| 文件数 | 119 |
| 产物总字节 | 42,503,327 B（42.5 MB） |
| 其中 `bin/rg.exe` | 5,407,744 B（5.4 MB） |
| 运行时本体（不含 `bin/`） | 37,095,454 B（37.1 MB） |
| 对照组（不剔除任何模块） | 39,321,701 B（39.3 MB） |
| 剔除收益 | 2,226,247 B（5.7%） |
| 构建 venv 的 site-packages | 92,747,624 B（92.7 MB，对照：整包复制会多一倍） |
| 体积红线（05 P5-03） | 125 MB（`verify_artifact` 硬断言） |
| 冷启动到 `READY`（裸环境） | 1.25 s（含 uvicorn 启动） |

> 「剔除收益」比剔除表逐项之和高，是因为逐项统计的是**对照产物里该包出现的字节**
> （可能有 PYZ + 磁盘副本重复计数），而构建脚本打印的差值是两个真实产物的差；
> 对外报数一律用后者。

## 2. 构建步骤（从零到可验收）

```bash
# 0) 在仓库根执行；构建 venv 放 .tmp（gitignore），不污染 backend/.venv
uv venv .tmp/build-venv --python 3.11
uv pip install --python .tmp/build-venv/Scripts/python.exe -e backend "pyinstaller>=6.10,<7"

# 1) 下载 + 校验官方 ripgrep（幂等；sha256 写死在脚本常量里）
.tmp/build-venv/Scripts/python.exe scripts/fetch_ripgrep.py

# 2) 对照组（只用于体积对比，可跳过）
.tmp/build-venv/Scripts/python.exe scripts/build_runtime.py --baseline

# 3) 正式构建：PyInstaller --onedir + 剔除 + 随包 rg + 裸环境冒烟 + manifest
.tmp/build-venv/Scripts/python.exe scripts/build_runtime.py

# 4) 精选 MCP 四项真连验证
.tmp/build-venv/Scripts/python.exe scripts/verify_mcp_catalog.py
```

关键实现点：

* **入口**：`scripts/sidecar_entry.py` 只做 `from dev_swarm.server_main import main`，
  启动逻辑 100% 复用源码；`--paths backend` 让 PyInstaller 静态分析覆盖整个包。
* **数据文件**：`roles/role_skills`、`skills/dev_swarm` 通过 `--add-data` 进包；这两个
  目录是 `.md`，PyInstaller 不会自动收集。
* **中间物**：`--distpath/--workpath/--specpath` 以及子进程 `TMP/TEMP/TMPDIR` 全部指向
  `.tmp/`；构建过程不往 `%LOCALAPPDATA%\Temp` 写大文件。
* **裸环境冒烟**：用 `PATH=C:\Windows\system32;C:\Windows`、无 `VIRTUAL_ENV`/`PYTHONPATH`
  拉起 `sidecar.exe`，写 stdin 握手 → 等 `READY` → 请求 `/api/v1/health`、`/api/v1/roles`
  → 关 stdin 期望退出码 0 → `tasklist` 断言无残留 `sidecar.exe`。
* **产物自检**：扫描产物目录，出现 `.venv`/`node_modules`/`__pycache__`/`.git`/
  `site-packages`/`secrets.dpapi` 任何一项即失败；体积超 125 MB 即失败；缺 `bin/rg.exe`
  即失败。

## 3. 剔除列表（`--exclude-module`）

| 包 | 对照产物中字节 | 构建 venv 安装体积 | 理由 |
| --- | ---: | ---: | --- |
| setuptools | 2,443,547 | 4,629,256 | 构建期工具，运行期无 `pkg_resources` 需求 |
| yaml (PyYAML) | 539,399 | 758,020 | 配置只读写 JSON |
| pywin32 | 496,314 | 11,991,626 | 进程/窗口用 ctypes 直调 Win32 |
| sphinx/docutils/pydoc_data | 483,641 | 0（未安装） | 文档生成，运行期只用 logging |
| distutils | 384,637 | 0 | Python 3.12 起移除，防 setuptools 影子包 |
| tkinter / matplotlib / pytest / IPython / numpy / pandas / scipy / PIL / torch / pip / Qt / boto3 / sqlalchemy 等 | 0（本 venv 未安装） | — | 预防性剔除：开发机装了这些包时，PyInstaller 可能顺着可选导入拖进来 |

**不能剔除**（被冒烟打回，已写进 `scripts/build_runtime.py` 的注释）：

* `opentelemetry`：`fastapi>=0.165` 的 `fastapi/telemetry/_api.py` 在 import fastapi 时
  就硬依赖它。剔除后 sidecar 直接 `ModuleNotFoundError: No module named 'opentelemetry'`
  并以退出码 1 结束（本次构建真实踩到，冒烟拦住）。约 227 KB，留着。

新增剔除时的纪律：改完必须重跑 `build_runtime.py`（它会真启动 + 打两个端点），
不能只看「构建成功」。

## 4. ripgrep 集成

* `scripts/fetch_ripgrep.py`
  * URL 固定 `ripgrep-14.1.1-x86_64-pc-windows-msvc.zip`；
  * zip sha256 写死为 `d0f534024c42afd6cb4d38907c25cd2b249b79bbe6cc1dbee8e3e37c2b6e25a1`
    （与官方 Release 的 `.sha256` 资产一致）；不符即删除下载物并失败；
  * 产物：`.tmp/vendor/rg/rg.exe`（5,407,744 B，sha256 `f162b54d…c5d2`）、`COPYING`、
    `rg-manifest.json`；支持 `--force` 与 `--from-zip`（离线/内网镜像）。
* 后端解析顺序（`dev_swarm/tools/builtin_tools.py: find_ripgrep`）：
  1. `DEVSWARM_RG_PATH`（运维覆盖）；
  2. 随包 `rg.exe`：`<sidecar.exe 目录>/bin/rg.exe`（PyInstaller onedir 布局）或
     `sys._MEIPASS/bin/rg.exe`；
  3. `PATH` 上的 `rg`（开发机已安装时）；
  4. 都没有 → 纯 Python 逐文件扫描（`search_code` 的 `meta.engine == "python"`）。
* 观测字段：`search_code` 结果的 `meta.rg_source` = `bundled` / `path` / `none` /
  `missing`（解析到但调用瞬间被删），`meta.rg_path` 为实际使用的二进制路径。
* 测试：`backend/tests/test_builtin_rg.py`
  * 真实 rg 放进模拟 `<bundle>/bin/rg.exe` 且 `which` 一旦被调用即失败 → 证明走内置；
  * `sys.frozen=True` + `<exe_dir>/bin/rg.exe` → 证明真实冻结布局；
  * `which` 返回 None → Python 回退仍命中同一行；
  * 解析到的 exe 被删 → 降级而不是 500。

## 5. 精选 MCP 清单与真连验证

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

本次验证顺带修掉的两个真 bug（都已补测试）：

* **`.cmd` 无法 spawn**：Windows 的 `npx` 是 `npx.cmd`，`CreateProcess` 直接报
  `WinError 2`。`MCPClient.start()` 现在经 `spawn_argv()` 走 `cmd.exe /d /c`，
  `tests/test_packaging_mcp.py` 用真实 `.cmd` 拉起 MCP server 复现验证。
* **`windows-mcp` 缺子命令**：`uvx windows-mcp` 直接以 `Missing command.` 退出，
  必须 `uvx windows-mcp serve`。

与 UI 精选目录的关系：`backend/dev_swarm/integrations/mcp_catalog.py` 是 P4-01 的安装目录，
同 id 条目的 `command/args` 必须与 JSON 一致（`tests/test_packaging_mcp.py` 守住）；
`web-search` 目前只在打包清单里，UI 目录尚未暴露。

## 6. 产物清单（`runtime-manifest.json`）

字段：`backend_version`、`python`、`pyinstaller`、`platform`、`built_at`、`build_seconds`、
`file_count`、`total_bytes`、`sizes`（artifact / runtime / bundled_rg / baseline /
saved / venv）、`ripgrep`、`excludes`、`core_dependency_notes`、`smoke`（READY 秒数、
两个端点的状态码、退出码、裸环境变量白名单）、`artifact_check`、以及 `files[]`
（每个文件的相对路径、字节数、sha256）。

用途：P5-04 electron-builder 打包前后比对、用户侧崩溃报告核对版本、发布审计。

## 7. 升级 Python 版本怎么重建

1. 改 `backend/pyproject.toml` 的 `requires-python`（当前 `>=3.11,<3.14`）；
2. 删掉旧构建环境，避免残留 `.pyd`：
   ```bash
   rm -rf .tmp/build-venv .tmp/build .tmp/dist-runtime .tmp/dist-baseline
   uv venv .tmp/build-venv --python 3.12
   uv pip install --python .tmp/build-venv/Scripts/python.exe -e backend "pyinstaller>=6.10,<7"
   ```
3. 重跑 `scripts/build_runtime.py --baseline` 与 `scripts/build_runtime.py`，对比体积；
4. 检查 `runtime-manifest.json` 里的 `python` / `pythonXY.dll` 是否为新版本；
5. 更新 `docs/packaging.md` 第 1 节表格的数字（不要手改，用 manifest 的实际值）；
6. 跑 `backend` 全量 pytest（`cd backend && .venv/Scripts/python.exe -m pytest -q`）。

注意：PyInstaller 的引导程序与 Python 版本绑定，升级后必须**重新构建**，不能复用旧
`sidecar.exe`；`bin/rg.exe` 与解释器无关，可保留（但 `fetch_ripgrep.py` 会校验 sha）。

## 8. 失败怎么办

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| `当前解释器没有 PyInstaller` | 用了系统 Python | 按第 2 节建 `.tmp/build-venv` |
| `ModuleNotFoundError: No module named 'opentelemetry'` / 其它包 | 剔除过度 | 从 `EXCLUDES` 移除该包，重跑构建（冒烟会立刻复现） |
| `缺 bin/rg.exe` / `获取 ripgrep 失败` | 网络被墙或 sha 不匹配 | 手动下载 zip，`python scripts/fetch_ripgrep.py --from-zip <path>`（仍校验 sha） |
| `sha256 与 rg-manifest.json 不一致` | 产物被替换/损坏 | 删除 `.tmp/vendor/rg/` 后重跑 fetch |
| `sidecar 未输出 READY` | 缺数据文件/依赖、端口绑定失败、Python 版本不匹配 | 看脚本回显的 stderr（含 traceback）；常见是漏了 `--add-data` 的 `.md` |
| `GET /api/v1/roles → 404/500` | 路由未挂载或 DB 初始化失败 | 检查 `DEV_SWARM_HOME` 是否可写；产物是否包含 `roles/role_skills` |
| `仍有残留进程 [sidecar.exe]` | 退出路径异常（Job Object/守护线程） | 视为阻断缺陷，查 `server_main.py` 自监护，不接受「偶发」 |
| 体积超 125 MB | 误收集了大型可选依赖 | 看 `runtime-manifest.json.excludes` 与 `build/runtime/xref-sidecar.html` 定位引入者 |
| `verify_mcp_catalog.py` 某条失败 | 运行时缺失/上游包改名/网络 | 按打印的 `error_code` + `hint` 处理；上游工具集变动只告警不判失败 |

## 9. 发布形态：桌面目录 + zip，CLI wheel 单独发（2026-12-04 路线 2）

不再发 NSIS / portable 安装器，也不再把 sidecar 与 wheel 塞进桌面包：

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

* 桌面包由 `scripts/build_installer.py` 建：`uv build --wheel` 出 CLI wheel →
  `electron-vite build` → `electron-builder --win`（`win.target: dir`）→ 把
  `win-unpacked/` 压成 zip（有 7z 用 7z，没有就用 stdlib zipfile，内容一致）。
* zip 里保留一层 `win-unpacked/`；`koven desktop install` 的 `_locate_unpacked_root`
  能认出这层。asset 名里的 `win` / `x64` / `unpacked` 是打分加分词，
  `setup` / `portable` / `installer` 是减分词（见 `backend/dev_swarm/cli.py`）。
* wheel 文件名**保持 PEP 427 原名**。改成 `koven-<ver>-py3-none-any.whl` 后 pip/uv 会以
  「dist-info 目录名与文件名不一致」拒装（实测），CLI 的安装命令也就失效了。
* 桌面壳不带后端：本地引擎来自用户 `pipx` / `uv tool` 装的 `koven`
  （解析顺序见 `apps/desktop/electron/sidecar.ts`）。

不跑完整打包的自检（几十秒，CI 可跑）：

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

## 10. 已知限制 / 后续（P5-04）

* `config/mcp_catalog.json` 的 `web-search` 条目尚未进入 UI 精选目录（P4-01 范围）。
* `/health` 的真实路由是 `/api/v1/health`（Bearer 豁免）；验收里说的「/health 200」请按
  此路径核对。
* 打包后**没有**自动的「解压 → 启动」冒烟：`build_installer.py` 只断言
  `win-unpacked/Koven.exe` 存在、zip 回读含该 exe、`release-manifest.json` 记了 sha256；
  要验「解出来能跑」得手工解 zip，再以 `DEVSWARM_SMOKE=1` 启动 `Koven.exe`
  （本地引擎来自用户机已装的 `koven` CLI，见 `sidecar.ts` 的解析顺序）。

## 打包后的校验

| 脚本 / 步骤 | 证明什么 | 何时跑 |
|---|---|---|
| `scripts/check_cli_bundle.py` | 发布链路自检：wheel 可装、`electron-builder.yml` 只出 `dir`、wheel → electron-builder → zip 的顺序与 zip 命名、`_pick_desktop_asset` 选中桌面 zip | 打包前 / CI 门禁 |
| `scripts/build_installer.py` 内置断言 | `win-unpacked/Koven.exe` 存在、zip 回读含该 exe、`release-manifest.json` 的路径 / 字节 / sha256 | 每次打包 |
| `scripts/verify_clean_install.ps1` | 真·干净机器（新本地账户 / 另一台机器 / CI windows-latest） | 发版前人工 |

旧的 `scripts/verify_installer.py` / `scripts/verify_clean_room.py` 按 `*setup.exe` 找产物，
在 `414b752`（桌面产物改为 `win-unpacked` 目录 + zip）之后永远失败，且不在任何门禁里，
已删除。装/卸链路要复验时走 `koven desktop install` 手工验证；真机差异仍需
`verify_clean_install.ps1`。

### 冒烟约定

- 安装后的 exe **不要**传 `--smoke`（打包版 Electron 判 bad option），只用环境变量 `DEVSWARM_SMOKE=1`。
- 启动前必须剔除 `ELECTRON_RUN_AS_NODE`，否则 electron 会当 node 跑：秒退、`--version` 输出 Node 版本。
