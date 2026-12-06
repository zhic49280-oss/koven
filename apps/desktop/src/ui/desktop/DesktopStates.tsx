/**
 * Mountable home for the five desktop interactions (§20–§24).
 *
 * Each piece also exports on its own; this file only composes them so the shell
 * can mount the whole set with one component without touching `ui/App.tsx`.
 * Hosts pass real data in — nothing here invents cards, diffs or log lines.
 */

import { useState } from 'react'
import type { JSX, MouseEvent } from 'react'
import { useT } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import { ContextMenu } from './ContextMenu'
import { buildContextMenu } from './menuTargets'
import type { ContextTarget } from './menuTargets'
import type { MenuDefinition, MenuItem } from './menuModel'
import { KanbanBoard } from './KanbanBoard'
import type { BoardCard, BoardMoveHandler } from './KanbanBoard'
import { DiffReview } from './DiffReview'
import type { DiffFile } from './DiffReview'
import { CrashBoundary } from './CrashBoundary'
import { MotionPreferences } from './MotionPreferences'
import { StatesRoot } from './scope'
import '../design/states.scoped.css'

export interface DesktopStatesProps {
  cards?: readonly BoardCard[]
  onMoveCard?: BoardMoveHandler
  diffFiles?: readonly DiffFile[]
}

interface DemoRow {
  id: string
  name: string
  sub: string
}

const SESSION_ROWS: readonly DemoRow[] = [
  { id: 'c-03', name: 'session store concurrent writes', sub: 'C-03' },
  { id: 'c-02', name: 'login PKCE rework', sub: 'C-02' }
]

const MESSAGE_ROWS: readonly DemoRow[] = [
  { id: 'm-1', name: 'summarize the release notes', sub: 'run 03' },
  { id: 'm-2', name: 'run the migration once more', sub: 'run 03' }
]

const FILE_ROWS: readonly DemoRow[] = [
  { id: 'f-1', name: 'src/db/session.ts', sub: '+5 −4' },
  { id: 'f-2', name: 'migrations/0021_unique.sql', sub: '+12 −0' }
]

interface MenuState {
  open: boolean
  x: number
  y: number
  menu: MenuDefinition | null
  name: string
}

const CLOSED_MENU: MenuState = { open: false, x: 0, y: 0, menu: null, name: '' }

function DemoBroken(): JSX.Element {
  throw new Error('renderer crash demo')
}

export function DesktopStates({ cards = [], onMoveCard, diffFiles = [] }: DesktopStatesProps): JSX.Element {
  const t = useT()
  const [menu, setMenu] = useState<MenuState>(CLOSED_MENU)
  const [status, setStatus] = useState<MessageKey | null>(null)
  const [broken, setBroken] = useState(false)

  const openMenu = (event: MouseEvent<HTMLElement>, target: ContextTarget, name: string): void => {
    event.preventDefault()
    setMenu({ open: true, x: event.clientX, y: event.clientY, menu: buildContextMenu(target, name), name })
  }

  const onSelect = (item: MenuItem): void => {
    const clipboard = typeof navigator === 'undefined' ? undefined : navigator.clipboard
    if (item.wired && clipboard !== undefined) {
      void clipboard.writeText(menu.name).then(
        () => setStatus('desktop.ctx.copied'),
        () => setStatus('desktop.ctx.notWired')
      )
      return
    }
    setStatus(item.wired ? 'desktop.ctx.copied' : 'desktop.ctx.notWired')
  }

  return (
    <StatesRoot testId="desktop-states">
      <section>
        <div className="sec-head">
          <div>
            <h2>{t('desktop.section.ctx')}</h2>
          </div>
        </div>
        <div className="grid g2">
          <div className="demo">
            <div className="cx-stage">
              {SESSION_ROWS.map((row) => (
                <button
                  key={row.id}
                  type="button"
                  className="cx-row"
                  data-cx="session"
                  onContextMenu={(event) => openMenu(event, 'session', row.name)}
                >
                  <span>{row.name}</span>
                  <span className="sub">{row.sub}</span>
                </button>
              ))}
              {MESSAGE_ROWS.map((row) => (
                <button
                  key={row.id}
                  type="button"
                  className="cx-row"
                  data-cx="message"
                  onContextMenu={(event) => openMenu(event, 'message', row.name)}
                >
                  <span>{row.name}</span>
                  <span className="sub">{row.sub}</span>
                </button>
              ))}
              {FILE_ROWS.map((row) => (
                <button
                  key={row.id}
                  type="button"
                  className="cx-row"
                  data-cx="file"
                  onContextMenu={(event) => openMenu(event, 'file', row.name)}
                >
                  <span>{row.name}</span>
                  <span className="sub">{row.sub}</span>
                </button>
              ))}
              <span role="status" aria-live="polite" data-testid="ctx-status">
                {status === null ? '' : t(status)}
              </span>
            </div>
          </div>
          <div className="demo">
            <KanbanBoard cards={cards} onMoveCard={onMoveCard} />
          </div>
        </div>
      </section>

      <section>
        <div className="sec-head">
          <div>
            <h2>{t('desktop.section.diff')}</h2>
          </div>
        </div>
        <DiffReview files={diffFiles} />
      </section>

      <section>
        <div className="sec-head">
          <div>
            <h2>{t('desktop.section.crash')}</h2>
          </div>
        </div>
        <div className="demo">
          <div className="row">
            <button type="button" className="btn sm" data-testid="crash-demo" onClick={() => setBroken(true)}>
              {t('desktop.crash.demoThrow')}
            </button>
          </div>
          <CrashBoundary key={broken ? 'broken' : 'ok'} onReload={() => setBroken(false)}>
            {broken ? <DemoBroken /> : <span className="dim">{t('desktop.section.crash')}</span>}
          </CrashBoundary>
        </div>
      </section>

      <section>
        <div className="sec-head">
          <div>
            <h2>{t('desktop.section.motion')}</h2>
          </div>
        </div>
        <div className="demo">
          <MotionPreferences />
        </div>
      </section>

      <ContextMenu
        open={menu.open}
        x={menu.x}
        y={menu.y}
        menu={menu.menu}
        onClose={() => setMenu(CLOSED_MENU)}
        onSelect={onSelect}
      />
    </StatesRoot>
  )
}

export default DesktopStates
