/**
 * B-D1b 行为测试：模型页预设列表（搜索 / 分组 / 就地展开 / 自定义入口）。
 *
 * 与配置中心其它用例一致，用 SSR 渲染真实组件 + 纯逻辑断言，不依赖 jsdom；
 * 交互靠组件暴露的初始状态参数（initialQuery / initialGroup / initialExpandedId）
 * 走到同一段渲染分支，不断言 mock 出来的「成功态」。
 */

import { describe, expect, it } from 'vitest'
import type { ComponentProps, ReactNode } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { I18nProvider } from '@/i18n'
import { ConnectionTestPanel, PresetPanel, ProviderTable } from './ModelsTab'
import type { ProviderPresetRecord, ProviderRecord } from './settingsApi'
import {
  filterPresets,
  initialPresetDraft,
  mergeProvider,
  presetAlreadyAdded,
  presetBlockReason,
  sortPresetsForUi,
} from './settingsModel'

function preset(overrides: Partial<ProviderPresetRecord> & { id: string }): ProviderPresetRecord {
  return {
    name: overrides.id,
    group: 'cn',
    protocol: 'openai_compatible',
    base_url: `https://api.${overrides.id}.com/v1`,
    models: ['model-a'],
    api_key_prefix: 'sk-',
    docs_url: `https://platform.${overrides.id}.com/api_keys`,
    key_label: `粘贴 ${overrides.id} 密钥`,
    local: false,
    notes: '',
    requires_url: false,
    key_header: '',
    ...overrides,
  }
}

const PRESETS: ProviderPresetRecord[] = [
  preset({ id: 'deepseek', name: 'DeepSeek', models: ['deepseek-chat'] }),
  preset({
    id: 'xiaomi-plan',
    name: '小米 MiMo 套餐',
    requires_url: true,
    base_url: '',
    models: ['mimo-v2.6-pro'],
  }),
  preset({
    id: 'ollama',
    name: 'Ollama',
    group: 'local',
    local: true,
    base_url: 'http://127.0.0.1:11434/v1',
    models: ['llama3.2'],
    key_label: '',
    docs_url: '',
  }),
  preset({
    id: 'custom',
    name: '自定义提供方',
    group: 'custom',
    requires_url: true,
    base_url: '',
    models: [],
    docs_url: '',
    key_label: '粘贴自定义提供方密钥',
  }),
]

const PROVIDERS: ProviderRecord[] = [
  {
    id: 'deepseek',
    name: 'DeepSeek',
    type: 'openai_compatible',
    base_url: 'https://api.deepseek.com/v1',
    default_model: 'deepseek-chat',
    models: ['deepseek-chat'],
    enabled: true,
    has_key: true,
    timeout_s: 120,
  },
]

function render(node: ReactNode): string {
  return renderToStaticMarkup(<I18nProvider initialLocale="zh-CN">{node}</I18nProvider>)
}

function panel(props: Partial<ComponentProps<typeof PresetPanel>> = {}): string {
  return render(
    <PresetPanel
      presets={PRESETS}
      providers={PROVIDERS}
      busyId={null}
      error={null}
      notice={null}
      onSave={() => undefined}
      {...props}
    />
  )
}

describe('模型页 · 预设列表', () => {
  it('渲染分组 chips、状态点与每行的 Key 输入', () => {
    const html = panel()
    for (const group of ['all', 'cn', 'global', 'gateway', 'local', 'custom']) {
      expect(html).toContain(`data-preset-group="${group}"`)
    }
    expect(html).toContain('全部')
    expect(html).toContain('国内')
    expect(html).toContain('自定义')
    expect(html).toContain('已添加')
    expect(html).toContain('未添加')
    expect(html).toContain('placeholder="粘贴 deepseek 密钥"')
    expect(html).toContain('OpenAI 兼容')
  })

  it('custom 入口置顶并高亮边框，其余保持后端顺序', () => {
    const ordered = sortPresetsForUi(PRESETS).map((item) => item.id)
    expect(ordered).toEqual(['custom', 'deepseek', 'xiaomi-plan', 'ollama'])
    const html = panel()
    expect(html.indexOf('data-preset-id="custom"')).toBeLessThan(
      html.indexOf('data-preset-id="deepseek"')
    )
    expect(html).toContain('ds-cfg-preset-item is-custom')
  })

  it('搜索过滤名称与模型，空结果显示提示', () => {
    expect(filterPresets(sortPresetsForUi(PRESETS), 'mimo', 'all').map((item) => item.id)).toEqual([
      'xiaomi-plan',
    ])
    const html = panel({ initialQuery: 'mimo' })
    expect(html).toContain('data-preset-id="xiaomi-plan"')
    expect(html).not.toContain('data-preset-id="deepseek"')
    expect(panel({ initialQuery: 'no-such-thing' })).toContain('没有匹配的提供方')
  })

  it('分组切换只保留该组（本地组不再出现云厂商）', () => {
    expect(filterPresets(sortPresetsForUi(PRESETS), '', 'local').map((item) => item.id)).toEqual([
      'ollama',
    ])
    const html = panel({ initialGroup: 'local' })
    expect(html).toContain('data-preset-id="ollama"')
    expect(html).not.toContain('data-preset-id="deepseek"')
  })

  it('本地预设显示「无需密钥」且没有 Key 输入，也不要求 Key', () => {
    const html = panel()
    expect(html).toContain('无需密钥')
    expect(html).not.toContain('data-preset-key="ollama"')
    const ollama = PRESETS[2]
    expect(presetBlockReason(ollama, initialPresetDraft(ollama), '')).toBeNull()
  })

  it('requires_url 预设端点留空且必填，未填时保存按钮禁用', () => {
    const plan = PRESETS[1]
    expect(initialPresetDraft(plan).base_url).toBe('')
    const html = panel({ initialExpandedId: 'xiaomi-plan' })
    expect(html).toContain('data-preset-base-url="xiaomi-plan"')
    expect(html).toContain('aria-required="true"')
    expect(html).toMatch(/<button[^>]*disabled=""[^>]*data-preset-save="xiaomi-plan"/)
    expect(presetBlockReason(plan, initialPresetDraft(plan), 'sk-test')).toBe(
      'BASE_URL_REQUIRED'
    )
  })

  it('保存失败原样展示后端 code / message / HTTP 状态', () => {
    const html = panel({
      initialExpandedId: 'deepseek',
      error: {
        code: 'PRESET_NOT_FOUND',
        message: '未知提供方预设：deepseek-old',
        status: 404,
        hint: '',
      },
    })
    expect(html).toContain('PRESET_NOT_FOUND')
    expect(html).toContain('未知提供方预设：deepseek-old')
    expect(html).toContain('HTTP 404')
  })

  it('custom 展开区提供名称与协议选择', () => {
    const html = panel({ initialExpandedId: 'custom' })
    expect(html).toContain('data-preset-name="custom"')
    expect(html).toContain('data-preset-protocol="custom"')
    expect(html).toContain('value="openai_compatible"')
    expect(html).toContain('Anthropic')
    expect(html).toContain('Gemini')
    const custom = PRESETS[3]
    expect(presetBlockReason(custom, { ...initialPresetDraft(custom), base_url: 'http://x', }, 'k')).toBe(
      'MODEL_REQUIRED'
    )
  })
})

describe('模型页 · 保存后列表 / 连接测试', () => {
  it('保存成功后 mergeProvider 追加新行，表格渲染掩码与加密徽章', () => {
    const created: ProviderRecord = {
      id: 'custom-my-gateway',
      name: 'My Gateway',
      type: 'anthropic',
      base_url: 'http://127.0.0.1:8080/v1',
      default_model: 'my-model',
      models: ['my-model'],
      enabled: true,
      has_key: true,
      timeout_s: 120,
    }
    const merged = mergeProvider(PROVIDERS, created)
    expect(merged.map((item) => item.id)).toEqual(['deepseek', 'custom-my-gateway'])
    // 同 id 再保存不会长出重复行。
    expect(mergeProvider(merged, created)).toHaveLength(2)
    expect(presetAlreadyAdded(PRESETS[3], merged)).toBe(false)

    const html = render(
      <ProviderTable
        providers={merged}
        tests={{}}
        testingId={null}
        togglingId={null}
        onTest={() => undefined}
        onToggle={() => undefined}
      />
    )
    expect(html).toContain('data-provider-id="custom-my-gateway"')
    expect(html).toContain('My Gateway')
    expect(html).toContain('••••••••')
    expect(html).toContain('encrypted')
    expect(html).toContain('Anthropic')
  })

  it('连接测试卡：未测试不点亮，真实失败显示 status_code 与 error_code', () => {
    const idle = render(
      <ConnectionTestPanel
        providers={PROVIDERS}
        tests={{}}
        testingId={null}
        onTest={() => undefined}
      />
    )
    expect(idle).toContain('ds-cfg-diag-card is-idle')
    expect(idle).toContain('未测试')
    expect(idle).not.toContain('HTTP ')

    const failed = render(
      <ConnectionTestPanel
        providers={PROVIDERS}
        tests={{
          deepseek: {
            ok: false,
            provider_id: 'deepseek',
            model: 'deepseek-chat',
            latency_ms: 88,
            status_code: 401,
            error_code: 'AUTH_FAILED',
            message: 'invalid api key',
          },
        }}
        testingId={null}
        onTest={() => undefined}
      />
    )
    expect(failed).toContain('ds-cfg-diag-card is-fail')
    expect(failed).toContain('HTTP 401 · AUTH_FAILED')
    expect(failed).toContain('invalid api key')

    const ok = render(
      <ConnectionTestPanel
        providers={PROVIDERS}
        tests={{
          deepseek: {
            ok: true,
            provider_id: 'deepseek',
            model: 'deepseek-chat',
            latency_ms: 342,
            status_code: 200,
            error_code: '',
            message: 'ok',
          },
        }}
        testingId={null}
        onTest={() => undefined}
      />
    )
    expect(ok).toContain('ds-cfg-diag-card is-ok')
    expect(ok).toContain('342ms')
  })
})
