/**
 * 配置中心 · 模型（B-D5）。
 *
 * 这里只选「团队默认用什么模型」：provider / model / reasoning 三个键读写
 * `GET/PUT /api/v1/system/config`，值以 `config.yaml` 为准。缺失即「未设置」，
 * 不用代码默认值冒充；每次保存只提交真正改动的键，422 的字段路径原样展示。
 *
 * 提供方列表只用于给出候选（名称、模型列表），不在这里增删服务。
 */

import { useCallback, useEffect, useState } from 'react'
import type { JSX } from 'react'

import { ApiError } from '@/api/client'
import { useT } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import { settingsStore } from '@/stores/settingsStore'
import { ErrorBanner, SectionHead, toUiError } from './SettingsBits'
import type { UiError } from './SettingsBits'
import {
  fetchProviders,
  fetchSystemConfig,
  putSystemConfig,
} from './settingsApi'
import type { ProviderRecord, SystemConfigRecord, SystemConfigValue } from './settingsApi'

export const MODEL_PROVIDER_KEY = 'model.provider'
export const MODEL_MODEL_KEY = 'model.model'
export const MODEL_REASONING_KEY = 'model.reasoning_effort'

export type ReasoningEffort = 'low' | 'medium' | 'high'

export interface ModelDraft {
  provider: string
  model: string
  /** 空串 = 文件里没有这一项，用户也没选；保存时不写入。 */
  reasoning: ReasoningEffort | ''
}

export interface ModelChange {
  key: string
  value: SystemConfigValue
}

export interface ModelSaveFailure {
  key: string
  field: string
  message: string
  status: number
}

export interface ModelSaveOutcome {
  changes: ModelChange[]
  failures: ModelSaveFailure[]
  refreshed: SystemConfigRecord | null
  reloadError: unknown | null
}

function textValue(value: SystemConfigValue | undefined): string {
  return typeof value === 'string' ? value : ''
}

function asReasoning(value: SystemConfigValue | undefined): ReasoningEffort | '' {
  return value === 'low' || value === 'medium' || value === 'high' ? value : ''
}

/** 文件值 → 草稿。缺失项保持空串，界面显示「未设置」。 */
export function modelDraftFromConfig(config: SystemConfigRecord | null): ModelDraft {
  const values = config?.values ?? {}
  return {
    provider: textValue(values[MODEL_PROVIDER_KEY]),
    model: textValue(values[MODEL_MODEL_KEY]),
    reasoning: asReasoning(values[MODEL_REASONING_KEY]),
  }
}

function writable(config: SystemConfigRecord, key: string): boolean {
  return config.writable_keys.includes(key)
}

/**
 * 只提交真正改动的键。空串代表「不设置」，不发送（写接口没有删除语义）；
 * 因此把已有值清空不会产生请求，保存按钮也不会亮起。
 */
export function collectModelChanges(
  config: SystemConfigRecord,
  draft: ModelDraft
): ModelChange[] {
  const changes: ModelChange[] = []
  const provider = draft.provider.trim()
  const model = draft.model.trim()
  if (
    writable(config, MODEL_PROVIDER_KEY) &&
    provider !== '' &&
    provider !== textValue(config.values[MODEL_PROVIDER_KEY])
  ) {
    changes.push({ key: MODEL_PROVIDER_KEY, value: provider })
  }
  if (
    writable(config, MODEL_MODEL_KEY) &&
    model !== '' &&
    model !== textValue(config.values[MODEL_MODEL_KEY])
  ) {
    changes.push({ key: MODEL_MODEL_KEY, value: model })
  }
  if (
    writable(config, MODEL_REASONING_KEY) &&
    draft.reasoning !== '' &&
    draft.reasoning !== asReasoning(config.values[MODEL_REASONING_KEY])
  ) {
    changes.push({ key: MODEL_REASONING_KEY, value: draft.reasoning })
  }
  return changes
}

/** 清空已有值会被后端 422 拒绝；在提交前就明确告诉用户，不制造无意义请求。 */
export function modelDraftError(
  config: SystemConfigRecord,
  draft: ModelDraft
): { key: string; messageKey: 'settings.model.providerRequired' | 'settings.model.modelRequired' } | null {
  const provider = textValue(config.values[MODEL_PROVIDER_KEY])
  if (provider !== '' && draft.provider.trim() === '') {
    return { key: MODEL_PROVIDER_KEY, messageKey: 'settings.model.providerRequired' }
  }
  const model = textValue(config.values[MODEL_MODEL_KEY])
  if (model !== '' && draft.model.trim() === '') {
    return { key: MODEL_MODEL_KEY, messageKey: 'settings.model.modelRequired' }
  }
  return null
}

export function toModelSaveFailure(key: string, error: unknown): ModelSaveFailure {
  if (error instanceof ApiError) {
    const reported = error.details.field
    return {
      key,
      field: typeof reported === 'string' && reported !== '' ? reported : key,
      message: error.message,
      status: error.status,
    }
  }
  if (error instanceof Error) {
    return { key, field: key, message: error.message, status: 0 }
  }
  return { key, field: key, message: String(error), status: 0 }
}

export interface ModelSaveDeps {
  put: (key: string, value: SystemConfigValue) => Promise<unknown>
  reload: () => Promise<SystemConfigRecord>
}

/** 逐键提交，单个失败不阻断其余键；最后回读一次，界面只显示文件真实值。 */
export async function saveModelDraft(
  config: SystemConfigRecord,
  draft: ModelDraft,
  deps: ModelSaveDeps
): Promise<ModelSaveOutcome> {
  const changes = collectModelChanges(config, draft)
  const failures: ModelSaveFailure[] = []
  for (const change of changes) {
    try {
      await deps.put(change.key, change.value)
    } catch (exc) {
      failures.push(toModelSaveFailure(change.key, exc))
    }
  }
  let refreshed: SystemConfigRecord | null = null
  let reloadError: unknown = null
  try {
    refreshed = await deps.reload()
  } catch (exc) {
    reloadError = exc
  }
  return { changes, failures, refreshed, reloadError }
}

export interface ModelConfigViewProps {
  providers: readonly ProviderRecord[]
  config: SystemConfigRecord | null
  draft: ModelDraft
  saving: boolean
  loadError: UiError | null
  providerError: UiError | null
  error: UiError | null
  failures: readonly ModelSaveFailure[]
  notice: string | null
  draftError: string | null
  onDraft: (patch: Partial<ModelDraft>) => void
  onSave: () => void
  onRetry: () => void
  onGotoProviders: () => void
}

function modelOptions(provider: ProviderRecord | undefined, current: string): string[] {
  const options = provider?.models ?? []
  return current !== '' && !options.includes(current) ? [current, ...options] : [...options]
}

export function ModelConfigView({
  providers,
  config,
  draft,
  saving,
  loadError,
  providerError,
  error,
  failures,
  notice,
  draftError,
  onDraft,
  onSave,
  onRetry,
  onGotoProviders,
}: ModelConfigViewProps): JSX.Element {
  const t = useT()
  const selectedProvider = providers.find((item) => item.id === draft.provider)
  const providerIds = providers.map((item) => item.id)
  const providerChoices =
    draft.provider !== '' && !providerIds.includes(draft.provider)
      ? [
          ...providers,
          {
            id: draft.provider,
            name: draft.provider,
            type: 'openai_compatible',
            base_url: '',
            default_model: '',
            models: [],
            enabled: true,
            has_key: false,
            timeout_s: 120,
          } as ProviderRecord,
        ]
      : providers
  const changes = config === null ? [] : collectModelChanges(config, draft)
  const canSave = config !== null && !saving && changes.length > 0 && draftError === null
  const noProviders = providers.length === 0

  return (
    <div className="ds-cfg-page ds-cfg-page--general ds-cfg-scroll" data-pane="models">
      <section className="ds-cfg-sec" data-model-form>
        <SectionHead
          eyebrow={t('settings.model.eyebrow')}
          title={t('settings.model.title')}
          hint={t('settings.model.hint')}
        />

        <ErrorBanner error={loadError} />
        <ErrorBanner error={providerError} />
        <ErrorBanner error={error} />

        {loadError !== null ? (
          <button type="button" className="ds-cfg-btn" data-model-retry onClick={onRetry}>
            {t('common.retry')}
          </button>
        ) : config === null ? (
          <p className="ds-cfg-empty">{t('settings.model.loading')}</p>
        ) : (
          <>
            {noProviders && providerError === null ? (
              <div className="ds-cfg-row" data-model-empty-providers>
                <div>
                  <p className="ds-cfg-row__label">{t('settings.model.emptyProviders')}</p>
                  <p className="ds-cfg-hint">{t('settings.model.emptyProvidersHint')}</p>
                </div>
                <button
                  type="button"
                  className="ds-cfg-btn ds-cfg-btn--primary"
                  data-model-goto-providers
                  onClick={onGotoProviders}
                >
                  {t('settings.model.gotoProviders')}
                </button>
              </div>
            ) : null}

            <div className="ds-cfg-row" data-model-field={MODEL_PROVIDER_KEY}>
              <div>
                <p className="ds-cfg-row__label">{t('settings.model.provider')}</p>
                <p className="ds-cfg-hint">{t('settings.model.providerHint')}</p>
              </div>
              <select
                className="ds-cfg-select"
                aria-label={t('settings.model.provider')}
                value={draft.provider}
                disabled={noProviders}
                data-model-input={MODEL_PROVIDER_KEY}
                onChange={(event) => onDraft({ provider: event.target.value })}
              >
                <option value="">{t('settings.model.unset')}</option>
                {providerChoices.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.name} · {item.id}
                  </option>
                ))}
              </select>
            </div>

            <div className="ds-cfg-row" data-model-field={MODEL_MODEL_KEY}>
              <div>
                <p className="ds-cfg-row__label">{t('settings.model.model')}</p>
                <p className="ds-cfg-hint">{t('settings.model.modelHint')}</p>
              </div>
              <input
                className="ds-cfg-input ds-cfg-input--mono"
                list="model-name-options"
                aria-label={t('settings.model.model')}
                placeholder={t('settings.model.modelPlaceholder')}
                value={draft.model}
                data-model-input={MODEL_MODEL_KEY}
                onChange={(event) => onDraft({ model: event.target.value })}
              />
              <datalist id="model-name-options">
                {modelOptions(selectedProvider, draft.model).map((name) => (
                  <option key={name} value={name} />
                ))}
              </datalist>
            </div>

            <div className="ds-cfg-row" data-model-field={MODEL_REASONING_KEY}>
              <div>
                <p className="ds-cfg-row__label">{t('settings.model.reasoning')}</p>
                <p className="ds-cfg-hint">{t('settings.model.reasoningHint')}</p>
              </div>
              <select
                className="ds-cfg-select"
                aria-label={t('settings.model.reasoning')}
                value={draft.reasoning}
                data-model-input={MODEL_REASONING_KEY}
                onChange={(event) =>
                  onDraft({ reasoning: event.target.value as ReasoningEffort | '' })
                }
              >
                {draft.reasoning === '' ? (
                  <option value="">{t('settings.model.unset')}</option>
                ) : null}
                <option value="low">{t('composer.reasoning.low')}</option>
                <option value="medium">{t('composer.reasoning.medium')}</option>
                <option value="high">{t('composer.reasoning.high')}</option>
              </select>
            </div>

            <div className="ds-cfg-row" data-model-actions>
              <div>
                {draftError !== null ? (
                  <p className="ds-cfg-error__text" data-model-draft-error>
                    {draftError}
                  </p>
                ) : null}
                {notice !== null ? (
                  <p className="ds-cfg-notice" data-model-notice>
                    {notice}
                  </p>
                ) : null}
                <p className="ds-cfg-hint">{t('settings.model.footHint')}</p>
              </div>
              <button
                type="button"
                className="ds-cfg-btn ds-cfg-btn--primary"
                disabled={!canSave}
                data-model-save
                onClick={onSave}
              >
                {saving ? t('settings.model.saving') : t('settings.model.save')}
              </button>
            </div>

            {failures.length > 0 ? (
              <div className="ds-cfg-error" role="alert" data-model-failures>
                {failures.map((failure) => (
                  <div key={failure.key} data-model-failure={failure.key}>
                    <span className="ds-cfg-error__code">{failure.field}</span>
                    <span className="ds-cfg-error__text">{failure.message}</span>
                    {failure.status > 0 ? (
                      <span className="ds-cfg-error__status">HTTP {failure.status}</span>
                    ) : null}
                  </div>
                ))}
              </div>
            ) : null}
          </>
        )}
      </section>

      {config !== null ? (
        <section className="ds-cfg-sec" data-model-file>
          <SectionHead
            eyebrow={t('settings.model.fileEyebrow')}
            title={t('settings.model.fileTitle')}
            hint={t('settings.model.fileHint')}
          />
          <code className="ds-cfg-table__url" title={config.config_file}>
            {config.config_file || '—'}
          </code>
          <ul className="ds-cfg-limits">
            {config.limits.map((limit) => (
              <li key={limit}>{limit}</li>
            ))}
          </ul>
        </section>
      ) : null}
    </div>
  )
}

export default function ModelTab(): JSX.Element {
  const t = useT()
  const [providers, setProviders] = useState<ProviderRecord[]>([])
  const [config, setConfig] = useState<SystemConfigRecord | null>(null)
  const [draft, setDraft] = useState<ModelDraft>({ provider: '', model: '', reasoning: '' })
  const [saving, setSaving] = useState(false)
  const [loadError, setLoadError] = useState<UiError | null>(null)
  const [providerError, setProviderError] = useState<UiError | null>(null)
  const [error, setError] = useState<UiError | null>(null)
  const [failures, setFailures] = useState<ModelSaveFailure[]>([])
  const [notice, setNotice] = useState<string | null>(null)
  const [draftError, setDraftError] = useState<MessageKey | null>(null)

  const load = useCallback(async (signal?: AbortSignal): Promise<void> => {
    setLoadError(null)
    setProviderError(null)
    try {
      const nextConfig = await fetchSystemConfig(signal)
      setConfig(nextConfig)
      setDraft(modelDraftFromConfig(nextConfig))
      setFailures([])
      setDraftError(null)
    } catch (caught) {
      if (signal?.aborted === true) {
        return
      }
      setConfig(null)
      setLoadError(toUiError(caught))
      return
    }
    try {
      setProviders(await fetchProviders(signal))
    } catch (caught) {
      if (signal?.aborted === true) {
        return
      }
      // 提供方列表只是候选；读不到时保留配置值仍可编辑，但错误必须显示。
      setProviders([])
      setProviderError(toUiError(caught))
    }
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    void load(controller.signal)
    return () => controller.abort()
  }, [load])

  const handleDraft = (patch: Partial<ModelDraft>): void => {
    const next = { ...draft, ...patch }
    setDraft(next)
    setDraftError(config === null ? null : modelDraftError(config, next)?.messageKey ?? null)
    setNotice(null)
  }

  const handleSave = async (): Promise<void> => {
    if (config === null) {
      return
    }
    const invalid = modelDraftError(config, draft)
    if (invalid !== null) {
      setDraftError(invalid.messageKey)
      return
    }
    if (collectModelChanges(config, draft).length === 0) {
      setNotice(t('settings.model.noChange'))
      return
    }
    setSaving(true)
    setError(null)
    setFailures([])
    setNotice(null)
    try {
      const outcome = await saveModelDraft(config, draft, {
        put: (key, value) => putSystemConfig(key, value),
        reload: () => fetchSystemConfig(),
      })
      setFailures(outcome.failures)
      if (outcome.reloadError !== null) {
        setError(toUiError(outcome.reloadError))
      }
      if (outcome.refreshed !== null) {
        setConfig(outcome.refreshed)
        setDraft(modelDraftFromConfig(outcome.refreshed))
      }
      if (outcome.failures.length === 0 && outcome.reloadError === null) {
        setNotice(t('settings.model.saved'))
      }
    } catch (caught) {
      setError(toUiError(caught))
    } finally {
      setSaving(false)
    }
  }

  return (
    <ModelConfigView
      providers={providers}
      config={config}
      draft={draft}
      saving={saving}
      loadError={loadError}
      providerError={providerError}
      error={error}
      failures={failures}
      notice={notice}
      draftError={draftError === null ? null : t(draftError)}
      onDraft={handleDraft}
      onSave={() => void handleSave()}
      onRetry={() => void load()}
      onGotoProviders={() => settingsStore.setTab('providers')}
    />
  )
}
