import { useEffect, useMemo, useState } from 'react'
import type { JSX } from 'react'
import { patchCard } from '@/api/cards'
import type { SessionUsage } from '@/api/chat'
import type { MemberState, SnapshotRun } from '@/api/client'
import { formatCount } from '@/lib/chat/sessionUsage'
import { useMotion } from '@/stores/themeStore'
import { useT } from '@/i18n'
import {
  ROLE_IDS,
  type BoardMessage,
  type Card,
  type CardStatus,
  type RoleId,
} from '@/types/swarm'
import { KvIcon, RoleAvatar, type AvatarStatus } from '@/ui/assets'
import { Badge, Button, Input, SegmentedControl, Select, useToast } from '@/ui/primitives'
import {
  formatUnixTime,
  normalizeRoleId,
  resolveRoleLabel,
  type SwarmSubView,
} from './types'

export interface SwarmPaneProps {
  sessionId: string | null
  runs: readonly SnapshotRun[]
  board: readonly BoardMessage[]
  members: readonly MemberState[]
  usage: SessionUsage | null
  onSteerRole: (text: string, cardId?: string) => Promise<void> | void
  onRefreshSnapshot: () => Promise<void> | void
}

interface GraphNodeLayout {
  role: RoleId
  xPct: number
  yPct: number
}

const NODE_LAYOUTS: readonly GraphNodeLayout[] = [
  { role: 'architect', xPct: 50, yPct: 18 },
  { role: 'researcher', xPct: 17, yPct: 44 },
  { role: 'frontend', xPct: 39, yPct: 60 },
  { role: 'backend', xPct: 63, yPct: 60 },
  { role: 'security', xPct: 84, yPct: 44 },
  { role: 'docs', xPct: 24, yPct: 83 },
  { role: 'verifier', xPct: 76, yPct: 83 },
]

interface GraphFrame {
  id: string
  from: RoleId
  to: RoleId
  kind: 'message' | 'done' | 'waiting'
  text: string
  ts: number
}

type NodeState = 'idle' | 'working' | 'communicating' | 'waiting' | 'done'

function toAvatarStatus(state: NodeState): AvatarStatus {
  switch (state) {
    case 'working':
      return 'working'
    case 'communicating':
      return 'communicating'
    case 'waiting':
      return 'waiting'
    default:
      return 'idle'
  }
}

export function SwarmPane({
  sessionId,
  runs,
  board,
  members,
  usage,
  onSteerRole,
  onRefreshSnapshot,
}: SwarmPaneProps): JSX.Element {
  const t = useT()
  const { toast } = useToast()
  const motion = useMotion()

  const [subView, setSubView] = useState<SwarmSubView>('graph')
  const [selectedRole, setSelectedRole] = useState<RoleId>('architect')
  const [playing, setPlaying] = useState(true)
  const [speed, setSpeed] = useState<'1' | '2'>('1')
  const [isLive, setIsLive] = useState(true)
  const [frameIndex, setFrameIndex] = useState(0)
  const [steerInput, setSteerInput] = useState('')
  const [busyCardId, setBusyCardId] = useState<string | null>(null)

  const allCards = useMemo<Card[]>(() => {
    const out: Card[] = []
    for (const run of runs) {
      for (const wave of run.waves) {
        for (const card of wave.cards) {
          out.push(card)
        }
      }
    }
    return out
  }, [runs])

  const frames = useMemo<GraphFrame[]>(() => {
    const out: GraphFrame[] = []
    const sortedBoard = [...board].sort((a, b) => a.seq - b.seq)
    for (const msg of sortedBoard) {
      const from = normalizeRoleId(msg.author)
      const rawTarget = Array.isArray(msg.to_roles) && msg.to_roles.length > 0 ? msg.to_roles[0] : 'architect'
      const to = normalizeRoleId(rawTarget)
      const kind: GraphFrame['kind'] =
        msg.kind === 'review_result' || msg.kind === 'decision'
          ? 'done'
          : msg.kind === 'block' || msg.kind === 'question'
            ? 'waiting'
            : 'message'
      out.push({
        id: `board-${msg.seq}`,
        from,
        to: to === from ? (from === 'architect' ? 'backend' : 'architect') : to,
        kind,
        text: msg.body,
        ts: msg.created_at,
      })
    }
    if (out.length === 0) {
      for (const card of allCards) {
        const target = normalizeRoleId(card.role)
        if (target !== 'architect') {
          out.push({
            id: `card-${card.id}`,
            from: 'architect',
            to: target,
            kind: card.status === 'done' ? 'done' : card.status === 'blocked' ? 'waiting' : 'message',
            text: card.title,
            ts: card.updated_at || card.created_at,
          })
        }
      }
    }
    return out
  }, [board, allCards])

  useEffect(() => {
    if (isLive && frames.length > 0) {
      setFrameIndex(frames.length - 1)
    } else if (frames.length === 0) {
      setFrameIndex(0)
    }
  }, [frames.length, isLive])

  useEffect(() => {
    if (!playing || isLive || frames.length <= 1) {
      return
    }
    const intervalMs = speed === '2' ? 950 : 1900
    const id = window.setInterval(() => {
      setFrameIndex((prev) => {
        if (prev + 1 >= frames.length) {
          setIsLive(true)
          return frames.length - 1
        }
        return prev + 1
      })
    }, intervalMs)
    return () => window.clearInterval(id)
  }, [playing, isLive, frames.length, speed])

  const clampedIndex = frames.length > 0 ? Math.min(frameIndex, frames.length - 1) : 0
  const currentFrame = frames.length > 0 ? frames[clampedIndex] : null
  const visibleFrames = frames.slice(0, clampedIndex + 1)

  const nodeStateMap = useMemo(() => {
    const map: Record<RoleId, NodeState> = {
      architect: 'idle',
      researcher: 'idle',
      frontend: 'idle',
      backend: 'idle',
      security: 'idle',
      docs: 'idle',
      verifier: 'idle',
    }
    for (const card of allCards) {
      const r = normalizeRoleId(card.role)
      if (card.status === 'developing') {
        map[r] = 'working'
      } else if (card.status === 'blocked' && map[r] === 'idle') {
        map[r] = 'waiting'
      } else if (card.status === 'done' && map[r] === 'idle') {
        map[r] = 'done'
      }
    }
    if (currentFrame) {
      map[currentFrame.from] = currentFrame.kind === 'waiting' ? 'waiting' : 'communicating'
      map[currentFrame.to] = currentFrame.kind === 'done' ? 'done' : 'communicating'
    }
    return map
  }, [allCards, currentFrame])

  const boardColumns: ReadonlyArray<{
    id: Extract<CardStatus, 'contract' | 'developing' | 'review' | 'done'>
    label: string
  }> = [
    { id: 'contract', label: t('v5.swarm.colContract') },
    { id: 'developing', label: t('v5.swarm.colDeveloping') },
    { id: 'review', label: t('v5.swarm.colReview') },
    { id: 'done', label: t('v5.swarm.colDone') },
  ]

  const cardStatusOptions: ReadonlyArray<{ value: CardStatus; label: string }> = [
    { value: 'contract', label: t('v5.swarm.colContract') },
    { value: 'developing', label: t('v5.swarm.colDeveloping') },
    { value: 'review', label: t('v5.swarm.colReview') },
    { value: 'done', label: t('v5.swarm.colDone') },
    { value: 'blocked', label: t('v5.swarm.blocked') },
  ]

  const handleCardMove = async (cardId: string, nextStatus: CardStatus): Promise<void> => {
    if (!sessionId) {
      return
    }
    setBusyCardId(cardId)
    try {
      await patchCard(cardId, { status: nextStatus, session_id: sessionId })
      await onRefreshSnapshot()
    } catch (err) {
      toast({
        tone: 'danger',
        title: t('v5.swarm.moveCard'),
        description: err instanceof Error ? err.message : String(err),
      })
    } finally {
      setBusyCardId(null)
    }
  }

  const selectedCards = useMemo(
    () => allCards.filter((c) => normalizeRoleId(c.role) === selectedRole),
    [allCards, selectedRole]
  )
  const selectedMemberMeta = useMemo(
    () => members.find((m) => normalizeRoleId(m.role) === selectedRole) ?? null,
    [members, selectedRole]
  )
  const selectedHandoffs = useMemo(
    () => visibleFrames.filter((f) => f.from === selectedRole || f.to === selectedRole).length,
    [visibleFrames, selectedRole]
  )

  const layoutByRole = useMemo(() => {
    const record = {} as Record<RoleId, GraphNodeLayout>
    for (const item of NODE_LAYOUTS) {
      record[item.role] = item
    }
    return record
  }, [])

  const roleUsageRows = usage?.by_role ?? []
  const unknownText = t('v5.chat.telemetryUnknown')

  const kpiTotals = useMemo(() => {
    if (roleUsageRows.length === 0) {
      return { requests: null as number | null, totalTokens: null as number | null, cachedTokens: null as number | null }
    }
    let req = 0
    let tot: number | null = 0
    let cac: number | null = 0
    for (const row of roleUsageRows) {
      req += row.requests
      if (row.total_tokens !== null && row.total_tokens !== undefined && tot !== null) {
        tot += row.total_tokens
      } else {
        tot = null
      }
      if (row.cached_tokens !== null && row.cached_tokens !== undefined && cac !== null) {
        cac += row.cached_tokens
      } else {
        cac = null
      }
    }
    return { requests: req, totalTokens: tot, cachedTokens: cac }
  }, [roleUsageRows])

  return (
    <div className="ws-swarm-shell" data-paused={!playing ? 'true' : 'false'}>
      <div className="ws-swarm-subbar">
        <SegmentedControl
          size="sm"
          value={subView}
          onChange={(val) => setSubView(val as SwarmSubView)}
          options={[
            { value: 'graph', label: t('v5.swarm.subGraph'), icon: 'swarm' },
            { value: 'board', label: t('v5.swarm.subBoard'), icon: 'kanban' },
            { value: 'telemetry', label: t('v5.swarm.subTelemetry'), icon: 'tokens' },
          ]}
        />
        <Badge tone="neutral">{allCards.length}</Badge>
      </div>

      {subView === 'graph' ? (
        <div className="ws-graph-wrap">
          <div className="ws-graph-toolbar">
            <div className="ws-graph-transport">
              <Button
                size="xs"
                variant="secondary"
                iconOnly
                tooltip={playing ? t('v5.swarm.pause') : t('v5.swarm.play')}
                aria-label={playing ? t('v5.swarm.pause') : t('v5.swarm.play')}
                disabled={frames.length <= 1}
                onClick={() => {
                  if (playing) {
                    setPlaying(false)
                  } else {
                    setIsLive(false)
                    setPlaying(true)
                  }
                }}
              >
                <KvIcon name={playing ? 'pause' : 'play'} size={12} />
              </Button>
              <Button
                size="xs"
                variant="ghost"
                disabled={clampedIndex <= 0}
                onClick={() => {
                  setIsLive(false)
                  setPlaying(false)
                  setFrameIndex((i) => Math.max(0, i - 1))
                }}
              >
                &lt;
              </Button>
              <Button
                size="xs"
                variant="ghost"
                disabled={clampedIndex + 1 >= frames.length}
                onClick={() => {
                  setPlaying(false)
                  setFrameIndex((i) => Math.min(frames.length - 1, i + 1))
                }}
              >
                &gt;
              </Button>
            </div>

            <div className="ws-scrubber">
              <div className="ws-scrubber__meta">
                <span>
                  {frames.length > 0
                    ? t('v5.swarm.timelineStep', {
                        index: clampedIndex + 1,
                        total: frames.length,
                      })
                    : '0 / 0'}
                </span>
                <span>
                  {currentFrame
                    ? formatUnixTime(currentFrame.ts, unknownText)
                    : unknownText}
                </span>
              </div>
              <div className="ws-scrubber__track">
                <div className="ws-scrubber__rail">
                  <div
                    className="ws-scrubber__fill"
                    style={{
                      width:
                        frames.length <= 1
                          ? '100%'
                          : `${Math.round((clampedIndex / (frames.length - 1)) * 100)}%`,
                    }}
                  />
                </div>
                <div className="ws-scrubber__dots">
                  {frames.slice(-12).map((frame, idx) => {
                    const actualIndex = Math.max(0, frames.length - 12) + idx
                    const cls =
                      actualIndex === clampedIndex
                        ? 'ws-scrubber__dot is-current'
                        : actualIndex < clampedIndex
                          ? 'ws-scrubber__dot is-past'
                          : 'ws-scrubber__dot'
                    return <span key={frame.id} className={cls} />
                  })}
                </div>
              </div>
            </div>

            <SegmentedControl
              size="sm"
              value={speed}
              onChange={(v) => setSpeed(v as '1' | '2')}
              options={[
                { value: '1', label: '1x' },
                { value: '2', label: '2x' },
              ]}
            />

            <button
              type="button"
              className={`ws-live-btn${isLive ? ' is-live' : ''}`}
              onClick={() => {
                setIsLive(true)
                setPlaying(true)
                if (frames.length > 0) {
                  setFrameIndex(frames.length - 1)
                }
              }}
            >
              <span>●</span>
              <span>{isLive ? t('v5.swarm.live') : t('v5.swarm.goLive')}</span>
            </button>
          </div>

          <div className="ws-graph-stage-scroll">
            <div className="ws-graph-stage">
              <div className="ws-graph-grid-bg" />

              <svg className="ws-graph-svg" viewBox="0 0 680 390" preserveAspectRatio="none">
                {visibleFrames.slice(-6).map((frame, idx, list) => {
                  const fromPos = layoutByRole[frame.from]
                  const toPos = layoutByRole[frame.to]
                  const x1 = (fromPos.xPct / 100) * 680
                  const y1 = (fromPos.yPct / 100) * 390
                  const x2 = (toPos.xPct / 100) * 680
                  const y2 = (toPos.yPct / 100) * 390
                  const cx = (x1 + x2) / 2
                  const cy = Math.min(y1, y2) - 24
                  const d = `M ${x1} ${y1} Q ${cx} ${cy} ${x2} ${y2}`
                  const isNewest = idx === list.length - 1
                  const stroke =
                    frame.kind === 'done'
                      ? 'var(--status-ok)'
                      : frame.kind === 'waiting'
                        ? 'var(--status-warn)'
                        : 'var(--status-info)'
                  return (
                    <g key={frame.id}>
                      <path
                        d={d}
                        fill="none"
                        stroke={stroke}
                        strokeWidth={isNewest ? 2.2 : 1.3}
                        strokeDasharray={frame.kind === 'done' ? undefined : '5 4'}
                        opacity={isNewest ? 0.95 : 0.45}
                        className={isNewest ? 'ws-edge-active' : undefined}
                      />
                      {isNewest && playing && !motion.reduced ? (
                        <circle r="4" fill={stroke}>
                          <animateMotion dur="1.4s" repeatCount="indefinite" path={d} />
                        </circle>
                      ) : null}
                    </g>
                  )
                })}
              </svg>

              <div className="ws-graph-nodes">
                {NODE_LAYOUTS.map((node) => {
                  const state = nodeStateMap[node.role]
                  const isSelected = selectedRole === node.role
                  return (
                    <button
                      key={node.role}
                      type="button"
                      className={`ws-graph-node${isSelected ? ' is-selected' : ''}`}
                      data-node-state={state}
                      style={{ left: `${node.xPct}%`, top: `${node.yPct}%` }}
                      onClick={() => setSelectedRole(node.role)}
                    >
                      <RoleAvatar
                        role={node.role}
                        size={28}
                        status={toAvatarStatus(state)}
                        showStatus={state !== 'idle'}
                      />
                      <span className="ws-graph-node__label">{resolveRoleLabel(node.role, t)}</span>
                      <span className="ws-graph-node__state">{state}</span>
                    </button>
                  )
                })}
              </div>

              {currentFrame ? (
                <div className="ws-graph-bubbles">
                  <div
                    className={`ws-graph-bubble ws-graph-bubble--${currentFrame.kind}`}
                    style={{
                      left: `${(layoutByRole[currentFrame.from].xPct + layoutByRole[currentFrame.to].xPct) / 2}%`,
                      top: `${Math.max(12, Math.min(layoutByRole[currentFrame.from].yPct, layoutByRole[currentFrame.to].yPct) - 2)}%`,
                    }}
                  >
                    <span>
                      {resolveRoleLabel(currentFrame.from, t)} → {resolveRoleLabel(currentFrame.to, t)}:
                    </span>
                    <span>{currentFrame.text}</span>
                  </div>
                </div>
              ) : null}
            </div>

            {frames.length === 0 ? (
              <div style={{ fontSize: 12, color: 'var(--muted)', padding: '2px 4px' }}>
                {t('v5.swarm.emptyGraph')}
              </div>
            ) : null}

            <div className="ws-graph-detail">
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                  <RoleAvatar
                    role={selectedRole}
                    size={26}
                    status={toAvatarStatus(nodeStateMap[selectedRole])}
                    showStatus
                  />
                  <div>
                    <div style={{ fontWeight: 600, fontSize: 12.5 }}>
                      {resolveRoleLabel(selectedRole, t)}
                    </div>
                    <div className="kv-mono" style={{ fontSize: 11, color: 'var(--muted)' }}>
                      {selectedMemberMeta?.presence ?? unknownText} · {t('v5.swarm.handoffCount')}:{' '}
                      {selectedHandoffs}
                    </div>
                  </div>
                </div>
                <Badge tone={selectedCards.length > 0 ? 'info' : 'neutral'}>
                  {selectedCards[0]?.title ?? t('v5.swarm.noActiveTask')}
                </Badge>
              </div>

              <div className="ws-graph-steer-row">
                <div style={{ flex: 1 }}>
                  <Input
                    size="sm"
                    value={steerInput}
                    onChange={(e) => setSteerInput(e.target.value)}
                    placeholder={t('v5.chat.steerPlaceholder')}
                    disabled={!sessionId}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' && steerInput.trim() && sessionId) {
                        e.preventDefault()
                        void onSteerRole(steerInput.trim(), selectedCards[0]?.id)
                        setSteerInput('')
                      }
                    }}
                  />
                </div>
                <Button
                  size="sm"
                  variant="primary"
                  disabled={!sessionId || !steerInput.trim()}
                  onClick={() => {
                    if (steerInput.trim()) {
                      void onSteerRole(steerInput.trim(), selectedCards[0]?.id)
                      setSteerInput('')
                    }
                  }}
                >
                  <KvIcon name="guide" size={12} />
                  <span>{t('v5.chat.runSteer')}</span>
                </Button>
              </div>
            </div>
          </div>

          <div className="ws-graph-legend">
            <div className="ws-legend-items">
              <span className="ws-legend-item">
                <span className="ws-legend-line ws-legend-line--done" />
                <span>{t('v5.swarm.colDone')}</span>
              </span>
              <span className="ws-legend-item">
                <span className="ws-legend-line ws-legend-line--msg" />
                <span>{t('v5.swarm.handoffCount')}</span>
              </span>
              <span className="ws-legend-item">
                <span className="ws-legend-line ws-legend-line--wait" />
                <span>{t('v5.swarm.blocked')}</span>
              </span>
            </div>
          </div>
        </div>
      ) : null}

      {subView === 'board' ? (
        <div className="ws-board-wrap">
          <div className="ws-board-scroll">
            <div className="ws-pipeline-grid">
              {boardColumns.map((col, colIdx) => {
                const cardsInCol = allCards.filter((c) => {
                  const s = c.status ?? 'contract'
                  if (col.id === 'developing' && (s === 'blocked' || s === 'interrupted')) {
                    return true
                  }
                  return s === col.id
                })
                return (
                  <div key={col.id} className="ws-pipe-col">
                    <div className="ws-pipe-col__head">
                      <span>{col.label}</span>
                      <Badge tone="neutral">{cardsInCol.length}</Badge>
                      {colIdx < boardColumns.length - 1 ? (
                        <span className="ws-pipe-col__arrow" aria-hidden="true">
                          &gt;
                        </span>
                      ) : null}
                    </div>
                    <div className="ws-pipe-col__list">
                      {cardsInCol.length === 0 ? (
                        <div className="ws-tree-empty">{t('v5.swarm.noCards')}</div>
                      ) : (
                        cardsInCol.map((card) => {
                          const isDeveloping = card.status === 'developing'
                          const isBlocked =
                            card.status === 'blocked' || Boolean(card.blocked_reason)
                          return (
                            <div key={card.id} className="ws-pipe-card">
                              {isDeveloping ? (
                                <div className="ws-pipe-card__progress">
                                  <div className="ws-pipe-card__progress-fill" style={{ width: '100%' }} />
                                </div>
                              ) : null}
                              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
                                <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                                  <RoleAvatar role={card.role} size={20} />
                                  <span style={{ fontSize: 11.5, fontWeight: 600 }}>
                                    {resolveRoleLabel(card.role, t)}
                                  </span>
                                </span>
                                {isBlocked ? (
                                  <Badge tone="danger">{t('v5.swarm.blocked')}</Badge>
                                ) : null}
                              </div>
                              <div style={{ fontSize: 12.5, fontWeight: 500, color: 'var(--fg)' }}>
                                {card.title}
                              </div>
                              {card.blocked_reason || card.last_rejection_reason ? (
                                <div className="ws-pipe-card__handoff">
                                  {card.blocked_reason || card.last_rejection_reason}
                                </div>
                              ) : null}
                              <Select
                                size="sm"
                                value={card.status ?? 'contract'}
                                disabled={busyCardId === card.id || !sessionId}
                                onChange={(val) => void handleCardMove(card.id, val as CardStatus)}
                                groups={[{ options: cardStatusOptions }]}
                              />
                            </div>
                          )
                        })
                      )}
                    </div>
                  </div>
                )
              })}
            </div>
          </div>
        </div>
      ) : null}

      {subView === 'telemetry' ? (
        <div className="ws-pane-scroll">
          <div>
            <div style={{ fontSize: 13, fontWeight: 600, color: 'var(--fg)' }}>
              {t('v5.swarm.telemetryTitle')}
            </div>
            <div style={{ fontSize: 11.5, color: 'var(--muted)', marginTop: 2 }}>
              {t('v5.swarm.telemetryNote')}
            </div>
          </div>

          <div className="ws-kpi-row">
            <div className="ws-kpi-box">
              <span className="kv-muted" style={{ fontSize: 11 }}>
                {t('v5.swarm.colRequests')}
              </span>
              <span className="kv-mono" style={{ fontSize: 16, fontWeight: 600 }}>
                {kpiTotals.requests !== null ? formatCount(kpiTotals.requests) : unknownText}
              </span>
            </div>
            <div className="ws-kpi-box">
              <span className="kv-muted" style={{ fontSize: 11 }}>
                {t('v5.swarm.colTotal')}
              </span>
              <span className="kv-mono" style={{ fontSize: 16, fontWeight: 600 }}>
                {kpiTotals.totalTokens !== null ? formatCount(kpiTotals.totalTokens) : unknownText}
              </span>
            </div>
            <div className="ws-kpi-box">
              <span className="kv-muted" style={{ fontSize: 11 }}>
                {t('v5.swarm.colCached')}
              </span>
              <span className="kv-mono" style={{ fontSize: 16, fontWeight: 600 }}>
                {kpiTotals.cachedTokens !== null ? formatCount(kpiTotals.cachedTokens) : unknownText}
              </span>
            </div>
          </div>

          {roleUsageRows.length === 0 ? (
            <div className="ws-empty-state">
              <KvIcon name="tokens" size={18} />
              <span>{t('v5.swarm.noTelemetry')}</span>
            </div>
          ) : (
            <table className="ws-telemetry-table">
              <thead>
                <tr>
                  <th>{t('v5.swarm.colRole')}</th>
                  <th className="is-num">{t('v5.swarm.colRequests')}</th>
                  <th className="is-num">{t('v5.swarm.colInput')}</th>
                  <th className="is-num">{t('v5.swarm.colOutput')}</th>
                  <th className="is-num">{t('v5.swarm.colCached')}</th>
                  <th className="is-num">{t('v5.swarm.colTotal')}</th>
                </tr>
              </thead>
              <tbody>
                {roleUsageRows.map((row) => (
                  <tr key={row.role}>
                    <td>
                      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                        <RoleAvatar role={row.role} size={18} />
                        <span>{resolveRoleLabel(row.role, t)}</span>
                      </span>
                    </td>
                    <td className="is-num">{formatCount(row.requests)}</td>
                    <td className="is-num">
                      {row.prompt_tokens !== null && row.prompt_tokens !== undefined
                        ? formatCount(row.prompt_tokens)
                        : unknownText}
                    </td>
                    <td className="is-num">
                      {row.completion_tokens !== null && row.completion_tokens !== undefined
                        ? formatCount(row.completion_tokens)
                        : unknownText}
                    </td>
                    <td className="is-num">
                      {row.cached_tokens !== null && row.cached_tokens !== undefined
                        ? formatCount(row.cached_tokens)
                        : unknownText}
                    </td>
                    <td className="is-num">
                      {row.total_tokens !== null && row.total_tokens !== undefined
                        ? formatCount(row.total_tokens)
                        : unknownText}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      ) : null}
    </div>
  )
}

void ROLE_IDS
