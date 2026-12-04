/**
 * B-D7 frontend contract: risk acknowledgement must be sent explicitly.
 *
 * The UI layer narrows provider/source payloads (risk_note included) and every
 * enable request carries `accept_risk` / `confirm`; a missing flag is a bug,
 * not a default. Requests go through the mocked client, no network.
 */

import { describe, expect, it, vi } from 'vitest'

vi.mock('@/api/client', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/client')>()
  return { ...actual, getJson: vi.fn(), postJson: vi.fn() }
})

import { getJson, postJson } from '@/api/client'
import {
  fetchCliSources,
  importCliSource,
  startOauth,
  toCliSources,
  toOAuthProviders,
} from './settingsApi'

const getMock = vi.mocked(getJson)
const postMock = vi.mocked(postJson)

describe('toOAuthProviders', () => {
  it('keeps risk_note and drops unknown fields', () => {
    const rows = toOAuthProviders([
      {
        provider: 'nous',
        label: 'Nous Portal',
        flow: 'device_code',
        supported: true,
        reason: '',
        risk_note: '可能违反服务条款',
        access_token: 'must-not-leak',
      },
    ])
    expect(rows).toHaveLength(1)
    expect(rows[0].risk_note).toBe('可能违反服务条款')
    expect(rows[0]).not.toHaveProperty('access_token')
  })

  it('returns an empty list for malformed payloads', () => {
    expect(toOAuthProviders(null)).toEqual([])
    expect(toOAuthProviders({ provider: 'nous' })).toEqual([])
  })
})

describe('toCliSources', () => {
  it('keeps per-source risk_note and the global note', () => {
    const record = toCliSources({
      risk_note: '全局风险',
      sources: [
        {
          source: 'codex',
          detected: true,
          status: 'ok',
          entries: [{ name: 'access_token', kind: 'oauth' }],
          risk_note: 'Codex 风险',
          access_token: 'must-not-leak',
        },
      ],
    })
    expect(record.riskNote).toBe('全局风险')
    expect(record.sources[0].risk_note).toBe('Codex 风险')
    expect(record.sources[0]).not.toHaveProperty('access_token')
  })

  it('returns empty results for malformed payloads', () => {
    expect(toCliSources(undefined)).toEqual({ sources: [], riskNote: '' })
  })
})

describe('enable requests carry consent flags', () => {
  it('startOauth sends accept_risk exactly as decided', async () => {
    postMock.mockResolvedValueOnce({
      provider: 'nous',
      label: 'Nous Portal',
      flow: 'device_code',
      state: 'pending',
      supported: true,
      provider_ready: false,
    })

    await startOauth('nous', true)

    expect(postMock).toHaveBeenCalledWith('/oauth/nous/start', { accept_risk: true })
  })

  it('startOauth can still send an explicit refusal', async () => {
    postMock.mockResolvedValueOnce({} as never)
    await startOauth('xai', false)
    expect(postMock).toHaveBeenCalledWith('/oauth/xai/start', { accept_risk: false })
  })

  it('importCliSource forwards the confirm flag instead of hardcoding true', async () => {
    postMock.mockResolvedValueOnce(undefined)
    await importCliSource('codex', false)
    expect(postMock).toHaveBeenCalledWith('/secrets/import/cli', {
      source: 'codex',
      confirm: false,
    })
  })

  it('fetchCliSources returns sources together with the global risk note', async () => {
    getMock.mockResolvedValueOnce({
      risk_note: '全局风险',
      sources: [{ source: 'codex', detected: true, status: 'ok', entries: [], risk_note: 'x' }],
    })
    const record = await fetchCliSources()
    expect(record.riskNote).toBe('全局风险')
    expect(record.sources).toHaveLength(1)
  })
})
