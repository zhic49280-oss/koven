/** 配置中心 · 模型与供应商（od-04）。 */

import { useCallback, useEffect, useRef, useState } from 'react'
import type { JSX } from 'react'
import { useT } from '@/i18n'
import {
  applyImport,
  createProviderFromPreset,
  fetchImportSources,
  fetchProviderPresets,
  fetchProviderModels,
  fetchProviders,
  clearProviderKey,
  deleteProvider,
  saveProviderKey,
  saveProviderModels,
  testProvider,
  updateProvider,
} from './settingsApi'
import type {
  ImportSource,
  PresetCreateResult,
  ProviderPresetRecord,
  ProviderRecord,
  ProviderTestResult,
} from './settingsApi'
import {
  applyPresetVariant,
  clearAddedPresetKeys,
  filterPresets,
  initialPresetDraft,
  mergeProvider,
  presetAlreadyAdded,
  presetBlockReason,
  protocolLabelKey,
  providerHost,
  providerTestBadge,
  sortPresetsForUi,
  summarizeImportSources,
} from './settingsModel'
import type { PresetDraft, PresetGroupFilter } from './settingsModel'
import { ProviderLogo } from './ProviderLogo'
import { ErrorBanner, SectionHead, Switch, toUiError } from './SettingsBits'
import type { UiError } from './SettingsBits'

const GROUP_FILTERS: readonly PresetGroupFilter[] = ['all', 'cn', 'global', 'local', 'custom']

/** 保存成功的结论只停留 6 秒；横幅不长期占位。 */
export const PRESET_NOTICE_MS = 6000

/** 启动一次性消失计时器，返回清理函数（卸载或新提示时取消上一次计时）。 */
export function scheduleNoticeClear(dismiss: () => void, ms = PRESET_NOTICE_MS): () => void {
  const timer = setTimeout(dismiss, ms)
  return () => clearTimeout(timer)
}

export interface ProviderCardProps {
  provider: ProviderRecord
  test: ProviderTestResult | null
  testing: boolean
  toggling: boolean
  onTest: () => void
  onToggle: (next: boolean) => void
  onSetDefault?: () => void
  onSaveKey?: (provider: ProviderRecord, apiKey: string) => void
  onDelete?: (provider: ProviderRecord) => void
  onClearKey?: (provider: ProviderRecord) => void
  onLoadModels?: (provider: ProviderRecord) => void
  keyBusy?: boolean
  deleting?: boolean
  modelsBusy?: boolean
}

/** 一行 Provider：名称/协议 · Base URL · 模型数 · 密钥掩码 · 状态点 · 操作。 */
export function ProviderCard({
  provider,
  test,
  testing,
  toggling,
  onTest,
  onToggle,
  onSetDefault,
  onSaveKey,
  onDelete,
  onClearKey,
  onLoadModels,
  keyBusy = false,
  deleting = false,
  modelsBusy = false,
}: ProviderCardProps): JSX.Element {
  const t = useT()
  const [keyOpen, setKeyOpen] = useState(false)
  const [keyDraft, setKeyDraft] = useState('')
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [confirmClear, setConfirmClear] = useState(false)
  const badge = providerTestBadge(test)
  const statusKey = testing ? 'settings.provider.testing' : badge.statusKey
  return (
    <article className="ds-cfg-table__row" role="row" data-provider-id={provider.id}>
      <div className="ds-cfg-table__id" role="cell">
        <ProviderLogo id={provider.id} size={20} />
        <span className="ds-cfg-table__name">{provider.name}</span>
        <span className="ds-cfg-chip ds-cfg-chip--mono">
          {t(protocolLabelKey(provider.type) as never)}
        </span>
      </div>
      <span className="ds-cfg-table__url" role="cell" title={provider.base_url}>
        {provider.base_url || '—'}
      </span>
      <div className="ds-cfg-table__count" role="cell" title={provider.models.join(', ')}>
        <span>{provider.models.length}</span>
        {onLoadModels === undefined ? null : (
          <button
            type="button"
            className="ds-cfg-btn ds-cfg-btn--sm"
            data-provider-load-models={provider.id}
            disabled={modelsBusy}
            title={t('settings.provider.loadModelsHint')}
            onClick={() => onLoadModels(provider)}
          >
            {modelsBusy ? t('settings.provider.loadingModels') : t('settings.provider.loadModels')}
          </button>
        )}
      </div>
      <div className="ds-cfg-table__key" role="cell">
        {provider.has_key ? (
          <>
            <span className="ds-cfg-mask" title={t('settings.provider.keyConfigured')}>
              ••••••••
            </span>
            <span className="ds-cfg-tag">{t('settings.provider.encrypted')}</span>
          </>
        ) : (
          <span className="ds-cfg-field__v is-muted">{t('settings.provider.keyMissing')}</span>
        )}
        {onClearKey !== undefined && provider.has_key ? (
          <button
            type="button"
            className="ds-cfg-btn ds-cfg-btn--sm ds-cfg-btn--danger"
            data-provider-key-clear={provider.id}
            data-provider-key-clear-confirm={confirmClear ? 'true' : 'false'}
            disabled={keyBusy}
            title={t('settings.provider.clearKeyHint')}
            onClick={() => {
              // 两段确认：先变「确认清除」，再点一次才真的删（删了没法撤销）。
              if (confirmClear) {
                setConfirmClear(false)
                onClearKey(provider)
                return
              }
              setConfirmClear(true)
            }}
          >
            {confirmClear
              ? t('settings.provider.confirmClearKey')
              : t('settings.provider.clearKey')}
          </button>
        ) : null}
        {onSaveKey === undefined ? null : (
          <button
            type="button"
            className="ds-cfg-btn ds-cfg-btn--sm"
            data-provider-key-edit={provider.id}
            disabled={keyBusy}
            onClick={() => setKeyOpen((open) => !open)}
          >
            {provider.has_key
              ? t('settings.provider.changeKey')
              : t('settings.provider.setKey')}
          </button>
        )}
      </div>
      <div className="ds-cfg-table__status" role="cell">
        <span className={`ds-cfg-status ds-cfg-status--${testing ? 'idle' : badge.tone}`}>
          {t(statusKey as never)}
          {badge.tone !== 'idle' && !testing ? ` · ${badge.detail}` : ''}
        </span>
      </div>
      <div className="ds-cfg-table__acts" role="cell">
        <button type="button" className="ds-cfg-btn" onClick={onTest} disabled={testing}>
          {testing ? t('settings.provider.testing') : t('settings.provider.test')}
        </button>
        <button
          type="button"
          className="ds-cfg-btn"
          disabled
          title={t('settings.provider.setDefaultUnavailable')}
          onClick={onSetDefault}
        >
          {t('settings.provider.setDefault')}
        </button>
        {onDelete === undefined ? null : (
          <button
            type="button"
            className="ds-cfg-btn ds-cfg-btn--danger"
            data-provider-delete={provider.id}
            disabled={deleting}
            onClick={() => {
              if (confirmDelete) {
                onDelete(provider)
                return
              }
              setConfirmDelete(true)
            }}
          >
            {confirmDelete ? t('settings.provider.confirmDelete') : t('settings.provider.delete')}
          </button>
        )}
        <Switch
          checked={provider.enabled}
          disabled={toggling}
          label={t('settings.provider.enable')}
          onChange={onToggle}
        />
      </div>
      {keyOpen && onSaveKey !== undefined ? (
        <div className="ds-cfg-keyform" data-provider-key-form={provider.id}>
          <input
            className="ds-cfg-input ds-cfg-input--mono"
            type="password"
            autoComplete="off"
            spellCheck={false}
            value={keyDraft}
            placeholder={t('settings.provider.keyPlaceholder')}
            data-provider-key-input={provider.id}
            onChange={(event) => setKeyDraft(event.target.value)}
          />
          <button
            type="button"
            className="ds-cfg-btn ds-cfg-btn--primary"
            disabled={keyBusy || keyDraft.trim().length === 0}
            data-provider-key-save={provider.id}
            onClick={() => {
              onSaveKey(provider, keyDraft.trim())
              setKeyDraft('')
              setKeyOpen(false)
            }}
          >
            {t('settings.provider.saveKey')}
          </button>
          <button
            type="button"
            className="ds-cfg-btn"
            onClick={() => {
              setKeyDraft('')
              setKeyOpen(false)
            }}
          >
            {t('common.cancel')}
          </button>
        </div>
      ) : null}
    </article>
  )
}

export interface ProviderTableProps {
  providers: readonly ProviderRecord[]
  tests: Record<string, ProviderTestResult | null>
  testingId: string | null
  togglingId: string | null
  onTest: (provider: ProviderRecord) => void
  onToggle: (provider: ProviderRecord, next: boolean) => void
  onSetDefault?: (provider: ProviderRecord) => void
  onSaveKey?: (provider: ProviderRecord, apiKey: string) => void
  onDelete?: (provider: ProviderRecord) => void
  onClearKey?: (provider: ProviderRecord) => void
  onLoadModels?: (provider: ProviderRecord) => void
  keyBusyId?: string | null
  deletingId?: string | null
  modelsBusyId?: string | null
}

export function ProviderTable({
  providers,
  tests,
  testingId,
  togglingId,
  onTest,
  onToggle,
  onSetDefault,
  onSaveKey,
  onDelete,
  onClearKey,
  onLoadModels,
  keyBusyId = null,
  deletingId = null,
  modelsBusyId = null,
}: ProviderTableProps): JSX.Element {
  const t = useT()
  return (
    <div className="ds-cfg-table" role="table" aria-label={t('settings.provider.title')}>
      <div className="ds-cfg-table__head" role="row">
        <span role="columnheader">{t('settings.provider.colName')}</span>
        <span role="columnheader">{t('settings.provider.colBaseUrl')}</span>
        <span role="columnheader">{t('settings.provider.colModels')}</span>
        <span role="columnheader">{t('settings.provider.colKey')}</span>
        <span role="columnheader">{t('settings.provider.colStatus')}</span>
        <span role="columnheader">{t('settings.provider.colActions')}</span>
      </div>
      {providers.length === 0 ? <p className="ds-cfg-empty">{t('settings.provider.none')}</p> : null}
      {providers.map((provider) => (
        <ProviderCard
          key={provider.id}
          provider={provider}
          test={tests[provider.id] ?? null}
          testing={testingId === provider.id}
          toggling={togglingId === provider.id}
          onTest={() => onTest(provider)}
          onToggle={(next) => onToggle(provider, next)}
          onSetDefault={onSetDefault === undefined ? undefined : () => onSetDefault(provider)}
          onSaveKey={onSaveKey}
          onDelete={onDelete}
          onClearKey={onClearKey}
          onLoadModels={onLoadModels}
          keyBusy={keyBusyId === provider.id}
          deleting={deletingId === provider.id}
          modelsBusy={modelsBusyId === provider.id}
        />
      ))}
    </div>
  )
}

export interface PresetPanelProps {
  presets: readonly ProviderPresetRecord[]
  providers: readonly ProviderRecord[]
  busyId: string | null
  error: UiError | null
  notice: string | null
  onSave: (preset: ProviderPresetRecord, draft: PresetDraft, apiKey: string) => void
  /** 测试注入的初始状态（运行时由组件自己管理）。 */
  initialQuery?: string
  initialGroup?: PresetGroupFilter
  initialExpandedId?: string
}

/**
 * 就地展开的预设列表：搜索 + 分组 chips + 行内 Key + 单开 accordion。
 *
 * 状态点只看真实 Provider 列表（「已添加」）；保存按钮的可用性只看必填字段，
 * 真正的错误码由后端返回后原样显示，前端不猜也不乐观置为可用。
 */
export function PresetPanel({
  presets,
  providers,
  busyId,
  error,
  notice,
  onSave,
  initialQuery,
  initialGroup,
  initialExpandedId,
}: PresetPanelProps): JSX.Element {
  const t = useT()
  const [query, setQuery] = useState(initialQuery ?? '')
  const [group, setGroup] = useState<PresetGroupFilter>(initialGroup ?? 'all')
  const [expandedId, setExpandedId] = useState<string | null>(initialExpandedId ?? null)
  const [keys, setKeys] = useState<Record<string, string>>({})
  const [drafts, setDrafts] = useState<Record<string, PresetDraft>>({})

  // 保存成功后预设行会挂上「已添加」；此时清掉刚输入的密钥，避免输入框里残留一串
  // 密码点与「已添加」重复表达同一状态（用户仍可重新输入以替换密钥）。
  const addedIds = presets
    .filter((preset) => presetAlreadyAdded(preset, providers))
    .map((preset) => preset.id)
  const addedSignature = addedIds.join('|')
  const previousAdded = useRef<Set<string>>(new Set(addedIds))
  useEffect(() => {
    const current = new Set(addedSignature.length === 0 ? [] : addedSignature.split('|'))
    const newlyAdded = [...current].filter((id) => !previousAdded.current.has(id))
    previousAdded.current = current
    if (newlyAdded.length === 0) {
      return
    }
    setKeys((currentKeys: Record<string, string>) =>
      clearAddedPresetKeys(currentKeys, newlyAdded)
    )
  }, [addedSignature])

  const ordered = sortPresetsForUi(presets)
  const visible = filterPresets(ordered, query, group)

  const draftOf = (preset: ProviderPresetRecord): PresetDraft =>
    drafts[preset.id] ?? initialPresetDraft(preset)

  const updateDraft = (preset: ProviderPresetRecord, patch: Partial<PresetDraft>): void => {
    setDrafts((current) => ({
      ...current,
      [preset.id]: { ...(current[preset.id] ?? initialPresetDraft(preset)), ...patch },
    }))
  }

  const setKey = (preset: ProviderPresetRecord, value: string): void => {
    setKeys((current) => ({ ...current, [preset.id]: value }))
  }

  return (
    <div className="ds-cfg-preset-panel" data-preset-panel="1">
      <div className="ds-cfg-preset-toolbar">
        <input
          className="ds-cfg-input ds-cfg-preset-search"
          type="search"
          value={query}
          aria-label={t('settings.preset.search')}
          placeholder={t('settings.preset.search')}
          onChange={(event) => setQuery(event.target.value)}
        />
        <div className="ds-cfg-preset-groups" role="group" aria-label={t('settings.preset.title')}>
          {GROUP_FILTERS.map((item) => (
            <button
              key={item}
              type="button"
              className={`ds-cfg-choice${group === item ? ' is-active' : ''}`}
              aria-pressed={group === item}
              data-preset-group={item}
              onClick={() => setGroup(item)}
            >
              {t(`settings.preset.group.${item}` as never)}
            </button>
          ))}
        </div>
      </div>

      <ErrorBanner error={error} />
      {notice !== null ? <p className="ds-cfg-notice">{notice}</p> : null}

      <div className="ds-cfg-preset-list ds-cfg-scroll" role="list">
        {visible.length === 0 ? <p className="ds-cfg-empty">{t('settings.preset.noMatch')}</p> : null}
        {visible.map((preset) => {
          const added = presetAlreadyAdded(preset, providers)
          const draft = draftOf(preset)
          const apiKey = keys[preset.id] ?? ''
          const selectedVariant = preset.variants.find((item) => item.id === draft.variant_id)
          const docsUrl = (selectedVariant?.docs_url ?? '') || preset.docs_url
          const blocked = presetBlockReason(preset, draft, apiKey)
          const open = expandedId === preset.id
          const isCustom = preset.group === 'custom'
          return (
            <div
              key={preset.id}
              role="listitem"
              data-preset-id={preset.id}
              className={`ds-cfg-preset-item${isCustom ? ' is-custom' : ''}${open ? ' is-open' : ''}`}
            >
              <div className="ds-cfg-preset-row">
                <button
                  type="button"
                  className="ds-cfg-preset-row__head"
                  aria-expanded={open}
                  aria-label={t('settings.preset.expand', { name: preset.name })}
                  onClick={() => setExpandedId(open ? null : preset.id)}
                >
                  <span className={`ds-cfg-dot${added ? ' is-ok' : ''}`} aria-hidden="true" />
                  <ProviderLogo id={preset.id} size={20} />
                  <span className="ds-cfg-preset-row__name">{preset.name}</span>
                  <span className="ds-cfg-chip ds-cfg-chip--mono">
                    {t(protocolLabelKey(preset.protocol) as never)}
                  </span>
                  {preset.local ? (
                    <span className="ds-cfg-tag">{t('settings.preset.localBadge')}</span>
                  ) : null}
                  {isCustom ? (
                    <span className="ds-cfg-tag is-top">{t('settings.preset.customBadge')}</span>
                  ) : null}
                  <span className={`ds-cfg-preset-row__state${added ? ' is-ok' : ''}`}>
                    {added ? t('settings.preset.status.added') : t('settings.preset.status.missing')}
                  </span>
                </button>
                <div className="ds-cfg-preset-row__key">
                  {preset.local ? (
                    <span className="ds-cfg-preset-row__nokey">{t('settings.preset.noKey')}</span>
                  ) : (
                    <input
                      className="ds-cfg-input ds-cfg-input--mono"
                      type="password"
                      autoComplete="off"
                      spellCheck={false}
                      value={apiKey}
                      placeholder={preset.key_label}
                      aria-label={preset.key_label}
                      data-preset-key={preset.id}
                      onChange={(event) => setKey(preset, event.target.value)}
                    />
                  )}
                </div>
              </div>

              {open ? (
                <div className="ds-cfg-preset-expand">
                  {preset.variants.length > 1 ? (
                    <div
                      className="ds-cfg-preset-variants"
                      role="group"
                      aria-label={t('settings.preset.billing')}
                    >
                      {preset.variants.map((variant) => (
                        <button
                          key={variant.id}
                          type="button"
                          className={`ds-cfg-choice${draft.variant_id === variant.id ? ' is-active' : ''}`}
                          aria-pressed={draft.variant_id === variant.id}
                          data-preset-variant={`${preset.id}:${variant.id}`}
                          onClick={() => updateDraft(preset, applyPresetVariant(preset, variant.id))}
                        >
                          {t(`settings.preset.billing.${variant.billing}` as never)}
                        </button>
                      ))}
                    </div>
                  ) : null}
                  <div className="ds-cfg-preset-fields">
                    <label className="ds-cfg-field">
                      <span className="ds-cfg-field__k">{t('settings.preset.baseUrl')}</span>
                      <input
                        className="ds-cfg-input ds-cfg-input--mono"
                        value={draft.base_url}
                        placeholder={t('settings.preset.baseUrlPlaceholder')}
                        aria-required={selectedVariant?.requires_url ?? preset.requires_url}
                        data-preset-base-url={preset.id}
                        onChange={(event) => updateDraft(preset, { base_url: event.target.value })}
                      />
                    </label>
                    <label className="ds-cfg-field">
                      <span className="ds-cfg-field__k">{t('settings.preset.model')}</span>
                      <input
                        className="ds-cfg-input ds-cfg-input--mono"
                        value={draft.model}
                        placeholder={t('settings.preset.modelPlaceholder')}
                        data-preset-model={preset.id}
                        onChange={(event) => updateDraft(preset, { model: event.target.value })}
                      />
                    </label>
                    {isCustom ? (
                      <>
                        <label className="ds-cfg-field">
                          <span className="ds-cfg-field__k">{t('settings.preset.name')}</span>
                          <input
                            className="ds-cfg-input"
                            value={draft.name}
                            data-preset-name={preset.id}
                            onChange={(event) => updateDraft(preset, { name: event.target.value })}
                          />
                        </label>
                        <label className="ds-cfg-field">
                          <span className="ds-cfg-field__k">{t('settings.preset.protocol')}</span>
                          <select
                            className="ds-cfg-select"
                            value={draft.protocol}
                            data-preset-protocol={preset.id}
                            onChange={(event) =>
                              updateDraft(preset, { protocol: event.target.value })
                            }
                          >
                            <option value="openai_compatible">
                              {t('settings.preset.protocol.openai')}
                            </option>
                            <option value="anthropic">
                              {t('settings.preset.protocol.anthropic')}
                            </option>
                            <option value="gemini">{t('settings.preset.protocol.gemini')}</option>
                          </select>
                        </label>
                      </>
                    ) : null}
                  </div>

                  <div className="ds-cfg-preset-acts">
                    {docsUrl.length > 0 ? (
                      <a
                        className="ds-cfg-link"
                        href={docsUrl}
                        target="_blank"
                        rel="noreferrer"
                      >
                        {t('settings.preset.getKey')}
                      </a>
                    ) : null}
                    {blocked !== null ? (
                      <span className="ds-cfg-preset-reason">
                        {t(`settings.preset.reason.${blocked}` as never)}
                      </span>
                    ) : null}
                    <button
                      type="button"
                      className="ds-cfg-btn ds-cfg-btn--primary"
                      disabled={blocked !== null || busyId === preset.id}
                      data-preset-save={preset.id}
                      onClick={() => onSave(preset, draft, apiKey)}
                    >
                      {busyId === preset.id
                        ? t('settings.preset.saving')
                        : added
                          ? t('settings.preset.update')
                          : t('settings.preset.save')}
                    </button>
                  </div>
                  {preset.notes.length > 0 ? (
                    <p className="ds-cfg-preset-note" title={preset.notes} hidden aria-hidden="true" />
                  ) : null}
                </div>
              ) : null}
            </div>
          )
        })}
      </div>
    </div>
  )
}

export interface ProviderToolRowProps {
  count: number
  presetOpen: boolean
  importOpen: boolean
  onTogglePresets: () => void
  onToggleImport: () => void
  onRefresh: () => void
}

/** 顶部工具行：Providers N + 添加供应商 + 从本机 CLI 注册引入。 */
export function ProviderToolRow({
  count,
  presetOpen,
  importOpen,
  onTogglePresets,
  onToggleImport,
  onRefresh,
}: ProviderToolRowProps): JSX.Element {
  const t = useT()
  return (
    <div className="ds-cfg-toolrow">
      <div className="ds-cfg-toolrow__title">
        <h2>{t('settings.providers.heading')}</h2>
        <span className="ds-cfg-count">{count}</span>
        <span className="ds-cfg-hint">{t('settings.provider.hint')}</span>
      </div>
      <div className="ds-cfg-toolrow__acts">
        <button
          type="button"
          className={`ds-cfg-btn${presetOpen ? ' ds-cfg-btn--primary' : ''}`}
          aria-expanded={presetOpen}
          data-action="toggle-presets"
          onClick={onTogglePresets}
        >
          {t('settings.provider.add')}
        </button>
        <button
          type="button"
          className={`ds-cfg-btn${importOpen ? ' ds-cfg-btn--primary' : ''}`}
          aria-expanded={importOpen}
          data-action="toggle-import"
          onClick={onToggleImport}
        >
          {t('settings.provider.importEntry')}
        </button>
        <button type="button" className="ds-cfg-btn" onClick={onRefresh}>
          {t('settings.refresh')}
        </button>
      </div>
    </div>
  )
}

export interface ConnectionTestPanelProps {
  providers: readonly ProviderRecord[]
  tests: Record<string, ProviderTestResult | null>
  testingId: string | null
  onTest: (provider: ProviderRecord) => void
}

/** 连接测试：成功卡只看真实 latency_ms，失败卡原样显示 status_code / error_code。 */
export function ConnectionTestPanel({
  providers,
  tests,
  testingId,
  onTest,
}: ConnectionTestPanelProps): JSX.Element {
  const t = useT()
  return (
    <section className="ds-cfg-sec ds-cfg-sec--diag" aria-label={t('settings.provider.diag')}>
      <SectionHead
        eyebrow={t('settings.provider.eyebrow')}
        title={t('settings.provider.diag')}
        hint={t('settings.provider.diagHint')}
      />
      <div className="ds-cfg-diag-grid">
        {providers.length === 0 ? (
          <p className="ds-cfg-empty">{t('settings.provider.diagNone')}</p>
        ) : null}
        {providers.map((provider) => {
          const result = tests[provider.id] ?? null
          const tone = result === null ? 'idle' : result.ok ? 'ok' : 'fail'
          const failureCode =
            result === null
              ? ''
              : result.error_code ||
                (result.status_code === null ? 'FAILED' : `HTTP_${result.status_code}`)
          return (
            <article
              key={provider.id}
              className={`ds-cfg-diag-card is-${tone}`}
              data-diag-provider={provider.id}
            >
              <header className="ds-cfg-diag-card__head">
                <span className={`ds-cfg-diag-card__ico is-${tone}`} aria-hidden="true">
                  <ProviderLogo id={provider.id} size={18} />
                </span>
                <div className="ds-cfg-diag-card__titles">
                  <b>
                    {result === null
                      ? t('settings.provider.untested')
                      : result.ok
                        ? t('settings.provider.diagOkTitle', { ms: result.latency_ms })
                        : t('settings.provider.diagFailTitle', {
                            status: result.status_code ?? 0,
                          })}
                  </b>
                  <span>
                    {provider.name} · {providerHost(provider.base_url)}
                  </span>
                </div>
                <button
                  type="button"
                  className="ds-cfg-btn"
                  disabled={testingId === provider.id}
                  onClick={() => onTest(provider)}
                >
                  {testingId === provider.id
                    ? t('settings.provider.testing')
                    : t('settings.provider.retest')}
                </button>
              </header>
              <div className="ds-cfg-diag-card__body">
                {result === null ? (
                  <p className="ds-cfg-preset-note">{t('settings.provider.diagNever')}</p>
                ) : result.ok ? (
                  <>
                    <div className="ds-cfg-diag-row">
                      <span className="ds-cfg-diag-row__k">
                        {t('settings.provider.diagAvailable')}
                      </span>
                      <span className="ds-cfg-diag-row__v">
                        {t('settings.provider.diagModels', { count: provider.models.length })}
                      </span>
                    </div>
                    <div className="ds-cfg-diag-row">
                      <span className="ds-cfg-diag-row__k">{t('settings.provider.diagProbe')}</span>
                      <span className="ds-cfg-diag-row__v">
                        {result.model || provider.default_model}
                      </span>
                    </div>
                    <div className="ds-cfg-diag-row">
                      <span className="ds-cfg-diag-row__k">
                        {t('settings.provider.diagProtocol')}
                      </span>
                      <span className="ds-cfg-diag-row__v">
                        {t(protocolLabelKey(provider.type) as never)}
                      </span>
                    </div>
                  </>
                ) : (
                  <>
                    <div className="ds-cfg-diag-row">
                      <span className="ds-cfg-diag-row__k">
                        {t('settings.provider.diagResponse')}
                      </span>
                      <span className="ds-cfg-diag-row__v">
                        {`HTTP ${result.status_code ?? '—'} · ${failureCode}`}
                      </span>
                    </div>
                    <div className="ds-cfg-diag-row">
                      <span className="ds-cfg-diag-row__k">{t('settings.provider.diagVerdict')}</span>
                      <span className="ds-cfg-diag-row__v is-wrap">{result.message}</span>
                    </div>
                  </>
                )}
              </div>
            </article>
          )
        })}
      </div>
    </section>
  )
}

export interface ImportPanelProps {
  sources: readonly ImportSource[]
  busy: string | null
  notice: string | null
  error: UiError | null
  onRefresh: () => void
  onApply: (sourceId: string, itemIds: string[]) => void
}

export function ImportPanel({
  sources,
  busy,
  notice,
  error,
  onRefresh,
  onApply,
}: ImportPanelProps): JSX.Element {
  const t = useT()
  const [pendingId, setPendingId] = useState<string | null>(null)
  const summary = summarizeImportSources(sources)
  const pending = sources.find((source) => source.id === pendingId) ?? null

  return (
    <section className="ds-cfg-sec ds-cfg-sec--import" aria-label={t('settings.import.title')}>
      <SectionHead
        eyebrow={t('settings.import.eyebrow')}
        title={t('settings.import.title')}
        count={t('settings.import.detected', { count: summary.detected })}
        hint={t('settings.import.readOnly')}
        actions={
          <button type="button" className="ds-cfg-btn" onClick={onRefresh} disabled={busy !== null}>
            {t('settings.refresh')}
          </button>
        }
      />
      <ErrorBanner error={error} />
      {notice !== null ? <p className="ds-cfg-notice">{notice}</p> : null}

      {pending === null ? (
        <div className="ds-cfg-import-list">
          {sources.map((source) => (
            <div key={source.id} className={`ds-cfg-import-row${source.detected ? '' : ' is-missing'}`}>
              <span className="ds-cfg-import-row__name">{source.label}</span>
              <span className="ds-cfg-import-row__state">
                {source.detected ? t('settings.import.items', { count: source.count }) : t('settings.import.notDetected')}
              </span>
              <span className="ds-cfg-import-row__path" title={source.paths[0] ?? ''}>
                {source.paths[0] ?? '—'}
              </span>
              <button
                type="button"
                className="ds-cfg-btn ds-cfg-btn--primary"
                disabled={!source.detected || source.count === 0 || busy !== null}
                onClick={() => setPendingId(source.id)}
              >
                {t('settings.import.preview')}
              </button>
            </div>
          ))}
          {sources.length === 0 ? <p className="ds-cfg-empty">{t('settings.import.none')}</p> : null}
        </div>
      ) : (
        <div className="ds-cfg-import-confirm">
          <div className="ds-cfg-import-confirm__head">
            <strong>{t('settings.import.confirmTitle', { count: pending.count })}</strong>
            <span>{t('settings.import.confirmHint')}</span>
          </div>
          <ul className="ds-cfg-import-items">
            {pending.items.map((item) => (
              <li key={item.id}>
                <span className="ds-cfg-chip ds-cfg-chip--mono">{item.id}</span>
                <span>{item.command} {item.args.join(' ')}</span>
              </li>
            ))}
          </ul>
          <div className="ds-cfg-import-confirm__acts">
            <button type="button" className="ds-cfg-btn" onClick={() => setPendingId(null)}>
              {t('common.cancel')}
            </button>
            <button
              type="button"
              className="ds-cfg-btn ds-cfg-btn--primary"
              disabled={busy !== null}
              onClick={() => onApply(pending.id, pending.items.map((item) => item.id))}
            >
              {busy === pending.id ? t('settings.import.importing') : t('settings.import.confirm')}
            </button>
          </div>
        </div>
      )}
    </section>
  )
}

export default function ModelsTab(): JSX.Element {
  const t = useT()
  const [providers, setProviders] = useState<ProviderRecord[] | null>(null)
  const [tests, setTests] = useState<Record<string, ProviderTestResult | null>>({})
  const [testingId, setTestingId] = useState<string | null>(null)
  const [togglingId, setTogglingId] = useState<string | null>(null)
  const [keyBusyId, setKeyBusyId] = useState<string | null>(null)
  const [deletingId, setDeletingId] = useState<string | null>(null)
  const [modelsBusyId, setModelsBusyId] = useState<string | null>(null)
  const [error, setError] = useState<UiError | null>(null)
  const [sources, setSources] = useState<ImportSource[]>([])
  const [importError, setImportError] = useState<UiError | null>(null)
  const [importBusy, setImportBusy] = useState<string | null>(null)
  const [importNotice, setImportNotice] = useState<string | null>(null)
  const [presets, setPresets] = useState<ProviderPresetRecord[] | null>(null)
  const [presetOpen, setPresetOpen] = useState(false)
  const [importOpen, setImportOpen] = useState(false)
  const [presetError, setPresetError] = useState<UiError | null>(null)
  const [presetBusyId, setPresetBusyId] = useState<string | null>(null)
  const [presetNotice, setPresetNotice] = useState<string | null>(null)

  const loadProviders = useCallback(async (): Promise<void> => {
    setError(null)
    try {
      setProviders(await fetchProviders())
    } catch (caught) {
      setProviders([])
      setError(toUiError(caught))
    }
  }, [])

  const loadPresets = useCallback(async (): Promise<void> => {
    setPresetError(null)
    try {
      const catalog = await fetchProviderPresets()
      setPresets(catalog.presets)
    } catch (caught) {
      setPresets([])
      setPresetError(toUiError(caught))
    }
  }, [])

  const loadSources = useCallback(async (): Promise<void> => {
    setImportError(null)
    try {
      setSources(await fetchImportSources())
    } catch (caught) {
      setImportError(toUiError(caught))
    }
  }, [])

  useEffect(() => {
    void loadProviders()
    void loadPresets()
    void loadSources()
  }, [loadProviders, loadPresets, loadSources])

  // 保存成功的结论只留 6 秒，随后自动收起；新提示会重置计时。
  useEffect(() => {
    if (presetNotice === null) {
      return undefined
    }
    return scheduleNoticeClear(() => {
      setPresetNotice(null)
    })
  }, [presetNotice])

  const handleTest = async (provider: ProviderRecord): Promise<void> => {
    setTestingId(provider.id)
    try {
      const result = await testProvider(provider.id)
      setTests((current) => ({ ...current, [provider.id]: result }))
    } catch (caught) {
      const ui = toUiError(caught)
      setTests((current) => ({
        ...current,
        [provider.id]: {
          ok: false,
          provider_id: provider.id,
          model: provider.default_model,
          latency_ms: 0,
          status_code: ui.status || null,
          error_code: ui.code,
          message: ui.message,
        },
      }))
    } finally {
      setTestingId(null)
    }
  }

  const handleToggle = async (provider: ProviderRecord, next: boolean): Promise<void> => {
    setTogglingId(provider.id)
    try {
      const updated = await updateProvider(provider, next)
      setProviders((current) =>
        current === null ? current : current.map((item) => (item.id === updated.id ? updated : item))
      )
    } catch (caught) {
      setError(toUiError(caught))
    } finally {
      setTogglingId(null)
    }
  }

  const handleSaveKey = async (provider: ProviderRecord, apiKey: string): Promise<void> => {
    if (!apiKey) {
      return
    }
    setKeyBusyId(provider.id)
    setError(null)
    try {
      const updated = await saveProviderKey(provider, apiKey)
      setProviders((current) =>
        current === null ? current : current.map((item) => (item.id === updated.id ? updated : item))
      )
      setTests((current) => ({ ...current, [updated.id]: null }))
    } catch (caught) {
      setError(toUiError(caught))
    } finally {
      setKeyBusyId(null)
    }
  }

  const handleDelete = async (provider: ProviderRecord): Promise<void> => {
    setDeletingId(provider.id)
    setError(null)
    try {
      await deleteProvider(provider.id)
      setProviders((current) => (current === null ? current : current.filter((item) => item.id !== provider.id)))
      setTests((current) => {
        const next = { ...current }
        delete next[provider.id]
        return next
      })
    } catch (caught) {
      setError(toUiError(caught))
    } finally {
      setDeletingId(null)
    }
  }

  const handleClearKey = async (provider: ProviderRecord): Promise<void> => {
    setKeyBusyId(provider.id)
    setError(null)
    try {
      await clearProviderKey(provider.id)
      setProviders((current) =>
        current === null
          ? current
          : current.map((item) => (item.id === provider.id ? { ...item, has_key: false } : item))
      )
      setTests((current) => ({ ...current, [provider.id]: null }))
    } catch (caught) {
      setError(toUiError(caught))
    } finally {
      setKeyBusyId(null)
    }
  }

  const handleLoadModels = async (provider: ProviderRecord): Promise<void> => {
    setModelsBusyId(provider.id)
    setError(null)
    try {
      const models = await fetchProviderModels(provider.id)
      if (models.length === 0) {
        setError({ code: 'MODELS_EMPTY', message: t('settings.provider.loadModelsEmpty') } as UiError)
        return
      }
      const updated = await saveProviderModels(provider, models)
      setProviders((current) =>
        current === null ? current : current.map((item) => (item.id === updated.id ? updated : item))
      )
    } catch (caught) {
      setError(toUiError(caught))
    } finally {
      setModelsBusyId(null)
    }
  }

  const handleSavePreset = async (
    preset: ProviderPresetRecord,
    draft: PresetDraft,
    apiKey: string
  ): Promise<void> => {
    setPresetBusyId(preset.id)
    setPresetError(null)
    setPresetNotice(null)
    try {
      const created: PresetCreateResult = await createProviderFromPreset({
        preset_id: preset.id,
        api_key: preset.local ? undefined : apiKey.trim(),
        base_url: draft.base_url.trim(),
        model: draft.model.trim(),
        name: preset.group === 'custom' ? draft.name.trim() : undefined,
        protocol: preset.group === 'custom' ? draft.protocol : undefined,
      })
      setProviders((current) => mergeProvider(current ?? [], created.provider))
      setTests((current) => ({ ...current, [created.provider.id]: created.test }))
      setPresetNotice(t('settings.preset.addedNotice', { name: created.provider.name }))
    } catch (caught) {
      // 401 / 400 / 404 一律原样展示后端 detail.code / message，不做乐观成功。
      setPresetNotice(null)
      setPresetError(toUiError(caught))
    } finally {
      setPresetBusyId(null)
    }
  }

  const handleImport = async (sourceId: string, itemIds: string[]): Promise<void> => {
    setImportBusy(sourceId)
    setImportError(null)
    try {
      const count = await applyImport(sourceId, itemIds)
      setImportNotice(t('settings.import.imported', { count }))
      await loadSources()
    } catch (caught) {
      setImportNotice(null)
      setImportError(toUiError(caught))
    } finally {
      setImportBusy(null)
    }
  }

  const list = providers ?? []
  return (
    <div className="ds-cfg-page ds-cfg-page--models" data-pane="providers">
      <ProviderToolRow
        count={list.length}
        presetOpen={presetOpen}
        importOpen={importOpen}
        onTogglePresets={() => setPresetOpen((current) => !current)}
        onToggleImport={() => setImportOpen((current) => !current)}
        onRefresh={() => void loadProviders()}
      />

      {presetOpen ? (
        <section className="ds-cfg-sec ds-cfg-sec--presets" aria-label={t('settings.preset.title')}>
          {presets === null ? (
            <p className="ds-cfg-empty">{t('common.loading')}</p>
          ) : (
            <PresetPanel
              presets={presets}
              providers={list}
              busyId={presetBusyId}
              error={presetError}
              notice={presetNotice}
              onSave={(preset, draft, apiKey) => void handleSavePreset(preset, draft, apiKey)}
            />
          )}
        </section>
      ) : null}

      <section
        className="ds-cfg-sec ds-cfg-sec--grow ds-cfg-sec--providers"
        aria-label={t('settings.provider.title')}
      >
        <ErrorBanner error={error} />
        <ProviderTable
          providers={list}
          tests={tests}
          testingId={testingId}
          togglingId={togglingId}
          onTest={(provider) => void handleTest(provider)}
          onToggle={(provider, next) => void handleToggle(provider, next)}
          onSetDefault={() => undefined}
          onSaveKey={(provider, apiKey) => void handleSaveKey(provider, apiKey)}
          onDelete={(provider) => void handleDelete(provider)}
          onClearKey={(provider) => void handleClearKey(provider)}
          onLoadModels={(provider) => void handleLoadModels(provider)}
          keyBusyId={keyBusyId}
          deletingId={deletingId}
          modelsBusyId={modelsBusyId}
        />
      </section>

      <ConnectionTestPanel
        providers={list}
        tests={tests}
        testingId={testingId}
        onTest={(provider) => void handleTest(provider)}
      />

      {importOpen ? (
        <ImportPanel
          sources={sources}
          busy={importBusy}
          notice={importNotice}
          error={importError}
          onRefresh={() => void loadSources()}
          onApply={(sourceId, itemIds) => void handleImport(sourceId, itemIds)}
        />
      ) : null}
    </div>
  )
}
