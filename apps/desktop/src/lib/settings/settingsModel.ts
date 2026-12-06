/**
 * 配置中心的纯逻辑（无 React、无网络）。
 *
 * 把「权限矩阵 / 乐观锁 / 扩展安装 / 导入计数 / Key 脱敏」从组件里抽出来，
 * 单测可以像验算器一样直接跑，不依赖 jsdom 或真实后端。
 */

import type {
  ImportSource,
  McpCatalogEntry,
  ProviderPresetRecord,
  ProviderRecord,
  ProviderTestResult,
  RoleProfileRecord,
} from '@/api/settings'
import type { RoleId } from '@/types/swarm'

export const ROLE_IDS: readonly RoleId[] = [
  'architect',
  'researcher',
  'frontend',
  'backend',
  'security',
  'docs',
  'verifier',
]

export const CAPABILITIES = ['read', 'write', 'exec', 'search', 'web'] as const
export type Capability = (typeof CAPABILITIES)[number]

/** 界面列 → 后端 `tool_overrides` 的工具名。 */
export const CAPABILITY_TOOL: Record<Capability, string> = {
  read: 'read_file',
  write: 'write_file',
  exec: 'run_command',
  search: 'web_search',
  // 注册表已收敛到 web_extract；web_fetch 只是工具执行层的历史入参别名。
  web: 'web_extract',
}

/** 架构红线与只读角色：这些格子不可在界面打开。 */
export const LOCKED_CAPABILITIES: Partial<Record<RoleId, readonly Capability[]>> = {
  architect: ['write', 'exec'],
  researcher: ['write', 'exec'],
  security: ['write', 'exec'],
  verifier: ['write'],
  docs: ['exec'],
}

/** 能力默认值（tool_overrides 未显式给出时）。 */
const DEFAULT_OFF: Partial<Record<RoleId, readonly Capability[]>> = {
  architect: ['write', 'exec'],
  researcher: ['write', 'exec'],
  security: ['write', 'exec'],
  verifier: ['write'],
  docs: ['exec'],
}

export type PermissionMatrix = Record<RoleId, Record<Capability, boolean>>

export interface MatrixState {
  baseline: PermissionMatrix
  values: PermissionMatrix
  /** 只记录用户改过的格子，保存时据此提示「未保存」。 */
  dirty: Partial<Record<RoleId, Partial<Record<Capability, boolean>>>>
}

export function isCapabilityLocked(role: RoleId, capability: Capability): boolean {
  return (LOCKED_CAPABILITIES[role] ?? []).includes(capability)
}

export function lockReasonKey(role: RoleId, capability: Capability): string {
  if (role === 'architect' && capability === 'write') {
    return 'settings.lock.architectWrite'
  }
  if (role === 'architect' && capability === 'exec') {
    return 'settings.lock.architectExec'
  }
  if (role === 'verifier' && capability === 'write') {
    return 'settings.lock.verifierWrite'
  }
  return 'settings.lock.readonly'
}

export function matrixFromRoles(roles: readonly RoleProfileRecord[]): PermissionMatrix {
  const matrix = {} as PermissionMatrix
  for (const role of ROLE_IDS) {
    const profile = roles.find((item) => item.role === role)
    const off = new Set(DEFAULT_OFF[role] ?? [])
    const row = {} as Record<Capability, boolean>
    for (const capability of CAPABILITIES) {
      const tool = CAPABILITY_TOOL[capability]
      const explicit = profile?.tool_overrides[tool]
      row[capability] = typeof explicit === 'boolean' ? explicit : !off.has(capability)
    }
    matrix[role] = row
  }
  return matrix
}

export function cloneMatrix(matrix: PermissionMatrix): PermissionMatrix {
  return Object.fromEntries(
    ROLE_IDS.map((role) => [role, { ...matrix[role] }])
  ) as PermissionMatrix
}

export function createMatrixState(roles: readonly RoleProfileRecord[]): MatrixState {
  const baseline = matrixFromRoles(roles)
  return { baseline, values: cloneMatrix(baseline), dirty: {} }
}

export function toggleMatrixCell(
  state: MatrixState,
  role: RoleId,
  capability: Capability
): MatrixState {
  if (isCapabilityLocked(role, capability)) {
    return state
  }
  const next = !state.values[role][capability]
  return {
    baseline: state.baseline,
    values: {
      ...state.values,
      [role]: { ...state.values[role], [capability]: next },
    },
    dirty: {
      ...state.dirty,
      [role]: { ...(state.dirty[role] ?? {}), [capability]: next },
    },
  }
}

export function matrixDirtyCount(state: MatrixState): number {
  return Object.values(state.dirty).reduce((total, row) => total + Object.keys(row ?? {}).length, 0)
}

export interface MatrixPatch {
  role: RoleId
  tool_overrides: Record<string, boolean>
}

export function matrixPatches(state: MatrixState): MatrixPatch[] {
  const patches: MatrixPatch[] = []
  for (const role of ROLE_IDS) {
    const dirty = state.dirty[role]
    if (dirty === undefined || Object.keys(dirty).length === 0) {
      continue
    }
    const overrides: Record<string, boolean> = {}
    for (const capability of CAPABILITIES) {
      overrides[CAPABILITY_TOOL[capability]] = state.values[role][capability]
    }
    patches.push({ role, tool_overrides: overrides })
  }
  return patches
}

export type SaveNotice =
  | { kind: 'conflict'; code: string; message: string }
  | { kind: 'error'; code: string; message: string }

/** 把 409 与其它失败区分开：409 提示「别处已改，请刷新」。 */
export function saveNotice(status: number, code: string, message: string): SaveNotice {
  if (status === 409 || code === 'PROFILE_CONFLICT' || code === 'BASE_SHA_MISMATCH') {
    return { kind: 'conflict', code: code || 'PROFILE_CONFLICT', message }
  }
  return { kind: 'error', code: code || 'UNKNOWN_ERROR', message }
}

export interface ProviderTestBadge {
  tone: 'ok' | 'fail' | 'idle'
  statusKey: string
  detail: string
}

/** 测试结果只来自真实响应；没有结果就是灰色「未测试」，绝不默认成功。 */
export function providerTestBadge(result: ProviderTestResult | null): ProviderTestBadge {
  if (result === null) {
    return { tone: 'idle', statusKey: 'settings.provider.untested', detail: '' }
  }
  if (result.ok) {
    return {
      tone: 'ok',
      statusKey: 'settings.provider.available',
      detail: `${result.latency_ms}ms`,
    }
  }
  const code = result.error_code || (result.status_code === null ? 'FAILED' : `HTTP_${result.status_code}`)
  return {
    tone: 'fail',
    statusKey: 'settings.provider.unavailable',
    detail: code,
  }
}

export interface InstallState {
  installed: string[]
  errors: Record<string, string>
  lastInstalled: string | null
}

export type InstallAction =
  | { type: 'installed'; id: string }
  | { type: 'failed'; id: string; code: string }

export function initialInstallState(entries: readonly McpCatalogEntry[]): InstallState {
  return {
    installed: entries.filter((entry) => entry.installed).map((entry) => entry.id),
    errors: {},
    lastInstalled: null,
  }
}

/**
 * 安装状态机：失败**绝不**把 id 放进 installed；错误码原样保留给界面。
 * 这一条是 P4-06 的硬约束，测试直接盯它。
 */
export function installReducer(state: InstallState, action: InstallAction): InstallState {
  if (action.type === 'installed') {
    return {
      installed: state.installed.includes(action.id) ? state.installed : [...state.installed, action.id],
      errors: Object.fromEntries(Object.entries(state.errors).filter(([key]) => key !== action.id)),
      lastInstalled: action.id,
    }
  }
  return {
    installed: state.installed.filter((id) => id !== action.id),
    errors: { ...state.errors, [action.id]: action.code || 'INSTALL_FAILED' },
    lastInstalled: state.lastInstalled,
  }
}

export interface ImportSummary {
  detected: number
  total: number
  sources: Array<{ id: string; count: number; detected: boolean }>
}

export function summarizeImportSources(sources: readonly ImportSource[]): ImportSummary {
  return {
    detected: sources.filter((source) => source.detected).length,
    total: sources.reduce((sum, source) => sum + source.count, 0),
    sources: sources.map((source) => ({
      id: source.id,
      count: source.count,
      detected: source.detected,
    })),
  }
}

export function selectedImportItems(source: ImportSource | null): string[] {
  return source === null ? [] : source.items.map((item) => item.id)
}

/* ---------------------------------------------------------------------------
   预设目录（od-04「添加供应商」就地列表）
   ------------------------------------------------------------------------- */

/** 分组 chip 顺序：全部 + 后端五组（``custom`` 是自定义入口，不是厂商）。 */
export const PRESET_GROUP_FILTERS = ['all', 'cn', 'global', 'local', 'custom'] as const
export type PresetGroupFilter = (typeof PRESET_GROUP_FILTERS)[number]

/** 协议 → i18n 文案 key；只在界面显示，不参与请求。 */
export const PRESET_PROTOCOL_OPTIONS: ReadonlyArray<{ id: string; labelKey: string }> = [
  { id: 'openai_compatible', labelKey: 'settings.preset.protocol.openai' },
  { id: 'anthropic', labelKey: 'settings.preset.protocol.anthropic' },
  { id: 'gemini', labelKey: 'settings.preset.protocol.gemini' },
]

export function protocolLabelKey(protocol: string): string {
  const match = PRESET_PROTOCOL_OPTIONS.find((option) => option.id === protocol)
  return match === undefined ? 'settings.preset.protocol.openai' : match.labelKey
}

/** 自定义入口永远置顶；其余保持后端文件顺序（不按字母重排，避免每次刷新跳动）。 */
export function sortPresetsForUi(presets: readonly ProviderPresetRecord[]): ProviderPresetRecord[] {
  const custom = presets.filter((preset) => preset.group === 'custom')
  return [...custom, ...presets.filter((preset) => preset.group !== 'custom')]
}

/** 搜索命中名称 / id / 端点 / 模型名；分组是硬过滤。 */
export function filterPresets(
  presets: readonly ProviderPresetRecord[],
  query: string,
  group: PresetGroupFilter
): ProviderPresetRecord[] {
  const needle = query.trim().toLowerCase()
  return presets.filter((preset) => {
    if (group !== 'all' && preset.group !== group) {
      return false
    }
    if (needle.length === 0) {
      return true
    }
    const haystack = [preset.id, preset.name, preset.base_url, ...preset.models]
    return haystack.some((value) => value.toLowerCase().includes(needle))
  })
}

/** 「已添加」只看真实 Provider 列表；``custom`` 每次都是新条目，不能算已添加。 */
export function presetAlreadyAdded(
  preset: ProviderPresetRecord,
  providers: readonly ProviderRecord[]
): boolean {
  if (preset.group === 'custom') {
    return false
  }
  return providers.some((provider) => provider.id === preset.id)
}

/** 保存成功后（预设刚变成「已添加」）清掉输入缓存里的密钥，避免密码点与状态徽章重复。 */
export function clearAddedPresetKeys(
  keys: Record<string, string>,
  newlyAdded: readonly string[]
): Record<string, string> {
  if (!newlyAdded.some((id) => id in keys)) {
    return keys
  }
  const next = { ...keys }
  for (const id of newlyAdded) {
    delete next[id]
  }
  return next
}

export interface PresetDraft {
  base_url: string
  model: string
  name: string
  protocol: string
  /** 选中的计费形态；无 variants 的旧预设为空串。 */
  variant_id: string
}

/** 选中某个 variant 后的草稿：端点与模型一起切换，避免「选了订阅却发按量端点」。 */
export function applyPresetVariant(
  preset: ProviderPresetRecord,
  variantId: string
): PresetDraft {
  const variant = preset.variants.find((item) => item.id === variantId) ?? preset.variants[0]
  if (variant === undefined) {
    return initialPresetDraft(preset)
  }
  return {
    base_url: variant.requires_url ? '' : variant.base_url,
    model: variant.models[0] ?? preset.models[0] ?? '',
    name: preset.name,
    protocol: preset.protocol,
    variant_id: variant.id,
  }
}

/** 展开时预填：``requires_url`` 的端点必须留空并让用户填。 */
export function initialPresetDraft(preset: ProviderPresetRecord): PresetDraft {
  const first = preset.variants[0]
  if (first !== undefined) {
    return applyPresetVariant(preset, first.id)
  }
  return {
    base_url: preset.requires_url ? '' : preset.base_url,
    model: preset.models[0] ?? '',
    name: preset.name,
    protocol: preset.protocol,
    variant_id: '',
  }
}

export type PresetBlockReason = 'BASE_URL_REQUIRED' | 'MODEL_REQUIRED' | 'API_KEY_REQUIRED'

/**
 * 保存前的前端必填判断。
 *
 * 只做「明显缺字段」的拦截，真正的校验仍在后端（错误码原样回显）；这样本地
 * 无密钥 / 无端点时按钮就是灰的，不会先发一次必然失败的请求。
 */
export function presetBlockReason(
  preset: ProviderPresetRecord,
  draft: PresetDraft,
  apiKey: string
): PresetBlockReason | null {
  if (draft.base_url.trim().length === 0) {
    return 'BASE_URL_REQUIRED'
  }
  if (preset.group === 'custom' && draft.model.trim().length === 0) {
    return 'MODEL_REQUIRED'
  }
  if (!preset.local && apiKey.trim().length === 0) {
    return 'API_KEY_REQUIRED'
  }
  return null
}

/** 保存成功后把新 Provider 并入列表（同 id 去重，保持后端返回顺序）。 */
export function mergeProvider(
  providers: readonly ProviderRecord[],
  created: ProviderRecord
): ProviderRecord[] {
  const without = providers.filter((provider) => provider.id !== created.id)
  return [...without, created]
}

/** 连接测试卡/表格里显示的 host（去掉协议与路径）。 */
export function providerHost(baseUrl: string): string {
  return baseUrl.replace(/^https?:\/\//, '').replace(/\/.*$/, '') || '—'
}
