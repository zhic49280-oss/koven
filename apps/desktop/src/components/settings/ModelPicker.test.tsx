/** Shared two-level model picker: data helpers + SSR rendering. */

import { describe, expect, it } from 'vitest'
import { renderMarkup } from '@/test/render'
import ModelPicker, {
  listModelChoices,
  listProviderChoices,
  valueForProvider,
} from './ModelPicker'
import type { ModelPickerProvider } from './ModelPicker'

const XIAOMI_MODELS = [
  'mimo-v2-flash',
  'mimo-v2-pro',
  'mimo-v2-max',
  'mimo-v2.5',
  'mimo-v2.5-pro',
  'mi-lm-7b',
  'mi-lm-13b',
]

const XIAOMI: ModelPickerProvider = {
  id: 'xiaomi',
  name: '小米',
  default_model: 'mimo-v2-flash',
  models: XIAOMI_MODELS,
  enabled: true,
}

const DISABLED: ModelPickerProvider = {
  id: 'off',
  name: 'Disabled Co',
  default_model: 'off-model',
  models: ['off-model'],
  enabled: false,
}

describe('共用模型选择 · 数据', () => {
  it('小米 7 个模型全部进入模型下拉', () => {
    expect(listModelChoices(XIAOMI, '').models).toEqual(XIAOMI_MODELS)
  })

  it('只列启用提供方；当前提供方不在启用列表时追加保留', () => {
    expect(listProviderChoices([XIAOMI, DISABLED], '').map((choice) => choice.id)).toEqual([
      'xiaomi',
    ])
    expect(listProviderChoices([XIAOMI, DISABLED], 'off').map((choice) => choice.id)).toEqual([
      'xiaomi',
      'off',
    ])
  })

  it('切换提供方取 default_model，没有默认值取第一个模型', () => {
    expect(valueForProvider([XIAOMI], 'xiaomi')).toEqual({
      providerId: 'xiaomi',
      model: 'mimo-v2-flash',
    })
    expect(
      valueForProvider([{ ...XIAOMI, default_model: '', models: ['first', 'second'] }], 'xiaomi')
    ).toEqual({ providerId: 'xiaomi', model: 'first' })
    expect(valueForProvider([XIAOMI], '')).toEqual({ providerId: '', model: '' })
  })

  it('当前值不在 models 里时作为自定义项追加', () => {
    expect(listModelChoices(XIAOMI, 'private-model')).toEqual({
      models: XIAOMI_MODELS,
      custom: 'private-model',
    })
    expect(listModelChoices(XIAOMI, 'mimo-v2-pro').custom).toBeNull()
  })
})

describe('共用模型选择 · 渲染', () => {
  it('两个原生 select 分别渲染提供方与全部模型', () => {
    const html = renderMarkup(
      <ModelPicker
        providers={[XIAOMI, DISABLED]}
        value={{ providerId: 'xiaomi', model: 'mimo-v2-flash' }}
        onChange={() => undefined}
        providerTestId="provider-select"
        modelTestId="model-select"
      />
    )
    expect(html).toContain('data-testid="provider-select"')
    expect(html).toContain('data-testid="model-select"')
    expect(html).toContain('小米')
    expect(html).not.toContain('Disabled Co')
    for (const model of XIAOMI_MODELS) {
      expect(html).toContain(`<option value="${model}"`)
    }
    expect(html).not.toContain('datalist')
  })

  it('当前值不在列表时显示「自定义：xxx」且保留值', () => {
    const html = renderMarkup(
      <ModelPicker
        providers={[XIAOMI]}
        value={{ providerId: 'xiaomi', model: 'private-model' }}
        onChange={() => undefined}
      />
    )
    expect(html).toContain('自定义：private-model')
    expect(html).toContain('<option value="private-model"')
  })

  it('followMain 时模型下拉第一项是「跟随主模型」', () => {
    const html = renderMarkup(
      <ModelPicker
        providers={[XIAOMI]}
        value={{ providerId: '', model: '' }}
        followMain
        onChange={() => undefined}
      />
    )
    expect(html).toContain('跟随主模型')
    expect(html).toMatch(/<option value=""[^>]*>跟随主模型<\/option>/)
  })
})
