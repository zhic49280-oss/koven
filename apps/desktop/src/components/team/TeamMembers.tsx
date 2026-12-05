/**
 * Members tab (P4-05): 7 role cards + live status + current action + inline guidance.
 *
 * The archive fold only holds members whose tasks are all done, so active members
 * are never hidden behind a disclosure.
 */

import { useState } from 'react'
import type { JSX } from 'react'
import RoleAvatar from '@/components/sprites/RoleAvatar'
import { useT } from '@/i18n'
import type { ActivityKind } from '@/types/swarm'
import SteerComposer from './SteerComposer'
import type { SteerPayload } from './steerTypes'
import {
  selectFocusedRole,
  selectTeamMembers,
  selectTeamCards,
  teamStore,
  useTeam,
} from '@/stores/teamStore'
import type { TeamMemberView } from '@/stores/teamStore'
import { steerSession } from '@/api/client'

export interface TeamMembersProps {
  onSteer?: (payload: SteerPayload) => Promise<void> | void
}

/** Activities that mean the member is actively working (breathing animation gate). */
const WORKING_ACTIVITIES: ReadonlySet<ActivityKind> = new Set<ActivityKind>([
  'reading',
  'writing',
  'running_cmd',
  'searching',
  'thinking',
])

export function isMemberWorking(activity: ActivityKind): boolean {
  return WORKING_ACTIVITIES.has(activity)
}

function MemberCard({
  member,
  focused,
  onSteer,
}: {
  member: TeamMemberView
  focused: boolean
  onSteer?: (payload: SteerPayload) => Promise<void> | void
}): JSX.Element {
  const t = useT()
  const [steerOpen, setSteerOpen] = useState(false)

  const send = async (
    body: string,
    attachments: SteerPayload['attachments']
  ): Promise<void> => {
    const payload: SteerPayload = {
      cardId: member.cardId,
      role: member.role,
      body,
      attachments,
    }
    let delivered = false
    if (onSteer !== undefined) {
      await onSteer(payload)
      delivered = true
    } else if (member.cardId) {
      // 没有上层注入时走真实接口：真的投给正在跑的 worker，而不是只在本机记一笔。
      const result = await steerSession(teamStore.getState().sessionId ?? '', body, member.cardId)
      delivered = result.ok
    }
    teamStore.addSteer({
      cardId: member.cardId,
      role: member.role,
      body,
      attachments,
      delivered,
    })
    setSteerOpen(false)
  }

  return (
    <article
      className={`ds-member-card${focused ? ' is-focused' : ''}${isMemberWorking(member.activity) ? ' is-working' : ''}`}
      data-member-role={member.role}
      data-member-activity={member.activity}
      data-member-working={isMemberWorking(member.activity) ? 'true' : 'false'}
    >
      <div className="ds-member-head">
        {/* presence comes from the same jobs snapshot as the roster: offline draws Zzz. */}
        <RoleAvatar
          role={member.role}
          size={32}
          activity={member.activity}
          offline={member.presence === 'offline'}
        />
        <div className="ds-member-id">
          <span className="ds-member-name">
            {t(`roles.${member.role}`)} <code>@{member.role}</code>
          </span>
          <span className="ds-member-model">{t('team.modelInherit')}</span>
        </div>
        <span className={`ds-member-status ds-status-${member.activity}`}>
          {t(`activity.${member.activity}`)}
        </span>
      </div>

      <p className="ds-member-action" title={member.action}>
        {member.action}
      </p>

      <div className="ds-member-meta">
        {member.cardId !== null ? (
          <button
            type="button"
            className="ds-member-link"
            onClick={() => {
              teamStore.openCard(member.cardId ?? '')
            }}
          >
            #{member.cardId}
          </button>
        ) : (
          <span className="ds-member-idle">{t('team.noCard')}</span>
        )}
        <span>{t('team.doneOf', { done: member.doneCount, total: member.cardCount })}</span>
        <button
          type="button"
          className="ds-team-btn ds-team-btn--ghost ds-team-btn--sm"
          onClick={() => {
            teamStore.openLogs(member.role)
          }}
        >
          {t('team.logs')}
        </button>
        <button
          type="button"
          className={`ds-team-btn ds-team-btn--sm${steerOpen ? ' is-active' : ''}`}
          aria-expanded={steerOpen}
          onClick={() => {
            setSteerOpen((open) => !open)
          }}
        >
          {t('team.steer')}
        </button>
      </div>

      {steerOpen ? (
        <SteerComposer
          compact
          placeholder={t('team.steerPlaceholder', { role: member.role })}
          onSend={send}
        />
      ) : null}
    </article>
  )
}

export default function TeamMembers({ onSteer }: TeamMembersProps): JSX.Element {
  const t = useT()
  const members = useTeam(selectTeamMembers)
  const cards = useTeam(selectTeamCards)
  const focusedRole = useTeam(selectFocusedRole)

  if (cards.length === 0) {
    return (
      <div className="ds-members">
        <div className="ds-team-hint ds-members-idle-hint">
          {t('team.membersIdle', { count: members.length })}
        </div>
        <div className="ds-member-list">
          {members.map((member) => (
            <MemberCard
              key={member.role}
              member={member}
              focused={focusedRole === member.role}
              onSteer={onSteer}
            />
          ))}
        </div>
      </div>
    )
  }

  const archived = members.filter(
    (member) => member.cardCount > 0 && member.doneCount === member.cardCount
  )
  const active = members.filter(
    (member) => !(member.cardCount > 0 && member.doneCount === member.cardCount)
  )

  return (
    <div className="ds-members">
      <div className="ds-sec-label">{t('team.activeMembers')}</div>
      <div className="ds-member-list">
        {active.map((member) => (
          <MemberCard
            key={member.role}
            member={member}
            focused={focusedRole === member.role}
            onSteer={onSteer}
          />
        ))}
      </div>

      {archived.length > 0 ? (
        <details className="ds-member-archive">
          <summary>{t('team.archived', { count: archived.length })}</summary>
          <div className="ds-member-list">
            {archived.map((member) => (
              <MemberCard
                key={member.role}
                member={member}
                focused={focusedRole === member.role}
                onSteer={onSteer}
              />
            ))}
          </div>
        </details>
      ) : null}
    </div>
  )
}
