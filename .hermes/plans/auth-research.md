# 订阅 / CLI 认证方式与凭据复用可行性矩阵

> 调研日期：**2026-12-05**（所有 URL 均于当日抓取或实测）
> 范围：12 家。只做调研，不含实现；**未修改任何仓库代码**。
> 方法：官方文档 > 官方仓库源码 > 实测请求（只读、不产生凭据）> 可信技术文。
> **本文件不含任何真实 secret**；字段示例一律 `<redacted>`。

## 图例

| 标记 | 含义 |
|---|---|
| **[已核实]** | 我本人抓到了该页面/源码，或真发了请求；结论与证据一致 |
| **[已核实-源码]** | 结论来自厂商官方仓库源码（可复现、可 diff） |
| **[未核实]** | 只有二手来源，或官方文档未覆盖；**不得据此写实现** |
| **查不到** | 明确检索过、没有找到可信来源 |

## 0. 结论摘要（TL;DR）

1. **「把别人 CLI 的登录态复制进 Koven」这条路，两家是硬红线**：
   Anthropic 明文禁止第三方应用收集、存储、中转 Claude.ai 凭据/session token（[legal-and-compliance](https://code.claude.com/docs/en/legal-and-compliance)）；
   Google 明文说第三方软件直连 Gemini CLI 背后的 Code Assist 服务**违反条款、可导致封号**（[tos-privacy](https://geminicli.com/docs/resources/tos-privacy/)）。
2. **唯一"官方允许第三方 agent 用订阅"的，是厂商自己写进文档的那几家**：MiniMax M Plan（文档直接列 Claude Code / Codex / Cursor / OpenCode / Hermes 接入方式）、Nous Portal（OpenAI 兼容 + API key）、OpenRouter（OAuth PKCE 就是为了给第三方应用发 key）、Fireworks（纯 API key）。
3. **Codex / Copilot / Qwen 属于「官方客户端专用 + 没有禁止条文」的灰区**：能跑，但用的是未公开接口，随时可能失效，且没有任何书面许可。
4. **对 Koven 最稳的三种形态**：
   ① 原生 OAuth（设备码 / 回环 PKCE）——只做有官方文档或已实测成功的（xAI、MiniMax、OpenRouter、Nous 需自有 client）；
   ② API Key（MiniMax M Plan、Qwen Token/Coding Plan、Nous、OpenRouter、Fireworks）；
   ③ **CLI 子进程**（`codex exec` / `claude -p` / `gemini -p` / `copilot -p` / `grok -p`）——用官方二进制自己管凭据，我们不读、不存、不转。
5. **产品上必须把四类入口在 UI 层分开**（订阅登录 / API Key / 本机 CLI 复用 / 自定义端点），因为它们的合规等级完全不同：前两类有绿灯，第三类多数是红灯或灰区，第四类只是 base_url 配置。

---

## 1. 主矩阵（12 行）

> 每行 5 问：Q1 官方是否允许第三方用订阅 · Q2 认证机制 · Q3 凭据落点(Windows)+字段 · Q4 第三方如何调用 · Q5 风险与限制。
> 详细证据见 §2 对应小节。

| # | 对象 | Q1 订阅可否给第三方 agent 用 | Q2 认证机制 | Q3 凭据落点（Windows）与字段 | Q4 第三方调用方式 | Q5 风险 / 计费 |
|---|---|---|---|---|---|---|
| 1 | **OpenAI Codex CLI**（ChatGPT 订阅） | **只能官方客户端** + 合作应用白名单（"Sign in with ChatGPT partners"）；无第三方直连授权 [已核实] | 回环 `localhost:1455` + PKCE（`codex login`）；**设备码**（`{issuer}/api/accounts/deviceauth/usercode`，验证页 `/codex/device`）；或 API Key [已核实-源码] | `%CODEX_HOME%\auth.json`，默认 `%USERPROFILE%\.codex\auth.json`；字段 `auth_mode` / `OPENAI_API_KEY` / `tokens{access_token,refresh_token,id_token}` / `last_refresh` [已核实-源码] | 官方 `codex exec`（headless）；配置层可 `requires_openai_auth=true` 复用官方鉴权。**无公开 OpenAI 兼容 base_url** | 按 ChatGPT 计划额度（含 Codex allowance），企业可设 app 限额；官方 CI 文档要求「一 runner 一 auth.json，不跨机器共享」，refresh 轮换会互相踢下线 [已核实] |
| 2 | **Anthropic Claude Code**（Pro/Max + OAuth） | **明确禁止**：OAuth 仅供订阅者"ordinary use of Claude Code and other native Anthropic applications"；不得收集/存储/中转 claude.ai 凭据 [已核实] | 浏览器 OAuth（回环 + 粘贴 code）；`claude setup-token` 生成 1 年期 token 配 `CLAUDE_CODE_OAUTH_TOKEN` [已核实] | `%USERPROFILE%\.claude\.credentials.json`（macOS 走 Keychain）；字段 `claudeAiOauth{accessToken,refreshToken,expiresAt,scopes}` [未核实-官方，社区来源] | **只能跑官方二进制** `claude -p`；无 OpenAI 兼容端点；官方 Agent SDK 需 API key；`ANTHROPIC_BASE_URL` 仅用于网关 | 按订阅用量限制（窗口以官方为准）；条款保留"无预警执法"权利；复制凭据 = 直接违约，封号风险最高 [已核实] |
| 3 | **Google Gemini CLI**（免费 / Code Assist 订阅） | **明确禁止**：第三方软件直连 Gemini CLI 背后的服务（Code Assist）＝违反条款，可作为停权/终止依据 [已核实] | 浏览器 Google 登录（回环 `127.0.0.1:<port>/oauth2callback` + PKCE）；源码中**没有设备码实现**，headless 官方建议改用 API Key / Vertex [已核实-源码] | `%USERPROFILE%\.gemini\oauth_creds.json`；字段 `access_token` / `refresh_token` / `expiry_date` / `scope` / `token_type` / `id_token` [已核实-源码] | 官方 `gemini -p`（headless）；API Key 路径可用 Gemini 的 OpenAI 兼容端点 | 免费层按分钟/日配额；复用 OAuth = 明确违规 + 封号；Code Assist 订阅另有条款 [已核实] |
| 4 | **Qwen Code**（阿里 Qwen OAuth） | **查不到明确条文，灰区**：官方把 OAuth 描述为 Qwen Code 的登录方式，同页也提供 API Key/自定义 provider 给别的工具 [未核实] | **设备码** + PKCE：`chat.qwen.ai/api/v1/oauth2/device/code`、`/api/v1/oauth2/token`，`client_id=f0304373…`，scope `openid profile email model.completion` [已核实-源码] | `%USERPROFILE%\.qwen\oauth_creds.json`（`QWEN_HOME` 可覆盖）；字段 `access_token` / `refresh_token` / `id_token` / `expiry_date` / `token_type` / `resource_url` [已核实-源码] | 订阅走 `https://api.qwen.ai/compatible-mode/v1`；另有 Coding Plan / Token Plan 的 `*-compatible-mode/v1` 端点（API Key） | Plus/Pro 订阅额度；token 复用无书面许可；**建议引导用户用 Coding Plan / Token Plan 的 API Key** |
| 5 | **GitHub Copilot** | **只能官方客户端**（Copilot CLI / IDE / `gh` 回退）；未公开任何第三方订阅授权 [未核实-禁止条文] | OAuth 浏览器回环 + **设备码**（headless 自动选）；token 类型 `gho_` / `github_pat_`(Copilot Requests) / `ghu_`；`ghp_` 不支持 [已核实] | Windows **凭据管理器**，服务名 `copilot-cli`；`gh` 侧为 `gh auth token`（`%APPDATA%\GitHub CLI\hosts.yml`）[已核实/路径未核实] | 官方 `copilot -p`；订阅 token 需先换 Copilot session token（`api.github.com/copilot_internal/v2/token`，**未公开文档**） | premium request 计费；内部端点无契约，随时失效且违反 ToS 风险 [未核实-官方] |
| 6 | **Cursor**（2026-12 已并入 Grok Build） | **只能官方客户端**：ToS §1.5 禁止逆向/派生/出租服务 [已核实] | 现为 xAI OAuth（浏览器 / 设备码）/ `XAI_API_KEY`；`cursor.com/docs` 301 → `docs.grok.com` [已核实-抓取] | `%USERPROFILE%\.grok\auth.json`（原 Cursor `state.vscdb` 未核实，且已被取代） | 官方 `grok -p` / ACP `grok agent stdio` | 按 Grok Build / X 订阅计划计；复用旧 Cursor 凭据不可行 |
| 7 | **Windsurf**（→ Devin Desktop） | **只能官方客户端**：Cognition 平台 ToS §2.3 禁止逆向、禁止向非授权用户提供 [已核实] | **查不到**（`devin.ai/docs/desktop` 404，`windsurf.com` 301 → `devin.ai/desktop`）[未核实] | **查不到**（旧版疑似 `%APPDATA%\Windsurf\User\globalStorage\state.vscdb`，未验证） | 查不到官方 headless CLI | 不可复用；只能等官方 CLI |
| 8 | **xAI Grok** | 订阅**仅官方客户端**；API Key 明确可给第三方（`XAI_API_KEY` 回落）[已核实] | 浏览器 OAuth（`auth.x.ai`，回环）+ **`--device-auth` 设备码** + OIDC SSO + 外部 auth provider + `XAI_API_KEY` [已核实] | `%USERPROFILE%\.grok\auth.json`（`GROK_HOME` 覆盖）；含 `access_token`、`refresh_token`；MCP token 在 `~/.grok/mcp_credentials.json` [已核实] | 官方 `grok -p`（`--output-format json/streaming-json`）、ACP `grok agent stdio`；`GROK_CLI_CHAT_PROXY_BASE_URL` 可指向自建代理 | 按订阅额度；文档要求 0600 权限、勿复制 auth.json 到共享目录 [已核实] |
| 9 | **MiniMax**（M Plan） | **明确允许第三方 agent**：官方文档直接给 Claude Code / Codex / Cursor / OpenCode / Hermes 的接入方式 [已核实] | **设备码**（`{host}/oauth2/device/code`，`grant_type=urn:ietf:params:oauth:grant-type:device_code`）+ API Key [已核实-源码] | `%USERPROFILE%\.mmx\config.json`（`MMX_CONFIG_DIR` 覆盖）；字段 `api_key` / `region` / `base_url` / `oauth{access_token,refresh_token,expires_at,region,resource_url,account}` [已核实-源码] | OpenAI 兼容 `https://api.minimax.io/v1`；Anthropic 兼容 `https://api.minimax.io/anthropic`；国内 `api.minimaxi.com` [已核实] | M Plan 按套餐额度；M Plan key（`sk-cp-`）与按量 key（`sk-api-`）分开计费；官方明确要求"不要把 key 发给 agent" [已核实] |
| 10 | **Nous Portal**（Hermes） | 灰区：设备码端点**实测可用**，但 `client_id` 需注册（`hermes-cli` 属 Hermes），Portal 无公开 client 注册文档 [未核实] | **设备码**：`POST portal.nousresearch.com/api/oauth/device/code` → 200，返回 `device_code/user_code/verification_uri/interval`；refresh token 存 `~/.hermes/auth.json` [已核实-实测] | `%USERPROFILE%\.hermes\auth.json`（refresh token 为唯一磁盘凭据）[已核实] | OpenAI 兼容 `https://inference-api.nousresearch.com/v1`（API key 或 x402 按次付费）[已核实] | 按订阅 credits；API key 限速 Ultra 1600 RPM / Free 50 RPM 等；x402 需 Solana USDC 且有附加费 [已核实] |
| 11 | **OpenRouter** | **明确允许第三方**：OAuth PKCE 的设计目的就是"让你的用户带自己的 key 进你的应用" [已核实] | **回环 PKCE**：`https://openrouter.ai/auth?callback_url=…&code_challenge=…` → 回调 `code` → `POST /api/v1/auth/keys` 换 API Key（**无 refresh**）[已核实] | 无 CLI 凭据文件；key 由接入方自己保存 [查不到] | OpenAI 兼容 `https://openrouter.ai/api/v1` | 花用户自己的 credits；code 必须配合 `code_verifier` 兑换，不能明文传递 [已核实] |
| 12 | **Fireworks AI** | **允许**（纯 API Key，无订阅登录概念）[已核实] | 仅 API Key（`firectl api-key create` 或控制台生成）[已核实] | 无本地凭据文件（`FIREWORKS_API_KEY` 环境变量；firectl 配置路径未核实） | OpenAI 兼容 `https://api.fireworks.ai/inference/v1` [已核实] | 按 token 计费；无订阅额度概念 |

**矩阵行数：12 行**（另附 §3 字段表 6 行、§4 决策表 4 行）。

---

## 2. 逐家五问（证据原文与判断）

### 2.1 OpenAI Codex CLI（ChatGPT 订阅）

- **Q1 官方是否允许第三方 agent 使用该订阅**：只能官方客户端 + 白名单。
  官方文档只承认两条路：`Sign in with ChatGPT`（订阅额度）与 `Sign in with API key`（按量），并说明 "The ChatGPT desktop app, Codex CLI, and IDE extension support both sign-in methods"。
  → <https://learn.chatgpt.com/docs/auth> **[已核实]**
  另有官方帮助页说明：让**第三方应用**使用 ChatGPT 计划，必须走 "Sign in with ChatGPT" 合作伙伴计划（participating apps/sites，目录见 `learn.chatgpt.com/docs/sign-in-with-chatgpt#partners`），且"Supported open-source tools remain available to all ChatGPT users"。
  → <https://help.openai.com/en/articles/20001542-using-your-chatgpt-plan-in-other-apps-and-sites> **[已核实]**
  **结论：Koven 不在白名单里时，直接读 `auth.json` 自建 HTTP 客户端没有任何书面许可；未找到"明文禁止"条款。** **[未核实]**
- **Q2 认证机制**：三种并存。
  ① 浏览器回环，默认监听 `127.0.0.1:1455`，issuer `https://auth.openai.com` → 源码 `DEFAULT_PORT=1455`、`DEFAULT_ISSUER`：<https://github.com/openai/codex/blob/main/codex-rs/login/src/server.rs> **[已核实-源码]**
  ② **设备码**：`POST {issuer}/api/accounts/deviceauth/usercode` → 轮询 `/deviceauth/token` → 换 code → token；用户验证页 `{issuer}/codex/device`：<https://github.com/openai/codex/blob/main/codex-rs/login/src/device_code_auth.rs> **[已核实-源码]**
  ③ API Key。公开 client_id：`app_EMoamEEZ73f0CkXaXp7hrann`（可被 `CODEX_APP_SERVER_LOGIN_CLIENT_ID` 覆盖）：<https://github.com/openai/codex/blob/main/codex-rs/login/src/auth/manager.rs> **[已核实-源码]**
- **Q3 凭据落点与字段**：`$CODEX_HOME/auth.json`，Windows 默认 `%USERPROFILE%\.codex\auth.json`。
  字段（源码 `AuthDotJson`）：`auth_mode`、`OPENAI_API_KEY`、`tokens{access_token, refresh_token, id_token}`、`last_refresh`，新版另有 `agent_identity`、`personal_access_token`、`bedrock_api_key`、`bedrock_access_keys`。
  → <https://github.com/openai/codex/blob/main/codex-rs/login/src/auth/storage.rs> **[已核实-源码]**
  官方 CI 文档给出同一组字段的 jq 校验示例：<https://learn.chatgpt.com/docs/auth/ci-cd-auth> **[已核实]**
- **Q4 第三方如何调用**：官方给的是 `codex exec`（非交互）：<https://learn.chatgpt.com/docs/cli> **[已核实]**；
  配置层可对自定义 provider 设 `requires_openai_auth = true` 复用官方鉴权（即"代理在我这，鉴权仍由 Codex 做"）：同 docs/auth 页 **[已核实]**。
  **没有公开的 OpenAI 兼容 `base_url`** 供第三方直接消费订阅额度。
- **Q5 风险**：① 额度按 ChatGPT 计划（含 Codex allowance），企业 workspace 受 admin 管控；② 官方要求"一 runner 一 auth.json，不跨机器/并发共享"，否则 refresh token 轮换互踢；③ 复制 token 属未授权使用，封号条款未明示 **[未核实]**。

### 2.2 Anthropic Claude Code（Pro / Max + OAuth）

- **Q1**：**明确禁止**。官方 legal 页原文要点：
  - "OAuth authentication is intended exclusively for purchasers of … subscription plans and is designed to support ordinary use of Claude Code and other native Anthropic applications."
  - "Anthropic does not permit third-party developers to offer Claude.ai login into their own applications, or to route requests through Free, Pro, Max, or Ultra plan credentials on behalf of their users."
  - "developers may not collect, store, or intermediate Claude.ai credentials or session tokens — sign-in to a Claude account must complete through Anthropic's own flow."
  - 同时留了口子：不阻止终端用户"sign in to the **unmodified** Claude Code binary with their own Claude subscription"。
  → <https://code.claude.com/docs/en/legal-and-compliance> **[已核实]**
- **Q2**：浏览器 OAuth（回环，失败时可粘贴 code）；另有 `claude setup-token`：走同一浏览器授权，打印**一年期** token，配 `CLAUDE_CODE_OAUTH_TOKEN` 环境变量使用（不落盘）。
  → <https://code.claude.com/docs/en/authentication> 、<https://code.claude.com/docs/en/cli-reference> **[已核实]**
- **Q3**：Windows 原生：`%USERPROFILE%\.claude\.credentials.json`；macOS 迁移进 Keychain（服务名 `Claude Code-credentials`）；结构 `{"claudeAiOauth": {"accessToken","refreshToken","expiresAt","scopes"}}`。
  → 二手来源（社区 gist，逐平台实测）：<https://gist.github.com/thimslugga/5a1d1764f96e48b69c4b482b56cc55eb> **[未核实-官方]**（官方文档未记录该文件路径与字段）
- **Q4**：**只能跑官方二进制**（`claude -p` headless）。无 OpenAI 兼容端点；官方 Agent SDK 要求 API key；`ANTHROPIC_BASE_URL` / `ANTHROPIC_AUTH_TOKEN` 是给企业网关用的，不构成"订阅转 API"。
  → <https://code.claude.com/docs/en/authentication> **[已核实]**
- **Q5**：订阅按 5 小时/周限额；条款写明"reserves the right to take measures to enforce these restrictions … without prior notice" → 复制凭据属直接违约，封号风险最高。**[已核实]**

### 2.3 Google Gemini CLI

- **Q1**：**明确禁止**。官方 TOS/隐私页原文：
  "Directly accessing the services powering Gemini CLI (for example, the Gemini Code Assist service) using third-party software, tools, or services (for example, using OpenClaw with Gemini CLI OAuth) is a violation of applicable terms and policies. Such actions may be grounds for suspension or termination of your account."
  → <https://geminicli.com/docs/resources/tos-privacy/> **[已核实]**
- **Q2**：浏览器 Google 登录（回环 `http://127.0.0.1:${port}/oauth2callback`，`OAUTH_CALLBACK_HOST` 默认 `127.0.0.1`）；headless 场景官方建议 API Key 或 Vertex。**源码 `oauth2.ts` 里没有任何 device-code 实现**，故无设备码路径。
  → <https://github.com/google-gemini/gemini-cli/blob/main/docs/get-started/authentication.mdx> 、<https://github.com/google-gemini/gemini-cli/blob/main/packages/core/src/code_assist/oauth2.ts> **[已核实-源码]**
- **Q3**：`%USERPROFILE%\.gemini\oauth_creds.json`（`GEMINI_DIR='.gemini'`、`OAUTH_FILE='oauth_creds.json'`）；字段为 google-auth-library `Credentials`：`access_token` / `refresh_token` / `expiry_date` / `scope` / `token_type` / `id_token`。
  → <https://github.com/google-gemini/gemini-cli/blob/main/packages/core/src/config/storage.ts> 、<https://github.com/google-gemini/gemini-cli/blob/main/packages/core/src/utils/paths.ts> **[已核实-源码]**
- **Q4**：官方 `gemini -p`（headless）；API Key 路径可用 Gemini 的 OpenAI 兼容端点（`/v1beta/openai`，属 API Key 体系，不是订阅）。
- **Q5**：免费层按分钟/日配额；复用 OAuth = 明确违规 + 可封号。**[已核实]**

### 2.4 Qwen Code（阿里 / Qwen OAuth）

- **Q1**：**查不到禁止条文，灰区**。官方只把 Qwen OAuth 描述为"用 Plus/Pro 订阅跑 Qwen Code and Agent"的登录方式，同页并列提供 API Key / 第三方 provider / 自定义 provider（后者才是给别的工具用的）。
  → <https://qwenlm.github.io/qwen-code-docs/en/users/configuration/auth/> **[未核实]**
- **Q2**：**设备码 + PKCE**。源码常量：`QWEN_OAUTH_DEVICE_CODE_ENDPOINT=/api/v1/oauth2/device/code`、`TOKEN_ENDPOINT=/api/v1/oauth2/token`、`client_id=f0304373b74a44d2b584a3fb70ca9e56`、`grant_type=urn:ietf:params:oauth:grant-type:device_code`、scope `openid profile email model.completion`。
  → <https://github.com/QwenLM/qwen-code/blob/main/packages/core/src/qwen/qwenOAuth2.ts> **[已核实-源码]**
- **Q3**：`%USERPROFILE%\.qwen\oauth_creds.json`（`QWEN_HOME` 覆盖，`QWEN_DIR='.qwen'`）；字段 `access_token` / `refresh_token` / `id_token` / `expiry_date` / `token_type` / `resource_url`。
  → 同源码 + <https://github.com/QwenLM/qwen-code/blob/main/packages/core/src/utils/paths.ts> 、<https://github.com/QwenLM/qwen-code/blob/main/packages/core/src/config/storage.ts> **[已核实-源码]**
- **Q4**：订阅端点常量 `QWEN_SUBSCRIPTION_BASE_URL='https://api.qwen.ai/compatible-mode/v1'`（OpenAI 兼容）；实际情况还依赖凭据里的 `resource_url`。API Key 侧另有 Coding Plan（`BAILIAN_CODING_PLAN_API_KEY`）与 Token Plan（`sk-sp-`）端点，官方文档给全了国内/国际两套 URL。
  → <https://github.com/QwenLM/qwen-code/blob/main/packages/core/src/qwen/oauth-config.ts> 、<https://qwenlm.github.io/qwen-code-docs/en/users/configuration/auth/> **[已核实]**
- **Q5**：按 Plus/Pro 订阅额度；token 复用无书面许可（灰区）；**产品上应优先推 Coding Plan / Token Plan 的 API Key**。**[未核实]**

### 2.5 GitHub Copilot

- **Q1**：**只能官方客户端**。官方只描述 Copilot CLI / IDE / `gh` 回退三条认证路径，未提供任何第三方调用授权；ToS 里 Copilot 由 §J（AI Features）管辖，该节讲数据与输出归属，**未出现"允许第三方客户端"字样**。
  → <https://docs.github.com/en/copilot/how-tos/copilot-cli/set-up-copilot-cli/authenticate-copilot-cli> 、<https://github.com/github/docs/blob/main/content/site-policy/github-terms/github-terms-of-service.md> **[已核实]**，禁止条文 **[未核实]**
- **Q2**：OAuth 两种流（浏览器回环 / **设备码**，headless 环境自动用设备码）；支持 token：`gho_`（OAuth）、`github_pat_`（需 **Copilot Requests** 权限、必须个人所有）、`ghu_`；**`ghp_` 明确不支持**。**[已核实]**
- **Q3**：Windows 存 **凭据管理器**，服务名 `copilot-cli`（macOS Keychain / Linux Secret Service）；`gh` 侧是 `gh auth token`（`hosts.yml`，路径 **[未核实]**）。**[已核实]**（存储方式）
- **Q4**：官方 `copilot -p`；订阅 token 并非直接可用的 Bearer，需要先用 GitHub token 换 Copilot session token（`api.github.com/copilot_internal/v2/token`）——该端点**没有公开文档**，第三方实现（如 opencode）依赖它，出问题只能自己扛。
  → 内部端点证据（第三方 issue）：<https://github.com/anomalyco/opencode/issues/19338> **[未核实-官方]**
- **Q5**：按 premium request 计费；复用内部端点无契约、随时失效，且属未授权使用。**[未核实]**

### 2.6 Cursor（2026-12 现状：已并入 Grok Build）

- **事实核查**：`https://cursor.com/docs` **301 → `https://docs.grok.com/build`**；`https://cursor.com/terms-of-service` 顶部写明 "Cursor is now Grok Build"，并把 Cursor CLI 文档指向 `docs.grok.com/build/cli/headless-scripting`。**[已核实-抓取]**
- **Q1**：只能官方客户端。Cursor ToS §1.5 禁止 reverse engineer / 派生 / 出租出借 / 抓取服务。→ <https://cursor.com/terms-of-service> **[已核实]**
- **Q2**：现为 xAI OAuth（浏览器 / `--device-auth` 设备码）或 `XAI_API_KEY`；ACP 初始化时按 `xai.api_key` / `cached_token` 选认证方式。→ <https://docs.grok.com/build/cli/headless-scripting> **[已核实]**
- **Q3**：`%USERPROFILE%\.grok\auth.json`（与 §2.8 同一套）。
- **Q4**：官方 `grok -p` / `grok agent stdio`（ACP over JSON-RPC）。
- **Q5**：按 Grok Build / X 订阅计划计；旧 Cursor 本地 `state.vscdb` 已无意义（**[未核实]**）。

### 2.7 Windsurf（2026-12 现状：→ Devin Desktop）

- **事实核查**：`https://windsurf.com` **301 → `https://devin.ai/desktop`**；`https://devin.ai/docs/desktop` 返回 **404**。**[已核实-抓取]**
- **Q1**：只能官方客户端。Cognition 平台 ToS §2.3：不得 copy/modify/派生、不得 reverse engineer、不得"make the Services available to anyone other than Authorized Users"。→ <https://cognition.com/legal/platform-terms-of-service> **[已核实]**
- **Q2**：**查不到**公开认证文档。**[未核实]**
- **Q3**：**查不到**（旧版 Windsurf 疑似 `%APPDATA%\Windsurf\User\globalStorage\state.vscdb`，未验证）。**[未核实]**
- **Q4**：**查不到**官方 headless CLI。**[未核实]**
- **Q5**：不可复用；在产品里应标"未支持"。

### 2.8 xAI Grok

- **Q1**：订阅**仅官方客户端**；API Key 明确可给第三方（"Grok uses the API key as a fallback when no session token is active"）。→ <https://github.com/xai-org/grok-build/blob/main/crates/codegen/xai-grok-pager/docs/user-guide/02-authentication.md> **[已核实]**
- **Q2**：五种——浏览器 OAuth（`auth.x.ai`，回环随机端口）、**`--device-auth`（alias `--device-code`）设备码**、OIDC SSO（`{issuer}/.well-known/openid-configuration`）、**外部 auth provider**（`auth_provider_command`，stdout 只输出 token）、`XAI_API_KEY`。**[已核实]**
  实测 OIDC discovery：`device_authorization_endpoint=https://auth.x.ai/oauth2/device/code`、`token_endpoint=https://auth.x.ai/oauth2/token`。**[已核实-实测]**
- **Q3**：`%USERPROFILE%\.grok\auth.json`（`GROK_HOME` 覆盖），含 `access_token` 与 `refresh_token`（文档明确说靠 `refresh_token` 静默刷新）；MCP token 在 `%USERPROFILE%\.grok\mcp_credentials.json`；权限 0600。**[已核实]**
- **Q4**：官方 `grok -p`（`--output-format plain|json|streaming-json`）、ACP `grok agent stdio`；可用 `GROK_CLI_CHAT_PROXY_BASE_URL` 指向自建代理。**[已核实]**
- **Q5**：按订阅额度；文档要求全盘加密、勿复制 auth.json 到共享目录/ticket/chat。**[已核实]**

### 2.9 MiniMax（M Plan）

- **Q1**：**明确允许第三方 agent**。官方文档开篇："let AI agents such as Claude Code and OpenClaw call them for you"，并单独给了 Claude Code / Codex / Cursor / OpenCode / Hermes Agent 的配置页；安全提示只有一句"不要把 M Plan API key 发给 agent"。
  → <https://platform.minimax.io/docs/m-plan/minimax-cli> **[已核实]**
- **Q2**：官方 `mmx` CLI 走**设备码**：`{host}/oauth2/device/code` + `{host}/oauth2/token`，`grant_type=urn:ietf:params:oauth:grant-type:device_code`，`client_id=659cf4c1-615c-45f6-a5f6-4bf15eb476e5`，scopes `openid profile coding_plan`；host：国际 `https://account.minimax.io`、国内 `https://account.minimaxi.com`。也可 `mmx auth login --api-key`。
  → <https://github.com/MiniMax-AI/cli/blob/main/src/auth/oauth.ts> 、<https://github.com/MiniMax-AI/cli/blob/main/src/config/schema.ts> **[已核实-源码]**
- **Q3**：`%USERPROFILE%\.mmx\config.json`（`MMX_CONFIG_DIR` 覆盖）；字段 `api_key` / `region` / `base_url` / `output` / `timeout` / `proxy` / `oauth{access_token, refresh_token, expires_at, region, resource_url, account}`。
  → <https://github.com/MiniMax-AI/cli/blob/main/src/config/paths.ts> 、<https://github.com/MiniMax-AI/cli/blob/main/src/config/schema.ts> **[已核实-源码]**
- **Q4**：OpenAI 兼容 `https://api.minimax.io/v1`；Anthropic 兼容 `https://api.minimax.io/anthropic`；国内 `api.minimaxi.com`。
  → <https://platform.minimax.io/docs/m-plan/other-tools> **[已核实]**
- **Q5**：M Plan 按套餐额度；`sk-cp-`（M Plan）与 `sk-api-`（按量）分开计费；官方向导会问你是哪种 key。**[已核实]**

### 2.10 Nous Portal（Hermes）

- **Q1**：**灰区**。Portal 只公开了 API Key / x402 两条路；设备码端点校验 client_id 注册，`hermes-cli` 是 Hermes 自己注册的，**Portal 没有公开的第三方 client 注册入口**。
  → <https://portal.nousresearch.com/api-docs> **[已核实]**；第三方 client 注册政策 **[未核实]**
- **Q2**：**设备码，实测可用**：`POST https://portal.nousresearch.com/api/oauth/device/code`，body `{"client_id":"hermes-cli"}` → **HTTP 200**，返回键 `device_code/user_code/verification_uri/verification_uri_complete/expires_in/interval`。**[已核实-实测 2026-12-05]**
  （自造 client_id 会被 400 拒——见仓库内 `docs/design/08_providers_secrets_and_tools.md` §5.1 的实测记录。）
- **Q3**：`%USERPROFILE%\.hermes\auth.json`，refresh token 是唯一落盘凭据，Hermes 每次请求现签短期 JWT。→ <https://hermes-agent.nousresearch.com/docs/integrations/nous-portal> **[已核实]**
- **Q4**：OpenAI 兼容 `https://inference-api.nousresearch.com/v1`（Bearer API key，或 x402 按次）。**[已核实]**
- **Q5**：按订阅 credits；限速档位：Ultra 1600 RPM / Super 800 / Plus 400 / 默认付费 180 / Free 50；x402 有附加费且需 Solana USDC。**[已核实]**

### 2.11 OpenRouter

- **Q1**：**明确允许第三方**（OAuth 的目的就是让用户把 key 授权给你的应用）。→ <https://openrouter.ai/docs/guides/overview/auth/oauth> **[已核实]**
- **Q2**：**回环 PKCE，无 client_secret**：`https://openrouter.ai/auth?callback_url=<你的回调>&code_challenge=<S256>&code_challenge_method=S256` → 回调带 `code` → `POST /api/v1/auth/keys` 换 **普通 API Key**（无 refresh token）。**[已核实]**
- **Q3**：无 CLI 凭据文件；返回的 key 由接入方自己安全保存。**[查不到]**
- **Q4**：OpenAI 兼容 `https://openrouter.ai/api/v1`。**[已核实]**
- **Q5**：花用户自己的 OpenRouter credits；`code` 单用无效，必须配 `code_verifier`。**[已核实]**

### 2.12 Fireworks AI

- **Q1**：**允许**（无订阅登录，只有 API Key）。**[已核实]**
- **Q2**：仅 API Key：`firectl api-key create` 或控制台 `/settings/users/api-keys`。→ <https://docs.fireworks.ai/api-reference/introduction> **[已核实]**
- **Q3**：无本地凭据文件；用 `FIREWORKS_API_KEY` 环境变量（firectl 自身配置路径 **[未核实]**）。**[已核实]**
- **Q4**：OpenAI 兼容 `https://api.fireworks.ai/inference/v1`。→ <https://docs.fireworks.ai/tools-sdks/openai-compatibility> **[已核实]**
- **Q5**：按 token 计费，无订阅额度。**[已核实]**

---

## 3. 凭据文件字段清单（只列字段名，全部脱敏）

| 文件（Windows） | 字段（仅名字） | 证据 | 核实 |
|---|---|---|---|
| `%USERPROFILE%\.codex\auth.json` | `auth_mode`, `OPENAI_API_KEY`, `tokens.access_token`, `tokens.refresh_token`, `tokens.id_token`, `last_refresh`, `agent_identity`, `personal_access_token` | codex `auth/storage.rs` + learn.chatgpt.com/docs/auth/ci-cd-auth | [已核实-源码] |
| `%USERPROFILE%\.claude\.credentials.json` | `claudeAiOauth.accessToken`, `claudeAiOauth.refreshToken`, `claudeAiOauth.expiresAt`, `claudeAiOauth.scopes` | 社区 gist（官方未记录） | [未核实-官方] |
| `%USERPROFILE%\.gemini\oauth_creds.json` | `access_token`, `refresh_token`, `expiry_date`, `scope`, `token_type`, `id_token` | gemini-cli `storage.ts`/`paths.ts` | [已核实-源码] |
| `%USERPROFILE%\.qwen\oauth_creds.json` | `access_token`, `refresh_token`, `id_token`, `expiry_date`, `token_type`, `resource_url` | qwen-code `qwenOAuth2.ts` | [已核实-源码] |
| `%USERPROFILE%\.grok\auth.json` | `access_token`, `refresh_token`（文档明示刷新用）；MCP: `~/.grok/mcp_credentials.json` | xai-org/grok-build 认证文档 | [已核实] |
| `%USERPROFILE%\.mmx\config.json` | `api_key`, `region`, `base_url`, `oauth.access_token`, `oauth.refresh_token`, `oauth.expires_at`, `oauth.resource_url`, `oauth.account` | MiniMax-AI/cli `config/schema.ts` | [已核实-源码] |
| `%USERPROFILE%\.hermes\auth.json` | refresh token（Hermes 侧唯一落盘凭据） | Nous/Hermes 官方文档 | [已核实] |
| Windows 凭据管理器 `copilot-cli` | OAuth token（`gho_…`），非文件 | GitHub Copilot CLI 文档 | [已核实] |

脱敏示例（**不是真实值**）：

```json
{ "tokens": { "access_token": "<redacted>", "refresh_token": "<redacted>", "id_token": "<redacted>" } }
```

---

## 4. 对 Koven「设置 → 提供方 → 账号」四类入口的处置建议

| 入口（UI 名称建议） | 覆盖对象 | 合规等级 | 实现形态 | 界面必须写的话 |
|---|---|---|---|---|
| **订阅登录（官方 OAuth）** | xAI Grok、MiniMax、OpenRouter；（Nous 需自有 client_id） | 🟢 允许 | 设备码 `device_code` / 回环 `loopback+PKCE`，凭据进 DPAPI vault | "使用你的订阅额度，消耗订阅内配额" |
| **API Key** | MiniMax M Plan、Qwen Coding/Token Plan、Nous、OpenRouter、Fireworks、OpenAI、Anthropic、Gemini、DeepSeek 等 | 🟢 允许 | 纯 key 存储 + 真发请求测连通 | "按 key 所属套餐/余额计费" |
| **本机已登录 CLI（复用登录态）** | Codex、Claude Code、Gemini CLI、Qwen Code、Copilot、Cursor/Grok | 🔴 Claude / Gemini **禁止**；🟡 Codex / Copilot / Qwen 灰区 | **只允许"调用官方二进制"，不允许读凭据文件** | "将调用你已安装的官方 CLI，凭据不离开该 CLI" |
| **自定义端点（OpenAI 兼容）** | 任意 `base_url` + key | 🟢 允许（用户自担） | `openai_compatible` provider | "填你自己的端点与 key" |

**硬性红线（建议写进 `docs/design/08_providers_secrets_and_tools.md` 的 §3）**

1. **Claude Code 与 Gemini CLI 的凭据导入必须从产品中移除**，不是"默认关闭 + 警告"，而是"不支持"。理由：两家都是**明文条款禁止**（Anthropic legal 页、Google tos-privacy 页），不是灰区。
2. Codex / Copilot / Qwen 若要做复用，只能做**进程级**（`codex exec` / `copilot -p` / `qwen -p`），不得读 `auth.json`、不得把 token 复制进 vault、不得代刷新。
3. UI 上「订阅登录」与「本机 CLI」必须是两个入口，文案不能都叫"登录"，否则用户永远分不清哪个能用——这正是本次改版要解决的问题。
4. 任何"测试连接"必须真发请求；不支持的（Windsurf/Devin、Copilot 订阅直连）显式标 `unsupported`，不做假绿点。

---

## 5. 未核实清单（不得据此写实现）

| 项 | 状态 | 说明 |
|---|---|---|
| Claude Code 在 Windows 的凭据路径与字段 | **[未核实-官方]** | 只有社区 gist 与多方技术文；Anthropic 官方文档不记录 |
| Copilot 订阅 token 换 session token 的端点 | **[未核实-官方]** | `api.github.com/copilot_internal/v2/token` 无公开文档，只有第三方实现 |
| `gh auth token` 在 Windows 的 `hosts.yml` 路径 | **[未核实]** | 官方文档未给绝对路径 |
| Qwen OAuth 凭据复用的条款态度 | **[未核实]** | 未找到禁止或允许的明文 |
| Codex `auth.json` 第三方复用的禁止条文 | **[未核实]** | 官方只有"合作伙伴白名单"与"不要共享"的运维要求，无禁止条款 |
| Cursor 旧版 `state.vscdb` 结构 | **[未核实]** | 产品已并入 Grok Build，无调研价值 |
| Windsurf / Devin Desktop 认证与凭据落点 | **查不到** | `devin.ai/docs/desktop` 404 |
| Nous Portal 第三方 client 注册政策 | **[未核实]** | 无公开注册文档；自造 client_id 会被拒（仓库内有 400 实测记录） |
| xAI OAuth token 有效期（约 6 小时） | **[未核实]** | 仓库设计稿有记载，本次未在官方文档中找到数字 |
| Fireworks / firectl 本地配置路径 | **[未核实]** | 官方只要求 `FIREWORKS_API_KEY` |

---

## 6. 证据索引（全部于 2026-12-05 抓取）

1. Codex 认证总览 — <https://learn.chatgpt.com/docs/auth>
2. Codex CI/CD auth.json 字段 — <https://learn.chatgpt.com/docs/auth/ci-cd-auth>
3. Codex 非交互 — <https://learn.chatgpt.com/docs/cli>
4. Codex 源码：回环 1455 / issuer — <https://github.com/openai/codex/blob/main/codex-rs/login/src/server.rs>
5. Codex 源码：设备码 — <https://github.com/openai/codex/blob/main/codex-rs/login/src/device_code_auth.rs>
6. Codex 源码：client_id — <https://github.com/openai/codex/blob/main/codex-rs/login/src/auth/manager.rs>
7. Codex 源码：auth.json 结构 — <https://github.com/openai/codex/blob/main/codex-rs/login/src/auth/storage.rs>
8. OpenAI「在其他应用里用 ChatGPT 计划」 — <https://help.openai.com/en/articles/20001542-using-your-chatgpt-plan-in-other-apps-and-sites>
9. Claude Code 法务与凭据使用 — <https://code.claude.com/docs/en/legal-and-compliance>
10. Claude Code 认证（含 setup-token） — <https://code.claude.com/docs/en/authentication>
11. Claude Code CLI 参考 — <https://code.claude.com/docs/en/cli-reference>
12. Claude 凭据文件（社区，逐平台） — <https://gist.github.com/thimslugga/5a1d1764f96e48b69c4b482b56cc55eb>
13. Gemini CLI TOS/隐私（第三方直连＝违规） — <https://geminicli.com/docs/resources/tos-privacy/>
14. Gemini CLI 认证方式 — <https://github.com/google-gemini/gemini-cli/blob/main/docs/get-started/authentication.mdx>
15. Gemini CLI 源码：oauth2.ts — <https://github.com/google-gemini/gemini-cli/blob/main/packages/core/src/code_assist/oauth2.ts>
16. Gemini CLI 源码：storage.ts / paths.ts — <https://github.com/google-gemini/gemini-cli/blob/main/packages/core/src/config/storage.ts> 、<https://github.com/google-gemini/gemini-cli/blob/main/packages/core/src/utils/paths.ts>
17. Qwen Code 认证文档 — <https://qwenlm.github.io/qwen-code-docs/en/users/configuration/auth/>
18. Qwen Code 源码：qwenOAuth2.ts — <https://github.com/QwenLM/qwen-code/blob/main/packages/core/src/qwen/qwenOAuth2.ts>
19. Qwen Code 源码：oauth-config.ts — <https://github.com/QwenLM/qwen-code/blob/main/packages/core/src/qwen/oauth-config.ts>
20. Copilot CLI 认证 — <https://docs.github.com/en/copilot/how-tos/copilot-cli/set-up-copilot-cli/authenticate-copilot-cli>
21. GitHub ToS §J（AI Features） — <https://github.com/github/docs/blob/main/content/site-policy/github-terms/github-terms-of-service.md>
22. Copilot 内部 token 交换（第三方证据） — <https://github.com/anomalyco/opencode/issues/19338>
23. Cursor ToS（§1.5 禁止逆向） — <https://cursor.com/terms-of-service>
24. Cursor CLI headless（现指向 Grok Build） — <https://docs.grok.com/build/cli/headless-scripting>
25. Windsurf → Devin Desktop — <https://devin.ai/desktop>
26. Cognition 平台 ToS（§2.3） — <https://cognition.com/legal/platform-terms-of-service>
27. xAI Grok 认证（设备码 / OIDC / 外部 provider） — <https://github.com/xai-org/grok-build/blob/main/crates/codegen/xai-grok-pager/docs/user-guide/02-authentication.md>
28. xAI OIDC discovery（实测） — <https://auth.x.ai/.well-known/openid-configuration>
29. MiniMax CLI（M Plan + 第三方 agent） — <https://platform.minimax.io/docs/m-plan/minimax-cli>
30. MiniMax 其他工具 / base_url — <https://platform.minimax.io/docs/m-plan/other-tools>
31. MiniMax CLI 源码：oauth.ts — <https://github.com/MiniMax-AI/cli/blob/main/src/auth/oauth.ts>
32. MiniMax CLI 源码：config/paths.ts / schema.ts — <https://github.com/MiniMax-AI/cli/blob/main/src/config/paths.ts> 、<https://github.com/MiniMax-AI/cli/blob/main/src/config/schema.ts>
33. Nous Portal API（OpenAI 兼容 / API key / x402） — <https://portal.nousresearch.com/api-docs>
34. Hermes × Nous Portal（`~/.hermes/auth.json`） — <https://hermes-agent.nousresearch.com/docs/integrations/nous-portal>
35. Nous 设备码端点（实测 HTTP 200） — `POST https://portal.nousresearch.com/api/oauth/device/code`
36. OpenRouter OAuth PKCE — <https://openrouter.ai/docs/guides/overview/auth/oauth>
37. Fireworks 认证 — <https://docs.fireworks.ai/api-reference/introduction>
38. Fireworks OpenAI 兼容 — <https://docs.fireworks.ai/tools-sdks/openai-compatibility>
39. 仓库内既有实测记录 — `docs/design/08_providers_secrets_and_tools.md` §5.1（Nous client_id 400/200 对照）
