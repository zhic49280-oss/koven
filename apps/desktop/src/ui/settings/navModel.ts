/**
 * Left navigation model: 7 groups / 14 entries, exactly as the design.
 *
 * `providers` keeps its `SettingsTab` id but is not a nav entry (it is the second
 * view of the models screen), so deep links to it still land on the right pane.
 */

import type { SettingsTab } from '@/stores/settingsStore'
import type { MessageKey } from '@/i18n/types'
import type { SettingsIconName } from './icons'

export interface NavItem {
  id: SettingsTab
  icon: SettingsIconName
  labelKey: MessageKey
}

export interface NavGroup {
  id: string
  labelKey: MessageKey
  items: readonly NavItem[]
}

export const NAV_GROUPS: readonly NavGroup[] = [
  {
    id: 'workspace',
    labelKey: 'settings.v2.group.workspace',
    items: [
      { id: 'general', icon: 'general', labelKey: 'settings.v2.nav.general' },
      { id: 'gateway', icon: 'gateway', labelKey: 'settings.v2.nav.gateway' },
    ],
  },
  {
    id: 'sources',
    labelKey: 'settings.v2.group.sources',
    items: [
      { id: 'models', icon: 'models', labelKey: 'settings.v2.nav.models' },
      { id: 'account', icon: 'account', labelKey: 'settings.v2.nav.account' },
    ],
  },
  {
    id: 'agent',
    labelKey: 'settings.v2.group.agent',
    items: [
      { id: 'chat', icon: 'chat', labelKey: 'settings.v2.nav.chat' },
      { id: 'permissions', icon: 'shield', labelKey: 'settings.v2.nav.permissions' },
      { id: 'memory', icon: 'memory', labelKey: 'settings.v2.nav.memory' },
    ],
  },
  {
    id: 'team',
    labelKey: 'settings.v2.group.team',
    items: [{ id: 'roles', icon: 'roles', labelKey: 'settings.v2.nav.roles' }],
  },
  {
    id: 'runtime',
    labelKey: 'settings.v2.group.runtime',
    items: [
      { id: 'runtime', icon: 'terminal', labelKey: 'settings.v2.nav.runtime' },
      { id: 'delegate', icon: 'delegate', labelKey: 'settings.v2.nav.delegate' },
      { id: 'search', icon: 'search', labelKey: 'settings.v2.nav.search' },
    ],
  },
  {
    id: 'tools',
    labelKey: 'settings.v2.group.tools',
    items: [
      { id: 'tools', icon: 'tools', labelKey: 'settings.v2.nav.tools' },
      { id: 'extensions', icon: 'extensions', labelKey: 'settings.v2.nav.extensions' },
    ],
  },
  {
    id: 'about',
    labelKey: 'settings.v2.group.about',
    items: [{ id: 'about', icon: 'about', labelKey: 'settings.v2.nav.about' }],
  },
]

/** Every nav entry id, in order (14 entries). */
export const NAV_IDS: readonly SettingsTab[] = NAV_GROUPS.flatMap((group) =>
  group.items.map((item) => item.id)
)

export interface FilteredGroup extends NavGroup {
  items: readonly NavItem[]
}

export interface FilterResult {
  groups: readonly FilteredGroup[]
  shown: number
}

/**
 * Filter the nav by a free-text query.
 *
 * Matching is case-insensitive on the item label or its group label (the design's
 * behaviour); a group with no hits is dropped entirely so the empty state can show.
 * Labels come from `t`, so the same query filters both locales.
 */
export function filterNav(query: string, label: (key: MessageKey) => string): FilterResult {
  const needle = query.trim().toLowerCase()
  if (needle === '') {
    return { groups: NAV_GROUPS, shown: NAV_IDS.length }
  }
  let shown = 0
  const groups: FilteredGroup[] = []
  for (const group of NAV_GROUPS) {
    const groupHit = label(group.labelKey).toLowerCase().includes(needle)
    const items = group.items.filter(
      (item) => groupHit || label(item.labelKey).toLowerCase().includes(needle)
    )
    if (items.length > 0) {
      groups.push({ ...group, items })
      shown += items.length
    }
  }
  return { groups, shown }
}

/** Page-level copy for the nav id; `providers` borrows the models page head. */
export function pageIdOf(tab: SettingsTab): SettingsTab {
  return tab === 'providers' ? 'models' : tab
}
