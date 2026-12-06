/**
 * 命令面板 — `docs/ui-redesign/koven-workspace.html` 的 `.palette`.
 *
 * DOM/class 逐字来自设计稿；行为只做已经真实存在的动作：
 * 切空间、打开视图、打开设置/模型来源、切会话。
 * 没有“新建会话”之外的假命令：列表里不出现没有实现的项。
 */

import { useEffect, useMemo, useRef, useState } from 'react'
import type { JSX } from 'react'
import { useT } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import type { SpaceId } from './Titlebar'
import type { StudioView } from './StudioSpace'

export interface PaletteSession {
  id: string
  title: string
}

export interface CommandPaletteProps {
  open: boolean
  sessions: readonly PaletteSession[]
  onClose: () => void
  onSpace: (space: SpaceId) => void
  onView: (view: StudioView) => void
  onSession: (sessionId: string) => void
  onOpenSettings?: () => void
  onManageSources?: () => void
}

interface Command {
  id: string
  label: MessageKey
  right?: string
  run: () => void
}

export default function CommandPalette({
  open,
  sessions,
  onClose,
  onSpace,
  onView,
  onSession,
  onOpenSettings,
  onManageSources,
}: CommandPaletteProps): JSX.Element | null {
  const t = useT()
  const [query, setQuery] = useState('')
  const [index, setIndex] = useState(0)
  const inputRef = useRef<HTMLInputElement | null>(null)

  const commands = useMemo<Command[]>(() => {
    const list: Command[] = [
      { id: 'solo', label: 'ws.palette.solo', right: '⌘1', run: () => onSpace('solo') },
      { id: 'studio', label: 'ws.palette.studio', right: '⌘2', run: () => onSpace('studio') },
      { id: 'board', label: 'ws.palette.board', right: t('ws.palette.view'), run: () => onView('board') },
      { id: 'timeline', label: 'ws.palette.timeline', run: () => onView('timeline') },
      { id: 'merge', label: 'ws.palette.merge', run: () => onView('merge') },
      {
        id: 'diff',
        label: 'ws.palette.diff',
        run: () => onView('diff'),
      },
    ]
    if (onOpenSettings !== undefined) {
      list.push({ id: 'settings', label: 'ws.palette.settings', right: t('ws.palette.settingsK'), run: onOpenSettings })
    }
    if (onManageSources !== undefined) {
      list.push({ id: 'sources', label: 'ws.palette.sources', run: onManageSources })
    }
    for (const session of sessions) {
      list.push({
        id: `session:${session.id}`,
        label: 'ws.palette.session',
        right: session.title,
        run: () => onSession(session.id),
      })
    }
    return list
  }, [onManageSources, onOpenSettings, onSession, onSpace, onView, sessions, t])

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    if (q.length === 0) {
      return commands
    }
    return commands.filter((command) => {
      const label = t(command.label).toLowerCase()
      const suffix = (command.right ?? '').toLowerCase()
      return label.includes(q) || suffix.includes(q)
    })
  }, [commands, query, t])

  useEffect(() => {
    if (!open) {
      setQuery('')
      setIndex(0)
      return
    }
    inputRef.current?.focus()
  }, [open])

  useEffect(() => {
    if (index >= filtered.length) {
      setIndex(0)
    }
  }, [filtered.length, index])

  if (!open) {
    return null
  }

  const run = (command: Command | undefined): void => {
    if (command === undefined) {
      return
    }
    command.run()
    onClose()
  }

  return (
    <div className="palette open" role="dialog" aria-modal="true" aria-label={t('ws.palette.aria')}>
      <div className="palette-box">
        <div className="palette-input">
          <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5">
            <circle cx="7" cy="7" r="4.2" />
            <path d="m10.2 10.2 3 3" />
          </svg>
          <input
            ref={inputRef}
            value={query}
            placeholder={t('ws.palette.placeholder')}
            aria-label={t('ws.palette.search')}
            onChange={(event) => {
              setQuery(event.target.value)
              setIndex(0)
            }}
            onKeyDown={(event) => {
              if (event.key === 'Escape') {
                event.preventDefault()
                onClose()
              } else if (event.key === 'ArrowDown') {
                event.preventDefault()
                setIndex((current) => (filtered.length === 0 ? 0 : (current + 1) % filtered.length))
              } else if (event.key === 'ArrowUp') {
                event.preventDefault()
                setIndex((current) =>
                  filtered.length === 0 ? 0 : (current - 1 + filtered.length) % filtered.length
                )
              } else if (event.key === 'Enter') {
                event.preventDefault()
                run(filtered[index])
              }
            }}
          />
          <kbd>esc</kbd>
        </div>
        <div className="palette-list">
          {filtered.length === 0 ? (
            <p className="palette-foot">{t('ws.palette.empty')}</p>
          ) : (
            filtered.map((command, position) => (
              <button
                key={command.id}
                type="button"
                className={`palette-item${position === index ? ' sel' : ''}`}
                onMouseEnter={() => {
                  setIndex(position)
                }}
                onClick={() => {
                  run(command)
                }}
              >
                <span>{t(command.label)}</span>
                {command.right === undefined ? null : <span className="k">{command.right}</span>}
              </button>
            ))
          )}
        </div>
        <div className="palette-foot">
          <span>{t('ws.palette.navHint')}</span>
          <span>{t('ws.palette.enterHint')}</span>
          <span>{t('ws.palette.closeHint')}</span>
        </div>
      </div>
    </div>
  )
}
