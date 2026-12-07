import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  clearWebRuntimeConfig,
  getJson,
  getWebRuntimeConfig,
  resetRuntimeCache,
  resolveRuntime,
  setWebRuntimeConfig,
} from './client'

function createSessionStorageMock(): Storage {
  const store = new Map<string, string>()
  return {
    get length() {
      return store.size
    },
    clear: () => store.clear(),
    getItem: (key: string) => store.get(key) ?? null,
    key: (index: number) => Array.from(store.keys())[index] ?? null,
    removeItem: (key: string) => {
      store.delete(key)
    },
    setItem: (key: string, value: string) => {
      store.set(key, value)
    },
  }
}

beforeEach(() => {
  resetRuntimeCache()
})

afterEach(() => {
  vi.unstubAllGlobals()
  resetRuntimeCache()
})

describe('Web gateway runtime fallback', () => {
  it('resolves runtime from sessionStorage when window.ds is absent', async () => {
    const storage = createSessionStorageMock()
    vi.stubGlobal('window', { sessionStorage: storage })
    setWebRuntimeConfig({ baseUrl: 'http://127.0.0.1:8766/', token: 'web-secret' })

    expect(getWebRuntimeConfig()).toEqual({ baseUrl: 'http://127.0.0.1:8766', token: 'web-secret' })
    const runtime = await resolveRuntime()
    expect(runtime).toEqual({
      baseUrl: 'http://127.0.0.1:8766',
      token: 'web-secret',
      mode: 'remote',
    })

    const fetchMock = vi.fn(
      async () =>
        new Response(JSON.stringify([]), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
    )
    vi.stubGlobal('fetch', fetchMock)
    await getJson('/projects')
    expect(fetchMock).toHaveBeenCalledWith(
      'http://127.0.0.1:8766/api/v1/projects',
      expect.objectContaining({
        headers: expect.objectContaining({ Authorization: 'Bearer web-secret' }),
      })
    )

    clearWebRuntimeConfig()
    expect(getWebRuntimeConfig()).toBeNull()
  })

  it('prefers Electron window.ds bridge over Web gateway fallback', async () => {
    const storage = createSessionStorageMock()
    vi.stubGlobal('window', {
      sessionStorage: storage,
      ds: {
        getRuntime: async () => ({
          baseUrl: 'http://127.0.0.1:51234',
          token: 'electron-secret',
          mode: 'local',
        }),
      },
    })
    setWebRuntimeConfig({ baseUrl: 'http://127.0.0.1:8766', token: 'web-secret' })

    const runtime = await resolveRuntime()
    expect(runtime).toEqual({
      baseUrl: 'http://127.0.0.1:51234',
      token: 'electron-secret',
      mode: 'local',
    })
  })

  it('bootstraps same-origin gateway config from #gateway_token hash and cleans URL', async () => {
    const storage = createSessionStorageMock()
    const replaceState = vi.fn()
    vi.stubGlobal('window', {
      sessionStorage: storage,
      location: {
        origin: 'http://127.0.0.1:8766',
        pathname: '/',
        search: '',
        hash: '#gateway_token=boot-token-123',
      },
      history: { replaceState },
    })

    const runtime = await resolveRuntime()
    expect(runtime).toEqual({
      baseUrl: 'http://127.0.0.1:8766',
      token: 'boot-token-123',
      mode: 'remote',
    })
    expect(replaceState).toHaveBeenCalledWith(null, '', '/')
  })
})
