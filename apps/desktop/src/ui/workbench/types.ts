import type { MessageKey } from '@/i18n/types'
import { ROLE_IDS } from '@/types/swarm'
import type { RoleId } from '@/types/swarm'

export type RightTabKind = 'swarm' | 'files' | 'diff' | 'merges' | 'terminal' | 'preview'

export type SwarmSubView = 'graph' | 'board' | 'telemetry'

export interface OpenFileTarget {
  path: string
  line?: number
}

export interface TerminalCommandEntry {
  id: string
  role: string
  command: string
  output: string
  exitCode: number | null
  status: string
  timestamp: number | null
}

const ROLE_KEY_MAP: Readonly<Record<string, MessageKey>> = {
  architect: 'roles.architect',
  researcher: 'roles.researcher',
  frontend: 'roles.frontend',
  backend: 'roles.backend',
  security: 'roles.security',
  docs: 'roles.docs',
  verifier: 'roles.verifier',
  qa: 'roles.verifier',
}

export function resolveRoleLabel(
  role: string,
  t: (key: MessageKey, vars?: Record<string, string | number>) => string
): string {
  const key = ROLE_KEY_MAP[role.toLowerCase()]
  return key ? t(key) : role
}

export function normalizeRoleId(role: string): RoleId {
  const lower = role.toLowerCase()
  if (lower === 'qa') {
    return 'verifier'
  }
  return (ROLE_IDS as readonly string[]).includes(lower) ? (lower as RoleId) : 'architect'
}

export function formatUnixTime(
  epochSeconds: number | null | undefined,
  unknownText: string
): string {
  if (typeof epochSeconds !== 'number' || !Number.isFinite(epochSeconds) || epochSeconds <= 0) {
    return unknownText
  }
  const date = new Date(epochSeconds * 1000)
  const hh = String(date.getHours()).padStart(2, '0')
  const mm = String(date.getMinutes()).padStart(2, '0')
  const ss = String(date.getSeconds()).padStart(2, '0')
  return `${hh}:${mm}:${ss}`
}
