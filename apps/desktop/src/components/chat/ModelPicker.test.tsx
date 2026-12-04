/**
 * Composer model picker: provider parsing, enabled filtering and the
 * two-level selects delegated to the shared `settings/ModelPicker`.
 */

import { describe, expect, it, vi } from 'vitest'
import { renderMarkup } from '@/test/render'
import ModelPicker, { modelOptionsOf, usableProviders } from './ModelPicker'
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

const XIAOMI_MODELS = [
  'mimo-v2-flash',
  'mimo-v2-pro',
  'mimo-v2-max',
  'mimo-v2.5',
  'mimo-v2.5-pro',
  'mi-lm-7b',
  'mi-lm-13b',
]

const XIAOMI: ProviderSummary = {
  id: 'xiaomi',
  name: '小米',
  default_model: 'mimo-v2-flash',
  models: XIAOMI_MODELS,
  enabled: true,
}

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

  it('只保留启用且至少有一个模型的供应商', () => {
    expect(usableProviders(PROVIDERS).map((provider) => provider.id)).toEqual(['p1', 'p2'])
    expect(
      usableProviders([
        { id: 'x', name: 'X', default_model: '', models: [], enabled: true },
      ])
    ).toEqual([])
  })
})

describe('ModelPicker 渲染', () => {
  it('提供方与模型分成两个下拉，默认选中第一家的默认模型', () => {
    const html = renderMarkup(<ModelPicker initialProviders={PROVIDERS} />)
    expect(html).toContain('data-testid="composer-model-picker"')
    expect(html).toContain('data-testid="composer-model-provider"')
    expect(html).toContain('data-testid="composer-model-model"')
    expect(html).toContain('Alpha')
    expect(html).toContain('Beta')
    expect(html).not.toContain('Disabled Co')
    expect(html).toContain('<option value="gpt-4" selected=""')
    expect(html).toContain('<option value="gpt-4o"')
    expect(html).not.toContain('disabled=""')
  })

  it('小米 7 个模型全部出现在模型下拉里', () => {
    const html = renderMarkup(<ModelPicker initialProviders={[XIAOMI]} />)
    for (const model of XIAOMI_MODELS) {
      expect(html).toContain(`<option value="${model}"`)
    }
    // The old flat select only rendered one combined option per provider.
    expect(html).not.toContain('小米 ·')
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

describe('/model 候选项与受控选择', () => {
  it('modelOptionsOf 只列启用供应商的真实模型，供应商内去重', () => {
    expect(modelOptionsOf(usableProviders(PROVIDERS))).toEqual([
      { providerId: 'p1', providerName: 'Alpha', model: 'gpt-4' },
      { providerId: 'p1', providerName: 'Alpha', model: 'gpt-4o' },
      { providerId: 'p2', providerName: 'Beta', model: 'claude-3' },
    ])
  })

  it('selection 受控时下拉显示指定模型（/model 写入的效果）', () => {
    const html = renderMarkup(
      <ModelPicker
        initialProviders={PROVIDERS}
        selection={{ providerId: 'p2', model: 'claude-3' }}
      />
    )
    expect(html).toContain('<option value="claude-3" selected=""')
    expect(html).toMatch(/<select[^>]*data-testid="composer-model-provider"[^>]*>[\s\S]*value="p2"/)
  })
})
