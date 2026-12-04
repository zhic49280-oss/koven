# 模型接入、密钥与工具服务（P6 范围）

> 现状盘点 → 目标形态 → 合规边界。本文是 `B-D1` / `B-D5` / `B-D6` 的施工依据（编号见 `docs/BACKLOG.md`）。

## 1. 现状（已实测，非推测）

| 能力 | 现状 | 位置 |
|---|---|---|
| Provider 类型 | **只有 3 种**：`openai` / `anthropic` / `gemini` | `providers/store.py:20 PROVIDER_TYPES` |
| 凭据存储 | 有，DPAPI 加密 + 掩码 | `providers/vault.py`（`DpapiVault` / `MemoryVault`） |
| 凭据引用 | `CredentialRef` 校验、`list_refs()` | `providers/vault.py:230` |
| 模型网关 | 有，统一流式/工具调用归一化 | `providers/gateway.py`、`adapters/*` |
| 搜索源（后端） | **有 4 家**：firecrawl / tavily / brave / exa | `integrations/web_search.py` |
| 搜索源（界面） | **无**——用户看不到也选不了 | — |
| OAuth 登录 | **完全没有** | — |
| 订阅模型复用（Codex/Qwen 登录态） | **完全没有** | — |
| 工具密钥目录（Firecrawl/GitHub/EXA/FAL/ElevenLabs/BRV…） | **无目录**，只有零散搜索 key | — |
| GitHub 登录 / token | **无**（仅 MCP 目录里出现 github 字样） | `integrations/mcp_catalog.py` |

结论：**"填 API Key 调 3 家协议"有了，"登录后使用订阅"、"20 多个工具密钥"、"搜索服务可选" 都没做。**

## 2. 目标形态（对标 Hermes 的「模型 / 提供方 / 工具与密钥」）

### 2.1 凭据种类（`credential_kind`）

| kind | 含义 | 实现方式 | 合规 |
|---|---|---|---|
| `api_key` | 厂商发的 Key（DeepSeek、小米、Moonshot、OpenRouter…） | 直接存 DPAPI，调用官方 API | 明确允许 |
| `oauth_device` | 应用内发起设备码登录（若厂商公开 client_id/端点） | 必须按官方文档实现，端点写死常量并附文档链接 | 待逐家核实 |
| `oauth_cli_import` | 复用本机已登录 CLI 的凭据文件（Codex `~/.codex/auth.json`、Qwen `~/.qwen/oauth_creds.json`） | **只读扫描 + 复制进本应用 vault**，绝不改源文件 | **灰区，默认关闭并显式警告** |

> `oauth_cli_import` 的红线：不修改 CLI 的凭据文件、不上传、不缓存明文到日志；界面必须写清「这是复用你的 CLI 登录态，可能违反对应服务条款，风险自负」。默认关闭。

### 2.2 模型 Provider 类型扩展

`openai` / `anthropic` / `gemini` 之外增加 **`openai_compatible`**（自定义 `base_url`，覆盖 DeepSeek / 小米 / Moonshot / vLLM / Ollama 等所有 OpenAI 兼容端点）。这也是绝大多数国内 API 的接入方式。

### 2.3 密钥目录（`secrets/catalog.json`）

按 Hermes 的分类整理，每项：`id / 名称 / 分类 / 获取地址 / 是否可选 / 测试方式`。

- **模型**：deepseek、xiaomi、moonshot、openrouter、nous、qwen、openai、anthropic、gemini
- **搜索/抓取**：firecrawl、tavily、brave、exa
- **代码托管**：github（token 或 `gh` 登录态导入）
- **多模态/音频**：fal、elevenlabs、brv
- **其他**：hindsight、connector gateway url

每项都要能「测试连接」——**测不通就显示真实错误码，不许乐观置为已配置**；没有测试办法的项明确标 `unsupported`，不做假绿点。

### 2.4 搜索服务

统一注册表（firecrawl / tavily / brave / exa）+ 优先级 + 回退链。界面可切换主用源、看到每家「已配置 / 未配置」，失败自动降级并在结果里标注用了哪家。

## 3. 合规与真实性要求（写死，不许绕）

1. **不编造 OAuth 端点与 client_id**：只有拿到官方文档链接的才写进代码，常量旁边必须带链接；拿不到就只做 `oauth_cli_import` 并标注「原生登录未支持」。
2. **订阅模型的 ToS 风险显式告知**，不静默开启。
3. **密钥永不进日志/截图**：界面只显示 `fc-5…9d6c` 形式掩码；导出诊断包时剔除。
4. **测试连接必须真发请求**，禁止 mock 成功。

## 4. 交付拆分（编号统一走 `docs/BACKLOG.md` 的 `B-D*`，不新开 Phase）

| 编号 | 内容 | 依赖 |
|---|---|---|
| `B-D1` | 后端：`openai_compatible` 类型 + 密钥目录 + DPAPI 写入 + 逐项连通测试 + CLI 登录态只读导入 + 搜索源注册表 + GitHub token | 无（纯后端） |
| `B-D5` | 前端：设置 → 模型 / 提供方 / 工具与密钥 / 搜索 四个页面（对齐 Hermes 信息密度） | `B-D1`、`P4-06` |
| `B-D6` | 原生 OAuth 登录（逐家核实后再做，未核实不写） | 官方文档 |

## 5. Hermes 的账号模型（本机 0.21.4 源码实测，作为对标依据）

`hermes_cli/auth_*.py` 共 19 个模块，实际是**三种机制并存**，不是一种：

| 机制 | 实现方式 | Hermes 里的厂商 | 我们的取舍 |
|---|---|---|---|
| **浏览器授权（authorization code + PKCE + 回环回调）** | 应用起本地 http 服务监听 `127.0.0.1:随机端口`，打开系统浏览器，用户点「允许」后浏览器跳回本地端口带 `code`，应用换 token | Nous Portal、Codex/ChatGPT 订阅（`--browser`）、MiniMax、xAI Grok、OpenRouter、Anthropic | 这是 `B-D6` 要做的「原生 OAuth」 |
| **设备码（device code）** | 应用向授权服务器要一个短码，让用户去网页输入，应用轮询换 token | Codex 默认流程、部分企业级 provider | `B-D6` 一并实现，适配无回环场景 |
| **复用外部 CLI 登录态** | 读别的 CLI 已经写好的凭据文件，必要时用它自己的 client_id 刷新 | Qwen Code（`~/.qwen/oauth_creds.json`）、Claude Code、Gemini CLI、gh | `B-D3`（用户明确要多支持） |

关键实测数据（来自 `auth_constants.py`）：

```
DEFAULT_NOUS_CLIENT_ID   = "hermes-cli"                              ← Hermes 自己注册的，我们不能用
CODEX_OAUTH_CLIENT_ID    = "app_EMoamEEZ73f0CkXaXp7hrann"            ← Codex CLI 公开值
QWEN_OAUTH_CLIENT_ID     = "f0304373b74a44d2b584a3fb70ca9e56"        ← Qwen Code 公开值
MINIMAX_OAUTH_CLIENT_ID  = "78257093-7e40-4613-99e0-527b14b39113"
XAI_OAUTH_CLIENT_ID      = "b1a00492-073a-47ea-816f-4c329264a828"
```

结论：**`B-D6` 能做的只有「公开 CLI 已注册的 client_id」那几家**；Nous Portal 的 `hermes-cli` 属于 Hermes 的注册，我们不能冒用——要么用户自己在 portal 注册一个 client，要么走 `B-D3` 复用 `~/.hermes/auth.json`。

> 顺带说明：`B-D6`（原生 OAuth）与 `B-D3`（CLI 复用）是两条独立路径，不是同一件事的两种叫法。
> 前者不要求用户装任何 CLI；后者要求那条 CLI 已经登录过。

### 5.1 Nous Portal 的实测结论（2026-12-02，真发请求验的）

Nous Portal 走的是**设备码**：`POST {portal}/api/oauth/device/code`。我用两个 client_id 各打了一次：

```
client_id=dev-swarm-desktop  → HTTP 400（拒绝：未注册）
client_id=hermes-cli         → HTTP 200（返回 device_code）
```

**结论：Portal 校验 client_id 注册，不能自造。** 所以 Nous 有三条可行路径，按推荐度排：

| 方案 | 做法 | 优点 | 缺点 |
|---|---|---|---|
| **① 本机 CLI 作为后端（推荐）** | 把任务交给已登录的 `hermes` CLI 执行，凭据全程由 Hermes 自己管 | 零冒用、零复制 token、覆盖所有订阅厂商 | 依赖用户装了对应 CLI；一次任务多一层进程 |
| ② 复用 Hermes 账号库 | 只读 `~/.hermes/auth.json` 里的 Nous token（`B-D3` 已包含） | 不依赖 CLI 进程 | token 复制属灰区，刷新靠 Hermes 的 client_id |
| ③ 自己注册 client | 向 Nous 申请 `client_id` / 或在 Portal 开放注册后登记 | 最干净的原生登录 | 目前 Portal 没有自助注册入口 |

## 6. `cli_agent`：本机 CLI 怎么用才不破坏 harness（重要修正）

Open Design 的「本机 CLI」列表很诱人，但它能用，是因为**它的定位是设计工具**：只要求"把 prompt 交给一个会写代码的 CLI，拿回文件"，没有多角色、没有卡片、没有证据门禁。

**我们是 harness，核心资产恰恰是那套编排**。如果把整段任务丢给外部 CLI：

| 会被绕过的资产 | 后果 |
|---|---|
| 工具沙箱（`ToolSandbox`） | 外部 CLI 自己读写文件，我们看不到任何工具调用，越权/越界无从拦截 |
| 五层防幻觉 | 它说"改好了"，我们没有证据链，只能信 |
| 四分区记忆 + 压缩 | 它有自己的一套压缩，我们的 Contract/Pinned Facts 断了 |
| 7 角色人格与权限矩阵 | 它不听我们的 role prompt，architect 也可能去写文件 |
| 结构化输出 | 它输出自然语言，我们拿不到 `tool_calls`，无法驱动卡片状态机 |

再加一层：**双层 harness**（我们的 system + 它的 system、两套压缩、两套工具）。用户担心的"提示词混乱"是真实存在的，不是假想。

### 6.1 正确的用法（两个窄场景，都不做"主循环后端"）

| 编号 | 场景 | 形态 | 为什么安全 |
|---|---|---|---|
| `B-D8a` | **CLI 作为单轮推理后端** | 一次一问一答，无工具、无会话、无文件；只用于问答、摘要、评审打分 | 只借"模型能力"，不借"编排"；链路上明确标注该角色在此模式下无工具 |
| `B-D8b` | **CLI 作为卡片执行器（worker 兜底）** | 一张卡 → 独立 worktree → CLI 在里面干活 → **我们跑 DoD + 证据校验验收** | 与现有架构同构：变更看 git、通过看证据、失败看真实退出码；CLI 的自述不参与判定 |

**明确不做**：把 CLI 当成 7 角色主循环的后端（那等于把 harness 架在另一个 harness 上）。

### 6.2 Nous 的最优路径因此是 `B-D8b`

`hermes` CLI 已登录 Nous Portal。我们派一张卡给它、在自己的 worktree 里执行，然后用 **`git diff` + DoD 命令 + 证据门禁** 验收——这条路径：
- 不冒用 `hermes-cli`（用它自己的合法登录）；
- 不复制 token；
- 不破坏我们的编排（编排归我们，执行归它）。


## 7. 统一 OAuth 引擎（取代「一家一家写」）

结构：

```
providers/oauth/flows.py     通用协议：device_code_flow / loopback_pkce_flow / refresh
providers/oauth/registry.py  每家差异：client_id / scope / 端点 / 推理 base_url / 刷新提前量
api/oauth.py                 POST /api/v1/oauth/{provider}/start|status|logout
```

| provider | 流程 | 是否可做 | 备注 |
|---|---|---|---|
| `nous` | device_code | ✅ | client_id 默认 `hermes-cli`（可配置），实测 200；自造 ID 会被 400 拒 |
| `codex` | device_code | ✅ | `app_EMoamEEZ73f0CkXaXp7hrann`，token `auth.openai.com/oauth/token` |
| `qwen` | device_code | ✅ | `f0304373b74a44d2b584a3fb70ca9e56`，token `chat.qwen.ai/api/v1/oauth2/token` |
| `xai` | device_code + OIDC discovery | ✅ | token 仅约 6 小时，提前 1 小时刷新 |
| `minimax` | device_code（grant_type 特殊） | ✅ | `urn:ietf:params:oauth:grant-type:user_code`，国内/国际双域名 |
| `openrouter` | **loopback PKCE**（无 client_id） | ✅ | 换回的是普通 API Key，无 refresh |
| `anthropic` | — | ❌ 不做 | Hermes 也是「先在终端登录一次」，走 `B-D3` CLI 复用 |

统一规则：`device_code` 永不下发前端；轮询有界（`slow_down` 退避、`expired_token`/`access_denied` 明确码）；登录成功写 DPAPI vault + 自动建一条 `openai_compatible` Provider。


## 8. 关于 PowerShell 7：不内置，改为“检测 + 告知 + 降级”

PowerShell 7 的自包含包约 180 MB。我们已经有 42.5 MB 的 sidecar，为了 `&&` 和少数
PS7 语法再翻四倍体积不值，且要背安全更新。因此选择三条组合拳：

1. **解析顺序**：`pwsh`(7) → `powershell`(5.1) → `cmd`，可用 `DEVSWARM_SHELL` 覆盖；
2. **自动降级**：PS 5.1 遇到 `&&` / `||` 自动改用 cmd 执行，并在 `meta.shell_note` 说明，
   不把语法错误丢给用户；
3. **告知模型**：`storage/shell_env.shell_hint()` 把「当前是 pwsh 7 还是 5.1、支持哪些
   符号」注入架构师与成员的 system prompt——让模型写命令时就避开 5.1 不支持的语法，
   比运行时报错便宜得多。

用户侧提示（`devswarm doctor` 与首次启动的一次性提示）：
「检测到 PowerShell 5.1，建议升级到 7：`winget install --id Microsoft.PowerShell -e`」。
升级是可选的：5.1 下绝大多数命令可用，链式命令会被自动降级。


## 9. `B-D6` 交付记录（2026-12-03，2026-12-04 修订）

统一 OAuth 引擎已落地：`providers/oauth/{flows,registry,service,loopback}.py` + `api/oauth.py`。

| provider | 状态 | 说明 |
|---|---|---|
| `nous` | ❌ 标 unsupported | **B-D9**：不冒用 `hermes-cli`；Portal 无公开 client 注册文档。请用 API Key 或 `B-D3` CLI 复用 |
| `xai` | ✅ 可登录 | OIDC discovery + 设备码；token 约 6 小时，提前 1 小时刷新 |
| `minimax` | ✅ 可登录 | `grant_type=urn:ietf:params:oauth:grant-type:user_code`，国内/国际双域名 |
| `openrouter` | ✅ 可登录 | loopback PKCE，换回普通 API Key（无 refresh） |
| `codex` | ⚠️ 标 unsupported | token 端点与 client_id 已知，但 **device/authorize 端点未核实**；不猜，等实请求确认后再加 |
| `qwen` | ⚠️ 标 unsupported | 同上：`chat.qwen.ai/api/v1/oauth2/token` 已知，但未核实设备码/授权端点 |
| `anthropic` | ❌ 不做 | 官方即「终端登录一次」，走 CLI 复用（`B-D3`） |

2026-12-04 补齐：回环 PKCE 由 `loopback.py` 真监听 `127.0.0.1:0`（随机端口），
校验 `state` 后只把 `code` 交给状态机；`start` 会打开系统浏览器（失败时仍下发
`authorization_url` 供手动打开），前端按 2s 轮询 `status` 直到终态。

测试：`test_oauth_loopback.py` 9 例、`test_nous_login.py` 6 例、`test_oauth_flows.py` 17 例；
`device_code` / `code_verifier` / token 在任何 API 响应与 INFO 日志里都不出现（有断言）。
