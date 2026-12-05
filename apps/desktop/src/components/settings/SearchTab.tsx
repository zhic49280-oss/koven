/**
 * 配置中心 · 搜索（B-D4 / B-D5）。
 *
 * 唯一数据源是 `GET /search/providers`：四家搜索来源的配置状态、主用源与真实
 * 回退顺序。切换主源走 `PUT /search/provider`，未配置 Key 的来源按钮禁用，
 * 后端也会再拒绝一次；「测试连接」走 `POST /search/test` 真发请求，失败显示
 * 真实状态码与错误码，不做乐观成功。
 */

import { useCallback, useEffect, useState } from 'react'
import type { JSX } from 'react'

import { useT } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import { settingsStore } from '@/stores/settingsStore'
import { ErrorBanner, SectionHead, toUiError } from './SettingsBits'
import type { UiError } from './SettingsBits'
import { fetchSearchSources, probeSearchSource, putSystemConfig, runWebSearch, selectSearchSource } from './settingsApi'
import type {
  SearchAttemptRecord,
  SearchOutcomeRecord,
  SearchProbeRecord,
  SearchSourcesState,
} from './settingsApi'
import { attemptStatus, failedStages, searchFailureKey } from './searchTrace'

const SEARCH_CAPABILITY_KEYS: Record<string, MessageKey> = {
  search: 'settings.tools.capability.search',
  extract: 'settings.tools.capability.extract',
}

export interface SearchCapabilityChip {
  id: string
  key: MessageKey
}

/**
 * 能力 chip 由后端按执行器清单声明（search / extract）；界面只翻译认识的项，
 * 去重且保持后端顺序。旧后端缺字段时按「所有源都能搜索」的最小事实兜底。
 */
export function searchCapabilityChips(capabilities: readonly string[]): SearchCapabilityChip[] {
  const declared = capabilities.length > 0 ? capabilities : ['search']
  const seen = new Set<string>()
  const chips: SearchCapabilityChip[] = []
  for (const capability of declared) {
    const key = SEARCH_CAPABILITY_KEYS[capability]
    if (key === undefined || seen.has(capability)) {
      continue
    }
    seen.add(capability)
    chips.push({ id: capability, key })
  }
  return chips
}

export interface SearchSourceRowProps {
  source: SearchSourcesState['providers'][number]
  probe: SearchProbeRecord | null
  selecting: boolean
  testing: boolean
  onSelect: () => void
  onTest: () => void
}

function probeLabel(
  probe: SearchProbeRecord,
  t: ReturnType<typeof useT>
): string {
  if (probe.ok) {
    return t('settings.search.probeOk', {
      ms: probe.latency_ms,
      count: probe.result_count,
    })
  }
  const code = probe.error_code || (probe.status_code === null ? 'FAILED' : `HTTP_${probe.status_code}`)
  return t('settings.search.probeFail', { code })
}

/** 一行搜索来源：名称 / 状态 / 主用标记 / 说明与真实探测结果 / 操作。 */
export function SearchSourceRow({
  source,
  probe,
  selecting,
  testing,
  onSelect,
  onTest,
}: SearchSourceRowProps): JSX.Element {
  const t = useT()
  const configured = source.configured || !source.requires_key
  const selectable = source.available && !source.selected
  const statusLabel = configured
    ? t('settings.tools.state.configured')
    : t('settings.tools.state.empty')
  const capabilities = searchCapabilityChips(source.capabilities)
  return (
    <article
      className="ds-cfg-search-row"
      data-search-source={source.id}
      data-search-configured={configured ? 'true' : 'false'}
      data-search-selected={source.selected ? 'true' : 'false'}
    >
      <div className="ds-cfg-search-row__main">
        <div className="ds-cfg-table__id">
          <span className="ds-cfg-dot${configured ? ' is-ok' : ''}" aria-hidden="true" />
          <span className="ds-cfg-table__name">{source.name}</span>
          {capabilities.map((item) => (
            <span key={item.id} className="ds-cfg-chip" data-search-cap={item.id}>
              {t(item.key)}
            </span>
          ))}
          {source.selected ? (
            <span className="ds-cfg-tag" data-search-main>
              {t('settings.search.main')}
            </span>
          ) : null}
        </div>
        <span className={`ds-cfg-status ds-cfg-status--${configured ? 'ok' : 'idle'}`}>
          {statusLabel}
        </span>
        {source.note.trim() !== '' ? <p className="ds-cfg-hint">{source.note}</p> : null}
        {probe !== null ? (
          <p
            className={`ds-cfg-search-row__probe is-${probe.ok ? 'ok' : 'fail'}`}
            data-search-probe={source.id}
          >
            {probeLabel(probe, t)}
            {!probe.ok && probe.message.trim() !== '' ? ` · ${probe.message}` : ''}
          </p>
        ) : null}
      </div>
      <div className="ds-cfg-search-row__acts">
        {source.docs_url !== '' ? (
          <a className="ds-cfg-link" href={source.docs_url} target="_blank" rel="noreferrer">
            {t('settings.search.getKey')}
          </a>
        ) : null}
        <button
          type="button"
          className="ds-cfg-btn"
          disabled={testing}
          data-search-test={source.id}
          onClick={onTest}
        >
          {testing ? t('settings.search.testing') : t('settings.search.test')}
        </button>
        <button
          type="button"
          className="ds-cfg-btn ds-cfg-btn--primary"
          disabled={!selectable || selecting}
          title={selectable ? undefined : t('settings.search.configureHint')}
          data-search-select={source.id}
          onClick={onSelect}
        >
          {source.selected
            ? t('settings.search.main')
            : selecting
              ? t('settings.search.selecting')
              : t('settings.search.select')}
        </button>
      </div>
    </article>
  )
}

/**
 * Translate a backend failure code without guessing.
 *
 * Known codes map to a fixed phrase; `HTTP_4xx/5xx` keeps the numeric status;
 * an unknown code is shown verbatim so the user still sees the real reason.
 */
function failureReasonLabel(code: string, t: ReturnType<typeof useT>): string {
  if (code === '') {
    return t('settings.search.fail.unknown')
  }
  const key = searchFailureKey(code)
  if (key === null) {
    return code
  }
  if (key === 'settings.search.fail.http') {
    return t(key, { code: code.slice('HTTP_'.length) })
  }
  return t(key)
}

function attemptStatusLabel(attempt: SearchAttemptRecord, t: ReturnType<typeof useT>): string {
  const status = attemptStatus(attempt)
  if (status === 'ok') {
    return t('settings.search.attemptOk')
  }
  if (status === 'failed') {
    return t('settings.search.attemptFailed')
  }
  if (status === 'skipped') {
    return t('settings.search.attemptSkipped')
  }
  return t('settings.search.attemptUnknown')
}

export interface SearchTracePanelProps {
  trace: SearchOutcomeRecord
  nameOf: (id: string) => string
}

/**
 * Result of a real `POST /search`: one sentence naming the source that actually
 * returned results, plus an expandable per-stage trace. No fallback level or
 * reason is invented when the backend did not report it.
 */
export function SearchTracePanel({ trace, nameOf }: SearchTracePanelProps): JSX.Element {
  const t = useT()
  const failed = failedStages(trace)
  const hitName = trace.source === '' ? '' : nameOf(trace.source)
  let conclusion: string
  if (hitName === '') {
    conclusion =
      failed.length > 0 ? t('settings.search.traceNone') : t('settings.search.traceUnknown')
  } else if (!trace.degraded) {
    conclusion = t('settings.search.traceClean', { source: hitName })
  } else if (failed.length > 0) {
    const reasons = failed
      .map((stage) =>
        t('settings.search.failItem', {
          source: nameOf(stage.source),
          reason: failureReasonLabel(stage.code, t),
        })
      )
      .join(t('settings.search.reasonSeparator'))
    conclusion = t('settings.search.traceDegraded', {
      source: hitName,
      reasons,
      levels: failed.length,
    })
  } else {
    conclusion = t('settings.search.traceDegradedUnknown', { source: hitName })
  }

  return (
    <div className="ds-cfg-search-trace" data-search-trace data-search-source-used={trace.source}>
      <p className="ds-cfg-search-trace__conclusion" data-search-trace-conclusion>
        {conclusion}
      </p>
      <details className="ds-cfg-search-trace__details">
        <summary className="ds-cfg-search-trace__sum">
          {t('settings.search.traceDetails', { count: trace.attempt_details.length })}
        </summary>
        {trace.attempt_details.length === 0 ? (
          <p className="ds-cfg-hint">{t('settings.search.traceEmpty')}</p>
        ) : (
          <div className="ds-cfg-search-trace__rows">
            {trace.attempt_details.map((attempt, index) => (
              <div
                key={`${attempt.source}:${String(index)}`}
                className="ds-cfg-search-trace__row"
                data-search-attempt={attempt.source}
                data-search-attempt-status={attemptStatus(attempt) || 'unknown'}
              >
                <span className="ds-cfg-search-trace__name">{nameOf(attempt.source)}</span>
                <span>{attemptStatusLabel(attempt, t)}</span>
                <span>
                  {attempt.count === null
                    ? t('settings.search.unknownCount')
                    : t('settings.search.countValue', { count: attempt.count })}
                </span>
                <span>
                  {attempt.latency_ms === null
                    ? t('settings.search.unknownLatency')
                    : `${String(attempt.latency_ms)}ms`}
                </span>
                <span>
                  {attempt.error_code === ''
                    ? t('settings.search.noFailure')
                    : failureReasonLabel(attempt.error_code, t)}
                </span>
              </div>
            ))}
          </div>
        )}
      </details>
    </div>
  )
}

export interface SearchViewProps {
  sources: SearchSourcesState | null
  probes: Record<string, SearchProbeRecord>
  selectingId: string | null
  testingId: string | null
  loadError: UiError | null
  error: UiError | null
  notice: string | null
  /** Controlled query for the try-search field (optional so existing views keep working). */
  query?: string
  tracing?: boolean
  trace?: SearchOutcomeRecord | null
  traceError?: UiError | null
  onQueryChange?: (value: string) => void
  onRunSearch?: () => void
  onSelect: (id: string) => void
  onTest: (id: string) => void
  onRetry: () => void
  onGotoTools: () => void
}

export function SearchView({
  sources,
  probes,
  selectingId,
  testingId,
  loadError,
  error,
  notice,
  query = '',
  tracing = false,
  trace = null,
  traceError = null,
  onQueryChange,
  onRunSearch,
  onSelect,
  onTest,
  onRetry,
  onGotoTools,
}: SearchViewProps): JSX.Element {
  const t = useT()
  const rows = sources?.providers ?? []
  const chain = sources?.chain ?? []
  const nameOf = (id: string): string =>
    rows.find((item) => item.id === id)?.name ?? id

  return (
    <div className="ds-cfg-page ds-cfg-page--general ds-cfg-scroll" data-pane="search">
      <section className="ds-cfg-sec">
        <SectionHead
          eyebrow={t('settings.search.eyebrow')}
          title={t('settings.search.title')}
          hint={t('settings.search.hint')}
          actions={
            <button type="button" className="ds-cfg-btn" onClick={onRetry}>
              {t('common.retry')}
            </button>
          }
        />

        <ErrorBanner error={loadError} />
        <ErrorBanner error={error} />
        {notice !== null ? <p className="ds-cfg-notice">{notice}</p> : null}

        {loadError !== null ? (
          <button type="button" className="ds-cfg-btn" data-search-retry onClick={onRetry}>
            {t('common.retry')}
          </button>
        ) : sources === null ? (
          <p className="ds-cfg-empty">{t('settings.search.loading')}</p>
        ) : rows.length === 0 ? (
          <div className="ds-cfg-row" data-search-empty>
            <div>
              <p className="ds-cfg-row__label">{t('settings.search.empty')}</p>
            </div>
            <button
              type="button"
              className="ds-cfg-btn ds-cfg-btn--primary"
              data-search-goto-tools
              onClick={onGotoTools}
            >
              {t('settings.search.gotoTools')}
            </button>
          </div>
        ) : (
          <>
            <div className="ds-cfg-search-list" role="list">
              {rows.map((source) => (
                <SearchSourceRow
                  key={source.id}
                  source={source}
                  probe={probes[source.id] ?? null}
                  selecting={selectingId === source.id}
                  testing={testingId === source.id}
                  onSelect={() => onSelect(source.id)}
                  onTest={() => onTest(source.id)}
                />
              ))}
            </div>
            <div className="ds-cfg-search-chain" data-search-chain>
              <span className="ds-cfg-field__k">{t('settings.search.chain')}</span>
              <span className="ds-cfg-mono">
                {chain.length === 0
                  ? t('settings.search.chainEmpty')
                  : chain.map(nameOf).join(' → ')}
              </span>
            </div>
            <div className="ds-cfg-search-try" data-search-try>
              <span className="ds-cfg-field__k">{t('settings.search.tryLabel')}</span>
              <input
                className="ds-cfg-input"
                type="text"
                value={query}
                placeholder={t('settings.search.tryPlaceholder')}
                aria-label={t('settings.search.tryPlaceholder')}
                data-search-query
                onChange={(event) => onQueryChange?.(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === 'Enter' && !tracing) {
                    onRunSearch?.()
                  }
                }}
              />
              <button
                type="button"
                className="ds-cfg-btn ds-cfg-btn--primary"
                disabled={tracing || query.trim() === ''}
                data-search-run
                onClick={() => onRunSearch?.()}
              >
                {tracing ? t('settings.search.trying') : t('settings.search.tryAction')}
              </button>
            </div>
            <ErrorBanner error={traceError} />
            {trace !== null ? <SearchTracePanel trace={trace} nameOf={nameOf} /> : null}
          </>
        )}
      </section>
    </div>
  )
}

export interface PrimarySearchDeps {
  select: (id: string) => Promise<SearchSourcesState>
  putConfig: (key: string, value: string) => Promise<unknown>
}

/**
 * 「设为主用」要同时落在两处：搜索注册表（search.json，界面状态）与
 * config.yaml 的 web.search.primary（聊天主循环的优先级）。任一处失败都抛给
 * 调用方，绝不只写一半还提示成功。
 */
export async function applyPrimarySearchSource(
  id: string,
  deps: PrimarySearchDeps
): Promise<SearchSourcesState> {
  const next = await deps.select(id)
  await deps.putConfig('web.search.primary', id)
  return next
}

export default function SearchTab(): JSX.Element {
  const t = useT()
  const [sources, setSources] = useState<SearchSourcesState | null>(null)
  const [probes, setProbes] = useState<Record<string, SearchProbeRecord>>({})
  const [selectingId, setSelectingId] = useState<string | null>(null)
  const [testingId, setTestingId] = useState<string | null>(null)
  const [loadError, setLoadError] = useState<UiError | null>(null)
  const [error, setError] = useState<UiError | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [query, setQuery] = useState('')
  const [tracing, setTracing] = useState(false)
  const [trace, setTrace] = useState<SearchOutcomeRecord | null>(null)
  const [traceError, setTraceError] = useState<UiError | null>(null)

  const load = useCallback(async (signal?: AbortSignal): Promise<void> => {
    setLoadError(null)
    try {
      setSources(await fetchSearchSources(signal))
    } catch (caught) {
      if (signal?.aborted === true) {
        return
      }
      setSources(null)
      setLoadError(toUiError(caught))
    }
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    void load(controller.signal)
    return () => controller.abort()
  }, [load])

  const handleSelect = async (id: string): Promise<void> => {
    setSelectingId(id)
    setError(null)
    setNotice(null)
    try {
      const next = await applyPrimarySearchSource(id, {
        select: selectSearchSource,
        putConfig: putSystemConfig,
      })
      setSources(next)
      const name = next.providers.find((item) => item.id === id)?.name ?? id
      setNotice(t('settings.search.selectedNotice', { name }))
    } catch (caught) {
      setError(toUiError(caught))
    } finally {
      setSelectingId(null)
    }
  }

  const handleTest = async (id: string): Promise<void> => {
    setTestingId(id)
    setError(null)
    try {
      const result = await probeSearchSource(id)
      setProbes((current) => ({ ...current, [id]: result }))
    } catch (caught) {
      const ui = toUiError(caught)
      setProbes((current) => ({
        ...current,
        [id]: {
          source_id: id,
          ok: false,
          latency_ms: 0,
          status_code: ui.status > 0 ? ui.status : null,
          error_code: ui.code,
          message: ui.message,
          result_count: 0,
          had_key: false,
        },
      }))
    } finally {
      setTestingId(null)
    }
  }

  const handleRunSearch = async (): Promise<void> => {
    const text = query.trim()
    if (text === '') {
      return
    }
    setTracing(true)
    setTraceError(null)
    try {
      setTrace(await runWebSearch(text))
    } catch (caught) {
      setTrace(null)
      setTraceError(toUiError(caught))
    } finally {
      setTracing(false)
    }
  }

  return (
    <SearchView
      sources={sources}
      probes={probes}
      selectingId={selectingId}
      testingId={testingId}
      loadError={loadError}
      error={error}
      notice={notice}
      query={query}
      tracing={tracing}
      trace={trace}
      traceError={traceError}
      onQueryChange={setQuery}
      onRunSearch={() => void handleRunSearch()}
      onSelect={(id) => void handleSelect(id)}
      onTest={(id) => void handleTest(id)}
      onRetry={() => void load()}
      onGotoTools={() => settingsStore.setTab('tools')}
    />
  )
}
