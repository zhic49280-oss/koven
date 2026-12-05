/**
 * Composer 模型选择器（批次 2）：收起态是一个按钮，浮层分组 + 真实动作。
 * SSR 不能点，所以「点开后的结构」用 `initialOpen` 注入，交互规则由纯函数覆盖。
 */

import { describe, expect, it, vi } from 'vitest'
import { renderMarkup } from '@/test/render'
import ModelPicker, { modelChoices, modelOptionsOf, usableProviders } from './ModelPicker'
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

describe('模型数据', () => {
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

  it('modelOptionsOf 只列启用供应商的真实模型，供应商内去重', () => {
    expect(modelOptionsOf(usableProviders(PROVIDERS))).toEqual([
      { providerId: 'p1', providerName: 'Alpha', model: 'gpt-4' },
      { providerId: 'p1', providerName: 'Alpha', model: 'gpt-4o' },
      { providerId: 'p2', providerName: 'Beta', model: 'claude-3' },
    ])
  })

  it('浮层分组：供应商默认模型进「推荐」，其余进「其他模型」', () => {
    const choices = modelChoices(usableProviders(PROVIDERS))
    expect(choices.filter((choice) => choice.recommended).map((choice) => choice.model)).toEqual([
      'gpt-4',
      'claude-3',
    ])
    expect(choices.filter((choice) => !choice.recommended).map((choice) => choice.model)).toEqual([
      'gpt-4o',
    ])
  })
})

describe('ModelPicker 收起态', () => {
  it('只有一个按钮，显示当前模型名（默认第一家的默认模型）', () => {
    const html = renderMarkup(<ModelPicker initialProviders={PROVIDERS} />)
    expect(html).toContain('data-testid="composer-model-picker"')
    expect(html).toContain('data-testid="composer-model-button"')
    expect(html).toContain('gpt-4')
    // 旧的并排两个 select 已经不存在。
    expect(html).not.toContain('<select')
    expect(html).not.toContain('data-testid="composer-model-provider"')
    expect(html).not.toContain('data-testid="composer-model-model"')
    // 浮层默认收起。
    expect(html).not.toContain('data-testid="composer-model-popover"')
  })

  it('selection 受控时按钮显示指定模型（/model 写入的效果）', () => {
    const html = renderMarkup(
      <ModelPicker
        initialProviders={PROVIDERS}
        selection={{ providerId: 'p2', model: 'claude-3' }}
      />
    )
    expect(html).toContain('claude-3')
    expect(html).not.toContain('>gpt-4<')
  })

  it('加载失败时按钮禁用，title 保留真实原因', () => {
    const html = renderMarkup(<ModelPicker initialError="HTTP 500" />)
    expect(html).toContain('disabled=""')
    expect(html).toContain('模型列表加载失败：HTTP 500')
  })

  it('没有可用模型时同样禁用并说明', () => {
    const html = renderMarkup(<ModelPicker initialProviders={[]} />)
    expect(html).toContain('disabled=""')
    expect(html).toContain('没有可用模型')
  })
})

describe('ModelPicker 浮层', () => {
  it('分「推荐 / 其他模型」两组，只列真实模型与供应商', () => {
    const html = renderMarkup(<ModelPicker initialProviders={PROVIDERS} initialOpen />)
    expect(html).toContain('data-testid="composer-model-popover"')
    expect(html).toContain('data-testid="composer-model-group-recommended"')
    expect(html).toContain('data-testid="composer-model-group-others"')
    expect(html).toContain('推荐')
    expect(html).toContain('其他模型')
    expect(html).toContain('data-testid="composer-model-option-p1-gpt-4"')
    expect(html).toContain('data-testid="composer-model-option-p1-gpt-4o"')
    expect(html).toContain('data-testid="composer-model-option-p2-claude-3"')
    expect(html).toContain('Alpha')
    expect(html).toContain('Beta')
    expect(html).not.toContain('Disabled Co')
  })

  it('数据里没有倍率 / 免费 / 档位时一个标签都不渲染（不编）', () => {
    const html = renderMarkup(<ModelPicker initialProviders={PROVIDERS} initialOpen />)
    expect(html).not.toContain('免费')
    expect(html).not.toContain('HIGH')
    expect(html).not.toContain('×')
  })

  it('小米 7 个模型全部出现在浮层里', () => {
    const html = renderMarkup(<ModelPicker initialProviders={[XIAOMI]} initialOpen />)
    for (const model of XIAOMI_MODELS) {
      expect(html).toContain(`composer-model-option-xiaomi-${model}`)
    }
  })

  it('底部三个动作：刷新模型 / 添加自定义模型 / 编辑模型', () => {
    const onManage = vi.fn()
    const html = renderMarkup(
      <ModelPicker initialProviders={PROVIDERS} initialOpen onManage={onManage} />
    )
    expect(html).toContain('data-testid="composer-model-refresh"')
    expect(html).toContain('data-testid="composer-model-add"')
    expect(html).toContain('data-testid="composer-model-edit"')
    expect(html).toContain('刷新模型')
    expect(html).toContain('添加自定义模型…')
    expect(html).toContain('编辑模型…')
    expect(onManage).not.toHaveBeenCalled()
  })

  it('没有 onManage 时两个管理动作禁用（不假装能编辑）', () => {
    const html = renderMarkup(<ModelPicker initialProviders={PROVIDERS} initialOpen />)
    expect(html).toMatch(/disabled=""[^>]*data-testid="composer-model-add"/)
    expect(html).toMatch(/disabled=""[^>]*data-testid="composer-model-edit"/)
  })

  it('footer 渲染在浮层内（思考档位不再占主界面）', () => {
    const html = renderMarkup(
      <ModelPicker
        initialProviders={PROVIDERS}
        initialOpen
        footer={<span data-testid="model-footer-slot">思考</span>}
      />
    )
    expect(html).toContain('data-testid="model-footer-slot"')
    expect(html).toContain('kv-model-extra')
  })

  it('错误态浮层展示真实原因', () => {
    const html = renderMarkup(<ModelPicker initialError="HTTP 500" initialOpen />)
    expect(html).toContain('data-testid="composer-model-empty"')
    expect(html).toContain('模型列表加载失败：HTTP 500')
  })
})
