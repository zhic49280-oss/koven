# Koven 首启时间与安装体积基线（B-B6）

> 用途：给出**实测**数字，让「这次改完是不是变慢了 / 变大了」有对照物。
> 数字全部由 `scripts/measure_baseline.py` 现场跑出，原始 JSON 落 `.tmp/baseline.json`（gitignore）。
> 本文只记录已测到的项；**未测项单独列在 §6，不拿估算值糊上去**。

## 1. 结论速览

| 指标 | 实测值 | 口径 |
|---|---|---|
| CLI 冷启动 `--version` | **367 ms**（中位数） | `python -m dev_swarm.cli --version`，5 次独立进程 |
| CLI 冷启动 `koven status` | **329 ms**（中位数） | 等价模块入口（见 §3 fallback 说明），5 次独立进程 |
| 桌面壳 zip 体积 | **162,969,949 B（155.42 MiB）** | `.tmp/release/koven-desktop-0.1.0-win-x64-unpacked.zip` |
| 桌面壳解压后占用 | **376,676,515 B（359.23 MiB）/ 73 个文件** | 真解压 zip 后按文件字节累加 |
| CLI wheel 体积 | **791,146 B（0.75 MiB）** | HEAD 源码 `uv build --wheel` 产物，带 `koven` console script |

## 2. 测量环境

- 测量时间：**2026-12-04T09:32:05+0800**
- 机器：`Windows-10-10.0.26300-SP0`（Windows 11）/ AMD64 / **28 逻辑核** / 内存 **31.8 GiB**
- CPU：`Intel64 Family 6 Model 183 Stepping 1, GenuineIntel`
- 解释器：`E:\vscode\dev-swarm-desktop\backend\.venv\Scripts\python.exe`（**Python 3.11.15**）
- 仓库：worktree `subagent-sa-3-664613c1`，HEAD `5c3a031`（分支 `hermes-subagent/subagent-sa-3-664613c1`）

> 换机器 / 换 Python 版本 / 换盘（SSD vs HDD）都会让启动耗时有量级差不多的漂移；
> 体积数字则与机器无关，可直接横向比较。

## 3. 测量口径（别拿它当别的用）

1. **CLI 冷启动 = 新进程启动耗时**：每次 `subprocess.run` 起一个全新进程，各跑 5 次取中位数
   （同时记录 min/max 与全部样本）。**没有清 OS 文件缓存**，所以第一次样本可能偏冷；
   中位数用来压掉这种抖动，但**不是**「清空 Vista 缓存后的最坏冷启动」。
2. **不测引擎就绪时间**：`--version` 只到 argparse 的 version 分支，`status` 只读
   `<home>/gateway/state.json`；两者都**不启动 HTTP/WS 服务**。`koven serve` 到 READY 的耗时
   不在本基线范围内（原文见 `docs/packaging.md` 第 137 行的旧 sidecar 数据，已不适用）。
3. **`status` 用临时数据根**：`DEV_SWARM_HOME=.tmp/measure-home`（脚本自建），不写用户真实
   数据根；没有 `gateway/state.json` 时 `status` 正常 exit 0 并打印「引擎未运行」。
4. **`koven status` 的 fallback**：本环境（`backend/.venv`）**没有装 `koven` console script**
   （`Scripts/` 下无 `koven.exe`），脚本自动退回 `python -m dev_swarm.cli status` 并在输出里
   标注。两者入口同为 `dev_swarm.cli:main`（`backend/pyproject.toml` 的 `[project.scripts]`），
   差别只是一个 ~几 ms 的脚本壳；用户侧用 `pipx install` 装出来的就是真 `koven`。
5. **桌面体积 = 解压后占用**：脚本把 zip 真解压到 `.tmp/desktop-*` 再按文件字节累加，
   与用户 `koven desktop install` 解包后的占用一致（NTFS 实际占盘会因簇对齐略高，未计入）。
6. **体积不四舍五入当真值**：字节数原样记录，MiB 只是方便读。

## 4. 逐项明细（本次真实输出）

### 4.1 CLI 冷启动

```text
$ <venv python> -m dev_swarm.cli --version
  5 次（ms）：380 367 367 396 325 → 中位数 367 ms（min 325 / max 396）
  exit=0 输出：koven 0.1.0

$ <venv python> -m dev_swarm.cli status     # koven status 的等价入口
  5 次（ms）：329 377 486 296 288 → 中位数 329 ms（min 288 / max 486）
  exit=0 输出：Koven 引擎未运行（未找到状态文件：…\.tmp\measure-home\gateway\state.json）
```

- 同一台机器连跑三轮，`--version` 中位数在 **315 / 328 / 367 ms** 之间浮动，
  `status` 在 **329 / 353 / 360 ms** 之间浮动 → **±15~20% 属正常噪声**，比较时看趋势别看单次。
- 启动成本主要在 `dev_swarm.cli` 的 import 链（orchestrator / providers / harness），
  不是 argparse 本身；要优化得看 import 图，而不是改参数解析。

### 4.2 桌面壳体积

```text
zip：koven-desktop-0.1.0-win-x64-unpacked.zip
  zip 体积 162,969,949 B（155.42 MiB）
  解压后 376,676,515 B（359.23 MiB）/ 73 个文件（Koven.exe 在）
  产物版本：0.1.0（git 6c89209，built 2026-12-04T00:51:24+0800，dirty=True）
  sha256 46cc88d4928b8df117d05f55a57fc904091917ab7eafaf7fceb1641a12cce109
```

- 数字与同目录 `release-manifest.json` 的 `unpacked_bytes=376676515` / `unpacked_files=73` /
  zip `bytes=162969949` / sha256 完全一致（两条独立路径互相校验）。
- **产物来源**：这个 zip 是 2026-12-04T00:51 由 `scripts/build_installer.py` 在**主工作树**
  打出来的真实产物，对应提交 `6c89209`（脏工作树），比本基线所在 HEAD `5c3a031` **旧 10 个提交**
  （差的都是 UI 小改：B-A1 / B-A3 / B-A7，不含依赖变化，体积影响应在几百 KB 内）。
- **为什么没在 HEAD 重打桌面包**：worktree 铁律（`README.md` 「环境铁律」第 3 条）禁止在 worktree
  里 `npm install` / 复制 `node_modules`，而 `build_installer.py` 会跑 `npm ci` + electron-builder。
  要在 HEAD 上取桌面体积，得在**主工作树或发版机**跑一次 `python scripts/build_installer.py`，
  然后用本脚本重测；这是已知待补项（§7）。

### 4.3 CLI wheel 体积

```text
dev_swarm_backend-0.1.0-py3-none-any.whl：791,146 B（0.75 MiB）
  console_scripts：koven
  sha256 68c2cbbc98c2ae2b3a98009240588ad42aabf6b781f6738aee4e3d302381abc3
```

- 这个 wheel 是**当前 HEAD `5c3a031` 源码**用 `uv build --wheel --out-dir .tmp/release/wheel backend`
  现场构建的（不是旧产物）：`.tmp/release/wheel/` 里只有这一个文件。
- 已核对 `entry_points.txt` 里有 `koven = dev_swarm.cli:main`，即这是能 `pipx install` 出
  `koven` 命令的真发行包，不是半成品。
- 参照：旧提交 `6c89209` 打出的同版本 wheel 是 790,671 B（sha256 `deb6c500…`），
  HEAD 比它 **+475 B** —— 10 个提交的 Python 侧改动就是这个量级，说明 wheel 没有意外膨胀。

## 5. 回归判据（建议值，不是已生效门禁）

| 指标 | 建议告警线 | 理由 |
|---|---|---|
| CLI 冷启动中位数 | > **1.5×** 基线（≈550 ms） | 低于 ±20% 噪声区间就没意义；1.5× 才像真的退化 |
| 桌面解压后体积 | > **+5%**（≈377 MB → 396 MB） | Electron 版本升级一次就可能几十 MB，+5% 才值得查 |
| wheel 体积 | > **+15%**（≈0.75 → 0.87 MiB） | wheel 只有 0.75 MiB，几百 KB 的波动是文案/资源，不是问题 |

目前**没有** CI 门禁校验这些数字（脚本只测量、不判红）。要不要接进门禁，等有稳定发版机再说。

## 6. 未测项（明确缺口）

1. **桌面窗口首启时间**（双击 `Koven.exe` → 窗口可见）：需要 GUI 自动化，headless 环境下没测；
   `Koven.exe --version` 也不能代表窗口首启（且易被 `ELECTRON_RUN_AS_NODE` 干扰）。
2. **引擎就绪时间**（`koven serve` → `GET /api/v1/health` 返回 200）：本次不启动服务。
3. **安装后的实际占盘**：NTFS 簇对齐会让实际占用略高于文件字节和；未按簇统计。
4. **HEAD 的桌面壳体积**：见 §4.2，产物来自旧 10 个提交的构建。

## 7. 怎么复现

```bash
# 仓库根（worktree 也行：只读 .tmp/release 里的产物 + 现场 uv build wheel）
cd E:/vscode/dev-swarm-desktop

# 1) CLI wheel（HEAD 源码，无需联网、无需装依赖）
uv build --wheel --out-dir .tmp/release/wheel backend

# 2) 桌面 zip：必须先在主工作树/发版机跑一次打包（worktree 禁止 npm ci）
python scripts/build_installer.py        # 产出 .tmp/release/koven-desktop-*-unpacked.zip

# 3) 测量（跑 5 次取中位数；--json 落原始数据）
backend/.venv/Scripts/python.exe scripts/measure_baseline.py --runs 5 --json .tmp/baseline.json

# 只测 CLI（跳过 163 MB 解压）：
backend/.venv/Scripts/python.exe scripts/measure_baseline.py --no-desktop --no-wheel
```

脚本行为要点（`scripts/measure_baseline.py`）：

- 只用标准库，**不引入任何依赖**；Windows 下自动 `reconfigure(utf-8)`，中文输出不乱码。
- 解释器默认取 `backend/.venv/Scripts/python.exe`，没有就用当前解释器（可 `--python` 覆盖）。
- 产物目录默认 `.tmp/release`（可 `--release-dir` 指到别处，例如主工作树的产物目录）。
- 桌面包如果找不到 → 打印「未测到」并继续，不伪造数字；一项都没测到才 exit 1。
- 单元测试：`backend/tests/test_measure_baseline.py`（合成 zip/wheel，不解真产物、不联网）。
