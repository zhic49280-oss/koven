/**
 * Two fetch helpers shared by the settings pages.
 *
 * `useResource` is a read: one request per key, abortable, reloadable.
 * `useSystemConfig` wraps `GET/PUT /system/config` — one key per PUT, the row
 * disables itself while in flight, and failures surface the backend message.
 * `commitSetting` is the pure part so tests can prove "exactly one PUT".
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import { ApiError } from '@/api/client'
import { fetchSystemConfig, putSystemConfig } from '@/ui/settingsApi'
import type { SystemConfigValue } from '@/ui/settingsApi'
import { saveStatus } from './saveStatus'

/** Human-readable message for anything thrown by the API layer. */
export function messageOf(caught: unknown): string {
  if (caught instanceof ApiError) {
    return caught.message
  }
  if (caught instanceof Error) {
    return caught.message
  }
  return String(caught)
}

/** Re-throw aborts so `useResource` can ignore them. */
export function isAbort(caught: unknown): boolean {
  return caught instanceof DOMException && caught.name === 'AbortError'
}

export interface Resource<T> {
  data: T | null
  error: string | null
  loading: boolean
  reload: () => void
}

/**
 * Read once per `key`, re-read on `reload()`. The loader receives an
 * `AbortSignal` so unmounting a page does not resolve into state updates.
 */
export function useResource<T>(
  key: string,
  load: (signal: AbortSignal) => Promise<T>
): Resource<T> {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [nonce, setNonce] = useState(0)
  const loadRef = useRef(load)
  loadRef.current = load

  useEffect(() => {
    const controller = new AbortController()
    let live = true
    setLoading(true)
    loadRef
      .current(controller.signal)
      .then((value) => {
        if (!live) {
          return
        }
        setData(value)
        setError(null)
      })
      .catch((caught: unknown) => {
        if (!live || isAbort(caught)) {
          return
        }
        setError(messageOf(caught))
      })
      .finally(() => {
        if (live) {
          setLoading(false)
        }
      })
    return () => {
      live = false
      controller.abort()
    }
  }, [key, nonce])

  const reload = useCallback(() => {
    setNonce((value) => value + 1)
  }, [])

  return { data, error, loading, reload }
}

export interface ConfigDeps {
  put: (key: string, value: SystemConfigValue) => Promise<unknown>
}

export interface ConfigCommitResult {
  ok: boolean
  message: string | null
}

/**
 * Write exactly one key. Exported so the "real save" behaviour (one request per
 * change, message surfaced verbatim) is testable without a DOM.
 */
export async function commitSetting(
  key: string,
  value: SystemConfigValue,
  deps: ConfigDeps
): Promise<ConfigCommitResult> {
  saveStatus.begin()
  try {
    await deps.put(key, value)
    return { ok: true, message: null }
  } catch (caught) {
    return { ok: false, message: messageOf(caught) }
  } finally {
    saveStatus.end()
  }
}

export interface SystemConfigState {
  loaded: boolean
  error: string | null
  values: Record<string, SystemConfigValue>
  saving: Record<string, boolean>
  errors: Record<string, string>
  reload: () => void
  /** Write one key; resolves to whether the backend accepted it. */
  save: (key: string, value: SystemConfigValue) => Promise<boolean>
}

/**
 * Load `config.yaml` once, then write one key per change.
 *
 * Missing keys stay missing (`undefined`) — the UI shows "未设置", never a coded
 * default. A failed write keeps the *file* value and shows the backend message.
 */
export function useSystemConfig(): SystemConfigState {
  const [loaded, setLoaded] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [values, setValues] = useState<Record<string, SystemConfigValue>>({})
  const [saving, setSaving] = useState<Record<string, boolean>>({})
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [nonce, setNonce] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    let live = true
    fetchSystemConfig(controller.signal)
      .then((record) => {
        if (!live) {
          return
        }
        setValues(record.values)
        setError(null)
      })
      .catch((caught: unknown) => {
        if (!live || isAbort(caught)) {
          return
        }
        setError(messageOf(caught))
      })
      .finally(() => {
        if (live) {
          setLoaded(true)
        }
      })
    return () => {
      live = false
      controller.abort()
    }
  }, [nonce])

  const reload = useCallback(() => {
    setLoaded(false)
    setNonce((value) => value + 1)
  }, [])

  const save = useCallback(async (key: string, value: SystemConfigValue) => {
    setSaving((prev) => ({ ...prev, [key]: true }))
    setErrors((prev) => {
      const next = { ...prev }
      delete next[key]
      return next
    })
    const result = await commitSetting(key, value, { put: putSystemConfig })
    if (result.ok) {
      setValues((prev) => ({ ...prev, [key]: value }))
    } else if (result.message !== null) {
      setErrors((prev) => ({ ...prev, [key]: result.message as string }))
    }
    setSaving((prev) => {
      const next = { ...prev }
      delete next[key]
      return next
    })
    return result.ok
  }, [])

  return { loaded, error, values, saving, errors, reload, save }
}

/** Read a string value; only real file values come back, never a fallback. */
export function configString(
  values: Record<string, SystemConfigValue>,
  key: string
): string | null {
  const value = values[key]
  return typeof value === 'string' ? value : null
}

/** Read a number value; `null` when the file has no usable number. */
export function configNumber(
  values: Record<string, SystemConfigValue>,
  key: string
): number | null {
  const value = values[key]
  return typeof value === 'number' ? value : null
}

/** Read a boolean value; `null` when unset (three-state, never assume false). */
export function configBool(
  values: Record<string, SystemConfigValue>,
  key: string
): boolean | null {
  const value = values[key]
  return typeof value === 'boolean' ? value : null
}

/** Read a string list value; `null` when unset. */
export function configList(
  values: Record<string, SystemConfigValue>,
  key: string
): string[] | null {
  const value = values[key]
  return Array.isArray(value) ? value : null
}
