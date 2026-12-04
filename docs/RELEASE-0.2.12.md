# Koven 0.2.12

安装与更新体验重做（0.2.11 之后的安装链路修正）。

## 安装

| 方式 | 命令 | 装什么 |
|---|---|---|
| 命令行（默认） | `irm https://github.com/zhic49280-oss/koven/releases/latest/download/install.ps1 \| iex` | 只装 CLI |
| 命令行 + 桌面 | 同上加 `-Desktop` | CLI + 桌面 UI（本机构建） |
| 双击引导器 | `koven-setup.exe` | CLI + 桌面 UI |

- 用户机器不需要预装 Python / Node / uv：uv、Python 3.12、Node、浏览器运行时全部装进
  `%LOCALAPPDATA%\Koven\runtime\*`，不写全局目录；默认写一条 HKCU 用户 PATH 让 `koven` 可直接调用。
- 桌面默认**本机构建**：下载对应 tag 的源码包，用托管 Node 跑 `npm ci` + `electron-vite` +
  `electron-builder`，再安装到 `desktop\app`；产物来源记为 `build:<version>`。
- `-Prebuilt` 可改用已发布的桌面 zip（更快，不需要构建）。

## 更新

| 已安装内容 | `koven update` |
|---|---|
| 只有 CLI | 只更新 CLI，exit 0 |
| CLI + 桌面 | 两边一起更新（桌面按其安装方式：构建的继续构建，预构建的继续用 zip） |
| 未安装 | 提示先安装，不改动任何文件 |

`koven update --check` 只打印版本对比，不做改动。

## 已知限制

- 桌面本机构建需要网络（源码包 + npm 依赖 + Electron 二进制），首次约数分钟。
- 产物未签名，首次运行会触发 SmartScreen。
