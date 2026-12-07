import { useCallback, useEffect, useState } from 'react'
import type { JSX } from 'react'
import {
  fetchDiagnosticsArchive,
  fetchSystemPaths,
  openSystemDir,
  type SystemPathsRecord,
} from '@/api/settings'
import { ApiError } from '@/api/client'
import {
  checkLatestUpdates,
  triggerGatewaySelfUpdate,
  waitForGatewayReconnect,
  type UpdateCheckResult,
} from '@/api/updates'
import { LOCALE_LABELS, SUPPORTED_LOCALES, useI18n } from '@/i18n'
import { saveFile } from '@/lib/platform'
import {
  useMotion,
  useTheme,
  type MotionPreference,
  type ThemePreference,
} from '@/stores/themeStore'
import { KvIcon } from '@/ui/assets'
import { Badge, Button, Input, SegmentedControl, Switch, useToast } from '@/ui/primitives'
import {
  configBool,
  configList,
  configNumber,
  configString,
  useSystemConfig,
} from './useConfig'

export function GeneralSystemPage(): JSX.Element {
  const { locale, setLocale, t } = useI18n()
  const { toast } = useToast()
  const theme = useTheme()
  const motion = useMotion()
  const cfg = useSystemConfig()

  const [paths, setPaths] = useState<SystemPathsRecord | null>(null)
  const [updateInfo, setUpdateInfo] = useState<UpdateCheckResult | null>(null)
  const [updateBusy, setUpdateBusy] = useState(false)

  const [hostDraft, setHostDraft] = useState('')
  const [portDraft, setPortDraft] = useState('')
  const [shellDraft, setShellDraft] = useState('')
  const [timeoutDraft, setTimeoutDraft] = useState('')
  const [ratioDraft, setRatioDraft] = useState('')
  const [concurrentDraft, setConcurrentDraft] = useState('')
  const [providerDraft, setProviderDraft] = useState('')
  const [modelDraft, setModelDraft] = useState('')
  const [disabledToolsDraft, setDisabledToolsDraft] = useState('')

  useEffect(() => {
    void fetchSystemPaths()
      .then(setPaths)
      .catch(() => {})
  }, [])

  useEffect(() => {
    setHostDraft(configString(cfg.values, 'gateway.host') ?? '')
    const portVal = configNumber(cfg.values, 'gateway.port')
    setPortDraft(portVal !== null ? String(portVal) : '')
    setShellDraft(configString(cfg.values, 'terminal.shell') ?? '')
    const tVal = configNumber(cfg.values, 'terminal.timeout_s')
    setTimeoutDraft(tVal !== null ? String(tVal) : '')
    const rVal = configNumber(cfg.values, 'compression.max_context_ratio')
    setRatioDraft(rVal !== null ? String(rVal) : '')
    const cVal = configNumber(cfg.values, 'delegation.max_concurrent_children')
    setConcurrentDraft(cVal !== null ? String(cVal) : '')
    setProviderDraft(configString(cfg.values, 'model.provider') ?? '')
    setModelDraft(configString(cfg.values, 'model.model') ?? '')
    const dTools = configList(cfg.values, 'tools.disabled')
    setDisabledToolsDraft(dTools ? dTools.join(', ') : '')
  }, [cfg.values])

  const commitTextKey = useCallback(
    async (key: string, value: string) => {
      const ok = await cfg.save(key, value.trim())
      if (!ok && cfg.errors[key]) {
        toast({ tone: 'danger', title: key, description: cfg.errors[key] })
      }
    },
    [cfg, toast]
  )

  const commitNumKey = useCallback(
    async (key: string, raw: string) => {
      const parsed = Number(raw.trim())
      if (!Number.isFinite(parsed)) {
        return
      }
      await cfg.save(key, parsed)
    },
    [cfg]
  )

  const handleExportDiagnostics = async (): Promise<void> => {
    try {
      const archive = await fetchDiagnosticsArchive()
      await saveFile({ defaultName: archive.filename, data: archive.bytes })
      toast({ tone: 'ok', title: t('v5.cfg.exportDiagnostics'), description: archive.filename })
    } catch (err) {
      toast({
        tone: 'danger',
        title: t('v5.cfg.exportDiagnostics'),
        description: err instanceof Error ? err.message : String(err),
      })
    }
  }

  return (
    <div className="cfg-container">
      <div className="cfg-intro">
        <div>
          <h1 className="cfg-intro__h1">{t('v5.cfg.tabGeneral')}</h1>
          <p className="cfg-intro__desc">{t('v5.cfg.generalDesc')}</p>
        </div>
      </div>

      {/* Appearance & Reduced Motion */}
      <div className="kv-section-block">
        <div className="kv-section-block__head">
          <div className="kv-section-block__title">
            <KvIcon name="sun" size={14} />
            <span>{t('v5.cfg.secAppearance')}</span>
          </div>
        </div>
        <div className="kv-config-row">
          <div className="kv-config-row__info">
            <div className="kv-config-row__label">{t('v5.cfg.themeLabel')}</div>
          </div>
          <SegmentedControl
            size="sm"
            value={theme.preference}
            onChange={(v) => theme.setPreference(v as ThemePreference)}
            options={[
              { value: 'system', label: t('v5.cfg.themeSystem') },
              { value: 'light', label: t('v5.cfg.themeLight') },
              { value: 'dark', label: t('v5.cfg.themeDark') },
            ]}
          />
        </div>
        <div className="kv-config-row">
          <div className="kv-config-row__info">
            <div className="kv-config-row__label">{t('v5.cfg.motionLabel')}</div>
          </div>
          <div className="kv-config-row__ctrl">
            <SegmentedControl
              size="sm"
              value={motion.preference}
              onChange={(v) => motion.setPreference(v as MotionPreference)}
              options={[
                { value: 'system', label: t('v5.cfg.motionSystem') },
                { value: 'reduce', label: t('v5.cfg.motionReduce') },
                { value: 'full', label: t('v5.cfg.motionFull') },
              ]}
            />
          </div>
        </div>
        <div className="kv-config-row">
          <div className="kv-config-row__info">
            <div className="kv-config-row__label">{t('v5.cfg.languageLabel')}</div>
          </div>
          <SegmentedControl
            size="sm"
            value={locale}
            onChange={(v) => setLocale(v as typeof locale)}
            options={SUPPORTED_LOCALES.map((loc) => ({
              value: loc,
              label: LOCALE_LABELS[loc],
            }))}
          />
        </div>
      </div>

      {/* Execution, Safety & System Config Consumers */}
      <div className="kv-section-block">
        <div className="kv-section-block__head">
          <div className="kv-section-block__title">
            <KvIcon name="settings" size={14} />
            <span>{t('v5.cfg.secRuntime')}</span>
          </div>
        </div>

        <div className="kv-config-row">
          <div className="kv-config-row__info">
            <div className="kv-config-row__label">{t('v5.cfg.allowWrites')}</div>
          </div>
          <Switch
            checked={configBool(cfg.values, 'agent.allow_writes') ?? true}
            onChange={(next) => void cfg.save('agent.allow_writes', next)}
          />
        </div>

        <div className="kv-config-row">
          <div className="kv-config-row__info">
            <div className="kv-config-row__label">{t('v5.cfg.destructiveApprovals')}</div>
          </div>
          <Switch
            checked={configBool(cfg.values, 'approvals.destructive_commands') ?? true}
            onChange={(next) => void cfg.save('approvals.destructive_commands', next)}
          />
        </div>

        <div className="kv-config-row">
          <div className="kv-config-row__info">
            <div className="kv-config-row__label">{t('v5.cfg.streamingEnabled')}</div>
          </div>
          <Switch
            checked={configBool(cfg.values, 'streaming.enabled') ?? true}
            onChange={(next) => void cfg.save('streaming.enabled', next)}
          />
        </div>

        <div className="kv-config-row">
          <div className="kv-config-row__info">
            <div className="kv-config-row__label">{t('v5.cfg.isolationMode')}</div>
          </div>
          <Switch
            checked={configBool(cfg.values, 'delegation.worktree_isolation') ?? true}
            onChange={(next) => void cfg.save('delegation.worktree_isolation', next)}
          />
        </div>

        <div className="kv-config-row">
          <div className="kv-config-row__info">
            <div className="kv-config-row__label">{t('v5.cfg.browserHeadless')}</div>
          </div>
          <Switch
            checked={configBool(cfg.values, 'browser.headless') ?? true}
            onChange={(next) => void cfg.save('browser.headless', next)}
          />
        </div>

        <div className="kv-config-row">
          <div className="kv-config-row__info">
            <div className="kv-config-row__label">{t('v5.cfg.memoryEnabled')}</div>
          </div>
          <Switch
            checked={configBool(cfg.values, 'memory.enabled') ?? true}
            onChange={(next) => void cfg.save('memory.enabled', next)}
          />
        </div>

        <div className="cfg-grid-2">
          <div>
            <label style={{ fontSize: 11.5, color: 'var(--fg-secondary)' }}>
              {t('v5.cfg.maxContextRatio')}
            </label>
            <Input
              size="sm"
              mono
              value={ratioDraft}
              onChange={(e) => setRatioDraft(e.target.value)}
              onBlur={() => void commitNumKey('compression.max_context_ratio', ratioDraft)}
            />
          </div>
          <div>
            <label style={{ fontSize: 11.5, color: 'var(--fg-secondary)' }}>
              {t('v5.cfg.maxConcurrent')}
            </label>
            <Input
              size="sm"
              mono
              value={concurrentDraft}
              onChange={(e) => setConcurrentDraft(e.target.value)}
              onBlur={() =>
                void commitNumKey('delegation.max_concurrent_children', concurrentDraft)
              }
            />
          </div>
          <div>
            <label style={{ fontSize: 11.5, color: 'var(--fg-secondary)' }}>
              {t('v5.cfg.terminalShell')}
            </label>
            <Input
              size="sm"
              mono
              value={shellDraft}
              onChange={(e) => setShellDraft(e.target.value)}
              onBlur={() => void commitTextKey('terminal.shell', shellDraft)}
            />
          </div>
          <div>
            <label style={{ fontSize: 11.5, color: 'var(--fg-secondary)' }}>
              {t('v5.cfg.terminalTimeout')}
            </label>
            <Input
              size="sm"
              mono
              value={timeoutDraft}
              onChange={(e) => setTimeoutDraft(e.target.value)}
              onBlur={() => void commitNumKey('terminal.timeout_s', timeoutDraft)}
            />
          </div>
          <div>
            <label style={{ fontSize: 11.5, color: 'var(--fg-secondary)' }}>
              {t('v5.cfg.gatewayHost')}
            </label>
            <Input
              size="sm"
              mono
              value={hostDraft}
              onChange={(e) => setHostDraft(e.target.value)}
              onBlur={() => void commitTextKey('gateway.host', hostDraft)}
            />
          </div>
          <div>
            <label style={{ fontSize: 11.5, color: 'var(--fg-secondary)' }}>
              {t('v5.cfg.gatewayPort')}
            </label>
            <Input
              size="sm"
              mono
              value={portDraft}
              onChange={(e) => setPortDraft(e.target.value)}
              onBlur={() => void commitNumKey('gateway.port', portDraft)}
            />
          </div>
          <div>
            <label style={{ fontSize: 11.5, color: 'var(--fg-secondary)' }}>
              {t('v5.cfg.defaultProvider')}
            </label>
            <Input
              size="sm"
              mono
              value={providerDraft}
              onChange={(e) => setProviderDraft(e.target.value)}
              onBlur={() => void commitTextKey('model.provider', providerDraft)}
            />
          </div>
          <div>
            <label style={{ fontSize: 11.5, color: 'var(--fg-secondary)' }}>
              {t('v5.cfg.defaultModel')}
            </label>
            <Input
              size="sm"
              mono
              value={modelDraft}
              onChange={(e) => setModelDraft(e.target.value)}
              onBlur={() => void commitTextKey('model.model', modelDraft)}
            />
          </div>
        </div>

        <div className="kv-config-row">
          <div className="kv-config-row__info">
            <div className="kv-config-row__label">{t('v5.cfg.disabledTools')}</div>
          </div>
          <div className="kv-config-row__ctrl" style={{ width: 280 }}>
            <Input
              size="sm"
              mono
              value={disabledToolsDraft}
              onChange={(e) => setDisabledToolsDraft(e.target.value)}
              onBlur={() =>
                void cfg.save(
                  'tools.disabled',
                  disabledToolsDraft
                    .split(',')
                    .map((s) => s.trim())
                    .filter(Boolean)
                )
              }
            />
          </div>
        </div>
      </div>

      {/* Directories, Diagnostics & Updates */}
      <div className="kv-section-block">
        <div className="kv-section-block__head">
          <div className="kv-section-block__title">
            <KvIcon name="folder-open" size={14} />
            <span>{t('v5.cfg.secDiagnostics')}</span>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <Button size="xs" variant="secondary" onClick={() => void handleExportDiagnostics()}>
              {t('v5.cfg.exportDiagnostics')}
            </Button>
            <Button
              size="xs"
              variant="secondary"
              disabled={updateBusy}
              onClick={async () => {
                setUpdateBusy(true)
                try {
                  const res = await checkLatestUpdates(true)
                  setUpdateInfo(res)
                } finally {
                  setUpdateBusy(false)
                }
              }}
            >
              {t('v5.cfg.checkUpdates')}
            </Button>
          </div>
        </div>
        {paths ? (
          <div className="kv-config-row">
            <div className="kv-config-row__info">
              <div className="kv-config-row__label kv-mono">{paths.home || t('v5.common.unknown')}</div>
              <div className="kv-config-row__desc kv-mono">
                {paths.config_dir} · {paths.logs_dir}
              </div>
            </div>
            <div className="kv-config-row__ctrl">
              <Button size="xs" variant="ghost" onClick={() => void openSystemDir('config')}>
                config
              </Button>
              <Button size="xs" variant="ghost" onClick={() => void openSystemDir('logs')}>
                logs
              </Button>
            </div>
          </div>
        ) : null}
        {updateInfo ? (
          <div className="kv-config-row">
            <div className="kv-config-row__info">
              <div className="kv-config-row__label">
                {updateInfo.current_version} → {updateInfo.latest ?? t('v5.common.unknown')}
              </div>
              {updateInfo.notes ? (
                <div className="kv-config-row__desc">{updateInfo.notes}</div>
              ) : null}
            </div>
            <div className="kv-config-row__ctrl">
              <Badge tone={updateInfo.update_available ? 'accent' : 'ok'}>
                {updateInfo.update_available ? 'update' : 'latest'}
              </Badge>
              {updateInfo.update_available ? (
                <Button
                  size="xs"
                  variant="primary"
                  disabled={updateBusy}
                  onClick={async () => {
                    setUpdateBusy(true)
                    try {
                      const res = await triggerGatewaySelfUpdate({ restart: true })
                      if (res.status === 'up_to_date') {
                        toast({
                          tone: 'ok',
                          title: t('v5.gateway.updateTitle'),
                          description: t('v5.gateway.upToDate', { version: res.current_version }),
                        })
                        setUpdateInfo(await checkLatestUpdates(true))
                      } else if (res.restarting) {
                        toast({
                          tone: 'info',
                          title: t('v5.gateway.updateTitle'),
                          description: t('v5.gateway.restarting'),
                        })
                        const health = await waitForGatewayReconnect(res.target_version ?? undefined)
                        if (health) {
                          toast({
                            tone: 'ok',
                            title: t('v5.gateway.updateTitle'),
                            description: t('v5.gateway.updated', {
                              version: health.version || res.target_version || res.current_version,
                            }),
                          })
                          setUpdateInfo(await checkLatestUpdates(true))
                        } else {
                          toast({
                            tone: 'danger',
                            title: t('v5.gateway.updateTitle'),
                            description: t('v5.gateway.updateRestartHint'),
                          })
                        }
                      } else {
                        toast({
                          tone: 'ok',
                          title: t('v5.gateway.updateTitle'),
                          description: t('v5.gateway.updateRestartHint'),
                        })
                      }
                    } catch (err) {
                      const msg =
                        err instanceof ApiError && err.status === 404
                          ? t('v5.gateway.updateUnsupportedOld')
                          : err instanceof Error
                            ? err.message
                            : String(err)
                      toast({
                        tone: 'danger',
                        title: t('v5.gateway.updateTitle'),
                        description: msg,
                      })
                    } finally {
                      setUpdateBusy(false)
                    }
                  }}
                >
                  {updateBusy ? t('v5.gateway.updating') : t('v5.gateway.updateBtn')}
                </Button>
              ) : null}
            </div>
          </div>
        ) : null}
      </div>
    </div>
  )
}
