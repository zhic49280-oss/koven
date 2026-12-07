import { getJson, postJson } from '@/api/client'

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

export function checkUpdates(signal?: AbortSignal): Promise<UpdateCheckResult> {
  return getJson<UpdateCheckResult>('/updates/check', signal)
}

export function checkLatestUpdates(
  refresh = false,
  signal?: AbortSignal
): Promise<UpdateCheckResult> {
  return getJson<UpdateCheckResult>(
    `/updates/latest${refresh ? '?refresh=true' : ''}`,
    signal
  )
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
