/**
 * 远程引擎 · 渲染层注入（vitest，不启动真实网络）。
 *
 * 主进程把远程引擎的 `{baseUrl, token}` 通过 `window.ds.getRuntime()` 交给渲染层；
 * 这里断言 REST 客户端**照用**这组值（不自己拼 localhost/端口），并且远程不可达 /
 * 鉴权失败时把真实原因抛给调用方，不伪装成功、不回显 token。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { ApiError, getJson, resetRuntimeCache } from './client'

/** 替换 preload 桥：只提供本文件用到的 getRuntime。 */
function stubRuntime(runtime: Record<string, unknown>): void {
  vi.stubGlobal('window', {
    ds: {
      getRuntime: async () => runtime,
    },
  })
}

function jsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  resetRuntimeCache()
})

afterEach(() => {
  vi.unstubAllGlobals()
  resetRuntimeCache()
})

describe('远程引擎 · 渲染层注入的 baseUrl + token', () => {
  it('请求发往主进程给的远程地址，并带 Bearer token（不拼 127.0.0.1）', async () => {
    stubRuntime({
      baseUrl: 'https://koven.example.com',
      token: 'remote-token-value',
      mode: 'remote',
    })
    const fetchMock = vi.fn(async () => jsonResponse([]))
    vi.stubGlobal('fetch', fetchMock)

    await getJson('/projects')

    expect(fetchMock).toHaveBeenCalledTimes(1)
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe('https://koven.example.com/api/v1/projects')
    expect(url).not.toContain('127.0.0.1')
    const headers = init.headers as Record<string, string>
    expect(headers.Authorization).toBe('Bearer remote-token-value')
  })

  it('远程 401：按后端 detail 抛 ApiError，错误消息不含 token', async () => {
    stubRuntime({
      baseUrl: 'https://koven.example.com',
      token: 'remote-token-value',
      mode: 'remote',
    })
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        jsonResponse(
          { detail: { code: 'UNAUTHORIZED', message: '令牌无效', hint: '检查访问令牌' } },
          401
        )
      )
    )

    const error = await getJson('/projects').then(
      () => null,
      (reason: unknown) => reason
    )

    expect(error).toBeInstanceOf(ApiError)
    const apiError = error as ApiError
    expect(apiError.status).toBe(401)
    expect(apiError.code).toBe('UNAUTHORIZED')
    expect(apiError.message).not.toContain('remote-token-value')
  })

  it('主进程标记远程不可达：直接抛可区分原因，且不发起请求', async () => {
    stubRuntime({
      baseUrl: '',
      token: '',
      mode: 'remote',
      error: '连不上远程服务：timeout after 5000ms',
      errorCode: 'ENGINE_UNREACHABLE',
    })
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)

    const error = await getJson('/projects').then(
      () => null,
      (reason: unknown) => reason
    )

    expect(error).toBeInstanceOf(ApiError)
    const apiError = error as ApiError
    expect(apiError.status).toBe(0)
    expect(apiError.code).toBe('ENGINE_UNREACHABLE')
    expect(apiError.message).toContain('timeout after 5000ms')
    expect(apiError.hint).toContain('引擎')
    expect(fetchMock).not.toHaveBeenCalled()
  })
})
