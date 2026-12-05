/**
 * Settings left nav: 248px column with seven groups and fourteen entries.
 *
 * Presentation only — the selected tab still lives in `settingsStore` and the
 * pane is rendered by SettingsDialog. The search box lives in the title bar
 * (as in the redesign), so the query arrives as a prop; the nav only filters
 * and shows the empty state.
 *
 * Icons: lucide-react only, 15px stroke 1.5 — no new dependency.
 */

import type { JSX } from 'react'
import {
  Boxes,
  Brain,
  GitBranch,
  Info,
  KeyRound,
  MessageSquare,
  Puzzle,
  Search,
  Server,
  ShieldCheck,
  SlidersHorizontal,
  Terminal,
  Users,
  Wrench,
} from 'lucide-react'
import type { LucideIcon } from 'lucide-react'

import { useI18n } from '@/i18n'
import type { SettingsTab } from '@/stores/settingsStore'
import { readWorkMode } from '../sidebar/workMode'
import {
  NAV_GROUPS,
  TAB_HUE,
  TEAM_ONLY_TABS,
  navGroupsForMode,
  visibleTabs,
} from './navModel'
import type { NavGroup, NavHue } from './navModel'

const TAB_ICON: Record<SettingsTab, LucideIcon> = {
  general: SlidersHorizontal,
  gateway: Server,
  models: Boxes,
  providers: Boxes,
  account: KeyRound,
  chat: MessageSquare,
  permissions: ShieldCheck,
  delegate: GitBranch,
  runtime: Terminal,
  memory: Brain,
  tools: Wrench,
  search: Search,
  extensions: Puzzle,
  roles: Users,
  about: Info,
}

export interface SettingsNavViewProps {
  tab: SettingsTab
  /** Groups to render; the mode-aware wrapper drops the team group in solo mode. */
  groups: readonly NavGroup[]
  query: string
  /** Path shown in the footer (where settings are stored). */
  storagePath: string
  onClearSearch: () => void
  onSelect: (tab: SettingsTab) => void
}

/**
 * Stateless nav body, exported so tests can render a specific query state with
 * SSR (the repo has no jsdom).
 */
export function SettingsNavView({
  tab,
  groups,
  query,
  storagePath,
  onClearSearch,
  onSelect,
}: SettingsNavViewProps): JSX.Element {
  const { t } = useI18n()
  const labelOf = (item: SettingsTab): string => t(`settings.kv.nav.${item}` as never)
  const groupLabelOf = (group: NavGroup): string => t(group.labelKey)

  const matches = groups
    .map((group) => ({
      group,
      tabs: visibleTabs(group, query, labelOf, groupLabelOf(group)),
    }))
    .filter((entry) => entry.tabs.length > 0)
  const total = matches.reduce((sum, entry) => sum + entry.tabs.length, 0)

  return (
    <div className="kv-nav">
      <nav className="kv-nav__scroll" role="tablist" aria-label={t('settings.center')}>
        {matches.map(({ group, tabs }) => (
          <div className="kv-nav__group" key={group.id} data-nav-group={group.id}>
            <h2 className="kv-nav__group-label">{groupLabelOf(group)}</h2>
            {tabs.map((item) => {
              const active = tab === item
              const Icon = TAB_ICON[item]
              const teamOnly = TEAM_ONLY_TABS.includes(item)
              return (
                <button
                  key={item}
                  type="button"
                  role="tab"
                  id={`settings-tab-${item}`}
                  aria-selected={active}
                  aria-controls="settings-pane"
                  aria-current={active ? 'page' : undefined}
                  data-active={active ? 'true' : undefined}
                  data-nav-hue={TAB_HUE[item]}
                  className={`kv-nav__item${active ? ' is-active' : ''}`}
                  onClick={() => onSelect(item)}
                >
                  <Icon
                    className="kv-nav__icon"
                    size={15}
                    strokeWidth={1.5}
                    aria-hidden="true"
                  />
                  <span className="kv-nav__text">{labelOf(item)}</span>
                  {teamOnly ? (
                    <span className="kv-nav__badge">{t('settings.kv.teamOnly')}</span>
                  ) : null}
                </button>
              )
            })}
          </div>
        ))}

        {total === 0 && (
          <div className="kv-nav__empty" data-nav-empty="true">
            <p>{t('settings.kv.searchEmpty')}</p>
            <button type="button" className="kv-nav__clear" onClick={onClearSearch}>
              {t('settings.kv.clearSearch')}
            </button>
          </div>
        )}
      </nav>

      <footer className="kv-nav__foot">
        <span className="kv-nav__path" title={storagePath}>
          {storagePath}
        </span>
        <span className="kv-nav__version">{`v${__APP_VERSION__}`}</span>
      </footer>
    </div>
  )
}

export interface SettingsNavProps {
  tab: SettingsTab
  query: string
  /**
   * Real data directory (`GET /system/paths` → `home`), read by the dialog when
   * it opens. `null` keeps the bundled copy shipped in the locale table.
   */
  storagePath?: string | null
  onClearSearch: () => void
  onSelect: (tab: SettingsTab) => void
}

/** Mode-aware wrapper: the team group only exists in the studio work mode. */
export default function SettingsNav({
  tab,
  query,
  storagePath = null,
  onClearSearch,
  onSelect,
}: SettingsNavProps): JSX.Element {
  const { t } = useI18n()
  const groups = navGroupsForMode(NAV_GROUPS, readWorkMode())
  return (
    <SettingsNavView
      tab={tab}
      groups={groups}
      query={query}
      storagePath={storagePath ?? t('settings.storagePath')}
      onClearSearch={onClearSearch}
      onSelect={onSelect}
    />
  )
}

/** Group ids in render order — exported for the IA test. */
export const NAV_GROUP_ORDER: readonly NavHue[] = NAV_GROUPS.map((group) => group.id)
