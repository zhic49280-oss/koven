# CLI 与桌面拆分方案（Distribution Split）

> **历史存档（2026-12-04 计划，已完成使命）**：拆分已落地（CLI wheel + 桌面 dir/zip，见 [`docs/packaging.md`](../../packaging.md)）；现行事实来源见 [`docs/README.md`](../../README.md)。保留作施工追溯，不再维护。

> 目标：**CLI 是产品，桌面是壳。** CLI 单独从 GitHub 安装、单独升级；桌面只在 UI 变化时才重新打包。
> 现状与本方案差得比较多，本文给出改造点、启动顺序、兼容与迁移。
> 批准前不动代码。

---

## 1. 现状（实测）

| 项 | 现在 | 问题 |
|---|---|---|
| 桌面启动引擎 | 只 spawn `<resources>/sidecar/sidecar.exe`（`electron/sidecar.ts:224-297`） | 桌面包死了后端版本；改一行后端也要重打 132MB 安装包 |
| CLI | 随包 wheel，NSIS 在「没有 koven」时用它建 venv（`installer.nsh`） | CLI 是附赠品，不是主产物；`pipx` 装的 CLI 与桌面自带的 sidecar 是两个后端 |
| 打包 | 每次都要 PyInstaller sidecar + wheel + electron-builder | 慢（~6 分钟）、体积大、与「桌面是壳」矛盾 |
| 版本 | 无握手、无版本校验 | 桌面与 CLI 版本漂移时行为不可预期 |

---

## 2. 目标形态

```
用户机器
├─ CLI（独立安装，可单独升级）
│    pipx install "git+ssh://git@github.com/zhic49280-oss/koven.git@main#subdirectory=backend"
│    提供：koven serve / chat / doctor / config / skills / plugins / mcp
│    自带：backend 代码、内置 config JSON、role_skills、browser_server
│    运行时数据：%LOCALAPPDATA%\Koven\
│    浏览器：%LOCALAPPDATA%\Koven\runtime\browser（koven setup-browser 安装）
│
└─ 桌面（Electron 壳，仅 UI）
     不打包后端、不打包 wheel
     启动时按顺序找引擎：远程 → PATH 上的 koven → %LOCALAPPDATA%\Koven\cli → bundled(过渡) → 自动安装
```

**结论：桌面安装包从 132MB → 约 90MB（只剩 Electron），后端迭代不再需要重打桌面。**

---

## 3. 启动与引擎解析（要改的代码）

### 3.1 解析顺序（`electron/engine_host.ts`）

```ts
type EngineSource = 'remote' | 'cli-path' | 'cli-local' | 'bundled' | 'missing'

export function resolveLocalEngine(opts: {resourcesPath: string; localAppData: string}): {
  command: string[] | null
  source: EngineSource
} {
  // 1) 显式覆盖（运维/测试）
  const override = process.env.KOVEN_CLI?.trim()
  if (override) return { command: [override, 'serve', '--stdio-handshake'], source: 'cli-path' }

  // 2) PATH 上的 koven（pipx/pip 装出来的）
  const onPath = whichSync('koven')                     // Windows: koven.exe / koven.cmd
  if (onPath) return { command: [onPath, 'serve', '--stdio-handshake'], source: 'cli-path' }

  // 3) 桌面自己装的私有 venv
  const local = join(opts.localAppData, 'Koven', 'cli', 'Scripts', 'koven.exe')
  if (existsSync(local)) return { command: [local, 'serve', '--stdio-handshake'], source: 'cli-local' }

  // 4) 过渡期：老安装包里还带 sidecar
  const bundled = join(opts.resourcesPath, 'sidecar', process.platform === 'win32' ? 'sidecar.exe' : 'sidecar')
  if (existsSync(bundled)) return { command: [bundled], source: 'bundled' }

  return { command: null, source: 'missing' }
}
```

### 3.2 `koven serve --stdio-handshake`（新增隐藏参数）

现在只有「无参数时走 stdin 握手」（`server_main`）。CLI 直接调用会带子命令，所以加一个显式开关：

```
koven serve --stdio-handshake
  → 父进程读 stdin 一行 JSON：{"want":"ready"}
  → 子进程 stdout 打一行：READY {"port":52341,"token":"…","version":"0.2.0","api":1,"capabilities":["browser","web_extract"]}
```

保留无参数时的旧行为（兼容老 sidecar），文档里标 deprecated。

### 3.3 版本握手（防止壳与引擎漂移）

`READY` 里带 `version` 与 `api`（整数契约版本）。桌面：

- `api < MIN_API` → 弹窗「引擎过旧，请升级 CLI」+ 一键 `pipx upgrade`；
- `api > MAX_API` → 提示「桌面过旧」，但不阻塞（向后兼容优先）。

`GET /api/v1/health` 同时返回 `{version, api, capabilities}`，远程模式用同一个握手。

---

## 4. 自动安装 CLI（桌面首次启动、找不到引擎时）

顺序（每步失败才下一步，全部失败写 `CLI-INSTALL.txt` 并给可复制的命令）：

1. `pipx install "git+ssh://git@github.com/zhic49280-oss/koven.git@main#subdirectory=backend"`
   （pipx 在 PATH 上时；SSH 不通则尝试 `https://`，私库需要用户已配置凭据）；
2. 桌面自带的 **wheel**（不是 sidecar）：`py -3.11 -m venv %LOCALAPPDATA%\Koven\cli` +
   `pip install <resources>/cli/*.whl`（离线可用，约 400KB）；
3. 写 `%LOCALAPPDATA%\Koven\CLI-INSTALL.txt`：完整命令 + 失败原因。

UI：首次启动显示进度条（正在安装 CLI…），成功即继续；失败给「复制命令」按钮。
**不再静默失败**。

---

## 5. 打包链改动（只在桌面 UI 变化时执行）

| 文件 | 改动 |
|---|---|
| `apps/desktop/electron-builder.yml` | 删除 `extraResources: sidecar/`；保留 `cli/*.whl`（自愈用）；`bin/koven.cmd` 改为调用 `koven` 而不是 sidecar.exe |
| `scripts/build_installer.py` | 默认 `--without-sidecar`；`--with-sidecar` 仅用于「离线全量包」；不再强制构建 PyInstaller |
| `apps/desktop/build/installer.nsh` | CLI 安装逻辑挪到桌面运行时（TS），NSIS 只保留 wheel 复制与 PATH（可选） |
| `apps/desktop/build/koven.cmd.in` | 转发到 `koven`（PATH 或 `%LOCALAPPDATA%\Koven\cli`），找不到才提示安装 |
| `scripts/check_cli_bundle.py` | 断言 wheel 在包里、koven.cmd 指向 CLI；不再断言 sidecar |

**发版规则（写进 README）**：

| 改了什么 | 要做什么 |
|---|---|
| `backend/**`、`config/**`、`role_skills` | 只发 CLI（打 tag，GitHub Release 挂 wheel / 或直接 `pipx upgrade`），**不碰桌面** |
| `apps/desktop/**` | 打一次桌面安装包 |
| 两者都改 | 先发 CLI，再发桌面 |

---

## 6. 浏览器运行时归属（2026-12-04 更正：用 Chromium）

**结论：用 Playwright 自带 Chromium，不用系统 Edge。**

必须说清的一个事实，避免再被误解：

| 层 | 谁负责 |
|---|---|
| `playwright` Python 包 + driver | `pip install playwright` 自动装（写进 `pyproject.toml` 的 `browser` extra，pipx 装 CLI 时一起拉） |
| **Chromium 二进制（~130MB）** | **pip 不会装**。必须 `playwright install chromium`，落到 `%LOCALAPPDATA%\ms-playwright`（可改 `PLAYWRIGHT_BROWSERS_PATH`） |

因此做法是：

1. `playwright` 作为普通依赖（`[project.optional-dependencies].browser`，也进主依赖的可选组合），随 `pipx install` 自动拉；
2. **Chromium 在安装阶段装**（用户要求：不要拖到首次使用）：
   - 桌面自动安装 CLI 时：`pipx install` 成功后**立刻**执行 `playwright install chromium`，装完才启动工作台；失败则拦住并提示，不静默继续；
   - CLI 用户：文档给一条组合命令 `pipx install … && koven setup`，`koven setup` = 装依赖 + `playwright install chromium` + 建家目录；
3. 首次使用只做**兜底**：若检测到 Chromium 缺失（用户跳过了 setup），才补装并提示；
4. 安装失败时 `browser_server` 返回 `BROWSER_UNAVAILABLE` + 可复制命令，`GET /capabilities` 标 degraded；
5. 桌面安装包**不含**浏览器；也不打包 playwright 的浏览器缓存。

**为什么不能靠 `pip install` 自动完成**：pip 没有 post-install 钩子，Playwright 官方也不在 wheel 里带浏览器（`playwright install` 才下载）。所以「装依赖时一起装」必须由我们自己的安装入口（桌面自动安装 / `koven setup`）执行，而不是靠 pip。

**不再使用 `channel="msedge"` 作为默认**（用户明确要求 Chromium；Edge 仅在 Chromium 安装失败时作为最后兜底，并在返回值里标出实际引擎）。


---

## 7. 兼容与迁移

| 场景 | 处理 |
|---|---|
| 老用户（已装 132MB 桌面，带 sidecar） | 新版桌面启动时 `source=bundled`，提示「检测到内置引擎，建议升级为独立 CLI」；一键安装成功后标记 `preferCli=true`，下次优先 CLI |
| CLI 与桌面同时存在 | 以 **CLI 为唯一事实源**（数据目录、config、.env 都是 CLI 写的），桌面只读配置 + 发请求 |
| 远程引擎 | 跳过本地解析，直接 URL+Token；版本握手同 §3.3 |
| 卸载桌面 | 不删 `%LOCALAPPDATA%\Koven\cli`（CLI 是独立产品）；提示「CLI 仍保留，可用 koven 继续用」 |
| 卸载 CLI | 桌面下次启动发现 `missing` → 自动安装流程 |

---

## 8. 验收（拆分是否真的成立）

1. 机器上只有 CLI（无桌面）：`koven chat` 能对话、能跑工具。
2. 机器上只有桌面（无 CLI）：首次启动自动安装 CLI → 能开工作台 → `koven --version` 有输出。
3. 升级后端：只 `pipx upgrade koven`，桌面不重装，重启后行为变化。
4. 只改桌面 UI：只打桌面包，CLI 版本不动。
5. 卸载桌面后 `koven` 仍可用。
6. 版本漂移：手工把 CLI 降级到 `api=0`，桌面提示「引擎过旧」而不是崩。

---

## 9. 对既有计划的影响

| 计划项 | 调整 |
|---|---|
| P1 T1.11 CLI | 升格为**主交付**：`koven serve --stdio-handshake`、`koven chat`、`koven tools test`、`koven setup-browser` |
| P4 T4.1 Playwright 随包 | 改为 `koven setup-browser`（装在 CLI 数据目录），桌面不打包浏览器 |
| 打包 | 本轮**不打包**；桌面 UI 改完才打一次 |
| 测试 | 子代理各自跑本文件相关用例；全量 `pytest + vitest + typecheck` 在最后统一跑一次 |
