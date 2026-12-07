/**
 * Unified runtime & desktop-native capability adapter (Electron + Web browser).
 *
 * When running inside Electron (`window.ds` injected by preload), native dialogs,
 * explorer/terminal launch, local sidecar management, and native file saving
 * route through `window.ds`.
 * When running in a standalone browser (`window.ds` absent), Web gateway
 * credentials sit in `sessionStorage` / Vite env, engine checks run via
 * `shared/engine.ts:probeEngine`, and file export downloads via Blob URL.
 */

import {
  clearWebRuntimeConfig,
  getWebRuntimeConfig,
  setWebRuntimeConfig,
} from '@/api/client'
import type { SaveFileResult } from '../../electron/preload'
export { TITLEBAR_HEIGHT, WINDOW_CONTROLS_RESERVED_PX } from '../../shared/titlebar'
export type {
  EngineApplyResult,
  EngineConfig,
  EngineMode,
  EngineProbeOutcome,
  EngineStatus,
  EngineTestResult,
} from '../../shared/engine'
import {
  normalizeEngineUrl,
  probeEngine,
  probeOutcome,
  type EngineApplyResult,
  type EngineConfig,
  type EngineStatus,
  type EngineTestResult,
} from '../../shared/engine'

export interface PlatformCapabilities {
  isElectron: boolean
  canPickDirectory: boolean
  canOpenInExplorer: boolean
  canOpenInTerminal: boolean
  canReadClipboardImage: boolean
  canManageLocalEngine: boolean
}

export function isElectronRuntime(): boolean {
  return typeof window !== 'undefined' && window.ds !== undefined
}

export function getPlatformCapabilities(): PlatformCapabilities {
  const bridge = typeof window === 'undefined' ? undefined : window.ds
  const hasBridge = bridge !== undefined
  return {
    isElectron: hasBridge,
    canPickDirectory: hasBridge && typeof bridge.pickDirectory === 'function',
    canOpenInExplorer: hasBridge && typeof bridge.openInExplorer === 'function',
    canOpenInTerminal: hasBridge && typeof bridge.openInTerminal === 'function',
    canReadClipboardImage: hasBridge && typeof bridge.readClipboardImage === 'function',
    canManageLocalEngine: hasBridge && typeof bridge.saveEngineConfig === 'function',
  }
}

export async function pickDirectory(defaultPath?: string): Promise<string | null> {
  const bridge = typeof window === 'undefined' ? undefined : window.ds
  if (bridge !== undefined && typeof bridge.pickDirectory === 'function') {
    return bridge.pickDirectory(defaultPath)
  }
  return null
}

export async function openInExplorer(targetPath: string): Promise<boolean> {
  const bridge = typeof window === 'undefined' ? undefined : window.ds
  if (bridge !== undefined && typeof bridge.openInExplorer === 'function') {
    return bridge.openInExplorer(targetPath)
  }
  return false
}

export async function openInTerminal(targetPath: string): Promise<boolean> {
  const bridge = typeof window === 'undefined' ? undefined : window.ds
  if (bridge !== undefined && typeof bridge.openInTerminal === 'function') {
    return bridge.openInTerminal(targetPath)
  }
  return false
}

export async function readClipboardImage(): Promise<Uint8Array | null> {
  const bridge = typeof window === 'undefined' ? undefined : window.ds
  if (bridge !== undefined && typeof bridge.readClipboardImage === 'function') {
    return bridge.readClipboardImage()
  }
  return null
}

export async function saveFile(input: {
  defaultName: string
  data: Uint8Array
}): Promise<SaveFileResult> {
  const bridge = typeof window === 'undefined' ? undefined : window.ds
  if (bridge !== undefined && typeof bridge.saveFile === 'function') {
    return bridge.saveFile(input)
  }
  if (typeof document === 'undefined' || typeof URL === 'undefined' || typeof URL.createObjectURL !== 'function') {
    return { saved: false, path: null }
  }
  const blob = new Blob([new Uint8Array(input.data)], { type: 'application/octet-stream' })
  const url = URL.createObjectURL(blob)
  try {
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = input.defaultName
    anchor.style.display = 'none'
    document.body.appendChild(anchor)
    anchor.click()
    document.body.removeChild(anchor)
    return { saved: true, path: input.defaultName }
  } finally {
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  }
}

export async function getEngineConfig(): Promise<EngineConfig> {
  const bridge = typeof window === 'undefined' ? undefined : window.ds
  if (bridge !== undefined && typeof bridge.getEngineConfig === 'function') {
    return bridge.getEngineConfig()
  }
  const web = getWebRuntimeConfig()
  return {
    mode: 'remote',
    url: web?.baseUrl ?? '',
    token: web?.token ?? '',
  }
}

export async function testEngineConnection(input: {
  url: string
  token: string
}): Promise<EngineTestResult> {
  const bridge = typeof window === 'undefined' ? undefined : window.ds
  if (bridge !== undefined && typeof bridge.testEngineConnection === 'function') {
    return bridge.testEngineConnection(input)
  }
  return probeEngine({
    url: normalizeEngineUrl(input.url),
    token: input.token.trim(),
  })
}

export async function getEngineStatus(): Promise<EngineStatus> {
  const bridge = typeof window === 'undefined' ? undefined : window.ds
  if (bridge !== undefined && typeof bridge.getEngineStatus === 'function') {
    return bridge.getEngineStatus()
  }
  const web = getWebRuntimeConfig()
  if (web === null) {
    return {
      mode: 'remote',
      connected: false,
      baseUrl: '',
      error: 'Web gateway is not configured',
      errorCode: 'RUNTIME_UNAVAILABLE',
    }
  }
  const probed = await probeEngine({ url: web.baseUrl, token: web.token })
  const outcome = probeOutcome(probed)
  return {
    mode: 'remote',
    connected: outcome === 'ok',
    baseUrl: web.baseUrl,
    error: outcome === 'ok' ? null : probed.message,
    errorCode:
      outcome === 'ok'
        ? null
        : outcome === 'unauthorized'
          ? 'ENGINE_UNAUTHORIZED'
          : 'ENGINE_UNREACHABLE',
  }
}

export async function saveEngineConfig(config: EngineConfig): Promise<EngineApplyResult> {
  const bridge = typeof window === 'undefined' ? undefined : window.ds
  if (bridge !== undefined && typeof bridge.saveEngineConfig === 'function') {
    return bridge.saveEngineConfig(config)
  }
  const url = normalizeEngineUrl(config.url)
  const token = config.token.trim()
  if (url.length === 0) {
    clearWebRuntimeConfig()
    const status = await getEngineStatus()
    return {
      config: { mode: 'remote', url: '', token: '' },
      status,
    }
  }
  setWebRuntimeConfig({ baseUrl: url, token })
  const status = await getEngineStatus()
  return {
    config: { mode: 'remote', url, token },
    status,
  }
}

export async function restartEngine(): Promise<EngineStatus> {
  const bridge = typeof window === 'undefined' ? undefined : window.ds
  if (bridge !== undefined && typeof bridge.restartEngine === 'function') {
    return bridge.restartEngine()
  }
  return getEngineStatus()
}
