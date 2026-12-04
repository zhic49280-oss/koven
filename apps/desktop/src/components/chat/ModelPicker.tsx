/**
 * Composer model picker: loads `GET /providers` once, then delegates the
 * actual UI to the shared two-level picker (`settings/ModelPicker.tsx`).
 *
 * Rules kept from the previous version:
 * - only enabled providers that actually expose a model are offered;
 * - the first enabled provider's `default_model` is the default route
 *   (the config order is the default order; there is no global provider key);
 * - load failure / empty list only disables the selects, never the input box.
 */

import { useEffect, useState } from 'react'
import type { JSX } from 'react'
import { useT } from '@/i18n'
import { fetchProviders } from './chatApi'
import type { ProviderSummary } from './chatApi'
import type { SlashModelOption } from './slash'
import SharedModelPicker from '../settings/ModelPicker'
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
  /** Test injection point: give providers directly and skip the request. */
  initialProviders?: readonly ProviderSummary[]
  /** Test injection point: start in the failed state (production sets it from a real error). */
  initialError?: string
  /** Test injection point: replace the real `GET /providers`. */
  load?: () => Promise<ProviderSummary[]>
}

type PickerState =
  | { status: 'loading' }
  | { status: 'ready'; providers: ProviderSummary[]; value: ModelPickerValue }
  | { status: 'empty' }
  | { status: 'error'; reason: string }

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

function initialValue(provider: ProviderSummary): ModelPickerValue {
  const model =
    provider.default_model.trim().length > 0
      ? provider.default_model.trim()
      : (provider.models.find((item) => item.trim().length > 0)?.trim() ?? '')
  return { providerId: provider.id, model }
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
 * 与下拉里能选到的模型一致，不多造一个不在列表里的名字。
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

export default function ModelPicker({
  onChange,
  selection = null,
  onModels,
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
        // Failure only affects the selects: keep the real reason in the title.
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
    onChange?.({
      providerId: next.providerId,
      providerName:
        provider !== undefined && provider.name.trim().length > 0 ? provider.name : next.providerId,
      model: next.model,
    })
  }

  const current: ModelPickerValue | null =
    selection ?? (state.status === 'ready' ? state.value : null)

  const title =
    state.status === 'error'
      ? t('composer.model.failed', { reason: state.reason })
      : state.status === 'empty'
        ? t('composer.model.emptyHint')
        : state.status === 'loading'
          ? t('composer.model.loadingHint')
          : t('composer.model.pickHint')

  const disabledLabel =
    state.status === 'loading'
      ? t('composer.model.loading')
      : state.status === 'error'
        ? t('composer.model.failedShort')
        : t('composer.model.empty')

  return (
    <span data-testid="composer-model-picker" data-state={state.status}>
      <span className="ds-composer-label">{t('composer.model.label')}</span>
      {state.status === 'ready' && current !== null ? (
        <SharedModelPicker
          providers={state.providers}
          value={current}
          onChange={handleChange}
          providerClassName="ds-mode-pill"
          modelClassName="ds-mode-pill"
          providerTestId="composer-model-provider"
          modelTestId="composer-model-model"
          providerStyle={{ maxWidth: '150px' }}
          modelStyle={{ maxWidth: '200px' }}
        />
      ) : (
        <select
          className="ds-mode-pill"
          value=""
          disabled
          title={title}
          aria-label={t('composer.model.label')}
          style={{ maxWidth: '260px' }}
          onChange={() => undefined}
        >
          <option value="">{disabledLabel}</option>
        </select>
      )}
    </span>
  )
}
