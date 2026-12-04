/**
 * Settings > General > runtime config card: targeted tests (SSR + mocked fetch).
 *
 * Covers reading real values, null -> "Not set", the PUT request body, and the
 * 422 field/message surfacing. No real network and no jsdom.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { ReactNode } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'

import { ApiError, resetRuntimeCache } from '@/api/client'
import { I18nProvider } from '@/i18n'
import {
  ConfigFilesView,
  collectConfigChanges,
  configDrafts,
  saveConfigDrafts,
  toConfigSaveFailure,
} from './ConfigFilesCard'
import type { ConfigSaveFailure } from './ConfigFilesCard'
import { fetchSystemConfig, putSystemConfig } from './settingsApi'
import type { SystemConfigRecord } from './settingsApi'

const BASE = 'http://127.0.0.1:5099'

function jsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { 'content-type': 'application/json' },
  })
}

function stubRuntime(): void {
  vi.stubGlobal('window', {
    ds: {
      getRuntime: async () => ({ baseUrl: BASE, token: 'test-token' }),
    },
  })
}

beforeEach(() => {
  resetRuntimeCache()
  stubRuntime()
})

afterEach(() => {
  vi.unstubAllGlobals()
  resetRuntimeCache()
})

function render(node: ReactNode, locale: 'zh-CN' | 'en-US' = 'zh-CN'): string {
  return renderToStaticMarkup(<I18nProvider initialLocale={locale}>{node}</I18nProvider>)
}

function serverConfig(overrides: Partial<SystemConfigRecord> = {}): SystemConfigRecord {
  return {
    config_file: 'C:/Users/me/.koven/config.yaml',
    exists: true,
    values: {
      'model.provider': 'nous',
      'model.model': 'deepseek-v4.1',
      'model.reasoning_effort': null,
      'agent.max_turns': 40,
      'agent.allow_writes': null,
      'web.search.primary': 'tavily',
      'gateway.host': '127.0.0.1',
      'gateway.port': 8420,
      // Present in values but absent from writable_keys on purpose.
      'not.writable': 'leak',
    },
    writable_keys: [
      'agent.allow_writes',
      'agent.max_turns',
      'gateway.host',
      'gateway.port',
      'model.model',
      'model.provider',
      'model.reasoning_effort',
      'web.search.primary',
    ],
    limits: ['written via structure rewrite, comments lost'],
    ...overrides,
  }
}

function renderView(config: SystemConfigRecord, overrides: Partial<Parameters<typeof ConfigFilesView>[0]> = {}): string {
  return render(
    <ConfigFilesView
      config={config}
      drafts={configDrafts(config)}
      saving={false}
      notice={null}
      failures={[]}
      loadError={null}
      opening={false}
      openError={null}
      onDraft={() => undefined}
      onSave={() => undefined}
      onRetry={() => undefined}
      onOpenDir={() => undefined}
      {...overrides}
    />
  )
}

describe('settingsApi · /system/config', () => {
  it('GET 返回文件真实值，缺失项保持 null（不填默认值）', async () => {
    const fetchMock = vi.fn(async () =>
      jsonResponse({
        config_file: 'C:/Users/me/.koven/config.yaml',
        exists: false,
        values: {
          'model.provider': 'nous',
          'agent.max_turns': null,
          'agent.allow_writes': false,
        },
        writable_keys: ['agent.allow_writes', 'agent.max_turns', 'model.provider'],
        limits: ['no env overrides'],
      })
    )
    vi.stubGlobal('fetch', fetchMock)

    const record = await fetchSystemConfig()

    expect(record.exists).toBe(false)
    expect(record.values['agent.max_turns']).toBeNull()
    expect(record.values['model.provider']).toBe('nous')
    expect(record.values['agent.allow_writes']).toBe(false)
    expect(record.writable_keys).toEqual(['agent.allow_writes', 'agent.max_turns', 'model.provider'])

    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe(`${BASE}/api/v1/system/config`)
    expect(init.method).toBe('GET')
  })

  it('PUT 逐键提交 {key,value}，返回备份路径', async () => {
    const fetchMock = vi.fn(async () =>
      jsonResponse({
        ok: true,
        key: 'agent.max_turns',
        value: 120,
        config_file: 'C:/Users/me/.koven/config.yaml',
        backup: 'C:/Users/me/.koven/config.yaml.bak',
        limits: [],
      })
    )
    vi.stubGlobal('fetch', fetchMock)

    const record = await putSystemConfig('agent.max_turns', 120)

    expect(record.ok).toBe(true)
    expect(record.backup).toBe('C:/Users/me/.koven/config.yaml.bak')

    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe(`${BASE}/api/v1/system/config`)
    expect(init.method).toBe('PUT')
    expect(JSON.parse(String(init.body))).toEqual({ key: 'agent.max_turns', value: 120 })
  })

  it('422 带 field 与消息，转换成可展示的失败项', async () => {
    const message = '配置项 agent.max_turns 非法：不能小于 1'
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        jsonResponse(
          {
            detail: {
              code: 'INVALID_CONFIG_VALUE',
              message,
              key: 'agent.max_turns',
              field: 'agent.max_turns',
            },
          },
          422
        )
      )
    )

    const caught = await putSystemConfig('agent.max_turns', 0).catch((error: unknown) => error)
    expect(caught).toBeInstanceOf(ApiError)
    const failure = toConfigSaveFailure('agent.max_turns', caught)
    expect(failure).toEqual({
      key: 'agent.max_turns',
      field: 'agent.max_turns',
      message,
      status: 422,
    })
  })
})

describe('配置卡片 · 渲染', () => {
  it('只渲染 writable_keys 里的键，文件值原样显示，null 显示「未设置」', () => {
    const html = renderView(serverConfig())

    expect(html).toContain('data-config-row="agent.max_turns"')
    expect(html).toContain('data-config-value="agent.max_turns">40<')
    expect(html).toContain('data-config-unset="agent.allow_writes"')
    expect(html).toContain('未设置')
    // values 里有、但 writable_keys 没有的键绝不渲染。
    expect(html).not.toContain('data-config-row="not.writable"')
    expect(html).not.toContain('leak')
  })

  it('按类型给出开关 / 下拉 / 数字输入', () => {
    const html = renderView(serverConfig())

    expect(html).toMatch(/data-config-input="agent\.allow_writes"><button[^>]*role="switch"/)
    expect(html).toContain('data-config-input="web.search.primary"')
    expect(html).toContain('<select')
    expect(html).toMatch(/data-config-input="agent\.max_turns"[^>]*type="number"/)
    expect(html).toMatch(/data-config-input="gateway\.host"[^>]*type="text"/)
  })

  it('model.* 归「设置→模型」管，不在这张卡重复渲染（后端仍照旧返回）', () => {
    const config = serverConfig()
    // Backend contract unchanged: these keys stay writable, the UI just owns them elsewhere.
    expect(config.writable_keys).toEqual(
      expect.arrayContaining(['model.provider', 'model.model', 'model.reasoning_effort'])
    )

    const html = renderView(config)

    for (const key of ['model.provider', 'model.model', 'model.reasoning_effort']) {
      expect(html).not.toContain(`data-config-row="${key}"`)
    }
    expect(html).not.toContain('默认供应商')
    expect(html).not.toContain('默认模型')
    expect(html).not.toContain('思考等级')
  })

  it('不渲染后端的机制说明（limits）与 config.yaml 路径行', () => {
    const html = renderView(serverConfig())

    expect(html).not.toContain('data-config-limits')
    expect(html).not.toContain('written via structure rewrite')
    expect(html).not.toContain('data-config-file')
    expect(html).not.toContain('C:/Users/me/.koven/config.yaml')
    expect(html).not.toContain('显示 config.yaml 里的真实值')
    expect(html).not.toContain('代码默认值')
    expect(html).not.toContain('重排')
    expect(html).not.toContain('注释')
  })

  it('后端多给的未知可写键仍然渲染（不静默丢失）', () => {
    const base = serverConfig()
    const html = renderView(serverConfig({ writable_keys: [...base.writable_keys, 'future.flag'] }))

    expect(html).toContain('data-config-row="future.flag"')
    expect(html).toMatch(/data-config-input="future\.flag"[^>]*type="text"/)
  })

  it('422 失败展示字段与后端消息，不静默', () => {
    const failures: ConfigSaveFailure[] = [
      {
        key: 'agent.max_turns',
        field: 'agent.max_turns',
        message: '配置项 agent.max_turns 非法：不能小于 1',
        status: 422,
      },
    ]
    const html = renderView(serverConfig(), { failures })

    expect(html).toContain('data-config-error="agent.max_turns"')
    expect(html).toContain('不能小于 1')
    expect(html).toContain('HTTP 422')
  })

  it('保存成功后显示已保存，并保留打开配置目录入口', () => {
    const html = renderView(serverConfig(), { notice: 'saved' })

    expect(html).toContain('data-config-saved')
    expect(html).toContain('已保存')
    expect(html).toContain('data-config-open-dir')
    expect(html).toContain('打开配置目录')
  })
})

describe('collectConfigChanges · 保存请求体', () => {
  it('只提交真正改动的可写键，并按类型给出值', () => {
    const config = serverConfig()
    const drafts = configDrafts(config)
    drafts['agent.max_turns'] = '120'
    drafts['agent.allow_writes'] = true
    drafts['model.provider'] = 'nous'
    drafts['gateway.port'] = '9000'
    // Nested key not in writable_keys must be ignored.
    drafts['not.writable'] = 'changed'

    expect(collectConfigChanges(config, drafts)).toEqual([
      { key: 'agent.allow_writes', value: true },
      { key: 'agent.max_turns', value: 120 },
      { key: 'gateway.port', value: 9000 },
    ])
  })

  it('非整数的数字输入不猜类型，原样交给后端校验', () => {
    const config = serverConfig()
    const drafts = configDrafts(config)
    drafts['agent.max_turns'] = 'abc'

    expect(collectConfigChanges(config, drafts)).toEqual([{ key: 'agent.max_turns', value: 'abc' }])
  })

  it('没有改动时不提交任何键', () => {
    const config = serverConfig()
    expect(collectConfigChanges(config, configDrafts(config))).toEqual([])
  })
})

describe('saveConfigDrafts · 逐键 PUT 与回读', () => {
  it('按可写键顺序逐个提交，成功后重新 GET 一次', async () => {
    const config = serverConfig()
    const drafts = configDrafts(config)
    drafts['agent.max_turns'] = '120'
    drafts['agent.allow_writes'] = true

    const put = vi.fn(async (_key: string, _value: unknown) => undefined)
    const reload = vi.fn(async () => serverConfig())
    const outcome = await saveConfigDrafts(config, drafts, { put, reload })

    expect(put.mock.calls).toEqual([
      ['agent.allow_writes', true],
      ['agent.max_turns', 120],
    ])
    expect(reload).toHaveBeenCalledTimes(1)
    expect(outcome.failures).toEqual([])
    expect(outcome.refreshed).not.toBeNull()
  })

  it('单个键 422 不中断其余键，失败保留 field，且仍重新 GET', async () => {
    const config = serverConfig()
    const drafts = configDrafts(config)
    drafts['agent.max_turns'] = '0'
    drafts['gateway.port'] = '9000'
    const rejected = new ApiError(
      422,
      'INVALID_CONFIG_VALUE',
      '配置项 agent.max_turns 非法：不能小于 1',
      '/api/v1/system/config',
      '',
      { field: 'agent.max_turns' }
    )
    const put = vi.fn(async (key: string) => {
      if (key === 'agent.max_turns') {
        throw rejected
      }
    })
    const reload = vi.fn(async () => serverConfig())
    const outcome = await saveConfigDrafts(config, drafts, { put, reload })

    expect(put).toHaveBeenCalledTimes(2)
    expect(outcome.failures).toEqual([
      {
        key: 'agent.max_turns',
        field: 'agent.max_turns',
        message: '配置项 agent.max_turns 非法：不能小于 1',
        status: 422,
      },
    ])
    expect(reload).toHaveBeenCalledTimes(1)
  })

  it('回读失败不假装已保存：refreshed 为 null 且带 reloadError', async () => {
    const config = serverConfig()
    const drafts = configDrafts(config)
    drafts['gateway.port'] = '9000'
    const reloadError = new Error('boom')

    const outcome = await saveConfigDrafts(config, drafts, {
      put: async () => undefined,
      reload: async () => {
        throw reloadError
      },
    })

    expect(outcome.failures).toEqual([])
    expect(outcome.refreshed).toBeNull()
    expect(outcome.reloadError).toBe(reloadError)
  })
})
