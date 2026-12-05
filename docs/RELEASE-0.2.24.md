# Koven 0.2.24

修「升级把 CLI 装坏、`koven` 直接 `ModuleNotFoundError`」的根因。

## 问题链（真机两次复现，01:00 与 09:47）

1. 桌面开着，用户在终端 `koven update`
2. CLI 段把升级排到「本进程退出后」，worker 起来执行 `uv tool install --force`
3. 桌面拉起的**引擎用的是同一个 venv**，`uv` 删不掉 `Scripts` → `os error 5 拒绝访问`
4. uv 装到一半，`koven.exe` 变成 `ModuleNotFoundError: No module named 'koven'`，桌面连不上引擎

## 修法

- **调度时**：`koven update` 先查 `Koven.exe`，在跑就直接拒绝（0.2.23 已有）
- **worker 里再加一道**（本版）：真正动 venv 之前再查一次；桌面还在跑就**等最多 180 秒**，
  等不到就写结果「先退出桌面再重跑」并退出——**一个字节都不动 venv**，不会再装残

## 修复已坏的安装

```powershell
$w = "$env:TEMP\koven_agent-0.2.24-py3-none-any.whl"
irm https://github.com/zhic49280-oss/koven/releases/download/v0.2.24/koven_agent-0.2.24-py3-none-any.whl -OutFile $w
& "$env:LOCALAPPDATA\Koven\runtime\uv\uv.exe" tool install --force --from $w koven-agent
koven --version
```

## 验证

- `pytest tests/test_cli_update.py` → 37 passed（含「桌面在跑时 worker 一律不动 venv」）
- `pytest tests/test_api_errors.py` → 3 passed
