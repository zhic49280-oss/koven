/**
 * Right-side team panel (P4-05, self-contained).
 *
 * Accepts `{ sessionId?: string }` (plus an optional `onSteer` that hands image+text
 * guidance to the host router); strictly 3 tabs `Overview | Board | Members`, no Graph.
 *
 * Data flow:
 * - `GET /sessions/{id}/snapshot` hydrates tasks / rounds / cost / members;
 * - a dedicated `WsClient` subscribes to `tool.started` / `tool.completed` /
 *   `board.message.created` / `merge.updated` / `context.stale.detected`; events land
 *   directly in the `teamStore` atom stream;
 * - `dispose()` on unmount or session switch; drawers and selection reset atomically.
 *
 * All styling uses `var(--ds-*)` / `var(--role-*)` and the local `team.css`;
 * App.tsx, workspaceStore and shared styles are untouched.
 */

import { useCallback, useEffect, useMemo, useState } from 'react'
import type { JSX } from 'react'
import RoleAvatar, { ACTIVITY_LABEL_KEYS } from '@/components/sprites/RoleAvatar'
import { relativeTime } from '@/components/sidebar/format'
import { summarizeToolRun, summarizeToolRunText } from '@/components/chat/toolSummary'
import type { ToolCallView } from '@/components/chat/TranscriptFeed'
import { ROLE_IDS } from '@/types/swarm'
import { ApiError, advanceRun, fetchSessionSnapshot, mergeSession, postJson } from '@/api/client'
import { WsClient } from '@/api/wsClient'
import type { WsConnectionState } from '@/api/wsClient'
import { useT } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import TeamBoard from './TeamBoard'
import TeamMembers from './TeamMembers'
import { CardDetailDrawer, ToolLogsDrawer } from './TeamDrawers'
import type { SteerPayload } from './steerTypes'
import {
  LIVE_FEED_LIMIT,
  TEAM_TABS,
  actionFromSummary,
  cardStatusKey,
  formatClock,
  formatUsd,
  liveFeedActivities,
  resolveActivityCardTitle,
  runPhaseKey,
  sortMembersForRoster,
  splitRosterByPresence,
  selectConnection,
  selectMergeQueue,
  selectSteerNotice,
  selectTeamActivities,
  selectTeamCards,
  selectTeamError,
  selectTeamLoading,
  selectTeamMembers,
  selectTeamRun,
  selectTeamTab,
  selectToolLogs,
  teamStore,
  useTeam,
} from '@/stores/teamStore'
import type {
  ActivityKindTag,
  LiveActivity,
  MergeQueueView,
  TeamCardView,
  TeamMemberView,
  TeamRunView,
  ToolLogView,
} from '@/stores/teamStore'
import './team.css'

export interface TeamPanelProps {
  sessionId?: string
  /** Injected once the host wires a runner; without it guidance only lands on the local timeline. */
  onSteer?: (payload: SteerPayload) => Promise<void> | void
}

type RunStatus = 'live' | 'planning' | 'paused' | 'blocked' | 'done' | 'idle'

/** Snapshot poll interval used as a fallback when a backend event type does not exist. */
const SNAPSHOT_POLL_MS = 5_000

const RUN_STATUS_KEY: Record<RunStatus, MessageKey> = {
  live: 'status.live',
  planning: 'status.planning',
  paused: 'status.paused',
  blocked: 'status.blocked',
  done: 'status.done',
  idle: 'status.idle',
}

const CONNECTION_KEY: Record<WsConnectionState, MessageKey> = {
  idle: 'team.conn.idle',
  connecting: 'titlebar.connecting',
  open: 'titlebar.connected',
  reconnecting: 'team.conn.reconnecting',
  closed: 'team.conn.closed',
}

const ACTIVITY_TAG_KEY: Record<ActivityKindTag, MessageKey> = {
  'tool-start': 'activity.tag.start',
  'tool-result': 'activity.tag.result',
  message: 'activity.tag.message',
  merge: 'activity.tag.merge',
  stale: 'activity.tag.stale',
  steer: 'roles.you',
  card: 'activity.tag.card',
  run: 'activity.tag.run',
  wave: 'activity.tag.wave',
}

const TEAM_TAB_KEY: Record<(typeof TEAM_TABS)[number], MessageKey> = {
  overview: 'team.overview',
  board: 'team.board',
  members: 'team.members',
}

const STATUS_ACTIVITY: Record<RunStatus, string> = {
  live: 'thinking',
  planning: 'idle',
  paused: 'idle',
  blocked: 'blocked',
  done: 'done',
  idle: 'idle',
}

type TeamTab = (typeof TEAM_TABS)[number]

/** 与 `useT()` 同形的翻译函数，供纯函数测试直接注入字典。 */
export type TeamTranslate = (key: MessageKey, vars?: Record<string, string | number>) => string

/**
 * 队列表第二行：离线 → 「本会话未启用」；在线待命 → 「待命 · N 分钟前」
 * （lastActiveAt 为 null 时只显示「待命」，不编时间）；工作中 → 工具摘要/动作。
 */
export function memberSecondLine(
  member: TeamMemberView,
  t: TeamTranslate,
  toolSummary = ''
): string {
  if (member.presence === 'offline') {
    return t('team.memberOffline')
  }
  if (member.activity === 'idle') {
    if (member.lastActiveAt === null) {
      return t('activity.idle')
    }
    const rel = relativeTime(member.lastActiveAt)
    return t('team.memberIdleAgo', { time: t(rel.key, rel.vars) })
  }
  if (toolSummary.length > 0) {
    return toolSummary
  }
  if (member.action.length > 0) {
    return member.action
  }
  return t(ACTIVITY_LABEL_KEYS[member.activity])
}

/**
 * 切换页签时先收起日志抽屉：抽屉是 absolute 覆盖层，不关掉的话
 * 用户点了页签却仍停在日志上，看起来像「回不去」（P0-3）。
 */
function activateTab(tab: TeamTab): void {
  teamStore.closeLogs()
  teamStore.setTab(tab)
}

function describeError(error: unknown): string {
  if (error instanceof ApiError) {
    return `${error.code}: ${error.message}`
  }
  if (error instanceof Error) {
    return error.message
  }
  return String(error)
}

function runStatusOf(cards: TeamCardView[], run: TeamRunView | null): RunStatus {
  if (cards.length === 0) {
    return 'planning'
  }
  if (cards.some((card) => card.column === 'blocked')) {
    return 'blocked'
  }
  if (cards.every((card) => card.column === 'done')) {
    return 'done'
  }
  if (run !== null && (run.phase.toLowerCase().includes('paused') || run.status.toLowerCase().includes('paused'))) {
    return 'paused'
  }
  return 'live'
}


function Overview({
  cards,
  members,
  activities,
  toolLogs,
  run,
  loading,
  error,
  sessionSelected,
  mergeQueue,
  sessionId,
}: {
  cards: TeamCardView[]
  members: TeamMemberView[]
  activities: LiveActivity[]
  toolLogs: ToolLogView[]
  run: TeamRunView | null
  loading: boolean
  error: string | null
  sessionSelected: boolean
  mergeQueue: MergeQueueView[]
  sessionId?: string
}): JSX.Element {
  const t = useT()

  const counts = useMemo(() => {
    const done = cards.filter((card) => card.column === 'done').length
    const blocked = cards.filter((card) => card.column === 'blocked').length
    const todo = cards.filter((card) => card.column === 'todo').length
    const working = cards.filter((card) => card.column === 'doing' || card.column === 'review').length
    return { done, blocked, todo, working, total: cards.length }
  }, [cards])

  const recent = liveFeedActivities(activities, LIVE_FEED_LIMIT)
  const activeCount = counts.working
  const total = counts.total
  const done = counts.done

  // 每个角色最近的工具调用（真实 toolLogs 聚合；没有就返回空，绝不编数字）。
  const toolCallsByRole = useMemo(() => {
    const map = new Map<string, ToolCallView[]>()
    for (const log of toolLogs) {
      if (log.role === null) {
        continue
      }
      const calls = map.get(log.role) ?? []
      calls.push({
        key: log.id,
        name: log.tool,
        status: log.status,
        payload: log.durationMs === null ? {} : { duration_ms: log.durationMs },
      })
      map.set(log.role, calls)
    }
    return map
  }, [toolLogs])

  // 排序分三档（工作中 → 在线待命 → 离线），同档保持 ROLE_ORDER；7 个角色全部保留。
  const roster = useMemo(() => sortMembersForRoster(members), [members])
  const [offlineOpen, setOfflineOpen] = useState(false)
  const { shown, folded } = splitRosterByPresence(roster, offlineOpen)
  const onlineRoster = roster.filter((member) => member.presence === 'online')
  const allIdle = onlineRoster.length > 0 && onlineRoster.every((member) => member.activity === 'idle')

  const secondLine = (member: TeamMemberView): string => {
    const toolSummary =
      member.presence === 'offline' || member.activity === 'idle'
        ? ''
        : summarizeToolRunText(summarizeToolRun(toolCallsByRole.get(member.role) ?? []), t)
    return memberSecondLine(member, t, toolSummary)
  }

  const segment = (value: number): string =>
    total === 0 ? '0%' : `${String(Math.round((value / total) * 100))}%`

  return (
    <div className="ds-overview">
      {error !== null ? <div className="ds-team-alert">{error}</div> : null}
      {loading ? <div className="ds-team-loading">{t('team.loading')}</div> : null}

      <section className="ds-section" aria-label={t('team.runProgress')}>
        <div className="ds-team-kpis">
          <div className="ds-team-kpi ds-kpi-working">
            <span>{t('task.doing')}</span>
            <b>{counts.working}</b>
          </div>
          <div className="ds-team-kpi ds-kpi-blocked">
            <span>{t('task.blocked')}</span>
            <b>{counts.blocked}</b>
          </div>
          <div className="ds-team-kpi ds-kpi-done">
            <span>{t('task.done')}</span>
            <b>{counts.done}</b>
          </div>
          <div className="ds-team-kpi ds-kpi-todo">
            <span>{t('task.todo')}</span>
            <b>{counts.todo}</b>
          </div>
        </div>

        <div className="ds-progress" aria-label={t('team.progressAria', { done, total })}>
          <i className="ds-progress-done" style={{ width: segment(counts.done) }} />
          <i className="ds-progress-working" style={{ width: segment(counts.working) }} />
          <i className="ds-progress-blocked" style={{ width: segment(counts.blocked) }} />
        </div>
        <div className="ds-run-summary-line">
          <span>{t('team.roundLine', { wave: run?.currentWave ?? 0, done, total })}</span>
          <span className="ds-run-cost">
            {run === null ? t('team.costEmpty') : t('team.costValue', { value: formatUsd(run.costUsd) })}
          </span>
        </div>
      </section>

      <section className="ds-section" aria-label={t('team.roster')}>
        <div className="ds-sec-label">
          {t('team.roster')} <span className="tag">{t('team.rosterTag', { count: ROLE_IDS.length })}</span>
          <button
            type="button"
            className="ds-sec-link"
            data-testid="roster-open-members"
            title={t('team.rosterAllHint')}
            onClick={() => {
              activateTab('members')
            }}
          >
            {t('roles.all')} ›
          </button>
        </div>
        <div className="ds-roster" data-offline-folded={!offlineOpen && folded.length > 0 ? 'true' : 'false'}>
          {shown.map((member) => {
            const role = member.role
            const activity = member.activity
            const offline = member.presence === 'offline'
            const working = !offline && activity !== 'idle'
            const line = secondLine(member)
            return (
              <button
                type="button"
                key={role}
                className="ds-roster-tile"
                data-roster-role={role}
                data-activity={activity}
                data-presence={member.presence}
                data-member-state={offline ? 'offline' : working ? 'working' : 'idle'}
                data-testid="roster-tile"
                title={`${t(`roles.${role}`)} · ${line}`}
                onClick={() => {
                  teamStore.focusMember(role)
                }}
              >
                <RoleAvatar role={role} size={32} activity={activity} offline={offline} />
                <span className="ds-roster-main">
                  <span className="ds-roster-line">
                    <span className="ds-roster-name">{t(`roles.${role}`)}</span>
                    <span
                      className={`ds-roster-status ds-activity-${activity}${working ? ' is-working' : ''}${offline ? ' is-offline' : ''}`}
                      aria-hidden="true"
                    />
                  </span>
                  <span className="ds-roster-action" data-testid="roster-action">
                    {line}
                  </span>
                </span>
              </button>
            )
          })}
          {folded.length === 0 ? null : offlineOpen ? (
            <button
              type="button"
              className="ds-roster-fold ds-roster-fold--collapse"
              data-testid="roster-offline-collapse"
              onClick={() => {
                setOfflineOpen(false)
              }}
            >
              {t('team.offlineCollapse')}
            </button>
          ) : (
            <button
              type="button"
              className="ds-roster-fold"
              data-testid="roster-offline-fold"
              onClick={() => {
                setOfflineOpen(true)
              }}
            >
              {t('team.offlineFolded', { count: folded.length })}
            </button>
          )}
        </div>
        {allIdle ? (
          <p className="ds-roster-note" data-testid="roster-all-idle">
            {t('team.membersIdle', { count: onlineRoster.length })}
          </p>
        ) : null}
      </section>

      <section className="ds-section" aria-label={t('team.activityAria')}>
        <div className="ds-sec-label">
          {t('team.liveActivity')} <span className="tag">{t('team.liveTag')}</span>
        </div>
        {recent.length === 0 ? (
          <div className="ds-team-empty ds-team-empty--inline" data-team-empty="activity">
            <span className="ds-team-empty-title">{t('empty.noActivity')}</span>
            <span>{t('team.noActivityHint')}</span>
          </div>
        ) : (
          <ol className="ds-activity" data-testid="live-activity">
            {recent.map((activity) => {
              const member =
                activity.role !== null
                  ? t(`roles.${activity.role}`)
                  : activity.actor === 'user'
                    ? t('roles.you')
                    : activity.actor === 'system' || activity.actor.length === 0
                      ? t('team.actorSystem')
                      : activity.actor
              const actionText = ((): string => {
                if (activity.actionKey === undefined) {
                  return activity.action ?? actionFromSummary(activity.summary, activity.actor)
                }
                const vars: Record<string, string | number> = { ...(activity.actionVars ?? {}) }
                if (activity.fromStatus !== undefined) {
                  vars.from = t(cardStatusKey(activity.fromStatus))
                }
                if (activity.toStatus !== undefined) {
                  vars.to = t(cardStatusKey(activity.toStatus))
                }
                if (activity.runPhase !== undefined) {
                  const phaseKey = runPhaseKey(activity.runPhase)
                  vars.phase = phaseKey === null ? activity.runPhase : t(phaseKey)
                }
                return t(activity.actionKey, vars)
              })()
              const cardTitle = resolveActivityCardTitle(activity, cards)
              return (
                <li key={activity.id} data-testid="live-activity-row" data-activity-tag={activity.tag}>
                  <button
                    type="button"
                    className="ds-activity-row"
                    onClick={() => {
                      if (activity.cardId !== null) {
                        teamStore.openCard(activity.cardId)
                      } else if (activity.role !== null) {
                        teamStore.focusMember(activity.role)
                      }
                    }}
                  >
                    <span className="ds-activity-time">{formatClock(activity.ts)}</span>
                    <span className={`ds-activity-tag ds-tag-${activity.tag}`}>
                      {t(ACTIVITY_TAG_KEY[activity.tag])}
                    </span>
                    <span className="ds-activity-member">{member}</span>
                    <span className="ds-activity-action" title={actionText}>
                      {actionText}
                    </span>
                    {cardTitle === null ? null : (
                      <span className="ds-activity-card" title={cardTitle}>
                        {cardTitle}
                      </span>
                    )}
                  </button>
                </li>
              )
            })}
          </ol>
        )}
      </section>

      <section className="ds-section" aria-label={t('team.runSummary')}>
        <div className="ds-sec-label">{t('team.runSummary')}</div>
        {!sessionSelected ? (
          <p className="ds-team-hint">{t('team.noSession')}</p>
        ) : total === 0 ? (
          loading ? null : (
            <div className="ds-team-empty ds-team-empty--inline" data-team-empty="planning">
              <span className="ds-team-empty-title">{t('team.planning')}</span>
              <span>{t('team.planningHint')}</span>
            </div>
          )
        ) : (
          <p className="ds-team-hint">
            {t('team.runHint', { active: activeCount, done, total })}
            {run === null
              ? ''
              : ` · ${t('team.budget', {
                  value: run.budgetUsd === null ? t('team.budgetUnset') : formatUsd(run.budgetUsd),
                })}`}
          </p>
        )}
      </section>

      {sessionId === undefined ? null : <RunActions sessionId={sessionId} run={run} />}

      {mergeQueue.length > 0 ? <MergeQueueStrip items={mergeQueue} /> : null}
    </div>
  )
}

/** Run 级手动入口：启动验收 / 合入 main（B-D12，之前只能走 REST）。 */
function RunActions({ sessionId, run }: { sessionId: string; run: TeamRunView | null }): JSX.Element | null {
  const t = useT()
  const [busy, setBusy] = useState<'advance' | 'merge' | ''>('')
  const [notice, setNotice] = useState<string | null>(null)

  if (run === null) {
    return null
  }

  const reload = async (): Promise<void> => {
    const snapshot = await fetchSessionSnapshot(sessionId)
    teamStore.hydrateSnapshot(snapshot)
  }

  const advance = async (): Promise<void> => {
    setBusy('advance')
    setNotice(null)
    try {
      const result = await advanceRun(sessionId, run.id)
      setNotice(result.launched_verifiers > 0 ? t('team.advanceLaunched') : t('team.advanceDone'))
      await reload()
    } catch (error) {
      setNotice(describeError(error))
    } finally {
      setBusy('')
    }
  }

  const merge = async (): Promise<void> => {
    setBusy('merge')
    setNotice(null)
    try {
      const result = await mergeSession(sessionId, run.id)
      setNotice(result.status === 'merged' ? t('team.merged') : result.status)
      await reload()
    } catch (error) {
      setNotice(describeError(error))
    } finally {
      setBusy('')
    }
  }

  return (
    <div className="ds-run-actions">
      <button
        type="button"
        className="ds-btn-primary"
        data-run-advance
        disabled={busy !== '' || !['running', 'planning', 'contract_locked'].includes(run.phase)}
        onClick={() => void advance()}
      >
        {t('team.advance')}
      </button>
      <button
        type="button"
        className="ds-btn-quiet"
        data-run-merge
        disabled={busy !== '' || run.phase !== 'completed'}
        onClick={() => void merge()}
      >
        {t('team.merge')}
      </button>
      {notice === null ? null : <span className="ds-run-actions__note">{notice}</span>}
    </div>
  )
}

function MergeQueueStrip({ items }: { items: MergeQueueView[] }): JSX.Element {
  const t = useT()
  const [notice, setNotice] = useState<string | null>(null)
  const [busyId, setBusyId] = useState<number | null>(null)

  const call = async (id: number, action: 'retry' | 'notify'): Promise<void> => {
    setBusyId(id)
    setNotice(null)
    try {
      const path =
        action === 'retry'
          ? `/merges/${String(id)}/retry`
          : `/merges/${String(id)}/notify-architect`
      await postJson<Record<string, unknown>>(path, {})
      setNotice(action === 'retry' ? t('team.retrySent') : t('team.architectNotified'))
    } catch (error) {
      setNotice(describeError(error))
    } finally {
      setBusyId(null)
    }
  }

  return (
    <section className="ds-section ds-merge-strip" aria-label={t('team.mergeQueue')}>
      <div className="ds-sec-label">
        {t('team.mergeQueue')} <b className="ds-warn">{items.length}</b>
      </div>
      <div className="ds-merge-list">
        {items.map((item) => (
          <div className="ds-merge-item" key={`${String(item.id)}-${item.branch}`}>
            <div className="ds-merge-head">
              <span className="ds-merge-branch">
                {item.branch} → {item.targetBranch}
              </span>
              <span className={`ds-merge-status ds-merge-${item.status}`}>{item.status}</span>
            </div>
            {item.detail.length > 0 ? <p className="ds-merge-detail">{item.detail}</p> : null}
            {item.conflictFiles.length > 0 ? (
              <p className="ds-merge-files">
                {t('team.conflictFiles', { files: item.conflictFiles.join(', ') })}
              </p>
            ) : null}
            <div className="ds-merge-actions">
              <button
                type="button"
                className="ds-team-btn ds-team-btn--sm"
                disabled={busyId === item.id}
                onClick={() => {
                  void call(item.id, 'retry')
                }}
              >
                {t('team.retryMerge')}
              </button>
              <button
                type="button"
                className="ds-team-btn ds-team-btn--sm"
                disabled={busyId === item.id}
                onClick={() => {
                  void call(item.id, 'notify')
                }}
              >
                {t('team.notifyArchitect')}
              </button>
            </div>
          </div>
        ))}
      </div>
      {notice !== null ? <p className="ds-merge-notice">{notice}</p> : null}
    </section>
  )
}

export default function TeamPanel({ sessionId, onSteer }: TeamPanelProps): JSX.Element {
  const t = useT()
  const tab = useTeam(selectTeamTab)
  const cards = useTeam(selectTeamCards)
  const run = useTeam(selectTeamRun)
  const members = useTeam(selectTeamMembers)
  const activities = useTeam(selectTeamActivities)
  const toolLogs = useTeam(selectToolLogs)
  const mergeQueue = useTeam(selectMergeQueue)
  const loading = useTeam(selectTeamLoading)
  const error = useTeam(selectTeamError)
  const connection = useTeam(selectConnection)
  const steerNotice = useTeam(selectSteerNotice)

  const status = runStatusOf(cards, run)
  const total = cards.length
  const done = cards.filter((card) => card.column === 'done').length
  const active = cards.filter((card) => card.column === 'doing' || card.column === 'review').length
  const sessionSelected = sessionId !== undefined && sessionId.length > 0

  useEffect(() => {
    const current = sessionId ?? null
    teamStore.setSession(current)
    if (current === null) {
      return undefined
    }

    let alive = true
    teamStore.setLoading(true)
    void fetchSessionSnapshot(current)
      .then((snapshot) => {
        if (alive) {
          teamStore.hydrateSnapshot(snapshot)
        }
      })
      .catch((cause: unknown) => {
        if (alive) {
          teamStore.setLoading(false)
          teamStore.setError(describeError(cause))
        }
      })

    let refreshTimer: ReturnType<typeof setTimeout> | null = null
    const scheduleSnapshot = (): void => {
      if (refreshTimer !== null) {
        return
      }
      refreshTimer = setTimeout(() => {
        refreshTimer = null
        void fetchSessionSnapshot(current)
          .then((snapshot) => {
            if (alive) {
              teamStore.hydrateSnapshot(snapshot)
            }
          })
          .catch(() => undefined)
      }, 400)
    }

    // Fallback for events the backend never publishes (card creation / status, run start):
    // a slow snapshot poll keeps the board and run line on real data without inventing rows.
    let polling = false
    const pollTimer = setInterval(() => {
      if (polling) {
        return
      }
      polling = true
      void fetchSessionSnapshot(current)
        .then((snapshot) => {
          if (alive) {
            teamStore.hydrateSnapshot(snapshot)
          }
        })
        .catch(() => undefined)
        .finally(() => {
          polling = false
        })
    }, SNAPSHOT_POLL_MS)

    const client = new WsClient({
      sessionId: current,
      sinceSeq: teamStore.getState().lastSeq,
      onEvent: (event) => {
        teamStore.ingestEvent(event)
        // 卡片 / 波次 / 成本都是快照派生的，事件只带增量；任何事件后合并刷新一次，
        // 否则新建的卡永远不会进入看板（applyCardUpdate 只更新已存在的卡）。
        scheduleSnapshot()
      },
      onSnapshotRequired: async () => {
        const snapshot = await fetchSessionSnapshot(current)
        teamStore.hydrateSnapshot(snapshot)
      },
      onStateChange: (state) => {
        teamStore.setConnection(state)
      },
      onError: (cause) => {
        teamStore.setError(describeError(cause))
      },
    })
    client.connect()

    return () => {
      alive = false
      if (refreshTimer !== null) {
        clearTimeout(refreshTimer)
        refreshTimer = null
      }
      clearInterval(pollTimer)
      client.dispose()
    }
  }, [sessionId])

  const closeSteerNotice = useCallback(() => {
    teamStore.clearSteerNotice()
  }, [])

  const tabCount = (item: (typeof TEAM_TABS)[number]): number | null => {
    if (item === 'board') {
      return total
    }
    if (item === 'members') {
      return members.filter((member) => member.cardCount > 0).length
    }
    return null
  }

  const subline =
    total === 0
      ? t('team.sublineEmpty')
      : t('team.subline', {
          active,
          done,
          total,
          cost: formatUsd(run?.costUsd ?? 0),
        })

  return (
    <section
      className="ds-team-panel"
      data-team-panel
      data-session-id={sessionId ?? ''}
      data-run-status={status}
      aria-label={t('team.panelAria')}
    >
      <header className="ds-team-head">
        <div className="ds-team-head-top">
          <div className="ds-team-head-title">
            <span className="ds-team-run-title" title={run?.title ?? ''}>
              {run?.title ?? t('team.title')}
            </span>
            <span className="ds-run-subline">{subline}</span>
          </div>
          <span className={`ds-run-pill ds-run-${status}`} data-run-status={status}>
            <i className={`ds-run-dot ds-activity-${STATUS_ACTIVITY[status]}`} aria-hidden="true" />
            {t(RUN_STATUS_KEY[status])}
          </span>
        </div>

        <div className="ds-team-head-actions">
          <span
            className={`ds-conn ds-conn-${connection}`}
            title={t('team.connHint', { state: t(CONNECTION_KEY[connection]) })}
          >
            <i aria-hidden="true" />
            {t(CONNECTION_KEY[connection])}
          </span>
          <button
            type="button"
            className="ds-team-btn ds-team-btn--sm ds-logs-entry"
            data-testid="open-tool-logs"
            title={t('team.toolLogsHint')}
            onClick={() => {
              teamStore.openLogs(null)
            }}
          >
            <span className="ds-logs-entry-label">
              {t('team.toolLogsCount', { count: toolLogs.length })}
            </span>
          </button>
        </div>

        <nav className="ds-team-tabs" role="tablist" aria-label={t('team.tabsAria')}>
          {TEAM_TABS.map((item) => (
            <button
              key={item}
              type="button"
              role="tab"
              aria-selected={tab === item}
              aria-label={t(TEAM_TAB_KEY[item])}
              data-team-tab={item}
              className={tab === item ? 'is-active' : ''}
              onClick={() => {
                activateTab(item)
              }}
            >
              <span>{t(TEAM_TAB_KEY[item])}</span>
              {tabCount(item) === null ? null : <b className="ds-tab-count">{tabCount(item)}</b>}
            </button>
          ))}
        </nav>
      </header>

      <div className="ds-team-body" data-ds-team-body>
        <div className="ds-team-scroll">
          {tab === 'overview' ? (
            <Overview
              sessionId={sessionId}
              cards={cards}
              members={members}
              activities={activities}
              toolLogs={toolLogs}
              run={run}
              loading={loading}
              error={error}
              sessionSelected={sessionSelected}
              mergeQueue={mergeQueue}
            />
          ) : null}
          {tab === 'board' ? <TeamBoard /> : null}
          {tab === 'members' ? <TeamMembers onSteer={onSteer} /> : null}
        </div>

        {steerNotice !== null ? (
          <div className="ds-steer-notice" role="status">
            <span>{steerNotice}</span>
            <button type="button" aria-label={t('app.closeNotice')} onClick={closeSteerNotice}>
              ×
            </button>
          </div>
        ) : null}

        <CardDetailDrawer onSteer={onSteer} />
        <ToolLogsDrawer />
      </div>
    </section>
  )
}
