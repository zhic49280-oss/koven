import { useEffect, useMemo, useRef, useState } from 'react'
import type { JSX, MouseEvent } from 'react'
import { refreshModelCatalog, type ProviderSummary } from '@/api/chat'
import {
  fetchProviderModels as fetchProviderModelsFromSettings,
  fetchProviders as fetchProviderRecords,
  saveProviderModels,
  type ProviderRecord,
} from '@/api/settings'
import { useT } from '@/i18n'
import { buildModelGroups, type ModelGroup, type ModelOption } from '@/lib/chat/modelPicker'
import {
  composerModelStore,
  favoriteModelKey,
  useComposerModel,
} from '@/stores/composerModelStore'
import { KvIcon, ProviderLogo } from '@/ui/assets'
import {
  Button,
  Checkbox,
  Modal,
  SearchInput,
  Select,
  useToast,
} from '@/ui/primitives'

export interface ModelPickerPopoverProps {
  providers: readonly ProviderSummary[]
  selectedProviderId: string
  selectedModel: string
  disabled?: boolean
  onSelectModel: (providerId: string, model: string) => void
  onRefreshProviders?: () => Promise<void> | void
  onRefreshUsage?: () => Promise<void> | void
}

const NON_CHAT_MODEL_PATTERN =
  /(?:^|[-_/])(asr|tts|whisper|embedding|rerank|voiceclone|voicedesign)(?:$|[-_/])/i

function isChatCapableModel(model: string): boolean {
  return !NON_CHAT_MODEL_PATTERN.test(model)
}

export function ModelPickerPopover({
  providers,
  selectedProviderId,
  selectedModel,
  disabled = false,
  onSelectModel,
  onRefreshProviders,
  onRefreshUsage,
}: ModelPickerPopoverProps): JSX.Element {
  const t = useT()
  const { toast } = useToast()
  const modelState = useComposerModel()

  const hostRef = useRef<HTMLDivElement | null>(null)
  const searchInputRef = useRef<HTMLInputElement | null>(null)

  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [refreshing, setRefreshing] = useState(false)

  // Edit-models modal state
  const [editOpen, setEditOpen] = useState(false)
  const [editRecords, setEditRecords] = useState<ProviderRecord[]>([])
  const [editProviderId, setEditProviderId] = useState('')
  const [editSearch, setEditSearch] = useState('')
  const [editAvailable, setEditAvailable] = useState<string[]>([])
  const [editChecked, setEditChecked] = useState<Record<string, boolean>>({})
  const [editLoading, setEditLoading] = useState(false)
  const [editSaving, setEditSaving] = useState(false)

  const enabledProviders = useMemo(
    () => providers.filter((p) => p.enabled),
    [providers]
  )

  const selectedProvider = useMemo(
    () => enabledProviders.find((p) => p.id === selectedProviderId) ?? null,
    [enabledProviders, selectedProviderId]
  )

  useEffect(() => {
    if (!open) {
      return
    }
    const handlePointerDown = (event: PointerEvent): void => {
      if (hostRef.current && event.target instanceof Node && !hostRef.current.contains(event.target)) {
        setOpen(false)
      }
    }
    const handleKeyDown = (event: KeyboardEvent): void => {
      if (event.key === 'Escape') {
        event.preventDefault()
        setOpen(false)
      }
    }
    document.addEventListener('pointerdown', handlePointerDown)
    document.addEventListener('keydown', handleKeyDown)
    const timer = window.setTimeout(() => searchInputRef.current?.focus(), 0)
    return () => {
      document.removeEventListener('pointerdown', handlePointerDown)
      document.removeEventListener('keydown', handleKeyDown)
      window.clearTimeout(timer)
    }
  }, [open])

  const trimmedQuery = query.trim()

  const rawGroups = useMemo(
    () =>
      buildModelGroups({
        providers: enabledProviders,
        query,
        selected:
          selectedProviderId && selectedModel
            ? { providerId: selectedProviderId, model: selectedModel }
            : null,
        recent: modelState.recent,
      }),
    [enabledProviders, query, selectedProviderId, selectedModel, modelState.recent]
  )

  const visibleGroups = useMemo<ModelGroup[]>(() => {
    if (trimmedQuery.length > 0) {
      return rawGroups
    }
    return rawGroups
      .map((group) => {
        const filtered = group.models.filter(
          (m) =>
            isChatCapableModel(m.model) ||
            (m.providerId === selectedProviderId && m.model === selectedModel)
        )
        return filtered.length > 0 ? { ...group, models: filtered } : null
      })
      .filter((item): item is ModelGroup => item !== null)
  }, [rawGroups, trimmedQuery, selectedProviderId, selectedModel])

  const favoriteSet = useMemo(
    () => new Set(modelState.favorites),
    [modelState.favorites]
  )

  const favoriteOptions = useMemo<ModelOption[]>(() => {
    const out: ModelOption[] = []
    for (const group of visibleGroups) {
      for (const option of group.models) {
        if (favoriteSet.has(favoriteModelKey(option.providerId, option.model))) {
          out.push(option)
        }
      }
    }
    return out
  }, [visibleGroups, favoriteSet])

  const handlePick = (option: ModelOption): void => {
    composerModelStore.choose({
      providerId: option.providerId,
      providerName: option.providerName,
      model: option.model,
    })
    onSelectModel(option.providerId, option.model)
    setOpen(false)
  }

  const handleToggleFavorite = (e: MouseEvent, option: ModelOption): void => {
    e.stopPropagation()
    e.preventDefault()
    composerModelStore.toggleFavorite(favoriteModelKey(option.providerId, option.model))
  }

  const handleRefreshAll = async (): Promise<void> => {
    if (refreshing) {
      return
    }
    setRefreshing(true)
    try {
      await Promise.allSettled([
        ...enabledProviders.map((p) => fetchProviderModelsFromSettings(p.id)),
        refreshModelCatalog(),
      ])
      await onRefreshProviders?.()
      await onRefreshUsage?.()
    } catch (err) {
      toast({
        tone: 'danger',
        title: t('v5.model.refresh'),
        description: err instanceof Error ? err.message : String(err),
      })
    } finally {
      setRefreshing(false)
    }
  }

  const loadModelsForEditProvider = async (record: ProviderRecord): Promise<void> => {
    setEditSearch('')
    const enabledSet = new Set(record.models)
    const checked: Record<string, boolean> = {}
    for (const m of record.models) {
      checked[m] = true
    }
    setEditAvailable(record.models)
    setEditChecked(checked)
    setEditLoading(true)
    try {
      const fetched = await fetchProviderModelsFromSettings(record.id)
      const merged = Array.from(new Set([...record.models, ...fetched]))
      for (const m of merged) {
        if (!(m in checked)) {
          checked[m] = enabledSet.has(m)
        }
      }
      setEditAvailable(merged)
      setEditChecked({ ...checked })
    } catch {
      // Fall back to already configured models on upstream fetch failure
    } finally {
      setEditLoading(false)
    }
  }

  const handleOpenEditModal = async (): Promise<void> => {
    setOpen(false)
    setEditOpen(true)
    setEditLoading(true)
    try {
      const records = await fetchProviderRecords()
      const enabled = records.filter((r) => r.enabled)
      setEditRecords(enabled)
      const initial =
        enabled.find((r) => r.id === selectedProviderId) ?? enabled[0] ?? null
      if (initial) {
        setEditProviderId(initial.id)
        await loadModelsForEditProvider(initial)
      } else {
        setEditProviderId('')
        setEditAvailable([])
        setEditChecked({})
      }
    } catch (err) {
      toast({
        tone: 'danger',
        title: t('v5.model.editTitle'),
        description: err instanceof Error ? err.message : String(err),
      })
    } finally {
      setEditLoading(false)
    }
  }

  const activeEditRecord = useMemo(
    () => editRecords.find((r) => r.id === editProviderId) ?? null,
    [editRecords, editProviderId]
  )

  const filteredEditModels = useMemo(() => {
    const needle = editSearch.trim().toLowerCase()
    if (!needle) {
      return editAvailable
    }
    return editAvailable.filter((m) => m.toLowerCase().includes(needle))
  }, [editAvailable, editSearch])

  const handleSaveEditModal = async (): Promise<void> => {
    if (!activeEditRecord || editSaving) {
      return
    }
    const nextModels = Object.keys(editChecked).filter((m) => editChecked[m])
    setEditSaving(true)
    try {
      await saveProviderModels(activeEditRecord, nextModels)
      await onRefreshProviders?.()
      setEditOpen(false)
    } catch (err) {
      toast({
        tone: 'danger',
        title: t('v5.model.editTitle'),
        description: err instanceof Error ? err.message : String(err),
      })
    } finally {
      setEditSaving(false)
    }
  }

  const renderRow = (option: ModelOption, rowKey: string, showProviderLogo = false): JSX.Element => {
    const isSelected =
      option.providerId === selectedProviderId && option.model === selectedModel
    const starred = favoriteSet.has(favoriteModelKey(option.providerId, option.model))

    return (
      <div
        key={rowKey}
        role="option"
        aria-selected={isSelected}
        className={`ws-mp-row${isSelected ? ' is-selected' : ''}`}
      >
        <button
          type="button"
          className={`ws-mp-star${starred ? ' is-starred' : ''}`}
          aria-label={starred ? t('v5.model.starRemove') : t('v5.model.starAdd')}
          title={starred ? t('v5.model.starRemove') : t('v5.model.starAdd')}
          onClick={(e) => handleToggleFavorite(e, option)}
        >
          <KvIcon name="star" size={12} />
        </button>

        <button
          type="button"
          className="ws-mp-row__pick"
          onClick={() => handlePick(option)}
        >
          {showProviderLogo ? (
            <ProviderLogo id={option.providerId} name={option.providerName} size="sm" />
          ) : null}
          <span className="ws-mp-row__name">{option.model}</span>
          <span className="ws-mp-row__tick">
            {isSelected ? <KvIcon name="check" size={13} /> : null}
          </span>
        </button>
      </div>
    )
  }

  return (
    <>
      <div ref={hostRef} className={`ws-model-select-host${open ? ' is-open' : ''}`}>
        <button
          type="button"
          className="ws-mp-trigger"
          aria-haspopup="dialog"
          aria-expanded={open}
          disabled={disabled || enabledProviders.length === 0}
          onClick={() => {
            if (!open) {
              setQuery('')
            }
            setOpen((prev) => !prev)
          }}
        >
          {selectedProvider ? (
            <ProviderLogo id={selectedProvider.id} name={selectedProvider.name} size="sm" />
          ) : (
            <span className="ws-mp-trigger__dot" aria-hidden="true" />
          )}
          <span className="ws-mp-trigger__label">
            {selectedModel || t('v5.chat.selectModel')}
          </span>
          <KvIcon name="chevron-down" size={12} className="ws-mp-trigger__chev" />
        </button>

        {open ? (
          <div className="ws-mp-pop" role="dialog" aria-label={t('v5.chat.selectModel')}>
            <div className="ws-mp-search">
              <KvIcon name="search" size={13} />
              <input
                ref={searchInputRef}
                type="text"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder={t('v5.chat.searchModel')}
                aria-label={t('v5.chat.searchModel')}
              />
              {query ? (
                <button
                  type="button"
                  className="kv-input-action"
                  aria-label={t('v5.common.clear')}
                  onClick={() => setQuery('')}
                >
                  <KvIcon name="x" size={11} />
                </button>
              ) : null}
            </div>

            <div className="ws-mp-list" role="listbox" aria-label={t('v5.chat.selectModel')}>
              {favoriteOptions.length > 0 ? (
                <div className="ws-mp-section">
                  <div className="ws-mp-group">
                    <KvIcon name="star" size={11} />
                    <span className="ws-mp-group__name">{t('v5.model.favoritesGroup')}</span>
                  </div>
                  {favoriteOptions.map((opt) =>
                    renderRow(opt, `fav:${opt.providerId}:${opt.model}`, true)
                  )}
                </div>
              ) : null}

              {visibleGroups.length === 0 ? (
                <div className="ws-mp-empty">{t('v5.model.emptyMatch')}</div>
              ) : (
                visibleGroups.map((group) => (
                  <div key={group.key} className="ws-mp-section">
                    <div className="ws-mp-group">
                      <ProviderLogo id={group.providerId} name={group.providerName} size="sm" />
                      <span className="ws-mp-group__name">{group.providerName}</span>
                      <span className="ws-mp-src">{t(group.kindKey)}</span>
                      <span className="ws-mp-state">
                        {t(group.stateKey, { code: group.stateCode })}
                      </span>
                    </div>
                    {group.models.map((opt) =>
                      renderRow(opt, `${group.key}:${opt.model}`, false)
                    )}
                  </div>
                ))
              )}
            </div>

            <div className="ws-mp-footer">
              <button
                type="button"
                className="ws-mp-footer__btn"
                disabled={refreshing || enabledProviders.length === 0}
                onClick={() => void handleRefreshAll()}
              >
                <KvIcon name="refresh" size={12} />
                <span>{t('v5.model.refresh')}</span>
              </button>
              <button
                type="button"
                className="ws-mp-footer__btn"
                disabled={enabledProviders.length === 0}
                onClick={() => void handleOpenEditModal()}
              >
                <KvIcon name="settings" size={12} />
                <span>{t('v5.model.edit')}</span>
              </button>
            </div>
          </div>
        ) : null}
      </div>

      <Modal
        open={editOpen}
        onClose={() => setEditOpen(false)}
        title={t('v5.model.editTitle')}
        icon="cpu"
        closeLabel={t('v5.common.close')}
        footer={
          <>
            <Button variant="ghost" onClick={() => setEditOpen(false)}>
              {t('v5.common.cancel')}
            </Button>
            <Button
              variant="primary"
              disabled={!activeEditRecord || editSaving}
              onClick={() => void handleSaveEditModal()}
            >
              {t('v5.common.save')}
            </Button>
          </>
        }
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          {editRecords.length > 1 ? (
            <Select
              size="sm"
              ariaLabel={t('v5.model.selectProvider')}
              placeholder={t('v5.model.selectProvider')}
              value={editProviderId || null}
              groups={[
                {
                  options: editRecords.map((r) => ({
                    value: r.id,
                    label: r.name,
                    vendor: r.id,
                    vendorName: r.name,
                  })),
                },
              ]}
              onChange={(nextId) => {
                setEditProviderId(nextId)
                const found = editRecords.find((r) => r.id === nextId)
                if (found) {
                  void loadModelsForEditProvider(found)
                }
              }}
            />
          ) : null}

          <SearchInput
            value={editSearch}
            onValueChange={setEditSearch}
            clearLabel={t('v5.common.clear')}
            placeholder={t('v5.cfg.searchModels')}
          />

          <div className="cfg-mm-list" style={{ maxHeight: 340 }}>
            {editLoading && filteredEditModels.length === 0 ? (
              <div className="ws-mp-empty">{t('common.loading')}</div>
            ) : filteredEditModels.length === 0 ? (
              <div className="ws-mp-empty">{t('v5.model.emptyMatch')}</div>
            ) : (
              filteredEditModels.map((m) => (
                <div
                  key={m}
                  className={`cfg-mm-row${editChecked[m] ? ' is-enabled' : ''}`}
                >
                  <Checkbox
                    checked={Boolean(editChecked[m])}
                    label={<span className="cfg-mm-row__id">{m}</span>}
                    onChange={(next) =>
                      setEditChecked((prev) => ({ ...prev, [m]: next }))
                    }
                  />
                </div>
              ))
            )}
          </div>
        </div>
      </Modal>
    </>
  )
}
