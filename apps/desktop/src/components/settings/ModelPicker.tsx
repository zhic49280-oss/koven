/**
 * Shared two-level model picker (provider + model), used by:
 * - chat composer (`chat/ModelPicker.tsx` wraps it with `GET /providers`);
 * - settings → model (`ModelTab.tsx`, team default model);
 * - role cards (`RolesTab.tsx`, `followMain` mode).
 *
 * Native selects only: no UI dependency, no datalist (browsers filter a
 * datalist by the current value and hide the rest of the models).
 */

import type { ChangeEvent, CSSProperties, JSX, SelectHTMLAttributes } from 'react'
import { useT } from '@/i18n'

/** Minimal provider shape; both API records and test fixtures satisfy it. */
export interface ModelPickerProvider {
  id: string
  name: string
  default_model: string
  models: readonly string[]
  enabled: boolean
}

export interface ModelPickerValue {
  providerId: string
  model: string
}

export interface ModelPickerProps {
  providers: readonly ModelPickerProvider[]
  value: ModelPickerValue
  onChange: (value: ModelPickerValue) => void
  /** When true the model (and provider) select starts with a "follow main" option (value ''). */
  followMain?: boolean
  disabled?: boolean
  providerClassName?: string
  modelClassName?: string
  providerTestId?: string
  modelTestId?: string
  providerStyle?: CSSProperties
  modelStyle?: CSSProperties
  /** Extra attributes (e.g. `data-model-input`) spread onto the native selects. */
  providerAttrs?: Record<string, string>
  modelAttrs?: Record<string, string>
}

export interface ProviderChoice {
  id: string
  name: string
}

/**
 * Enabled providers only. A non-empty `currentId` that is not in the enabled
 * list is appended as a synthetic option, otherwise the native select would
 * silently display the first provider and misrepresent the saved value.
 */
export function listProviderChoices(
  providers: readonly ModelPickerProvider[],
  currentId: string
): ProviderChoice[] {
  const choices: ProviderChoice[] = providers
    .filter((provider) => provider.enabled)
    .map((provider) => ({
      id: provider.id,
      name: provider.name.trim().length > 0 ? provider.name : provider.id,
    }))
  const current = currentId.trim()
  if (current.length > 0 && !choices.some((choice) => choice.id === current)) {
    const known = providers.find((provider) => provider.id === current)
    choices.push({
      id: current,
      name: known !== undefined && known.name.trim().length > 0 ? known.name : current,
    })
  }
  return choices
}

function providerModels(provider: ModelPickerProvider | undefined): string[] {
  if (provider === undefined) {
    return []
  }
  const models: string[] = []
  const seen = new Set<string>()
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
  return models
}

/** All models of the provider; the current value is appended when not listed. */
export function listModelChoices(
  provider: ModelPickerProvider | undefined,
  current: string
): { models: string[]; custom: string | null } {
  const models = providerModels(provider)
  const trimmed = current.trim()
  if (trimmed.length === 0) {
    return { models, custom: null }
  }
  if (models.includes(trimmed)) {
    return { models, custom: null }
  }
  return { models, custom: trimmed }
}

/** Next selection after a provider switch: default_model, else first model, else ''. */
export function valueForProvider(
  providers: readonly ModelPickerProvider[],
  providerId: string
): ModelPickerValue {
  if (providerId === '') {
    return { providerId: '', model: '' }
  }
  const picked = providers.find((item) => item.id === providerId && item.enabled)
  const model =
    picked === undefined
      ? ''
      : picked.default_model.trim().length > 0
        ? picked.default_model.trim()
        : (picked.models.find((entry) => entry.trim().length > 0)?.trim() ?? '')
  return { providerId, model }
}

export default function ModelPicker({
  providers,
  value,
  onChange,
  followMain = false,
  disabled = false,
  providerClassName = 'ds-cfg-select',
  modelClassName = 'ds-cfg-select',
  providerTestId,
  modelTestId,
  providerStyle,
  modelStyle,
  providerAttrs,
  modelAttrs,
}: ModelPickerProps): JSX.Element {
  const t = useT()
  const currentProviderId = value.providerId.trim()
  const currentModel = value.model.trim()
  const choices = listProviderChoices(providers, currentProviderId)
  const provider = providers.find((item) => item.id === currentProviderId)
  const { models, custom } = listModelChoices(provider, currentModel)

  const handleProvider = (event: ChangeEvent<HTMLSelectElement>): void => {
    onChange(valueForProvider(providers, event.target.value))
  }

  const handleModel = (event: ChangeEvent<HTMLSelectElement>): void => {
    const model = event.target.value
    if (model === '') {
      // Empty means "follow main"; clear the provider too so the role profile
      // keeps a single source of truth (provider '' + model '').
      onChange({ providerId: followMain ? '' : currentProviderId, model: '' })
      return
    }
    onChange({ providerId: currentProviderId, model })
  }

  const providerAriaLabel = t('settings.model.provider')
  const modelAriaLabel = t('settings.model.model')

  return (
    <span className="model-picker" style={{ display: 'inline-flex', gap: '6px', alignItems: 'center' }}>
      <select
        {...(providerAttrs as SelectHTMLAttributes<HTMLSelectElement> | undefined)}
        className={providerClassName}
        aria-label={providerAriaLabel}
        title={providerAriaLabel}
        value={currentProviderId}
        disabled={disabled}
        style={providerStyle}
        data-testid={providerTestId}
        onChange={handleProvider}
      >
        {followMain ? <option value="">{t('modelPicker.followMain')}</option> : null}
        {!followMain && currentProviderId === '' ? (
          <option value="">{t('settings.model.unset')}</option>
        ) : null}
        {choices.map((choice) => (
          <option key={choice.id} value={choice.id}>
            {choice.name}
          </option>
        ))}
      </select>

      <select
        {...(modelAttrs as SelectHTMLAttributes<HTMLSelectElement> | undefined)}
        className={modelClassName}
        aria-label={modelAriaLabel}
        title={modelAriaLabel}
        value={currentModel}
        disabled={disabled}
        style={modelStyle}
        data-testid={modelTestId}
        onChange={handleModel}
      >
        {followMain ? <option value="">{t('modelPicker.followMain')}</option> : null}
        {!followMain && currentModel === '' ? (
          <option value="">{t('settings.model.unset')}</option>
        ) : null}
        {models.map((model) => (
          <option key={model} value={model}>
            {model}
          </option>
        ))}
        {custom !== null ? (
          <option key={`custom:${custom}`} value={custom}>
            {t('modelPicker.custom', { value: custom })}
          </option>
        ) : null}
      </select>
    </span>
  )
}
