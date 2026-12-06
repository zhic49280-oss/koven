/**
 * S12 用量读数 —— `docs/ui-redesign/koven-workspace.html` 的
 * `[data-usage-btn]` / `[data-usage-pop]`，状态与文案口径见
 * `docs/ui-redesign/koven-states.html` §26 与 `handoff.md` §8.3。
 *
 * 数据：`GET /sessions/{id}/usage`，只在三个时机读——会话切换、打开面板、
 * 每轮 run 结束（`runActive` 由真变假）。**不挂 setInterval**：这个接口每次
 * 都开一次 DB 连接（`api/session_usage.py` 的 `_load_usage`）。
 *
 * 格式化全部复用 `lib/chat/sessionUsage.ts`：常驻行的分段走 `usageMeter`
 * （它和 `formatUsageLine` 共用同一套数字/百分比规则），详情卡走
 * `usageDetailRows`。`used_tokens=null` 时整行不渲染，不写 `0/0`。
 */

import { useCallback, useEffect, useId, useRef, useState } from 'react'
import type { CSSProperties, JSX } from 'react'
import { useI18n } from '@/i18n'
import { fetchSessionUsage } from '@/api/chat'
import type { SessionUsage } from '@/api/chat'
import {
  formatRatioPercent,
  formatTokenCount,
  formatUpdatedAt,
  usageDetailRows,
  usageMeter,
} from '@/lib/chat/sessionUsage'
import { useComposerPopover } from './composerPopover'

export interface UsageReadoutProps {
  sessionId: string | null
  /** 本轮是否在跑；由真变假 = 刚结束一轮，读一次用量。 */
  runActive: boolean
  /** 输入区当前选中的模型名（只用于读屏摘要）。 */
  modelName: string
  /** `compression.max_context_ratio`；读不到配置时是 0.75 的兜底值。 */
  threshold: number
  /** 阈值来自真实配置还是兜底值（兜底时界面上标注「默认」）。 */
  thresholdFromConfig: boolean
  loadUsage?: (sessionId: string) => Promise<SessionUsage>
}

function timeOf(value: string): string {
  const formatted = formatUpdatedAt(value)
  const parts = formatted.split(' ')
  return parts.length > 1 ? parts[1] : formatted
}

export default function UsageReadout({
  sessionId,
  runActive,
  modelName,
  threshold,
  thresholdFromConfig,
  loadUsage = fetchSessionUsage,
}: UsageReadoutProps): JSX.Element | null {
  const { t } = useI18n()
  const popId = `${useId()}-usage`
  const { open, setOpen } = useComposerPopover(popId)

  const [usage, setUsage] = useState<SessionUsage | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [refreshing, setRefreshing] = useState(false)
  const alive = useRef(true)
  const button = useRef<HTMLButtonElement | null>(null)

  useEffect(() => {
    alive.current = true
    return () => {
      alive.current = false
    }
  }, [])

  const read = useCallback(
    async (id: string, mode: 'silent' | 'refresh'): Promise<void> => {
      if (mode === 'refresh') {
        setRefreshing(true)
      }
      try {
        const next = await loadUsage(id)
        if (!alive.current) {
          return
        }
        setUsage(next)
        setError(null)
      } catch (failure) {
        if (!alive.current) {
          return
        }
        // 已有数据就留着，只把失败原因摆出来；缺数据时整行本来就不渲染。
        setError(failure instanceof Error ? failure.message : String(failure))
      } finally {
        if (alive.current) {
          setRefreshing(false)
        }
      }
    },
    [loadUsage]
  )

  // 会话切换：读一次（新会话可能还没有任何调用，后端全 null）。
  useEffect(() => {
    if (sessionId === null) {
      setUsage(null)
      setError(null)
      return
    }
    setUsage(null)
    setError(null)
    void read(sessionId, 'silent')
    // read 依赖 loadUsage；这里只按会话重读。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sessionId])

  // 每轮结束读一次（不做定时轮询）。
  const wasRunning = useRef(runActive)
  useEffect(() => {
    if (wasRunning.current && !runActive && sessionId !== null) {
      void read(sessionId, 'silent')
    }
    wasRunning.current = runActive
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runActive, sessionId])

  // 打开面板读一次。
  useEffect(() => {
    if (open && sessionId !== null) {
      void read(sessionId, 'silent')
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open])

  // 点浮层外关闭。
  useEffect(() => {
    if (!open) {
      return
    }
    const onDocumentClick = (event: MouseEvent): void => {
      const target = event.target instanceof Element ? event.target : null
      if (
        target !== null &&
        (target.closest('[data-usage-pop]') !== null || target.closest('[data-usage-btn]') !== null)
      ) {
        return
      }
      setOpen(false)
    }
    document.addEventListener('click', onDocumentClick)
    return () => {
      document.removeEventListener('click', onDocumentClick)
    }
  }, [open, setOpen])

  useEffect(() => {
    if (!open) {
      return
    }
    const onKey = (event: globalThis.KeyboardEvent): void => {
      if (event.key === 'Escape') {
        setOpen(false)
        button.current?.focus({ preventScroll: true })
      }
    }
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('keydown', onKey)
    }
  }, [open, setOpen])

  const view = usageMeter(usage, threshold, modelName, t)
  if (view === null) {
    return null
  }

  const rows = usageDetailRows(usage, t)
  const window = usage?.context.window ?? null
  const thresholdText = t(
    thresholdFromConfig ? 'composer.usage.threshold' : 'composer.usage.thresholdDefault',
    { percent: formatRatioPercent(threshold) }
  )
  const updatedText =
    usage?.updated_at === null || usage?.updated_at === undefined
      ? t('composer.usage.noneYet')
      : t('composer.usage.updatedAt', { time: timeOf(usage.updated_at) })

  return (
    <>
      <button
        ref={button}
        type="button"
        className={`usage${view.unknown ? ' unknown' : view.over ? ' crit' : view.warn ? ' warn' : ''}`}
        data-usage-btn=""
        aria-expanded={open}
        aria-label={t('composer.usage.aria', { line: view.summary })}
        style={{ '--pct': view.fill, '--th': view.threshold } as CSSProperties}
        onClick={() => {
          setOpen(!open)
        }}
      >
        <span className="u-meter" aria-hidden="true">
          <i />
          <b />
        </span>
        <span className="u-pct">{view.percentText}</span>
        {view.cacheText !== null ? (
          <>
            <span className="u-sep" aria-hidden="true" />
            <span className="u-kv">
              <span>{t('composer.usage.cacheLabel')}</span>
              <b>{view.cacheText}</b>
            </span>
          </>
        ) : null}
        {view.speedText !== null ? (
          <>
            <span className="u-sep" aria-hidden="true" />
            <span className="u-kv">
              <b>{view.speedText}</b>
              <span>t/s</span>
            </span>
          </>
        ) : null}
      </button>

      <div
        data-usage-pop=""
        className={open ? 'on' : undefined}
        role="dialog"
        aria-label={t('composer.usage.cardTitle')}
      >
        <div className="up-hd">
          <b>{t('composer.usage.cardTitle')}</b>
          <span>{updatedText}</span>
        </div>
        <div className="up-bar-wrap">
          <div
            className="up-bar"
            style={{ '--pct': view.fill, '--th': view.threshold } as CSSProperties}
          >
            <i />
            <b />
          </div>
          <div className="up-scale">
            <span>0</span>
            <span className="th">{thresholdText}</span>
            <span>
              {window === null ? t('composer.usage.unknownWindowEdge') : formatTokenCount(window)}
            </span>
          </div>
        </div>
        {error !== null ? (
          <div className="up-err">
            <div className="inline-err" role="alert">
              {t('composer.usage.failed', { reason: error ?? '' })}
            </div>
          </div>
        ) : null}
        <div className="up-rows">
          {rows.map((row) => (
            <div className="up-row" key={row.key} data-testid={`usage-row-${row.key}`}>
              <dt>{row.label}</dt>
              <dd>
                {row.value}
                {row.sub !== undefined ? <small>{row.sub}</small> : null}
              </dd>
            </div>
          ))}
        </div>
        <div className="up-ft">
          <span>{t('composer.usage.note')}</span>
          <button
            type="button"
            disabled={refreshing}
            data-testid="usage-refresh"
            onClick={() => {
              if (sessionId !== null) {
                void read(sessionId, 'refresh')
              }
            }}
          >
            {refreshing ? t('composer.usage.refreshing') : t('composer.usage.refresh')}
          </button>
        </div>
      </div>
    </>
  )
}
