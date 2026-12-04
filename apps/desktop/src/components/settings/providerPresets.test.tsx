/**
 * B-D1b 行为测试：模型页预设列表（搜索 / 分组 / 就地展开 / 自定义入口）。
 *
 * 与配置中心其它用例一致，用 SSR 渲染真实组件 + 纯逻辑断言，不依赖 jsdom；
 * 交互靠组件暴露的初始状态参数（initialQuery / initialGroup / initialExpandedId）
 * 走到同一段渲染分支，不断言 mock 出来的「成功态」。
 */

import { describe, expect, it, vi } from 'vitest'
import type { ComponentProps, ReactNode } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { I18nProvider } from '@/i18n'
import { zhCN } from '@/i18n/locales/zh-CN'
import {
  lastTestFromResult,
  PRESET_NOTICE_MS,
  PresetPanel,
  ProviderTable,
  relativeAgo,
  scheduleNoticeClear,
} from './ModelsTab'
import { ProviderLogo } from './ProviderLogo'
import type { ProviderPresetRecord, ProviderRecord } from './settingsApi'
import {
  applyPresetVariant,
  clearAddedPresetKeys,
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
    variants: [],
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
    for (const group of ['all', 'cn', 'global', 'local', 'custom']) {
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
        testingId={null}
        togglingId={null}
        onTest={() => undefined}
        onToggle={() => undefined}
      />
    )
    expect(html).toContain('data-provider-id="custom-my-gateway"')
    expect(html).toContain('My Gateway')
    expect(html).toContain('••••••••')
    expect(html).toContain('已加密')
    expect(html).toContain('Anthropic')
  })

  it('状态列落行内：未测试 / 成功 · 412ms · 3 分钟前 / 失败 · 错误码 · 2 小时前', () => {
    const now = Date.now()
    const providers: ProviderRecord[] = [
      PROVIDERS[0],
      {
        ...PROVIDERS[0],
        id: 'glm',
        name: 'GLM',
        last_test: {
          at: new Date(now - 3 * 60_000).toISOString(),
          latency_ms: 412,
          ok: true,
          code: '',
          model: 'glm-4.6',
        },
      },
      {
        ...PROVIDERS[0],
        id: 'broken',
        name: 'Broken',
        last_test: {
          at: new Date(now - 2 * 60 * 60_000).toISOString(),
          latency_ms: 0,
          ok: false,
          code: 'AUTH_FAILED',
          model: 'broken-model',
        },
      },
    ]
    const html = render(
      <ProviderTable
        providers={providers}
        testingId={null}
        togglingId={null}
        onTest={() => undefined}
        onToggle={() => undefined}
      />
    )
    expect(html).toContain('未测试')
    expect(html).toContain('成功 · 412ms · 3 分钟前')
    expect(html).toContain('失败 · AUTH_FAILED · 2 小时前')
    expect(html).toContain('data-provider-last-test="ok"')
    expect(html).toContain('data-provider-last-test="fail"')
    // 一次性占位按钮与底部重复诊断卡都已删除，状态只在行内。
    expect(html).not.toContain('设为默认')
    expect(html).not.toContain('ds-cfg-diag-card')
  })

  it('测试中：状态列显示「测试中」，按钮禁用', () => {
    const html = render(
      <ProviderTable
        providers={PROVIDERS}
        testingId="deepseek"
        togglingId={null}
        onTest={() => undefined}
        onToggle={() => undefined}
      />
    )
    expect(html).toContain('data-provider-last-test="testing"')
    expect(html).toContain('测试中…')
    expect(html).toMatch(/<button[^>]*disabled=""[^>]*>测试中…<\/button>/)
  })
})

describe('模型页 · 相对时间与测试结果落盘', () => {
  const NOW = Date.parse('2026-12-04T12:00:00.000Z')

  it('60 秒内「刚刚」，往上依次分钟 / 小时 / 天，非法时间返回 null', () => {
    expect(relativeAgo(new Date(NOW - 30_000).toISOString(), NOW)).toEqual({
      key: 'settings.provider.agoJustNow',
      count: 30,
    })
    expect(relativeAgo(new Date(NOW - 3 * 60_000).toISOString(), NOW)).toEqual({
      key: 'settings.provider.agoMinutes',
      count: 3,
    })
    expect(relativeAgo(new Date(NOW - 5 * 3_600_000).toISOString(), NOW)).toEqual({
      key: 'settings.provider.agoHours',
      count: 5,
    })
    expect(relativeAgo(new Date(NOW - 48 * 3_600_000).toISOString(), NOW)).toEqual({
      key: 'settings.provider.agoDays',
      count: 2,
    })
    expect(relativeAgo('not-a-date', NOW)).toBeNull()
  })

  it('测试响应落成行内记录：无 error_code 时失败码用 HTTP_401，成功时 code 为空', () => {
    const failed = lastTestFromResult(
      {
        ok: false,
        provider_id: 'deepseek',
        model: 'deepseek-chat',
        latency_ms: 0,
        status_code: 401,
        error_code: '',
        message: 'unauthorized',
      },
      '2026-12-04T12:00:00.000Z'
    )
    expect(failed).toEqual({
      at: '2026-12-04T12:00:00.000Z',
      latency_ms: 0,
      ok: false,
      code: 'HTTP_401',
      model: 'deepseek-chat',
    })

    const ok = lastTestFromResult({
      ok: true,
      provider_id: 'deepseek',
      model: 'deepseek-chat',
      latency_ms: 412,
      status_code: 200,
      error_code: '',
      message: 'ok',
    })
    expect(ok.ok).toBe(true)
    expect(ok.code).toBe('')
    expect(ok.latency_ms).toBe(412)
  })
})

describe('模型页 · 计费形态与品牌图标', () => {
  const XIAOMI = preset({
    id: 'xiaomi',
    name: '小米 MiMo',
    base_url: 'https://api.xiaomimimo.com/v1',
    models: ['mimo-v2.6-pro'],
    variants: [
      {
        id: 'payg',
        label: '按量付费',
        billing: 'payg',
        base_url: 'https://api.xiaomimimo.com/v1',
        models: ['mimo-v2.6-pro'],
        docs_url: '',
        requires_url: false,
      },
      {
        id: 'token-plan',
        label: '订阅 Token Plan',
        billing: 'plan',
        base_url: '',
        models: ['mimo-v2.6-pro'],
        docs_url: 'https://mimo.mi.com/docs',
        requires_url: true,
      },
    ],
  })

  const ZHIPU = preset({
    id: 'zhipu',
    name: '智谱 GLM',
    base_url: 'https://open.bigmodel.cn/api/paas/v4',
    models: ['glm-4.6'],
    variants: [
      {
        id: 'payg',
        label: '按量付费',
        billing: 'payg',
        base_url: 'https://open.bigmodel.cn/api/paas/v4',
        models: ['glm-4.6'],
        docs_url: '',
        requires_url: false,
      },
      {
        id: 'coding-plan',
        label: 'GLM Coding Plan',
        billing: 'plan',
        base_url: 'https://open.bigmodel.cn/api/coding/paas/v4',
        models: ['glm-4.6'],
        docs_url: 'https://docs.bigmodel.cn/cn/coding-plan/quick-start',
        requires_url: false,
      },
    ],
  })

  it('默认选第一个 variant；切到订阅端点留空并要求必填', () => {
    const first = initialPresetDraft(XIAOMI)
    expect(first.variant_id).toBe('payg')
    expect(first.base_url).toBe('https://api.xiaomimimo.com/v1')

    const plan = applyPresetVariant(XIAOMI, 'token-plan')
    expect(plan.variant_id).toBe('token-plan')
    expect(plan.base_url).toBe('')
    // 端点随账户而定：没填之前按钮必须是灰的，不能先发一次必然失败的请求。
    expect(presetBlockReason(XIAOMI, plan, 'tp-key')).toBe('BASE_URL_REQUIRED')
    expect(
      presetBlockReason(XIAOMI, { ...plan, base_url: 'https://plan.example.com/v1' }, 'tp-key')
    ).toBeNull()
  })

  it('两个 variant 都有端点时，选中不同 variant 保存的 base_url 不同', () => {
    const payg = applyPresetVariant(ZHIPU, 'payg')
    const plan = applyPresetVariant(ZHIPU, 'coding-plan')
    expect(payg.base_url).toBe('https://open.bigmodel.cn/api/paas/v4')
    expect(plan.base_url).toBe('https://open.bigmodel.cn/api/coding/paas/v4')
    expect(payg.base_url).not.toBe(plan.base_url)
    expect(payg.model).toBe('glm-4.6')
  })

  it('展开区渲染二选一 chip，第一个默认选中', () => {
    const html = panel({ presets: [ZHIPU], initialExpandedId: 'zhipu' })
    expect(html).toContain('data-preset-variant="zhipu:payg"')
    expect(html).toContain('data-preset-variant="zhipu:coding-plan"')
    expect(html).toContain('按量付费')
    expect(html).toContain('订阅套餐')
    expect(html).toContain('aria-pressed="true"')
  })

  it('没有 variants 的旧预设不出现切换器（向后兼容）', () => {
    const html = panel({ initialExpandedId: 'deepseek' })
    expect(html).not.toContain('data-preset-variant=')
    expect(html).toContain('data-preset-base-url="deepseek"')
  })

  it('ProviderLogo 优先用离线真图，兜底缩写同样 aria-hidden', () => {
    const real = render(<ProviderLogo id="deepseek" size={22} />)
    expect(real).toContain('<img')
    expect(real).toContain('aria-hidden="true"')
    expect(real).toContain('width="22"')

    const mono = render(<ProviderLogo id="custom" size={22} />)
    expect(mono).toContain('ds-cfg-logo--mono')
    expect(mono).toContain('aria-hidden="true"')
    expect(mono).not.toContain('<img')
  })

  it('预设行与供应商表格行都带品牌图标', () => {
    expect(panel()).toContain('ds-cfg-logo')
    const table = render(
      <ProviderTable
        providers={PROVIDERS}
        testingId={null}
        togglingId={null}
        onTest={() => undefined}
        onToggle={() => undefined}
      />
    )
    expect(table).toContain('ds-cfg-logo')
  })
})

describe('模型页 · 保存结果收敛（UX-01）', () => {
  it('已添加的预设主动作是「更新并测试」，未添加仍是「测试并保存」', () => {
    const added = panel({ initialExpandedId: 'deepseek' })
    expect(added).toContain('更新并测试')
    expect(added).not.toContain('测试并保存')

    const missing = panel({ initialExpandedId: 'xiaomi-plan' })
    expect(missing).toContain('测试并保存')
    expect(missing).not.toContain('更新并测试')
  })

  it('保存成功横幅只说结论，不再向用户解释测试结果归属', () => {
    const notice = zhCN['settings.preset.addedNotice'].replace('{name}', '小米 MiMo')
    const html = panel({ notice })
    expect(html).toContain('小米 MiMo 已添加')
    expect(html).not.toContain('测试结果')
  })

  it('已添加后清掉该预设残留的密钥点，其他行不动', () => {
    const keys = { deepseek: 'sk-old', 'xiaomi-plan': 'sk-new' }
    expect(clearAddedPresetKeys(keys, ['deepseek'])).toEqual({ 'xiaomi-plan': 'sk-new' })
    // 没有命中时返回同一个对象，避免无意义的重渲染。
    expect(clearAddedPresetKeys(keys, ['ollama'])).toBe(keys)
  })

  it('横幅 6 秒后自动收起，提前清理则不会再触发', () => {
    vi.useFakeTimers()
    try {
      const dismiss = vi.fn()
      scheduleNoticeClear(dismiss)
      vi.advanceTimersByTime(PRESET_NOTICE_MS - 1)
      expect(dismiss).not.toHaveBeenCalled()
      vi.advanceTimersByTime(1)
      expect(dismiss).toHaveBeenCalledTimes(1)

      const cancelled = vi.fn()
      const stop = scheduleNoticeClear(cancelled)
      stop()
      vi.advanceTimersByTime(PRESET_NOTICE_MS)
      expect(cancelled).not.toHaveBeenCalled()
    } finally {
      vi.useRealTimers()
    }
  })
})
