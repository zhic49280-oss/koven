/**
 * S11 模型选择器的纯逻辑：只列 enabled、按凭据分组、搜索、键盘顺序。
 * 这些规则漂移时界面会「看起来正常但少了一行」，所以钉在单测里。
 */

import { describe, expect, it } from 'vitest'
import type { ProviderSummary } from '@/api/chat'
import {
  buildModelGroups,
  flattenModels,
  initialModelIndex,
  kindLabelKey,
  modelKey,
  modelKind,
  moveModelIndex,
  providerState,
} from './modelPicker'

function provider(overrides: Partial<ProviderSummary> = {}): ProviderSummary {
  return {
    id: 'p1',
    name: 'Nous Portal',
    default_model: 'Hermes-4-405B',
    models: ['Hermes-4-405B'],
    enabled: true,
    credential_kind: 'oauth_device',
    has_key: true,
    last_test: null,
    ...overrides,
  }
}

describe('只列已启用的来源', () => {
  it('enabled=false 的来源整组不出现', () => {
    const groups = buildModelGroups({
      providers: [
        provider({ id: 'on', name: 'On' }),
        provider({ id: 'off', name: 'Off', enabled: false }),
      ],
      query: '',
    })
    expect(groups.map((group) => group.providerId)).toEqual(['on'])
  })

  it('没有模型的来源也不占一行', () => {
    const groups = buildModelGroups({
      providers: [provider({ id: 'empty', models: [] })],
      query: '',
    })
    expect(groups).toEqual([])
  })
})

describe('按 credential_kind 分组', () => {
  it('订阅 → 官方 CLI → API Key，不看返回顺序', () => {
    const groups = buildModelGroups({
      providers: [
        provider({ id: 'key', name: 'DeepSeek', credential_kind: 'api_key', models: ['deepseek-chat'] }),
        provider({ id: 'cli', name: 'Claude Code', credential_kind: 'oauth_cli_import', models: ['Opus 4.5'] }),
        provider({ id: 'sub', name: 'Nous Portal', credential_kind: 'oauth_device', models: ['Hermes-4-405B'] }),
      ],
      query: '',
    })
    expect(groups.map((group) => group.providerId)).toEqual(['sub', 'cli', 'key'])
    expect(groups.map((group) => group.kindKey)).toEqual([
      'settings.v2.account.kind.sub',
      'settings.v2.account.kind.cli',
      'settings.v2.account.kind.key',
    ])
  })

  it('同一个 provider 用两种凭据出现两次：去重键是 id + kind', () => {
    const groups = buildModelGroups({
      providers: [
        provider({ id: 'xai', name: 'xAI', credential_kind: 'oauth_device', models: ['grok-4'] }),
        provider({ id: 'xai', name: 'xAI', credential_kind: 'api_key', models: ['grok-4'] }),
      ],
      query: '',
    })
    expect(groups).toHaveLength(2)
    expect(new Set(groups.map((group) => group.key)).size).toBe(2)
    expect(groups[0].kind).toBe('subscription')
    expect(groups[1].kind).toBe('api_key')
  })

  it('未登记的 credential_kind 落成 other，不冒充订阅', () => {
    expect(modelKind('oauth_device')).toBe('subscription')
    expect(modelKind('oauth_cli_import')).toBe('cli')
    expect(modelKind('api_key')).toBe('api_key')
    expect(modelKind(undefined)).toBe('api_key')
    expect(modelKind('ldap')).toBe('other')
    expect(kindLabelKey('other')).toBe('settings.v2.account.kind.key')
  })
})

describe('搜索', () => {
  const providers = [
    provider({ id: 'claude', name: 'Claude Code', credential_kind: 'oauth_cli_import', models: ['Opus 4.5', 'Sonnet 4.5'] }),
    provider({ id: 'ds', name: 'DeepSeek', credential_kind: 'api_key', models: ['deepseek-chat'] }),
  ]

  it('命中模型名（大小写不敏感）', () => {
    const groups = buildModelGroups({ providers, query: 'opus' })
    expect(flattenModels(groups).map((option) => option.model)).toEqual(['Opus 4.5'])
  })

  it('命中来源名，组里所有模型都留下', () => {
    const groups = buildModelGroups({ providers, query: 'claude' })
    expect(flattenModels(groups).map((option) => option.model)).toEqual(['Opus 4.5', 'Sonnet 4.5'])
  })

  it('都不匹配返回空数组（界面渲染「没有匹配的模型」）', () => {
    expect(buildModelGroups({ providers, query: 'gpt-9' })).toEqual([])
  })

  it('前后空格不影响匹配', () => {
    expect(buildModelGroups({ providers, query: '  deepseek ' })).toHaveLength(1)
  })
})

describe('组内顺序', () => {
  const providers = [
    provider({
      id: 'claude',
      name: 'Claude Code',
      credential_kind: 'oauth_cli_import',
      models: ['Opus 4.5', 'Sonnet 4.5', 'Haiku 4.5'],
    }),
  ]

  it('当前选中排第一，其余保持来源顺序', () => {
    const groups = buildModelGroups({
      providers,
      query: '',
      selected: { providerId: 'claude', model: 'Sonnet 4.5' },
    })
    expect(groups[0].models.map((option) => option.model)).toEqual([
      'Sonnet 4.5',
      'Opus 4.5',
      'Haiku 4.5',
    ])
  })

  it('最近使用的排在选中之后', () => {
    const groups = buildModelGroups({
      providers,
      query: '',
      selected: { providerId: 'claude', model: 'Sonnet 4.5' },
      recent: ['Haiku 4.5'],
    })
    expect(groups[0].models.map((option) => option.model)).toEqual([
      'Sonnet 4.5',
      'Haiku 4.5',
      'Opus 4.5',
    ])
  })

  it('别的来源的选中不影响这一组', () => {
    const groups = buildModelGroups({
      providers,
      query: '',
      selected: { providerId: 'other', model: 'Sonnet 4.5' },
    })
    expect(groups[0].models.map((option) => option.model)).toEqual([
      'Opus 4.5',
      'Sonnet 4.5',
      'Haiku 4.5',
    ])
  })
})

describe('键盘与首屏高亮', () => {
  it('↑↓ 在可见行上环绕', () => {
    expect(moveModelIndex(0, 1, 3)).toBe(1)
    expect(moveModelIndex(2, 1, 3)).toBe(0)
    expect(moveModelIndex(0, -1, 3)).toBe(2)
    expect(moveModelIndex(0, 1, 0)).toBe(0)
  })

  it('首屏高亮当前选中，没有就第一条', () => {
    const options = flattenModels(
      buildModelGroups({
        providers: [provider({ id: 'a', models: ['m1', 'm2'] })],
        query: '',
      })
    )
    expect(initialModelIndex(options, null)).toBe(0)
    expect(initialModelIndex(options, { providerId: 'a', model: 'm2' })).toBe(1)
    expect(initialModelIndex(options, { providerId: 'zzz', model: 'm2' })).toBe(0)
  })

  it('modelKey 区分来源', () => {
    expect(modelKey({ providerId: 'a', model: 'm' })).not.toBe(modelKey({ providerId: 'b', model: 'm' }))
  })
})

describe('来源状态文案', () => {
  it('订阅看凭据在不在，API Key 看上次真实测试', () => {
    expect(providerState(provider({ credential_kind: 'oauth_device', has_key: true })).key).toBe(
      'composer.model.state.sub'
    )
    expect(providerState(provider({ credential_kind: 'oauth_device', has_key: false })).key).toBe(
      'composer.model.state.missing'
    )
    expect(providerState(provider({ credential_kind: 'oauth_cli_import', has_key: true })).key).toBe(
      'composer.model.state.cli'
    )
    expect(
      providerState(
        provider({ credential_kind: 'api_key', last_test: { ok: true, code: '200', model: 'x' } })
      )
    ).toEqual({ key: 'composer.model.state.http', code: '200' })
    expect(providerState(provider({ credential_kind: 'api_key', last_test: null })).key).toBe(
      'composer.model.state.untested'
    )
  })
})
