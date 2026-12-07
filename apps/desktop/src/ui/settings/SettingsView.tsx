import type { JSX } from 'react'
import { useT } from '@/i18n'
import { KvIcon, type KvIconName } from '@/ui/assets'
import type { ShellNavTarget } from '@/ui/shell'
import { ComputeProvidersPage } from './ComputeProvidersPage'
import { ExtensionsMemoryPage } from './ExtensionsMemoryPage'
import { GeneralSystemPage } from './GeneralSystemPage'
import { TeamRolesPage } from './TeamRolesPage'

export type SettingsSection = Exclude<ShellNavTarget, 'workspace'>

export interface SettingsSidebarProps {
  section: SettingsSection
  onSelectSection: (section: SettingsSection) => void
  onBackToWorkspace: () => void
}

export function SettingsSidebarSlot({
  section,
  onSelectSection,
  onBackToWorkspace,
}: SettingsSidebarProps): JSX.Element {
  const t = useT()

  const items: ReadonlyArray<{ id: SettingsSection; icon: KvIconName; label: string }> = [
    { id: 'team', icon: 'team', label: t('v5.cfg.tabTeam') },
    { id: 'compute', icon: 'cpu', label: t('v5.cfg.tabCompute') },
    { id: 'extensions', icon: 'extensions', label: t('v5.cfg.tabExtensions') },
    { id: 'settings', icon: 'settings', label: t('v5.cfg.tabGeneral') },
  ]

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%', padding: 8, gap: 4 }}>
      <div className="kv-sidebar__section-label">{t('v5.cfg.title')}</div>
      {items.map((item) => (
        <button
          key={item.id}
          type="button"
          className={`cfg-role-tab${section === item.id ? ' is-active' : ''}`}
          onClick={() => onSelectSection(item.id)}
        >
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
            <KvIcon name={item.icon} size={14} />
            <span style={{ fontSize: 12.5, fontWeight: 500 }}>{item.label}</span>
          </span>
        </button>
      ))}
      <div style={{ flex: 1 }} />
      <button type="button" className="cfg-role-tab" onClick={onBackToWorkspace}>
        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
          <KvIcon name="workbench" size={14} />
          <span style={{ fontSize: 12.5 }}>{t('v5.shell.navWorkspace')}</span>
        </span>
      </button>
    </div>
  )
}

export interface SettingsStageProps {
  section: SettingsSection
}

export function SettingsStageSlot({ section }: SettingsStageProps): JSX.Element {
  const t = useT()

  const title =
    section === 'team'
      ? t('v5.cfg.tabTeam')
      : section === 'compute'
        ? t('v5.cfg.tabCompute')
        : section === 'extensions'
          ? t('v5.cfg.tabExtensions')
          : t('v5.cfg.tabGeneral')

  return (
    <div style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
      <div className="cfg-head">
        <div className="cfg-head__title">
          <KvIcon name="settings" size={14} />
          <span>{title}</span>
        </div>
      </div>
      <div className="cfg-scroll">
        {section === 'team' ? <TeamRolesPage /> : null}
        {section === 'compute' ? <ComputeProvidersPage /> : null}
        {section === 'extensions' ? <ExtensionsMemoryPage /> : null}
        {section === 'settings' ? <GeneralSystemPage /> : null}
      </div>
    </div>
  )
}
