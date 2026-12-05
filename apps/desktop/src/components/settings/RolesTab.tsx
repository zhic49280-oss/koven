/** 配置中心 · 7 角色档案 / 团队预设 / 权限矩阵（od-04 + od-05）。 */

import { useCallback, useEffect, useMemo, useState } from 'react'
import type { CSSProperties, JSX } from 'react'
import { useT } from '@/i18n'
import RoleAvatar from '@/components/sprites/RoleAvatar'
import type { RoleId } from '@/types/swarm'
import {
  applyTeamPreset,
  fetchProviders,
  fetchRoleRevisions,
  fetchRoles,
  fetchTeamPresets,
  updateRole,
} from './settingsApi'
import type { ProviderRecord, RoleProfileRecord, RoleRevisions, TeamPresetRecord } from './settingsApi'
import {
  CAPABILITIES,
  CAPABILITY_TOOL,
  ROLE_IDS,
  createMatrixState,
  isCapabilityLocked,
  lockReasonKey,
  matrixDirtyCount,
  matrixPatches,
  saveNotice,
  toggleMatrixCell,
} from './settingsModel'
import type { Capability, MatrixState } from './settingsModel'
import { ErrorBanner, SectionHead, Switch, toUiError } from './SettingsBits'
import type { UiError } from './SettingsBits'
import SharedModelPicker from './ModelPicker'

const CARD_CAPABILITIES: readonly Capability[] = ['read', 'write', 'exec', 'search']

function roleLabelKey(role: RoleId): string {
  return `roles.${role}`
}

function capabilityLabelKey(capability: Capability): string {
  return `settings.cap.${capability}`
}

export interface RoleCardProps {
  profile: RoleProfileRecord
  providers: readonly ProviderRecord[]
  revision: string | undefined
  saving: boolean
  notice: { tone: 'ok' | 'fail'; text: string; code?: string } | null
  onModelChange: (providerId: string, model: string) => void
  onReasoningChange: (effort: RoleProfileRecord['reasoning_effort']) => void
  onToggleTool: (capability: Capability, next: boolean) => void
  onSaveInstructions: (text: string) => void
}

export function RoleCard({
  profile,
  providers,
  revision,
  saving,
  notice,
  onModelChange,
  onReasoningChange,
  onToggleTool,
  onSaveInstructions,
}: RoleCardProps): JSX.Element {
  const t = useT()
  const [draft, setDraft] = useState(profile.custom_instructions)
  const dirty = draft !== profile.custom_instructions

  return (
    <article
      className={`ds-role-card${profile.role === 'architect' ? ' is-primary' : ''}`}
      data-role={profile.role}
      data-revision={revision ?? ''}
      style={{ '--rc-tint': `var(--role-${profile.role})` } as CSSProperties}
    >
      <div className="ds-role-card__head">
        <RoleAvatar role={profile.role} size={32} activity="idle" />
        <div className="ds-role-card__id">
          <strong>{t(roleLabelKey(profile.role) as never)}</strong>
          <span>@{profile.role}</span>
        </div>
        <span className={`ds-cfg-tag ${profile.role === 'architect' ? 'is-top' : ''}`}>
          {profile.role === 'architect'
            ? t('settings.roles.primary')
            : isCapabilityLocked(profile.role, 'write')
              ? t('settings.roles.readonly')
              : t('settings.roles.readwrite')}
        </span>
        <div className="ds-role-card__model">
          <label className="sr-only" htmlFor={`model-${profile.role}`}>
            {t('settings.roles.model')}
          </label>
          <SharedModelPicker
            providers={providers}
            value={{ providerId: profile.provider_id, model: profile.model }}
            followMain
            providerClassName="ds-cfg-select"
            modelClassName="ds-cfg-select"
            providerTestId={`role-provider-${profile.role}`}
            modelTestId={`role-model-${profile.role}`}
            modelAttrs={{ id: `model-${profile.role}` }}
            onChange={(next) => onModelChange(next.providerId, next.model)}
          />
          <label className="sr-only" htmlFor={`reasoning-${profile.role}`}>
            {t('settings.roles.reasoning')}
          </label>
          <select
            id={`reasoning-${profile.role}`}
            className="ds-cfg-select"
            value={profile.reasoning_effort}
            aria-label={t('settings.roles.reasoning')}
            title={t('settings.roles.reasoningHint')}
            data-testid={`role-reasoning-${profile.role}`}
            onChange={(event) =>
              onReasoningChange(event.target.value as RoleProfileRecord['reasoning_effort'])
            }
          >
            <option value="low">{t('composer.reasoning.low')}</option>
            <option value="medium">{t('composer.reasoning.medium')}</option>
            <option value="high">{t('composer.reasoning.high')}</option>
          </select>
        </div>
      </div>

      <div className="ds-role-card__tools">
        {CARD_CAPABILITIES.map((capability) => {
          const locked = isCapabilityLocked(profile.role, capability)
          const enabled = profile.tool_overrides[CAPABILITY_TOOL[capability]] ?? !locked
          return (
            <span key={capability} className={`ds-role-tool${locked ? ' is-locked' : ''}`}>
              <span className="ds-role-tool__label">{t(capabilityLabelKey(capability) as never)}</span>
              <Switch
                checked={locked ? false : enabled}
                disabled={locked}
                label={locked ? t(lockReasonKey(profile.role, capability) as never) : t(capabilityLabelKey(capability) as never)}
                onChange={(next) => onToggleTool(capability, next)}
              />
            </span>
          )
        })}
      </div>

      {CARD_CAPABILITIES.some((capability) => isCapabilityLocked(profile.role, capability)) ? (
        <p className="ds-role-lock">
          {Array.from(
            new Set(
              CARD_CAPABILITIES.filter((capability) => isCapabilityLocked(profile.role, capability)).map(
                (capability) => t(lockReasonKey(profile.role, capability) as never)
              )
            )
          ).join(' · ')}
        </p>
      ) : null}

      <div className="ds-role-card__instructions">
        <textarea
          id={`instructions-${profile.role}`}
          value={draft}
          rows={1}
          aria-label={t('settings.roles.instructions')}
          title={revision !== undefined ? t('settings.roles.revision', { sha: revision.slice(0, 8) }) : undefined}
          placeholder={t('settings.roles.instructionsPlaceholder')}
          onChange={(event) => setDraft(event.target.value)}
        />
        <button
          type="button"
          className="ds-cfg-btn ds-cfg-btn--primary"
          disabled={saving || !dirty}
          onClick={() => onSaveInstructions(draft)}
        >
          {saving ? t('settings.roles.saving') : t('common.save')}
        </button>
        {notice !== null ? (
          <span className={`ds-role-notice is-${notice.tone}`} title={notice.text}>
            {notice.text}
            {notice.code !== undefined ? ` · ${notice.code}` : ''}
          </span>
        ) : null}
      </div>
    </article>
  )
}

export interface PermissionMatrixProps {
  state: MatrixState
  saving: boolean
  error: UiError | null
  notice: string | null
  onToggle: (role: RoleId, capability: Capability) => void
  onSave: () => void
  onReset: () => void
}

export function PermissionMatrix({
  state,
  saving,
  error,
  notice,
  onToggle,
  onSave,
  onReset,
}: PermissionMatrixProps): JSX.Element {
  const t = useT()
  const dirtyCount = matrixDirtyCount(state)
  return (
    <section className="ds-cfg-sec ds-cfg-matrix" aria-label={t('settings.matrix.title')}>
      <SectionHead
        eyebrow={t('settings.matrix.eyebrow')}
        title={t('settings.matrix.title')}
        count={t('settings.matrix.dirty', { count: dirtyCount })}
        hint={t('settings.matrix.hint')}
        actions={
          <>
            <button type="button" className="ds-cfg-btn" onClick={onReset} disabled={dirtyCount === 0 || saving}>
              {t('settings.matrix.reset')}
            </button>
            <button
              type="button"
              className="ds-cfg-btn ds-cfg-btn--primary"
              onClick={onSave}
              disabled={dirtyCount === 0 || saving}
            >
              {saving ? t('settings.matrix.saving') : t('common.save')}
            </button>
          </>
        }
      />
      <ErrorBanner error={error} />
      {notice !== null ? <p className="ds-cfg-notice">{notice}</p> : null}
      <div className="ds-cfg-matrix__wrap ds-cfg-scroll">
        <table className="ds-matrix">
          <thead>
            <tr>
              <th scope="col">{t('settings.matrix.role')}</th>
              {CAPABILITIES.map((capability) => (
                <th key={capability} scope="col">
                  {t(capabilityLabelKey(capability) as never)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {ROLE_IDS.map((role) => (
              <tr key={role}>
                <td>
                  <span className="ds-matrix__role">
                    <RoleAvatar role={role} size={24} activity="idle" />
                    <span>
                      <b>{t(roleLabelKey(role) as never)}</b>
                      <em>@{role}</em>
                    </span>
                  </span>
                </td>
                {CAPABILITIES.map((capability) => {
                  const locked = isCapabilityLocked(role, capability)
                  const enabled = state.values[role][capability]
                  return (
                    <td key={capability} className={locked ? 'is-locked' : ''}>
                      <button
                        type="button"
                        role="checkbox"
                        aria-checked={enabled}
                        aria-label={`${role} ${t(capabilityLabelKey(capability) as never)}`}
                        title={locked ? t(lockReasonKey(role, capability) as never) : undefined}
                        className={`ds-mx-cell${enabled ? ' is-on' : ''}${locked ? ' is-locked' : ''}`}
                        disabled={locked}
                        onClick={() => onToggle(role, capability)}
                      >
                        {locked ? '🔒' : enabled ? '✓' : '—'}
                      </button>
                    </td>
                  )
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="ds-cfg-matrix__note">{t('settings.matrix.note')}</p>
    </section>
  )
}

interface RoleNotices {
  [role: string]: { tone: 'ok' | 'fail'; text: string; code?: string } | undefined
}

interface PresetListProps {
  /** null = 还在加载；[] = 加载完成但没有预设。 */
  presets: TeamPresetRecord[] | null
  presetId: string
  onSelect: (id: string) => void
}

/** 预设单选组：加载中与真空列表是两种不同状态，不要都写成「加载中」。 */
export function PresetList({ presets, presetId, onSelect }: PresetListProps): JSX.Element {
  const t = useT()
  return (
    <div className="ds-cfg-preset-list" role="radiogroup" aria-label={t('settings.roles.preset')}>
      {(presets ?? []).map((preset) => (
        <button
          key={preset.id}
          type="button"
          role="radio"
          aria-checked={preset.id === presetId}
          className={`ds-cfg-preset${preset.id === presetId ? ' is-active' : ''}`}
          onClick={() => onSelect(preset.id)}
        >
          <strong>{preset.name}</strong>
          <span>{preset.description}</span>
        </button>
      ))}
      {presets === null ? <p className="ds-cfg-empty">{t('common.loading')}</p> : null}
      {presets !== null && presets.length === 0 ? (
        <p className="ds-cfg-empty">{t('settings.roles.preset.empty')}</p>
      ) : null}
    </div>
  )
}

export default function RolesTab(): JSX.Element {
  const t = useT()
  const [roles, setRoles] = useState<RoleProfileRecord[] | null>(null)
  const [providers, setProviders] = useState<ProviderRecord[]>([])
  const [revisions, setRevisions] = useState<RoleRevisions>({})
  const [presets, setPresets] = useState<TeamPresetRecord[] | null>(null)
  const [presetId, setPresetId] = useState('')
  const [matrix, setMatrix] = useState<MatrixState | null>(null)
  const [error, setError] = useState<UiError | null>(null)
  const [matrixError, setMatrixError] = useState<UiError | null>(null)
  const [matrixNotice, setMatrixNotice] = useState<string | null>(null)
  const [matrixSaving, setMatrixSaving] = useState(false)
  const [savingRole, setSavingRole] = useState<string | null>(null)
  const [presetSaving, setPresetSaving] = useState(false)
  const [presetNotice, setPresetNotice] = useState<string | null>(null)
  const [notices, setNotices] = useState<RoleNotices>({})

  const load = useCallback(async (): Promise<void> => {
    setError(null)
    try {
      const [nextRoles, nextProviders, nextPresets, nextRevisions] = await Promise.all([
        fetchRoles(),
        fetchProviders().catch(() => []),
        fetchTeamPresets().catch(() => []),
        fetchRoleRevisions().catch(() => ({})),
      ])
      setRoles(nextRoles)
      setProviders(nextProviders)
      setPresets(nextPresets)
      setRevisions(nextRevisions)
      setPresetId((current) => current || nextPresets[0]?.id || '')
      setMatrix(createMatrixState(nextRoles))
    } catch (caught) {
      setError(toUiError(caught))
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const setNotice = (role: RoleId, notice: RoleNotices[string]): void => {
    setNotices((current) => ({ ...current, [role]: notice }))
  }

  const mergeRole = (updated: RoleProfileRecord): void => {
    setRoles((current) =>
      current === null ? current : current.map((item) => (item.role === updated.role ? updated : item))
    )
  }

  const refreshRevisions = async (): Promise<void> => {
    try {
      setRevisions(await fetchRoleRevisions())
    } catch {
      // 版本刷新失败不掩盖已成功的保存；下一次保存会用旧 hash 得到 409。
    }
  }

  const handleModel = async (role: RoleId, providerId: string, model: string): Promise<void> => {
    setSavingRole(role)
    setNotice(role, undefined)
    try {
      mergeRole(await updateRole(role, { provider_id: providerId, model }))
      setNotice(role, { tone: 'ok', text: t('settings.roles.saved') })
      await refreshRevisions()
    } catch (caught) {
      const ui = toUiError(caught)
      setNotice(role, { tone: 'fail', text: ui.message, code: ui.code })
    } finally {
      setSavingRole(null)
    }
  }

  const handleReasoning = async (
    role: RoleId,
    effort: RoleProfileRecord['reasoning_effort']
  ): Promise<void> => {
    setSavingRole(role)
    setNotice(role, undefined)
    try {
      mergeRole(await updateRole(role, { reasoning_effort: effort }))
      setNotice(role, { tone: 'ok', text: t('settings.roles.saved') })
      await refreshRevisions()
    } catch (caught) {
      const ui = toUiError(caught)
      setNotice(role, { tone: 'fail', text: ui.message, code: ui.code })
    } finally {
      setSavingRole(null)
    }
  }

  const handleTool = async (profile: RoleProfileRecord, capability: Capability, next: boolean): Promise<void> => {
    if (isCapabilityLocked(profile.role, capability)) {
      return
    }
    setSavingRole(profile.role)
    setNotice(profile.role, undefined)
    try {
      const overrides = { ...profile.tool_overrides, [CAPABILITY_TOOL[capability]]: next }
      mergeRole(await updateRole(profile.role, { tool_overrides: overrides }))
      setNotice(profile.role, { tone: 'ok', text: t('settings.roles.saved') })
      await refreshRevisions()
    } catch (caught) {
      const ui = toUiError(caught)
      setNotice(profile.role, { tone: 'fail', text: ui.message, code: ui.code })
    } finally {
      setSavingRole(null)
    }
  }

  const handleInstructions = async (profile: RoleProfileRecord, text: string): Promise<void> => {
    setSavingRole(profile.role)
    setNotice(profile.role, undefined)
    try {
      const base = revisions[profile.role]
      mergeRole(
        await updateRole(profile.role, {
          custom_instructions: text,
          ...(base !== undefined ? { base_sha256: base } : {}),
        })
      )
      setNotice(profile.role, { tone: 'ok', text: t('settings.roles.saved') })
      await refreshRevisions()
    } catch (caught) {
      const ui = toUiError(caught)
      const result = saveNotice(ui.status, ui.code, ui.message)
      setNotice(profile.role, {
        tone: 'fail',
        text: result.kind === 'conflict' ? t('settings.roles.conflict') : ui.message,
        code: result.code,
      })
    } finally {
      setSavingRole(null)
    }
  }

  const handlePreset = async (): Promise<void> => {
    if (presetId.length === 0) {
      return
    }
    setPresetSaving(true)
    setPresetNotice(null)
    try {
      await applyTeamPreset(presetId)
      setPresetNotice(t('settings.roles.presetApplied'))
      await load()
    } catch (caught) {
      const ui = toUiError(caught)
      setPresetNotice(`${t('settings.roles.presetFailed')} · ${ui.code}`)
    } finally {
      setPresetSaving(false)
    }
  }

  const handleMatrixToggle = (role: RoleId, capability: Capability): void => {
    setMatrix((current) => (current === null ? current : toggleMatrixCell(current, role, capability)))
    setMatrixNotice(null)
  }

  const handleMatrixSave = async (): Promise<void> => {
    if (matrix === null) {
      return
    }
    setMatrixSaving(true)
    setMatrixError(null)
    setMatrixNotice(null)
    try {
      for (const patch of matrixPatches(matrix)) {
        await updateRole(patch.role, { tool_overrides: patch.tool_overrides })
      }
      setMatrixNotice(t('settings.matrix.saved'))
      await load()
    } catch (caught) {
      const ui = toUiError(caught)
      setMatrixError(ui)
      const result = saveNotice(ui.status, ui.code, ui.message)
      setMatrixNotice(result.kind === 'conflict' ? t('settings.roles.conflict') : null)
    } finally {
      setMatrixSaving(false)
    }
  }

  const handleMatrixReset = (): void => {
    setMatrix((current) => (current === null ? current : createMatrixState(roles ?? [])))
    setMatrixError(null)
    setMatrixNotice(null)
  }

  const roleList = useMemo(() => roles ?? [], [roles])

  return (
    <div className="ds-cfg-page ds-cfg-page--roles" data-pane="roles">
      <section className="ds-cfg-presets" aria-label={t('settings.roles.preset')}>
        <SectionHead
          eyebrow={t('settings.roles.presetEyebrow')}
          title={t('settings.roles.preset')}
          hint={t('settings.roles.presetHint')}
          actions={
            <button
              type="button"
              className="ds-cfg-btn ds-cfg-btn--primary"
              disabled={presetSaving || presetId.length === 0}
              onClick={() => void handlePreset()}
            >
              {presetSaving ? t('settings.roles.applying') : t('settings.roles.applyPreset')}
            </button>
          }
        />
        <PresetList presets={presets} presetId={presetId} onSelect={setPresetId} />
        <p className="ds-cfg-preset-note">{t('settings.roles.presetScope')}</p>
        {presetNotice !== null ? <p className="ds-cfg-notice">{presetNotice}</p> : null}
      </section>

      <ErrorBanner error={error} />

      <div className="ds-cfg-roles-grid ds-cfg-scroll">
        {roles === null ? <p className="ds-cfg-empty">{t('common.loading')}</p> : null}
        {roleList.map((profile) => (
          <RoleCard
            key={profile.role}
            profile={profile}
            providers={providers}
            revision={revisions[profile.role]}
            saving={savingRole === profile.role}
            notice={notices[profile.role] ?? null}
            onModelChange={(providerId, model) => void handleModel(profile.role, providerId, model)}
            onReasoningChange={(effort) => void handleReasoning(profile.role, effort)}
            onToggleTool={(capability, next) => void handleTool(profile, capability, next)}
            onSaveInstructions={(text) => void handleInstructions(profile, text)}
          />
        ))}
      </div>

      {matrix !== null ? (
        <PermissionMatrix
          state={matrix}
          saving={matrixSaving}
          error={matrixError}
          notice={matrixNotice}
          onToggle={handleMatrixToggle}
          onSave={() => void handleMatrixSave()}
          onReset={handleMatrixReset}
        />
      ) : null}
    </div>
  )
}
