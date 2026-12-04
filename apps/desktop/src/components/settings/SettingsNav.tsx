/**
 * Settings left nav (od-14 variant C): search + grouped, collapsible tabs with
 * a small colored icon block per tab, plus a footer showing the app version.
 *
 * The nav is presentation only: tab ids and selection still live in
 * `settingsStore`, and pane content is rendered by SettingsDialog. Search and
 * collapse are component-local state so they reset every time the dialog opens.
 *
 * Icons: lucide-react 1.86 exports every name used here (SlidersHorizontal, Server, Cpu,
 * Plug, LogIn, Brain, Wrench, Search, Puzzle, Users, Info, ChevronDown).
 */

import { useState } from 'react'
import type { JSX } from 'react'
import {
  Bot,
  Brain,
  ChevronDown,
  Cpu,
  GitBranch,
  Info,
  LogIn,
  Plug,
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
  isGroupOpen,
  navGroupsForMode,
  visibleTabs,
} from './navModel'
import type { NavGroup, NavHue } from './navModel'

const TAB_ICON: Record<SettingsTab, LucideIcon> = {
  general: SlidersHorizontal,
  gateway: Server,
  models: Cpu,
  providers: Plug,
  account: LogIn,
  chat: Bot,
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

interface SettingsNavViewProps {
  tab: SettingsTab
  /** Groups to render; the mode-aware wrapper filters the team group out of normal mode. */
  groups: readonly NavGroup[]
  query: string
  collapsed: ReadonlySet<NavHue>
  onQueryChange: (query: string) => void
  onToggleGroup: (group: NavHue) => void
  onSelect: (tab: SettingsTab) => void
}

/**
 * Stateless nav body, exported so tests can render a specific query/collapse
 * state with SSR (the repo has no jsdom).
 */
export function SettingsNavView({
  tab,
  groups,
  query,
  collapsed,
  onQueryChange,
  onToggleGroup,
  onSelect,
}: SettingsNavViewProps): JSX.Element {
  const { t } = useI18n()
  const labelOf = (item: SettingsTab): string => t(`settings.tab.${item}` as never)

  const matches = groups.map((group) => ({
    group,
    tabs: visibleTabs(group, query, labelOf),
  })).filter((entry) => entry.tabs.length > 0)
  const total = matches.reduce((sum, entry) => sum + entry.tabs.length, 0)

  return (
    <div className="ds-settings__sidebar">
      <nav className="ds-settings__tabs" role="tablist" aria-label={t('settings.center')}>
        <div className="ds-settings__search">
          <Search className="ds-settings__search-icon" size={13} strokeWidth={1.5} aria-hidden="true" />
          <input
            className="ds-settings__search-input"
            type="text"
            value={query}
            placeholder={t('settings.nav.search')}
            aria-label={t('settings.nav.search')}
            onChange={(event) => onQueryChange(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Escape') {
                // Clear first; stop here so the dialog-level Esc does not close.
                event.stopPropagation()
                onQueryChange('')
              }
            }}
          />
        </div>

        {matches.map(({ group, tabs }) => {
          const open = isGroupOpen(group.id, collapsed, query)
          return (
            <div className="ds-settings__nav-group" key={group.id} data-nav-group={group.id}>
              <button
                type="button"
                className="ds-settings__nav-head"
                aria-expanded={open}
                data-collapsed={open ? undefined : 'true'}
                onClick={() => onToggleGroup(group.id)}
              >
                <span className="ds-settings__nav-label">{t(group.labelKey)}</span>
                <ChevronDown
                  className="ds-settings__nav-chevron"
                  size={12}
                  strokeWidth={1.5}
                  aria-hidden="true"
                />
              </button>
              {open &&
                tabs.map((item) => {
                  const active = tab === item
                  const Icon = TAB_ICON[item]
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
                      className={`ds-settings__tab${active ? ' is-active' : ''}`}
                      onClick={() => onSelect(item)}
                    >
                      <span className="ds-settings__tab-icon" data-nav-icon={item} aria-hidden="true">
                        <Icon size={16} strokeWidth={1.5} />
                      </span>
                      <span className="ds-settings__tab-text">{labelOf(item)}</span>
                    </button>
                  )
                })}
            </div>
          )
        })}

        {total === 0 && (
          <p className="ds-settings__nav-empty" data-nav-empty="true">
            {t('settings.nav.searchEmpty')}
          </p>
        )}
      </nav>

      <footer className="ds-settings__navfoot">
        <span className="ds-settings__navfoot-version">{`v${__APP_VERSION__}`}</span>
      </footer>
    </div>
  )
}

interface SettingsNavProps {
  tab: SettingsTab
  onSelect: (tab: SettingsTab) => void
}

/** Stateful wrapper: owns the search query and the collapsed-group set. */
export default function SettingsNav({ tab, onSelect }: SettingsNavProps): JSX.Element {
  const [query, setQuery] = useState('')
  const groups = navGroupsForMode(NAV_GROUPS, readWorkMode())
  const [collapsed, setCollapsed] = useState<ReadonlySet<NavHue>>(() => new Set<NavHue>())

  const toggleGroup = (group: NavHue): void => {
    setCollapsed((prev) => {
      const next = new Set(prev)
      if (next.has(group)) {
        next.delete(group)
      } else {
        next.add(group)
      }
      return next
    })
  }

  return (
    <SettingsNavView
      tab={tab}
      groups={groups}
      query={query}
      collapsed={collapsed}
      onQueryChange={setQuery}
      onToggleGroup={toggleGroup}
      onSelect={onSelect}
    />
  )
}
