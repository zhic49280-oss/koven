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
  toProviderCatalog,
} from './settingsApi'

const getMock = vi.mocked(getJson)
const postMock = vi.mocked(postJson)

describe('toProviderCatalog', () => {
  it('keeps the fields the account page groups and renders by', () => {
    const rows = toProviderCatalog([
      {
        id: 'codex',
        label: 'Codex CLI',
        logo_id: 'openai',
        auth_kind: 'cli',
        surface: 'official_cli',
        oauth_provider: '',
        cli_source: 'codex',
        preset_id: '',
        supported: true,
        how_to: '先在终端运行 codex login',
        access_token: 'must-not-leak',
      },
    ])
    expect(rows).toHaveLength(1)
    expect(rows[0]).toMatchObject({
      id: 'codex',
      logo_id: 'openai',
      auth_kind: 'cli',
      surface: 'official_cli',
      cli_source: 'codex',
    })
    expect(rows[0]).not.toHaveProperty('access_token')
  })

  it('never de-duplicates by id: (id, auth_kind) is the identity', () => {
    const rows = toProviderCatalog([
      { id: 'xai', label: 'xAI Grok', auth_kind: 'oauth', surface: 'subscription_login' },
      { id: 'xai', label: 'xAI Grok', auth_kind: 'api_key', surface: 'api_key' },
    ])
    expect(rows.map((row) => `${row.id}:${row.auth_kind}`)).toEqual([
      'xai:oauth',
      'xai:api_key',
    ])
  })

  it('drops rows without an id and treats a missing supported flag as supported', () => {
    const rows = toProviderCatalog([
      { label: 'no id' },
      { id: 'nous', label: 'Nous Portal', auth_kind: 'oauth' },
    ])
    expect(rows).toHaveLength(1)
    expect(rows[0].id).toBe('nous')
    expect(rows[0].supported).toBe(true)
    expect(rows[0].surface).toBe('api_key')
  })

  it('returns an empty list for malformed payloads', () => {
    expect(toProviderCatalog(null)).toEqual([])
    expect(toProviderCatalog({ entries: [] })).toEqual([])
  })
})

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

  it('keeps the backend copy fields the three-group layout needs', () => {
    const record = toCliSources({
      group: 'official_cli',
      group_label: '官方 CLI 登录',
      action_label: '读取',
      action_label_logged_in: '已登录',
      risk_note: '全局风险',
      sources: [
        {
          source: 'codex',
          label: 'Codex CLI',
          status: 'ok',
          detected: true,
          how_to: '先在终端运行 codex login',
          group: 'official_cli',
          group_label: '官方 CLI 登录',
          action_label: '读取',
          action_label_logged_in: '已登录',
          supported: true,
          unsupported_reason: '',
          entries: [],
        },
        {
          source: 'gemini',
          label: 'Gemini CLI',
          status: 'unsupported',
          detected: false,
          how_to: '',
          group: 'official_cli',
          group_label: '官方 CLI 登录',
          action_label: '读取',
          action_label_logged_in: '已登录',
          supported: false,
          unsupported_reason: '官方没有导出路径',
          entries: [],
        },
      ],
    })
    expect(record.groupLabel).toBe('官方 CLI 登录')
    expect(record.actionLabel).toBe('读取')
    expect(record.actionLabelLoggedIn).toBe('已登录')
    expect(record.sources[0].label).toBe('Codex CLI')
    expect(record.sources[0].how_to).toBe('先在终端运行 codex login')
    expect(record.sources[1].supported).toBe(false)
    expect(record.sources[1].unsupported_reason).toBe('官方没有导出路径')
  })

  it('treats a missing supported flag as readable for older backends', () => {
    const record = toCliSources({ sources: [{ source: 'codex', status: 'ok' }] })
    expect(record.sources[0].supported).toBe(true)
  })

  it('returns empty results for malformed payloads', () => {
    expect(toCliSources(undefined)).toEqual({
      sources: [],
      riskNote: '',
      group: '',
      groupLabel: '',
      actionLabel: '',
      actionLabelLoggedIn: '',
    })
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
