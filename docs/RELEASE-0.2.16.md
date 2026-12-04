# Koven 0.2.16

安装/更新的终端输出改成「人话」，不再把子进程日志全倒出来。

## 变了什么

- 安装与更新输出对齐 `hermes update`：`→` 阶段、`✓` 结果；子进程输出默认收起，失败才回放
- 不再回显 `gh` 命令、uv 下载 Python 的地址、「已安装：无」这类空提示
- `update` / `install` 开头补上下文：安装方式（uv tool / pipx / 源码）、家目录、版本变化

## 安装

```powershell
irm https://github.com/zhic49280-oss/koven/releases/latest/download/install.ps1 -OutFile "$env:TEMP\koven-install.ps1"
& "$env:TEMP\koven-install.ps1"
```

装桌面：`& "$env:TEMP\koven-install.ps1" -Desktop`
