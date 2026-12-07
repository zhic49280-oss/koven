import { useEffect, useRef, useState } from 'react'
import type { JSX } from 'react'
import type { SessionUsage } from '@/api/chat'
import type { MemberState, SnapshotRun } from '@/api/client'
import { useT } from '@/i18n'
import type { BoardMessage } from '@/types/swarm'
import { KvIcon, type KvIconName } from '@/ui/assets'
import { Button, ResizableSplit } from '@/ui/primitives'
import { DiffTabPane } from './DiffTabPane'
import { FilesTabPane } from './FilesTabPane'
import { MergesTabPane } from './MergesTabPane'
import { SwarmPane } from './SwarmPane'
import { PreviewTabPane, TerminalTabPane } from './TerminalPreviewPane'
import type { OpenFileTarget, RightTabKind, TerminalCommandEntry } from './types'

export interface RightTabPaneProps {
  open: boolean
  openTabs: readonly RightTabKind[]
  activeTab: RightTabKind
  maximized: boolean
  widthPx: number
  onWidthChange: (width: number) => void
  onSelectTab: (tab: RightTabKind) => void
  onOpenTab: (tab: RightTabKind) => void
  onCloseTab: (tab: RightTabKind) => void
  onToggleMaximize: () => void
  onCollapse: () => void
  projectId: string | null
  projectRootPath?: string
  workspacePath?: string
  sessionId: string | null
  runs: readonly SnapshotRun[]
  board: readonly BoardMessage[]
  members: readonly MemberState[]
  usage: SessionUsage | null
  requestedFileTarget?: OpenFileTarget | null
  requestedPreviewUrl?: string | null
  terminalEntries: readonly TerminalCommandEntry[]
  onOpenFileFromDiff: (path: string, line?: number) => void
  onSteerRole: (text: string, cardId?: string) => Promise<void> | void
  onRefreshSnapshot: () => Promise<void> | void
}

const TAB_CATALOG: ReadonlyArray<{ id: RightTabKind; icon: KvIconName }> = [
  { id: 'swarm', icon: 'swarm' },
  { id: 'files', icon: 'folder-code' },
  { id: 'diff', icon: 'diff' },
  { id: 'merges', icon: 'git-merge' },
  { id: 'terminal', icon: 'terminal' },
  { id: 'preview', icon: 'browser' },
]

export function RightTabPane({
  open,
  openTabs,
  activeTab,
  maximized,
  widthPx,
  onWidthChange,
  onSelectTab,
  onOpenTab,
  onCloseTab,
  onToggleMaximize,
  onCollapse,
  projectId,
  projectRootPath,
  workspacePath,
  sessionId,
  runs,
  board,
  members,
  usage,
  requestedFileTarget,
  requestedPreviewUrl,
  terminalEntries,
  onOpenFileFromDiff,
  onSteerRole,
  onRefreshSnapshot,
}: RightTabPaneProps): JSX.Element {
  const t = useT()
  const [addMenuOpen, setAddMenuOpen] = useState(false)
  const addRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    if (!addMenuOpen) {
      return
    }
    const handleOutside = (e: PointerEvent): void => {
      if (addRef.current && e.target instanceof Node && !addRef.current.contains(e.target)) {
        setAddMenuOpen(false)
      }
    }
    document.addEventListener('pointerdown', handleOutside)
    return () => document.removeEventListener('pointerdown', handleOutside)
  }, [addMenuOpen])

  const tabLabel = (id: RightTabKind): string => {
    switch (id) {
      case 'swarm':
        return t('v5.swarm.tabName')
      case 'files':
        return t('v5.files.tabName')
      case 'diff':
        return t('v5.diff.tabName')
      case 'merges':
        return t('v5.merge.tabName')
      case 'terminal':
        return t('v5.term.tabName')
      case 'preview':
        return t('v5.preview.tabName')
    }
  }

  const iconForTab = (id: RightTabKind): KvIconName =>
    TAB_CATALOG.find((item) => item.id === id)?.icon ?? 'workbench'

  const dockClass = [
    'ws-dock',
    !open ? 'is-collapsed' : '',
    open && maximized ? 'is-maximized' : '',
  ]
    .filter(Boolean)
    .join(' ')

  return (
    <>
      {open && !maximized ? (
        <ResizableSplit
          widthPx={widthPx}
          minWidth={340}
          maxWidth={880}
          defaultWidth={520}
          onWidthChange={onWidthChange}
          ariaLabel={t('v5.tabs.resetWidth')}
        />
      ) : null}

      <aside
        className={dockClass}
        style={{ '--dock-w': `${widthPx}px` } as Record<string, string>}
        aria-hidden={!open}
      >
        <div className="ws-dock__top">
          <div className="ws-dock__tabs-zone">
            <div className="kv-browser-tabbar" role="tablist">
              {openTabs.map((tabId) => {
                const isActive = tabId === activeTab
                return (
                  <div
                    key={tabId}
                    role="tab"
                    tabIndex={0}
                    aria-selected={isActive}
                    className={`kv-browser-tab${isActive ? ' is-active' : ''}`}
                    onClick={() => onSelectTab(tabId)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault()
                        onSelectTab(tabId)
                      }
                    }}
                  >
                    <KvIcon name={iconForTab(tabId)} size={13} />
                    <span className="kv-browser-tab__label">{tabLabel(tabId)}</span>
                    {openTabs.length > 1 ? (
                      <button
                        type="button"
                        className="kv-browser-tab__close"
                        aria-label={t('v5.tabs.closeTab')}
                        onClick={(e) => {
                          e.stopPropagation()
                          onCloseTab(tabId)
                        }}
                      >
                        <KvIcon name="x" size={11} />
                      </button>
                    ) : null}
                  </div>
                )
              })}
            </div>

            <div ref={addRef} className="ws-tab-add-wrap" style={{ position: 'relative' }}>
              <Button
                size="xs"
                variant="ghost"
                iconOnly
                tooltip={t('v5.tabs.addTab')}
                aria-label={t('v5.tabs.addTab')}
                onClick={() => setAddMenuOpen((prev) => !prev)}
              >
                <KvIcon name="plus" size={13} />
              </Button>
              {addMenuOpen ? (
                <div
                  className="kv-popover is-open"
                  style={{ left: 0, top: 32, minWidth: 168 }}
                >
                  {TAB_CATALOG.map((item) => (
                    <button
                      key={item.id}
                      type="button"
                      className={`kv-popover__item${activeTab === item.id ? ' is-active' : ''}`}
                      onClick={() => {
                        setAddMenuOpen(false)
                        onOpenTab(item.id)
                      }}
                    >
                      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
                        <KvIcon name={item.icon} size={13} />
                        <span>{tabLabel(item.id)}</span>
                      </span>
                    </button>
                  ))}
                </div>
              ) : null}
            </div>
          </div>

          <div className="ws-dock__win-ctrls">
            <Button
              size="xs"
              variant="ghost"
              iconOnly
              tooltip={maximized ? t('v5.tabs.restore') : t('v5.tabs.maximize')}
              aria-label={maximized ? t('v5.tabs.restore') : t('v5.tabs.maximize')}
              onClick={onToggleMaximize}
            >
              <KvIcon name={maximized ? 'compress' : 'panel-right'} size={13} />
            </Button>
            <Button
              size="xs"
              variant="ghost"
              iconOnly
              tooltip={t('v5.common.close')}
              aria-label={t('v5.common.close')}
              onClick={onCollapse}
            >
              <KvIcon name="x" size={13} />
            </Button>
          </div>
        </div>

        <div className="ws-dock__body">
          {activeTab === 'swarm' ? (
            <SwarmPane
              sessionId={sessionId}
              runs={runs}
              board={board}
              members={members}
              usage={usage}
              onSteerRole={onSteerRole}
              onRefreshSnapshot={onRefreshSnapshot}
            />
          ) : null}
          {activeTab === 'files' ? (
            <FilesTabPane
              projectId={projectId}
              projectRootPath={projectRootPath}
              requestedTarget={requestedFileTarget}
            />
          ) : null}
          {activeTab === 'diff' ? (
            <DiffTabPane sessionId={sessionId} onOpenFile={onOpenFileFromDiff} />
          ) : null}
          {activeTab === 'merges' ? (
            <MergesTabPane
              projectId={projectId}
              sessionId={sessionId}
              onChanged={onRefreshSnapshot}
            />
          ) : null}
          {activeTab === 'terminal' ? (
            <TerminalTabPane entries={terminalEntries} workspacePath={workspacePath} />
          ) : null}
          {activeTab === 'preview' ? (
            <PreviewTabPane requestedUrl={requestedPreviewUrl} />
          ) : null}
        </div>
      </aside>
    </>
  )
}
