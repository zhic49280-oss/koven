# 模型接入、密钥与工具服务（P6 范围）

> 现状盘点 → 目标形态 → 合规边界。本文是 P6-01/P6-02 的施工依据。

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

## 4. 交付拆分

| 步骤 | 内容 | 依赖 |
|---|---|---|
| `P6-01` | 后端：`openai_compatible` 类型 + 密钥目录 + DPAPI 写入 + 逐项连通测试 + CLI 登录态只读导入 + 搜索源注册表 + GitHub token | 无（纯后端） |
| `P6-02` | 前端：设置 → 模型 / 提供方 / 工具与密钥 / 搜索 四个页面（对齐 Hermes 信息密度） | `P6-01`、`P4-06` |
| `P6-03` | 原生 OAuth 登录（逐家核实后再做，未核实不写） | 官方文档 |
