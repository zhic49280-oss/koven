/**
 * 提供方列表按 od-11 收口：三列（服务 / 密钥 / 状态 + 操作）、行内状态与空态。
 * 能力列已移出提供方表（能力归属搜索页的搜索源），这里同时守住「不再出现」。
 * SSR 渲染真实组件，不依赖 jsdom。
 */

import { describe, expect, it } from 'vitest'

import { renderMarkup } from '@/test/render'
import { ProviderTable } from './ModelsTab'
import { toProviders } from './settingsApi'
import type { ProviderRecord } from './settingsApi'

const NOW = Date.now()

function provider(overrides: Partial<ProviderRecord> = {}): ProviderRecord {
  return {
    id: 'openai',
    name: 'OpenAI',
    type: 'openai',
    base_url: 'https://api.openai.com/v1',
    default_model: 'gpt-4.1',
    models: ['gpt-4.1'],
    enabled: true,
    has_key: true,
    key_source: 'vault',
    timeout_s: 120,
    ...overrides,
  }
}

function table(
  providers: readonly ProviderRecord[],
  extra: Partial<Parameters<typeof ProviderTable>[0]> = {}
): string {
  return renderMarkup(
    <ProviderTable
      providers={providers}
      testingId={null}
      togglingId={null}
      onTest={() => undefined}
      onToggle={() => undefined}
      onSaveKey={() => undefined}
      onClearKey={() => undefined}
      onDelete={() => undefined}
      onLoadModels={() => undefined}
      {...extra}
    />
  )
}

function headers(html: string): string[] {
  return [...html.matchAll(/role="columnheader">([^<]+)</g)].map((match) => match[1])
}

function count(html: string, needle: string): number {
  return html.split(needle).length - 1
}

describe('提供方表 · 三列结构', () => {
  it('表头固定为 服务 / 密钥 / 状态 + 操作，能力列已移除', () => {
    const html = table([provider()])
    expect(headers(html)).toEqual(['服务', '密钥', '状态 + 操作'])
    expect(headers(html)).not.toContain('能力')
    expect(html).toContain('ds-cfg-table--providers')
    // 每一行是三个 cell，不残留能力列或旧的 Base URL / 模型列。
    expect(count(html, 'role="cell"')).toBe(3)
    expect(html).not.toContain('data-provider-caps=')
    expect(html).not.toContain('ds-cfg-table__caps')
    expect(html).not.toContain('ds-cfg-cap-none')
  })
})

describe('提供方表 · 状态列', () => {
  it('成功显示 成功 · 耗时 · 相对时间，并带 ok 圆点', () => {
    const html = table([
      provider({
        last_test: {
          at: new Date(NOW - 3 * 60_000).toISOString(),
          latency_ms: 412,
          ok: true,
          code: '',
          model: 'gpt-4.1',
        },
      }),
    ])
    expect(html).toContain('成功 · 412ms · 3 分钟前')
    expect(html).toContain('data-provider-last-test="ok"')
    expect(html).toContain('ds-cfg-prov-stat--ok')
    expect(html).toContain('ds-cfg-prov-stat__dot')
  })

  it('失败显示错误码与时间', () => {
    const html = table([
      provider({
        last_test: {
          at: new Date(NOW - 2 * 60 * 60_000).toISOString(),
          latency_ms: 0,
          ok: false,
          code: 'AUTH_FAILED',
          model: 'gpt-4.1',
        },
      }),
    ])
    expect(html).toContain('失败 · AUTH_FAILED · 2 小时前')
    expect(html).toContain('data-provider-last-test="fail"')
    expect(html).toContain('ds-cfg-prov-stat--fail')
  })

  it('没有 last_test 时显示未测试', () => {
    const html = table([provider({ last_test: null })])
    expect(html).toContain('未测试')
    expect(html).toContain('data-provider-last-test="none"')
    expect(html).toContain('ds-cfg-prov-stat--idle')
  })

  it('每行只有一个测试按钮，测试中按钮禁用且状态同步', () => {
    const html = table([provider()], { testingId: 'openai' })
    expect(count(html, 'data-provider-test="openai"')).toBe(1)
    expect(html).toContain('data-provider-last-test="testing"')
    expect(html).toContain('ds-cfg-prov-stat--busy')
    expect(html).toMatch(/<button[^>]*disabled=""[^>]*>测试中…<\/button>/)
  })
})

describe('提供方表 · 密钥与空态', () => {
  it('密钥列保留掩码、来源 chip 与 更换 / 清除 两个动作', () => {
    const html = table([provider({ key_source: 'env' })])
    expect(html).toContain('••••••••')
    expect(html).toContain('data-key-source="env"')
    expect(html).toContain('从 .env 读取')
    expect(html).toContain('data-provider-key-edit="openai"')
    expect(html).toContain('data-provider-key-clear="openai"')
    expect(html).toContain('>更换<')
    expect(html).toContain('>清除<')
  })

  it('空态只有一行字 + 一个主按钮', () => {
    const html = table([], { onAdd: () => undefined })
    expect(html).toContain('data-provider-empty="1"')
    expect(html).toContain('还没有提供方。')
    expect(html).toContain('data-provider-add="1"')
    expect(html).toContain('ds-cfg-btn--primary')
    expect(html).toContain('添加供应商')
    expect(html).not.toContain('data-provider-id=')
  })
})

describe('toProviders · 字段收窄', () => {
  it('只保留已知字段，能力等多余字段被丢弃', () => {
    const [row] = toProviders([
      { id: 'a', has_key: true, capabilities: ['search', 'extract'], api_key: 'sk-leak' },
    ])
    expect(row).not.toHaveProperty('capabilities')
    expect(row?.has_key).toBe(true)
    expect(row).not.toHaveProperty('api_key')
  })
})
