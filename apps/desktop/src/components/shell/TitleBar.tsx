/**
 * 36px 自定义标题栏（P1-03）。
 *
 * 布局（docs/design/03 §2.1 / OD-01）：
 *   [logo 项目名 · 分支/Plain Dir 徽章] [当前会话标题] [连通灯 + token 占位] [原生 - □ × 留白]
 *
 * 硬约束：
 * - 高度固定 36px（``--ds-titlebar-h``），整条 ``-webkit-app-region: drag``；
 * - 右上角 ``- □ ×`` 占位宽 138px（``WINDOW_CONTROLS_RESERVED_PX``）由原生
 *   ``titleBarOverlay`` 绘制，网页侧必须留空，且 header 的 ``z-index`` 高于工作台，
 *   任何抽屉/弹层都不得覆盖（工作台的抽屉限定在各自 pane 的 ``overflow: hidden`` 内）；
 * - 内部所有可交互元素（按钮/链接/输入）强制 ``no-drag``，否则点不动。
 */

import { useEffect } from 'react'
import type { JSX } from 'react'
import { GitBranch, Settings, Sparkles } from 'lucide-react'
import { TITLEBAR_HEIGHT, WINDOW_CONTROLS_RESERVED_PX } from '../../../shared/titlebar'
import { useI18n } from '@/i18n'
import { settingsStore } from '@/stores/settingsStore'
import { evolutionStore, selectHasAppliedHistory, selectPendingCount, useEvolution } from '@/stores/evolutionStore'
import EvolutionDialog, { EvolutionToast } from '@/components/evolution/EvolutionDialog'
import brandMark from '@/assets/brand/koven-mark.png'

export type EngineConnectivity = 'connected' | 'connecting' | 'offline'

export interface TitleBarProps {
  /** 当前项目名（文件夹名）。 */
  projectName: string
  /** Git 分支名；``null`` 表示 Plain Dir（非 Git 目录）。 */
  branch: string | null
  /** 中间当前会话标题。 */
  sessionTitle: string
  /** 后端引擎连通状态：绿 / 黄 / 红。 */
  connectivity: EngineConnectivity
  /** 当前会话 token 用量（占位，P3 接入真实计数）。 */
  tokensUsed?: number
  /** 预算上限；``null`` 表示未知。 */
  tokenBudget?: number | null
  /** 冒烟截图专用：可视化 138px 留白，生产环境永远 false。 */
  debugReserved?: boolean
}

const CONNECTIVITY_KEY = {
  connected: 'titlebar.connected',
  connecting: 'titlebar.connecting',
  offline: 'titlebar.offline'
} as const

function formatTokens(value: number): string {
  return value.toLocaleString('en-US')
}

export default function TitleBar({
  projectName,
  branch,
  sessionTitle,
  connectivity,
  tokensUsed = 0,
  tokenBudget = null,
  debugReserved = false
}: TitleBarProps): JSX.Element {
  const { t } = useI18n()
  const pendingProposals = useEvolution(selectPendingCount)
  const hasAppliedHistory = useEvolution(selectHasAppliedHistory)
  const showEvolutionEntry = pendingProposals > 0 || hasAppliedHistory

  // 红点是全应用状态：在这里启动 30s 轮询（幂等），不依赖某个会话的 WS 连接。
  useEffect(() => {
    evolutionStore.start()
  }, [])

  return (
    <>
      <header className="ds-titlebar" data-ds-titlebar style={{ height: TITLEBAR_HEIGHT }}>
        <div className="ds-tb-left">
          <img className="ds-tb-logo" src={brandMark} alt="" aria-hidden="true" draggable={false} />
          <span className="ds-tb-project" title={projectName}>
            {projectName}
          </span>
          {branch === null ? (
            <span className="ds-tb-badge ds-tb-badge--plain" title={t('titlebar.folderHint')}>
              {t('titlebar.folder')}
            </span>
          ) : (
            <span className="ds-tb-badge" title={t('titlebar.branchHint', { branch })}>
              <GitBranch aria-hidden="true" className="size-3" />
              {branch}
            </span>
          )}
        </div>

        <div className="ds-tb-center">
          <span className="ds-tb-session" title={sessionTitle}>
            {sessionTitle}
          </span>
        </div>

        <div className="ds-tb-right ds-no-drag">
          <span
            className={`ds-engine ds-engine--${connectivity}`}
            role="status"
            aria-live="polite"
            title={t(CONNECTIVITY_KEY[connectivity])}
          >
            <span className="ds-engine-dot" aria-hidden="true" />
            {t(CONNECTIVITY_KEY[connectivity])}
          </span>
          {tokenBudget !== null && tokensUsed > 0 ? (
            <span className="ds-tb-tokens" title={t('titlebar.usage')}>
              {formatTokens(tokensUsed)} / {formatTokens(tokenBudget)}
            </span>
          ) : null}
          {showEvolutionEntry ? (
            <button
              type="button"
              className={`ds-tb-evo ds-no-drag${pendingProposals > 0 ? '' : ' ds-tb-evo--history'}`}
              onClick={() => evolutionStore.open()}
              aria-label={
                pendingProposals > 0
                  ? t('evolution.badgeAria', { count: pendingProposals })
                  : t('evolution.historyEntry')
              }
              title={
                pendingProposals > 0
                  ? t('evolution.badgeAria', { count: pendingProposals })
                  : t('evolution.historyEntry')
              }
              data-testid="evolution-badge"
            >
              <Sparkles aria-hidden="true" className="size-3" />
              {pendingProposals > 0 ? (
                <span className="ds-tb-evo__count">{pendingProposals > 99 ? '99+' : pendingProposals}</span>
              ) : null}
              {pendingProposals > 0 ? <span className="ds-tb-evo__dot" aria-hidden="true" /> : null}
            </button>
          ) : null}
          <button
            type="button"
            className="ds-tb-lang ds-no-drag"
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 4,
              background: 'transparent',
              border: '1px solid var(--ds-border)',
              borderRadius: 6,
              padding: '2px 6px',
              color: 'var(--ds-text-muted)',
              font: 'inherit',
              cursor: 'pointer'
            }}
            onClick={() => settingsStore.open('general')}
            title={t('settings.title')}
            aria-label={t('settings.title')}
          >
            <Settings aria-hidden="true" className="size-3" />
          </button>
        </div>

        {/* Reserved for native window controls. */}
        <div
          className={`ds-tb-reserved${debugReserved ? ' is-debug' : ''}`}
          data-ds-titlebar-reserved
          aria-hidden="true"
          style={{ width: WINDOW_CONTROLS_RESERVED_PX }}
        >
          {debugReserved ? <span>{WINDOW_CONTROLS_RESERVED_PX}px</span> : null}
        </div>
      </header>

      <EvolutionDialog />
      <EvolutionToast />
    </>
  )
}
