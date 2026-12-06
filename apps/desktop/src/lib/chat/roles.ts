/** 角色 id → i18n key（禁止在可见 UI 里出现英文 role id）。 */

import type { MessageKey } from '@/i18n/types'
import type { RoleId } from '@/types/swarm'
import { ROLE_IDS } from '@/types/swarm'

const ROLE_SET: ReadonlySet<string> = new Set<string>(ROLE_IDS)

const ROLE_KEYS: Record<string, MessageKey> = {
  all: 'roles.all',
  architect: 'roles.architect',
  researcher: 'roles.researcher',
  frontend: 'roles.frontend',
  backend: 'roles.backend',
  security: 'roles.security',
  docs: 'roles.docs',
  verifier: 'roles.verifier',
}

export function roleKey(role: string): MessageKey {
  return ROLE_KEYS[role] ?? 'roles.unknown'
}

/**
 * 严格版 role → label key：只认真实角色 id（含 `user`）。
 * 空串 / `assistant` / 未知值一律返回 `null`，调用方据此不渲染标签，
 * 避免把「后端没给角色」伪装成「未知角色」。
 */
export function knownRoleKey(role: string): MessageKey | null {
  if (role === 'user') {
    return 'roles.you'
  }
  if (role === 'all') {
    return null
  }
  return ROLE_KEYS[role] ?? null
}

/** 真实角色 id 收窄（不含 `user`）；用于角色精灵等只认 RoleId 的组件。 */
export function isKnownRole(role: string): role is RoleId {
  return ROLE_SET.has(role)
}
