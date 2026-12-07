/**
 * 中栏写操作（P4-04）：reground / 记忆废止置顶 / 检查点 Fork / 发送 turn / 贴图上传。
 *
 * 一律复用 `api/client.ts` 的鉴权入口：JSON 走 `apiRequest`，multipart 走
 * `resolveRuntime()`（`apiRequest` 只发 JSON，不能用于附件）。响应体永远只
 * 保存附件引用（id/mime/size），**绝不把 Base64 塞进 turn 文本**。
 */

import { apiRequest, deleteJson, getJson, postJson, resolveRuntime } from '@/api/client'
import type { RuntimeInfo } from '@/api/client'
import type { RoleUsageSummary } from '@/types/swarm'

export interface AttachmentRef {
  id: string
  mime: string
  size?: number
  width?: number | null
  height?: number | null
}

export type ReasoningEffort = 'low' | 'medium' | 'high'

export interface TurnBody {
  content: string
  attachments: Array<Pick<AttachmentRef, 'id' | 'mime'>>
  /**
   * 本轮的模型覆盖（不落库）：`POST /turns` 的 `provider_id` / `model`。
   * 只有选了具体来源时才带；缺省 = 后端按会话已存选择 / 来源默认模型。
   */
  provider_id?: string
  model?: string
  /** 本轮可选的思考程度覆盖（`low` | `medium` | `high`）。 */
  reasoning_effort?: ReasoningEffort
}

/** 输入区选中的模型（本轮发送时随 turn 带上）。 */
export interface TurnModelOverride {
  providerId: string
  model: string
  reasoningEffort?: ReasoningEffort | null
}

export type PostJson = <T>(path: string, body: unknown, signal?: AbortSignal) => Promise<T>
export type RequestFn = (options: {
  method: 'GET' | 'POST' | 'PATCH' | 'DELETE'
  path: string
  body?: unknown
  signal?: AbortSignal
}) => Promise<unknown>

function defaultRequest(options: {
  method: 'GET' | 'POST' | 'PATCH' | 'DELETE'
  path: string
  body?: unknown
  signal?: AbortSignal
}): Promise<unknown> {
  return apiRequest<unknown>(options)
}

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/**
 * 纯函数：附件只保留引用元数据，杜绝 `data:` / Base64 混入消息文本。
 *
 * 不再携带 `mode`：旧 ControllerLoop 的 collab/goal 入口由后端按会话的
 * `agent_mode` 决定，桌面端每条消息硬塞 mode 会把普通聊天误路由到旧循环。
 */
export function buildTurnBody(
  content: string,
  attachments: AttachmentRef[],
  override: TurnModelOverride | null = null,
  reasoningEffort: ReasoningEffort | null = null
): TurnBody {
  const providerId = (override?.providerId ?? '').trim()
  const body: TurnBody = {
    content,
    attachments: attachments.map((item) => ({ id: item.id, mime: item.mime })),
  }
  if (providerId.length > 0) {
    body.provider_id = providerId
    body.model = (override?.model ?? '').trim()
  }
  const effort = reasoningEffort ?? override?.reasoningEffort ?? null
  if (effort === 'low' || effort === 'medium' || effort === 'high') {
    body.reasoning_effort = effort
  }
  return body
}

/**
 * `PATCH /sessions/{id}` 写会话级模型（`swarm_sessions.provider_id / model`，
 * 迁移 v14）。后端校验来源存在、模型属于该来源；非法值 400，调用方回退显示。
 */
export async function patchSessionModel(
  sessionId: string,
  providerId: string,
  model: string,
  request: RequestFn = defaultRequest
): Promise<TurnModelOverride> {
  const raw = await request({
    method: 'PATCH',
    path: `/sessions/${encodeURIComponent(sessionId)}`,
    body: { provider_id: providerId, model },
  })
  const record = isRecord(raw) ? raw : {}
  return {
    providerId: typeof record.provider_id === 'string' ? record.provider_id : providerId,
    model: typeof record.model === 'string' ? record.model : model,
  }
}

/** `POST /sessions/{id}/turns`：把文本 + 附件引用交给总控。 */
export async function sendTurn(
  sessionId: string,
  body: TurnBody,
  post: PostJson = postJson,
  signal?: AbortSignal
): Promise<unknown> {
  return post<unknown>(`/sessions/${encodeURIComponent(sessionId)}/turns`, body, signal)
}

export interface SessionCancelResult {
  ok: boolean
  cancelled: boolean
}

/** `POST /sessions/{id}/cancel`：取消正在进行的普通 chat 对话轮次。 */
export async function cancelSessionTurn(
  sessionId: string,
  post: PostJson = postJson
): Promise<SessionCancelResult> {
  const raw = await post<unknown>(`/sessions/${encodeURIComponent(sessionId)}/cancel`, {})
  const record = isRecord(raw) ? raw : {}
  return {
    ok: record.ok === true,
    cancelled: record.cancelled === true,
  }
}

/* ------------------------------ 供应商 / 模型 ----------------------------- */

/**
 * 输入区模型下拉只需要这几个字段；后端 `ProviderOut` 还会带 base_url 等，
 * 这里刻意收窄，避免把密钥相关的元数据带进聊天渲染层。
 */
export interface ProviderSummary {
  id: string
  name: string
  default_model: string
  models: string[]
  enabled: boolean
  /**
   * S11 的分组依据（`GET /providers` 的 `credential_kind`）：
   * `oauth_device` = 订阅登录、`oauth_cli_import` = 官方 CLI、`api_key` = 厂商 Key。
   * 旧后端没有这个字段时按 `api_key` 处理，不猜订阅。
   */
  credential_kind?: string
  has_key?: boolean
  /** 上次真实连接测试的结论；从未测试/老配置为 null。 */
  last_test?: ProviderLastTest | null
}

export interface ProviderLastTest {
  ok: boolean
  /** HTTP 状态码；CLI / 订阅来源没有这一项时是空串。 */
  code: string
  model: string
}

function asString(value: unknown, fallback = ''): string {
  return typeof value === 'string' ? value : fallback
}

function asStringList(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : []
}

/** 上次连接测试：只保留 UI 要展示的三项，坏条目落成 null（显示「未测试」）。 */
function toLastTest(value: unknown): ProviderLastTest | null {
  if (!isRecord(value)) {
    return null
  }
  return {
    ok: value.ok === true,
    code: typeof value.code === 'number' ? String(value.code) : asString(value.code),
    model: asString(value.model),
  }
}

/**
 * 兼容两种响应形状：后端当前直接返回数组，旧版/网关包装可能返回
 * `{ providers: [...] }`。非法条目直接跳过，不让一行坏数据拖垮整个下拉。
 */
export function parseProviders(payload: unknown): ProviderSummary[] {
  const rows = Array.isArray(payload)
    ? payload
    : isRecord(payload) && Array.isArray(payload.providers)
      ? payload.providers
      : []
  return rows.filter(isRecord).map((row) => ({
    id: asString(row.id),
    name: asString(row.name, asString(row.id)),
    default_model: asString(row.default_model),
    models: asStringList(row.models),
    enabled: row.enabled !== false,
    credential_kind: asString(row.credential_kind, 'api_key'),
    has_key: row.has_key === true,
    last_test: toLastTest(row.last_test),
  }))
}

export type GetJson = <T>(path: string, signal?: AbortSignal) => Promise<T>

/** 附件二进制的鉴权下载：`<img src>` 带不了 Bearer，只能先取 blob 再转 objectURL。 */
export interface AttachmentLoadOptions {
  fetchImpl?: FetchLike
  runtime?: () => Promise<RuntimeInfo>
}

export async function fetchAttachmentObjectUrl(
  attachmentId: string,
  options: AttachmentLoadOptions = {}
): Promise<string> {
  const runtime = await (options.runtime ?? resolveRuntime)()
  const fetchImpl = options.fetchImpl ?? fetch
  const response = await fetchImpl(
    `${runtime.baseUrl}/api/v1/attachments/${encodeURIComponent(attachmentId)}`,
    { headers: { Authorization: `Bearer ${runtime.token}` } }
  )
  if (!response.ok) {
    throw new Error(`attachment download failed (HTTP ${String(response.status)})`)
  }
  const blob = await response.blob()
  if (typeof URL === 'undefined' || typeof URL.createObjectURL !== 'function') {
    throw new Error('objectURL is unavailable in this environment')
  }
  return URL.createObjectURL(blob)
}

export interface ProjectFilesOptions {
  get?: GetJson
  limit?: number
  signal?: AbortSignal
}

/** `GET /projects/{id}/files` 的响应只取路径数组；坏条目直接丢弃。 */
export function parseProjectFiles(payload: unknown): string[] {
  if (!isRecord(payload) || !Array.isArray(payload.files)) {
    return []
  }
  return payload.files.filter(
    (item): item is string => typeof item === 'string' && item.trim().length > 0
  )
}

/** 输入区 `@file` 补全：读后端只读目录列举，不建索引。 */
export async function fetchProjectFiles(
  projectId: string,
  query: string,
  options: ProjectFilesOptions = {}
): Promise<string[]> {
  const params = new URLSearchParams({
    q: query,
    limit: String(options.limit ?? 50),
  })
  const payload = await (options.get ?? getJson)<unknown>(
    `/projects/${encodeURIComponent(projectId)}/files?${params.toString()}`,
    options.signal
  )
  return parseProjectFiles(payload)
}

/** `GET /providers`：输入区模型下拉的数据源（只读，不含密钥）。 */
export async function fetchProviders(
  get: GetJson = getJson,
  signal?: AbortSignal
): Promise<ProviderSummary[]> {
  return parseProviders(await get<unknown>('/providers', signal))
}

/**
 * `GET /models/meta`：模型窗口。
 *
 * `context_window` 可能真的为 `null`（目录里没有这个模型），此时后端给
 * `reason: "unknown"`；**不补默认值**，界面照实写「未知」。
 */
export interface ModelMeta {
  context_window: number | null
  reason: string
}

export function parseModelMeta(payload: unknown): ModelMeta {
  const root = isRecord(payload) ? payload : {}
  return {
    context_window: numberOrNull(root.context_window),
    reason: asString(root.reason),
  }
}

export async function fetchModelMeta(
  providerId: string,
  model: string,
  get: GetJson = getJson,
  signal?: AbortSignal
): Promise<ModelMeta> {
  const params = new URLSearchParams({ provider: providerId, model })
  return parseModelMeta(await get<unknown>(`/models/meta?${params.toString()}`, signal))
}

export interface ForkCheckpoint {
  fromTurnId?: string
  fromWave?: number
  title?: string
}

/** `POST /sessions/{id}/fork`（检查点版）；无检查点即整会话 Fork。 */
export async function forkFromCheckpoint(
  sessionId: string,
  checkpoint: ForkCheckpoint,
  post: PostJson = postJson
): Promise<unknown> {
  const body: Record<string, string | number | boolean> = { inherit_memory: true }
  if (checkpoint.fromTurnId !== undefined) {
    body.from_turn_id = checkpoint.fromTurnId
  }
  if (checkpoint.fromWave !== undefined) {
    body.from_wave = checkpoint.fromWave
  }
  if (checkpoint.title !== undefined) {
    body.title = checkpoint.title
  }
  return post<unknown>(`/sessions/${encodeURIComponent(sessionId)}/fork`, body)
}

/* ------------------------------ 会话用量 / 模型目录 / 导出 ------------------------------ */

/**
 * `GET /sessions/{id}/usage` 的响应：每个数字都可能为 `null`（没有数据就是不补 0）。
 * `baseline="estimated"` 表示数字来自字符估算，UI 要给数字加 `~`。
 */
export interface SessionUsageContext {
  used_tokens: number | null
  window: number | null
  ratio: number | null
  baseline: string | null
  anchored_at_seq: number | null
}

export interface SessionUsageCache {
  prompt_tokens: number | null
  cached_tokens: number | null
  hit_ratio: number | null
}

export interface SessionUsageSpeed {
  completion_tokens: number | null
  latency_ms: number | null
  tokens_per_second: number | null
}

export type UsageWindowSource = 'model_catalog' | 'builtin' | 'unavailable'

export interface SessionUsageSources {
  window: UsageWindowSource
  usage: string
}

export interface SessionUsage {
  context: SessionUsageContext
  cache: SessionUsageCache
  speed: SessionUsageSpeed
  model: { provider: string; model: string }
  updated_at: string | null
  sources: SessionUsageSources
  by_role?: RoleUsageSummary[]
}

function numberOrNull(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function stringOrNull(value: unknown): string | null {
  return typeof value === 'string' ? value : null
}

function parseByRole(value: unknown): RoleUsageSummary[] {
  if (!Array.isArray(value)) {
    return []
  }
  const out: RoleUsageSummary[] = []
  for (const entry of value) {
    if (!isRecord(entry) || typeof entry.role !== 'string') {
      continue
    }
    const requests = numberOrNull(entry.requests)
    if (requests === null) {
      continue
    }
    out.push({
      role: entry.role,
      requests,
      prompt_tokens: numberOrNull(entry.prompt_tokens),
      completion_tokens: numberOrNull(entry.completion_tokens),
      cached_tokens: numberOrNull(entry.cached_tokens),
      total_tokens: numberOrNull(entry.total_tokens),
    })
  }
  return out
}

/** 坏条目 / 缺字段一律落成 `null`，交给界面显示「未知」，不编数字。 */
export function parseSessionUsage(payload: unknown): SessionUsage {
  const root = isRecord(payload) ? payload : {}
  const context = isRecord(root.context) ? root.context : {}
  const cache = isRecord(root.cache) ? root.cache : {}
  const speed = isRecord(root.speed) ? root.speed : {}
  const model = isRecord(root.model) ? root.model : {}
  const sources = isRecord(root.sources) ? root.sources : {}
  return {
    context: {
      used_tokens: numberOrNull(context.used_tokens),
      window: numberOrNull(context.window),
      ratio: numberOrNull(context.ratio),
      baseline: stringOrNull(context.baseline),
      anchored_at_seq: numberOrNull(context.anchored_at_seq),
    },
    cache: {
      prompt_tokens: numberOrNull(cache.prompt_tokens),
      cached_tokens: numberOrNull(cache.cached_tokens),
      hit_ratio: numberOrNull(cache.hit_ratio),
    },
    speed: {
      completion_tokens: numberOrNull(speed.completion_tokens),
      latency_ms: numberOrNull(speed.latency_ms),
      tokens_per_second: numberOrNull(speed.tokens_per_second),
    },
    model: {
      provider: typeof model.provider === 'string' ? model.provider : '',
      model: typeof model.model === 'string' ? model.model : '',
    },
    updated_at: stringOrNull(root.updated_at),
    sources: {
      window:
        sources.window === 'model_catalog' || sources.window === 'builtin'
          ? sources.window
          : 'unavailable',
      usage: typeof sources.usage === 'string' ? sources.usage : 'llm_requests',
    },
    by_role: parseByRole(root.by_role),
  }
}

export async function fetchSessionUsage(
  sessionId: string,
  get: GetJson = getJson,
  signal?: AbortSignal
): Promise<SessionUsage> {
  return parseSessionUsage(
    await get<unknown>(`/sessions/${encodeURIComponent(sessionId)}/usage`, signal)
  )
}

export interface ProviderModels {
  provider_id: string
  models: string[]
}

/** `GET /providers/{id}/models`：真实请求供应商端点，坏条目丢弃。 */
export function parseProviderModels(payload: unknown, providerId: string): ProviderModels {
  const root = isRecord(payload) ? payload : {}
  return {
    provider_id: typeof root.provider_id === 'string' ? root.provider_id : providerId,
    models: asStringList(root.models).filter((model) => model.trim().length > 0),
  }
}

export async function fetchProviderModels(
  providerId: string,
  get: GetJson = getJson,
  signal?: AbortSignal
): Promise<ProviderModels> {
  return parseProviderModels(
    await get<unknown>(`/providers/${encodeURIComponent(providerId)}/models`, signal),
    providerId
  )
}

export interface ModelsRefreshError {
  provider: string
  source: string
  reason: string
}

export interface ModelsRefreshResult {
  updated: number
  providers: string[]
  sources: string[]
  errors: ModelsRefreshError[]
}

/** 后端 `providers` 是 `{id, updated, errors, notes}` 对象；旧版/简化响应可能是字符串。 */
function providerIdsOf(value: unknown): string[] {
  if (!Array.isArray(value)) {
    return []
  }
  const ids: string[] = []
  for (const row of value) {
    if (typeof row === 'string' && row.trim().length > 0) {
      ids.push(row)
    } else if (isRecord(row) && typeof row.id === 'string') {
      ids.push(row.id)
    }
  }
  return ids
}

/** 后端 `sources` 是 `{source, updated, error, ...}`；同样兼容字符串。 */
function sourceNamesOf(value: unknown): string[] {
  if (!Array.isArray(value)) {
    return []
  }
  const names: string[] = []
  for (const row of value) {
    if (typeof row === 'string' && row.trim().length > 0) {
      names.push(row)
    } else if (isRecord(row) && typeof row.source === 'string') {
      names.push(row.source)
    }
  }
  return names
}

/** `POST /models/refresh`：更新条数与每个 provider 的真实失败原因。 */
export function parseModelsRefresh(payload: unknown): ModelsRefreshResult {
  const root = isRecord(payload) ? payload : {}
  const errors = Array.isArray(root.errors) ? root.errors.filter(isRecord) : []
  return {
    updated: numberOrNull(root.updated) ?? 0,
    providers: providerIdsOf(root.providers),
    sources: sourceNamesOf(root.sources),
    errors: errors.map((row) => ({
      provider: asString(row.provider),
      source: asString(row.source),
      reason: asString(row.reason),
    })),
  }
}

export async function refreshModelCatalog(
  post: PostJson = postJson,
  signal?: AbortSignal
): Promise<ModelsRefreshResult> {
  return parseModelsRefresh(await post<unknown>('/models/refresh', {}, signal))
}

export type SessionExportFormat = 'jsonl' | 'md'

export interface SessionExportResult {
  path: string | null
  turns: number
  bytes: number | null
  reason: string
}

/** `POST /sessions/{id}/export`：`{path:null,turns:0,reason:"no_turns"}` 是正常空结果。 */
export function parseSessionExport(payload: unknown): SessionExportResult {
  const root = isRecord(payload) ? payload : {}
  return {
    path: stringOrNull(root.path),
    turns: numberOrNull(root.turns) ?? 0,
    bytes: numberOrNull(root.bytes),
    reason: asString(root.reason),
  }
}

export async function exportSession(
  sessionId: string,
  format: SessionExportFormat,
  post: PostJson = postJson,
  signal?: AbortSignal
): Promise<SessionExportResult> {
  return parseSessionExport(
    await post<unknown>(`/sessions/${encodeURIComponent(sessionId)}/export`, { format }, signal)
  )
}

export interface SessionCompactResult {
  ok: boolean
  strategy: string
  before_tokens: number | null
  after_tokens: number | null
  before_ratio: number | null
  after_ratio: number | null
  folded_turns: number | null
  keep_recent_turns: number | null
  window: number | null
  window_source: string
  handoff_used: boolean
  /** 后端可选字段：`estimated` 时 UI 给数字加 `~`。 */
  baseline: string | null
}

/** `POST /sessions/{id}/compact`：立即强制压缩，数字缺失一律 null。 */
export function parseSessionCompact(payload: unknown): SessionCompactResult {
  const root = isRecord(payload) ? payload : {}
  return {
    ok: root.ok === true,
    strategy: asString(root.strategy),
    before_tokens: numberOrNull(root.before_tokens),
    after_tokens: numberOrNull(root.after_tokens),
    before_ratio: numberOrNull(root.before_ratio),
    after_ratio: numberOrNull(root.after_ratio),
    folded_turns: numberOrNull(root.folded_turns),
    keep_recent_turns: numberOrNull(root.keep_recent_turns),
    window: numberOrNull(root.window),
    window_source: asString(root.window_source),
    handoff_used: root.handoff_used === true,
    baseline: stringOrNull(root.baseline),
  }
}

export async function compactSession(
  sessionId: string,
  post: PostJson = postJson,
  signal?: AbortSignal
): Promise<SessionCompactResult> {
  return parseSessionCompact(
    await post<unknown>(`/sessions/${encodeURIComponent(sessionId)}/compact`, {}, signal)
  )
}

export interface SessionPruneResult {
  ok: boolean
  pruned_items: number
  pruned_chars: number | null
  tokens_before: number | null
  tokens_after: number | null
  kept_recent_turns: number | null
  by_tool: Record<string, number>
  /** 后端可选字段：`estimated` 时 UI 给数字加 `~`。 */
  baseline: string | null
}

function countMapOf(value: unknown): Record<string, number> {
  if (!isRecord(value)) {
    return {}
  }
  const out: Record<string, number> = {}
  for (const [key, count] of Object.entries(value)) {
    const parsed = numberOrNull(count)
    if (parsed !== null) {
      out[key] = parsed
    }
  }
  return out
}

/** `POST /sessions/{id}/prune`：裁剪可重放的旧工具输出。 */
export function parseSessionPrune(payload: unknown): SessionPruneResult {
  const root = isRecord(payload) ? payload : {}
  return {
    ok: root.ok === true,
    pruned_items: numberOrNull(root.pruned_items) ?? 0,
    pruned_chars: numberOrNull(root.pruned_chars),
    tokens_before: numberOrNull(root.tokens_before),
    tokens_after: numberOrNull(root.tokens_after),
    kept_recent_turns: numberOrNull(root.kept_recent_turns),
    by_tool: countMapOf(root.by_tool),
    baseline: stringOrNull(root.baseline),
  }
}

export async function pruneSession(
  sessionId: string,
  post: PostJson = postJson,
  signal?: AbortSignal
): Promise<SessionPruneResult> {
  return parseSessionPrune(
    await post<unknown>(`/sessions/${encodeURIComponent(sessionId)}/prune`, {}, signal)
  )
}

export type FetchLike = (input: string, init?: RequestInit) => Promise<Response>

function toAttachmentRef(payload: unknown): AttachmentRef {
  if (!isRecord(payload) || typeof payload.id !== 'string' || typeof payload.mime !== 'string') {
    throw new Error('附件上传响应缺少 id/mime，已拒绝写入会话')
  }
  return {
    id: payload.id,
    mime: payload.mime,
    size: typeof payload.size === 'number' ? payload.size : undefined,
    width: typeof payload.width === 'number' ? payload.width : null,
    height: typeof payload.height === 'number' ? payload.height : null,
  }
}

export interface UploadContext {
  projectId: string
  sessionId: string
  fetchImpl?: FetchLike
  runtime?: () => Promise<RuntimeInfo>
}

/**
 * `POST /projects/{id}/attachments`（multipart：`session_id` + `file`）。
 * 浏览器/Electron 渲染层都不需要知道端口与 token 来源，仅取 `resolveRuntime()`。
 */
export async function uploadAttachment(file: File, context: UploadContext): Promise<AttachmentRef> {
  const runtime = await (context.runtime ?? resolveRuntime)()
  const form = new FormData()
  form.append('session_id', context.sessionId)
  form.append('file', file, file.name.length > 0 ? file.name : 'paste.png')

  const fetchImpl = context.fetchImpl ?? fetch
  const response = await fetchImpl(
    `${runtime.baseUrl}/api/v1/projects/${encodeURIComponent(context.projectId)}/attachments`,
    {
      method: 'POST',
      headers: { Authorization: `Bearer ${runtime.token}` },
      body: form,
    }
  )

  const text = await response.text()
  let payload: unknown = null
  if (text.length > 0) {
    try {
      payload = JSON.parse(text) as unknown
    } catch {
      payload = text
    }
  }
  if (!response.ok) {
    throw new Error(`附件上传失败（HTTP ${String(response.status)}）`)
  }
  return toAttachmentRef(payload)
}

export interface AttachmentDeleteResult {
  id: string
  deleted: boolean
}

export function deleteAttachment(
  attachmentId: string,
  signal?: AbortSignal
): Promise<AttachmentDeleteResult> {
  return deleteJson<AttachmentDeleteResult>(
    `/attachments/${encodeURIComponent(attachmentId)}`,
    undefined,
    signal
  )
}
