/**
 * Pure URL trust checks shared between Electron main process and Vitest tests.
 *
 * Only local `file://`, the configured Electron-Vite dev server origin, and the
 * active loopback sidecar HTTP origin (`http://127.0.0.1:<port>`,
 * `http://localhost:<port>`, `http://[::1]:<port>`) are allowed to invoke native
 * Electron IPC channels.
 */

export interface TrustedUrlOptions {
  devServerUrl?: string | null
  engineOrigin?: string | null
}

const LOOPBACK_HOSTS = new Set(['127.0.0.1', 'localhost', '[::1]', '::1'])

/** Parse `baseUrl` and return its exact `origin` iff it is an HTTP loopback origin without credentials. */
export function normalizeLoopbackEngineOrigin(baseUrl: string | null | undefined): string | null {
  const raw = typeof baseUrl === 'string' ? baseUrl.trim() : ''
  if (!raw) {
    return null
  }
  let parsed: URL
  try {
    parsed = new URL(raw)
  } catch {
    return null
  }
  if (parsed.protocol !== 'http:') {
    return null
  }
  if (parsed.username.length > 0 || parsed.password.length > 0) {
    return null
  }
  if (!LOOPBACK_HOSTS.has(parsed.hostname.toLowerCase())) {
    return null
  }
  return parsed.origin
}

/** Return true iff both `left` and `right` are http(s) URLs sharing the exact same origin. */
export function isSameHttpOrigin(left: string, right: string): boolean {
  try {
    const a = new URL(left)
    const b = new URL(right)
    if (a.protocol !== 'http:' && a.protocol !== 'https:') {
      return false
    }
    return a.origin === b.origin
  } catch {
    return false
  }
}

/** Return true iff `url` belongs to a trusted local renderer origin. */
export function isTrustedUrl(url: string, options: TrustedUrlOptions = {}): boolean {
  const raw = url.trim()
  if (!raw) {
    return false
  }
  if (raw.startsWith('file://')) {
    return true
  }
  let parsed: URL
  try {
    parsed = new URL(raw)
  } catch {
    return false
  }
  const devServerUrl = options.devServerUrl?.trim() ?? ''
  if (devServerUrl) {
    try {
      if (parsed.origin === new URL(devServerUrl).origin) {
        return true
      }
    } catch {
      // Ignore malformed devServerUrl
    }
  }
  const trustedOrigin = normalizeLoopbackEngineOrigin(options.engineOrigin)
  if (!trustedOrigin) {
    return false
  }
  return parsed.origin === trustedOrigin
}
