/**
 * Toasts — `docs/ui-redesign/koven-states.html` §01 (`.toast-stack`).
 *
 * The design's rules, implemented:
 * - four states: success / error / info / progress, plus the undo variant;
 * - at most 3 on screen — a fourth push drops the oldest, never stacks forever;
 * - 6s auto-dismiss, 10s when there is an undo action;
 * - consecutive identical events merge into one toast and show a count.
 *
 * A toast only reports an outcome; it never carries a decision (that is what the
 * dialogs are for).
 */

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'
import type { JSX, ReactNode } from 'react'
import { useT } from '@/i18n'
import './states.css'

export type ToastKind = 'success' | 'error' | 'info' | 'progress'

export interface ToastAction {
  label: string
  onClick: () => void
}

export interface ToastInput {
  kind: ToastKind
  title: string
  description?: string
  /** Presence of an action makes this an undo toast (10s, undo icon). */
  action?: ToastAction
  /** Override the design's 6s / 10s lifetime. */
  durationMs?: number
}

export interface ToastApi {
  toast: (input: ToastInput) => number
  success: (title: string, description?: string) => number
  error: (title: string, description?: string) => number
  info: (title: string, description?: string) => number
  progress: (title: string, description?: string) => number
  dismiss: (id: number) => void
}

export const TOAST_LIMIT = 3
export const TOAST_MS = 6000
export const TOAST_UNDO_MS = 10000

interface ToastItem {
  id: number
  kind: ToastKind
  title: string
  description: string
  action?: ToastAction
  durationMs: number
  /** Bumped when an identical toast merges in; restarts the timer. */
  stamp: number
  count: number
}

const ICONS: Record<'ok' | 'err' | 'run' | 'warn' | 'undo', JSX.Element> = {
  ok: (
    <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.9">
      <path d="M2.5 8.5 6 12l7.5-8" />
    </svg>
  ),
  err: (
    <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.8">
      <circle cx="8" cy="8" r="6" />
      <path d="M8 5v3.6M8 11h.01" />
    </svg>
  ),
  run: (
    <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.8">
      <path d="M8 2.4a5.6 5.6 0 1 0 5.6 5.6" />
    </svg>
  ),
  warn: (
    <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.7">
      <path d="M8 2.2 14.4 13H1.6Z" />
      <path d="M8 6.4v3M8 11.4h.01" />
    </svg>
  ),
  undo: (
    <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.8">
      <path d="M3 8a5 5 0 1 1 1.6 3.7" />
      <path d="M3 4.4V8h3.6" />
    </svg>
  ),
}

const CLASS_OF: Record<ToastKind, 'ok' | 'err' | 'run' | 'warn'> = {
  success: 'ok',
  error: 'err',
  progress: 'run',
  info: 'warn',
}

const ToastContext = createContext<ToastApi | null>(null)

interface ToastRowProps {
  item: ToastItem
  onExpire: (id: number) => void
  onDismiss: (id: number) => void
}

function ToastRow({ item, onExpire, onDismiss }: ToastRowProps): JSX.Element {
  const t = useT()
  const tone = item.action === undefined ? CLASS_OF[item.kind] : 'undo'

  useEffect(() => {
    const timer = window.setTimeout(() => {
      onExpire(item.id)
    }, item.durationMs)
    return () => {
      window.clearTimeout(timer)
    }
  }, [item.id, item.stamp, item.durationMs, onExpire])

  return (
    <div
      className={`toast ${tone}`}
      role={item.kind === 'error' ? 'alert' : 'status'}
      data-testid="kv-toast"
      data-kind={item.kind}
    >
      <span className="ico">{ICONS[tone]}</span>
      <div>
        <b>
          {item.title}
          {item.count > 1 ? ` ×${item.count}` : ''}
        </b>
        {item.description.length === 0 ? null : <small>{item.description}</small>}
      </div>
      {item.action === undefined ? (
        <button type="button" className="x" aria-label={t('common.close')} onClick={() => onDismiss(item.id)}>
          <svg width="11" height="11" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.9">
            <path d="M4 4l8 8M12 4l-8 8" />
          </svg>
        </button>
      ) : (
        <button
          type="button"
          className="act"
          onClick={() => {
            onDismiss(item.id)
            item.action?.onClick()
          }}
        >
          {item.action.label}
        </button>
      )}
      <div className="bar">
        <i />
      </div>
    </div>
  )
}

export function ToastProvider({ children }: { children?: ReactNode }): JSX.Element {
  const [items, setItems] = useState<ToastItem[]>([])
  const nextId = useRef(0)

  const dismiss = useCallback((id: number): void => {
    setItems((current) => current.filter((item) => item.id !== id))
  }, [])

  const toast = useCallback((input: ToastInput): number => {
    const id = nextId.current + 1
    nextId.current = id
    setItems((current) => {
      const last = current[current.length - 1]
      if (
        last !== undefined &&
        input.action === undefined &&
        last.action === undefined &&
        last.kind === input.kind &&
        last.title === input.title
      ) {
        const merged: ToastItem = { ...last, count: last.count + 1, stamp: last.stamp + 1 }
        return [...current.slice(0, -1), merged]
      }
      const item: ToastItem = {
        id,
        kind: input.kind,
        title: input.title,
        description: input.description ?? '',
        action: input.action,
        durationMs: input.durationMs ?? (input.action === undefined ? TOAST_MS : TOAST_UNDO_MS),
        stamp: 0,
        count: 1,
      }
      const next = [...current, item]
      while (next.length > TOAST_LIMIT) {
        next.shift()
      }
      return next
    })
    return id
  }, [])

  const api = useMemo<ToastApi>(
    () => ({
      toast,
      success: (title, description) => toast({ kind: 'success', title, description }),
      error: (title, description) => toast({ kind: 'error', title, description }),
      info: (title, description) => toast({ kind: 'info', title, description }),
      progress: (title, description) => toast({ kind: 'progress', title, description }),
      dismiss,
    }),
    [toast, dismiss]
  )

  return (
    <ToastContext.Provider value={api}>
      {children}
      <div className="kv-states-root">
        <div className="toast-stack" aria-live="polite" aria-atomic="false" data-testid="kv-toast-stack">
          {items.map((item) => (
            <ToastRow key={item.id} item={item} onExpire={dismiss} onDismiss={dismiss} />
          ))}
        </div>
      </div>
    </ToastContext.Provider>
  )
}

/** Programming error outside `<ToastProvider>` — same contract as `useI18n`. */
export function useToast(): ToastApi {
  const value = useContext(ToastContext)
  if (value === null) {
    throw new Error('useToast must be used inside <ToastProvider>')
  }
  return value
}
