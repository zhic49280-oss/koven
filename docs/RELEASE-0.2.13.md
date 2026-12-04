# Koven 0.2.13

修 `koven update` 静默失败；补上双击安装器 `koven-setup.exe`。

## 安装

| 方式 | 命令 | 装什么 |
|---|---|---|
| 双击安装器 | `koven-setup.exe` | CLI + 桌面 UI（默认，本机构建） |
| 命令行（默认） | `irm .../releases/latest/download/install.ps1 \| iex` | 只装 CLI |
| 命令行 + 桌面 | 同上加 `-Desktop` | CLI + 桌面 UI |

依赖（uv / Python 3.12 / Node / 浏览器运行时）全部装进 `%LOCALAPPDATA%\Koven\runtime\*`，
不写全局目录；默认写一条 HKCU 用户 PATH。

## 更新

`koven update` 一句：

| 已安装 | 行为 |
|---|---|
| 只有 CLI | 只更新 CLI |
| CLI + 桌面 | 两边一起更新（桌面按其安装方式） |

### 本次修的问题（0.2.12 及更早）

CLI 在受管 uv 环境里不能就地覆盖，升级被排给一个后台 helper。旧 helper 有三个毛病：

1. 在**可见的 cmd 窗口**里等父进程 → 用户看到黑窗，以为卡死；
2. **日志只在安装阶段写** → 窗口一关，什么都不剩，无从诊断；
3. 失败了**没有任何提示**，下次 update 又排一个。

现在：

- helper 第一行就写日志（`logs/cli-upgrade.log`），等待、安装、退出码全程记录；
- 写 `cache/cli-upgrade/upgrade-result.json`（成功/失败 + 原因 + 日志路径），
  任何 `koven` 命令启动时读一次并提示后删除；
- 排队前写 `upgrade.lock`，helper 结束清理，避免重复排队；
- 子进程加 `CREATE_NO_WINDOW`，不再弹窗。

## 已知限制

- 产物未签名，首次运行会触发 SmartScreen。
- 桌面本机构建需要网络，首次约数分钟。
