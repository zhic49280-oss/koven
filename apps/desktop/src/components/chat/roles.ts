/** 角色 id → i18n key（禁止在可见 UI 里出现英文 role id）。 */

import type { MessageKey } from '@/i18n/types'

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
