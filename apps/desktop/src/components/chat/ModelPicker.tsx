/**
 * 输入区的模型选择器（批次 2 重设计）：
 *
 * - 收起态只有**一个按钮**，显示当前模型名（不再并排两个下拉）；
 * - 点开是一层浮层：分组「推荐 / 其他模型」，每行是真实模型名 + 供应商；
 *   **倍率 / 免费 / 档位标签需要数据里有才渲染**——`/providers` 不带这些字段，
 *   所以这里一个都不编；
 * - 底部三个动作都接真实能力：刷新采集（`POST /models/refresh` + 重读 `/providers`）、
 *   添加 / 编辑模型都在设置-模型页完成；
 * - 思考档位等次要控件由调用方以 `footer` 传入，收进同一层浮层，不占主界面。
 *
 * 规则沿用上一版：
 * - 只列启用且至少有一个模型的供应商；
 * - 第一家启用供应商的 `default_model` 是默认路由（配置顺序即默认顺序）；
 * - 加载失败 / 空列表只禁用选择器，绝不影响输入框。
 */

import { useEffect, useRef, useState } from 'react'
import type { JSX, ReactNode } from 'react'
import { useT } from '@/i18n'
import { fetchProviders, refreshModelCatalog } from './chatApi'
import type { ModelsRefreshResult, ProviderSummary } from './chatApi'
import { formatRefreshResult } from './slash'
import type { SlashModelOption } from './slash'
import type { ModelPickerValue } from '../settings/ModelPicker'

/** Result reported to the Composer; only display + routing fields. */
export interface ModelSelection {
  providerId: string
  providerName: string
  model: string
}

export interface ModelPickerProps {
  /** Fired after the user changes provider or model; not part of the send signature. */
  onChange?: (selection: ModelSelection) => void
  /**
   * Controlled selection from the Composer (`/model` writes here). `null`/undefined
   * keeps the picker's own state so the first enabled default model wins.
   */
  selection?: ModelPickerValue | null
  /** Reports every selectable model once providers are loaded (`/model` completion). */
  onModels?: (options: SlashModelOption[]) => void
  /**
   * Reports the **current** selection whenever it changes, including the initial
   * default. The composer uses it for the usage status line's model name, which
   * must not wait for the user to touch the picker.
   */
  onResolve?: (selection: ModelSelection) => void
  /** Extra controls rendered inside the popover (thinking level etc.). */
  footer?: ReactNode
  /** Open the settings model page: `add` = custom model, `edit` = existing ones. */
  onManage?: (mode: 'add' | 'edit') => void
  /** Test injection point: give providers directly and skip the request. */
  initialProviders?: readonly ProviderSummary[]
  /** Test injection point: start in the failed state (production sets it from a real error). */
  initialError?: string
  /** Test injection point: render the popover open without a click. */
  initialOpen?: boolean
  /** Test injection point: replace the real `GET /providers`. */
  load?: () => Promise<ProviderSummary[]>
  /** Test injection point: replace the real `POST /models/refresh`. */
  refresh?: () => Promise<ModelsRefreshResult>
}

type PickerState =
  | { status: 'loading' }
  | { status: 'ready'; providers: ProviderSummary[]; value: ModelPickerValue }
  | { status: 'empty' }
  | { status: 'error'; reason: string }

/** 浮层里的一行：推荐 = 供应商声明的默认模型。 */
export interface ModelChoice {
  providerId: string
  providerName: string
  model: string
  recommended: boolean
}

function describe(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
}

/** Enabled providers with at least one usable model, original order preserved. */
export function usableProviders(providers: readonly ProviderSummary[]): ProviderSummary[] {
  return providers.filter(
    (provider) =>
      provider.enabled &&
      (provider.default_model.trim().length > 0 ||
        provider.models.some((model) => model.trim().length > 0))
  )
}

function defaultModelOf(provider: ProviderSummary): string {
  const declared = provider.default_model.trim()
  return declared.length > 0
    ? declared
    : (provider.models.find((item) => item.trim().length > 0)?.trim() ?? '')
}

function initialValue(provider: ProviderSummary): ModelPickerValue {
  return { providerId: provider.id, model: defaultModelOf(provider) }
}

function readyState(providers: readonly ProviderSummary[]): PickerState {
  const usable = usableProviders(providers)
  const first = usable[0]
  return first === undefined
    ? { status: 'empty' }
    : { status: 'ready', providers: usable, value: initialValue(first) }
}

/**
 * Flatten usable providers into `/model` candidates（供应商内去重，保留声明顺序）。
 * 与浮层里能选到的模型一致，不多造一个不在列表里的名字。
 */
export function modelOptionsOf(providers: readonly ProviderSummary[]): SlashModelOption[] {
  const options: SlashModelOption[] = []
  for (const provider of providers) {
    const seen = new Set<string>()
    const providerName = provider.name.trim().length > 0 ? provider.name : provider.id
    for (const raw of [provider.default_model, ...provider.models]) {
      const model = raw.trim()
      if (model.length === 0 || seen.has(model)) {
        continue
      }
      seen.add(model)
      options.push({ providerId: provider.id, providerName, model })
    }
  }
  return options
}

/** 浮层的数据：每个供应商的默认模型进「推荐」，其余进「其他模型」。 */
export function modelChoices(providers: readonly ProviderSummary[]): ModelChoice[] {
  const choices: ModelChoice[] = []
  for (const provider of providers) {
    const providerName = provider.name.trim().length > 0 ? provider.name : provider.id
    const recommended = defaultModelOf(provider)
    const seen = new Set<string>()
    for (const raw of [recommended, ...provider.models]) {
      const model = raw.trim()
      if (model.length === 0 || seen.has(model)) {
        continue
      }
      seen.add(model)
      choices.push({
        providerId: provider.id,
        providerName,
        model,
        recommended: model === recommended,
      })
    }
  }
  return choices
}

export default function ModelPicker({
  onChange,
  selection = null,
  onModels,
  onResolve,
  footer,
  onManage,
  initialProviders,
  initialError,
  initialOpen = false,
  load = fetchProviders,
  refresh = refreshModelCatalog,
}: ModelPickerProps): JSX.Element {
  const t = useT()
  const [open, setOpen] = useState(initialOpen)
  const [refreshing, setRefreshing] = useState(false)
  const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null)
  const root = useRef<HTMLSpanElement | null>(null)
  const [state, setState] = useState<PickerState>(() => {
    if (initialError !== undefined) {
      return { status: 'error', reason: initialError }
    }
    if (initialProviders !== undefined) {
      return readyState(initialProviders)
    }
    return { status: 'loading' }
  })

  // Injection mode (tests/preview) never requests; production loads once.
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
        // Failure only affects the picker: keep the real reason in the title.
        if (alive) {
          setState({ status: 'error', reason: describe(error) })
        }
      }
    })()
    return () => {
      alive = false
    }
  }, [initialError, initialProviders, load])

  // Report the selectable models once providers are ready, so `/model <name>` can
  // resolve a name to a real (provider, model) pair.
  useEffect(() => {
    if (state.status !== 'ready' || onModels === undefined) {
      return
    }
    onModels(modelOptionsOf(state.providers))
  }, [state, onModels])

  const current: ModelPickerValue | null =
    selection ?? (state.status === 'ready' ? state.value : null)

  // 当前选择（含初始默认）要尽早告诉上层：状态行显示的是「正在用的模型」。
  const resolvedProviderId = current?.providerId ?? ''
  const resolvedModel = current?.model ?? ''
  useEffect(() => {
    if (onResolve === undefined || state.status !== 'ready' || current === null) {
      return
    }
    const provider = state.providers.find((item) => item.id === resolvedProviderId)
    onResolve({
      providerId: resolvedProviderId,
      providerName:
        provider !== undefined && provider.name.trim().length > 0
          ? provider.name
          : resolvedProviderId,
      model: resolvedModel,
    })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [resolvedProviderId, resolvedModel, state.status])

  // 点外部 / Esc 收起浮层。
  useEffect(() => {
    if (!open) {
      return
    }
    const onPointerDown = (event: globalThis.MouseEvent): void => {
      const element = root.current
      if (element !== null && event.target instanceof Node && element.contains(event.target)) {
        return
      }
      setOpen(false)
    }
    const onEscape = (event: globalThis.KeyboardEvent): void => {
      if (event.key === 'Escape') {
        setOpen(false)
      }
    }
    document.addEventListener('mousedown', onPointerDown)
    document.addEventListener('keydown', onEscape)
    return () => {
      document.removeEventListener('mousedown', onPointerDown)
      document.removeEventListener('keydown', onEscape)
    }
  }, [open])

  const handleChange = (next: ModelPickerValue): void => {
    if (state.status !== 'ready') {
      return
    }
    const provider = state.providers.find((item) => item.id === next.providerId)
    if (selection === null) {
      // Uncontrolled: the picker keeps its own value. A controlled selection is owned
      // by the parent, so writing local state too would create two sources of truth.
      setState({ ...state, value: next })
    }
    setOpen(false)
    onChange?.({
      providerId: next.providerId,
      providerName:
        provider !== undefined && provider.name.trim().length > 0 ? provider.name : next.providerId,
      model: next.model,
    })
  }

  const handleRefresh = (): void => {
    if (refreshing) {
      return
    }
    setRefreshing(true)
    setNotice(null)
    void (async () => {
      try {
        const result = await refresh()
        const providers = await load()
        setState(readyState(providers))
        const summary = formatRefreshResult(result, t)
        setNotice({ ok: summary.ok && result.errors.length === 0, text: summary.message })
      } catch (error) {
        setNotice({
          ok: false,
          text: t('composer.model.refreshFailed', { reason: describe(error) }),
        })
      } finally {
        setRefreshing(false)
      }
    })()
  }

  const ready = state.status === 'ready'
  const label = ready && current !== null
    ? current.model
    : state.status === 'loading'
      ? t('composer.model.loading')
      : state.status === 'error'
        ? t('composer.model.failedShort')
        : t('composer.model.empty')

  const title =
    state.status === 'error'
      ? t('composer.model.failed', { reason: state.reason })
      : state.status === 'empty'
        ? t('composer.model.emptyHint')
        : state.status === 'loading'
          ? t('composer.model.loadingHint')
          : t('composer.model.pickHint')

  const choices = ready ? modelChoices(state.providers) : []
  const recommended = choices.filter((choice) => choice.recommended)
  const others = choices.filter((choice) => !choice.recommended)
  const multiProvider = new Set(choices.map((choice) => choice.providerId)).size > 1
  const currentProviderName =
    ready && current !== null
      ? (state.providers.find((provider) => provider.id === current.providerId)?.name.trim() ??
        current.providerId)
      : ''
  const buttonTitle =
    ready && current !== null
      ? `${currentProviderName.length > 0 ? currentProviderName : current.providerId} · ${current.model}`
      : title

  return (
    <span className="ds-model" ref={root} data-testid="composer-model-picker" data-state={state.status}>
      <button
        type="button"
        className="ds-model-btn"
        onClick={() => {
          setOpen((value) => !value)
        }}
        disabled={!ready}
        title={buttonTitle}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-label={t('composer.model.label')}
        data-testid="composer-model-button"
      >
        <span className="ds-model-btn-name">{label}</span>
        <span className="ds-model-btn-caret" aria-hidden="true">
          ▾
        </span>
      </button>

      {open ? (
        <div
          className="ds-model-pop"
          role="dialog"
          aria-label={t('composer.model.popoverTitle')}
          data-testid="composer-model-popover"
        >
          {ready ? (
            <div className="ds-model-list" role="listbox" aria-label={t('composer.model.popoverTitle')}>
              {recommended.length > 0 ? (
                <div className="ds-model-group" data-testid="composer-model-group-recommended">
                  <span className="ds-model-group-title">{t('composer.model.recommended')}</span>
                  {recommended.map((choice) => (
                    <ModelRow
                      key={`rec:${choice.providerId}:${choice.model}`}
                      choice={choice}
                      showProvider={multiProvider}
                      selected={
                        current !== null &&
                        current.providerId === choice.providerId &&
                        current.model === choice.model
                      }
                      onPick={() => {
                        handleChange({ providerId: choice.providerId, model: choice.model })
                      }}
                    />
                  ))}
                </div>
              ) : null}
              {others.length > 0 ? (
                <div className="ds-model-group" data-testid="composer-model-group-others">
                  <span className="ds-model-group-title">{t('composer.model.others')}</span>
                  {others.map((choice) => (
                    <ModelRow
                      key={`all:${choice.providerId}:${choice.model}`}
                      choice={choice}
                      showProvider={multiProvider}
                      selected={
                        current !== null &&
                        current.providerId === choice.providerId &&
                        current.model === choice.model
                      }
                      onPick={() => {
                        handleChange({ providerId: choice.providerId, model: choice.model })
                      }}
                    />
                  ))}
                </div>
              ) : null}
            </div>
          ) : (
            <div className="ds-model-empty" data-testid="composer-model-empty">
              {title}
            </div>
          )}

          {footer !== undefined ? <div className="ds-model-extra">{footer}</div> : null}

          {notice !== null ? (
            <div
              className={`ds-model-notice${notice.ok ? '' : ' is-error'}`}
              role="status"
              data-testid="composer-model-notice"
            >
              {notice.text}
            </div>
          ) : null}

          <div className="ds-model-actions">
            <button
              type="button"
              className="ds-model-action"
              onClick={handleRefresh}
              disabled={refreshing}
              data-testid="composer-model-refresh"
            >
              {refreshing ? t('composer.model.refreshing') : t('composer.model.refresh')}
            </button>
            <button
              type="button"
              className="ds-model-action"
              onClick={() => {
                onManage?.('add')
              }}
              disabled={onManage === undefined}
              data-testid="composer-model-add"
            >
              {t('composer.model.addCustom')}
            </button>
            <button
              type="button"
              className="ds-model-action"
              onClick={() => {
                onManage?.('edit')
              }}
              disabled={onManage === undefined}
              data-testid="composer-model-edit"
            >
              {t('composer.model.edit')}
            </button>
          </div>
        </div>
      ) : null}
    </span>
  )
}

function ModelRow({
  choice,
  showProvider,
  selected,
  onPick,
}: {
  choice: ModelChoice
  showProvider: boolean
  selected: boolean
  onPick: () => void
}): JSX.Element {
  return (
    <button
      type="button"
      role="option"
      aria-selected={selected}
      className={`ds-model-row${selected ? ' is-active' : ''}`}
      data-testid={`composer-model-option-${choice.providerId}-${choice.model}`}
      onMouseDown={(event) => {
        // 别让浮层在点击时先失焦收起。
        event.preventDefault()
      }}
      onClick={onPick}
    >
      <span className="ds-model-row-name">{choice.model}</span>
      {showProvider ? <span className="ds-model-row-provider">{choice.providerName}</span> : null}
    </button>
  )
}
