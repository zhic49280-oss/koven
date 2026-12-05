/**
 * Settings left-nav information architecture (settings-ia.md).
 *
 * Seven groups, fourteen entries. Group order **is** keyboard order, so
 * reordering this table changes how users tab through the dialog.
 *
 * `SettingsTab` ids are untouched: only their grouping and label change, which
 * keeps stored tab ids and the config contract valid. `providers` is the one
 * tab without its own nav entry — it is the second view of the `models` screen
 * (see ModelsRoute in SettingsDialog), kept in the union so links and stored
 * state still resolve.
 */

import type { MessageKey } from '@/i18n/types'
import type { SettingsTab } from '@/stores/settingsStore'

/** One hue per group; settings.css maps each to an existing token. */
export type NavHue = 'workbench' | 'sources' | 'agent' | 'team' | 'runtime' | 'tools' | 'about'

export interface NavGroup {
  id: NavHue
  labelKey: MessageKey
  tabs: readonly SettingsTab[]
}

export const NAV_GROUPS: readonly NavGroup[] = [
  {
    id: 'workbench',
    labelKey: 'settings.kv.group.workbench',
    tabs: ['general', 'gateway'],
  },
  {
    id: 'sources',
    labelKey: 'settings.kv.group.sources',
    tabs: ['models', 'account'],
  },
  {
    id: 'agent',
    labelKey: 'settings.kv.group.agent',
    tabs: ['chat', 'permissions', 'memory'],
  },
  {
    id: 'team',
    labelKey: 'settings.kv.group.team',
    tabs: ['roles'],
  },
  {
    id: 'runtime',
    labelKey: 'settings.kv.group.runtime',
    tabs: ['runtime', 'delegate', 'search'],
  },
  {
    id: 'tools',
    labelKey: 'settings.kv.group.tools',
    tabs: ['tools', 'extensions'],
  },
  {
    id: 'about',
    labelKey: 'settings.kv.group.about',
    tabs: ['about'],
  },
]

/**
 * Tabs that only exist in the studio (dev) work mode.
 *
 * 角色与预设描述的是多成员分工；日常空间只有一个跟随主模型的 agent，
 * 给入口只会让人以为有两套人格。
 */
export const TEAM_ONLY_TABS: readonly SettingsTab[] = ['roles']

/** Hue of every tab, derived from its group so the two can never drift. */
export const TAB_HUE: Record<SettingsTab, NavHue> = (() => {
  const map = {} as Record<SettingsTab, NavHue>
  for (const group of NAV_GROUPS) {
    for (const tab of group.tabs) {
      map[tab] = group.id
    }
  }
  // providers has no nav entry of its own: it renders inside the models screen.
  map.providers = 'sources'
  return map
})()

/** Group that owns a tab; `providers` resolves to the sources group. */
export function groupOf(tab: SettingsTab): NavGroup {
  const hue = TAB_HUE[tab]
  return NAV_GROUPS.find((group) => group.id === hue) ?? NAV_GROUPS[0]
}

/**
 * Groups visible in the current work mode. The team group is filtered out of
 * the normal (solo) mode; everything else renders in both modes.
 */
export function navGroupsForMode(
  groups: readonly NavGroup[],
  workMode: 'normal' | 'dev'
): readonly NavGroup[] {
  return workMode === 'dev' ? groups : groups.filter((group) => group.id !== 'team')
}

/** Case-insensitive match against a label, or against the owning group label. */
export function tabMatches(query: string, label: string, groupLabel = ''): boolean {
  const needle = query.trim().toLocaleLowerCase()
  if (needle === '') {
    return true
  }
  return (
    label.toLocaleLowerCase().includes(needle) || groupLabel.toLocaleLowerCase().includes(needle)
  )
}

/** Tabs of one group that survive the search query, in declared order. */
export function visibleTabs(
  group: NavGroup,
  query: string,
  labelOf: (tab: SettingsTab) => string,
  groupLabel = ''
): SettingsTab[] {
  return group.tabs.filter((tab) => tabMatches(query, labelOf(tab), groupLabel))
}

/** Flattened nav entries (group id + tab) in keyboard order. */
export function flatNavTabs(groups: readonly NavGroup[]): SettingsTab[] {
  return groups.flatMap((group) => [...group.tabs])
}
