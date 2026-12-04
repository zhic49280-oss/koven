/**
 * Settings left-nav data + pure filtering helpers (od-14 variant C).
 *
 * Group order is information architecture, not styling: reordering it changes
 * the keyboard order users navigate. Tab ids stay unchanged; groups only decide
 * where a tab appears. Hue ids map to existing theme tokens in settings.css
 * (`[data-nav-hue='...']`), so no new color literals are introduced here.
 */

import type { MessageKey } from '@/i18n/types'
import type { SettingsTab } from '@/stores/settingsStore'

/** One hue per group; CSS maps each to an existing token. */
export type NavHue = 'general' | 'modelAccount' | 'agent' | 'capability' | 'team' | 'about'

export interface NavGroup {
  id: NavHue
  labelKey: MessageKey
  tabs: readonly SettingsTab[]
}

export const NAV_GROUPS: readonly NavGroup[] = [
  {
    id: 'general',
    labelKey: 'settings.nav.group.general',
    tabs: ['general', 'gateway'],
  },
  {
    id: 'modelAccount',
    labelKey: 'settings.nav.group.modelAccount',
    tabs: ['models', 'providers', 'account'],
  },
  {
    id: 'agent',
    labelKey: 'settings.nav.group.agent',
    tabs: ['chat', 'permissions', 'delegate', 'runtime', 'memory'],
  },
  {
    id: 'capability',
    labelKey: 'settings.nav.group.capability',
    tabs: ['tools', 'search', 'extensions'],
  },
  {
    id: 'team',
    labelKey: 'settings.nav.group.team',
    tabs: ['roles'],
  },
  {
    id: 'about',
    labelKey: 'settings.nav.group.about',
    tabs: ['about'],
  },
]

/** Hue of every tab, derived from its group so the two can never drift. */
export const TAB_HUE: Record<SettingsTab, NavHue> = (() => {
  const map = {} as Record<SettingsTab, NavHue>
  for (const group of NAV_GROUPS) {
    for (const tab of group.tabs) {
      map[tab] = group.id
    }
  }
  return map
})()

/**
 * Groups visible in the current work mode.
 *
 * 团队（角色 / 团队预设 / 权限矩阵）只在开发模式出现：普通模式就是一个 agent
 * 跟随主模型，给角色和预设入口只会让人以为有两套人格。
 */
export function navGroupsForMode(
  groups: readonly NavGroup[],
  workMode: 'normal' | 'dev'
): readonly NavGroup[] {
  return workMode === 'dev' ? groups : groups.filter((group) => group.id !== 'team')
}

/** Case-insensitive match against the tab label in the current language. */
export function tabMatches(query: string, label: string): boolean {
  const needle = query.trim().toLocaleLowerCase()
  if (needle === '') {
    return true
  }
  return label.toLocaleLowerCase().includes(needle)
}

/** Tabs of one group that survive the search query, in declared order. */
export function visibleTabs(
  group: NavGroup,
  query: string,
  labelOf: (tab: SettingsTab) => string
): SettingsTab[] {
  return group.tabs.filter((tab) => tabMatches(query, labelOf(tab)))
}

/**
 * A group is open when the user has not collapsed it, or while a search is
 * active (collapsed groups must not hide matches).
 */
export function isGroupOpen(group: NavHue, collapsed: ReadonlySet<NavHue>, query: string): boolean {
  return query.trim() !== '' || !collapsed.has(group)
}
