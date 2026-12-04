# Koven CLI 与网关设计（对标 Hermes 的文件结构）

> 依据：实地看了本机 `%LOCALAPPDATA%\hermes\` 的结构（2026-12-03）。
> 目标：**CLI + 用户可见文件配置**成为跨平台核心；桌面只是 UI；Linux 只跑无头网关。

## 一、Hermes 实际长什么样（观察结果）

```
%LOCALAPPDATA%\hermes\
  bin\hermes.cmd            入口 shim（bash 也能调）；同目录有 uv.exe / hermes.exe
  config.yaml               引擎配置：model / agent / terminal / browser / memory /
                            delegation / skills / approvals / command_allowlist / security / updates
  .env                      密钥（明文，按权限保护；配 .env.lock）
  skills\  plugins\  cron\  可编辑资产
  sessions\  logs\  memories\  assets\  images\  cache\  运行时数据
  gateway\                  网关附属文件
  gateway_state.json        运行态快照：pid / argv / platforms / served_profiles / active_agents
  gateway-service\          Hermes_Gateway.cmd + .vbs（开机自启）
  *.db                      kanban.db / memory_store.db / projects.db / shared-state.db
  profiles\<name>\          多档案（各自 skills/plugins/cron/memories）
```

关键点：**进程是独立网关** `hermes gateway run --quiet --idle-exit`，桌面前端只是它的客户端；
状态落在 `gateway_state.json`，谁在跑、跑什么、健康与否都能从文件读出来。

## 二、Koven 对标后的目标结构

```
%LOCALAPPDATA%\Koven\            （Linux: ~/.koven 或 $XDG_DATA_HOME/koven）
  bin\koven.cmd                  Windows shim → sidecar/CLI
  config.yaml                    引擎：provider/runtime/roles/skills/approvals/logging
  .env                           密钥（与 config.yaml 分离，便于只读挂载）
  config\                        预设与目录 JSON（provider_presets / secrets_catalog / mcp_catalog）
  skills\                        技能（用户可改；内置只读副本在包里）
  roles\                         角色档案覆盖（默认继承内置）
  projects\  sessions\  logs\  cache\  attachments\  wt\
  gateway\
    state.json                   pid / port / host / served_projects / active_runs / version
    koven-gateway.cmd            Windows 自启脚本（Linux: systemd unit）
  db\swarm.db                    会话/卡/证据
```

约定：
- **配置只有两处可写**：`config.yaml` + `.env`；其余 JSON 只读目录（播种来，改坏了能回退）；
- 所有运行时状态可用 `koven status --json` 读出，格式与 `gateway/state.json` 一致；
- 桌面端也读同一份 `gateway/state.json` 判断「本地引擎是否在跑」。

## 三、CLI 命令面（对标 hermes）

| 命令 | 作用 | 对应现状 |
|---|---|---|
| `koven serve [--host --port --token-file]` | 起本地/远程引擎（HTTP+WS） | 已支持显式 host/port/token-file；非回环地址无 token 直接拒启 |
| `koven status [--json]` | 引擎状态、活跃 run、端口、版本 | 无 |
| `koven doctor` | 自检：配置、密钥、rg、git、目录权限 | 无 |
| `koven config get/set` | 读写 `config.yaml`（密钥永不打印） | 无 |
| `koven run --project ... --goal ...` | 已有 batch run，补 `--goal` 单任务模式 | 部分有 |
| `koven skills list / edit` | 列技能与路径 | 无 |
| `koven sessions list / resume` | 会话列表与继续 | 无 |
| `koven gateway start/stop/status` | 后台常驻 + 自启 | 无 |

入口：`pyproject.toml` 加 `[project.scripts] koven = "dev_swarm.cli:main"`，
这样 `pipx install koven` 在 Windows/Linux 得到**同一条命令**（纯 Python，无 Electron）。

## 四、远程网关（用户本机桌面 → Linux CLI）

```
Linux VPS                         你的 Windows 桌面
┌────────────────────┐            ┌──────────────────┐
│ koven serve        │  HTTPS/WS  │ Koven 桌面       │
│ --host 0.0.0.0     │◀───────────│ 引擎: 远程        │
│ --port 8765        │  Bearer    │ URL + Token      │
│ --token-file ~/... │            │ (跳过 spawn)      │
└────────────────────┘            └──────────────────┘
```

硬性约束（不做妥协）：
1. **没有 token 不允许对外监听**（`--host` 非回环且无 token → 拒绝启动）；
2. 推荐 `Tailscale` 或 `ssh -L 8765:127.0.0.1:8765`，不建议裸公网 HTTP；
3. 模型密钥只存在**服务端**（Linux），桌面只发指令，永不下发明文；
4. `gateway/state.json` 里记录 `served_projects`，桌面据此显示「远程引擎在跑哪些项目」。

### 四·现状（2026-12-04）

- CLI：`koven serve --host --port --token-file` 已可用；回环地址不带 token 时现场生成
  一次性 token 写进 `gateway/state.json`，非回环地址不带 token 直接 exit 2
  （`backend/tests/test_cli_commands.py`、`test_gateway_mode.py` 覆盖）；
- 鉴权：`/api/v1/health` 匿名；`/api/v1/system/ping` 走正常 Bearer，401/200 可区分；
- 桌面：设置 → 通用 → 引擎 支持「本地 / 远程」；远程模式不 spawn sidecar，把
  `<userData>/engine.json` 里的 baseUrl+token 交给渲染层；启动前做两段式探测
  （先匿名 health，再带 Bearer 探 `/system/ping`），401 归类为令牌错误
  （`apps/desktop/src/test/engineHost.test.ts`）；
- 安装 / 隧道 / 自启的完整步骤见 [`INSTALL.md` §1.6](INSTALL.md#16-windows-服务器--vps无头网关桌面连远程)。

仍未闭环：没有在真实 VPS 上跑过 7×24 常驻与断线重连，需要在部署机上跑一轮真活。

## 五、实施顺序

1. **P0 收口**（进行中）：UI 交互修复，不打包；
2. **CLI 骨架**（已完成）：`[project.scripts]` + `serve/status/doctor/config` 四个命令；
3. **文件配置层**（已完成）：`config.yaml` + `.env` 读写，`config/` 已播种完成；
4. **网关模式**（已完成）：显式 host/port/token、`gateway/state.json`；
5. **桌面远程模式**（已完成）：设置里切「本地/远程」，远程跳过 spawn；
6. **VPS 验证**（待做）：`pipx install` + `koven serve` + 桌面远程连过去跑一轮真活。

## 六、安装形态（用户 2026-12-03 明确）

**CLI 是主产物，桌面是壳。**

```
# 主安装（Windows / Linux 同一条）
pipx install "git+https://github.com/zhic49280-oss/koven@main#subdirectory=backend"
# 或 uv tool install ...
koven serve          # 起引擎（网关）
koven status         # 看状态
```

桌面端安装包（Windows 的 `win-unpacked` zip，由 `koven desktop install` 分发）只负责两件事：
1. 查 `koven` 是否已存在（PATH / `%LOCALAPPDATA%\Koven\bin`）；
2. **不存在就把 CLI 装上**（pipx，或随包的 wheel 建用户级 venv；离线可装），然后只做 UI，连 localhost 的引擎。

Linux 永远不需要桌面端：`pipx install` → `koven serve` → 你本机桌面填远程地址即可。

仓库当前已具备：

- `backend/pyproject.toml` 的 `[project.scripts] koven = "dev_swarm.cli:main"`；
- `koven serve|status|config|doctor|skills|tools|setup|desktop|update` 子命令；
- 构建时同时产出 CLI wheel（`.tmp/release/wheel/`），供离线安装；
- `koven serve --host/--port/--token-file`，非回环地址无 token 拒绝启动；
- 桌面端「本地 / 远程」引擎切换（远程模式不 spawn，直接连远程地址）。
