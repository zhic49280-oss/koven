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

export async function fetchProviders(signal?: AbortSignal): Promise<ProviderRecord[]> {
  return toProviders(await getJson<unknown>('/providers', signal))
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
