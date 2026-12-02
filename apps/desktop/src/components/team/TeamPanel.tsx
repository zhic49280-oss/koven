/**
 * 右栏团队协作面板（P4-05，自包含）。
 *
 * 只接受 `{ sessionId?: string }`（额外可选 `onSteer` 用于把图文 steer 交给上层路由）；
 * 内部严格 3 页签 `Overview | Board | Members`，不包含 Graph。
 *
 * 数据链：
 * - `GET /sessions/{id}/snapshot` 校准卡/波次/成本/成员；
 * - 独立 `WsClient` 订阅 `tool.started` / `tool.completed` / `board.message.created` /
 *   `merge.updated` / `context.stale.detected`，事件直接进 `teamStore` 原子流；
 * - 卸载或切换会话时 `dispose()`，抽屉/选中态由 store 原子复位。
 *
 * 样式全部走 `var(--ds-*)` / `var(--role-*)`，并 import 本目录 `team.css`；
 * 不修改 App.tsx、workspaceStore 或任何共享样式。
 */

import { useCallback, useEffect, useMemo, useState } from 'react'
import type { JSX } from 'react'
import RoleAvatar from '@/components/sprites/RoleAvatar'
import { ROLE_SPRITES } from '@/components/sprites/spriteData'
import { ROLE_IDS } from '@/types/swarm'
import { ApiError, fetchSessionSnapshot, postJson } from '@/api/client'
import { WsClient } from '@/api/wsClient'
import type { WsConnectionState } from '@/api/wsClient'
import TeamBoard from './TeamBoard'
import TeamMembers from './TeamMembers'
import { CardDetailDrawer, ToolLogsDrawer } from './TeamDrawers'
import type { SteerPayload } from './steerTypes'
import {
  TEAM_TABS,
  TEAM_TAB_LABELS,
  formatClock,
  formatUsd,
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
} from '@/stores/teamStore'
import './team.css'

export interface TeamPanelProps {
  sessionId?: string
  /** 上层接入运行器后注入；未注入时 steer 只落本地时间线并明确提示。 */
  onSteer?: (payload: SteerPayload) => Promise<void> | void
}

type RunStatus = 'live' | 'planning' | 'paused' | 'blocked' | 'done' | 'idle'

const RUN_STATUS_LABELS: Record<RunStatus, string> = {
  live: 'Live',
  planning: 'Planning',
  paused: 'Paused',
  blocked: 'Blocked',
  done: 'Done',
  idle: 'Idle',
}

const CONNECTION_LABELS: Record<WsConnectionState, string> = {
  idle: '待命',
  connecting: '连接中',
  open: '已连接',
  reconnecting: '重连中',
  closed: '已断开',
}

const ACTIVITY_TAG_LABELS: Record<ActivityKindTag, string> = {
  'tool-start': '开始',
  'tool-result': '结果',
  message: '协作板',
  merge: '合并',
  stale: '锚点',
  steer: '你',
}

const STATUS_ACTIVITY: Record<RunStatus, string> = {
  live: 'thinking',
  planning: 'idle',
  paused: 'idle',
  blocked: 'blocked',
  done: 'done',
  idle: 'idle',
}

function describeError(error: unknown): string {
  if (error instanceof ApiError) {
    return `${error.code}：${error.message}`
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

function aggregateActivity(members: TeamMemberView[]): TeamMemberView['activity'] {
  if (members.some((member) => member.activity === 'blocked')) {
    return 'blocked'
  }
  const working = members.find(
    (member) =>
      member.activity === 'reading' ||
      member.activity === 'writing' ||
      member.activity === 'running_cmd' ||
      member.activity === 'searching' ||
      member.activity === 'thinking'
  )
  if (working !== undefined) {
    return working.activity
  }
  if (members.every((member) => member.activity === 'done')) {
    return 'done'
  }
  return 'idle'
}

function Overview({
  cards,
  members,
  activities,
  run,
  loading,
  error,
  sessionSelected,
  mergeQueue,
}: {
  cards: TeamCardView[]
  members: TeamMemberView[]
  activities: LiveActivity[]
  run: TeamRunView | null
  loading: boolean
  error: string | null
  sessionSelected: boolean
  mergeQueue: MergeQueueView[]
}): JSX.Element {
  const counts = useMemo(() => {
    const done = cards.filter((card) => card.column === 'done').length
    const blocked = cards.filter((card) => card.column === 'blocked').length
    const todo = cards.filter((card) => card.column === 'todo').length
    const working = cards.filter((card) => card.column === 'doing' || card.column === 'review').length
    return { done, blocked, todo, working, total: cards.length }
  }, [cards])

  const allActivity = aggregateActivity(members)
  const recent = activities.slice(0, 4)
  const activeCount = counts.working
  const total = counts.total
  const done = counts.done

  const segment = (value: number): string =>
    total === 0 ? '0%' : `${String(Math.round((value / total) * 100))}%`

  return (
    <div className="ds-overview">
      {error !== null ? <div className="ds-team-alert">{error}</div> : null}
      {loading ? <div className="ds-team-loading">正在加载团队状态…</div> : null}

      <section className="ds-section" aria-label="Run 进度">
        <div className="ds-team-kpis">
          <div className="ds-team-kpi ds-kpi-working">
            <span>执行中</span>
            <b>{counts.working}</b>
          </div>
          <div className="ds-team-kpi ds-kpi-blocked">
            <span>阻塞</span>
            <b>{counts.blocked}</b>
          </div>
          <div className="ds-team-kpi ds-kpi-done">
            <span>已完成</span>
            <b>{counts.done}</b>
          </div>
          <div className="ds-team-kpi ds-kpi-todo">
            <span>待处理</span>
            <b>{counts.todo}</b>
          </div>
        </div>

        <div className="ds-progress" aria-label={`完成 ${String(done)} / ${String(total)}`}>
          <i className="ds-progress-done" style={{ width: segment(counts.done) }} />
          <i className="ds-progress-working" style={{ width: segment(counts.working) }} />
          <i className="ds-progress-blocked" style={{ width: segment(counts.blocked) }} />
        </div>
        <div className="ds-run-summary-line">
          <span>
            Wave {run?.currentWave ?? 0} · {done}/{total} 张卡
          </span>
          <span className="ds-run-cost">{run === null ? '成本 —' : formatUsd(run.costUsd)}</span>
        </div>
      </section>

      <section className="ds-section" aria-label="Swarm 阵列">
        <div className="ds-sec-label">
          Swarm 阵列 <span className="tag">7 角色 + 全部</span>
        </div>
        <div className="ds-roster">
          <button
            type="button"
            className="ds-roster-tile ds-roster-all"
            data-roster-role="all"
            data-activity={allActivity}
            title="全部角色聚合视图"
            onClick={() => {
              teamStore.setTab('members')
            }}
          >
            <RoleAvatar role="all" size={32} activity={allActivity} />
            <span className="ds-roster-name">全部</span>
            <span className={`ds-roster-status ds-activity-${allActivity}`} aria-hidden="true" />
          </button>
          {ROLE_IDS.map((role) => {
            const member = members.find((item) => item.role === role)
            const activity = member?.activity ?? 'idle'
            return (
              <button
                type="button"
                key={role}
                className="ds-roster-tile"
                data-roster-role={role}
                data-activity={activity}
                title={`${ROLE_SPRITES[role].name} · ${member?.action ?? '待命中'}`}
                onClick={() => {
                  teamStore.focusMember(role)
                }}
              >
                <RoleAvatar role={role} size={32} activity={activity} />
                <span className="ds-roster-name">{ROLE_SPRITES[role].name}</span>
                <span className={`ds-roster-status ds-activity-${activity}`} aria-hidden="true" />
              </button>
            )
          })}
        </div>
      </section>

      <section className="ds-section" aria-label="实时动作流">
        <div className="ds-sec-label">
          Live Activity <span className="tag">WS 实时</span>
        </div>
        {recent.length === 0 ? (
          <div className="ds-team-empty ds-team-empty--inline" data-team-empty="activity">
            <span className="ds-team-empty-title">还没有实时工具事件</span>
            <span>Worker 触发工具调用后会在这里逐条出现。</span>
          </div>
        ) : (
          <ol className="ds-activity">
            {recent.map((activity) => (
              <li key={activity.id}>
                <button
                  type="button"
                  className="ds-activity-row"
                  data-activity-tag={activity.tag}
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
                    {ACTIVITY_TAG_LABELS[activity.tag]}
                  </span>
                  <span className="ds-activity-summary" title={activity.summary}>
                    {activity.summary}
                  </span>
                </button>
              </li>
            ))}
          </ol>
        )}
      </section>

      <section className="ds-section" aria-label="等待拆解">
        <div className="ds-sec-label">Run 摘要</div>
        {!sessionSelected ? (
          <p className="ds-team-hint">未选择 Swarm 会话；选择左栏会话后自动接入实时事件。</p>
        ) : total === 0 ? (
          loading ? null : (
            <div className="ds-team-empty ds-team-empty--inline" data-team-empty="planning">
              <span className="ds-team-empty-title">待命拆解中</span>
              <span>总控正在分析目标；拆卡完成后 Board 会立即填充。</span>
            </div>
          )
        ) : (
          <p className="ds-team-hint">
            {activeCount} active · {done}/{total} complete
            {run === null ? '' : ` · 预算 ${run.budgetUsd === null ? '未设置' : formatUsd(run.budgetUsd)}`}
          </p>
        )}
      </section>

      {mergeQueue.length > 0 ? <MergeQueueStrip items={mergeQueue} /> : null}
    </div>
  )
}

function MergeQueueStrip({ items }: { items: MergeQueueView[] }): JSX.Element {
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
      setNotice(action === 'retry' ? '已提交重试，等待 merge.updated 回执。' : '已通知 Architect 生成修复卡。')
    } catch (error) {
      setNotice(describeError(error))
    } finally {
      setBusyId(null)
    }
  }

  return (
    <section className="ds-section ds-merge-strip" aria-label="Merge Queue">
      <div className="ds-sec-label">
        Merge Queue <b className="ds-warn">{items.length}</b>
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
                冲突文件：<code>{item.conflictFiles.join('、')}</code>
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
                重试合并
              </button>
              <button
                type="button"
                className="ds-team-btn ds-team-btn--sm"
                disabled={busyId === item.id}
                onClick={() => {
                  void call(item.id, 'notify')
                }}
              >
                通知 Architect 解决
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

    const client = new WsClient({
      sessionId: current,
      sinceSeq: teamStore.getState().lastSeq,
      onEvent: (event) => {
        teamStore.ingestEvent(event)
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
      ? '0/0 · 等待总控拆解'
      : `${String(active)} active · ${String(done)}/${String(total)} complete · ${formatUsd(run?.costUsd ?? 0)}`

  return (
    <section
      className="ds-team-panel"
      data-team-panel
      data-session-id={sessionId ?? ''}
      data-run-status={status}
      aria-label="团队协作面板"
    >
      <header className="ds-team-head">
        <div className="ds-team-head-top">
          <div className="ds-team-head-title">
            <span className="ds-team-run-title" title={run?.title ?? ''}>
              {run?.title ?? '团队协作'}
            </span>
            <span className="ds-run-subline">{subline}</span>
          </div>
          <span className={`ds-run-pill ds-run-${status}`} data-run-status={status}>
            <i className={`ds-run-dot ds-activity-${STATUS_ACTIVITY[status]}`} aria-hidden="true" />
            {RUN_STATUS_LABELS[status]}
          </span>
        </div>

        <div className="ds-team-head-actions">
          <span className={`ds-conn ds-conn-${connection}`} title={`事件通道：${CONNECTION_LABELS[connection]}`}>
            <i aria-hidden="true" />
            {CONNECTION_LABELS[connection]}
          </span>
          <button
            type="button"
            className="ds-team-btn ds-team-btn--sm ds-logs-entry"
            onClick={() => {
              teamStore.openLogs(null)
            }}
          >
            Tool Logs <b>{toolLogs.length}</b>
          </button>
        </div>

        <nav className="ds-team-tabs" role="tablist" aria-label="右栏团队页签">
          {TEAM_TABS.map((item) => (
            <button
              key={item}
              type="button"
              role="tab"
              aria-selected={tab === item}
              aria-label={TEAM_TAB_LABELS[item]}
              data-team-tab={item}
              className={tab === item ? 'is-active' : ''}
              onClick={() => {
                teamStore.setTab(item)
              }}
            >
              <span>{TEAM_TAB_LABELS[item]}</span>
              {tabCount(item) === null ? null : <b className="ds-tab-count">{tabCount(item)}</b>}
            </button>
          ))}
        </nav>
      </header>

      <div className="ds-team-body" data-ds-team-body>
        <div className="ds-team-scroll">
          {tab === 'overview' ? (
            <Overview
              cards={cards}
              members={members}
              activities={activities}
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
            <button type="button" aria-label="关闭提示" onClick={closeSteerNotice}>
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
