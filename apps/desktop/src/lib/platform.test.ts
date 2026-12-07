import { afterEach, describe, expect, it, vi } from 'vitest'
import { resetRuntimeCache } from '@/api/client'
import { getEngineStatus, getPlatformCapabilities, pickDirectory, restartEngine } from './platform'

afterEach(() => {
  vi.unstubAllGlobals()
  resetRuntimeCache()
})

describe('platform adapter', () => {
  it('reports Electron capabilities when window.ds exposes native bridges', async () => {
    const pick = vi.fn().mockResolvedValue('E:/repo')
    const restart = vi.fn().mockResolvedValue({
      mode: 'local',
      connected: true,
      baseUrl: 'http://127.0.0.1:51234',
      error: null,
      errorCode: null,
    })
    vi.stubGlobal('window', {
      ds: {
        pickDirectory: pick,
        openInExplorer: vi.fn(),
        openInTerminal: vi.fn(),
        readClipboardImage: vi.fn(),
        saveEngineConfig: vi.fn(),
        restartEngine: restart,
      },
    })

    const caps = getPlatformCapabilities()
    expect(caps.isElectron).toBe(true)
    expect(caps.canPickDirectory).toBe(true)
    expect(caps.canManageLocalEngine).toBe(true)
    await expect(pickDirectory()).resolves.toBe('E:/repo')
    await expect(restartEngine()).resolves.toMatchObject({ mode: 'local', connected: true })
    expect(restart).toHaveBeenCalledTimes(1)
  })

  it('degrades cleanly in browser runtime when window.ds is absent', async () => {
    vi.stubGlobal('window', {})
    const caps = getPlatformCapabilities()
    expect(caps.isElectron).toBe(false)
    expect(caps.canPickDirectory).toBe(false)
    await expect(pickDirectory()).resolves.toBeNull()
    const status = await getEngineStatus()
    expect(status.connected).toBe(false)
    expect(status.errorCode).toBe('RUNTIME_UNAVAILABLE')
  })
})
