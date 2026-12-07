/**
 * 配置中心 REST 适配（P4-06）。
 *
 * 只做字段收窄与类型声明；所有请求经 `@/api/client` 统一鉴权与错误映射。
 * 安全边界：Provider 只接收 `has_key`，任何响应里都不存在 Key 明文。
 */

import { apiRequest, getBinary, getJson, postJson, putJson } from '@/api/client'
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
  /** Where the effective key comes from; '' when no key is available. */
  key_source?: 'vault' | 'env' | ''
  /** `.env` has this key name but it is not on the injection allowlist yet. */
  key_pending_allowlist?: boolean
  timeout_s: number
  /** 上次测试结果；旧后端或从未测试时为 null/缺省。 */
  last_test?: ProviderLastTest | null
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

/**
 * 上次连接测试的落盘结果（后端随 Provider 记录返回）。
 * `at` 是 ISO 时间；没有这个字段就是从未测试过，界面显示「未测试」。
 */
export interface ProviderLastTest {
  at: string
  latency_ms: number
  ok: boolean
  code: string
  model: string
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

/** 只认带 `at` 的完整记录；缺字段按「没测过」处理，不用 0 冒充结果。 */
export function toLastTest(value: unknown): ProviderLastTest | null {
  if (!isRecord(value)) {
    return null
  }
  const at = asString(value.at)
  if (at === '') {
    return null
  }
  return {
    at,
    latency_ms: typeof value.latency_ms === 'number' ? value.latency_ms : 0,
    ok: value.ok === true,
    code: asString(value.code),
    model: asString(value.model),
  }
}

function toKeySource(value: unknown): 'vault' | 'env' | '' {
  return value === 'vault' || value === 'env' ? value : ''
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
    key_source: toKeySource(row.key_source),
    key_pending_allowlist: asBoolean(row.key_pending_allowlist),
    timeout_s: typeof row.timeout_s === 'number' ? row.timeout_s : 120,
    last_test: toLastTest(row.last_test),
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

export async function saveProviderKey(provider: ProviderRecord, apiKey: string): Promise<ProviderRecord> {
  const payload = await apiRequest<unknown>({
    method: 'PUT',
    path: `/providers/${encodeURIComponent(provider.id)}`,
    body: {
      name: provider.name,
      type: provider.type,
      base_url: provider.base_url,
      default_model: provider.default_model,
      models: provider.models,
      enabled: provider.enabled,
      timeout_s: provider.timeout_s,
      api_key: apiKey.trim(),
    },
  })
  return toProviders([payload])[0] ?? provider
}

export async function clearProviderKey(providerId: string): Promise<void> {
  await apiRequest<unknown>({
    method: 'DELETE',
    path: `/providers/${encodeURIComponent(providerId)}/key`,
  })
}

export async function fetchProviderModels(providerId: string): Promise<string[]> {
  const payload = await getJson<unknown>(`/providers/${encodeURIComponent(providerId)}/models`)
  if (!isRecord(payload) || !Array.isArray(payload.models)) {
    return []
  }
  return payload.models.filter((item): item is string => typeof item === 'string')
}

export async function saveProviderModels(
  provider: ProviderRecord,
  models: string[]
): Promise<ProviderRecord> {
  const payload = await apiRequest<unknown>({
    method: 'PUT',
    path: `/providers/${encodeURIComponent(provider.id)}`,
    body: {
      name: provider.name,
      type: provider.type,
      base_url: provider.base_url,
      default_model: models.includes(provider.default_model) ? provider.default_model : models[0] ?? '',
      models,
      enabled: provider.enabled,
      timeout_s: provider.timeout_s,
    },
  })
  return toProviders([payload])[0] ?? provider
}

export async function deleteProvider(providerId: string): Promise<void> {
  await apiRequest<unknown>({
    method: 'DELETE',
    path: `/providers/${encodeURIComponent(providerId)}`,
  })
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
  /** 服务能力：search / extract / image / subscription；目录不确定时为空数组。 */
  capabilities: string[]
  note: string
  /** 能力来源：直接 Key / 已付费订阅 / 本机 CLI 登录态。 */
  via: string
  /** 该来源用到的模型或产品名（图像条目据此归组）。 */
  provider_hint: string
}

/** 保险库状态：只有掩码、是否已配置与静态能力，绝不返回明文。 */
export interface SecretStatusItem {
  id: string
  configured: boolean
  masked: string
  /** 目录里的静态能力（search / extract / image / subscription），界面直接展示。 */
  capabilities: string[]
}

export interface CliSourceEntry {
  name: string
  kind: string
  expires_at: string
  /** Vault ref the token will be written to; never the value itself. */
  ref?: string
  secret_id?: string
}

/**
 * `GET /secrets/import/cli` 的一个来源。字段与后端 `CliSource.to_dict()` 一一对应：
 * 文案（`how_to` / `group_label` / `action_label`）由后端给，界面不自己拼。
 */
export interface CliSourceRecord {
  source: string
  label: string
  kind?: string
  detected: boolean
  status: string
  entries: CliSourceEntry[]
  /** 该来源的条款/费用风险；界面必须在读取前展示（B-D7）。 */
  risk_note: string
  /** 事实型一句话：怎么让官方 CLI 完成登录（如 `codex login`）。 */
  how_to: string
  group: string
  group_label: string
  action_label: string
  action_label_logged_in: string
  /** 官方没有可复用令牌路径时为 false：只展示原因，不给读取按钮。 */
  supported: boolean
  unsupported_reason: string
}

/** `/secrets/import/cli` 的读边界：sources + 全局 risk_note，不含凭据本体。 */
export interface CliSourcesRecord {
  sources: CliSourceRecord[]
  riskNote: string
  group: string
  groupLabel: string
  actionLabel: string
  actionLabelLoggedIn: string
}

export interface OAuthProviderRecord {
  provider: string
  label: string
  flow: string
  supported: boolean
  reason: string
  /** 订阅登录的条款/费用风险；界面必须在勾选确认前展示（B-D7）。 */
  risk_note: string
}

/**
 * `GET /providers/catalog` 的一项：后端唯一的提供方目录。
 *
 * `surface` 决定它出现在设置页哪一栏（入口归属），`auth_kind` 只说明怎么认证。
 * 例：OpenRouter 的 `auth_kind` 是 `oauth`，`surface` 却是 `api_key`——它换回来的是
 * 普通 Key，不是订阅额度。界面只按 `surface` 分组，不按 `auth_kind` 猜。
 */
export interface ProviderCatalogEntry {
  id: string
  label: string
  /** 已打包的品牌图 id（`assets/providers/<logo_id>.*`）；界面直接用，不再自建映射。 */
  logo_id: string
  auth_kind: string
  surface: string
  oauth_provider: string
  cli_source: string
  preset_id: string
  /** false = 官方不支持第三方接入：不进任何可操作列表。 */
  supported: boolean
  how_to: string
}

/** 逐字段收窄 `/providers/catalog`；`id` 为空的条目丢弃（没有 id 无法渲染也无法操作）。 */
export function toProviderCatalog(payload: unknown): ProviderCatalogEntry[] {
  if (!Array.isArray(payload)) {
    return []
  }
  return payload
    .filter(isRecord)
    .map((row) => ({
      id: asString(row.id),
      label: asString(row.label),
      logo_id: asString(row.logo_id),
      auth_kind: asString(row.auth_kind),
      surface: asString(row.surface, 'api_key'),
      oauth_provider: asString(row.oauth_provider),
      cli_source: asString(row.cli_source),
      preset_id: asString(row.preset_id),
      // Missing `supported` is treated as supported: older backends omit the field.
      supported: row.supported === undefined ? true : asBoolean(row.supported),
      how_to: asString(row.how_to),
    }))
    .filter((entry) => entry.id !== '')
}

export async function fetchProviderCatalog(signal?: AbortSignal): Promise<ProviderCatalogEntry[]> {
  return toProviderCatalog(await getJson<unknown>('/providers/catalog', signal))
}

/**
 * `GET /oauth/{provider}/status` 的真实响应字段（与 `OAuthStatusOut` 对齐）。
 * 设备码流程只在这里拿到倒计时/轮询节奏/失败原因；缺字段时保持 `undefined`，
 * 界面不补默认值、不假装成功。
 */
export interface OAuthStatusRecord {
  provider: string
  label: string
  flow: string
  state: string
  supported: boolean
  provider_ready: boolean
  user_code?: string
  verification_uri?: string
  verification_uri_complete?: string
  expires_in?: number
  interval?: number
  error_code?: string
  message?: string
  client_id?: string
  reason?: string
  browser_opened?: boolean
}

export async function fetchSecretCatalog(signal?: AbortSignal): Promise<SecretCatalogItem[]> {
  const data = await getJson<{ items: SecretCatalogItem[] }>('/secrets/catalog', signal)
  return (data.items ?? []).map((item) => ({
    ...item,
    via: item.via || 'api_key',
    provider_hint: item.provider_hint ?? '',
    capabilities: Array.isArray(item.capabilities)
      ? item.capabilities.filter((capability): capability is string => typeof capability === 'string')
      : [],
  }))
}

/**
 * `/secrets` 的读边界：只保留 id / configured / masked。
 * 即使后端将来多回一个 `value` 字段，明文也不会进入渲染层。
 */
export function toSecretStatuses(payload: unknown): SecretStatusItem[] {
  if (!isRecord(payload) || !Array.isArray(payload.items)) {
    return []
  }
  return payload.items.filter(isRecord).map((row) => ({
    id: asString(row.id),
    configured: asBoolean(row.configured),
    masked: asString(row.masked),
    // Older backends omit capabilities: an empty list means "not declared", never
    // a guessed capability.
    capabilities: asStringList(row.capabilities),
  }))
}

export async function fetchSecrets(signal?: AbortSignal): Promise<SecretStatusItem[]> {
  return toSecretStatuses(await getJson<unknown>('/secrets', signal))
}

export async function saveSecret(id: string, value: string): Promise<void> {
  await apiRequest<unknown>({ path: `/secrets/${encodeURIComponent(id)}`, method: 'PUT', body: { value } })
}

export interface SecretTestResult {
  ok: boolean
  supported: boolean
  latency_ms?: number
  status_code?: number
  error_code?: string
  message?: string
}

export async function testSecret(id: string): Promise<SecretTestResult> {
  const raw = await postJson<Record<string, unknown>>(`/secrets/${encodeURIComponent(id)}/test`, {})
  return {
    ok: Boolean(raw.ok),
    supported: raw.supported !== false,
    latency_ms: typeof raw.latency_ms === 'number' ? raw.latency_ms : undefined,
    status_code: typeof raw.status_code === 'number' ? raw.status_code : undefined,
    error_code: typeof raw.error_code === 'string' ? raw.error_code : undefined,
    message: typeof raw.message === 'string' ? raw.message : undefined,
  }
}

/** 逐字段收窄 `/secrets/import/cli`；凭据本体不在响应里，这里也不接受。 */
export function toCliSources(payload: unknown): CliSourcesRecord {
  if (!isRecord(payload) || !Array.isArray(payload.sources)) {
    return {
      sources: [],
      riskNote: '',
      group: '',
      groupLabel: '',
      actionLabel: '',
      actionLabelLoggedIn: '',
    }
  }
  return {
    sources: payload.sources.filter(isRecord).map((row) => ({
      source: asString(row.source),
      label: asString(row.label),
      kind: asString(row.kind),
      detected: asBoolean(row.detected),
      status: asString(row.status, 'missing'),
      entries: Array.isArray(row.entries)
        ? row.entries.filter(isRecord).map((entry) => ({
            name: asString(entry.name),
            kind: asString(entry.kind),
            expires_at: asString(entry.expires_at),
            ref: asString(entry.ref),
            secret_id: asString(entry.secret_id),
          }))
        : [],
      risk_note: asString(row.risk_note),
      how_to: asString(row.how_to),
      group: asString(row.group),
      group_label: asString(row.group_label),
      action_label: asString(row.action_label),
      action_label_logged_in: asString(row.action_label_logged_in),
      // Older backends omit `supported`; a source without it is treated as readable.
      supported: row.supported === undefined ? true : asBoolean(row.supported),
      unsupported_reason: asString(row.unsupported_reason),
    })),
    riskNote: asString(payload.risk_note),
    group: asString(payload.group),
    groupLabel: asString(payload.group_label),
    actionLabel: asString(payload.action_label),
    actionLabelLoggedIn: asString(payload.action_label_logged_in),
  }
}

export async function fetchCliSources(signal?: AbortSignal): Promise<CliSourcesRecord> {
  return toCliSources(await getJson<unknown>('/secrets/import/cli', signal))
}

/** 必须显式 ``confirm``：未勾选风险确认时后端会拒绝写入（B-D7）。 */
export async function importCliSource(source: string, confirm: boolean): Promise<void> {
  await postJson<unknown>('/secrets/import/cli', { source, confirm })
}

/** 目录里的 risk_note 是启用前展示的唯一来源；缺字段按空串处理，不臆造。 */
export function toOAuthProviders(payload: unknown): OAuthProviderRecord[] {
  if (!Array.isArray(payload)) {
    return []
  }
  return payload.filter(isRecord).map((row) => ({
    provider: asString(row.provider),
    label: asString(row.label),
    flow: asString(row.flow, 'unsupported'),
    supported: asBoolean(row.supported),
    reason: asString(row.reason),
    risk_note: asString(row.risk_note),
  }))
}

export async function fetchOauthProviders(signal?: AbortSignal): Promise<OAuthProviderRecord[]> {
  return toOAuthProviders(await getJson<unknown>('/oauth/providers', signal))
}

export async function fetchOauthStatus(provider: string, signal?: AbortSignal): Promise<OAuthStatusRecord> {
  return getJson<OAuthStatusRecord>(`/oauth/${encodeURIComponent(provider)}/status`, signal)
}
export interface OAuthStartRecord extends OAuthStatusRecord {
  user_code?: string
  verification_uri?: string
  /** Device flow may prefill the code; open this when present. */
  verification_uri_complete?: string
  /** Backend opened the system browser for the loopback flow. */
  browser_opened?: boolean
  authorization_url?: string
  redirect_uri?: string
  callback_state?: string
}

/** 显式 ``acceptRisk``：未勾选确认时后端直接 400 OAUTH_RISK_UNCONFIRMED。 */
export async function startOauth(provider: string, acceptRisk: boolean): Promise<OAuthStartRecord> {
  return postJson<OAuthStartRecord>(`/oauth/${encodeURIComponent(provider)}/start`, {
    accept_risk: acceptRisk,
  })
}

// ---- 家目录结构（数据目录展示与一键打开）----------------------------------

/** 允许一键打开的目录（与后端 `/system/open-dir` 的白名单一一对应）。 */
export type SystemDirKey = 'config' | 'skills' | 'logs' | 'db' | 'home'

/** `GET /system/paths`：用户可见的目录清单；`seeded` 是本次补种的文件名。 */
export interface SystemPathsRecord {
  home: string
  config_dir: string
  skills_dir: string
  logs_dir: string
  db_dir: string
  seeded: string[]
}

/** 只收窄字段，不臆造路径：缺字段就是空串，界面自行显示占位。 */
export function toSystemPaths(payload: unknown): SystemPathsRecord {
  if (!isRecord(payload)) {
    return { home: '', config_dir: '', skills_dir: '', logs_dir: '', db_dir: '', seeded: [] }
  }
  return {
    home: asString(payload.home),
    config_dir: asString(payload.config_dir),
    skills_dir: asString(payload.skills_dir),
    logs_dir: asString(payload.logs_dir),
    db_dir: asString(payload.db_dir),
    seeded: asStringList(payload.seeded),
  }
}

export async function fetchSystemPaths(signal?: AbortSignal): Promise<SystemPathsRecord> {
  return toSystemPaths(await getJson<unknown>('/system/paths', signal))
}

/**
 * 交给系统资源管理器打开目录。
 *
 * `which` 由类型收窄到白名单，不接受任意路径；后端仍会再校验一次。
 * 失败时后端返回非 2xx，`apiRequest` 会抛 `ApiError`（OPEN_FAILED 等）。
 */
export async function openSystemDir(which: SystemDirKey): Promise<void> {
  await postJson<unknown>('/system/open-dir', { which })
}

// ---- 诊断包（B-B4）--------------------------------------------------------

/** 本机生成的诊断 zip；`filename` 来自后端 Content-Disposition。 */
export interface DiagnosticsArchive {
  bytes: Uint8Array
  filename: string
}

/** `GET /diagnostics/export`：后端只读收集并回传 zip，不触发任何联网上报。 */
export async function fetchDiagnosticsArchive(signal?: AbortSignal): Promise<DiagnosticsArchive> {
  return getBinary('/diagnostics/export', 'koven-diagnostics.zip', signal)
}

// ---- config.yaml 真实读写（GET/PUT /system/config）------------------------
//
// 后端只返回白名单键在文件里的实际值，缺失即 `null`；前端不得用代码默认值
// 冒充。写接口一次只接受一个键，非法值返回 422 且 `detail.field` 为点路径。

/**
 * 白名单配置项的值；`null` 表示 config.yaml 里没有这一项。
 *
 * `string[]` 只用于列表键（`tools.disabled` / `plugins.enabled`）：文件里就是
 * 字符串数组，空数组表示「显式清空」，与缺失（`null`）不是同一件事。
 */
export type SystemConfigValue = string | number | boolean | string[] | null

export interface SystemConfigRecord {
  config_file: string
  exists: boolean
  /** 键 → 文件实际值；只含后端 `writable_keys` 里的键。 */
  values: Record<string, SystemConfigValue>
  writable_keys: string[]
  /** 写入局限说明（重排丢失注释、无环境变量覆盖等），原样展示。 */
  limits: string[]
}

export interface SystemConfigWriteRecord {
  ok: boolean
  key: string
  value: SystemConfigValue
  config_file: string
  backup: string | null
  limits: string[]
}

function asConfigValue(value: unknown): SystemConfigValue {
  if (typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean') {
    return value
  }
  // 列表键在文件里是字符串数组；非字符串项丢弃（后端也按此语义忽略）。
  // 其它形状解析不了就按「未设置」处理，不猜默认值。
  if (Array.isArray(value)) {
    return value.filter((item): item is string => typeof item === 'string')
  }
  return null
}

export function toSystemConfig(payload: unknown): SystemConfigRecord {
  if (!isRecord(payload)) {
    return { config_file: '', exists: false, values: {}, writable_keys: [], limits: [] }
  }
  const values: Record<string, SystemConfigValue> = {}
  if (isRecord(payload.values)) {
    for (const [key, value] of Object.entries(payload.values)) {
      values[key] = asConfigValue(value)
    }
  }
  return {
    config_file: asString(payload.config_file),
    exists: asBoolean(payload.exists),
    values,
    writable_keys: asStringList(payload.writable_keys),
    limits: asStringList(payload.limits),
  }
}

export async function fetchSystemConfig(signal?: AbortSignal): Promise<SystemConfigRecord> {
  return toSystemConfig(await getJson<unknown>('/system/config', signal))
}

/**
 * 写入单个白名单键。
 *
 * 失败一律由 `apiRequest` 抛 `ApiError`：422 的 `details.field` 是点路径，
 * 403（密钥类）/400（非白名单）也有各自的 code，调用方必须展示而不是吞掉。
 */
export async function putSystemConfig(
  key: string,
  value: SystemConfigValue
): Promise<SystemConfigWriteRecord> {
  const payload = await apiRequest<unknown>({
    method: 'PUT',
    path: '/system/config',
    body: { key, value },
  })
  if (!isRecord(payload)) {
    throw new Error('system/config 响应不是对象')
  }
  return {
    ok: asBoolean(payload.ok),
    key: asString(payload.key, key),
    value: asConfigValue(payload.value),
    config_file: asString(payload.config_file),
    backup: typeof payload.backup === 'string' ? payload.backup : null,
    limits: asStringList(payload.limits),
  }
}

// ---- 搜索来源（B-D4 / B-D5）----------------------------------------------
//
// `GET /search/providers` 只回四家的配置状态与主用源，不含密钥；`PUT
// /search/provider` 是唯一允许切换主源的入口，未配置 Key 的来源后端会 400
// `SEARCH_SOURCE_NOT_CONFIGURED`，前端必须禁用按钮而不是先乐观切换。

export interface SearchSourceRecord {
  id: string
  name: string
  priority: number
  secret_ref: string
  requires_key: boolean
  configured: boolean
  available: boolean
  selected: boolean
  docs_url: string
  note: string
  /** 真实执行器能力：所有源都有 search，只有抓取引擎才有 extract。 */
  capabilities: string[]
}

export interface SearchSourcesState {
  providers: SearchSourceRecord[]
  /** 当前主用源 id；没有可用的已配置来源时为空串。 */
  selected: string
  /** 真实回退顺序（只含已配置来源）。 */
  chain: string[]
}

export interface SearchProbeRecord {
  source_id: string
  ok: boolean
  latency_ms: number
  status_code: number | null
  error_code: string
  message: string
  result_count: number
  had_key: boolean
}

function toSearchSource(row: Record<string, unknown>): SearchSourceRecord {
  return {
    id: asString(row.id),
    name: asString(row.name, asString(row.id)),
    priority: typeof row.priority === 'number' ? row.priority : 0,
    secret_ref: asString(row.secret_ref),
    requires_key: row.requires_key !== false,
    configured: asBoolean(row.configured),
    available: asBoolean(row.available),
    selected: asBoolean(row.selected),
    docs_url: asString(row.docs_url),
    note: asString(row.note),
    capabilities: asStringList(row.capabilities),
  }
}

export function toSearchSources(payload: unknown): SearchSourcesState {
  if (!isRecord(payload) || !Array.isArray(payload.providers)) {
    return { providers: [], selected: '', chain: [] }
  }
  return {
    providers: payload.providers.filter(isRecord).map(toSearchSource),
    selected: asString(payload.selected),
    chain: asStringList(payload.chain),
  }
}

export async function fetchSearchSources(signal?: AbortSignal): Promise<SearchSourcesState> {
  return toSearchSources(await getJson<unknown>('/search/providers', signal))
}

/** 切换主用搜索源；返回切换后的真实状态（失败按 `ApiError` 抛给调用方）。 */
export async function selectSearchSource(id: string): Promise<SearchSourcesState> {
  return toSearchSources(
    await apiRequest<unknown>({ method: 'PUT', path: '/search/provider', body: { id } })
  )
}

/** 对单个来源发真实探测；失败也是 200，用 `ok/error_code` 表达。 */
export async function probeSearchSource(id: string): Promise<SearchProbeRecord> {
  const raw = await postJson<Record<string, unknown>>('/search/test', { source_id: id })
  return {
    source_id: asString(raw.source_id, id),
    ok: asBoolean(raw.ok),
    latency_ms: typeof raw.latency_ms === 'number' ? raw.latency_ms : 0,
    status_code: typeof raw.status_code === 'number' ? raw.status_code : null,
    error_code: asString(raw.error_code),
    message: asString(raw.message),
    result_count: typeof raw.result_count === 'number' ? raw.result_count : 0,
    had_key: asBoolean(raw.had_key),
  }
}

/** One stage in the real fallback trace returned by `POST /search`. */
export interface SearchAttemptRecord {
  source: string
  ok: boolean
  /** Result count; `null` when the backend omitted it (never assume 0). */
  count: number | null
  latency_ms: number | null
  status: string
  error_code: string
}

/** A source that actually failed during the run. */
export interface SearchFailureRecord {
  source: string
  code: string
  message: string
  status_code: number | null
  latency_ms: number | null
}

/** A source that was never called because it is disabled or has no key. */
export interface SearchSkipRecord {
  source: string
  reason: string
}

/**
 * `POST /search` response narrowed to the trace fields the UI renders.
 *
 * `source` is the source that really returned the results; `attempt_details`
 * carries one row per fallback stage. Unknown/missing fields stay empty or
 * `null` so the UI can say "unknown" instead of inventing numbers.
 */
export interface SearchOutcomeRecord {
  query: string
  source: string
  degraded: boolean
  attempts: string[]
  attempt_details: SearchAttemptRecord[]
  failures: SearchFailureRecord[]
  skipped: SearchSkipRecord[]
  result_count: number | null
}

function toSearchAttempt(row: Record<string, unknown>): SearchAttemptRecord {
  return {
    source: asString(row.source),
    ok: asBoolean(row.ok),
    count: typeof row.count === 'number' ? row.count : null,
    latency_ms: typeof row.latency_ms === 'number' ? row.latency_ms : null,
    status: asString(row.status),
    error_code: asString(row.error_code),
  }
}

function toSearchFailure(row: Record<string, unknown>): SearchFailureRecord {
  return {
    source: asString(row.source),
    code: asString(row.code),
    message: asString(row.message),
    status_code: typeof row.status_code === 'number' ? row.status_code : null,
    latency_ms: typeof row.latency_ms === 'number' ? row.latency_ms : null,
  }
}

function toSearchSkip(row: Record<string, unknown>): SearchSkipRecord {
  return { source: asString(row.source), reason: asString(row.reason) }
}

/** Narrow the search response; a non-object payload is a contract error. */
export function toSearchOutcome(payload: unknown): SearchOutcomeRecord {
  if (!isRecord(payload)) {
    throw new Error('INVALID_SEARCH_RESPONSE')
  }
  const results = Array.isArray(payload.results) ? payload.results : null
  return {
    query: asString(payload.query),
    // `used_source` is the explicit "who really returned this" field; `source`
    // is kept as a fallback for older payloads.
    source: asString(payload.used_source) || asString(payload.source),
    degraded: asBoolean(payload.degraded),
    attempts: asStringList(payload.attempts),
    attempt_details: Array.isArray(payload.attempt_details)
      ? payload.attempt_details.filter(isRecord).map(toSearchAttempt)
      : [],
    failures: Array.isArray(payload.failures)
      ? payload.failures.filter(isRecord).map(toSearchFailure)
      : [],
    skipped: Array.isArray(payload.skipped) ? payload.skipped.filter(isRecord).map(toSearchSkip) : [],
    result_count: results !== null
      ? results.length
      : typeof payload.result_count === 'number'
        ? payload.result_count
        : null,
  }
}

/** Run a real search and return its trace; HTTP errors are thrown to the caller. */
export async function runWebSearch(query: string): Promise<SearchOutcomeRecord> {
  return toSearchOutcome(await postJson<unknown>('/search', { query: query.trim() }))
}

// ---- 扩展中心：内置能力 / MCP / 技能 / 插件 ------------------------------
//
// `GET /capabilities` 是四个二级页签的统一数据源；技能与插件操作各自走
// `/skills`、`/plugins`，MCP 启停复用 `/mcp/servers/{id}`。所有返回值都先
// 收窄再交给界面，缺字段一律用空值兜底，避免后端演进时整页崩掉。

/** 一个内置能力：`disableable=false` 表示核心能力，开关必须置灰。 */
export interface BuiltinCapabilityRecord {
  id: string
  name: string
  tools: string[]
  enabled: boolean
  disableable: boolean
  risk: string
  /** 运行时是否真的可用；后端缺字段时按可用处理，避免旧版本整页报警。 */
  available: boolean
  degraded: boolean
  /** 降级原因（归一化字段）：新后端的 `reason` 优先，旧字段 `degraded_reason` 兜底。 */
  reason: string
  /**
   * 降级码（稳定枚举）：前端优先按它查 i18n，避免英文界面直接显示后端中文 reason。
   * 未降级或旧后端时为 `''`；查不到对应文案时回退 `reason`。
   */
  code: string
  /** 本次探测命中的全部降级码，`code` 是主因（第一项）；旧后端为空数组。 */
  codes: string[]
  /** 旧后端字段名，保留只为兼容；值恒等于 `reason`，界面请读 `reason`。 */
  degraded_reason: string
}

/** MCP 条目：目录项带 `runtime`，手动安装的自定义项通常为 `null`。 */
export interface CapabilityMcpRecord {
  id: string
  name: string
  description: string
  command: string
  args: string[]
  requires: string
  risk_level: string
  category: string
  installed: boolean
  enabled: boolean
  requires_confirm: boolean
  runtime_available: boolean | null
  runtime: { requires: string; available: boolean; path: string; hint: string } | null
  custom: boolean
  cwd: string
  source: string
}

/** 技能条目：用户技能、内置角色技能与插件技能共用这一形状。 */
export interface CapabilitySkillRecord {
  id: string
  name: string
  description: string
  roles: string[]
  stages: string[]
  source: string
  chars: number
  enabled: boolean
  valid: boolean
  error: { code: string; message: string; hint: string } | null
  path: string
}

/** 已安装插件：非法清单也会返回，界面需要展示 `error` 而不是假装正常。 */
export interface CapabilityPluginRecord {
  id: string
  name: string
  version: string
  description: string
  author: string
  enabled: boolean
  valid: boolean
  error: { code: string; message: string; hint: string } | null
  path: string
  skills: string[]
  prompts: string[]
  mcp_count: number
}

export interface CapabilitiesRecord {
  builtin: BuiltinCapabilityRecord[]
  mcp: CapabilityMcpRecord[]
  skills: CapabilitySkillRecord[]
  plugins: CapabilityPluginRecord[]
}

/** `/mcp/servers` 的启停状态：目录聚合接口不带 `enabled`，这里按 id 合并。 */
export interface McpServerStateRecord {
  id: string
  name: string
  description: string
  command: string
  args: string[]
  cwd: string
  enabled: boolean
  risk_level: string
  source: string
  catalog_id: string
}

function asNullableBoolean(value: unknown): boolean | null {
  return typeof value === 'boolean' ? value : null
}

function toBuiltinCapability(row: Record<string, unknown>): BuiltinCapabilityRecord {
  const rawDegraded = row.degraded
  // 后端可能用布尔，也可能直接给一段原因字符串；两种都认。
  const degradedFlag =
    rawDegraded === true || (typeof rawDegraded === 'string' && rawDegraded !== '' && rawDegraded !== 'false')
  // `available` 只在明确为 false 时才算不可用；缺字段按可用处理。
  const explicitAvailable = typeof row.available === 'boolean' ? row.available : null
  const available = explicitAvailable !== false
  // 新后端返回 `reason`，旧前端读的是 `degraded_reason`；两者都接受，`reason` 优先。
  const reason =
    asString(row.reason) ||
    asString(row.degraded_reason) ||
    (typeof rawDegraded === 'string' && rawDegraded !== 'false' ? rawDegraded : '')
  // `available` 是权威字段：明确为 true 时绝不报警（computer_use 探测通过后必须安静）；
  // 明确为 false 即降级；旧后端没有该字段时才退回 `degraded`。
  const degraded = explicitAvailable === null ? degradedFlag : !explicitAvailable
  // 降级码是稳定枚举：`code` 为主因，`codes` 为全部命中；旧后端没有则留空。
  const code = asString(row.code)
  const codes = asStringList(row.codes)
  return {
    id: asString(row.id),
    name: asString(row.name, asString(row.id)),
    tools: asStringList(row.tools),
    enabled: row.enabled !== false,
    disableable: row.disableable === true,
    risk: asString(row.risk),
    available,
    degraded,
    reason,
    code,
    // 旧后端只有单值 `code` 时也当作全部命中，界面逻辑只需读 `codes`。
    codes: codes.length > 0 ? codes : code !== '' ? [code] : [],
    degraded_reason: reason,
  }
}

export function toBuiltinCapabilities(payload: unknown): BuiltinCapabilityRecord[] {
  return Array.isArray(payload) ? payload.filter(isRecord).map(toBuiltinCapability) : []
}

function parseMcpEntry(row: Record<string, unknown>): CapabilityMcpRecord {
  const runtime = isRecord(row.runtime) ? row.runtime : null
  const installed = row.installed === true
  return {
    id: asString(row.id),
    name: asString(row.name, asString(row.id)),
    description: asString(row.description),
    command: asString(row.command),
    args: asStringList(row.args),
    requires: asString(row.requires, runtime === null ? '' : asString(runtime.requires)),
    risk_level: asString(row.risk_level, 'medium'),
    category: asString(row.category, 'general'),
    installed,
    // 目录接口不返回 enabled：已安装视为启用，最终由 /mcp/servers 校正。
    enabled: installed ? row.enabled !== false : row.enabled === true,
    requires_confirm: row.requires_confirm === true || asString(row.risk_level) === 'high',
    runtime_available: asNullableBoolean(row.runtime_available) ?? (runtime === null ? null : runtime.available === true),
    runtime:
      runtime === null
        ? null
        : {
            requires: asString(runtime.requires, asString(row.requires)),
            available: runtime.available === true,
            path: asString(runtime.path),
            hint: asString(runtime.hint),
          },
    custom: row.custom === true,
    cwd: asString(row.cwd),
    source: asString(row.source),
  }
}

export function toCapabilityMcp(payload: unknown): CapabilityMcpRecord[] {
  return Array.isArray(payload) ? payload.filter(isRecord).map(parseMcpEntry) : []
}

export function toCapabilitySkills(payload: unknown): CapabilitySkillRecord[] {
  if (!Array.isArray(payload)) {
    return []
  }
  return payload.filter(isRecord).map((row) => {
    const error = isRecord(row.error) ? row.error : null
    return {
      id: asString(row.id),
      name: asString(row.name, asString(row.id)),
      description: asString(row.description),
      roles: asStringList(row.roles),
      stages: asStringList(row.stages),
      source: asString(row.source, 'user'),
      chars: typeof row.chars === 'number' ? row.chars : 0,
      enabled: row.enabled !== false,
      valid: row.valid !== false,
      error:
        error === null
          ? null
          : {
              code: asString(error.code, 'SKILL_INVALID'),
              message: asString(error.message, '技能配置无法读取'),
              hint: asString(error.hint),
            },
      path: asString(row.path),
    }
  })
}

export function toCapabilityPlugins(payload: unknown): CapabilityPluginRecord[] {
  if (!Array.isArray(payload)) {
    return []
  }
  return payload.filter(isRecord).map((row) => {
    const error = isRecord(row.error) ? row.error : null
    return {
      id: asString(row.id),
      name: asString(row.name, asString(row.id)),
      version: asString(row.version),
      description: asString(row.description),
      author: asString(row.author),
      enabled: row.enabled === true,
      valid: row.valid !== false,
      error:
        error === null
          ? null
          : {
              code: asString(error.code, 'PLUGIN_INVALID'),
              message: asString(error.message, '插件清单无法读取'),
              hint: asString(error.hint),
            },
      path: asString(row.path),
      skills: asStringList(row.skills),
      prompts: asStringList(row.prompts),
      mcp_count: typeof row.mcp_count === 'number' ? row.mcp_count : 0,
    }
  })
}

export function toCapabilities(payload: unknown): CapabilitiesRecord {
  if (!isRecord(payload)) {
    return { builtin: [], mcp: [], skills: [], plugins: [] }
  }
  return {
    builtin: toBuiltinCapabilities(payload.builtin),
    mcp: toCapabilityMcp(payload.mcp),
    skills: toCapabilitySkills(payload.skills),
    plugins: toCapabilityPlugins(payload.plugins),
  }
}

export function toMcpServerStates(payload: unknown): McpServerStateRecord[] {
  const rows = isRecord(payload) && Array.isArray(payload.servers) ? payload.servers : []
  return rows.filter(isRecord).map((row) => ({
    id: asString(row.id),
    name: asString(row.name, asString(row.id)),
    description: asString(row.description),
    command: asString(row.command),
    args: asStringList(row.args),
    cwd: asString(row.cwd),
    enabled: row.enabled !== false,
    risk_level: asString(row.risk_level, 'medium'),
    source: asString(row.source),
    catalog_id: asString(row.catalog_id),
  }))
}

/** 把 `/mcp/servers` 的真实启停状态按 id 合并进 `capabilities.mcp`。 */
export function mergeMcpServerStates(
  entries: readonly CapabilityMcpRecord[],
  states: readonly McpServerStateRecord[]
): CapabilityMcpRecord[] {
  const byId = new Map(states.map((state) => [state.id, state]))
  return entries.map((entry) => {
    const state = byId.get(entry.id)
    if (state === undefined) {
      return entry
    }
    return {
      ...entry,
      name: entry.name || state.name,
      description: entry.description || state.description,
      command: entry.command || state.command,
      args: entry.args.length > 0 ? entry.args : state.args,
      cwd: entry.cwd || state.cwd,
      enabled: state.enabled,
      installed: true,
    }
  })
}

export async function fetchCapabilities(signal?: AbortSignal): Promise<CapabilitiesRecord> {
  const payload = toCapabilities(await getJson<unknown>('/capabilities', signal))
  try {
    const states = toMcpServerStates(await getJson<unknown>('/mcp/servers', signal))
    return { ...payload, mcp: mergeMcpServerStates(payload.mcp, states) }
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') {
      throw error
    }
    // 状态接口失败就退回聚合结果本身的 `installed`，不影响页面渲染。
    return payload
  }
}

/** 技能 id 可能带斜杠（`builtin/backend/xxx`），逐段编码但保留分隔符。 */
function skillPath(id: string): string {
  return id.split('/').map(encodeURIComponent).join('/')
}

export async function createUserSkill(name: string, content: string): Promise<void> {
  await postJson<unknown>('/skills', { name, content })
}

export async function deleteUserSkill(skillId: string): Promise<void> {
  await apiRequest<unknown>({ method: 'DELETE', path: `/skills/${skillPath(skillId)}` })
}

export async function setSkillEnabled(skillId: string, enabled: boolean): Promise<void> {
  await postJson<unknown>(`/skills/${skillPath(skillId)}/${enabled ? 'enable' : 'disable'}`, {})
}

/** 复用 `/system/open-dir` 的技能目录白名单项。 */
export async function openSkillsFolder(): Promise<void> {
  await postJson<unknown>('/system/open-dir', { which: 'skills' })
}

/** 启停 MCP Server；返回服务端确认后的状态（失败会抛 ApiError）。 */
export async function setMcpServerEnabled(
  entry: CapabilityMcpRecord,
  enabled: boolean
): Promise<boolean> {
  const payload = await apiRequest<unknown>({
    method: 'PUT',
    path: `/mcp/servers/${encodeURIComponent(entry.id)}`,
    body: {
      name: entry.name,
      description: entry.description,
      command: entry.command,
      args: entry.args,
      cwd: entry.cwd,
      enabled,
      risk_level: entry.risk_level,
      // 用户已在界面确认过这次启停；高风险条目缺少该标记会被拒绝。
      confirm: true,
    },
  })
  if (isRecord(payload) && isRecord(payload.server)) {
    return payload.server.enabled !== false
  }
  return enabled
}

export async function uninstallMcpServer(serverId: string): Promise<void> {
  await apiRequest<unknown>({ method: 'DELETE', path: `/mcp/servers/${encodeURIComponent(serverId)}` })
}

/** 从本地文件夹或 zip 安装插件（后端默认安装后启用）。 */
export async function installPlugin(path: string): Promise<void> {
  await postJson<unknown>('/plugins/install', { path: path.trim(), enable: true })
}

export async function setPluginEnabled(pluginId: string, enabled: boolean): Promise<boolean> {
  const payload = await postJson<unknown>(
    `/plugins/${encodeURIComponent(pluginId)}/${enabled ? 'enable' : 'disable'}`,
    {}
  )
  return isRecord(payload) ? payload.enabled !== false : enabled
}

export async function uninstallPlugin(pluginId: string): Promise<void> {
  await apiRequest<unknown>({ method: 'DELETE', path: `/plugins/${encodeURIComponent(pluginId)}` })
}

// ---- 长期记忆：可看可清（GET/DELETE /memory）------------------------------

/** 记忆目标只认两个：长期事实 / 用户画像。 */
export type MemoryTarget = 'memory' | 'user'

export interface MemoryFileRecord {
  target: MemoryTarget
  /** 相对数据根的路径标签，如 `memories/MEMORY.md`。 */
  path: string
  content: string
  /** 只算正文（标题/引用/空行不计）；模板为 0。 */
  chars: number
  limit: number
  exists: boolean
}

export interface MemoryState {
  files: MemoryFileRecord[]
  enabled: boolean
}

export interface MemoryClearResult {
  target: MemoryTarget
  chars: number
}

function toMemoryTarget(value: unknown): MemoryTarget {
  return value === 'user' ? 'user' : 'memory'
}

function toMemoryFile(row: Record<string, unknown>): MemoryFileRecord {
  return {
    target: toMemoryTarget(row.target),
    path: asString(row.path),
    content: asString(row.content),
    chars: typeof row.chars === 'number' ? row.chars : 0,
    limit: typeof row.limit === 'number' ? row.limit : 0,
    exists: row.exists === true,
  }
}

/** 只收窄已知字段；缺 `files` 视为空列表，不臆造内容。 */
export function toMemoryState(payload: unknown): MemoryState {
  if (!isRecord(payload) || !Array.isArray(payload.files)) {
    return { files: [], enabled: true }
  }
  return {
    files: payload.files.filter(isRecord).map(toMemoryFile),
    enabled: payload.enabled !== false,
  }
}

export async function fetchMemory(signal?: AbortSignal): Promise<MemoryState> {
  return toMemoryState(await getJson<unknown>('/memory', signal))
}

/** 清空一个记忆文件（后端写回模板）；返回清空后的正文占用（应为 0）。 */
export async function clearMemory(target: MemoryTarget): Promise<MemoryClearResult> {
  const raw = await apiRequest<unknown>({ method: 'DELETE', path: `/memory/${target}` })
  const record = isRecord(raw) ? raw : {}
  return {
    target: toMemoryTarget(record.target),
    chars: typeof record.chars === 'number' ? record.chars : 0,
  }
}

/* ---------------------------------------------------------------------------
   搜索通道 / 生图来源（`GET|PUT /search/backends`、`GET /search/managed`、
   `GET|PUT /image/config`、`GET /image/models`）

   三个选择各自独立，都读写真实配置：搜索通道写 `search.json`，生图来源写
   `image_gen.json`。不可用的选项（无 Key / 未登录）后端会 400/501 且不落配置，
   所以界面默认按钮禁用并显示 `reason`/`hint`，不做“乐观切换”。
   ------------------------------------------------------------------------- */

/** `PUT /search/backends` 的一个候选：真实凭据状态 + 本轮会走哪条通道。 */
export interface SearchBackendOption {
  id: string
  label: string
  configured: boolean
  available: boolean
  /** `direct` = 自带 Key；`managed` = 订阅通道；`unavailable` = 当前不可用。 */
  channel: string
  /** 不可用时的机器原因（`MISSING_KEY` / `NO_TOKEN` / …）；可用时为空串。 */
  reason: string
  hint: string
  requires_key: boolean
  /** 该来源自己的密钥位置（`tavily:api_key`）；密钥行只读它。 */
  secret_ref: string
}

export interface SearchChannelRecord {
  selected: string
  options: SearchBackendOption[]
  /** 真实回退顺序（`search` 才有；`extract` 为空数组）。 */
  chain: string[]
}

/** `GET /search/managed`：只报本地可知事实（有无登录），权益由服务端请求时裁决。 */
export interface ManagedChannelRecord {
  vendor: string
  gateway: string
  ready: boolean
  requires: string
}

export interface ManagedImageBackendRecord {
  label: string
  supported: boolean
  gateway: string
  ready: boolean
  reason: string
}

export interface ManagedToolsStatus {
  provider: string
  /** 本地是否存在 Nous 登录凭据；`false` 时订阅通道一律不可选。 */
  token_present: boolean
  search: ManagedChannelRecord
  extract: ManagedChannelRecord
  image: {
    token_present: boolean
    ready: boolean
    default_model: string
    backends: Record<string, ManagedImageBackendRecord>
  }
  entitlement: { checked: boolean; verdict_source: string; note: string }
  /** `NO_TOKEN` 或空串。 */
  reason: string
}

export interface SearchBackendsState {
  search: SearchChannelRecord
  extract: SearchChannelRecord
  managed: ManagedToolsStatus
}

const EMPTY_CHANNEL: SearchChannelRecord = { selected: '', options: [], chain: [] }

const EMPTY_MANAGED: ManagedToolsStatus = {
  provider: 'nous',
  token_present: false,
  search: { vendor: '', gateway: '', ready: false, requires: '' },
  extract: { vendor: '', gateway: '', ready: false, requires: '' },
  image: { token_present: false, ready: false, default_model: '', backends: {} },
  entitlement: { checked: false, verdict_source: '', note: '' },
  reason: 'NO_TOKEN',
}

function toSearchBackendOption(row: Record<string, unknown>): SearchBackendOption {
  return {
    id: asString(row.id),
    label: asString(row.label, asString(row.id)),
    configured: asBoolean(row.configured),
    available: asBoolean(row.available),
    channel: asString(row.channel, 'unavailable'),
    reason: asString(row.reason),
    hint: asString(row.hint),
    requires_key: row.requires_key !== false,
    secret_ref: asString(row.secret_ref),
  }
}

function toSearchChannel(value: unknown): SearchChannelRecord {
  if (!isRecord(value)) {
    return EMPTY_CHANNEL
  }
  return {
    selected: asString(value.selected),
    options: Array.isArray(value.options)
      ? value.options.filter(isRecord).map(toSearchBackendOption)
      : [],
    chain: asStringList(value.chain),
  }
}

function toManagedChannel(value: unknown): ManagedChannelRecord {
  if (!isRecord(value)) {
    return { vendor: '', gateway: '', ready: false, requires: '' }
  }
  return {
    vendor: asString(value.vendor),
    gateway: asString(value.gateway),
    ready: asBoolean(value.ready),
    requires: asString(value.requires),
  }
}

/** 窄化 `GET /search/managed`（也用于 `/search/backends` 里的 `managed` 字段）。 */
export function toManagedToolsStatus(payload: unknown): ManagedToolsStatus {
  if (!isRecord(payload)) {
    return EMPTY_MANAGED
  }
  const image = isRecord(payload.image) ? payload.image : {}
  const backends: Record<string, ManagedImageBackendRecord> = {}
  if (isRecord(image.backends)) {
    for (const [key, item] of Object.entries(image.backends)) {
      if (!isRecord(item)) {
        continue
      }
      backends[key] = {
        label: asString(item.label, key),
        supported: asBoolean(item.supported),
        gateway: asString(item.gateway),
        ready: asBoolean(item.ready),
        reason: asString(item.reason),
      }
    }
  }
  const entitlement = isRecord(payload.entitlement) ? payload.entitlement : {}
  return {
    provider: asString(payload.provider, 'nous'),
    token_present: asBoolean(payload.token_present),
    search: toManagedChannel(payload.search),
    extract: toManagedChannel(payload.extract),
    image: {
      token_present: asBoolean(image.token_present),
      ready: asBoolean(image.ready),
      default_model: asString(image.default_model),
      backends,
    },
    entitlement: {
      checked: asBoolean(entitlement.checked),
      verdict_source: asString(entitlement.verdict_source),
      note: asString(entitlement.note),
    },
    reason: asString(payload.reason),
  }
}

/** `GET /search/backends`：搜索/提取的真实选择、候选与不可用原因。 */
export function toSearchBackends(payload: unknown): SearchBackendsState {
  if (!isRecord(payload)) {
    return { search: EMPTY_CHANNEL, extract: EMPTY_CHANNEL, managed: EMPTY_MANAGED }
  }
  return {
    search: toSearchChannel(payload.search),
    extract: toSearchChannel(payload.extract),
    managed: toManagedToolsStatus(payload.managed),
  }
}

export async function fetchSearchBackends(signal?: AbortSignal): Promise<SearchBackendsState> {
  return toSearchBackends(await getJson<unknown>('/search/backends', signal))
}

export interface SearchBackendsPatch {
  search?: string
  extract?: string
}

/** `PUT /search/backends`：只传改动的字段；未就绪的来源后端 400，配置不变。 */
export async function putSearchBackends(patch: SearchBackendsPatch): Promise<SearchBackendsState> {
  return toSearchBackends(await putJson<unknown>('/search/backends', patch))
}

export async function fetchSearchManaged(signal?: AbortSignal): Promise<ManagedToolsStatus> {
  return toManagedToolsStatus(await getJson<unknown>('/search/managed', signal))
}

/* --------------------------------- 生图 --------------------------------- */

/** `/image/models` 目录里的一项（内置 FAL id，不联网编造）。 */
export interface ImageModelRecord {
  id: string
  label: string
  backend: string
}

export interface ImageBackendRecord {
  label: string
  supported: boolean
  gateway: string
  ready: boolean
  reason: string
}

export interface ImageConfigState {
  provider: string
  /** 配置里显式写的 provider；空串 = 未选择。 */
  provider_selected: string
  model: string
  default_model: string
  models: ImageModelRecord[]
  ready: boolean
  token_present: boolean
  /** `NO_TOKEN` / `PROVIDER_UNSUPPORTED` / `BACKEND_UNSUPPORTED` / 空串。 */
  reason: string
  hint: string
  backends: Record<string, ImageBackendRecord>
}

const EMPTY_IMAGE_CONFIG: ImageConfigState = {
  provider: 'nous',
  provider_selected: '',
  model: '',
  default_model: '',
  models: [],
  ready: false,
  token_present: false,
  reason: 'NO_TOKEN',
  hint: '',
  backends: {},
}

function toImageBackend(value: unknown, key: string): ImageBackendRecord {
  const row = isRecord(value) ? value : {}
  return {
    label: asString(row.label, key),
    supported: asBoolean(row.supported),
    gateway: asString(row.gateway),
    ready: asBoolean(row.ready),
    reason: asString(row.reason),
  }
}

export function toImageConfig(payload: unknown): ImageConfigState {
  if (!isRecord(payload)) {
    return EMPTY_IMAGE_CONFIG
  }
  const backends: Record<string, ImageBackendRecord> = {}
  if (isRecord(payload.backends)) {
    for (const [key, item] of Object.entries(payload.backends)) {
      backends[key] = toImageBackend(item, key)
    }
  }
  return {
    provider: asString(payload.provider, 'nous'),
    provider_selected: asString(payload.provider_selected),
    model: asString(payload.model),
    default_model: asString(payload.default_model),
    models: Array.isArray(payload.models)
      ? payload.models.filter(isRecord).map((row) => ({
          id: asString(row.id),
          label: asString(row.label, asString(row.id)),
          backend: asString(row.backend),
        }))
      : [],
    ready: asBoolean(payload.ready),
    token_present: asBoolean(payload.token_present),
    reason: asString(payload.reason),
    hint: asString(payload.hint),
    backends,
  }
}

export async function fetchImageConfig(signal?: AbortSignal): Promise<ImageConfigState> {
  return toImageConfig(await getJson<unknown>('/image/config', signal))
}

/** `GET /image/models`：目录与网关就绪状态同形；目录为空时下拉只写「未读到」。 */
export async function fetchImageModels(signal?: AbortSignal): Promise<ImageConfigState> {
  return toImageConfig(await getJson<unknown>('/image/models', signal))
}

export interface ImageConfigPatch {
  provider?: string
  model?: string
}

/** `PUT /image/config`：未接线的 provider/后端 501，调用方展示原因、不写本地。 */
export async function putImageConfig(patch: ImageConfigPatch): Promise<ImageConfigState> {
  return toImageConfig(await putJson<unknown>('/image/config', patch))
}

export interface LocalDiscoveryEntry {
  id: string
  name: string
  base_url: string
  models: string[]
  created: boolean
}

export async function discoverLocalProviders(): Promise<LocalDiscoveryEntry[]> {
  const payload = await postJson<unknown>('/providers/local/discover', {})
  if (!isRecord(payload) || !Array.isArray(payload.discovered)) {
    return []
  }
  return payload.discovered.filter(isRecord).map((row) => ({
    id: asString(row.id),
    name: asString(row.name),
    base_url: asString(row.base_url),
    models: asStringList(row.models),
    created: asBoolean(row.created),
  }))
}
