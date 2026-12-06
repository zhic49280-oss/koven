/**
 * 角色与预设 — design screen `roles` (member list + 3-step editor + team presets).
 *
 * Real: the member list is `GET /roles`; 职责 › 能力 writes `tool_overrides`, 模型 writes
 * provider / model / reasoning_effort, 保存 sends one `PUT /roles/{role}`, and the team
 * preset cards apply `POST /team-presets/{id}/apply`. Portraits / accent colours are
 * display-only here (the patch has no colour field), so that step is disabled.
 */

import type { JSX } from 'react'
import { useEffect, useState } from 'react'
import type { CSSProperties } from 'react'
import { useI18n } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import type { RoleId } from '@/types/swarm'
import Portrait from '@/ui/workspace/Portrait'
import { Btn, Chip, PageHead, Panel, Row, Seg } from '../primitives'
import Modal from '../Modal'
import {
  applyTeamPreset,
  fetchProviders,
  fetchRoles,
  fetchTeamPresets,
  updateRole,
} from '@/api/settings'
import type { RolePatch, RoleProfileRecord } from '@/api/settings'
import { messageOf, useResource } from '../useConfig'
import { useToast } from '../context'

const ROLE_IDS: readonly RoleId[] = [
  'architect',
  'researcher',
  'frontend',
  'backend',
  'security',
  'docs',
  'verifier',
]

const CAPS: readonly { tool: string; labelKey: MessageKey; hintKey: MessageKey }[] = [
  { tool: 'read_file', labelKey: 'settings.v2.roles.cap.read', hintKey: 'settings.v2.roles.cap.read.hint' },
  { tool: 'write_file', labelKey: 'settings.v2.roles.cap.write', hintKey: 'settings.v2.roles.cap.write.hint' },
  { tool: 'run_command', labelKey: 'settings.v2.roles.cap.exec', hintKey: 'settings.v2.roles.cap.exec.hint' },
  { tool: 'web_extract', labelKey: 'settings.v2.roles.cap.web', hintKey: 'settings.v2.roles.cap.web.hint' },
]

const EFFORTS: readonly RoleProfileRecord['reasoning_effort'][] = ['low', 'medium', 'high']

/** The design's 8 forms: the 7 built-in members plus the neutral one. */
const FORMS = [...ROLE_IDS, 'neutral'] as const
/** Preset-strip previews: list 24 / card 40 / editor 64, never upscaled. */
const STRIP_SIZES = [24, 40, 64] as const
/** Colour options in the add dialog; the backend patch has no colour field. */
const HUES = ROLE_IDS.slice(0, 5)

type Form = (typeof FORMS)[number]

/** The strip previews the selected form; picking one is not wired, so neutral. */
const LOOK_FORM: Form = 'neutral'

type Step = 'look' | 'duty' | 'model'

interface Draft {
  provider_id: string
  model: string
  reasoning_effort: RoleProfileRecord['reasoning_effort']
  overrides: Record<string, boolean>
}

function draftOf(profile: RoleProfileRecord | undefined): Draft {
  return {
    provider_id: profile?.provider_id ?? '',
    model: profile?.model ?? '',
    reasoning_effort: profile?.reasoning_effort ?? 'medium',
    overrides: { ...(profile?.tool_overrides ?? {}) },
  }
}

export default function RolesPage(): JSX.Element {
  const { t } = useI18n()
  const toast = useToast()
  const rolesRes = useResource('settings-roles-page', (signal) => fetchRoles(signal))
  const providersRes = useResource('settings-roles-providers', (signal) => fetchProviders(signal))
  const presetsRes = useResource('settings-team-presets', (signal) => fetchTeamPresets(signal))

  const [selected, setSelected] = useState<RoleId>('architect')
  const [step, setStep] = useState<Step>('look')
  const [draft, setDraft] = useState<Draft>(draftOf(undefined))
  const [busy, setBusy] = useState(false)
  // Add-member dialog: filling it is real local state, but there is no endpoint
  // to create a member, so the two commit buttons stay `data-wired="false"`.
  const [addOpen, setAddOpen] = useState(false)
  const [addForm, setAddForm] = useState<Form>('neutral')
  const [addName, setAddName] = useState('')
  const [addDuty, setAddDuty] = useState('')
  const [addHue, setAddHue] = useState<RoleId>('backend')
  const [addCaps, setAddCaps] = useState<Record<string, boolean>>({
    read_file: true,
    write_file: true,
    run_command: false,
    web_extract: true,
  })

  const roles = rolesRes.data ?? []
  const profile = roles.find((item) => item.role === selected)
  const providers = (providersRes.data ?? []).filter((provider) => provider.enabled)
  const models = providers.find((provider) => provider.id === draft.provider_id)?.models ?? []

  useEffect(() => {
    setDraft(draftOf(profile))
  }, [profile])

  const save = async (): Promise<void> => {
    setBusy(true)
    try {
      const patch: RolePatch = {
        provider_id: draft.provider_id,
        model: draft.model,
        reasoning_effort: draft.reasoning_effort,
        tool_overrides: draft.overrides,
      }
      await updateRole(selected, patch)
      rolesRes.reload()
      toast.show(t('settings.v2.roles.saved'))
    } catch (caught) {
      toast.show(messageOf(caught))
    } finally {
      setBusy(false)
    }
  }

  const reset = (): void => {
    setDraft(draftOf(profile))
    setStep('look')
    rolesRes.reload()
  }

  const applyPreset = async (id: string): Promise<void> => {
    setBusy(true)
    try {
      await applyTeamPreset(id)
      rolesRes.reload()
      toast.show(t('settings.v2.roles.preset.applied'))
    } catch (caught) {
      toast.show(messageOf(caught))
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <PageHead
        eyebrow={t('settings.v2.roles.eyebrow')}
        title={t('settings.v2.roles.title')}
        desc={t('settings.v2.roles.desc')}
        actions={
          <>
            <Btn variant="ghost" onClick={reset} wired={!busy}>
              {t('settings.v2.roles.reset')}
            </Btn>
            <Btn variant="primary" onClick={() => void save()} wired={!busy && profile !== undefined}>
              {t('settings.v2.common.save')}
            </Btn>
          </>
        }
      />

      <div className="roles-layout">
        <aside className="member-list">
          <div className="ml-head">
            <b>{t('settings.v2.roles.members')}</b>
            <span>{t('settings.v2.roles.members.count', { count: roles.length })}</span>
          </div>
          {ROLE_IDS.map((role) => {
            const row = roles.find((item) => item.role === role)
            return (
              <button
                key={role}
                type="button"
                className="member"
                data-member={role}
                aria-current={selected === role}
                style={{ '--role': `var(--role-${role})` } as CSSProperties}
                onClick={() => {
                  setSelected(role)
                  setStep('look')
                }}
              >
                <span className="pt-frame">
                  <Portrait role={role} size="s48" />
                </span>
                <span>
                  <span className="nm">
                    {t(`roles.${role}` as MessageKey)}
                    <i className="color" />
                  </span>
                  <span className="duty">
                    {row === undefined ? t('settings.v2.common.unknown') : t(`settings.v2.roles.duty.${role}` as MessageKey)}
                  </span>
                </span>
              </button>
            )
          })}
          <div className="member-add">
            <button type="button" onClick={() => setAddOpen(true)}>
              {t('settings.v2.roles.add')}
            </button>
          </div>
        </aside>

        <section className="editor">
          <div className="editor-head">
            <span className="pt-frame" style={{ width: 54, height: 54, overflow: 'hidden' }}>
              <Portrait role={selected} size="s48" />
            </span>
            <div>
              <h2>{t(`roles.${selected}` as MessageKey)}</h2>
              <div className="sub">
                {t(`settings.v2.roles.duty.${selected}` as MessageKey)}
                {' · '}
                {profile === undefined ? t('settings.v2.common.unknown') : `${profile.provider_id || '—'} / ${profile.model || '—'}`}
              </div>
            </div>
            <div className="actions">
              <Chip>{t('settings.v2.roles.builtin')}</Chip>
            </div>
          </div>

          <div className="steps" role="tablist">
            {(
              [
                ['look', '1', 'settings.v2.roles.step.look'],
                ['duty', '2', 'settings.v2.roles.step.duty'],
                ['model', '3', 'settings.v2.roles.step.model'],
              ] as const
            ).map(([id, num, key]) => (
              <button
                key={id}
                type="button"
                className="step"
                role="tab"
                aria-selected={step === id}
                data-step={id}
                onClick={() => setStep(id)}
              >
                <span className="n">{num}</span>
                {t(key)}
              </button>
            ))}
          </div>

          <div className="step-body">
            {step === 'look' ? (
              <>
                <h3>{t('settings.v2.roles.look.title')}</h3>
                <p className="hint">{t('settings.v2.roles.look.hint')}</p>
                <div className="preset-grid">
                  {[0, 1, 2, 3, 4, 5, 6, 7].map((index) => (
                    <button
                      key={index}
                      type="button"
                      className="preset"
                      aria-pressed={index === 0}
                      aria-label={`${t('settings.v2.roles.look.shape')} ${index + 1}`}
                      disabled
                      data-wired="false"
                    >
                      <span className="n" style={{ font: '500 10px var(--font-mono)' }}>
                        {index + 1}
                      </span>
                      <span className="tick">✓</span>
                    </button>
                  ))}
                </div>
                <p className="hint" style={{ marginTop: 8 }}>
                  {t('settings.v2.roles.look.note')}
                </p>
                <div className="preset-strip">
                  {STRIP_SIZES.map((size) => (
                    <div className="sz" key={size}>
                      <Portrait
                        role={LOOK_FORM}
                        style={{ width: size, height: size, overflow: 'hidden' }}
                      />
                      {size}
                    </div>
                  ))}
                  <p className="note">{t('settings.v2.roles.look.strip.note')}</p>
                </div>
                <div className="swatches" style={{ marginTop: 14 }}>
                  {ROLE_IDS.map((role) => (
                    <button
                      key={role}
                      type="button"
                      className="swatch-btn"
                      aria-pressed={selected === role}
                      aria-label={t(`roles.${role}` as MessageKey)}
                      disabled
                      data-wired="false"
                      style={{ background: `var(--role-${role})` }}
                    />
                  ))}
                </div>
                {busy ? <p className="hint">{t('settings.v2.common.saving')}</p> : null}
              </>
            ) : null}

            {step === 'duty' ? (
              <>
                <h3>{t('settings.v2.roles.duty.title')}</h3>
                <p className="hint">{t('settings.v2.roles.duty.hint')}</p>
                <div className="grid2">
                  <div>
                    <span className="lbl-sm">{t('settings.v2.roles.duty.name')}</span>
                    <input
                      className="field w-full"
                      value={t(`roles.${selected}` as MessageKey)}
                      disabled
                      data-wired="false"
                      readOnly
                      aria-label={t('settings.v2.roles.duty.name')}
                    />
                  </div>
                  <div>
                    <span className="lbl-sm">{t('settings.v2.roles.duty.oneLine')}</span>
                    <input
                      className="field w-full"
                      value={t(`settings.v2.roles.duty.${selected}` as MessageKey)}
                      disabled
                      data-wired="false"
                      readOnly
                      aria-label={t('settings.v2.roles.duty.oneLine')}
                    />
                  </div>
                </div>
                <div style={{ marginTop: 14 }}>
                  <span className="lbl-sm">{t('settings.v2.roles.caps')}</span>
                  {CAPS.map((cap) => {
                    const on = draft.overrides[cap.tool] !== false
                    return (
                      <div className="cap-row" key={cap.tool}>
                        <span className="ic">
                          <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.4">
                            <path d="M3 8.5 6.5 12 13 4.5" />
                          </svg>
                        </span>
                        <span className="txt">
                          <b>{t(cap.labelKey)}</b>
                          <span>{t(cap.hintKey)}</span>
                        </span>
                        <Seg
                          ariaLabel={t(cap.labelKey)}
                          value={on ? 'allow' : 'deny'}
                          onChange={(next) => {
                            setDraft((prev) => ({
                              ...prev,
                              overrides: { ...prev.overrides, [cap.tool]: next === 'allow' },
                            }))
                          }}
                          options={[
                            { value: 'allow', label: t('settings.v2.roles.cap.allow') },
                            { value: 'deny', label: t('settings.v2.roles.cap.deny') },
                          ]}
                        />
                      </div>
                    )
                  })}
                </div>
                <div className="model-when" style={{ marginTop: 14 }}>
                  <b>{t('settings.v2.roles.duty.tools')}</b>
                  <br />
                  read_file · write_file · edit_file · search_code · web_search
                </div>
                <p className="hint" style={{ marginTop: 10 }}>
                  {t('settings.v2.roles.duty.note')}
                </p>
              </>
            ) : null}

            {step === 'model' ? (
              <>
                <h3>{t('settings.v2.roles.model.title')}</h3>
                <p className="hint">{t('settings.v2.roles.model.hint')}</p>
                <div className="grid2">
                  <div>
                    <span className="lbl-sm">{t('settings.v2.roles.model.provider')}</span>
                    <select
                      className="field w-full"
                      value={draft.provider_id}
                      aria-label={t('settings.v2.roles.model.provider')}
                      onChange={(event) => {
                        const provider = providers.find((item) => item.id === event.target.value)
                        setDraft((prev) => ({
                          ...prev,
                          provider_id: event.target.value,
                          model: provider?.models[0] ?? '',
                        }))
                      }}
                    >
                      <option value="">{t('settings.v2.models.r.follow')}</option>
                      {providers.map((provider) => (
                        <option key={provider.id} value={provider.id}>
                          {provider.name}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <span className="lbl-sm">{t('settings.v2.roles.model.model')}</span>
                    <select
                      className="field w-full"
                      value={draft.model}
                      aria-label={t('settings.v2.roles.model.model')}
                      onChange={(event) => {
                        setDraft((prev) => ({ ...prev, model: event.target.value }))
                      }}
                    >
                      {draft.model === '' ? <option value="">{t('settings.v2.models.r.follow')}</option> : null}
                      {models.map((model) => (
                        <option key={model} value={model}>
                          {model}
                        </option>
                      ))}
                    </select>
                  </div>
                </div>
                <div style={{ marginTop: 14 }}>
                  <span className="lbl-sm">{t('settings.v2.roles.model.effort')}</span>
                  <Seg
                    ariaLabel={t('settings.v2.roles.model.effort')}
                    value={draft.reasoning_effort}
                    onChange={(next) => {
                      setDraft((prev) => ({
                        ...prev,
                        reasoning_effort: next as RoleProfileRecord['reasoning_effort'],
                      }))
                    }}
                    options={EFFORTS.map((effort) => ({ value: effort, label: effort }))}
                  />
                </div>
                <div className="model-when">
                  <b>{t('settings.v2.roles.model.when')}</b>
                  <br />
                  {t('settings.v2.roles.model.when.body')}
                </div>
              </>
            ) : null}

            {rolesRes.error !== null ? (
              <Row
                label={<span>{rolesRes.error}</span>}
                ctl={
                  <Btn variant="ghost" onClick={rolesRes.reload}>
                    {t('settings.v2.common.retry')}
                  </Btn>
                }
              />
            ) : null}
          </div>
        </section>
      </div>

      <Panel
        title={t('settings.v2.roles.presets.title')}
        desc={t('settings.v2.roles.presets.desc')}
        tag={t('settings.v2.roles.presets.tag', { count: presetsRes.data?.length ?? 0 })}
        style={{ marginTop: 14 }}
      >
        {presetsRes.data === null || presetsRes.data.length === 0 ? (
          <div className="tpresets">
            <div className="preset-card">
              <span className="pc-top">{t('settings.v2.roles.presets.loading')}</span>
              <h3>{t('settings.v2.roles.presets.title')}</h3>
              <p>{presetsRes.error ?? t('settings.v2.roles.presets.none')}</p>
            </div>
          </div>
        ) : (
          <div className="tpresets">
            {presetsRes.data.map((preset) => (
              <button
                key={preset.id}
                type="button"
                className="preset-card"
                aria-pressed={false}
                data-preset-card={preset.id}
                disabled={busy}
                onClick={() => void applyPreset(preset.id)}
              >
                <span className="pc-top">{preset.builtin ? t('settings.v2.roles.presets.builtin') : preset.id}</span>
                <h3>{preset.name}</h3>
                <p>{preset.description}</p>
                <span className="act">{t('settings.v2.roles.presets.apply')}</span>
              </button>
            ))}
          </div>
        )}
      </Panel>

      <Modal
        open={addOpen}
        id="addDialog"
        title={t('settings.v2.roles.add.title')}
        onClose={() => setAddOpen(false)}
        footer={
          <>
            <Btn variant="ghost" onClick={() => setAddOpen(false)}>
              {t('settings.v2.common.cancel')}
            </Btn>
            <Btn wired={false} title={t('settings.v2.roles.add.unwired')}>
              {t('settings.v2.roles.add.draft')}
            </Btn>
            <Btn type="submit" variant="primary" wired={false} title={t('settings.v2.roles.add.unwired')}>
              {t('settings.v2.roles.add.submit')}
            </Btn>
          </>
        }
      >
        <div>
          <span className="lbl-sm">{t('settings.v2.roles.look.shape')}</span>
          <div className="preset-grid" id="addPresets">
            {FORMS.map((form, index) => (
              <button
                key={form}
                type="button"
                className="preset"
                aria-pressed={addForm === form}
                aria-label={`${t('settings.v2.roles.look.shape')} ${index + 1}`}
                data-addpreset={form}
                onClick={() => setAddForm(form)}
              >
                <Portrait role={form} style={{ width: '100%', height: '100%' }} />
                <span className="tick">✓</span>
              </button>
            ))}
          </div>
        </div>
        <div className="grid2">
          <div>
            <span className="lbl-sm">{t('settings.v2.roles.duty.name')}</span>
            <input
              className="field w-full"
              id="addName"
              value={addName}
              placeholder={t('settings.v2.roles.add.name.placeholder')}
              aria-label={t('settings.v2.roles.duty.name')}
              onChange={(event) => setAddName(event.target.value)}
            />
          </div>
          <div>
            <span className="lbl-sm">{t('settings.v2.roles.add.hue')}</span>
            <div className="swatches" id="addSwatches">
              {HUES.map((hue) => (
                <button
                  key={hue}
                  type="button"
                  className="swatch-btn"
                  aria-pressed={addHue === hue}
                  aria-label={t(`roles.${hue}` as MessageKey)}
                  data-addcolor={hue}
                  style={{ background: `var(--role-${hue})` }}
                  onClick={() => setAddHue(hue)}
                />
              ))}
            </div>
          </div>
        </div>
        <div>
          <span className="lbl-sm">{t('settings.v2.roles.duty.oneLine')}</span>
          <input
            className="field w-full"
            id="addDuty"
            value={addDuty}
            placeholder={t('settings.v2.roles.add.duty.placeholder')}
            aria-label={t('settings.v2.roles.duty.oneLine')}
            onChange={(event) => setAddDuty(event.target.value)}
          />
        </div>
        <div>
          <span className="lbl-sm">{t('settings.v2.roles.caps')}</span>
          <div className="seg" role="group" aria-label={t('settings.v2.roles.caps')} id="addCaps">
            {CAPS.map((cap) => {
              const on = addCaps[cap.tool] === true
              return (
                <button
                  key={cap.tool}
                  type="button"
                  aria-pressed={on}
                  onClick={() => setAddCaps((prev) => ({ ...prev, [cap.tool]: !on }))}
                >
                  {t(cap.labelKey)}
                </button>
              )
            })}
          </div>
        </div>
      </Modal>
    </>
  )
}
