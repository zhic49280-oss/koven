import { useCallback, useEffect, useMemo, useState } from 'react'
import type { JSX } from 'react'
import {
  applyImport,
  clearProviderKey,
  createProviderFromPreset,
  deleteProvider,
  discoverLocalProviders,
  fetchCliSources,
  fetchImageConfig,
  fetchImportSources,
  fetchOauthProviders,
  fetchOauthStatus,
  fetchProviderModels,
  fetchProviderPresets,
  fetchProviders,
  fetchSearchBackends,
  fetchSecretCatalog,
  fetchSecrets,
  importCliSource,
  putImageConfig,
  putSearchBackends,
  saveProviderKey,
  saveProviderModels,
  saveSecret,
  startOauth,
  testProvider,
  testSecret,
  updateProvider,
  type CliSourcesRecord,
  type ImageConfigState,
  type ImportSource,
  type OAuthProviderRecord,
  type OAuthStartRecord,
  type OAuthStatusRecord,
  type PresetCatalogRecord,
  type ProviderPresetRecord,
  type ProviderRecord,
  type SearchBackendsState,
  type SecretCatalogItem,
  type SecretStatusItem,
} from '@/api/settings'
import { useT } from '@/i18n'
import { KvIcon, ProviderLogo } from '@/ui/assets'
import {
  Badge,
  Button,
  Checkbox,
  Input,
  Modal,
  SearchInput,
  SecretInput,
  SegmentedControl,
  Select,
  type SelectGroup,
  Switch,
  useToast,
} from '@/ui/primitives'

function isLocalProvider(p: ProviderRecord): boolean {
  const idLower = p.id.toLowerCase()
  const typeLower = p.type.toLowerCase()
  return (
    typeLower === 'local' ||
    idLower.includes('lmstudio') ||
    idLower.includes('ollama') ||
    p.base_url.includes('127.0.0.1') ||
    p.base_url.includes('localhost')
  )
}

export function formatPresetHost(url: string, fallback: string): string {
  if (!url) {
    return fallback
  }
  try {
    return new URL(url).host || fallback
  } catch {
    return url.replace(/^https?:\/\//, '').split('/')[0] || fallback
  }
}

export function resolveOauthLoginUrl(
  rec: Pick<OAuthStartRecord, 'verification_uri_complete' | 'verification_uri' | 'authorization_url'>
): string {
  return rec.verification_uri_complete || rec.verification_uri || rec.authorization_url || ''
}

export function openOauthLoginWindow(rec: OAuthStartRecord): string {
  const loginUrl = resolveOauthLoginUrl(rec)
  if (loginUrl && !rec.browser_opened && typeof window !== 'undefined') {
    window.open(loginUrl, '_blank', 'noopener,noreferrer')
  }
  return loginUrl
}

function isOauthSuccess(rec: OAuthStatusRecord): boolean {
  return rec.state === 'authorized' || rec.state === 'completed' || Boolean(rec.provider_ready)
}

function isOauthFailure(rec: OAuthStatusRecord): boolean {
  return rec.state === 'expired' || rec.state === 'denied' || rec.state === 'error'
}

export interface OauthSessionBannerProps {
  session: OAuthStartRecord
  onCopyCode: (code: string) => void
  onOpenBrowser: (url: string) => void
  onDismiss: () => void
}

export function OauthSessionBanner({
  session,
  onCopyCode,
  onOpenBrowser,
  onDismiss,
}: OauthSessionBannerProps): JSX.Element {
  const t = useT()
  const loginUrl = resolveOauthLoginUrl(session)
  const ok = isOauthSuccess(session)
  const failed = isOauthFailure(session)
  const tone = ok ? 'ok' : failed ? 'danger' : 'info'
  const statusText = ok
    ? t('v5.cfg.oauthAuthorized')
    : failed
      ? session.message || session.reason || t('v5.cfg.oauthFailed')
      : t('v5.cfg.oauthPending')

  return (
    <div
      style={{
        display: 'flex',
        flexDirection: 'column',
        gap: 6,
        padding: '8px 12px 10px',
        background: 'var(--surface)',
        borderTop: '1px solid var(--border-subtle)',
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <Badge tone={tone}>{statusText}</Badge>
          {session.user_code ? (
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 'var(--text-sm)' }}>
              <span className="kv-muted">{t('v5.cfg.oauthCodeLabel')}</span>
              <code
                className="kv-mono"
                style={{
                  fontWeight: 600,
                  padding: '1px 6px',
                  borderRadius: 'var(--r-xs)',
                  background: 'var(--bg-elevated)',
                  border: '1px solid var(--border-strong)',
                  color: 'var(--fg)',
                }}
              >
                {session.user_code}
              </code>
              <Button size="xs" variant="secondary" onClick={() => onCopyCode(session.user_code!)}>
                <KvIcon name="copy" size={12} />
                <span>{t('v5.cfg.oauthCopyCode')}</span>
              </Button>
            </span>
          ) : null}
        </div>
        <Button
          size="xs"
          variant="ghost"
          aria-label={t('v5.common.close')}
          onClick={onDismiss}
        >
          <KvIcon name="x" size={12} />
        </Button>
      </div>
      {loginUrl ? (
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
          <a
            href={loginUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="kv-mono"
            style={{
              fontSize: 'var(--text-xs)',
              color: 'var(--accent-text)',
              wordBreak: 'break-all',
              textDecoration: 'underline',
            }}
          >
            {loginUrl}
          </a>
          <Button size="xs" variant="secondary" onClick={() => onOpenBrowser(loginUrl)}>
            <KvIcon name="export" size={12} />
            <span>{t('v5.cfg.oauthOpenBrowser')}</span>
          </Button>
        </div>
      ) : null}
    </div>
  )
}

export type ComputeTab = 'apikey' | 'login' | 'tools'

export interface ComputeProvidersPageProps {
  initialTab?: ComputeTab
}

export function ComputeProvidersPage({
  initialTab = 'apikey',
}: ComputeProvidersPageProps = {}): JSX.Element {
  const t = useT()
  const { toast } = useToast()

  const [activeTab, setActiveTab] = useState<ComputeTab>(initialTab)
  const [providers, setProviders] = useState<ProviderRecord[]>([])
  const [presetCatalog, setPresetCatalog] = useState<PresetCatalogRecord>({ groups: [], presets: [] })
  const [oauthProviders, setOauthProviders] = useState<OAuthProviderRecord[]>([])
  const [cliSources, setCliSources] = useState<CliSourcesRecord | null>(null)
  const [importSources, setImportSources] = useState<ImportSource[]>([])
  const [searchState, setSearchState] = useState<SearchBackendsState | null>(null)
  const [imageState, setImageState] = useState<ImageConfigState | null>(null)
  const [secretCatalog, setSecretCatalog] = useState<SecretCatalogItem[]>([])
  const [secretStatuses, setSecretStatuses] = useState<SecretStatusItem[]>([])

  const [selectedPresetId, setSelectedPresetId] = useState<string | null>(null)
  const [addPresetTarget, setAddPresetTarget] = useState<ProviderPresetRecord | null>(null)
  const [presetApiKey, setPresetApiKey] = useState('')
  const [presetBaseUrl, setPresetBaseUrl] = useState('')
  const [presetModel, setPresetModel] = useState('')
  const [presetName, setPresetName] = useState('')
  const [presetProtocol, setPresetProtocol] = useState('openai_compatible')
  const [keyDrafts, setKeyDrafts] = useState<Record<string, string>>({})
  const [editingKeyId, setEditingKeyId] = useState<string | null>(null)
  const [secretDrafts, setSecretDrafts] = useState<Record<string, string>>({})
  const [oauthRiskAck, setOauthRiskAck] = useState(false)
  const [activeOauth, setActiveOauth] = useState<Record<string, OAuthStartRecord>>({})
  const [modelsModalProvider, setModelsModalProvider] = useState<ProviderRecord | null>(null)
  const [modelsFetchError, setModelsFetchError] = useState<string | null>(null)
  const [availableModels, setAvailableModels] = useState<string[]>([])
  const [checkedModels, setCheckedModels] = useState<Record<string, boolean>>({})
  const [modelSearch, setModelSearch] = useState('')
  const [busyId, setBusyId] = useState<string | null>(null)

  const loadAll = useCallback(async () => {
    try {
      const [prov, pres, oauth, cli, imp, srch, img, scCat, scStat] = await Promise.all([
        fetchProviders(),
        fetchProviderPresets(),
        fetchOauthProviders().catch(() => []),
        fetchCliSources().catch(() => null),
        fetchImportSources().catch(() => []),
        fetchSearchBackends().catch(() => null),
        fetchImageConfig().catch(() => null),
        fetchSecretCatalog().catch(() => []),
        fetchSecrets().catch(() => []),
      ])
      setProviders(prov)
      setPresetCatalog(pres)
      setOauthProviders(oauth)
      setCliSources(cli)
      setImportSources(imp)
      setSearchState(srch)
      setImageState(img)
      setSecretCatalog(scCat)
      setSecretStatuses(scStat)
    } catch (err) {
      toast({
        tone: 'danger',
        title: t('v5.cfg.tabCompute'),
        description: err instanceof Error ? err.message : String(err),
      })
    }
  }, [toast, t])

  useEffect(() => {
    void loadAll()
  }, [loadAll])

  useEffect(() => {
    const pendingEntries = Object.entries(activeOauth).filter(
      ([, st]) => st.state === 'pending' && !st.provider_ready
    )
    if (pendingEntries.length === 0) {
      return
    }
    const minIntervalSec = pendingEntries.reduce((min, [, st]) => {
      const iv = st.interval && st.interval > 0 ? st.interval : 5
      return Math.min(min, iv)
    }, 5)
    const timer = window.setTimeout(() => {
      void Promise.all(
        pendingEntries.map(async ([provider, prev]) => {
          try {
            const next = await fetchOauthStatus(provider)
            return [provider, prev, next] as const
          } catch {
            return null
          }
        })
      ).then((results) => {
        let shouldReload = false
        setActiveOauth((prevMap) => {
          const nextMap = { ...prevMap }
          for (const item of results) {
            if (!item) {
              continue
            }
            const [provider, prev, next] = item
            const merged: OAuthStartRecord = {
              ...prev,
              ...next,
              user_code: next.user_code || prev.user_code,
              verification_uri: next.verification_uri || prev.verification_uri,
              verification_uri_complete: next.verification_uri_complete || prev.verification_uri_complete,
            }
            nextMap[provider] = merged
            if (isOauthSuccess(merged) && !isOauthSuccess(prev)) {
              shouldReload = true
              toast({
                tone: 'ok',
                title: merged.label,
                description: t('v5.cfg.oauthAuthorized'),
              })
            } else if (isOauthFailure(merged) && !isOauthFailure(prev)) {
              toast({
                tone: 'danger',
                title: merged.label,
                description: merged.message || merged.reason || t('v5.cfg.oauthFailed'),
              })
            }
          }
          return nextMap
        })
        if (shouldReload) {
          void loadAll()
        }
      })
    }, Math.max(3, minIntervalSec) * 1000)
    return () => window.clearTimeout(timer)
  }, [activeOauth, loadAll, t, toast])

  const localPresets = useMemo(
    () => presetCatalog.presets.filter((p) => p.local),
    [presetCatalog.presets]
  )
  const presetGroups = useMemo<SelectGroup[]>(() => {
    if (presetCatalog.presets.length === 0) {
      return []
    }
    return [
      {
        label: t('v5.cfg.addPreset'),
        options: presetCatalog.presets.map((p) => ({
          value: p.id,
          label: p.name,
          meta: formatPresetHost(p.base_url, p.group),
          vendor: p.id,
          vendorName: p.name,
          keywords: `${p.name} ${p.id} ${p.group} ${p.base_url}`,
        })),
      },
    ]
  }, [presetCatalog.presets, t])

  const openAddPresetModal = (presetId: string): void => {
    const preset = presetCatalog.presets.find((p) => p.id === presetId)
    if (!preset) {
      return
    }
    setAddPresetTarget(preset)
    setPresetApiKey('')
    setPresetBaseUrl(preset.base_url)
    setPresetModel(preset.models[0] ?? '')
    setPresetName(preset.id === 'custom' ? '' : preset.name)
    setPresetProtocol(preset.protocol || 'openai_compatible')
  }

  const openCustomApiModal = (): void => {
    const customPreset: ProviderPresetRecord = presetCatalog.presets.find((p) => p.id === 'custom') ?? {
      id: 'custom',
      name: t('v5.cfg.addCustomApi'),
      group: 'custom',
      protocol: 'openai_compatible',
      base_url: '',
      models: [],
      api_key_prefix: '',
      docs_url: '',
      key_label: 'API Key',
      local: false,
      notes: '',
      requires_url: true,
      key_header: '',
      variants: [],
    }
    setAddPresetTarget(customPreset)
    setPresetApiKey('')
    setPresetBaseUrl(customPreset.base_url)
    setPresetModel(customPreset.models[0] ?? '')
    setPresetName('')
    setPresetProtocol(customPreset.protocol || 'openai_compatible')
  }

  const handleConfirmAddPreset = async (): Promise<void> => {
    if (!addPresetTarget) {
      return
    }
    setBusyId(addPresetTarget.id)
    try {
      const res = await createProviderFromPreset({
        preset_id: addPresetTarget.id,
        api_key: presetApiKey.trim() || undefined,
        base_url: presetBaseUrl.trim() || undefined,
        model: presetModel.trim() || undefined,
        name: presetName.trim() || undefined,
        protocol: addPresetTarget.id === 'custom' ? presetProtocol : undefined,
      })
      toast({
        tone: res.test.ok ? 'ok' : 'neutral',
        title: res.provider.name,
        description: res.test.message || res.provider.base_url,
      })
      setAddPresetTarget(null)
      await loadAll()
    } catch (err) {
      toast({
        tone: 'danger',
        title: addPresetTarget.name,
        description: err instanceof Error ? err.message : String(err),
      })
    } finally {
      setBusyId(null)
    }
  }

  const handleAddPreset = async (presetId: string): Promise<void> => {
    setBusyId(presetId)
    try {
      const res = await createProviderFromPreset({ preset_id: presetId })
      toast({
        tone: res.test.ok ? 'ok' : 'neutral',
        title: res.provider.name,
        description: res.test.message || res.provider.base_url,
      })
      await loadAll()
    } catch (err) {
      toast({
        tone: 'danger',
        title: presetId,
        description: err instanceof Error ? err.message : String(err),
      })
    } finally {
      setBusyId(null)
    }
  }

  const handleScanLocal = async (): Promise<void> => {
    setBusyId('scan-local')
    try {
      const discovered = await discoverLocalProviders()
      toast({
        tone: discovered.length > 0 ? 'ok' : 'neutral',
        title: t('v5.cfg.tierLocal'),
        description:
          discovered.length > 0
            ? t('v5.cfg.scanLocalDone', { count: discovered.length })
            : t('v5.cfg.scanLocalNone'),
      })
      await loadAll()
    } catch (err) {
      toast({
        tone: 'danger',
        title: t('v5.cfg.tierLocal'),
        description: err instanceof Error ? err.message : String(err),
      })
    } finally {
      setBusyId(null)
    }
  }

  const handleOpenModelsModal = async (provider: ProviderRecord): Promise<void> => {
    setModelsModalProvider(provider)
    setModelsFetchError(null)
    setModelSearch('')
    const enabledSet = new Set(provider.models)
    const initialChecked: Record<string, boolean> = {}
    for (const m of provider.models) {
      initialChecked[m] = true
    }
    setCheckedModels(initialChecked)
    setAvailableModels(provider.models)
    try {
      const fetched = await fetchProviderModels(provider.id)
      const merged = Array.from(new Set([...provider.models, ...fetched]))
      setAvailableModels(merged)
      for (const m of merged) {
        if (!(m in initialChecked)) {
          initialChecked[m] = enabledSet.has(m)
        }
      }
      setCheckedModels({ ...initialChecked })
    } catch (err) {
      setModelsFetchError(err instanceof Error ? err.message : String(err))
    }
  }

  const handleSaveModels = async (): Promise<void> => {
    if (!modelsModalProvider) {
      return
    }
    const nextModels = Object.keys(checkedModels).filter((m) => checkedModels[m])
    setBusyId(modelsModalProvider.id)
    try {
      await saveProviderModels(modelsModalProvider, nextModels)
      setModelsModalProvider(null)
      await loadAll()
    } catch (err) {
      toast({
        tone: 'danger',
        title: t('v5.cfg.manageModels'),
        description: err instanceof Error ? err.message : String(err),
      })
    } finally {
      setBusyId(null)
    }
  }

  const renderProviderRow = (provider: ProviderRecord): JSX.Element => {
    const isLocal = isLocalProvider(provider)
    const isEditingKey = editingKeyId === provider.id
    const showKeyEditor = isEditingKey || (!provider.has_key && !isLocal)
    const draft = keyDrafts[provider.id] ?? ''
    const isTesting = busyId === `test-${provider.id}`
    return (
      <div key={provider.id} className="kv-config-row" style={{ flexWrap: 'wrap', gap: 10 }}>
        <div
          className="kv-config-row__info"
          style={{ display: 'flex', alignItems: 'center', gap: 10, minWidth: 220 }}
        >
          <ProviderLogo id={provider.id} name={provider.name} size="md" />
          <div style={{ minWidth: 0 }}>
            <div className="kv-config-row__label" style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
              <span>{provider.name}</span>
              {isLocal ? <Badge tone="neutral">{t('v5.cfg.localTag')}</Badge> : null}
              {provider.has_key ? <Badge tone="ok">{t('v5.cfg.keyConfigured')}</Badge> : null}
              <Badge tone={provider.enabled ? 'ok' : 'neutral'}>
                {t('v5.cfg.modelsCount', { count: provider.models.length })}
              </Badge>
              {provider.last_test ? (
                <Badge tone={provider.last_test.ok ? 'ok' : 'warn'}>
                  {provider.last_test.ok ? `${provider.last_test.latency_ms}ms` : provider.last_test.code}
                </Badge>
              ) : null}
            </div>
            <div className="kv-config-row__desc kv-mono">{provider.base_url}</div>
          </div>
        </div>

        <div className="kv-config-row__ctrl" style={{ flexWrap: 'wrap' }}>
          {showKeyEditor ? (
            <>
              <div style={{ width: 224 }}>
                <SecretInput
                  size="sm"
                  value={draft}
                  revealLabel={t('v5.common.showSecret')}
                  hideLabel={t('v5.common.hideSecret')}
                  onChange={(e) =>
                    setKeyDrafts((prev) => ({ ...prev, [provider.id]: e.target.value }))
                  }
                  placeholder={
                    provider.has_key
                      ? t('v5.cfg.newKeyPlaceholder')
                      : isLocal
                        ? t('v5.cfg.optionalKeyPlaceholder')
                        : t('v5.cfg.apiKeyPlaceholder')
                  }
                />
              </div>
              <Button
                size="sm"
                variant="secondary"
                disabled={!draft.trim() || busyId === provider.id}
                onClick={async () => {
                  await saveProviderKey(provider, draft)
                  setKeyDrafts((prev) => ({ ...prev, [provider.id]: '' }))
                  setEditingKeyId(null)
                  await loadAll()
                }}
              >
                {t('v5.cfg.saveKey')}
              </Button>
              {isEditingKey ? (
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => {
                    setEditingKeyId(null)
                    setKeyDrafts((prev) => ({ ...prev, [provider.id]: '' }))
                  }}
                >
                  {t('v5.common.cancel')}
                </Button>
              ) : null}
            </>
          ) : provider.has_key ? (
            <>
              <Button
                size="sm"
                variant="secondary"
                onClick={() => {
                  setEditingKeyId(provider.id)
                  setKeyDrafts((prev) => ({ ...prev, [provider.id]: '' }))
                }}
              >
                {t('v5.cfg.replaceKey')}
              </Button>
              <Button
                size="sm"
                variant="ghost"
                onClick={async () => {
                  await clearProviderKey(provider.id)
                  await loadAll()
                }}
              >
                {t('v5.cfg.clearKey')}
              </Button>
            </>
          ) : (
            <Button
              size="sm"
              variant="ghost"
              onClick={() => {
                setEditingKeyId(provider.id)
                setKeyDrafts((prev) => ({ ...prev, [provider.id]: '' }))
              }}
            >
              {t('v5.cfg.setKey')}
            </Button>
          )}

          <Button
            size="sm"
            variant="secondary"
            disabled={isTesting}
            onClick={async () => {
              setBusyId(`test-${provider.id}`)
              try {
                const res = await testProvider(provider.id)
                toast({
                  tone: res.ok ? 'ok' : 'danger',
                  title: provider.name,
                  description: res.message,
                })
                await loadAll()
              } finally {
                setBusyId(null)
              }
            }}
          >
            {t('v5.cfg.testConn')}
          </Button>
          <Button
            size="xs"
            variant="secondary"
            onClick={() => void handleOpenModelsModal(provider)}
          >
            {t('v5.cfg.manageModels')}
          </Button>
          <Switch
            checked={provider.enabled}
            onChange={async (next) => {
              await updateProvider(provider, next)
              await loadAll()
            }}
          />
          <Button
            size="xs"
            variant="ghost"
            iconOnly
            aria-label={t('common.delete')}
            onClick={async () => {
              await deleteProvider(provider.id)
              await loadAll()
            }}
          >
            <KvIcon name="trash" size={12} />
          </Button>
        </div>
      </div>
    )
  }

  const filteredModalModels = useMemo(() => {
    const q = modelSearch.trim().toLowerCase()
    return q ? availableModels.filter((m) => m.toLowerCase().includes(q)) : availableModels
  }, [availableModels, modelSearch])

  const searchOptionGroups = useMemo<SelectGroup[]>(() => {
    if (!searchState) {
      return []
    }
    return [
      {
        options: searchState.search.options.map((opt) => ({
          value: opt.id,
          label: opt.label,
          meta: opt.reason || opt.channel,
          disabled: !opt.available,
        })),
      },
    ]
  }, [searchState])

  const extractOptionGroups = useMemo<SelectGroup[]>(() => {
    if (!searchState) {
      return []
    }
    return [
      {
        options: searchState.extract.options.map((opt) => ({
          value: opt.id,
          label: opt.label,
          meta: opt.reason || opt.channel,
          disabled: !opt.available,
        })),
      },
    ]
  }, [searchState])

  const supportedOauth = useMemo(
    () => oauthProviders.filter((oa) => oa.supported),
    [oauthProviders]
  )
  const detectedCliSources = useMemo(
    () => cliSources?.sources.filter((src) => src.detected && src.supported) ?? [],
    [cliSources]
  )
  const detectedImports = useMemo(
    () => importSources.filter((s) => s.detected && s.items.length > 0),
    [importSources]
  )
  const toolSecrets = useMemo(
    () => secretCatalog.filter((item) => item.category !== 'model'),
    [secretCatalog]
  )

  const imageModelGroups = useMemo<SelectGroup[]>(() => {
    if (!imageState) {
      return []
    }
    return [
      {
        options: imageState.models.map((m) => ({
          value: m.id,
          label: m.label,
          meta: m.backend,
        })),
      },
    ]
  }, [imageState])

  return (
    <div className="cfg-container">
      <div className="cfg-intro">
        <div>
          <h1 className="cfg-intro__h1">{t('v5.cfg.tabCompute')}</h1>
          <p className="cfg-intro__desc">{t('v5.cfg.computeDesc')}</p>
        </div>
      </div>

      <div style={{ display: 'flex', justifyContent: 'flex-start' }}>
        <SegmentedControl<ComputeTab>
          size="sm"
          ariaLabel={t('v5.cfg.tabCompute')}
          value={activeTab}
          onChange={setActiveTab}
          options={[
            { value: 'apikey', label: t('v5.cfg.subTabApiKeys'), icon: 'globe' },
            { value: 'login', label: t('v5.cfg.subTabLogin'), icon: 'key' },
            { value: 'tools', label: t('v5.cfg.subTabTools'), icon: 'search' },
          ]}
        />
      </div>

      {activeTab === 'apikey' ? (
        <div className="kv-section-block">
          <div className="kv-section-block__head" style={{ flexWrap: 'wrap', gap: 8 }}>
            <div className="kv-section-block__title">
              <KvIcon name="globe" size={14} />
              <span>{t('v5.cfg.providersUnifiedTitle')}</span>
            </div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
              {presetGroups.length > 0 ? (
                <>
                  <div style={{ minWidth: 220 }}>
                    <Select
                      size="sm"
                      searchable
                      searchPlaceholder={t('v5.common.searchOptions')}
                      groups={presetGroups}
                      value={selectedPresetId}
                      onChange={setSelectedPresetId}
                      placeholder={t('v5.cfg.addPreset')}
                    />
                  </div>
                  <Button
                    size="sm"
                    variant="primary"
                    disabled={!selectedPresetId || busyId !== null}
                    onClick={() => {
                      if (selectedPresetId) {
                        openAddPresetModal(selectedPresetId)
                      }
                    }}
                  >
                    {t('v5.cfg.addPreset')}
                  </Button>
                </>
              ) : null}
              <Button
                size="sm"
                variant="secondary"
                disabled={busyId !== null}
                onClick={openCustomApiModal}
              >
                <KvIcon name="plus" size={12} />
                <span>{t('v5.cfg.addCustomApi')}</span>
              </Button>
              <Button
                size="sm"
                variant="secondary"
                disabled={busyId !== null}
                onClick={() => void handleScanLocal()}
              >
                <KvIcon name="refresh" size={12} />
                <span>{t('v5.cfg.scanLocal')}</span>
              </Button>
            </div>
          </div>
          {localPresets.length > 0 ? (
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                flexWrap: 'wrap',
                gap: 6,
                padding: '8px 12px',
                borderBottom: '1px solid var(--border-subtle)',
                background: 'var(--bg)',
              }}
            >
              {localPresets.map((lp) => (
                <Button
                  key={lp.id}
                  size="xs"
                  variant="secondary"
                  disabled={busyId === lp.id}
                  onClick={() => void handleAddPreset(lp.id)}
                >
                  <ProviderLogo id={lp.id} name={lp.name} size="sm" />
                  <span>{lp.name}</span>
                </Button>
              ))}
            </div>
          ) : null}
          {providers.length === 0 ? (
            <div className="kv-config-row">
              <div className="kv-config-row__info" style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <ProviderLogo id="lmstudio" name="LM Studio" size="md" />
                <div className="kv-config-row__desc">
                  {t('v5.cfg.localQuickConnect')}: LM Studio / Ollama
                </div>
              </div>
            </div>
          ) : (
            providers.map((p) => renderProviderRow(p))
          )}
        </div>
      ) : null}

      {activeTab === 'login' ? (
        <>
          <div className="kv-section-block">
            <div className="kv-section-block__head">
              <div className="kv-section-block__title">
                <KvIcon name="key" size={14} />
                <span>{t('v5.cfg.oauthTitle')}</span>
              </div>
              <Checkbox
                checked={oauthRiskAck}
                label={t('v5.cfg.oauthRiskConfirm')}
                onChange={setOauthRiskAck}
              />
            </div>
            {supportedOauth.length === 0 ? (
              <div className="kv-config-row">
                <span className="kv-muted">{t('v5.cfg.oauthEmpty')}</span>
              </div>
            ) : (
              supportedOauth.map((oa) => {
                const activeSession = activeOauth[oa.provider]
                const authorized = activeSession ? isOauthSuccess(activeSession) : false
                const subtitle = authorized
                  ? t('v5.cfg.oauthAuthorized')
                  : oa.flow === 'device_code'
                    ? t('v5.cfg.oauthDeviceFlow')
                    : t('v5.cfg.oauthBrowserFlow')
                return (
                  <div key={oa.provider} style={{ borderBottom: '1px solid var(--border-subtle)' }}>
                    <div className="kv-config-row" style={{ borderBottom: 0 }}>
                      <div className="kv-config-row__info" style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                        <ProviderLogo id={oa.provider} name={oa.label} size="sm" />
                        <div>
                          <div className="kv-config-row__label">{oa.label}</div>
                          <div className="kv-config-row__desc">{subtitle}</div>
                        </div>
                      </div>
                      <Button
                        size="sm"
                        variant="secondary"
                        disabled={!oauthRiskAck || busyId === `oauth-${oa.provider}`}
                        onClick={async () => {
                          setBusyId(`oauth-${oa.provider}`)
                          try {
                            const res = await startOauth(oa.provider, oauthRiskAck)
                            const loginUrl = openOauthLoginWindow(res)
                            setActiveOauth((prev) => ({ ...prev, [oa.provider]: res }))
                            toast({
                              tone: 'info',
                              title: oa.label,
                              description: res.user_code || loginUrl || res.flow,
                            })
                          } catch (err) {
                            toast({
                              tone: 'danger',
                              title: oa.label,
                              description: err instanceof Error ? err.message : String(err),
                            })
                          } finally {
                            setBusyId(null)
                          }
                        }}
                      >
                        {t('v5.cfg.oauthStart')}
                      </Button>
                    </div>
                    {activeSession ? (
                      <OauthSessionBanner
                        session={activeSession}
                        onCopyCode={(code) => {
                          void navigator.clipboard.writeText(code).then(
                            () => toast({ tone: 'ok', title: t('v5.common.copied'), description: code }),
                            () => toast({ tone: 'info', title: code })
                          )
                        }}
                        onOpenBrowser={(url) => window.open(url, '_blank', 'noopener,noreferrer')}
                        onDismiss={() =>
                          setActiveOauth((prev) => {
                            const next = { ...prev }
                            delete next[oa.provider]
                            return next
                          })
                        }
                      />
                    ) : null}
                  </div>
                )
              })
            )}
          </div>

          {detectedCliSources.length > 0 || detectedImports.length > 0 ? (
            <div className="kv-section-block">
              <div className="kv-section-block__head">
                <div className="kv-section-block__title">
                  <KvIcon name="terminal" size={14} />
                  <span>{t('v5.cfg.importsTitle')}</span>
                </div>
              </div>
              {detectedCliSources.map((src) => (
                <div key={src.source} className="kv-config-row">
                  <div className="kv-config-row__info">
                    <div className="kv-config-row__label">{src.label}</div>
                    <div className="kv-config-row__desc">{src.how_to}</div>
                  </div>
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={!oauthRiskAck}
                    onClick={async () => {
                      await importCliSource(src.source, oauthRiskAck)
                      await loadAll()
                    }}
                  >
                    {src.action_label || t('v5.cfg.importSelected')}
                  </Button>
                </div>
              ))}
              {detectedImports.map((src) => (
                <div key={src.id} className="kv-config-row">
                  <div className="kv-config-row__info">
                    <div className="kv-config-row__label">{src.label}</div>
                    <div className="kv-config-row__desc">{src.paths.join(', ')}</div>
                  </div>
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={async () => {
                      await applyImport(
                        src.id,
                        src.items.map((i) => i.id)
                      )
                      await loadAll()
                    }}
                  >
                    {t('v5.cfg.importSelected')} ({src.items.length})
                  </Button>
                </div>
              ))}
            </div>
          ) : null}
        </>
      ) : null}

      {activeTab === 'tools' ? (
        <>
          <div className="kv-section-block">
            <div className="kv-section-block__head">
              <div className="kv-section-block__title">
                <KvIcon name="search" size={14} />
                <span>{t('v5.cfg.toolsChannelsTitle')}</span>
              </div>
            </div>
            {searchState ? (
              <>
                <div className="kv-config-row">
                  <div className="kv-config-row__info">
                    <div className="kv-config-row__label">{t('v5.cfg.searchBackend')}</div>
                  </div>
                  <div className="kv-config-row__ctrl" style={{ width: 240 }}>
                    <Select
                      size="sm"
                      groups={searchOptionGroups}
                      value={searchState.search.selected || null}
                      onChange={async (val) => {
                        const next = await putSearchBackends({ search: val })
                        setSearchState(next)
                      }}
                    />
                  </div>
                </div>
                <div className="kv-config-row">
                  <div className="kv-config-row__info">
                    <div className="kv-config-row__label">{t('v5.cfg.extractBackend')}</div>
                  </div>
                  <div className="kv-config-row__ctrl" style={{ width: 240 }}>
                    <Select
                      size="sm"
                      groups={extractOptionGroups}
                      value={searchState.extract.selected || null}
                      onChange={async (val) => {
                        const next = await putSearchBackends({ extract: val })
                        setSearchState(next)
                      }}
                    />
                  </div>
                </div>
              </>
            ) : null}
            {imageState ? (
              <div className="kv-config-row">
                <div className="kv-config-row__info">
                  <div className="kv-config-row__label">{t('v5.cfg.imageBackend')}</div>
                  {imageState.hint ? <div className="kv-config-row__desc">{imageState.hint}</div> : null}
                </div>
                <div className="kv-config-row__ctrl" style={{ width: 240 }}>
                  <Select
                    size="sm"
                    groups={imageModelGroups}
                    value={imageState.model || null}
                    onChange={async (val) => {
                      const next = await putImageConfig({ model: val })
                      setImageState(next)
                    }}
                  />
                </div>
              </div>
            ) : null}
          </div>

          <div className="kv-section-block">
            <div className="kv-section-block__head">
              <div className="kv-section-block__title">
                <KvIcon name="key" size={14} />
                <span>{t('v5.cfg.toolsSecretsTitle')}</span>
              </div>
            </div>
            {toolSecrets.map((item) => {
              const st = secretStatuses.find((s) => s.id === item.id)
              const draft = secretDrafts[item.id] ?? ''
              return (
                <div key={item.id} className="kv-config-row">
                  <div className="kv-config-row__info" style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                    <ProviderLogo id={item.id} name={item.name} size="sm" />
                    <div style={{ minWidth: 0 }}>
                      <div className="kv-config-row__label" style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                        <span>{item.name}</span>
                        <Badge tone={st?.configured ? 'ok' : 'neutral'}>
                          {st?.configured ? st.masked : item.category}
                        </Badge>
                      </div>
                      <div className="kv-config-row__desc">{item.note}</div>
                    </div>
                  </div>
                  <div className="kv-config-row__ctrl">
                    <div style={{ width: 224 }}>
                      <SecretInput
                        size="sm"
                        value={draft}
                        onChange={(e) =>
                          setSecretDrafts((prev) => ({ ...prev, [item.id]: e.target.value }))
                        }
                        placeholder={t('v5.cfg.apiKeyPlaceholder')}
                      />
                    </div>
                    <Button
                      size="sm"
                      variant="secondary"
                      disabled={!draft.trim()}
                      onClick={async () => {
                        await saveSecret(item.id, draft)
                        setSecretDrafts((prev) => ({ ...prev, [item.id]: '' }))
                        await loadAll()
                      }}
                    >
                      {t('v5.cfg.saveKey')}
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={async () => {
                        const res = await testSecret(item.id)
                        toast({
                          tone: res.ok ? 'ok' : 'danger',
                          title: item.name,
                          description: res.message || res.error_code,
                        })
                      }}
                    >
                      {t('v5.cfg.testConn')}
                    </Button>
                  </div>
                </div>
              )
            })}
          </div>
        </>
      ) : null}

      {/* Add Provider Preset Modal */}
      <Modal
        open={addPresetTarget !== null}
        onClose={() => setAddPresetTarget(null)}
        title={`${t('v5.cfg.addPresetModalTitle')} · ${addPresetTarget?.name ?? ''}`}
        icon="globe"
        closeLabel={t('v5.common.close')}
        footer={
          <>
            <Button variant="ghost" onClick={() => setAddPresetTarget(null)}>
              {t('v5.common.cancel')}
            </Button>
            <Button
              variant="primary"
              disabled={
                !addPresetTarget ||
                busyId !== null ||
                (!addPresetTarget.local && !presetApiKey.trim()) ||
                ((addPresetTarget.requires_url || addPresetTarget.id === 'custom') &&
                  !presetBaseUrl.trim()) ||
                (addPresetTarget.id === 'custom' && !presetModel.trim())
              }
              onClick={() => void handleConfirmAddPreset()}
            >
              {t('v5.cfg.addPresetConfirm')}
            </Button>
          </>
        }
      >
        {addPresetTarget ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            {addPresetTarget.notes ? (
              <div style={{ fontSize: 'var(--text-xs)', color: 'var(--fg-secondary)' }}>
                {addPresetTarget.notes}
              </div>
            ) : null}
            {addPresetTarget.id === 'custom' ? (
              <>
                <div>
                  <label style={{ display: 'block', fontSize: 'var(--text-xs)', color: 'var(--fg-secondary)', marginBottom: 6 }}>
                    {t('v5.cfg.presetNameLabel')}
                  </label>
                  <Input
                    value={presetName}
                    onChange={(e) => setPresetName(e.target.value)}
                    placeholder={addPresetTarget.name}
                  />
                </div>
                <div>
                  <label style={{ display: 'block', fontSize: 'var(--text-xs)', color: 'var(--fg-secondary)', marginBottom: 6 }}>
                    {t('v5.cfg.presetProtocolLabel')}
                  </label>
                  <Select
                    size="sm"
                    value={presetProtocol}
                    onChange={setPresetProtocol}
                    groups={[
                      {
                        options: [
                          { value: 'openai_compatible', label: t('v5.cfg.protocolOpenAi') },
                          { value: 'anthropic', label: t('v5.cfg.protocolAnthropic') },
                          { value: 'gemini', label: t('v5.cfg.protocolGemini') },
                        ],
                      },
                    ]}
                  />
                </div>
              </>
            ) : null}
            <div>
              <label style={{ display: 'block', fontSize: 'var(--text-xs)', color: 'var(--fg-secondary)', marginBottom: 6 }}>
                {t('v5.cfg.baseUrl')}
              </label>
              <Input
                mono
                value={presetBaseUrl}
                onChange={(e) => setPresetBaseUrl(e.target.value)}
                placeholder={addPresetTarget.base_url || 'https://api.example.com/v1'}
              />
            </div>
            {addPresetTarget.requires_url || addPresetTarget.id === 'custom' || addPresetTarget.models.length === 0 ? (
              <div>
                <label style={{ display: 'block', fontSize: 'var(--text-xs)', color: 'var(--fg-secondary)', marginBottom: 6 }}>
                  {t('v5.cfg.presetModelLabel')}
                </label>
                <Input
                  mono
                  value={presetModel}
                  onChange={(e) => setPresetModel(e.target.value)}
                  placeholder={t('v5.cfg.presetModelPlaceholder')}
                />
              </div>
            ) : null}
            <div>
              <label style={{ display: 'block', fontSize: 'var(--text-xs)', color: 'var(--fg-secondary)', marginBottom: 6 }}>
                {addPresetTarget.key_label || 'API Key'}
              </label>
              <SecretInput
                value={presetApiKey}
                revealLabel={t('v5.common.showSecret')}
                hideLabel={t('v5.common.hideSecret')}
                onChange={(e) => setPresetApiKey(e.target.value)}
                placeholder={
                  addPresetTarget.local
                    ? t('v5.cfg.optionalKeyPlaceholder')
                    : t('v5.cfg.apiKeyPlaceholder')
                }
              />
            </div>
          </div>
        ) : null}
      </Modal>

      {/* Manage Models Modal (supports 100+ models cleanly) */}
      <Modal
        open={modelsModalProvider !== null}
        onClose={() => setModelsModalProvider(null)}
        title={`${t('v5.cfg.manageModelsTitle')} · ${modelsModalProvider?.name ?? ''}`}
        icon="cpu"
        closeLabel={t('v5.common.close')}
        footer={
          <>
            <Button variant="ghost" onClick={() => setModelsModalProvider(null)}>
              {t('v5.common.cancel')}
            </Button>
            <Button variant="primary" onClick={() => void handleSaveModels()}>
              {t('v5.common.save')}
            </Button>
          </>
        }
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          <SearchInput
            value={modelSearch}
            onValueChange={setModelSearch}
            clearLabel={t('v5.common.clear')}
            placeholder={t('v5.cfg.searchModels')}
          />
          {modelsFetchError ? (
            <div
              style={{
                padding: '8px 10px',
                borderRadius: 'var(--r-sm)',
                background: 'var(--status-danger-bg)',
                border: '1px solid var(--status-danger-border)',
                color: 'var(--status-danger)',
                fontSize: 'var(--text-xs)',
                wordBreak: 'break-word',
              }}
            >
              {t('v5.cfg.modelsFetchFailed', { error: modelsFetchError })}
            </div>
          ) : null}
          <div className="cfg-mm-list" style={{ maxHeight: 360 }}>
            {filteredModalModels.map((m) => (
              <div
                key={m}
                className={`cfg-mm-row${checkedModels[m] ? ' is-enabled' : ''}`}
              >
                <Checkbox
                  checked={Boolean(checkedModels[m])}
                  label={<span className="cfg-mm-row__id">{m}</span>}
                  onChange={(next) => setCheckedModels((prev) => ({ ...prev, [m]: next }))}
                />
              </div>
            ))}
          </div>
        </div>
      </Modal>
    </div>
  )
}
