/**
 * B-A6：附件缩略图的数据通道 —— 带 Bearer 下载二进制并转成 objectURL。
 */

import { describe, expect, it } from 'vitest'
import { fetchAttachmentObjectUrl } from '@/api/chat'
import type { FetchLike } from '@/api/chat'

const runtime = async (): Promise<{ baseUrl: string; token: string }> => ({
  baseUrl: 'http://sidecar.test',
  token: 'tok-123',
})

describe('fetchAttachmentObjectUrl', () => {
  it('带 Authorization 请求附件，返回 blob: URL', async () => {
    const calls: Array<{ input: string; init?: RequestInit }> = []
    const fetchImpl: FetchLike = async (input, init) => {
      calls.push({ input, init })
      return new Response(new Blob([new Uint8Array([1, 2, 3])], { type: 'image/png' }), {
        status: 200,
      })
    }

    const url = await fetchAttachmentObjectUrl('att-1', { fetchImpl, runtime })
    expect(calls).toHaveLength(1)
    expect(calls[0].input).toBe('http://sidecar.test/api/v1/attachments/att-1')
    const headers = calls[0].init?.headers as Record<string, string>
    expect(headers.Authorization).toBe('Bearer tok-123')
    expect(url.startsWith('blob:')).toBe(true)
    URL.revokeObjectURL(url)
  })

  it('附件 id 会 URL 编码，404 时抛错而不是返回空图', async () => {
    const seen: string[] = []
    const fetchImpl: FetchLike = async (input) => {
      seen.push(input)
      return new Response('missing', { status: 404 })
    }

    await expect(
      fetchAttachmentObjectUrl('a/b c', { fetchImpl, runtime })
    ).rejects.toThrow('HTTP 404')
    expect(seen[0]).toBe('http://sidecar.test/api/v1/attachments/a%2Fb%20c')
  })
})
