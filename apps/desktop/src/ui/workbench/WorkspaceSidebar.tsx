import { useMemo, useState } from 'react'
import type { JSX, MouseEvent } from 'react'
import {
  archiveSession,
  batchSessions,
  deleteProject,
  deleteSession,
  forkSwarmSession,
  initProjectGit,
  patchSessionTitle,
} from '@/api/sidebar'
import { compactSession, exportSession, pruneSession } from '@/api/chat'
import { openInExplorer, openInTerminal } from '@/lib/platform'
import { useT } from '@/i18n'
import type { Project, ProjectGitStatus, SwarmSession } from '@/types/swarm'
import { KvIcon } from '@/ui/assets'
import type { KvIconName } from '@/ui/assets'
import {
  Badge,
  Button,
  Checkbox,
  ContextMenu,
  type ContextMenuItem,
  SearchInput,
  Switch,
  useToast,
} from '@/ui/primitives'
import { projectColorCss } from '@/ui/shell'

export interface WorkspaceSidebarProps {
  projects: readonly Project[]
  activeProjectId: string | null
  sessions: readonly SwarmSession[]
  defaultSessions?: readonly SwarmSession[]
  activeSessionId: string | null
  gitStatusByProject: Readonly<Record<string, ProjectGitStatus>>
  showArchived: boolean
  onToggleShowArchived: (next: boolean) => void
  onSelectProject: (projectId: string) => void
  onSelectSession: (projectId: string, sessionId: string) => void
  onCreateSession: (projectId: string) => Promise<void> | void
  onOpenMountProject: () => void
  onRefreshProjects: () => Promise<void> | void
  onRefreshSessions: () => Promise<void> | void
  onRefreshSnapshot?: () => Promise<void> | void
}

function projectIconName(icon?: string): KvIconName {
  switch (icon) {
    case 'cube':
    case 'database':
    case 'layers':
    case 'cpu':
    case 'compass':
    case 'folder-code':
      return icon
    default:
      return 'folder-code'
  }
}

export function WorkspaceSidebar({
  projects,
  activeProjectId,
  sessions,
  defaultSessions: defaultSessionsProp,
  activeSessionId,
  gitStatusByProject,
  showArchived,
  onToggleShowArchived,
  onSelectProject,
  onSelectSession,
  onCreateSession,
  onOpenMountProject,
  onRefreshProjects,
  onRefreshSessions,
  onRefreshSnapshot,
}: WorkspaceSidebarProps): JSX.Element {
  const t = useT()
  const { toast } = useToast()

  const [filterQuery, setFilterQuery] = useState('')
  const [collapsedProjects, setCollapsedProjects] = useState<Record<string, boolean>>({})
  const [batchMode, setBatchMode] = useState(false)
  const [selectedIds, setSelectedIds] = useState<Record<string, boolean>>({})
  const [renamingId, setRenamingId] = useState<string | null>(null)
  const [renameDraft, setRenameDraft] = useState('')
  const [menuState, setMenuState] = useState<{
    open: boolean
    x: number
    y: number
    items: ContextMenuItem[]
  }>({ open: false, x: 0, y: 0, items: [] })

  const visibleProjects = useMemo(
    () => projects.filter((p) => p.id !== 'default'),
    [projects]
  )
  const activeProject = useMemo(
    () => visibleProjects.find((p) => p.id === activeProjectId) ?? null,
    [visibleProjects, activeProjectId]
  )
  const activeSession = useMemo(
    () => sessions.find((s) => s.id === activeSessionId) ?? null,
    [sessions, activeSessionId]
  )

  const selectedIdList = useMemo(
    () => Object.keys(selectedIds).filter((id) => selectedIds[id]),
    [selectedIds]
  )

  const visibleSessions = useMemo(() => {
    const q = filterQuery.trim().toLowerCase()
    return sessions.filter((s) => {
      if (!showArchived && s.archived_at !== null && s.archived_at !== undefined) {
        return false
      }
      if (!q) {
        return true
      }
      return (s.title || t('v5.ws.untitledSession')).toLowerCase().includes(q)
    })
  }, [sessions, showArchived, filterQuery, t])

  const commitRename = async (sessionId: string): Promise<void> => {
    const trimmed = renameDraft.trim()
    setRenamingId(null)
    if (!trimmed) {
      return
    }
    try {
      await patchSessionTitle(sessionId, trimmed)
      await onRefreshSessions()
    } catch (err) {
      toast({
        tone: 'danger',
        title: t('v5.ws.rename'),
        description: err instanceof Error ? err.message : String(err),
      })
    }
  }

  const handleBatchAction = async (action: 'archive' | 'delete'): Promise<void> => {
    if (selectedIdList.length === 0) {
      return
    }
    try {
      await batchSessions(selectedIdList, action)
      setSelectedIds({})
      setBatchMode(false)
      await onRefreshSessions()
    } catch (err) {
      toast({
        tone: 'danger',
        title: action === 'delete' ? t('v5.ws.batchDelete') : t('v5.ws.batchArchive'),
        description: err instanceof Error ? err.message : String(err),
      })
    }
  }

  const openSessionContextMenu = (e: MouseEvent, session: SwarmSession): void => {
    e.preventDefault()
    e.stopPropagation()
    const isArchived = session.archived_at !== null && session.archived_at !== undefined
    const items: ContextMenuItem[] = [
      {
        id: 'rename',
        label: t('v5.ws.rename'),
        icon: 'rename',
        onSelect: () => {
          setRenamingId(session.id)
          setRenameDraft(session.title || '')
        },
      },
      {
        id: 'fork',
        label: t('v5.ws.fork'),
        icon: 'fork',
        onSelect: async () => {
          const forked = await forkSwarmSession(session.id, {})
          await onRefreshSessions()
          onSelectSession(forked.project_id, forked.id)
          toast({ tone: 'ok', title: t('v5.chat.forkSuccess') })
        },
      },
      {
        id: 'compact',
        label: t('v5.chat.compact'),
        icon: 'compress',
        separatorBefore: true,
        onSelect: async () => {
          await compactSession(session.id)
          toast({ tone: 'ok', title: t('v5.chat.compactDone') })
          await onRefreshSnapshot?.()
        },
      },
      {
        id: 'prune',
        label: t('v5.chat.prune'),
        icon: 'prune',
        onSelect: async () => {
          await pruneSession(session.id)
          toast({ tone: 'ok', title: t('v5.chat.pruneDone') })
          await onRefreshSnapshot?.()
        },
      },
      {
        id: 'export',
        label: t('v5.chat.export'),
        icon: 'export',
        onSelect: async () => {
          const res = await exportSession(session.id, 'md')
          toast({
            tone: 'ok',
            title: t('v5.chat.exportDone'),
            description: res.path ?? res.reason,
          })
        },
      },
      {
        id: 'archive',
        label: isArchived ? t('v5.ws.unarchive') : t('v5.ws.archive'),
        icon: 'archive',
        separatorBefore: true,
        onSelect: async () => {
          await archiveSession(session.id, !isArchived)
          await onRefreshSessions()
        },
      },
      {
        id: 'delete',
        label: t('v5.ws.deleteSession'),
        icon: 'trash',
        danger: true,
        onSelect: async () => {
          await deleteSession(session.id)
          await onRefreshSessions()
        },
      },
    ]
    setMenuState({ open: true, x: e.clientX, y: e.clientY, items })
  }

  const openProjectContextMenu = (e: MouseEvent, project: Project): void => {
    e.preventDefault()
    e.stopPropagation()
    const git = gitStatusByProject[project.id]
    const isGit = (git?.vcs_type ?? project.vcs_type) === 'git'
    const items: ContextMenuItem[] = [
      {
        id: 'new-session',
        label: t('v5.ws.newSession'),
        icon: 'plus',
        onSelect: () => {
          void onCreateSession(project.id)
        },
      },
      {
        id: 'explorer',
        label: t('v5.ws.openExplorer'),
        icon: 'folder-open',
        separatorBefore: true,
        onSelect: () => {
          void openInExplorer(project.root_path)
        },
      },
      {
        id: 'terminal',
        label: t('v5.ws.openTerminal'),
        icon: 'terminal',
        onSelect: () => {
          void openInTerminal(project.root_path)
        },
      },
    ]
    if (!isGit) {
      items.push({
        id: 'init-git',
        label: t('v5.ws.initGit'),
        icon: 'git-branch',
        onSelect: async () => {
          await initProjectGit(project.id)
          await onRefreshProjects()
        },
      })
    }
    if (project.id !== 'default') {
      items.push({
        id: 'remove',
        label: t('v5.ws.unmountProject'),
        icon: 'trash',
        danger: true,
        separatorBefore: true,
        onSelect: async () => {
          await deleteProject(project.id)
          await onRefreshProjects()
        },
      })
    }
    setMenuState({ open: true, x: e.clientX, y: e.clientY, items })
  }

  const hasDefaultProject = useMemo(
    () => projects.some((p) => p.id === 'default'),
    [projects]
  )

  const resolvedDefaultSessions = useMemo(() => {
    const source =
      activeProjectId === 'default'
        ? sessions.filter((s) => !s.project_id || s.project_id === 'default')
        : defaultSessionsProp !== undefined
          ? defaultSessionsProp
          : sessions.filter((s) => s.project_id === 'default')
    const q = filterQuery.trim().toLowerCase()
    return source.filter((s) => {
      if (!showArchived && s.archived_at !== null && s.archived_at !== undefined) {
        return false
      }
      if (!q) {
        return true
      }
      return (s.title || t('v5.ws.untitledSession')).toLowerCase().includes(q)
    })
  }, [activeProjectId, sessions, defaultSessionsProp, showArchived, filterQuery, t])

  const quickChatTargetId = useMemo(
    () => (hasDefaultProject ? 'default' : visibleProjects[0]?.id ?? 'default'),
    [hasDefaultProject, visibleProjects]
  )

  const rawFooterPath =
    activeSession?.worktree_path ||
    activeSession?.workspace_path ||
    activeProject?.root_path ||
    ''
  const footerPath =
    rawFooterPath && !/[\\/]workspaces[\\/]default$/i.test(rawFooterPath.replace(/[\\/]+$/, ''))
      ? rawFooterPath
      : ''

  const handleRemoveProject = async (projectId: string): Promise<void> => {
    try {
      await deleteProject(projectId)
      await onRefreshProjects()
    } catch (err) {
      toast({
        tone: 'danger',
        title: t('v5.ws.unmountProject'),
        description: err instanceof Error ? err.message : String(err),
      })
    }
  }

  const renderSessionRow = (projectId: string, session: SwarmSession): JSX.Element => {
    const active = session.id === activeSessionId
    const isFork = Boolean(session.parent_session_id)
    const isArchived = session.archived_at !== null && session.archived_at !== undefined
    const isEditing = renamingId === session.id

    return (
      <div
        key={session.id}
        className={`ws-session-item${active ? ' is-active' : ''}${isFork ? ' is-fork' : ''}`}
        onClick={() => {
          if (!batchMode && !isEditing) {
            onSelectSession(projectId, session.id)
          }
        }}
        onContextMenu={(e) => openSessionContextMenu(e, session)}
      >
        <div className="ws-session-item__top">
          {batchMode ? (
            <span onClick={(e) => e.stopPropagation()}>
              <Checkbox
                checked={Boolean(selectedIds[session.id])}
                ariaLabel={session.title || t('v5.ws.untitledSession')}
                onChange={(checked) =>
                  setSelectedIds((prev) => ({
                    ...prev,
                    [session.id]: checked,
                  }))
                }
              />
            </span>
          ) : (
            <KvIcon
              name={session.agent_mode === 'collab' ? 'swarm' : 'workbench'}
              size={12}
            />
          )}
          {isEditing ? (
            <input
              type="text"
              className="ws-session-rename-input"
              value={renameDraft}
              autoFocus
              onChange={(e) => setRenameDraft(e.target.value)}
              onClick={(e) => e.stopPropagation()}
              onBlur={() => void commitRename(session.id)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault()
                  void commitRename(session.id)
                } else if (e.key === 'Escape') {
                  setRenamingId(null)
                }
              }}
            />
          ) : (
            <span className="ws-session-item__title">
              {session.title || t('v5.ws.untitledSession')}
            </span>
          )}
        </div>

        <div className="ws-session-item__meta">
          <span>
            {session.agent_mode === 'collab'
              ? t('v5.ws.modeCollab')
              : t('v5.ws.modeChat')}
          </span>
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
            {session.cards && session.cards.total > 0 ? (
              <Badge tone="neutral">
                {session.cards.done}/{session.cards.total}
              </Badge>
            ) : null}
            {isArchived ? <Badge tone="warn">{t('v5.ws.archive')}</Badge> : null}
          </span>
        </div>

        {!isEditing && !batchMode ? (
          <div
            className="ws-session-item__actions"
            onClick={(e) => e.stopPropagation()}
          >
            <Button
              size="xs"
              variant="ghost"
              iconOnly
              tooltip={t('v5.ws.rename')}
              aria-label={t('v5.ws.rename')}
              onClick={() => {
                setRenamingId(session.id)
                setRenameDraft(session.title || '')
              }}
            >
              <KvIcon name="rename" size={11} />
            </Button>
            <Button
              size="xs"
              variant="ghost"
              iconOnly
              tooltip={t('v5.ws.fork')}
              aria-label={t('v5.ws.fork')}
              onClick={async () => {
                const forked = await forkSwarmSession(session.id, {})
                await onRefreshSessions()
                onSelectSession(forked.project_id, forked.id)
                toast({ tone: 'ok', title: t('v5.chat.forkSuccess') })
              }}
            >
              <KvIcon name="fork" size={11} />
            </Button>
            <Button
              size="xs"
              variant="ghost"
              iconOnly
              tooltip={t('v5.ws.deleteSession')}
              aria-label={t('v5.ws.deleteSession')}
              onClick={async () => {
                await deleteSession(session.id)
                await onRefreshSessions()
              }}
            >
              <KvIcon name="trash" size={11} />
            </Button>
          </div>
        ) : null}
      </div>
    )
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0 }}>
      <div className="ws-sidebar-top-action">
        <Button size="sm" variant="secondary" onClick={onOpenMountProject}>
          <KvIcon name="plus" size={13} />
          <span>{t('v5.ws.mountProject')}</span>
        </Button>
        <Button
          size="sm"
          variant="ghost"
          onClick={() => void onCreateSession(quickChatTargetId)}
        >
          <KvIcon name="plus" size={13} />
          <span>{t('v5.ws.newChat')}</span>
        </Button>
      </div>

      <div className="ws-sidebar-controls">
        <SearchInput
          value={filterQuery}
          onValueChange={setFilterQuery}
          clearLabel={t('v5.common.clear')}
          placeholder={t('v5.ws.filterPlaceholder')}
        />
        <div className="ws-sidebar-filter-row">
          <Switch
            checked={showArchived}
            onChange={onToggleShowArchived}
            label={t('v5.ws.showArchived')}
          />
          <Button
            size="xs"
            variant={batchMode ? 'primary' : 'ghost'}
            onClick={() => {
              setBatchMode((prev) => !prev)
              setSelectedIds({})
            }}
          >
            {batchMode ? t('v5.ws.batchDone') : t('v5.ws.batchSelect')}
          </Button>
        </div>

        {batchMode && selectedIdList.length > 0 ? (
          <div className="ws-batch-bar">
            <span>{t('v5.ws.batchCount', { count: selectedIdList.length })}</span>
            <div className="ws-batch-bar__actions">
              <Button size="xs" variant="ghost" onClick={() => void handleBatchAction('archive')}>
                {t('v5.ws.batchArchive')}
              </Button>
              <Button size="xs" variant="danger" onClick={() => void handleBatchAction('delete')}>
                {t('v5.ws.batchDelete')}
              </Button>
            </div>
          </div>
        ) : null}
      </div>

      <div style={{ flex: 1, minHeight: 0, overflowY: 'auto', padding: '6px 6px 10px' }}>
        {hasDefaultProject || resolvedDefaultSessions.length > 0 ? (
          <div className="ws-quick-chats">
            <div className="ws-quick-chats__head">
              <span>{t('v5.ws.quickChats')}</span>
              <Button
                size="xs"
                variant="ghost"
                iconOnly
                tooltip={t('v5.ws.newChat')}
                aria-label={t('v5.ws.newChat')}
                onClick={() => void onCreateSession(quickChatTargetId)}
              >
                <KvIcon name="plus" size={12} />
              </Button>
            </div>
            <div className="ws-quick-chats__list">
              {resolvedDefaultSessions.length === 0 ? (
                <div className="ws-tree-empty">{t('v5.ws.noSessions')}</div>
              ) : (
                resolvedDefaultSessions.map((session) => renderSessionRow('default', session))
              )}
            </div>
          </div>
        ) : null}

        {visibleProjects.length === 0 && resolvedDefaultSessions.length === 0 ? (
          <div className="ws-empty-state">
            <KvIcon name="projects" size={18} />
            <span>{t('v5.ws.noProjects')}</span>
          </div>
        ) : (
          visibleProjects.map((proj) => {
            const isActiveProj = proj.id === activeProjectId
            const isCollapsed = Boolean(collapsedProjects[proj.id])
            const git = gitStatusByProject[proj.id]
            const isGit = (git?.vcs_type ?? proj.vcs_type) === 'git'
            const branchLabel = git?.current_branch || proj.default_base_branch || ''
            const projSessions = isActiveProj
              ? visibleSessions
              : visibleSessions.filter((s) => s.project_id === proj.id)

            return (
              <div
                key={proj.id}
                className={`ws-tree-group${isCollapsed ? ' is-collapsed' : ''}`}
              >
                <div
                  className={`ws-tree-group__head${isActiveProj ? ' is-active-proj' : ''}`}
                  onContextMenu={(e) => openProjectContextMenu(e, proj)}
                >
                  <button
                    type="button"
                    className="ws-tree-group__toggle"
                    onClick={() => {
                      if (!isActiveProj) {
                        onSelectProject(proj.id)
                      } else {
                        setCollapsedProjects((prev) => ({
                          ...prev,
                          [proj.id]: !prev[proj.id],
                        }))
                      }
                    }}
                  >
                    <span className="ws-tree-group__chev">
                      <KvIcon name="chevron-down" size={12} />
                    </span>
                    <span
                      className="ws-tree-group__icon"
                      style={{
                        background: projectColorCss(proj.color),
                        color: '#ffffff',
                      }}
                    >
                      <KvIcon name={projectIconName(proj.icon)} size={12} />
                    </span>
                    <span className="ws-tree-group__titles">
                      <span className="ws-tree-group__name">{proj.name}</span>
                      <span className="ws-tree-group__git">
                        {isGit ? (
                          <>
                            <KvIcon name="git-branch" size={10} />
                            <span>{branchLabel || 'HEAD'}</span>
                            {git?.is_dirty ? (
                              <span className="ws-tree-group__git-dirty">*</span>
                            ) : null}
                          </>
                        ) : (
                          <span>{t('v5.ws.gitNoRepo')}</span>
                        )}
                      </span>
                    </span>
                  </button>

                  <Button
                    size="xs"
                    variant="ghost"
                    iconOnly
                    className="ws-tree-group__remove"
                    tooltip={t('v5.ws.unmountProject')}
                    aria-label={t('v5.ws.unmountProject')}
                    onClick={(e) => {
                      e.stopPropagation()
                      void handleRemoveProject(proj.id)
                    }}
                  >
                    <KvIcon name="trash" size={12} />
                  </Button>

                  <Button
                    size="xs"
                    variant="ghost"
                    iconOnly
                    className="ws-tree-group__add"
                    tooltip={t('v5.ws.newSession')}
                    aria-label={t('v5.ws.newSession')}
                    onClick={(e) => {
                      e.stopPropagation()
                      void onCreateSession(proj.id)
                    }}
                  >
                    <KvIcon name="plus" size={13} />
                  </Button>
                </div>

                <div className="ws-tree-group__sessions">
                  {!isActiveProj ? null : projSessions.length === 0 ? (
                    <div className="ws-tree-empty">{t('v5.ws.noSessions')}</div>
                  ) : (
                    projSessions.map((session) => renderSessionRow(proj.id, session))
                  )}
                </div>
              </div>
            )
          })
        )}
      </div>

      {footerPath ? (
        <div className="ws-sidebar-foot">
          <div className="ws-sidebar-foot__path" title={footerPath}>
            <span>{footerPath}</span>
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 2 }}>
              <Button
                size="xs"
                variant="ghost"
                iconOnly
                tooltip={t('v5.ws.openExplorer')}
                aria-label={t('v5.ws.openExplorer')}
                onClick={() => void openInExplorer(footerPath)}
              >
                <KvIcon name="folder-open" size={12} />
              </Button>
              <Button
                size="xs"
                variant="ghost"
                iconOnly
                tooltip={t('v5.ws.openTerminal')}
                aria-label={t('v5.ws.openTerminal')}
                onClick={() => void openInTerminal(footerPath)}
              >
                <KvIcon name="terminal" size={12} />
              </Button>
            </span>
          </div>
        </div>
      ) : null}

      <ContextMenu
        open={menuState.open}
        x={menuState.x}
        y={menuState.y}
        items={menuState.items}
        onClose={() => setMenuState((prev) => ({ ...prev, open: false }))}
      />
    </div>
  )
}
