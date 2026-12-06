/**
 * 05 · New member — `docs/ui-redesign/koven-states.html` §05.
 *
 * Look, duty and hue live in one step because the user is picking what a person
 * looks like: the 64px preview follows the shape immediately, and a hue that is
 * too close to an existing member is a *soft* warning that never blocks saving.
 * Hard errors stay on the field (name too short / duplicate).
 *
 * Roles are still the fixed 7-value `RoleId` enum and there is no "create member"
 * endpoint in this build, so `onCreate` is absent: the dialog keeps the whole
 * design and leaves the submit `data-wired="false"` + disabled.
 */

import { useState } from 'react'
import type { JSX } from 'react'
import Dialog from '../Dialog'
import FormField from '../FormField'
import { useToast } from '../Toast'
import { useT } from '@/i18n'
import Portrait from '@/ui/workspace/Portrait'
import { ROLE_IDS } from '@/types/swarm'
import type { RoleId } from '@/types/swarm'
import type { MessageKey } from '@/i18n/types'

interface ShapeSpec {
  id: RoleId | 'neutral'
  labelKey: MessageKey
}

const SHAPES: readonly ShapeSpec[] = [
  { id: 'architect', labelKey: 'states.newMember.shape.architect' },
  { id: 'researcher', labelKey: 'states.newMember.shape.researcher' },
  { id: 'frontend', labelKey: 'states.newMember.shape.frontend' },
  { id: 'backend', labelKey: 'roles.backend' },
  { id: 'security', labelKey: 'states.newMember.shape.security' },
  { id: 'docs', labelKey: 'states.newMember.shape.docs' },
  { id: 'verifier', labelKey: 'states.newMember.shape.verifier' },
  { id: 'neutral', labelKey: 'states.newMember.shape.neutral' },
]

const HUES: readonly { id: string; labelKey: MessageKey; color: string }[] = [
  { id: '200', labelKey: 'states.newMember.hue.cool', color: 'var(--accent)' },
  { id: '254', labelKey: 'states.newMember.hue.docs', color: 'var(--role-docs)' },
  { id: '58', labelKey: 'states.newMember.hue.amber', color: 'var(--role-architect)' },
]

const DUTY_KEYS: Record<RoleId, MessageKey> = {
  architect: 'settings.v2.roles.duty.architect',
  researcher: 'settings.v2.roles.duty.researcher',
  frontend: 'settings.v2.roles.duty.frontend',
  backend: 'settings.v2.roles.duty.backend',
  security: 'settings.v2.roles.duty.security',
  docs: 'settings.v2.roles.duty.docs',
  verifier: 'settings.v2.roles.duty.verifier',
}

const ROLE_LABEL_KEYS: Record<RoleId, MessageKey> = {
  architect: 'roles.architect',
  researcher: 'roles.researcher',
  frontend: 'roles.frontend',
  backend: 'roles.backend',
  security: 'roles.security',
  docs: 'roles.docs',
  verifier: 'roles.verifier',
}

export interface ModelOption {
  id: string
  label: string
}

export interface HueConflict {
  name: string
  /** Real delta in degrees between the chosen hue and the existing member. */
  delta: number
  /** A hue the design suggests that is far enough away. */
  suggestion: number
}

export interface NewMemberPayload {
  teamName: string
  models?: ModelOption[]
  /** Only when the caller really computed a close hue. */
  hueConflict?: HueConflict
  /** Absent = no create-member write path in this build. */
  onCreate?: (input: {
    name: string
    duty: RoleId | 'custom'
    shape: RoleId | 'neutral'
    hue: number
    modelId: string | null
  }) => Promise<void> | void
}

export interface NewMemberDialogProps extends NewMemberPayload {
  open: boolean
  onClose: () => void
}

export default function NewMemberDialog({
  open,
  onClose,
  teamName,
  models = [],
  hueConflict,
  onCreate,
}: NewMemberDialogProps): JSX.Element | null {
  const t = useT()
  const toast = useToast()
  const [name, setName] = useState('')
  const [duty, setDuty] = useState<RoleId | 'custom'>('backend')
  const [shape, setShape] = useState<RoleId | 'neutral'>('backend')
  const [hue, setHue] = useState('200')
  const [modelId, setModelId] = useState('')
  const [busy, setBusy] = useState(false)
  const [nameError, setNameError] = useState<string | null>(null)

  if (!open) {
    return null
  }

  const wired = onCreate !== undefined
  const trimmed = name.trim()
  const canSubmit = wired && !busy && trimmed.length >= 2
  const showHueWarning = hueConflict !== undefined && hue === '254'

  const submit = (): void => {
    if (trimmed.length < 2) {
      setNameError(t('states.newMember.nameEmpty'))
      return
    }
    if (!canSubmit || onCreate === undefined) {
      return
    }
    setBusy(true)
    setNameError(null)
    void (async () => {
      try {
        await onCreate({
          name: trimmed,
          duty,
          shape,
          hue: Number.parseInt(hue, 10),
          modelId: modelId.length === 0 ? null : modelId,
        })
        toast.success(t('states.newMember.doneTitle', { name: trimmed }))
        setName('')
        setBusy(false)
        // The design keeps the dialog open so the next one can be added right away.
      } catch (failure) {
        setNameError(failure instanceof Error ? failure.message : String(failure))
        setBusy(false)
      }
    })()
  }

  const shapeRole = shape === 'neutral' ? 'neutral' : shape

  return (
    <Dialog
      open={open}
      onClose={onClose}
      tone="accent"
      icon={
        <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.7">
          <circle cx="8" cy="7" r="2.8" />
          <path d="M2.8 16.4c.7-3 2.8-4.4 5.2-4.4s4.5 1.4 5.2 4.4" />
          <path d="M15.4 6v4.4M13.2 8.2h4.4" />
        </svg>
      }
      title={t('states.newMember.title')}
      subtitle={t('states.newMember.sub', { team: teamName })}
      wide
      dismissible={!busy}
      testId="kv-new-member"
      footerHint={t('states.newMember.footHint')}
      actions={
        <>
          <button type="button" className="btn ghost" data-close="" disabled={busy} onClick={onClose}>
            {t('common.cancel')}
          </button>
          <button
            type="button"
            className="btn pri"
            disabled={!canSubmit}
            data-wired={wired ? 'true' : 'false'}
            data-testid="kv-new-member-confirm"
            onClick={submit}
          >
            {t('states.newMember.confirm')}
          </button>
        </>
      }
    >
      <div style={{ display: 'grid', gridTemplateColumns: 'auto 1fr', gap: 14, alignItems: 'start' }}>
        <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 6 }}>
          <Portrait role={shapeRole} className="xl" />
          <span className="mono dim">64px</span>
        </div>
        <div style={{ display: 'grid', gap: 10 }}>
          <FormField
            id="kv-new-member-name"
            label={t('states.newMember.name')}
            required
            placeholder={t('states.newMember.namePlaceholder')}
            value={name}
            autoComplete="off"
            hint={t('states.newMember.nameHint', { name: trimmed.length > 0 ? trimmed : t('states.newMember.namePlaceholder') })}
            error={nameError ?? (name.length > 0 && trimmed.length < 2 ? t('states.newMember.nameShort') : null)}
            testId="kv-new-member-name"
            onChange={(value) => {
              setName(value)
              if (value.trim().length >= 2) {
                setNameError(null)
              }
            }}
          />
          <FormField
            id="kv-new-member-duty"
            as="select"
            label={t('states.newMember.duty')}
            value={duty}
            options={[
              ...ROLE_IDS.map((role) => ({
                value: role,
                label: `${t(ROLE_LABEL_KEYS[role])} · ${t(DUTY_KEYS[role])}`,
              })),
              { value: 'custom', label: t('states.newMember.dutyCustom') },
            ]}
            testId="kv-new-member-duty"
            onChange={(value) => {
              setDuty(value === 'custom' ? 'custom' : (value as RoleId))
            }}
          />
        </div>
      </div>

      <div className="field">
        <label>
          {t('states.newMember.shape')}
          <span className="hint" style={{ marginLeft: 'auto' }}>
            {t('states.newMember.shapeHint')}
          </span>
        </label>
        <div className="avatars" role="group" aria-label={t('states.newMember.shapeGroup')} data-testid="kv-new-member-shapes">
          {SHAPES.map((spec) => (
            <button
              key={spec.id}
              type="button"
              className="avb"
              aria-pressed={shape === spec.id}
              data-pt={spec.id}
              data-role={spec.id}
              onClick={() => {
                setShape(spec.id)
              }}
            >
              <Portrait role={spec.id} />
              <em>{t(spec.labelKey)}</em>
            </button>
          ))}
        </div>
      </div>

      <div className="field">
        <label>{t('states.newMember.hue')}</label>
        <div className="row" data-testid="kv-new-member-hues">
          {HUES.map((item) => (
            <button
              key={item.id}
              type="button"
              className="btn sm"
              data-hue={item.id}
              aria-pressed={hue === item.id}
              style={hue === item.id ? { borderColor: 'var(--accent)' } : undefined}
              onClick={() => {
                setHue(item.id)
              }}
            >
              <span style={{ width: 9, height: 9, borderRadius: '50%', background: item.color }} />
              {t(item.labelKey)}
            </button>
          ))}
        </div>
        {showHueWarning && hueConflict !== undefined ? (
          <div className="warnbox" data-testid="kv-new-member-hue-warn">
            <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.7">
              <path d="M8 2.6 14 13H2z" />
              <path d="M8 6v3M8 11h.01" />
            </svg>
            <span>{t('states.newMember.hueWarn', { name: hueConflict.name, delta: hueConflict.delta })}</span>
            <button
              type="button"
              className="fix"
              onClick={() => {
                setHue(String(hueConflict.suggestion))
              }}
            >
              {t('states.newMember.hueFix', { hue: hueConflict.suggestion })}
            </button>
          </div>
        ) : null}
      </div>

      <FormField
        id="kv-new-member-model"
        as="select"
        label={t('states.newMember.model')}
        value={modelId}
        options={[
          { value: '', label: t('states.newMember.modelInherit') },
          ...models.map((model) => ({ value: model.id, label: model.label })),
        ]}
        testId="kv-new-member-model"
        onChange={setModelId}
      />

      {wired ? null : (
        <p className="hint" data-testid="kv-unwired-note">
          {t('states.newMember.unwired')}
        </p>
      )}
    </Dialog>
  )
}
