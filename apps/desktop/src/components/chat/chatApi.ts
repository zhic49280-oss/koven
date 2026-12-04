/**
 * 中栏写操作（P4-04）：reground / 记忆废止置顶 / 检查点 Fork / 发送 turn / 贴图上传。
 *
 * 一律复用 `api/client.ts` 的鉴权入口：JSON 走 `apiRequest`，multipart 走
 * `resolveRuntime()`（`apiRequest` 只发 JSON，不能用于附件）。响应体永远只
 * 保存附件引用（id/mime/size），**绝不把 Base64 塞进 turn 文本**。
 */

import { apiRequest, getJson, postJson, resolveRuntime } from '@/api/client'
import type { RuntimeInfo } from '@/api/client'

export interface AttachmentRef {
  id: string
  mime: string
  size?: number
  width?: number | null
  height?: number | null
}

export interface TurnBody {
  content: string
  attachments: Array<Pick<AttachmentRef, 'id' | 'mime'>>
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

/** 纯函数：附件只保留引用元数据，杜绝 `data:` / Base64 混入消息文本。 */
export function buildTurnBody(content: string, attachments: AttachmentRef[], mode?: string): TurnBody & {
  mode?: string
} {
  const body: TurnBody & { mode?: string } = {
    content,
    attachments: attachments.map((item) => ({ id: item.id, mime: item.mime })),
  }
  if (mode !== undefined) {
    body.mode = mode
  }
  return body
}

/** `POST /sessions/{id}/turns`：把文本 + 附件引用交给总控。 */
export async function sendTurn(
  sessionId: string,
  body: TurnBody & { mode?: string },
  post: PostJson = postJson
): Promise<unknown> {
  return post<unknown>(`/sessions/${encodeURIComponent(sessionId)}/turns`, body)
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
}

function asString(value: unknown, fallback = ''): string {
  return typeof value === 'string' ? value : fallback
}

function asStringList(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : []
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

/** `POST /sessions/{id}/reground`：重读锚点、重算哈希（StaleContextBanner 一键校准）。 */
export async function regroundSession(
  sessionId: string,
  post: PostJson = postJson
): Promise<unknown> {
  return post<unknown>(`/sessions/${encodeURIComponent(sessionId)}/reground`, {})
}

export interface MemoryPatch {
  status?: 'active' | 'superseded'
  pinned_by_user?: boolean
}

/** `PATCH /sessions/{id}/memory`：人工废止 / 置顶 / 重验（03 §2.3-1）。 */
export async function patchMemory(
  sessionId: string,
  memoryId: string,
  patch: MemoryPatch,
  request: RequestFn = defaultRequest
): Promise<unknown> {
  return request({
    method: 'PATCH',
    path: `/sessions/${encodeURIComponent(sessionId)}/memory`,
    body: { memory_id: memoryId, ...patch },
  })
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
