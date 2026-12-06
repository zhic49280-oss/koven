/**
 * S8 §16 Auth — device-code flow, six mid-flight states.
 *
 * Wired to the real endpoints (`POST /oauth/{provider}/start`,
 * `GET /oauth/{provider}/status`); nothing about the code/token is fabricated:
 *
 * - waiting   — code + countdown come from the start response;
 * - copied    — local clipboard feedback, only after the copy really succeeds;
 * - denied    — `state === "denied"` (including `error`/state mismatch), with
 *               the backend `message` when it has one;
 * - expired   — `state === "expired"`, or the real `expires_in` countdown hits 0;
 * - network   — start/status reject (service down, fetch failed);
 * - success   — `state === "authorized"`.
 *
 * `accept_risk` is required by the backend (B-D7), so the flow starts from an
 * explicit checkbox; the risk note itself is host-provided (the real catalog
 * row). Polling stops on every terminal state.
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import type { JSX } from 'react'
import { useT } from '@/i18n'
import { fetchOauthStatus, startOauth } from '@/api/settings'
import type { OAuthStartRecord, OAuthStatusRecord } from '@/api/settings'
import { errorText, formatCountdown } from './util'
import './boundary.css'

export type AuthPhase =
  | 'idle'
  | 'pending'
  | 'denied'
  | 'expired'
  | 'network-error'
  | 'success'

/** Pure mapping from the backend `state` string to a terminal/pending phase. */
export function authPhaseForState(state: string): Exclude<AuthPhase, 'idle' | 'network-error'> {
  switch (state) {
    case 'authorized':
      return 'success'
    case 'denied':
      return 'denied'
    case 'expired':
      return 'expired'
    case 'error':
      return 'denied'
    default:
      return 'pending'
  }
}

export type StartOauthFn = (provider: string, acceptRisk: boolean) => Promise<OAuthStartRecord>
export type StatusOauthFn = (provider: string, signal?: AbortSignal) => Promise<OAuthStatusRecord>

export interface AuthDeviceCodeBoundaryProps {
  provider: string
  /** Display name from the real catalog; falls back to the provider id. */
  label?: string
  /** Real risk note from `/oauth/providers`; shown before the checkbox. */
  riskNote?: string
  /** Default poll cadence when the backend does not return `interval`. */
  pollIntervalMs?: number
  /** Start the flow as soon as it mounts (a host row already carries the risk ack). */
  autoStart?: boolean
  /** Injectable for tests; defaults to the real API. */
  start?: StartOauthFn
  status?: StatusOauthFn
  onAuthorized?: () => void
}

async function copyToClipboard(text: string): Promise<boolean> {
  try {
    if (typeof navigator !== 'undefined' && navigator.clipboard !== undefined) {
      await navigator.clipboard.writeText(text)
      return true
    }
    if (typeof document !== 'undefined' && typeof document.execCommand === 'function') {
      const area = document.createElement('textarea')
      area.value = text
      area.setAttribute('readonly', '')
      area.style.position = 'fixed'
      area.style.opacity = '0'
      document.body.appendChild(area)
      area.select()
      const ok = document.execCommand('copy')
      document.body.removeChild(area)
      return ok
    }
    return false
  } catch {
    return false
  }
}

export default function AuthDeviceCodeBoundary({
  provider,
  label,
  riskNote,
  pollIntervalMs,
  autoStart = false,
  start = startOauth,
  status = fetchOauthStatus,
  onAuthorized,
}: AuthDeviceCodeBoundaryProps): JSX.Element {
  const t = useT()
  const [phase, setPhase] = useState<AuthPhase>('idle')
  const [record, setRecord] = useState<OAuthStartRecord | null>(null)
  const [expiresIn, setExpiresIn] = useState(0)
  const [hasDeadline, setHasDeadline] = useState(false)
  const [acknowledged, setAcknowledged] = useState(false)
  const [busy, setBusy] = useState(false)
  const [copied, setCopied] = useState(false)
  const [message, setMessage] = useState('')

  const copyTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const authorizedRef = useRef(onAuthorized)
  authorizedRef.current = onAuthorized

  useEffect(() => {
    return () => {
      if (copyTimer.current !== null) {
        clearTimeout(copyTimer.current)
      }
    }
  }, [])

  const begin = useCallback(async (): Promise<void> => {
    setBusy(true)
    setCopied(false)
    setMessage('')
    try {
      const response = await start(provider, true)
      setRecord(response)
      setExpiresIn(response.expires_in ?? 0)
      setHasDeadline((response.expires_in ?? 0) > 0)
      setPhase('pending')
    } catch (error) {
      setRecord(null)
      setPhase('network-error')
      setMessage(errorText(error))
    } finally {
      setBusy(false)
    }
  }, [provider, start])

  // Auto-start once (host rows already collected the risk ack themselves).
  const autoStarted = useRef(false)
  useEffect(() => {
    if (!autoStart || autoStarted.current) {
      return
    }
    autoStarted.current = true
    void begin()
  }, [autoStart, begin])

  // Poll the real status endpoint while waiting; stop on any terminal phase.
  useEffect(() => {
    if (phase !== 'pending' || record === null) {
      return
    }
    const controller = new AbortController()
    let stopped = false
    const backendInterval = record.interval ?? 0
    const intervalMs =
      pollIntervalMs !== undefined && pollIntervalMs > 0
        ? pollIntervalMs
        : backendInterval > 0
          ? backendInterval * 1000
          : 2000

    const check = async (): Promise<void> => {
      try {
        const next = await status(provider, controller.signal)
        if (stopped) {
          return
        }
        const mapped = authPhaseForState(next.state)
        if (mapped === 'success') {
          setPhase('success')
          setCopied(false)
          authorizedRef.current?.()
          return
        }
        if (mapped !== 'pending') {
          setPhase(mapped)
          setMessage(next.message ?? '')
          return
        }
        const remaining = next.expires_in ?? 0
        if (remaining > 0) {
          setExpiresIn(remaining)
        }
      } catch (error) {
        if (!stopped && !controller.signal.aborted) {
          setPhase('network-error')
          setMessage(errorText(error))
        }
      }
    }

    void check()
    const timer = setInterval(() => {
      void check()
    }, Math.max(500, intervalMs))
    return () => {
      stopped = true
      controller.abort()
      clearInterval(timer)
    }
  }, [phase, record, provider, status, pollIntervalMs])

  // Real countdown from the start response; hitting 0 is the design's expiry.
  useEffect(() => {
    if (phase !== 'pending' || !hasDeadline) {
      return
    }
    const timer = setInterval(() => {
      setExpiresIn((value) => Math.max(0, value - 1))
    }, 1000)
    return () => {
      clearInterval(timer)
    }
  }, [phase, hasDeadline])

  useEffect(() => {
    if (phase === 'pending' && hasDeadline && expiresIn === 0) {
      setPhase('expired')
    }
  }, [phase, hasDeadline, expiresIn])

  const copyCode = useCallback(async (): Promise<void> => {
    const code = record?.user_code ?? ''
    if (code.length === 0) {
      return
    }
    const ok = await copyToClipboard(code)
    if (!ok) {
      return
    }
    setCopied(true)
    if (copyTimer.current !== null) {
      clearTimeout(copyTimer.current)
    }
    copyTimer.current = setTimeout(() => {
      setCopied(false)
    }, 1800)
  }, [record])

  const providerLabel = label !== undefined && label.length > 0 ? label : provider
  const initial = providerLabel.slice(0, 1).toUpperCase()

  const restart = useCallback((): void => {
    void begin()
  }, [begin])

  const waitingChip = copied
    ? { kind: 'ok', text: t('boundary.auth.copied') }
    : { kind: 'warn', text: t('boundary.auth.waiting') }

  const startCard = (
    <div className="statebox authbox" data-testid="auth-idle">
      <div className="authrow">
        <span className="alogo">{initial}</span>
        <div>
          <b>{providerLabel}</b>
          <div className="ahint">{t('boundary.auth.device')}</div>
        </div>
        <span className={`chip ${waitingChip.kind}`}>
          <i className="dot" />
          {waitingChip.text}
        </span>
      </div>
      {riskNote !== undefined && riskNote.length > 0 ? <p className="hint">{riskNote}</p> : null}
      <label className="ackline">
        <input
          type="checkbox"
          checked={acknowledged}
          data-testid="auth-ack"
          onChange={(event) => {
            setAcknowledged(event.target.checked)
          }}
        />
        {t('boundary.auth.ack')}
      </label>
      <div className="authfoot">
        <span className="sp" />
        <button
          type="button"
          className="btn sm"
          data-testid="auth-start"
          disabled={!acknowledged || busy}
          onClick={() => {
            void begin()
          }}
        >
          {t('boundary.auth.start')}
        </button>
      </div>
    </div>
  )

  const code = record?.user_code ?? ''
  const verificationUri = record?.verification_uri ?? ''
  const clientId = record?.client_id ?? ''
  const backendInterval = record?.interval ?? 0
  const pollSeconds =
    pollIntervalMs !== undefined && pollIntervalMs > 0
      ? Math.max(1, Math.round(pollIntervalMs / 1000))
      : backendInterval > 0
        ? Math.max(1, Math.round(backendInterval))
        : 2

  const pendingCard = (
    <div className="statebox authbox" data-testid="auth-pending">
      <div className="authrow">
        <span className="alogo">{initial}</span>
        <div>
          <b>{providerLabel}</b>
          <div className="ahint">
            {t('boundary.auth.device')}
            {clientId.length > 0 ? <span className="mono">{` · client_id=${clientId}`}</span> : null}
          </div>
        </div>
        <span className={`chip ${waitingChip.kind}`} data-testid="auth-chip">
          <i className="dot" />
          {waitingChip.text}
        </span>
      </div>
      <div className="devline">
        {code.length > 0 ? (
          <>
            <span className="albl">
              {verificationUri.length > 0
                ? t('boundary.auth.openBrowser', { uri: verificationUri })
                : t('boundary.auth.browserOpened')}
            </span>
            <div className="devcode">
              <b data-testid="auth-code">{code}</b>
              <button
                type="button"
                className="btn sm ghost"
                data-testid="auth-copy"
                onClick={() => {
                  void copyCode()
                }}
              >
                {copied ? t('boundary.auth.copied') : t('boundary.auth.copy')}
              </button>
              {hasDeadline ? (
                <span className="cd" data-testid="auth-countdown">
                  {t('boundary.auth.expiresIn', { time: formatCountdown(expiresIn) })}
                </span>
              ) : null}
            </div>
          </>
        ) : (
          <span className="albl">{t('boundary.auth.loopbackHint')}</span>
        )}
        <div className="authfoot">
          <span className="poll">
            <i />
            {t('boundary.auth.polling', { seconds: pollSeconds })}
          </span>
          <span className="sp" />
          <button type="button" className="btn sm ghost" data-testid="auth-restart" onClick={restart}>
            {t('boundary.auth.restart')}
          </button>
        </div>
      </div>
    </div>
  )

  const failureCard = (kind: 'denied' | 'expired' | 'network-error') => {
    const chipText =
      kind === 'denied'
        ? t('boundary.auth.denied')
        : kind === 'expired'
          ? t('boundary.auth.expired')
          : t('boundary.auth.network')
    const hint =
      kind === 'denied'
        ? message.length > 0
          ? t('boundary.auth.errorHint', { message })
          : t('boundary.auth.deniedHint')
        : kind === 'expired'
          ? t('boundary.auth.expiredHint')
          : message.length > 0
            ? t('boundary.auth.networkHintDetail', { message })
            : t('boundary.auth.networkHint')
    return (
      <div className="statebox authbox" data-testid={`auth-${kind}`}>
        <div className="authrow">
          <span className="alogo">{initial}</span>
          <div>
            <b>{providerLabel}</b>
            <div className="ahint">{t('boundary.auth.device')}</div>
          </div>
          <span className="chip bad" data-testid="auth-chip">
            <i className="dot" />
            {chipText}
          </span>
        </div>
        <div className="inline-err" data-testid="auth-error">
          {hint}
        </div>
        <div className="authfoot">
          <span className="sp" />
          <button type="button" className="btn sm" data-testid="auth-retry" onClick={restart}>
            {kind === 'network-error' ? t('boundary.auth.retry') : t('boundary.auth.restart')}
          </button>
        </div>
      </div>
    )
  }

  const successCard = (
    <div className="statebox authbox" data-testid="auth-success">
      <div className="authrow">
        <span className="alogo">{initial}</span>
        <div>
          <b>{providerLabel}</b>
          <div className="ahint">{t('boundary.auth.device')}</div>
        </div>
        <span className="chip ok" data-testid="auth-chip">
          <i className="dot" />
          {t('boundary.auth.success')}
        </span>
      </div>
      <p className="hint ok">{t('boundary.auth.successHint')}</p>
    </div>
  )

  return (
    <div className="kv-states-root" data-testid="auth-boundary">
      <div className="demo">
        <h3>{t('boundary.auth.title')}</h3>
        {phase === 'idle' ? startCard : null}
        {phase === 'pending' ? pendingCard : null}
        {phase === 'denied' ? failureCard('denied') : null}
        {phase === 'expired' ? failureCard('expired') : null}
        {phase === 'network-error' ? failureCard('network-error') : null}
        {phase === 'success' ? successCard : null}
      </div>
    </div>
  )
}
