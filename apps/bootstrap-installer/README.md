# apps/bootstrap-installer — `koven-setup.exe`

双击安装的 Python 引导器（PyInstaller **onefile**，产物就是单个 `koven-setup.exe`）。给不想开终端的用户：
uv → Python 3.12 → CLI wheel → `koven setup` → 桌面壳（本地构建 / `--prebuilt`）→ 快捷方式。

| 文件 | 作用 |
|---|---|
| `setup_main.py` | 入口：argparse、日志、终端 / 窗口两种跑法 |
| `setup_core.py` | 六阶段编排、`SetupContext`（runner / capturer / 下载器全可注入）、失败报告 |
| `setup_ui.py` | tkinter 进度窗口（只做显示，工作线程 + 队列） |
| `koven_release.py` | GitHub Release 解析与下载（token / 匿名；gh 兜底在 core） |

```bash
python setup_main.py --dry-run                       # 只打印计划
python scripts/build_setup_exe.py                    # 从仓库根打包
```

单测：`backend/tests/test_bootstrap_installer.py`（不联网、不起真实子进程）。
用户文档：`docs/desktop-installer.md`。
