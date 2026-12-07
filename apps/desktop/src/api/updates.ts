import { apiRequest, getJson, postJson, type RuntimeInfo } from '@/api/client'

export interface UpdateCheckResult {
  configured: boolean
  current_version: string
  latest: string | null
  notes: string | null
  url: string | null
  sha256: string | null
  update_available: boolean | null
  manifest_url: string | null
  checked_at: string | null
}

export interface UpdateDownloadResult {
  ok: boolean
  path: string
  bytes: number
  sha256: string
  verified: boolean
  version: string
  url: string
  downloaded_at: string
}

export interface UpdateInstallResult {
  ok?: boolean
  reasons?: string[]
  located?: string | null
}

export interface SelfUpdateResult {
  ok: boolean
  status: 'up_to_date' | 'restarting' | 'updated' | 'failed' | string
  current_version: string
  target_version: string | null
  install_kind: string | null
  restarting: boolean
  message: string
}

export interface SelfUpdateStatusResult {
  running: boolean
  status: string
  current_version: string
  target_version: string | null
  install_kind: string | null
  restarting: boolean
  message: string
  log_tail: string
  started_at: string | null
  finished_at: string | null
}

export interface GatewayHealthResult {
  status: string
  version?: string
  web_ui?: boolean
}

export function checkUpdates(signal?: AbortSignal): Promise<UpdateCheckResult> {
  return getJson<UpdateCheckResult>('/updates/check', signal)
}

export function checkLatestUpdates(
  refresh = false,
  signal?: AbortSignal,
  runtimeOverride?: RuntimeInfo
): Promise<UpdateCheckResult> {
  const path = `/updates/latest${refresh ? '?refresh=true' : ''}`
  if (runtimeOverride) {
    return apiRequest<UpdateCheckResult>({ method: 'GET', path, signal, runtimeOverride })
  }
  return getJson<UpdateCheckResult>(path, signal)
}

export function downloadUpdate(
  expectedSha256?: string | null,
  signal?: AbortSignal
): Promise<UpdateDownloadResult> {
  return postJson<UpdateDownloadResult>(
    '/updates/download',
    expectedSha256 ? { expected_sha256: expectedSha256 } : {},
    signal
  )
}

export function installUpdate(
  path?: string | null,
  signal?: AbortSignal
): Promise<UpdateInstallResult> {
  return postJson<UpdateInstallResult>('/updates/install', path ? { path } : {}, signal)
}

export function triggerGatewaySelfUpdate(options?: {
  force?: boolean
  restart?: boolean
  runtimeOverride?: RuntimeInfo
  signal?: AbortSignal
}): Promise<SelfUpdateResult> {
  const body = {
    force: Boolean(options?.force),
    restart: options?.restart ?? true,
  }
  if (options?.runtimeOverride) {
    return apiRequest<SelfUpdateResult>({
      method: 'POST',
      path: '/updates/self-update',
      body,
      signal: options.signal,
      runtimeOverride: options.runtimeOverride,
    })
  }
  return postJson<SelfUpdateResult>('/updates/self-update', body, options?.signal)
}

export function fetchGatewaySelfUpdateStatus(
  runtimeOverride?: RuntimeInfo,
  signal?: AbortSignal
): Promise<SelfUpdateStatusResult> {
  if (runtimeOverride) {
    return apiRequest<SelfUpdateStatusResult>({
      method: 'GET',
      path: '/updates/self-update/status',
      signal,
      runtimeOverride,
    })
  }
  return getJson<SelfUpdateStatusResult>('/updates/self-update/status', signal)
}

export async function waitForGatewayReconnect(
  expectedVersion?: string,
  runtimeOverride?: RuntimeInfo,
  timeoutMs = 25_000
): Promise<GatewayHealthResult | null> {
  const deadline = Date.now() + timeoutMs
  // Wait briefly for the remote gateway timer (1s) to trigger restart.
  await new Promise((resolve) => setTimeout(resolve, 1500))
  while (Date.now() < deadline) {
    try {
      const health = runtimeOverride
        ? await apiRequest<GatewayHealthResult>({
            method: 'GET',
            path: '/health',
            runtimeOverride,
          })
        : await getJson<GatewayHealthResult>('/health')
      if (health && health.status === 'ok') {
        if (!expectedVersion || health.version === expectedVersion || Date.now() + 5000 >= deadline) {
          return health
        }
      }
    } catch {
      // Gateway is still restarting; keep polling until timeout.
    }
    await new Promise((resolve) => setTimeout(resolve, 1000))
  }
  return null
}
