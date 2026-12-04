/**
 * 模型页（B-D5）行为测试：SSR 渲染 + 纯函数写入门槛 + 逐键 PUT。
 *
 * 只断言真实行为：文件值原样显示、缺失显示「未设置」、只提交改动键、
 * 422 字段原样展示、没有提供方时给出去添加的入口。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { JSX } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'

import { ApiError, resetRuntimeCache } from '@/api/client'
import { I18nProvider } from '@/i18n'
import {
  ModelConfigView,
  collectModelChanges,
  modelDraftError,
  modelDraftFromConfig,
  saveModelDraft,
} from './ModelTab'
import type { ModelDraft, ModelSaveFailure } from './ModelTab'
import { fetchSystemConfig, putSystemConfig } from './settingsApi'
import type { ProviderRecord, SystemConfigRecord } from './settingsApi'

const BASE = 'http://127.0.0.1:5099'

function jsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { 'content-type': 'application/json' },
  })
}

function stubRuntime(): void {
  vi.stubGlobal('window', {
    ds: { getRuntime: async () => ({ baseUrl: BASE, token: 'test-token' }) },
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

function render(node: JSX.Element, locale: 'zh-CN' | 'en-US' = 'zh-CN'): string {
  return renderToStaticMarkup(<I18nProvider initialLocale={locale}>{node}</I18nProvider>)
}

function serverConfig(overrides: Partial<SystemConfigRecord> = {}): SystemConfigRecord {
  return {
    config_file: 'C:/Users/me/AppData/Local/Koven/config.yaml',
    exists: true,
    values: {
      'model.provider': 'nous',
      'model.model': 'deepseek-v4.1',
      'model.reasoning_effort': 'medium',
    },
    writable_keys: ['model.model', 'model.provider', 'model.reasoning_effort'],
    limits: ['rewrites the file and drops comments'],
    ...overrides,
  }
}

function provider(overrides: Partial<ProviderRecord> = {}): ProviderRecord {
  return {
    id: 'nous',
    name: 'Nous',
    type: 'openai_compatible',
    base_url: 'https://api.example.com/v1',
    default_model: 'deepseek-v4.1',
    models: ['deepseek-v4.1', 'deepseek-v4.1-mini'],
    enabled: true,
    has_key: true,
    timeout_s: 120,
    ...overrides,
  }
}

function draftOf(overrides: Partial<ModelDraft> = {}): ModelDraft {
  return { provider: 'nous', model: 'deepseek-v4.1', reasoning: 'medium', ...overrides }
}

function renderView(
  config: SystemConfigRecord,
  overrides: Partial<Parameters<typeof ModelConfigView>[0]> = {},
  locale: 'zh-CN' | 'en-US' = 'zh-CN'
): string {
  return render(
    <ModelConfigView
      providers={[provider()]}
      config={config}
      draft={modelDraftFromConfig(config)}
      saving={false}
      loadError={null}
      providerError={null}
      error={null}
      failures={[]}
      notice={null}
      draftError={null}
      onDraft={() => undefined}
      onSave={() => undefined}
      onRetry={() => undefined}
      onGotoProviders={() => undefined}
      {...overrides}
    />,
    locale
  )
}

function buttonTag(html: string, marker: string): string {
  const index = html.indexOf(marker)
  if (index < 0) return ''
  return html.slice(html.lastIndexOf('<button', index), html.indexOf('>', index) + 1)
}

describe('modelDraftFromConfig / collectModelChanges', () => {
  it('缺失的键保持空串，不拿代码默认值冒充', () => {
    const config = serverConfig({
      values: { 'model.provider': 'nous', 'model.model': null, 'model.reasoning_effort': null },
    })
    expect(modelDraftFromConfig(config)).toEqual({ provider: 'nous', model: '', reasoning: '' })
  })

  it('只提交真正改动的键，按 provider → model → reasoning 顺序', () => {
    const config = serverConfig()
    const draft = draftOf({ provider: 'openai', model: 'gpt-5', reasoning: 'high' })
    expect(collectModelChanges(config, draft)).toEqual([
      { key: 'model.provider', value: 'openai' },
      { key: 'model.model', value: 'gpt-5' },
      { key: 'model.reasoning_effort', value: 'high' },
    ])
  })

  it('没改动或清空输入都不提交；清空已有值在提交前报错', () => {
    const config = serverConfig()
    expect(collectModelChanges(config, draftOf())).toEqual([])
    expect(collectModelChanges(config, draftOf({ model: '  ' }))).toEqual([])
    expect(modelDraftError(config, draftOf({ model: '  ' }))?.messageKey).toBe(
      'settings.model.modelRequired'
    )
  })

  it('后端没有返回的可写键不会被提交', () => {
    const config = serverConfig({ writable_keys: ['model.model', 'model.provider'] })
    expect(collectModelChanges(config, draftOf({ reasoning: 'high' }))).toEqual([])
  })
})

describe('saveModelDraft', () => {
  it('逐键提交后回读，成功时不产生失败项', async () => {
    const config = serverConfig()
    const put = vi.fn(async (_key: string, _value: unknown) => undefined)
    const reload = vi.fn(async () => serverConfig())
    const outcome = await saveModelDraft(config, draftOf({ model: 'deepseek-v5' }), {
      put,
      reload,
    })

    expect(put.mock.calls).toEqual([['model.model', 'deepseek-v5']])
    expect(reload).toHaveBeenCalledTimes(1)
    expect(outcome.failures).toEqual([])
    expect(outcome.refreshed).not.toBeNull()
  })

  it('422 保留字段与消息，其余键继续提交，并仍然回读', async () => {
    const config = serverConfig()
    const rejected = new ApiError(
      422,
      'INVALID_CONFIG_VALUE',
      '配置项 model.model 非法：不能为空字符串',
      '/api/v1/system/config',
      '',
      { field: 'model.model' }
    )
    const put = vi.fn(async (key: string) => {
      if (key === 'model.model') {
        throw rejected
      }
    })
    const reload = vi.fn(async () => serverConfig())
    const outcome = await saveModelDraft(
      config,
      draftOf({ model: 'bad-model', reasoning: 'high' }),
      { put, reload }
    )

    expect(put).toHaveBeenCalledTimes(2)
    expect(outcome.failures).toEqual([
      {
        key: 'model.model',
        field: 'model.model',
        message: '配置项 model.model 非法：不能为空字符串',
        status: 422,
      },
    ])
    expect(reload).toHaveBeenCalledTimes(1)
  })

  it('回读失败不假装已保存', async () => {
    const outcome = await saveModelDraft(serverConfig(), draftOf({ model: 'x' }), {
      put: async () => undefined,
      reload: async () => {
        throw new Error('boom')
      },
    })
    expect(outcome.failures).toEqual([])
    expect(outcome.refreshed).toBeNull()
    expect(outcome.reloadError).toBeInstanceOf(Error)
  })
})

describe('settingsApi · 模型键真实读写', () => {
  it('GET /system/config 读三个键，PUT 只带一个 key/value', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        jsonResponse({
          config_file: 'C:/Users/me/AppData/Local/Koven/config.yaml',
          exists: true,
          values: {
            'model.provider': 'nous',
            'model.model': 'deepseek-v4.1',
            'model.reasoning_effort': null,
          },
          writable_keys: ['model.model', 'model.provider', 'model.reasoning_effort'],
          limits: [],
        })
      )
      .mockResolvedValueOnce(
        jsonResponse({
          ok: true,
          key: 'model.reasoning_effort',
          value: 'high',
          config_file: 'C:/Users/me/AppData/Local/Koven/config.yaml',
          backup: null,
          limits: [],
        })
      )
    vi.stubGlobal('fetch', fetchMock)

    const record = await fetchSystemConfig()
    expect(record.values['model.reasoning_effort']).toBeNull()
    const written = await putSystemConfig('model.reasoning_effort', 'high')
    expect(written.ok).toBe(true)

    const [, init] = fetchMock.mock.calls[1] as unknown as [string, RequestInit]
    expect(init.method).toBe('PUT')
    expect(JSON.parse(String(init.body))).toEqual({
      key: 'model.reasoning_effort',
      value: 'high',
    })
  })
})

describe('ModelConfigView', () => {
  it('渲染三个可编辑项与文件里的真实值，没改动时保存按钮禁用', () => {
    const html = renderView(serverConfig())
    expect(html).toContain('data-model-input="model.provider"')
    expect(html).toContain('data-model-input="model.model"')
    expect(html).toContain('data-model-input="model.reasoning_effort"')
    expect(html).toContain('value="deepseek-v4.1"')
    expect(html).toContain('deepseek-v4.1-mini')
    expect(buttonTag(html, 'data-model-save')).toContain('disabled')
  })

  it('文件里没有的值显示「未设置」，并允许保存新选择', () => {
    const config = serverConfig({
      values: { 'model.provider': null, 'model.model': null, 'model.reasoning_effort': null },
    })
    const html = renderView(config)
    expect(html).toContain('未设置')
    expect(html).toMatch(/<option value=""[^>]*>未设置<\/option>/)
    const changed = renderView(config, {
      draft: draftOf({ provider: 'nous', model: 'deepseek-v4.1', reasoning: '' }),
    })
    expect(buttonTag(changed, 'data-model-save')).not.toContain('disabled')
  })

  it('没有提供方时给出空态与跳转入口，不渲染空下拉', () => {
    const html = renderView(serverConfig(), { providers: [] })
    expect(html).toContain('data-model-empty-providers')
    expect(html).toContain('还没有可用的提供方')
    expect(html).toContain('data-model-goto-providers')
  })

  it('提供方列表读取失败时显示真实错误，不误报「还没有提供方」', () => {
    const html = renderView(serverConfig(), {
      providers: [],
      providerError: {
        code: 'PROVIDERS_READ_FAILED',
        message: '读取提供方失败',
        status: 500,
        hint: '',
      },
    })
    expect(html).toContain('PROVIDERS_READ_FAILED')
    expect(html).not.toContain('data-model-empty-providers')
  })

  it('读取失败显示真实错误码与重试，不显示空表单', () => {
    const html = render(
      <ModelConfigView
        providers={[]}
        config={null}
        draft={draftOf()}
        saving={false}
        loadError={{ code: 'CONFIG_READ_FAILED', message: '读取配置失败', status: 500, hint: '' }}
        providerError={null}
        error={null}
        failures={[]}
        notice={null}
        draftError={null}
        onDraft={() => undefined}
        onSave={() => undefined}
        onRetry={() => undefined}
        onGotoProviders={() => undefined}
      />
    )
    expect(html).toContain('CONFIG_READ_FAILED')
    expect(html).toContain('data-model-retry')
    expect(html).not.toContain('data-model-save')
  })

  it('写入失败展示字段、后端消息与 HTTP 状态', () => {
    const failures: ModelSaveFailure[] = [
      {
        key: 'model.model',
        field: 'model.model',
        message: '配置项 model.model 非法：不能为空字符串',
        status: 422,
      },
    ]
    const html = renderView(serverConfig(), { failures })
    expect(html).toContain('data-model-failure="model.model"')
    expect(html).toContain('不能为空字符串')
    expect(html).toContain('HTTP 422')
  })

  it('保存成功后只显示已保存与文件位置，不铺开机制说明', () => {
    const html = renderView(serverConfig(), { notice: '已保存' })
    expect(html).toContain('data-model-notice')
    expect(html).toContain('已保存')
    expect(html).toContain('data-model-file')
    expect(html).not.toContain('rewrites the file and drops comments')
    expect(html).not.toContain('ds-cfg-limits')
  })

  it('文案红线：只留一句顶部说明，行内不再有解释句', () => {
    const html = renderView(serverConfig())
    const hints = html.match(/<p class="ds-cfg-hint">([^<]*)<\/p>/g) ?? []
    expect(hints).toHaveLength(1)
    const head = (hints[0] ?? '').replace(/<[^>]+>/g, '')
    expect(head.length).toBeLessThanOrEqual(18)
    expect(head).toContain('本机')
    for (const forbidden of [
      '重排',
      '注释',
      '环境变量',
      '接口',
      'GET',
      'PUT',
      '可以直接选择候选',
      '思考越深',
      '保存后写入本机配置文件',
    ]) {
      expect(html).not.toContain(forbidden)
    }
  })

  it('英文界面不混中文', () => {
    const html = renderView(
      serverConfig({
        values: { 'model.provider': null, 'model.model': null, 'model.reasoning_effort': null },
      }),
      {},
      'en-US'
    )
    expect(html).toContain('Team default model')
    expect(html).toContain('Not set')
    expect(html).not.toContain('未设置')
  })
})
