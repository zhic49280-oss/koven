/**
 * Small context shared by the settings pages: cross-page navigation and toasts.
 *
 * Both are UI-only; nothing here talks to the backend. The toast renders the
 * design's `.toast` element (one per settings screen) so pages report the real
 * outcome of a save / test / import without inventing their own banners.
 */

import { createContext, useCallback, useContext, useMemo, useRef, useState } from 'react'
import type { JSX, ReactNode } from 'react'
import type { SettingsTab } from '@/stores/settingsStore'

export type SettingsGo = (tab: SettingsTab) => void

export const SettingsNavContext = createContext<SettingsGo>(() => undefined)

export function useSettingsGo(): SettingsGo {
  return useContext(SettingsNavContext)
}

export interface ToastApi {
  show: (message: string) => void
}

const ToastContext = createContext<ToastApi>({ show: () => undefined })

export function useToast(): ToastApi {
  return useContext(ToastContext)
}

export interface ToastState {
  message: string
  visible: boolean
}

/** The visible toast; kept next to the provider so the shell can render it. */
export function useToastState(): {
  api: ToastApi
  state: ToastState
} {
  const [message, setMessage] = useState('')
  const [visible, setVisible] = useState(false)
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null)

  const show = useCallback((next: string) => {
    setMessage(next)
    setVisible(true)
    if (timer.current !== null) {
      clearTimeout(timer.current)
    }
    timer.current = setTimeout(() => setVisible(false), 2200)
  }, [])

  const api = useMemo<ToastApi>(() => ({ show }), [show])
  return { api, state: { message, visible } }
}

export function ToastProvider({ api, children }: { api: ToastApi; children: ReactNode }): JSX.Element {
  return <ToastContext.Provider value={api}>{children}</ToastContext.Provider>
}
