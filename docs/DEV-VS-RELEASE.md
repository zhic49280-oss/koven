# 开发项目 vs 发布安装：两套目录不要混

> 状态：当前有效。**改代码只改仓库；安装目录只由安装命令写入。**
> 冲突时以本表 + 代码为准；与 `INSTALL-LAYOUT.md` 互补：那份讲安装后文件落在哪，这份讲「别把开发期东西当成产品默认值」。

## 1. 一张表分清两套

| 东西 | 开发（仓库 `E:\vscode\dev-swarm-desktop`） | 发布（`%LOCALAPPDATA%\Koven`，或 `DEV_SWARM_HOME`） |
|---|---|---|
| 后端代码 | `backend/dev_swarm/` | `<home>\runtime\uv-tools\dev-swarm-backend`（wheel 解开） |
| 桌面壳 | `apps/desktop/`（源码 + `out/`） | `<home>\desktop\app\Koven.exe`（Electron 打包产物） |
| 开发约定 | 仓库根 `AGENTS.md`（给编码助手看，**不打包**） | — |
| 产品默认身份 | 模板在 `backend/dev_swarm/storage/layout.py: AGENTS_TEMPLATE` | 首次启动播种到 `<home>\AGENTS.md`，用户可改；升级时只替换「没改过」的旧模板 |
| 产品默认配置 | 模板 `CONFIG_YAML_TEMPLATE`（无 `#` 注释） | `<home>\config.yaml` |
| 内置目录（预设/密钥目录） | `backend/dev_swarm/config/*.json`（与仓库根 `config/` 镜像一致，打包测试会卡） | `<home>\config\*.json`（从包内复制） |
| 密钥 | 仓库 `.env`（开发用，不入库） | `<home>\.env` + `<home>\config\secrets.dpapi` |
| 数据 | **必须** `DEV_SWARM_HOME=<repo>\.tmp\dev-home` | `<home>\{db,sessions,skills,memories,workspaces}` |
| 构建产物 | `.tmp\release\`（zip + wheel） | `koven desktop install --from <zip>` / `uv tool install --force` 装出来的副本 |
| 日志 | 各自 stdout / `.tmp` | `<home>\logs\` |

## 2. 为什么必须分开

- 两套共用**同一份默认家目录**：不设 `DEV_SWARM_HOME` 时，开发态启动会打开安装版的 `swarm.db` 与 `config.yaml`（`storage/paths.py: default_home()` 实测返回 `%LOCALAPPDATA%\Koven`）。
- 仓库根 `AGENTS.md` 是开发约定（提交纪律、门禁命令），**不是**给终端用户的默认身份。把它改错或复制进 `layout.py` 会让每个新用户看到开发期内容。
- wheel 只打包 `dev_swarm` 包（`backend/pyproject.toml: packages = ["dev_swarm"]`），仓库根的 `AGENTS.md`、`config/`（根镜像除外）不会进包——但改错 `layout.py` 模板会。

## 3. 硬规则

1. 开发态启动一律显式 `DEV_SWARM_HOME=<repo>\.tmp\dev-home`；pytest 用 `tmp_path`，不能碰真实家目录。
2. 产品默认文件只改 `backend/dev_swarm/storage/layout.py` 的模板与 `backend/dev_swarm/config/*.json`；仓库根 `AGENTS.md` 只写开发约定，两者不互相复制。
3. 安装目录只由 `koven desktop install` / `uv tool install` 写入；不手工改 `<home>\desktop\app` 或 `runtime\uv-tools`。
4. `backend/dev_swarm/config/*.json` 与仓库根 `config/*.json` 必须逐字节一致（打包测试已强制）。
5. 升级用户家目录文件只在「与旧模板逐字节相同」时替换（`refresh_legacy_defaults`），用户改过一个字都不动。

## 4. 怎么验证没混

```bash
# 1) 开发态指向哪里
cd backend && env -u DEV_SWARM_HOME .venv/Scripts/python.exe -c \
  "from dev_swarm.storage.paths import default_home; print(default_home())"
# 期望：C:\Users\<你>\AppData\Local\Koven —— 所以开发必须显式设 DEV_SWARM_HOME

# 2) wheel 里没有仓库 AGENTS.md
python -c "import zipfile;z=zipfile.ZipFile('.tmp/release/wheel/dev_swarm_backend-*.whl');print([n for n in z.namelist() if n.endswith('AGENTS.md')])"

# 3) 安装版没被开发动过（对比 mtime/size）
ls -l "$LOCALAPPDATA/Koven/db/swarm.db"
```
