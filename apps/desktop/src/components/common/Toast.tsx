/**
 * ToastProvider + useToast (UI redesign W2) — from koven-states.html §01 / §08.
 *
 * Contract:
 * - four tones: success / error / info / progress;
 * - an optional `action` doubles as undo ("撤销") and extends the lifetime;
 * - at most three toasts are visible (the oldest is dropped), each dismisses
 *   itself, and every toast has a manual close button;
 * - the stack is `aria-live="polite"`: results are announced without stealing
 *   focus from the composer.
 */

import { Check, CircleAlert, Info, Loader, X } from 'lucide-react'
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'
import type { JSX, ReactNode } from 'react'
import { useT } from '@/i18n'
import { IconButton } from './Button'
import { cn } from './cn'
import { OverlayPortal } from './Dialog'
import './common.css'

export type ToastTone = 'success' | 'error' | 'info' | 'progress'

export interface ToastAction {
  label: string
  onClick: () => void
}

export interface ToastOptions {
  title: string
  description?: string
  tone?: ToastTone
  /** Undo / retry affordance; also extends the default lifetime. */
  action?: ToastAction
  /** Milliseconds before auto-dismiss; `0` keeps the toast until dismissed. */
  durationMs?: number
}

export interface ToastApi {
  push: (options: ToastOptions) => string
  dismiss: (id: string) => void
  clear: () => void
}

/** Auto-dismiss defaults (design §01: 6s, undo 10s). */
export const TOAST_DEFAULT_MS = 6000
export const TOAST_ACTION_MS = 10000
export const TOAST_PROGRESS_MS = 8000
export const TOAST_MAX_VISIBLE = 3

export function resolveToastDuration(options: ToastOptions): number {
  if (options.durationMs !== undefined) {
    return options.durationMs
  }
  if (options.action) {
    return TOAST_ACTION_MS
  }
  return options.tone === 'progress' ? TOAST_PROGRESS_MS : TOAST_DEFAULT_MS
}

interface ToastRecord extends ToastOptions {
  id: string
  tone: ToastTone
  durationMs: number
}

const ToastContext = createContext<ToastApi | null>(null)

const TONE_ICON: Record<ToastTone, JSX.Element> = {
  success: <Check aria-hidden />,
  error: <CircleAlert aria-hidden />,
  info: <Info aria-hidden />,
  progress: <Loader aria-hidden />,
}

export interface ToastProviderProps {
  children: ReactNode
  /** Visible toasts before the oldest is dropped. */
  max?: number
}

export function ToastProvider({ children, max = TOAST_MAX_VISIBLE }: ToastProviderProps): JSX.Element {
  const t = useT()
  const [toasts, setToasts] = useState<ToastRecord[]>([])
  const timers = useRef(new Map<string, ReturnType<typeof setTimeout>>())
  const seq = useRef(0)

  const clearTimer = useCallback((id: string): void => {
    const timer = timers.current.get(id)
    if (timer !== undefined) {
      clearTimeout(timer)
      timers.current.delete(id)
    }
  }, [])

  const dismiss = useCallback(
    (id: string): void => {
      clearTimer(id)
      setToasts((current) => current.filter((toast) => toast.id !== id))
    },
    [clearTimer]
  )

  const push = useCallback(
    (options: ToastOptions): string => {
      seq.current += 1
      const id = `toast-${seq.current}`
      const record: ToastRecord = {
        ...options,
        id,
        tone: options.tone ?? 'info',
        durationMs: resolveToastDuration(options),
      }
      setToasts((current) => {
        const next = [...current, record]
        while (next.length > max) {
          const dropped = next.shift()
          if (dropped) {
            clearTimer(dropped.id)
          }
        }
        return next
      })
      if (record.durationMs > 0) {
        const timer = setTimeout(() => dismiss(id), record.durationMs)
        timers.current.set(id, timer)
      }
      return id
    },
    [clearTimer, dismiss, max]
  )

  const clear = useCallback((): void => {
    for (const timer of timers.current.values()) {
      clearTimeout(timer)
    }
    timers.current.clear()
    setToasts([])
  }, [])

  useEffect(() => {
    const activeTimers = timers.current
    return () => {
      for (const timer of activeTimers.values()) {
        clearTimeout(timer)
      }
      activeTimers.clear()
    }
  }, [])

  const api = useMemo<ToastApi>(() => ({ push, dismiss, clear }), [push, dismiss, clear])

  const runAction = (toast: ToastRecord): void => {
    toast.action?.onClick()
    dismiss(toast.id)
  }

  return (
    <ToastContext.Provider value={api}>
      {children}
      {toasts.length > 0 ? (
        <OverlayPortal>
          <div
            className="kv-toast-stack"
            data-testid="toast-stack"
            aria-live="polite"
            aria-relevant="additions text"
          >
            {toasts.map((toast) => (
              <div key={toast.id} className={cn('kv-toast', `kv-toast--${toast.tone}`)} data-testid="toast">
                <span className="kv-toast__ico">{TONE_ICON[toast.tone]}</span>
                <div className="kv-toast__text">
                  <div className="kv-toast__title">{toast.title}</div>
                  {toast.description ? <div className="kv-toast__desc">{toast.description}</div> : null}
                </div>
                <div className="kv-toast__side">
                  {toast.action ? (
                    <button type="button" className="kv-toast__act" onClick={() => runAction(toast)}>
                      {toast.action.label}
                    </button>
                  ) : null}
                  <IconButton
                    label={t('toast.dismiss')}
                    icon={<X aria-hidden />}
                    size="sm"
                    className="kv-toast__close"
                    onClick={() => dismiss(toast.id)}
                  />
                </div>
                {toast.durationMs > 0 ? (
                  <div className="kv-toast__bar" aria-hidden>
                    <i style={{ animationDuration: `${toast.durationMs}ms` }} />
                  </div>
                ) : null}
              </div>
            ))}
          </div>
        </OverlayPortal>
      ) : null}
    </ToastContext.Provider>
  )
}

export function useToast(): ToastApi {
  const value = useContext(ToastContext)
  if (!value) {
    throw new Error('useToast() must be used inside <ToastProvider>')
  }
  return value
}
