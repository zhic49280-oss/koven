/**
 * 输入区模型选择（Koven）：
 * - `/providers` 响应收窄与两种包装形状；
 * - 默认选中第一条启用供应商的 default_model；
 * - 加载失败 / 空列表时下拉置灰并带 title 说明。
 */

import { describe, expect, it, vi } from 'vitest'
import { renderMarkup } from '@/test/render'
import ModelPicker, { buildModelOptions, defaultModelOption } from './ModelPicker'
import { fetchProviders, parseProviders } from './chatApi'
import type { ProviderSummary } from './chatApi'

const PROVIDERS: ProviderSummary[] = [
  {
    id: 'p1',
    name: 'Alpha',
    default_model: 'gpt-4',
    models: ['gpt-4', 'gpt-4o'],
    enabled: true,
  },
  {
    id: 'off',
    name: 'Disabled Co',
    default_model: 'off-model',
    models: ['off-model'],
    enabled: false,
  },
  {
    id: 'p2',
    name: 'Beta',
    default_model: 'claude-3',
    models: ['claude-3'],
    enabled: true,
  },
]

describe('模型下拉数据', () => {
  it('兼容数组与 { providers } 包装，并跳过非法条目', () => {
    expect(parseProviders(PROVIDERS)).toHaveLength(3)
    const wrapped = parseProviders({ providers: [PROVIDERS[0], null, 'bad'] })
    expect(wrapped).toEqual([PROVIDERS[0]])
    expect(parseProviders({ nope: true })).toEqual([])
  })

  it('拉取走 GET /providers', async () => {
    const get = vi.fn().mockResolvedValue(PROVIDERS)
    await expect(fetchProviders(get)).resolves.toHaveLength(3)
    expect(get).toHaveBeenCalledWith('/providers', undefined)
  })

  it('只保留启用供应商，默认模型排最前且去重', () => {
    const options = buildModelOptions(PROVIDERS)
    expect(options.map((option) => option.key)).toEqual([
      'p1::gpt-4',
      'p1::gpt-4o',
      'p2::claude-3',
    ])
    expect(options.some((option) => option.providerId === 'off')).toBe(false)
    expect(defaultModelOption(options)).toMatchObject({
      providerId: 'p1',
      providerName: 'Alpha',
      model: 'gpt-4',
    })
  })

  it('default_model 不在 models 里时仍作为默认项补进来', () => {
    const options = buildModelOptions([
      {
        id: 'p3',
        name: 'Gamma',
        default_model: 'only-default',
        models: ['other', 'only-default', 'other'],
        enabled: true,
      },
    ])
    expect(options.map((option) => option.model)).toEqual(['only-default', 'other'])
    expect(defaultModelOption(options)?.model).toBe('only-default')
  })
})

describe('ModelPicker 渲染', () => {
  it('展示供应商 + 模型组合，并默认选中第一家的默认模型', () => {
    const html = renderMarkup(<ModelPicker initialProviders={PROVIDERS} />)
    expect(html).toContain('data-testid="composer-model-picker"')
    expect(html).toContain('Alpha · gpt-4')
    expect(html).toContain('Beta · claude-3')
    expect(html).not.toContain('Disabled Co')
    expect(html).toMatch(/value="p1::gpt-4" selected=""/)
    expect(html).not.toContain('disabled=""')
  })

  it('加载失败时下拉置灰，title 保留真实原因', () => {
    const html = renderMarkup(<ModelPicker initialError="HTTP 500" />)
    expect(html).toContain('disabled=""')
    expect(html).toContain('模型列表加载失败：HTTP 500')
    expect(html).toContain('title="模型列表加载失败：HTTP 500"')
  })

  it('没有可用模型时同样置灰并说明', () => {
    const html = renderMarkup(<ModelPicker initialProviders={[]} />)
    expect(html).toContain('disabled=""')
    expect(html).toContain('没有可用模型')
    expect(html).toContain('title="当前没有启用的供应商或模型，请先在设置里添加"')
  })
})
