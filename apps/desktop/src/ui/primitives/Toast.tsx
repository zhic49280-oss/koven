import { createContext, useCallback, useContext, useMemo, useRef, useState } from 'react'
import type { JSX, ReactNode } from 'react'
import { KvIcon } from '@/ui/assets'
import type { KvIconName } from '@/ui/assets'

export type ToastTone = 'neutral' | 'ok' | 'warn' | 'danger' | 'info'

export interface ToastInput {
  tone?: ToastTone
  title: string
  description?: string
  durationMs?: number
}

interface ToastEntry extends ToastInput {
  id: string
  tone: ToastTone
  open: boolean
}

export interface ToastApi {
  toast: (input: ToastInput) => string
  dismiss: (id: string) => void
}

const ToastContext = createContext<ToastApi | null>(null)

function iconForTone(tone: ToastTone): KvIconName {
  switch (tone) {
    case 'ok':
      return 'check-circle'
    case 'warn':
      return 'alert'
    case 'danger':
      return 'x-circle'
    default:
      return 'info'
  }
}

function colorForTone(tone: ToastTone): string {
  switch (tone) {
    case 'ok':
      return 'var(--status-ok)'
    case 'warn':
      return 'var(--status-warn)'
    case 'danger':
      return 'var(--status-danger)'
    case 'info':
      return 'var(--status-info)'
    default:
      return 'var(--fg-secondary)'
  }
}

function isReducedMotion(): boolean {
  if (typeof document === 'undefined') {
    return false
  }
  const attr = document.documentElement.getAttribute('data-motion')
  if (attr === 'reduced') {
    return true
  }
  if (attr === 'standard') {
    return false
  }
  return typeof window !== 'undefined' && typeof window.matchMedia === 'function'
    ? window.matchMedia('(prefers-reduced-motion: reduce)').matches
    : false
}

export function ToastProvider({ children }: { children: ReactNode }): JSX.Element {
  const [items, setItems] = useState<ToastEntry[]>([])
  const timersRef = useRef<Map<string, ReturnType<typeof setTimeout>>>(new Map())
  const counterRef = useRef(0)

  const clearTimer = (id: string): void => {
    const existing = timersRef.current.get(id)
    if (existing !== undefined) {
      clearTimeout(existing)
      timersRef.current.delete(id)
    }
  }

  const dismiss = useCallback((id: string): void => {
    clearTimer(id)
    setItems((prev) => prev.map((item) => (item.id === id ? { ...item, open: false } : item)))
    setTimeout(() => {
      setItems((prev) => prev.filter((item) => item.id !== id))
    }, isReducedMotion() ? 95 : 200)
  }, [])

  const scheduleDismiss = useCallback(
    (id: string, durationMs: number): void => {
      clearTimer(id)
      if (durationMs > 0) {
        const handle = setTimeout(() => dismiss(id), durationMs)
        timersRef.current.set(id, handle)
      }
    },
    [dismiss]
  )

  const toast = useCallback(
    (input: ToastInput): string => {
      counterRef.current += 1
      const id = `toast-${counterRef.current}`
      const durationMs = input.durationMs ?? 3200
      const entry: ToastEntry = {
        ...input,
        id,
        tone: input.tone ?? 'neutral',
        open: true,
      }
      setItems((prev) => [...prev.slice(-3), entry])
      scheduleDismiss(id, durationMs)
      return id
    },
    [scheduleDismiss]
  )

  const api = useMemo<ToastApi>(() => ({ toast, dismiss }), [toast, dismiss])

  const existing = useContext(ToastContext)
  if (existing !== null) {
    return <>{children}</>
  }

  return (
    <ToastContext.Provider value={api}>
      {children}
      <div className="kv-toast-region" aria-live="polite">
        {items.map((item) => (
          <div
            key={item.id}
            className={`kv-toast${item.open ? ' is-open' : ''}`}
            role={item.tone === 'danger' ? 'alert' : 'status'}
            onPointerEnter={() => clearTimer(item.id)}
            onPointerLeave={() => scheduleDismiss(item.id, 1400)}
          >
            <span className="kv-toast__icon" style={{ color: colorForTone(item.tone) }}>
              <KvIcon name={iconForTone(item.tone)} size={15} />
            </span>
            <div className="kv-toast__body">
              <div className="kv-toast__title">{item.title}</div>
              {item.description ? <div className="kv-toast__desc">{item.description}</div> : null}
            </div>
            <button
              type="button"
              className="kv-toast__close"
              aria-label="Close"
              onClick={() => dismiss(item.id)}
            >
              <KvIcon name="x" size={13} />
            </button>
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  )
}

export function useToast(): ToastApi {
  const ctx = useContext(ToastContext)
  if (ctx !== null) {
    return ctx
  }
  return {
    toast: () => '',
    dismiss: () => undefined,
  }
}
