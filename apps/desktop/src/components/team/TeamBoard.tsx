/**
 * Board 页签（P4-05）：5 状态分列 + 7 角色迷你精灵过滤轨。
 *
 * 列名严格为 todo / doing / review / done / blocked（卡片 contract→todo，
 * developing→doing，interrupted→blocked），不引入 Graph / 第 4 视图。
 */

import { useMemo } from 'react'
import type { JSX } from 'react'
import RoleAvatar from '@/components/sprites/RoleAvatar'
import { ROLE_SPRITES } from '@/components/sprites/spriteData'
import { ROLE_IDS } from '@/types/swarm'
import type { RoleId } from '@/types/swarm'
import {
  BOARD_COLUMN_LABELS,
  BOARD_COLUMN_ORDER,
  groupCardsByColumn,
  teamStore,
  useTeam,
  selectRoleFilter,
  selectTeamCards,
} from '@/stores/teamStore'

export default function TeamBoard(): JSX.Element {
  const cards = useTeam(selectTeamCards)
  const roleFilter = useTeam(selectRoleFilter)

  const countsByRole = useMemo(() => {
    const counts: Record<RoleId, number> = {
      architect: 0,
      researcher: 0,
      frontend: 0,
      backend: 0,
      security: 0,
      docs: 0,
      verifier: 0,
    }
    for (const card of cards) {
      counts[card.role] += 1
    }
    return counts
  }, [cards])

  const groups = useMemo(() => groupCardsByColumn(cards, roleFilter), [cards, roleFilter])

  if (cards.length === 0) {
    return (
      <div className="ds-team-empty" data-team-empty="board">
        <span className="ds-team-empty-title">暂无任务卡</span>
        <span>总控完成拆卡后，卡片会按状态出现在这里。</span>
      </div>
    )
  }

  return (
    <div className="ds-board" data-board-role-filter={roleFilter}>
      <div className="ds-role-rail" role="toolbar" aria-label="按角色过滤任务卡">
        <button
          type="button"
          className={`ds-role-chip${roleFilter === 'all' ? ' is-active' : ''}`}
          aria-pressed={roleFilter === 'all'}
          onClick={() => {
            teamStore.setRoleFilter('all')
          }}
        >
          <RoleAvatar role="all" size={24} activity="idle" />
          <span>全部</span>
          <b>{cards.length}</b>
        </button>
        {ROLE_IDS.map((role) => (
          <button
            type="button"
            key={role}
            className={`ds-role-chip${roleFilter === role ? ' is-active' : ''}`}
            aria-pressed={roleFilter === role}
            title={ROLE_SPRITES[role].name}
            onClick={() => {
              teamStore.setRoleFilter(role)
            }}
          >
            <RoleAvatar role={role} size={24} activity="idle" />
            <span>{ROLE_SPRITES[role].name}</span>
            <b>{countsByRole[role]}</b>
          </button>
        ))}
      </div>

      <div className="ds-board-columns">
        {BOARD_COLUMN_ORDER.map((column) => (
          <section
            key={column}
            className="ds-board-column"
            data-board-column={column}
            aria-label={BOARD_COLUMN_LABELS[column]}
          >
            <header className="ds-board-column-head">
              <span className={`ds-board-column-dot ds-col-${column}`} aria-hidden="true" />
              <span>{BOARD_COLUMN_LABELS[column]}</span>
              <b>{groups[column].length}</b>
            </header>
            <div className="ds-board-column-body">
              {groups[column].length === 0 ? (
                <p className="ds-board-column-empty">空</p>
              ) : (
                groups[column].map((card) => (
                  <article
                    key={card.id}
                    className="ds-task-card"
                    data-card-id={card.id}
                    data-card-status={card.status}
                    data-card-column={column}
                  >
                    <button
                      type="button"
                      className="ds-task-card-main"
                      onClick={() => {
                        teamStore.openCard(card.id)
                      }}
                    >
                      <span className={`ds-task-strip ds-col-${column}`} aria-hidden="true" />
                      <span className="ds-task-card-meta">
                        <span className="ds-task-card-id">#{card.id}</span>
                        <span className="ds-task-card-wave">Wave {card.wave}</span>
                      </span>
                      <span className="ds-task-card-title">{card.title}</span>
                      <span className="ds-task-card-foot">
                        <RoleAvatar role={card.role} size={24} activity="idle" />
                        <span className="ds-task-card-role">@{card.role}</span>
                        <span className="ds-task-card-evidence" title="证据数">
                          证据 {card.evidenceCount}
                        </span>
                      </span>
                    </button>
                  </article>
                ))
              )}
            </div>
          </section>
        ))}
      </div>
    </div>
  )
}
