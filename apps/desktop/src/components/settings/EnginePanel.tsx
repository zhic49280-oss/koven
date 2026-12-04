/**
 * 设置 → 通用 → 引擎：本地 sidecar / 远程 koven serve 的切换、探测与保存。
 *
 * 拆分：
 * - `EnginePanel` 是纯展示组件（props 进、回调出），SSR 单测可直接渲染两种模式；
 * - `EngineSection` 负责 `window.ds` 的读写与 UI 状态迁移。
 *
 * 安全：token 只以 `<input type="password">` 出现，不写 localStorage、不进 URL。
 */

import { useEffect, useState } from 'react'
import type { JSX } from 'react'

import { resetRuntimeCache } from '@/api/client'
import { useI18n } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import {
  DEFAULT_ENGINE_CONFIG,
  probeOutcome,
} from '../../../shared/engine'
import type {
  EngineConfig,
  EngineConfigProblem,
  EngineStatus,
  EngineTestResult,
} from '../../../shared/engine'
import type { EngineBridge } from './engineSettings'
import { engineDraftProblem, saveEngineDraft, testEngineDraft } from './engineSettings'
import { SectionHead } from './SettingsBits'

const PROBLEM_KEYS: Record<EngineConfigProblem, MessageKey> = {
  url_required: 'engine.problem.url_required',
  url_invalid: 'engine.problem.url_invalid',
  token_required: 'engine.problem.token_required',
}

export interface EnginePanelProps {
  config: EngineConfig
  status: EngineStatus | null
  testing: boolean
  saving: boolean
  testResult: EngineTestResult | null
  notice: string | null
  error: string | null
  onChange: (next: EngineConfig) => void
  onTest: () => void
  onSave: () => void
}

/** 纯展示：不读 window、不发请求，测试可安全 SSR。 */
export function EnginePanel({
  config,
  status,
  testing,
  saving,
  testResult,
  notice,
  error,
  onChange,
  onTest,
  onSave,
}: EnginePanelProps): JSX.Element {
  const { t } = useI18n()
  const remote = config.mode === 'remote'
  const problem = remote ? engineDraftProblem(config) : null
  const busy = testing || saving

  const activeLabel =
    status === null
      ? t('engine.activeUnknown')
      : status.connected
        ? t(status.mode === 'remote' ? 'engine.activeRemote' : 'engine.activeLocal')
        : t('engine.activeDown')

  // 三种探测结论各有中文提示：连不上 / 未鉴权（401/403） / 鉴权通过。
  const testOutcome = testResult === null ? null : probeOutcome(testResult)
  const testLabel =
    testOutcome === 'ok'
      ? t('engine.testOk')
      : testOutcome === 'unauthorized'
        ? t('engine.testUnauthorized')
        : t('engine.testUnreachable')

  return (
    <section className="ds-cfg-sec" data-engine-mode={config.mode}>
      <SectionHead
        eyebrow={t('engine.eyebrow')}
        title={t('engine.title')}
        hint={t('engine.hint')}
      />

      <div className="ds-cfg-row">
        <div>
          <p className="ds-cfg-row__label">{t('engine.mode')}</p>
          <p className="ds-cfg-hint">{remote ? t('engine.remoteHint') : t('engine.localHint')}</p>
        </div>
        <div className="ds-cfg-choices" role="radiogroup" aria-label={t('engine.mode')}>
          <button
            type="button"
            role="radio"
            aria-checked={!remote}
            className={`ds-cfg-choice${remote ? '' : ' is-active'}`}
            onClick={() => onChange({ ...config, mode: 'local' })}
          >
            {t('engine.modeLocal')}
          </button>
          <button
            type="button"
            role="radio"
            aria-checked={remote}
            className={`ds-cfg-choice${remote ? ' is-active' : ''}`}
            onClick={() => onChange({ ...config, mode: 'remote' })}
          >
            {t('engine.modeRemote')}
          </button>
        </div>
      </div>

      {remote ? (
        <>
          <div className="ds-cfg-row">
            <div>
              <label className="ds-cfg-row__label" htmlFor="engine-url">
                {t('engine.url')}
              </label>
              <p className="ds-cfg-hint">{t('engine.urlHint')}</p>
            </div>
            <input
              id="engine-url"
              className="ds-cfg-input ds-cfg-input--mono ds-cfg-engine__input"
              type="url"
              inputMode="url"
              spellCheck={false}
              autoComplete="off"
              placeholder="http://192.168.1.20:8000"
              aria-label={t('engine.url')}
              value={config.url}
              onChange={(event) => onChange({ ...config, url: event.target.value })}
            />
          </div>

          <div className="ds-cfg-row">
            <div>
              <label className="ds-cfg-row__label" htmlFor="engine-token">
                {t('engine.token')}
              </label>
              <p className="ds-cfg-hint">{t('engine.tokenHint')}</p>
            </div>
            <input
              id="engine-token"
              className="ds-cfg-input ds-cfg-input--mono ds-cfg-engine__input"
              type="password"
              spellCheck={false}
              autoComplete="off"
              aria-label={t('engine.token')}
              value={config.token}
              onChange={(event) => onChange({ ...config, token: event.target.value })}
            />
          </div>

          <div className="ds-cfg-row ds-cfg-engine__actions-row">
            <div>
              <p className="ds-cfg-row__label">{t('engine.test')}</p>
              <p className="ds-cfg-hint">{t('engine.restartHint')}</p>
            </div>
            <div className="ds-cfg-engine__actions">
              <button
                type="button"
                className="ds-cfg-btn"
                onClick={onTest}
                disabled={busy || problem !== null}
              >
                {testing ? t('engine.testing') : t('engine.test')}
              </button>
              <button
                type="button"
                className="ds-cfg-btn ds-cfg-btn--primary"
                onClick={onSave}
                disabled={busy || problem !== null}
              >
                {saving ? t('engine.saving') : t('engine.save')}
              </button>
            </div>
          </div>

          {problem !== null ? (
            <p className="ds-cfg-error" data-engine-problem={problem}>
              {t(PROBLEM_KEYS[problem])}
            </p>
          ) : null}
        </>
      ) : null}

      <div className="ds-cfg-row">
        <div>
          <p className="ds-cfg-row__label">{t('engine.active')}</p>
          <p className="ds-cfg-hint ds-cfg-mono">{status?.baseUrl !== undefined && status.baseUrl.length > 0 ? status.baseUrl : '—'}</p>
        </div>
        <span
          className={`ds-cfg-engine__state${status?.connected === true ? ' is-live' : ' is-down'}`}
          data-engine-connected={status?.connected === true}
        >
          {activeLabel}
        </span>
      </div>

      {testResult !== null ? (
        <p
          className={testResult.ok ? 'ds-cfg-notice' : 'ds-cfg-error'}
          role="status"
          data-engine-test={testOutcome ?? 'unknown'}
        >
          <span>{testLabel}</span>
          <span className="ds-cfg-engine__latency">
            {testResult.status === null
              ? t('engine.msNoStatus', { ms: testResult.latencyMs })
              : t('engine.httpStatus', { status: testResult.status, ms: testResult.latencyMs })}
          </span>
          {testOutcome === 'unreachable' && testResult.message.length > 0 ? (
            <span className="ds-cfg-engine__reason">{testResult.message}</span>
          ) : null}
        </p>
      ) : null}

      {notice !== null ? (
        <p className="ds-cfg-notice" role="status">
          {notice}
        </p>
      ) : null}

      {error !== null ? (
        <p className="ds-cfg-error" role="alert">
          {error}
        </p>
      ) : null}

      {status !== null && status.error !== null ? (
        <p className="ds-cfg-error" role="alert" data-engine-status-error={status.errorCode ?? 'UNKNOWN'}>
          {status.error}
        </p>
      ) : null}
    </section>
  )
}

function pickBridge(explicit?: EngineBridge): EngineBridge | null {
  if (explicit !== undefined) {
    return explicit
  }
  if (typeof window === 'undefined') {
    return null
  }
  const candidate = (window as unknown as { ds?: EngineBridge }).ds
  return candidate ?? null
}

/** 容器：读配置/状态，测试连接，保存并立即重连。 */
export function EngineSection({ bridge }: { bridge?: EngineBridge }): JSX.Element {
  const { t } = useI18n()
  const [config, setConfig] = useState<EngineConfig>({ ...DEFAULT_ENGINE_CONFIG })
  const [status, setStatus] = useState<EngineStatus | null>(null)
  const [testing, setTesting] = useState(false)
  const [saving, setSaving] = useState(false)
  const [testResult, setTestResult] = useState<EngineTestResult | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    const active = pickBridge(bridge)
    if (active === null) {
      return
    }
    let cancelled = false
    void (async () => {
      try {
        const [nextConfig, nextStatus] = await Promise.all([
          active.getEngineConfig(),
          active.getEngineStatus(),
        ])
        if (cancelled) {
          return
        }
        setConfig(nextConfig)
        setStatus(nextStatus)
      } catch (cause) {
        if (!cancelled) {
          setError(cause instanceof Error ? cause.message : String(cause))
        }
      }
    })()
    return () => {
      cancelled = true
    }
  }, [bridge])

  const onChange = (next: EngineConfig): void => {
    setConfig(next)
    setTestResult(null)
    setNotice(null)
    setError(null)
  }

  const onTest = async (): Promise<void> => {
    const active = pickBridge(bridge)
    if (active === null) {
      setError(t('engine.bridgeMissing'))
      return
    }
    setTesting(true)
    setTestResult(null)
    setNotice(null)
    setError(null)
    try {
      setTestResult(await testEngineDraft(active, config))
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause))
    } finally {
      setTesting(false)
    }
  }

  const onSave = async (): Promise<void> => {
    const active = pickBridge(bridge)
    if (active === null) {
      setError(t('engine.bridgeMissing'))
      return
    }
    setSaving(true)
    setNotice(null)
    setError(null)
    try {
      const result = await saveEngineDraft(active, config)
      setConfig(result.config)
      setStatus(result.status)
      resetRuntimeCache()
      if (result.status.connected) {
        setNotice(t('engine.savedApplied'))
      } else {
        setError(result.status.error ?? t('engine.savedButDown'))
      }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause))
    } finally {
      setSaving(false)
    }
  }

  return (
    <EnginePanel
      config={config}
      status={status}
      testing={testing}
      saving={saving}
      testResult={testResult}
      notice={notice}
      error={error}
      onChange={onChange}
      onTest={() => {
        void onTest()
      }}
      onSave={() => {
        void onSave()
      }}
    />
  )
}
