import { describe, expect, it } from 'vitest'

import {
  isSameHttpOrigin,
  isTrustedUrl,
  normalizeLoopbackEngineOrigin,
} from '../../shared/trusted_origin'

describe('trusted_origin', () => {
  it('accepts loopback http origins and rejects remote or credentialed origins', () => {
    expect(normalizeLoopbackEngineOrigin('http://127.0.0.1:51234/')).toBe('http://127.0.0.1:51234')
    expect(normalizeLoopbackEngineOrigin('http://localhost:8000')).toBe('http://localhost:8000')
    expect(normalizeLoopbackEngineOrigin('http://[::1]:8080/app')).toBe('http://[::1]:8080')

    expect(normalizeLoopbackEngineOrigin('https://127.0.0.1:51234')).toBeNull()
    expect(normalizeLoopbackEngineOrigin('http://user:pass@127.0.0.1:51234')).toBeNull()
    expect(normalizeLoopbackEngineOrigin('http://10.0.0.5:8000')).toBeNull()
    expect(normalizeLoopbackEngineOrigin('')).toBeNull()
  })

  it('validates file://, devServerUrl, and exact loopback engineOrigin without prefix bypasses', () => {
    const engineOrigin = 'http://127.0.0.1:51234'
    const devServerUrl = 'http://127.0.0.1:5173'

    expect(isTrustedUrl('file:///C:/koven/index.html', { engineOrigin })).toBe(true)
    expect(isTrustedUrl('http://127.0.0.1:5173/chat', { devServerUrl, engineOrigin })).toBe(true)
    expect(isTrustedUrl('http://127.0.0.1:51234/', { engineOrigin })).toBe(true)
    expect(isTrustedUrl('http://127.0.0.1:51234/settings/team?tab=models', { engineOrigin })).toBe(true)

    expect(isTrustedUrl('http://127.0.0.1:51235/', { engineOrigin })).toBe(false)
    expect(isTrustedUrl('http://127.0.0.1:51234.evil.com/', { engineOrigin })).toBe(false)
    expect(isTrustedUrl('http://127.0.0.1:5173.evil.com/', { devServerUrl })).toBe(false)
    expect(isTrustedUrl('https://evil.example/', { engineOrigin })).toBe(false)
    expect(isTrustedUrl('about:blank', { engineOrigin })).toBe(false)
    expect(isTrustedUrl('http://10.0.0.5:8000/', { engineOrigin: 'http://10.0.0.5:8000' })).toBe(false)
  })

  it('checks same http(s) origin for in-app navigation guard', () => {
    expect(isSameHttpOrigin('http://127.0.0.1:51234/settings', 'http://127.0.0.1:51234/')).toBe(true)
    expect(isSameHttpOrigin('http://127.0.0.1:51235/', 'http://127.0.0.1:51234/')).toBe(false)
    expect(isSameHttpOrigin('https://portal.nousresearch.com/', 'http://127.0.0.1:51234/')).toBe(false)
    expect(isSameHttpOrigin('file:///a.html', 'file:///b.html')).toBe(false)
  })
})
