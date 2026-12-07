import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { JSX, ReactNode } from 'react'
import { LOCALE_LABELS, useI18n } from '@/i18n'
import { getPlatformCapabilities, WINDOW_CONTROLS_RESERVED_PX } from '@/lib/platform'
import { listNotifications } from '@/api/notifications'
import { checkLatestUpdates, type UpdateCheckResult } from '@/api/updates'
import type { SessionUsage } from '@/api/chat'
import {
  motionPreferenceStore,
  themeStore,
  useMotion,
  useTheme,
} from '@/stores/themeStore'
import type { Project, ProjectGitStatus } from '@/types/swarm'
import { KovenAppIcon, KvIcon } from '@/ui/assets'
import type { KvIconName } from '@/ui/assets'
import { Badge, Button, Kbd, StatusDot, TooltipProvider, ToastProvider } from '@/ui/primitives'
import { CommandPaletteModal, type CommandPaletteItem } from './CommandPaletteModal'
import { GatewayModal } from './GatewayModal'
import { MountProjectModal, projectColorCss } from './MountProjectModal'
import { NotificationDrawer } from './NotificationDrawer'
import { UpdateModal } from './UpdateModal'

export type ShellNavTarget = 'workspace' | 'team' | 'compute' | 'extensions' | 'settings'
export type EngineConnectivity = 'connected' | 'connecting' | 'offline'

export interface AppShellProps {
  activeNav: ShellNavTarget
  onNavigate: (target: ShellNavTarget) => void
  projects: readonly Project[]
  activeProjectId: string | null
  activeSessionId?: string | null
  onSelectProject: (projectId: string) => void
  onProjectCreated?: (project: Project) => void
  gitStatus?: ProjectGitStatus | null
  onInitGit?: (projectId: string) => void
  connectivity: EngineConnectivity
  usage?: SessionUsage | null
  leadModelLabel?: string | null
  swarmActiveWorkers?: number | null
  swarmTotalCards?: number | null
  sidebar?: ReactNode
  sidebarCollapsed?: boolean
  onToggleSidebar?: () => void
  rightPane?: ReactNode
  onToggleRightPane?: () => void
  onOpenSwarm?: () => void
  onGatewayApplied?: () => void
  mountTrigger?: number
  gatewayTrigger?: number
  extraCommands?: readonly CommandPaletteItem[]
  children: ReactNode
}

function compactCount(value: number): string {
  if (value >= 1_000_000) {
    return `${(value / 1_000_000).toFixed(1)}M`
  }
  if (value >= 1000) {
    return `${(value / 1000).toFixed(value >= 10_000 ? 0 : 1)}k`
  }
  return String(value)
}

function AppShellInner({
  activeNav,
  onNavigate,
  projects,
  activeProjectId,
  activeSessionId,
  onSelectProject,
  onProjectCreated,
  gitStatus,
  onInitGit,
  connectivity,
  usage,
  leadModelLabel,
  swarmActiveWorkers,
  swarmTotalCards,
  sidebar,
  sidebarCollapsed = false,
  onToggleSidebar,
  rightPane,
  onToggleRightPane,
  onOpenSwarm,
  onGatewayApplied,
  mountTrigger,
  gatewayTrigger,
  extraCommands = [],
  children,
}: AppShellProps): JSX.Element {
  const { locale, setLocale, t } = useI18n()
  const theme = useTheme()
  const motion = useMotion()
  const caps = getPlatformCapabilities()

  const [cmdOpen, setCmdOpen] = useState(false)
  const [notifOpen, setNotifOpen] = useState(false)
  const [gatewayOpen, setGatewayOpen] = useState(false)
  const [mountOpen, setMountOpen] = useState(false)
  const [projPopoverOpen, setProjPopoverOpen] = useState(false)
  const [unreadCount, setUnreadCount] = useState(0)
  const [updateInfo, setUpdateInfo] = useState<UpdateCheckResult | null>(null)
  const [updateOpen, setUpdateOpen] = useState(false)

  useEffect(() => {
    if (mountTrigger && mountTrigger > 0) {
      setMountOpen(true)
    }
  }, [mountTrigger])

  useEffect(() => {
    if (gatewayTrigger && gatewayTrigger > 0) {
      setGatewayOpen(true)
    }
  }, [gatewayTrigger])

  const projWrapRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    if (typeof document !== 'undefined') {
      document.documentElement.dataset.platform = caps.isElectron ? 'electron' : 'web'
    }
  }, [caps.isElectron])

  // Global Cmd/Ctrl+K shortcut
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent): void => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault()
        setCmdOpen((prev) => !prev)
      }
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [])

  // Close project switcher popover on outside click
  useEffect(() => {
    if (!projPopoverOpen) {
      return
    }
    const handlePointer = (event: PointerEvent): void => {
      if (projWrapRef.current && event.target instanceof Node && !projWrapRef.current.contains(event.target)) {
        setProjPopoverOpen(false)
      }
    }
    document.addEventListener('pointerdown', handlePointer)
    return () => document.removeEventListener('pointerdown', handlePointer)
  }, [projPopoverOpen])

  // Poll unread notifications quietly when connected
  useEffect(() => {
    if (connectivity !== 'connected') {
      return
    }
    let cancelled = false
    const syncUnread = (): void => {
      void listNotifications({ limit: 1 })
        .then((res) => {
          if (!cancelled) {
            setUnreadCount(res.unread)
          }
        })
        .catch(() => undefined)
    }
    syncUnread()
    const timer = setInterval(syncUnread, 30_000)
    return () => {
      cancelled = true
      clearInterval(timer)
    }
  }, [connectivity])

  // Passive GitHub Release check on connect (best effort, 1h backend cache)
  useEffect(() => {
    if (connectivity !== 'connected') {
      return
    }
    let cancelled = false
    void checkLatestUpdates(false)
      .then((res) => {
        if (!cancelled) {
          setUpdateInfo(res)
        }
      })
      .catch(() => undefined)
    return () => {
      cancelled = true
    }
  }, [connectivity])

  const activeProject = useMemo(
    () => projects.find((item) => item.id === activeProjectId) ?? null,
    [projects, activeProjectId]
  )

  const toggleTheme = useCallback(() => {
    themeStore.setPreference(theme.resolved === 'dark' ? 'light' : 'dark')
  }, [theme.resolved])

  const toggleLanguage = useCallback(() => {
    setLocale(locale === 'zh-CN' ? 'en-US' : 'zh-CN')
  }, [locale, setLocale])

  const toggleMotion = useCallback(() => {
    motionPreferenceStore.setPreference(motion.reduced ? 'full' : 'reduce')
  }, [motion.reduced])

  const commandItems = useMemo<CommandPaletteItem[]>(() => {
    const list: CommandPaletteItem[] = [
      {
        id: 'nav-workspace',
        group: t('v5.cmd.groupNav'),
        icon: 'workbench',
        label: t('v5.shell.navWorkspace'),
        meta: 'G W',
        run: () => onNavigate('workspace'),
      },
      {
        id: 'nav-team',
        group: t('v5.cmd.groupNav'),
        icon: 'team',
        label: t('v5.shell.navTeam'),
        meta: 'G T',
        run: () => onNavigate('team'),
      },
      {
        id: 'nav-compute',
        group: t('v5.cmd.groupNav'),
        icon: 'cpu',
        label: t('v5.shell.navCompute'),
        meta: 'G C',
        run: () => onNavigate('compute'),
      },
      {
        id: 'nav-extensions',
        group: t('v5.cmd.groupNav'),
        icon: 'extensions',
        label: t('v5.shell.navExtensions'),
        meta: 'G E',
        run: () => onNavigate('extensions'),
      },
      {
        id: 'nav-settings',
        group: t('v5.cmd.groupNav'),
        icon: 'settings',
        label: t('v5.shell.navSettings'),
        meta: 'G S',
        run: () => onNavigate('settings'),
      },
    ]

    if (onOpenSwarm !== undefined) {
      list.push({
        id: 'act-swarm',
        group: t('v5.cmd.groupActions'),
        icon: 'swarm',
        label: t('v5.cmd.openSwarm'),
        meta: '/swarm',
        run: onOpenSwarm,
      })
    }

    list.push(
      {
        id: 'act-mount-project',
        group: t('v5.cmd.groupActions'),
        icon: 'plus',
        label: t('v5.shell.mountProject'),
        run: () => setMountOpen(true),
      },
      {
        id: 'act-gateway',
        group: t('v5.cmd.groupActions'),
        icon: 'gateway',
        label: t('v5.shell.gatewayTitle'),
        run: () => setGatewayOpen(true),
      },
      {
        id: 'pref-theme',
        group: t('v5.cmd.groupPrefs'),
        icon: theme.resolved === 'dark' ? 'sun' : 'moon',
        label: t('v5.cmd.toggleTheme'),
        meta: 'THEME',
        run: toggleTheme,
      },
      {
        id: 'pref-lang',
        group: t('v5.cmd.groupPrefs'),
        icon: 'languages',
        label: t('v5.cmd.toggleLang'),
        meta: 'I18N',
        run: toggleLanguage,
      },
      {
        id: 'pref-motion',
        group: t('v5.cmd.groupPrefs'),
        icon: 'pulse',
        label: t('v5.cmd.toggleMotion'),
        meta: motion.reduced ? 'REDUCED' : 'STANDARD',
        run: toggleMotion,
      }
    )

    for (const proj of projects) {
      list.push({
        id: `proj-${proj.id}`,
        group: t('v5.cmd.groupProjects'),
        icon: (proj.icon as KvIconName | undefined) || (proj.id === 'default' ? 'compass' : 'folder-code'),
        label: proj.id === 'default' ? t('v5.shell.defaultWorkspace') : proj.name,
        meta: proj.root_path,
        run: () => {
          onSelectProject(proj.id)
          onNavigate('workspace')
        },
      })
    }

    for (const extra of extraCommands) {
      list.push(extra)
    }

    return list
  }, [
    extraCommands,
    motion.reduced,
    onNavigate,
    onOpenSwarm,
    onSelectProject,
    projects,
    t,
    theme.resolved,
    toggleLanguage,
    toggleMotion,
    toggleTheme,
  ])

  const connTone =
    connectivity === 'connected' ? 'ok' : connectivity === 'connecting' ? 'warn' : 'danger'
  const connLabel =
    connectivity === 'connected'
      ? t('v5.shell.statusConnected')
      : connectivity === 'connecting'
        ? t('v5.shell.statusConnecting')
        : t('v5.shell.statusOffline')

  // Measured context telemetry: never fabricate 0 when backend reports null/unavailable
  const usedTokens = usage?.context?.used_tokens ?? null
  const windowTokens = usage?.context?.window ?? null
  const ratioPct =
    usage?.context?.ratio !== null && usage?.context?.ratio !== undefined
      ? Math.min(100, Math.max(0, Math.round(usage.context.ratio * 100)))
      : null
  const baselinePrefix = usage?.context?.baseline === 'estimated' ? '~' : ''
  const contextText =
    usedTokens === null
      ? t('v5.common.unknown')
      : windowTokens !== null
        ? `${baselinePrefix}${compactCount(usedTokens)} / ${compactCount(windowTokens)}`
        : `${baselinePrefix}${compactCount(usedTokens)} / ${t('v5.common.unknown')}`

  const resolvedModelText =
    leadModelLabel && leadModelLabel.trim().length > 0
      ? leadModelLabel
      : usage?.model?.model
        ? usage.model.provider
          ? `${usage.model.provider} / ${usage.model.model}`
          : usage.model.model
        : t('v5.common.unknown')

  const railItems: Array<{ id: ShellNavTarget; icon: KvIconName; label: string }> = [
    { id: 'workspace', icon: 'workbench', label: t('v5.shell.navWorkspace') },
    { id: 'team', icon: 'team', label: t('v5.shell.navTeam') },
    { id: 'compute', icon: 'cpu', label: t('v5.shell.navCompute') },
    { id: 'extensions', icon: 'extensions', label: t('v5.shell.navExtensions') },
    { id: 'settings', icon: 'settings', label: t('v5.shell.navSettings') },
  ]

  return (
    <TooltipProvider>
      <div className="kv-app">
        <header className="kv-titlebar" data-ds-titlebar="">
          <div className="kv-titlebar__left">
            <div className="kv-traffic-lights" aria-hidden="true">
              <span className="kv-traffic-dot" />
              <span className="kv-traffic-dot" />
              <span className="kv-traffic-dot" />
            </div>

            <button
              type="button"
              className="kv-titlebar__brand"
              style={{ border: 0, background: 'transparent', cursor: 'pointer' }}
              onClick={() => onNavigate('workspace')}
            >
              <KovenAppIcon size={20} />
              <span className="kv-titlebar__brand-name">Koven</span>
            </button>

            <span className="kv-titlebar__sep" />

            <div ref={projWrapRef} style={{ position: 'relative' }} data-no-drag="">
              <button
                type="button"
                className="kv-proj-trigger"
                aria-expanded={projPopoverOpen}
                onClick={() => setProjPopoverOpen((prev) => !prev)}
              >
                <span
                  className="kv-proj-swatch"
                  style={{ background: projectColorCss(activeProject?.color) }}
                />
                <span className="kv-proj-trigger__name">
                  {activeProject
                    ? activeProject.id === 'default'
                      ? t('v5.shell.defaultWorkspace')
                      : activeProject.name
                    : t('v5.shell.defaultWorkspace')}
                </span>
                <KvIcon name="chevron-down" size={12} />
              </button>

              <div
                className={`kv-popover${projPopoverOpen ? ' is-open' : ''}`}
                style={{ left: 0, top: 34 }}
              >
                <div className="kv-popover__head">
                  <span className="kv-popover__title">{t('v5.shell.projectsTitle')}</span>
                  <Button
                    size="xs"
                    variant="ghost"
                    onClick={() => {
                      setProjPopoverOpen(false)
                      setMountOpen(true)
                    }}
                  >
                    <KvIcon name="plus" size={12} />
                    <span>{t('v5.shell.mountProject')}</span>
                  </Button>
                </div>
                {projects.map((proj) => {
                  const selected = proj.id === activeProjectId
                  const isDefault = proj.id === 'default'
                  return (
                    <button
                      key={proj.id}
                      type="button"
                      className={`kv-popover__item${selected ? ' is-active' : ''}`}
                      onClick={() => {
                        setProjPopoverOpen(false)
                        onSelectProject(proj.id)
                      }}
                    >
                      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
                        <span
                          className="kv-proj-swatch"
                          style={{ background: projectColorCss(proj.color) }}
                        />
                        <KvIcon
                          name={
                            (proj.icon as KvIconName | undefined) ||
                            (isDefault ? 'compass' : 'folder-code')
                          }
                          size={14}
                        />
                        <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                          {isDefault ? t('v5.shell.defaultWorkspace') : proj.name}
                        </span>
                      </span>
                      {selected ? <KvIcon name="check" size={13} /> : null}
                    </button>
                  )
                })}
              </div>
            </div>

            {gitStatus && gitStatus.vcs_type === 'git' ? (
              <span
                className="kv-branch-pill"
                data-tooltip={
                  gitStatus.unborn_head
                    ? t('v5.shell.branchUnborn')
                    : gitStatus.is_dirty
                      ? t('v5.shell.branchDirty')
                      : t('v5.shell.branchClean')
                }
              >
                <KvIcon name="git-branch" size={12} />
                <span>{gitStatus.current_branch || gitStatus.default_base_branch || t('v5.common.unknown')}</span>
                {gitStatus.is_dirty ? <span className="kv-branch-pill__dirty">*</span> : null}
              </span>
            ) : activeProject && activeProject.vcs_type === 'plain' && onInitGit ? (
              <Button
                size="xs"
                variant="ghost"
                onClick={() => onInitGit(activeProject.id)}
                tooltip={t('v5.shell.plainDir')}
              >
                <KvIcon name="git-branch" size={12} />
                <span>{t('v5.shell.initGit')}</span>
              </Button>
            ) : null}
          </div>

          <div className="kv-titlebar__center" data-no-drag="">
            <button
              type="button"
              className="kv-cmd-trigger"
              onClick={() => setCmdOpen(true)}
            >
              <span className="kv-cmd-trigger__left">
                <KvIcon name="search" size={12} />
                <span>{t('v5.shell.searchCmd')}</span>
              </span>
              <Kbd>Ctrl K</Kbd>
            </button>
          </div>

          <div className="kv-titlebar__right" data-no-drag="">
            <Badge tone={caps.isElectron ? 'neutral' : 'info'}>
              <KvIcon name={caps.isElectron ? 'desktop' : 'globe'} size={11} />
              <span>{caps.isElectron ? t('v5.shell.platformDesktop') : t('v5.shell.platformWeb')}</span>
            </Badge>

            <Button
              size="sm"
              variant="ghost"
              iconOnly
              className="kv-bell-btn"
              tooltip={t('v5.shell.notifications')}
              aria-label={t('v5.shell.notifications')}
              onClick={() => setNotifOpen(true)}
            >
              <KvIcon name="bell" size={15} />
              <span className={`kv-bell-count${unreadCount <= 0 ? ' is-zero' : ''}`}>
                {unreadCount > 99 ? '99+' : unreadCount}
              </span>
            </Button>

            <Button
              size="sm"
              variant="ghost"
              iconOnly
              tooltip={theme.resolved === 'dark' ? t('v5.shell.themeDark') : t('v5.shell.themeLight')}
              aria-label={theme.resolved === 'dark' ? t('v5.shell.themeDark') : t('v5.shell.themeLight')}
              onClick={toggleTheme}
            >
              <KvIcon name={theme.resolved === 'dark' ? 'sun' : 'moon'} size={15} />
            </Button>

            <Button
              size="sm"
              variant="ghost"
              tooltip={t('v5.shell.langToggle')}
              onClick={toggleLanguage}
            >
              <KvIcon name="languages" size={14} />
              <span className="kv-mono">{LOCALE_LABELS[locale]}</span>
            </Button>

            <div
              className="kv-titlebar__reserved"
              data-ds-titlebar-reserved=""
              style={{ width: WINDOW_CONTROLS_RESERVED_PX }}
              aria-hidden="true"
            />
          </div>
        </header>

        <div className="kv-app__body">
          <nav className="kv-rail" aria-label={t('v5.cmd.groupNav')}>
            <div className="kv-rail__group">
              {railItems.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  className={`kv-rail-link${activeNav === item.id ? ' is-active' : ''}`}
                  data-tooltip={item.label}
                  aria-label={item.label}
                  aria-current={activeNav === item.id ? 'page' : undefined}
                  onClick={() => onNavigate(item.id)}
                >
                  <KvIcon name={item.icon} size={17} />
                </button>
              ))}
            </div>

            <div className="kv-rail__group">
              {onToggleSidebar ? (
                <button
                  type="button"
                  className="kv-rail-link"
                  data-tooltip={t('v5.shell.toggleSidebar')}
                  aria-label={t('v5.shell.toggleSidebar')}
                  onClick={onToggleSidebar}
                >
                  <KvIcon name="sidebar" size={17} />
                </button>
              ) : null}
              {onToggleRightPane ? (
                <button
                  type="button"
                  className="kv-rail-link"
                  data-tooltip={t('v5.shell.toggleRightPane')}
                  aria-label={t('v5.shell.toggleRightPane')}
                  onClick={onToggleRightPane}
                >
                  <KvIcon name="panel-right" size={17} />
                </button>
              ) : null}
              <button
                type="button"
                className="kv-rail-link"
                data-tooltip={t('v5.shell.gatewayTitle')}
                aria-label={t('v5.shell.gatewayTitle')}
                onClick={() => setGatewayOpen(true)}
              >
                <KvIcon name="gateway" size={17} />
                <span
                  className="kv-rail-dot"
                  style={{
                    background:
                      connectivity === 'connected'
                        ? 'var(--status-ok)'
                        : connectivity === 'connecting'
                          ? 'var(--status-warn)'
                          : 'var(--status-danger)',
                  }}
                />
              </button>
            </div>
          </nav>

          {sidebar ? (
            <aside className={`kv-sidebar${sidebarCollapsed ? ' is-collapsed' : ''}`}>
              {sidebar}
            </aside>
          ) : null}

          <main className="kv-stage">{children}</main>

          {rightPane ?? null}
        </div>

        <footer className="kv-statusbar">
          <div className="kv-statusbar__left">
            <button
              type="button"
              className="kv-status-pill"
              onClick={() => setGatewayOpen(true)}
            >
              <StatusDot tone={connTone} />
              <span>{connLabel}</span>
            </button>

            <span className="kv-statusbar__sep" />

            <div className="kv-ctx-meter">
              <span>{t('v5.shell.contextLabel')}</span>
              <div className="kv-ctx-meter__bar" aria-hidden="true">
                <div
                  className={`kv-ctx-meter__fill${ratioPct !== null && ratioPct >= 85 ? ' is-danger' : ratioPct !== null && ratioPct >= 70 ? ' is-warn' : ''}`}
                  style={{ width: `${ratioPct ?? 0}%` }}
                />
              </div>
              <span className="kv-mono">{contextText}</span>
            </div>

            <span className="kv-statusbar__sep" />

            <span className="kv-status-pill" style={{ cursor: 'default' }}>
              <KvIcon name="cpu" size={12} />
              <span>{t('v5.shell.leadModel')}:</span>
              <span className="kv-mono">{resolvedModelText}</span>
            </span>
          </div>

          <div className="kv-statusbar__right">
            <button
              type="button"
              className="kv-status-pill"
              onClick={onOpenSwarm}
              disabled={!onOpenSwarm}
            >
              <KvIcon name="swarm" size={12} />
              <span>
                {swarmActiveWorkers !== null &&
                swarmActiveWorkers !== undefined &&
                swarmTotalCards !== null &&
                swarmTotalCards !== undefined &&
                swarmTotalCards > 0
                  ? t('v5.shell.swarmActive', {
                      active: swarmActiveWorkers,
                      total: swarmTotalCards,
                    })
                  : t('v5.shell.swarmIdle')}
              </span>
            </button>

            <span className="kv-statusbar__sep" />

            <button
              type="button"
              className="kv-status-pill"
              data-tooltip={t('v5.shell.motionToggleTip')}
              onClick={toggleMotion}
            >
              <KvIcon name="pulse" size={12} />
              <span>{motion.reduced ? t('v5.shell.motionReduced') : t('v5.shell.motionStandard')}</span>
            </button>

            {updateInfo?.update_available && updateInfo.latest ? (
              <>
                <span className="kv-statusbar__sep" />
                <button
                  type="button"
                  className="kv-status-pill"
                  style={{ color: 'var(--accent-text)', fontWeight: 600 }}
                  onClick={() => setUpdateOpen(true)}
                >
                  <KvIcon name="refresh" size={12} />
                  <span>{t('v5.update.availablePill', { version: updateInfo.latest })}</span>
                </button>
              </>
            ) : null}
          </div>
        </footer>

        <CommandPaletteModal
          open={cmdOpen}
          onClose={() => setCmdOpen(false)}
          items={commandItems}
        />

        <NotificationDrawer
          open={notifOpen}
          onClose={() => setNotifOpen(false)}
          onUnreadChange={setUnreadCount}
          sessionId={activeSessionId}
        />

        <GatewayModal
          open={gatewayOpen}
          onClose={() => setGatewayOpen(false)}
          onApplied={onGatewayApplied}
        />

        <MountProjectModal
          open={mountOpen}
          onClose={() => setMountOpen(false)}
          onCreated={(proj) => {
            onProjectCreated?.(proj)
          }}
        />

        <UpdateModal
          open={updateOpen}
          info={updateInfo}
          onClose={() => setUpdateOpen(false)}
        />
      </div>
    </TooltipProvider>
  )
}

export function AppShell(props: AppShellProps): JSX.Element {
  return (
    <ToastProvider>
      <AppShellInner {...props} />
    </ToastProvider>
  )
}
