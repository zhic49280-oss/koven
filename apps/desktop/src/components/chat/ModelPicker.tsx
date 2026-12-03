/**
 * 输入区模型选择（Koven）：
 * - 拉 `GET /providers`，只列「启用且至少有一个模型」的供应商；
 * - 默认选中第一条启用供应商的 `default_model`：后端没有单独暴露「全局默认供应商」，
 *   配置顺序即默认顺序，因此第一条启用的供应商就是实际默认路由；
 * - 拉取失败 / 没有可用模型时下拉置灰，用 title 说明真实原因，绝不阻断输入与发送；
 * - 不新增依赖，样式复用输入区现有的 `ds-composer-label` / `ds-mode-pill`。
 */

import { useEffect, useState } from 'react'
import type { ChangeEvent, JSX } from 'react'
import { useT } from '@/i18n'
import { fetchProviders } from './chatApi'
import type { ProviderSummary } from './chatApi'

/** 上报给 Composer 的选中结果；只带展示与路由需要的字段。 */
export interface ModelSelection {
  providerId: string
  providerName: string
  model: string
}

/** 下拉里的一个「供应商 + 模型」组合。 */
export interface ProviderModelOption extends ModelSelection {
  /** `<option value>` 用；provider/model 都做 URI 编码，避免分隔符冲突。 */
  key: string
}

export interface ModelPickerProps {
  /** 用户切换模型后回调；不参与发送签名。 */
  onChange?: (selection: ModelSelection) => void
  /** 单测注入点：直接给定供应商列表，跳过请求。 */
  initialProviders?: readonly ProviderSummary[]
  /** 单测注入点：预先置为加载失败（生产由真实请求异常触发）。 */
  initialError?: string
  /** 单测注入点：替换真实 `GET /providers`。 */
  load?: () => Promise<ProviderSummary[]>
}

type PickerState =
  | { status: 'loading' }
  | { status: 'ready'; options: ProviderModelOption[]; selectedKey: string }
  | { status: 'empty' }
  | { status: 'error'; reason: string }

function optionKey(providerId: string, model: string): string {
  return `${encodeURIComponent(providerId)}::${encodeURIComponent(model)}`
}

function describe(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
}

/**
 * 纯函数：把供应商列表摊平成「供应商 + 模型」选项。
 * 默认模型始终排在所属供应商的第一位 —— 即使它不在 `models` 里，
 * 也要保证默认值存在，否则 `<select>` 会偷偷回落到第一个模型。
 */
export function buildModelOptions(
  providers: readonly ProviderSummary[]
): ProviderModelOption[] {
  const options: ProviderModelOption[] = []
  for (const provider of providers) {
    if (!provider.enabled) {
      continue
    }
    const providerName = provider.name.trim().length > 0 ? provider.name : provider.id
    const seen = new Set<string>()
    const models: string[] = []
    const push = (model: string): void => {
      const trimmed = model.trim()
      if (trimmed.length === 0 || seen.has(trimmed)) {
        return
      }
      seen.add(trimmed)
      models.push(trimmed)
    }
    push(provider.default_model)
    for (const model of provider.models) {
      push(model)
    }
    for (const model of models) {
      options.push({
        key: optionKey(provider.id, model),
        providerId: provider.id,
        providerName,
        model,
      })
    }
  }
  return options
}

/** 默认选中项：第一条启用供应商的默认模型（构建时已保证排在最前）。 */
export function defaultModelOption(options: readonly ProviderModelOption[]): ProviderModelOption | null {
  return options[0] ?? null
}

function readyState(providers: readonly ProviderSummary[]): PickerState {
  const options = buildModelOptions(providers)
  const selected = defaultModelOption(options)
  return selected === null
    ? { status: 'empty' }
    : { status: 'ready', options, selectedKey: selected.key }
}

export default function ModelPicker({
  onChange,
  initialProviders,
  initialError,
  load = fetchProviders,
}: ModelPickerProps): JSX.Element {
  const t = useT()
  const [state, setState] = useState<PickerState>(() => {
    if (initialError !== undefined) {
      return { status: 'error', reason: initialError }
    }
    if (initialProviders !== undefined) {
      return readyState(initialProviders)
    }
    return { status: 'loading' }
  })

  // 注入模式（测试/预览）不发请求；生产模式只拉一次。
  useEffect(() => {
    if (initialProviders !== undefined || initialError !== undefined) {
      return
    }
    let alive = true
    void (async () => {
      try {
        const providers = await load()
        if (alive) {
          setState(readyState(providers))
        }
      } catch (error) {
        // 失败只影响下拉，不影响输入框：title 里保留真实原因便于排查。
        if (alive) {
          setState({ status: 'error', reason: describe(error) })
        }
      }
    })()
    return () => {
      alive = false
    }
  }, [initialError, initialProviders, load])

  const handleChange = (event: ChangeEvent<HTMLSelectElement>): void => {
    if (state.status !== 'ready') {
      return
    }
    const picked = state.options.find((option) => option.key === event.target.value)
    if (picked === undefined) {
      return
    }
    setState({ ...state, selectedKey: picked.key })
    onChange?.({
      providerId: picked.providerId,
      providerName: picked.providerName,
      model: picked.model,
    })
  }

  const title =
    state.status === 'error'
      ? t('composer.model.failed', { reason: state.reason })
      : state.status === 'empty'
        ? t('composer.model.emptyHint')
        : state.status === 'loading'
          ? t('composer.model.loadingHint')
          : t('composer.model.pickHint')

  return (
    <>
      <span className="ds-composer-label">{t('composer.model.label')}</span>
      <select
        className="ds-mode-pill"
        value={state.status === 'ready' ? state.selectedKey : ''}
        disabled={state.status !== 'ready'}
        title={title}
        aria-label={t('composer.model.label')}
        data-testid="composer-model-picker"
        data-state={state.status}
        style={{ maxWidth: '260px' }}
        onChange={handleChange}
      >
        {state.status === 'ready' ? (
          state.options.map((option) => (
            <option key={option.key} value={option.key}>
              {t('composer.model.option', {
                provider: option.providerName,
                model: option.model,
              })}
            </option>
          ))
        ) : (
          <option value="">
            {state.status === 'loading'
              ? t('composer.model.loading')
              : state.status === 'error'
                ? t('composer.model.failedShort')
                : t('composer.model.empty')}
          </option>
        )}
      </select>
    </>
  )
}
