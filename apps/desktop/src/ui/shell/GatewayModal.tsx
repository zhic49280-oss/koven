import { useEffect, useState } from 'react'
import type { JSX } from 'react'
import { ApiError, resetRuntimeCache } from '@/api/client'
import { triggerGatewaySelfUpdate, waitForGatewayReconnect } from '@/api/updates'
import {
  getEngineConfig,
  getPlatformCapabilities,
  restartEngine,
  saveEngineConfig,
  testEngineConnection,
  type EngineMode,
  type EngineTestResult,
} from '@/lib/platform'
import { useT } from '@/i18n'
import { KvIcon } from '@/ui/assets'
import {
  Badge,
  Button,
  Input,
  Modal,
  SecretInput,
  SegmentedControl,
  useToast,
} from '@/ui/primitives'

export interface GatewayModalProps {
  open: boolean
  onClose: () => void
  onApplied?: () => void
}

export function GatewayModal({ open, onClose, onApplied }: GatewayModalProps): JSX.Element | null {
  const t = useT()
  const { toast } = useToast()
  const caps = getPlatformCapabilities()

  const [mode, setMode] = useState<EngineMode>(caps.canManageLocalEngine ? 'local' : 'remote')
  const [url, setUrl] = useState('')
  const [token, setToken] = useState('')
  const [probing, setProbing] = useState(false)
  const [saving, setSaving] = useState(false)
  const [restartingLocal, setRestartingLocal] = useState(false)
  const [selfUpdating, setSelfUpdating] = useState(false)
  const [updateStatusNote, setUpdateStatusNote] = useState<string | null>(null)
  const [probeResult, setProbeResult] = useState<EngineTestResult | null>(null)

  useEffect(() => {
    if (!open) {
      return
    }
    setProbeResult(null)
    setUpdateStatusNote(null)
    void getEngineConfig().then((cfg) => {
      setMode(caps.canManageLocalEngine ? cfg.mode : 'remote')
      setUrl(cfg.url)
      setToken(cfg.token)
    })
  }, [open, caps.canManageLocalEngine])

  const handleProbe = async (): Promise<void> => {
    setProbing(true)
    try {
      const result = await testEngineConnection({ url, token })
      setProbeResult(result)
    } finally {
      setProbing(false)
    }
  }

  const handleSave = async (): Promise<void> => {
    setSaving(true)
    try {
      await saveEngineConfig({
        mode: caps.canManageLocalEngine ? mode : 'remote',
        url,
        token,
      })
      resetRuntimeCache()
      onApplied?.()
      onClose()
    } finally {
      setSaving(false)
    }
  }

  const handleRestartLocal = async (): Promise<void> => {
    setRestartingLocal(true)
    try {
      const status = await restartEngine()
      resetRuntimeCache()
      if (status.connected) {
        toast({ tone: 'ok', title: t('v5.gateway.restartOk') })
        onApplied?.()
        onClose()
      } else {
        toast({
          tone: 'danger',
          title: t('v5.gateway.restartFailed'),
          description: status.error ?? undefined,
        })
      }
    } catch (err) {
      toast({
        tone: 'danger',
        title: t('v5.gateway.restartFailed'),
        description: err instanceof Error ? err.message : String(err),
      })
    } finally {
      setRestartingLocal(false)
    }
  }

  const handleClearWeb = async (): Promise<void> => {
    setSaving(true)
    try {
      await saveEngineConfig({ mode: 'remote', url: '', token: '' })
      resetRuntimeCache()
      setUrl('')
      setToken('')
      setProbeResult(null)
      onApplied?.()
    } finally {
      setSaving(false)
    }
  }

  const handleRemoteUpdate = async (): Promise<void> => {
    const target = { baseUrl: url.trim(), token: token.trim(), mode: 'remote' as const }
    if (!target.baseUrl || !target.token) {
      return
    }
    setSelfUpdating(true)
    setUpdateStatusNote(t('v5.gateway.updating'))
    try {
      const res = await triggerGatewaySelfUpdate({ restart: true, runtimeOverride: target })
      if (res.status === 'up_to_date') {
        const msg = t('v5.gateway.upToDate', { version: res.current_version })
        setUpdateStatusNote(msg)
        toast({ tone: 'ok', title: t('v5.gateway.updateTitle'), description: msg })
        return
      }
      if (res.restarting) {
        setUpdateStatusNote(t('v5.gateway.restarting'))
        toast({
          tone: 'info',
          title: t('v5.gateway.updateTitle'),
          description: t('v5.gateway.restarting'),
        })
        const health = await waitForGatewayReconnect(res.target_version ?? undefined, target)
        if (health) {
          const doneMsg = t('v5.gateway.updated', {
            version: health.version || res.target_version || res.current_version,
          })
          setUpdateStatusNote(doneMsg)
          toast({ tone: 'ok', title: t('v5.gateway.updateTitle'), description: doneMsg })
          onApplied?.()
        } else {
          const hintMsg = t('v5.gateway.updateRestartHint')
          setUpdateStatusNote(hintMsg)
          toast({ tone: 'danger', title: t('v5.gateway.updateTitle'), description: hintMsg })
        }
        return
      }
      const doneMsg = t('v5.gateway.updateRestartHint')
      setUpdateStatusNote(doneMsg)
      toast({ tone: 'ok', title: t('v5.gateway.updateTitle'), description: doneMsg })
    } catch (err) {
      const msg =
        err instanceof ApiError && err.status === 404
          ? t('v5.gateway.updateUnsupportedOld')
          : err instanceof Error
            ? err.message
            : String(err)
      setUpdateStatusNote(msg)
      toast({ tone: 'danger', title: t('v5.gateway.updateTitle'), description: msg })
    } finally {
      setSelfUpdating(false)
    }
  }

  const probeBadge = (): JSX.Element | null => {
    if (!probeResult) {
      return null
    }
    if (probeResult.ok) {
      return (
        <Badge tone="ok">
          {t('v5.gateway.probeOk', { ms: probeResult.latencyMs })}
        </Badge>
      )
    }
    if (probeResult.outcome === 'unauthorized' || probeResult.status === 401 || probeResult.status === 403) {
      return (
        <Badge tone="warn">
          {t('v5.gateway.probeUnauthorized', { status: probeResult.status ?? 401 })}
        </Badge>
      )
    }
    if (probeResult.outcome === 'invalid_url') {
      return <Badge tone="danger">{t('v5.gateway.probeInvalidUrl')}</Badge>
    }
    return <Badge tone="danger">{t('v5.gateway.probeUnreachable')}</Badge>
  }

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={t('v5.shell.gatewayTitle')}
      icon="gateway"
      closeLabel={t('v5.common.close')}
      footer={
        <>
          {!caps.canManageLocalEngine && url ? (
            <Button variant="ghost" onClick={() => void handleClearWeb()} disabled={saving}>
              {t('v5.gateway.clearSession')}
            </Button>
          ) : null}
          {caps.canManageLocalEngine && mode === 'local' ? (
          <div className="kv-section-block" style={{ padding: 12 }}>
            <div className="kv-config-row">
              <div className="kv-config-row__info">
                <div className="kv-config-row__label">{t('v5.gateway.restartLocal')}</div>
                <div className="kv-config-row__desc">{t('v5.gateway.restartLocalDesc')}</div>
              </div>
              <div className="kv-config-row__ctrl">
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={restartingLocal || saving}
                  onClick={() => void handleRestartLocal()}
                >
                  <KvIcon name="refresh" size={13} />
                  <span>
                    {restartingLocal
                      ? t('v5.gateway.restartingLocal')
                      : t('v5.gateway.restartLocal')}
                  </span>
                </Button>
              </div>
            </div>
          </div>
        ) : null}

        {mode === 'remote' ? (
            <Button variant="secondary" onClick={() => void handleProbe()} disabled={probing || !url.trim()}>
              <KvIcon name="pulse" size={14} />
              <span>{t('v5.gateway.testConn')}</span>
            </Button>
          ) : null}
          <Button variant="secondary" onClick={onClose}>
            {t('v5.common.cancel')}
          </Button>
          <Button variant="primary" onClick={() => void handleSave()} disabled={saving}>
            {t('v5.gateway.saveApply')}
          </Button>
        </>
      }
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
        {caps.canManageLocalEngine ? (
          <div className="kv-section-block">
            <div className="kv-config-row">
              <div className="kv-config-row__info">
                <div className="kv-config-row__label">{t('v5.shell.gatewayTitle')}</div>
              </div>
              <div className="kv-config-row__ctrl">
                <SegmentedControl<EngineMode>
                  size="sm"
                  value={mode}
                  onChange={setMode}
                  options={[
                    { value: 'local', label: t('v5.gateway.modeLocal'), icon: 'desktop' },
                    { value: 'remote', label: t('v5.gateway.modeRemote'), icon: 'gateway' },
                  ]}
                />
              </div>
            </div>
          </div>
        ) : (
          <div className="kv-section-block" style={{ padding: '10px 12px', fontSize: 'var(--text-xs)', color: 'var(--fg-secondary)' }}>
            {t('v5.gateway.webNotice')}
          </div>
        )}

        {caps.canManageLocalEngine && mode === 'local' ? (
          <div className="kv-section-block" style={{ padding: 12 }}>
            <div className="kv-config-row">
              <div className="kv-config-row__info">
                <div className="kv-config-row__label">{t('v5.gateway.restartLocal')}</div>
                <div className="kv-config-row__desc">{t('v5.gateway.restartLocalDesc')}</div>
              </div>
              <div className="kv-config-row__ctrl">
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={restartingLocal || saving}
                  onClick={() => void handleRestartLocal()}
                >
                  <KvIcon name="refresh" size={13} />
                  <span>
                    {restartingLocal
                      ? t('v5.gateway.restartingLocal')
                      : t('v5.gateway.restartLocal')}
                  </span>
                </Button>
              </div>
            </div>
          </div>
        ) : null}

        {mode === 'remote' ? (
          <div className="kv-section-block" style={{ padding: 12, display: 'flex', flexDirection: 'column', gap: 12 }}>
            <div>
              <label style={{ display: 'block', fontSize: 'var(--text-xs)', color: 'var(--fg-secondary)', marginBottom: 6 }}>
                {t('v5.gateway.urlLabel')}
              </label>
              <Input
                mono
                value={url}
                onChange={(event) => setUrl(event.target.value)}
                placeholder={t('v5.gateway.urlPlaceholder')}
              />
            </div>

            <div>
              <label style={{ display: 'block', fontSize: 'var(--text-xs)', color: 'var(--fg-secondary)', marginBottom: 6 }}>
                {t('v5.gateway.tokenLabel')}
              </label>
              <SecretInput
                value={token}
                onChange={(event) => setToken(event.target.value)}
                placeholder={t('v5.gateway.tokenPlaceholder')}
                revealLabel={t('v5.common.showSecret')}
                hideLabel={t('v5.common.hideSecret')}
                copyLabel={t('v5.common.copy')}
                onCopy={() => toast({ tone: 'ok', title: t('v5.common.copied') })}
              />
            </div>

            {probeResult ? (
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                {probeBadge()}
                {probeResult.message && !probeResult.ok ? (
                  <span style={{ fontSize: 'var(--text-xs)', color: 'var(--muted)' }}>
                    {probeResult.message}
                  </span>
                ) : null}
              </div>
            ) : null}

            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                gap: 8,
                paddingTop: 10,
                borderTop: '1px solid var(--border-subtle)',
              }}
            >
              <div style={{ minWidth: 0 }}>
                <div style={{ fontSize: 'var(--text-xs)', fontWeight: 600 }}>
                  {t('v5.gateway.updateTitle')}
                </div>
                {updateStatusNote ? (
                  <div style={{ fontSize: 'var(--text-xs)', color: 'var(--fg-secondary)' }}>
                    {updateStatusNote}
                  </div>
                ) : null}
              </div>
              <Button
                size="sm"
                variant="secondary"
                disabled={selfUpdating || saving || probing || !url.trim() || !token.trim()}
                onClick={() => void handleRemoteUpdate()}
              >
                <KvIcon name="refresh" size={13} />
                <span>{selfUpdating ? t('v5.gateway.updating') : t('v5.gateway.updateBtn')}</span>
              </Button>
            </div>
          </div>
        ) : null}
      </div>
    </Modal>
  )
}
