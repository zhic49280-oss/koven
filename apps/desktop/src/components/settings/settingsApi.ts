/**
 * 配置中心 REST 适配（P4-06）。
 *
 * 只做字段收窄与类型声明；所有请求经 `@/api/client` 统一鉴权与错误映射。
 * 安全边界：Provider 只接收 `has_key`，任何响应里都不存在 Key 明文。
 */

import { apiRequest, getJson, postJson } from '@/api/client'
import type { RoleId } from '@/types/swarm'

export interface ProviderRecord {
  id: string
  name: string
  type: string
  base_url: string
  default_model: string
  models: string[]
  enabled: boolean
  has_key: boolean
  timeout_s: number
}

export interface ProviderTestResult {
  ok: boolean
  provider_id: string
  model: string
  latency_ms: number
  status_code: number | null
  error_code: string
  message: string
}

/** 一种计费形态（按量付费 / 订阅）；同一厂商两 variant 的 base_url 不同。 */
export interface PresetVariantRecord {
  id: string
  label: string
  billing: string
  base_url: string
  models: string[]
  docs_url: string
  requires_url: boolean
}

/** 静态预设：只描述「怎么连」，不含密钥（`api_key_prefix` 只是格式提示）。 */
export interface ProviderPresetRecord {
  id: string
  name: string
  group: string
  protocol: string
  base_url: string
  models: string[]
  api_key_prefix: string
  docs_url: string
  key_label: string
  local: boolean
  notes: string
  requires_url: boolean
  key_header: string
  variants: PresetVariantRecord[]
}

export interface PresetGroupRecord {
  id: string
  label: string
}

export interface PresetCatalogRecord {
  groups: PresetGroupRecord[]
  presets: ProviderPresetRecord[]
}

export interface PresetCreateInput {
  preset_id: string
  api_key?: string
  base_url?: string
  model?: string
  name?: string
  protocol?: string
}

export interface PresetCreateResult {
  provider: ProviderRecord
  test: ProviderTestResult
}

export interface RoleProfileRecord {
  role: RoleId
  provider_id: string
  model: string
  reasoning_effort: 'low' | 'medium' | 'high'
  max_concurrent: number
  timeout_seconds: number
  max_turns: number
  skill_budget_chars: number
  tool_overrides: Record<string, boolean>
  mcp_server_ids: string[]
  custom_instructions: string
  accent: string | null
}

export type RoleRevisions = Partial<Record<RoleId, string>>

export interface TeamPresetRecord {
  id: string
  name: string
  description: string
  builtin: boolean
}

export interface McpCatalogEntry {
  id: string
  name: string
  description: string
  command: string
  args: string[]
  requires: string
  risk_level: string
  category: string
  installed: boolean
  requires_confirm: boolean
  runtime_available: boolean
  runtime: { requires: string; available: boolean; path: string; hint: string }
}

export interface McpCatalogPayload {
  catalog: McpCatalogEntry[]
  installed_ids: string[]
  high_risk_ids: string[]
}

export interface ImportItem {
  id: string
  name: string
  command: string
  args: string[]
  source_id: string
  source_path: string
}

export interface ImportSource {
  id: string
  label: string
  detected: boolean
  paths: string[]
  count: number
  items: ImportItem[]
}

export interface RolePatch {
  provider_id?: string
  model?: string
  reasoning_effort?: 'low' | 'medium' | 'high'
  tool_overrides?: Record<string, boolean>
  custom_instructions?: string
  base_sha256?: string
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function asString(value: unknown, fallback = ''): string {
  return typeof value === 'string' ? value : fallback
}

function asBoolean(value: unknown): boolean {
  return value === true
}

function asStringList(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : []
}

export function toProviders(payload: unknown): ProviderRecord[] {
  if (!Array.isArray(payload)) {
    return []
  }
  return payload.filter(isRecord).map((row) => ({
    id: asString(row.id),
    name: asString(row.name, asString(row.id)),
    type: asString(row.type, 'openai'),
    base_url: asString(row.base_url),
    default_model: asString(row.default_model),
    models: asStringList(row.models),
    enabled: row.enabled !== false,
    has_key: asBoolean(row.has_key),
    timeout_s: typeof row.timeout_s === 'number' ? row.timeout_s : 120,
  }))
}

export function toTestResult(payload: unknown): ProviderTestResult {
  if (!isRecord(payload)) {
    return {
      ok: false,
      provider_id: '',
      model: '',
      latency_ms: 0,
      status_code: null,
      error_code: 'INVALID_RESPONSE',
      message: 'response is not an object',
    }
  }
  return {
    ok: asBoolean(payload.ok),
    provider_id: asString(payload.provider_id),
    model: asString(payload.model),
    latency_ms: typeof payload.latency_ms === 'number' ? payload.latency_ms : 0,
    status_code: typeof payload.status_code === 'number' ? payload.status_code : null,
    error_code: asString(payload.error_code),
    message: asString(payload.message),
  }
}

export function toRoles(payload: unknown): RoleProfileRecord[] {
  if (!Array.isArray(payload)) {
    return []
  }
  return payload.filter(isRecord).map((row) => ({
    role: asString(row.role) as RoleId,
    provider_id: asString(row.provider_id),
    model: asString(row.model),
    reasoning_effort: (asString(row.reasoning_effort, 'medium') as RoleProfileRecord['reasoning_effort']),
    max_concurrent: typeof row.max_concurrent === 'number' ? row.max_concurrent : 1,
    timeout_seconds: typeof row.timeout_seconds === 'number' ? row.timeout_seconds : 600,
    max_turns: typeof row.max_turns === 'number' ? row.max_turns : 40,
    skill_budget_chars: typeof row.skill_budget_chars === 'number' ? row.skill_budget_chars : 48_000,
    tool_overrides: isRecord(row.tool_overrides)
      ? Object.fromEntries(
          Object.entries(row.tool_overrides).filter((entry): entry is [string, boolean] => typeof entry[1] === 'boolean')
        )
      : {},
    mcp_server_ids: asStringList(row.mcp_server_ids),
    custom_instructions: asString(row.custom_instructions),
    accent: typeof row.accent === 'string' ? row.accent : null,
  }))
}

export function toRevisions(payload: unknown): RoleRevisions {
  if (!isRecord(payload)) {
    return {}
  }
  return Object.fromEntries(
    Object.entries(payload).filter((entry): entry is [string, string] => typeof entry[1] === 'string')
  ) as RoleRevisions
}

export function toTeamPresets(payload: unknown): TeamPresetRecord[] {
  if (!Array.isArray(payload)) {
    return []
  }
  return payload.filter(isRecord).map((row) => ({
    id: asString(row.id),
    name: asString(row.name, asString(row.id)),
    description: asString(row.description),
    builtin: row.builtin !== false,
  }))
}

export function toCatalog(payload: unknown): McpCatalogPayload {
  if (!isRecord(payload) || !Array.isArray(payload.catalog)) {
    return { catalog: [], installed_ids: [], high_risk_ids: [] }
  }
  const catalog = payload.catalog.filter(isRecord).map((row) => {
    const runtime = isRecord(row.runtime) ? row.runtime : {}
    return {
      id: asString(row.id),
      name: asString(row.name, asString(row.id)),
      description: asString(row.description),
      command: asString(row.command),
      args: asStringList(row.args),
      requires: asString(row.requires),
      risk_level: asString(row.risk_level, 'medium'),
      category: asString(row.category, 'general'),
      installed: asBoolean(row.installed),
      requires_confirm: asBoolean(row.requires_confirm),
      runtime_available: asBoolean(row.runtime_available),
      runtime: {
        requires: asString(runtime.requires, asString(row.requires)),
        available: asBoolean(runtime.available),
        path: asString(runtime.path),
        hint: asString(runtime.hint),
      },
    }
  })
  return {
    catalog,
    installed_ids: asStringList(payload.installed_ids),
    high_risk_ids: asStringList(payload.high_risk_ids),
  }
}

export function toImportSources(payload: unknown): ImportSource[] {
  if (!isRecord(payload) || !Array.isArray(payload.sources)) {
    return []
  }
  return payload.sources.filter(isRecord).map((row) => ({
    id: asString(row.id),
    label: asString(row.label, asString(row.id)),
    detected: asBoolean(row.detected),
    paths: asStringList(row.paths),
    count: typeof row.count === 'number' ? row.count : 0,
    items: Array.isArray(row.items)
      ? row.items.filter(isRecord).map((item) => ({
          id: asString(item.id),
          name: asString(item.name, asString(item.id)),
          command: asString(item.command),
          args: asStringList(item.args),
          source_id: asString(item.source_id),
          source_path: asString(item.source_path),
        }))
      : [],
  }))
}

export function toPresetCatalog(payload: unknown): PresetCatalogRecord {
  if (!isRecord(payload) || !Array.isArray(payload.presets)) {
    return { groups: [], presets: [] }
  }
  return {
    groups: Array.isArray(payload.groups)
      ? payload.groups.filter(isRecord).map((row) => ({
          id: asString(row.id),
          label: asString(row.label, asString(row.id)),
        }))
      : [],
    presets: payload.presets.filter(isRecord).map((row) => ({
      id: asString(row.id),
      name: asString(row.name, asString(row.id)),
      group: asString(row.group, 'custom'),
      protocol: asString(row.protocol, 'openai_compatible'),
      base_url: asString(row.base_url),
      models: asStringList(row.models),
      api_key_prefix: asString(row.api_key_prefix),
      docs_url: asString(row.docs_url),
      key_label: asString(row.key_label),
      local: asBoolean(row.local),
      notes: asString(row.notes),
      requires_url: asBoolean(row.requires_url),
      key_header: asString(row.key_header),
      variants: Array.isArray(row.variants)
        ? row.variants.filter(isRecord).map((variant) => ({
            id: asString(variant.id),
            label: asString(variant.label, asString(variant.id)),
            billing: asString(variant.billing, 'payg'),
            base_url: asString(variant.base_url),
            models: asStringList(variant.models),
            docs_url: asString(variant.docs_url),
            requires_url: asBoolean(variant.requires_url),
          }))
        : [],
    })),
  }
}

export async function fetchProviders(signal?: AbortSignal): Promise<ProviderRecord[]> {
  return toProviders(await getJson<unknown>('/providers', signal))
}

export async function fetchProviderPresets(signal?: AbortSignal): Promise<PresetCatalogRecord> {
  return toPresetCatalog(await getJson<unknown>('/providers/presets', signal))
}

export async function createProviderFromPreset(
  input: PresetCreateInput
): Promise<PresetCreateResult> {
  const payload = await postJson<unknown>('/providers/from-preset', input)
  if (!isRecord(payload) || !isRecord(payload.provider)) {
    throw new Error('from-preset 响应缺少 provider 字段')
  }
  const provider = toProviders([payload.provider])[0]
  if (provider === undefined) {
    throw new Error('from-preset 响应里的 provider 无法解析')
  }
  return { provider, test: toTestResult(payload.test) }
}

export async function testProvider(providerId: string): Promise<ProviderTestResult> {
  return toTestResult(await postJson<unknown>(`/providers/${encodeURIComponent(providerId)}/test`, {}))
}

export async function updateProvider(provider: ProviderRecord, enabled: boolean): Promise<ProviderRecord> {
  const payload = await apiRequest<unknown>({
    method: 'PUT',
    path: `/providers/${encodeURIComponent(provider.id)}`,
    body: {
      name: provider.name,
      type: provider.type,
      base_url: provider.base_url,
      default_model: provider.default_model,
      models: provider.models,
      enabled,
      timeout_s: provider.timeout_s,
    },
  })
  return toProviders([payload])[0] ?? { ...provider, enabled }
}

export async function fetchRoles(signal?: AbortSignal): Promise<RoleProfileRecord[]> {
  return toRoles(await getJson<unknown>('/roles', signal))
}

export async function fetchRoleRevisions(signal?: AbortSignal): Promise<RoleRevisions> {
  return toRevisions(await getJson<unknown>('/roles/revisions', signal))
}

export async function updateRole(role: RoleId, patch: RolePatch): Promise<RoleProfileRecord> {
  const payload = await apiRequest<unknown>({
    method: 'PUT',
    path: `/roles/${encodeURIComponent(role)}`,
    body: patch,
  })
  return toRoles([payload])[0]
}

export async function fetchTeamPresets(signal?: AbortSignal): Promise<TeamPresetRecord[]> {
  return toTeamPresets(await getJson<unknown>('/team-presets', signal))
}

export async function applyTeamPreset(presetId: string): Promise<void> {
  await postJson<unknown>(`/team-presets/${encodeURIComponent(presetId)}/apply`, {})
}

export async function fetchCatalog(signal?: AbortSignal): Promise<McpCatalogPayload> {
  return toCatalog(await getJson<unknown>('/mcp/catalog', signal))
}

export async function installCatalogEntry(entryId: string, confirm: boolean): Promise<void> {
  await postJson<unknown>(`/mcp/servers/${encodeURIComponent(entryId)}/install`, { confirm })
}

export async function fetchImportSources(signal?: AbortSignal): Promise<ImportSource[]> {
  return toImportSources(await getJson<unknown>('/import/sources', signal))
}

export async function applyImport(sourceId: string, itemIds: string[]): Promise<number> {
  const payload = await postJson<unknown>('/import/apply', { source_id: sourceId, item_ids: itemIds })
  return isRecord(payload) && typeof payload.count === 'number' ? payload.count : 0
}

// ---- 工具与密钥 / 账号与登录（od-09 / od-10）------------------------------

/** 目录条目：只有「怎么连」，不含密钥。 */
export interface SecretCatalogItem {
  id: string
  name: string
  category: string
  docs_url: string
  optional: boolean
  ref: string
  test_kind: string
  supported: boolean
  note: string
  /** 能力来源：直接 Key / 已付费订阅 / 本机 CLI 登录态。 */
  via: string
  /** 该来源用到的模型或产品名（图像条目据此归组）。 */
  provider_hint: string
}

/** 保险库状态：只有掩码与是否已配置，绝不返回明文。 */
export interface SecretStatusItem {
  id: string
  configured: boolean
  masked: string
}

export interface CliSourceEntry {
  name: string
  kind: string
  expires_at: string
}

export interface CliSourceRecord {
  source: string
  detected: boolean
  status: string
  entries: CliSourceEntry[]
}

export interface OAuthProviderRecord {
  provider: string
  label: string
  flow: string
  supported: boolean
  reason: string
}

export interface OAuthStatusRecord {
  provider: string
  label: string
  flow: string
  state: string
  supported: boolean
  provider_ready: boolean
}

export async function fetchSecretCatalog(signal?: AbortSignal): Promise<SecretCatalogItem[]> {
  const data = await getJson<{ items: SecretCatalogItem[] }>('/secrets/catalog', signal)
  return (data.items ?? []).map((item) => ({
    ...item,
    via: item.via || 'api_key',
    provider_hint: item.provider_hint ?? '',
  }))
}

export async function fetchSecrets(signal?: AbortSignal): Promise<SecretStatusItem[]> {
  const data = await getJson<{ items: SecretStatusItem[] }>('/secrets', signal)
  return data.items ?? []
}

export async function saveSecret(id: string, value: string): Promise<void> {
  await apiRequest<unknown>({ path: `/secrets/${encodeURIComponent(id)}`, method: 'PUT', body: { value } })
}

export async function testSecret(id: string): Promise<{ ok: boolean; latency_ms?: number; message?: string }> {
  const raw = await postJson<Record<string, unknown>>(`/secrets/${encodeURIComponent(id)}/test`, {})
  return {
    ok: Boolean(raw.ok),
    latency_ms: typeof raw.latency_ms === 'number' ? raw.latency_ms : undefined,
    message: typeof raw.message === 'string' ? raw.message : undefined,
  }
}

export async function fetchCliSources(signal?: AbortSignal): Promise<CliSourceRecord[]> {
  const data = await getJson<{ sources: CliSourceRecord[] }>('/secrets/import/cli', signal)
  return data.sources ?? []
}

export async function importCliSource(source: string): Promise<void> {
  await postJson<unknown>('/secrets/import/cli', { source, confirm: true })
}

export async function fetchOauthProviders(signal?: AbortSignal): Promise<OAuthProviderRecord[]> {
  return getJson<OAuthProviderRecord[]>('/oauth/providers', signal)
}

export async function fetchOauthStatus(provider: string, signal?: AbortSignal): Promise<OAuthStatusRecord> {
  return getJson<OAuthStatusRecord>(`/oauth/${encodeURIComponent(provider)}/status`, signal)
}
export interface OAuthStartRecord extends OAuthStatusRecord {
  user_code?: string
  verification_uri?: string
}

export async function startOauth(provider: string): Promise<OAuthStartRecord> {
  return postJson<OAuthStartRecord>(`/oauth/${encodeURIComponent(provider)}/start`, {})
}
