/**
 * 配置中心的纯逻辑（无 React、无网络）。
 *
 * 把「权限矩阵 / 乐观锁 / 扩展安装 / 导入计数 / Key 脱敏」从组件里抽出来，
 * 单测可以像验算器一样直接跑，不依赖 jsdom 或真实后端。
 */

import type {
  ImportSource,
  McpCatalogEntry,
  ProviderTestResult,
  RoleProfileRecord,
} from './settingsApi'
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
  web: 'web_fetch',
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
