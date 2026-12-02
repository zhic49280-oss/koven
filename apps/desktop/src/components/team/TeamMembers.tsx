/**
 * Members 页签（P4-05）：7 角色卡 + 实时状态 + 当前动作 + 内联图文 Steer。
 *
 * 归档折叠只收纳「全部卡片已完成」的成员，避免把活跃成员藏进折叠区。
 */

import { useState } from 'react'
import type { JSX } from 'react'
import RoleAvatar from '@/components/sprites/RoleAvatar'
import { ROLE_SPRITES } from '@/components/sprites/spriteData'
import SteerComposer from './SteerComposer'
import type { SteerPayload } from './steerTypes'
import {
  ACTIVITY_STATUS_LABELS,
  selectFocusedRole,
  selectTeamMembers,
  selectTeamCards,
  teamStore,
  useTeam,
} from '@/stores/teamStore'
import type { TeamMemberView } from '@/stores/teamStore'

export interface TeamMembersProps {
  onSteer?: (payload: SteerPayload) => Promise<void> | void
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
  const [steerOpen, setSteerOpen] = useState(false)
  const sprite = ROLE_SPRITES[member.role]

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
      className={`ds-member-card${focused ? ' is-focused' : ''}`}
      data-member-role={member.role}
      data-member-activity={member.activity}
    >
      <div className="ds-member-head">
        <RoleAvatar role={member.role} size={32} activity={member.activity} />
        <div className="ds-member-id">
          <span className="ds-member-name">
            {sprite.name} <code>@{member.role}</code>
          </span>
          <span className="ds-member-model">{member.modelLabel}</span>
        </div>
        <span className={`ds-member-status ds-status-${member.activity}`}>
          {ACTIVITY_STATUS_LABELS[member.activity]}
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
          <span className="ds-member-idle">无绑定卡片</span>
        )}
        <span>
          {member.doneCount}/{member.cardCount} 完成
        </span>
        <button
          type="button"
          className="ds-team-btn ds-team-btn--ghost ds-team-btn--sm"
          onClick={() => {
            teamStore.openLogs(member.role)
          }}
        >
          Logs
        </button>
        <button
          type="button"
          className={`ds-team-btn ds-team-btn--sm${steerOpen ? ' is-active' : ''}`}
          aria-expanded={steerOpen}
          onClick={() => {
            setSteerOpen((open) => !open)
          }}
        >
          派话 Steer
        </button>
      </div>

      {steerOpen ? (
        <SteerComposer
          compact
          placeholder={`给 @${member.role} 发送实时调整指令，可 Ctrl+V 贴图`}
          onSend={send}
        />
      ) : null}
    </article>
  )
}

export default function TeamMembers({ onSteer }: TeamMembersProps): JSX.Element {
  const members = useTeam(selectTeamMembers)
  const cards = useTeam(selectTeamCards)
  const focusedRole = useTeam(selectFocusedRole)

  if (cards.length === 0) {
    return (
      <div className="ds-members">
        <div className="ds-team-hint ds-members-idle-hint">
          暂无绑定卡片；7 个角色待命，总控拆卡后会自动关联当前动作。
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
      <div className="ds-sec-label">活跃与待命成员</div>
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
          <summary>已完成归档成员（{archived.length}）</summary>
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
