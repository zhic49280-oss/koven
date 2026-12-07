import { useCallback, useEffect, useMemo, useState } from 'react'
import type { JSX } from 'react'
import {
  applyTeamPreset,
  fetchProviders,
  fetchRoles,
  fetchTeamPresets,
  updateRole,
  type ProviderRecord,
  type RoleProfileRecord,
  type TeamPresetRecord,
} from '@/api/settings'
import {
  archiveTeamMember,
  createTeamMember,
  listTeamMembers,
  type TeamMember,
} from '@/api/team'
import { useT } from '@/i18n'
import { ROLE_IDS, type RoleId } from '@/types/swarm'
import { KvIcon, RoleAvatar } from '@/ui/assets'
import {
  Badge,
  Button,
  Input,
  SegmentedControl,
  Select,
  type SelectGroup,
  Switch,
  Textarea,
  useToast,
} from '@/ui/primitives'
import { resolveRoleLabel } from '@/ui/workbench'

export function TeamRolesPage(): JSX.Element {
  const t = useT()
  const { toast } = useToast()

  const [roles, setRoles] = useState<RoleProfileRecord[]>([])
  const [providers, setProviders] = useState<ProviderRecord[]>([])
  const [presets, setPresets] = useState<TeamPresetRecord[]>([])
  const [members, setMembers] = useState<TeamMember[]>([])
  const [selectedRoleId, setSelectedRoleId] = useState<RoleId>('architect')
  const [selectedPresetId, setSelectedPresetId] = useState<string | null>(null)
  const [instructionsDraft, setInstructionsDraft] = useState('')
  const [newMemberName, setNewMemberName] = useState('')
  const [newMemberRole, setNewMemberRole] = useState<RoleId>('frontend')
  const [busy, setBusy] = useState(false)
  const [loading, setLoading] = useState(true)

  const loadAll = useCallback(async () => {
    setLoading(true)
    try {
      const [r, p, pr, m] = await Promise.all([
        fetchRoles(),
        fetchProviders(),
        fetchTeamPresets(),
        listTeamMembers(false).catch(() => ({
          members: [],
          runtime_note: '',
          runtime_role_ids: [],
        })),
      ])
      setRoles(r)
      setProviders(p)
      setPresets(pr)
      setMembers(m.members)
      if (!selectedPresetId && pr.length > 0) {
        setSelectedPresetId(pr[0].id)
      }
    } catch (err) {
      toast({
        tone: 'danger',
        title: t('v5.cfg.tabTeam'),
        description: err instanceof Error ? err.message : String(err),
      })
    } finally {
      setLoading(false)
    }
  }, [selectedPresetId, toast, t])

  useEffect(() => {
    void loadAll()
  }, [loadAll])

  const selectedRole = useMemo(
    () => roles.find((r) => r.role === selectedRoleId) ?? roles[0] ?? null,
    [roles, selectedRoleId]
  )

  useEffect(() => {
    setInstructionsDraft(selectedRole?.custom_instructions ?? '')
  }, [selectedRole?.role, selectedRole?.custom_instructions])

  const modelGroups = useMemo<SelectGroup[]>(() => {
    return providers
      .filter((p) => p.enabled && p.models.length > 0)
      .map((p) => ({
        label: p.name,
        options: p.models.map((m) => ({
          value: `${p.id}\u0000${m}`,
          label: m,
          meta: p.id,
          vendor: p.id,
          vendorName: p.name,
          keywords: `${p.name} ${p.id} ${m}`,
        })),
      }))
  }, [providers])

  const presetGroups = useMemo<SelectGroup[]>(() => {
    if (presets.length === 0) {
      return []
    }
    return [
      {
        label: t('v5.cfg.teamPresets'),
        options: presets.map((pr) => ({
          value: pr.id,
          label: pr.name,
          meta: pr.description,
        })),
      },
    ]
  }, [presets, t])

  const roleGroups = useMemo<SelectGroup[]>(
    () => [
      {
        options: ROLE_IDS.map((rid) => ({
          value: rid,
          label: resolveRoleLabel(rid, t),
        })),
      },
    ],
    [t]
  )

  const handleModelBind = async (composite: string): Promise<void> => {
    if (!selectedRole) {
      return
    }
    const sep = composite.indexOf('\u0000')
    if (sep < 0) {
      return
    }
    const provider_id = composite.slice(0, sep)
    const model = composite.slice(sep + 1)
    setBusy(true)
    try {
      const updated = await updateRole(selectedRole.role, { provider_id, model })
      setRoles((prev) => prev.map((r) => (r.role === updated.role ? updated : r)))
      toast({ tone: 'ok', title: t('v5.common.save') })
    } catch (err) {
      toast({
        tone: 'danger',
        title: t('v5.cfg.roleBinding'),
        description: err instanceof Error ? err.message : String(err),
      })
    } finally {
      setBusy(false)
    }
  }

  const handleEffortChange = async (effort: 'low' | 'medium' | 'high'): Promise<void> => {
    if (!selectedRole) {
      return
    }
    setBusy(true)
    try {
      const updated = await updateRole(selectedRole.role, { reasoning_effort: effort })
      setRoles((prev) => prev.map((r) => (r.role === updated.role ? updated : r)))
    } catch (err) {
      toast({
        tone: 'danger',
        title: t('v5.cfg.reasoningEffort'),
        description: err instanceof Error ? err.message : String(err),
      })
    } finally {
      setBusy(false)
    }
  }

  const handleToggleTool = async (toolName: string, next: boolean): Promise<void> => {
    if (!selectedRole) {
      return
    }
    const overrides = { ...selectedRole.tool_overrides, [toolName]: next }
    setBusy(true)
    try {
      const updated = await updateRole(selectedRole.role, { tool_overrides: overrides })
      setRoles((prev) => prev.map((r) => (r.role === updated.role ? updated : r)))
    } catch (err) {
      toast({
        tone: 'danger',
        title: toolName,
        description: err instanceof Error ? err.message : String(err),
      })
    } finally {
      setBusy(false)
    }
  }

  const handleSaveInstructions = async (): Promise<void> => {
    if (!selectedRole) {
      return
    }
    setBusy(true)
    try {
      const updated = await updateRole(selectedRole.role, {
        custom_instructions: instructionsDraft,
      })
      setRoles((prev) => prev.map((r) => (r.role === updated.role ? updated : r)))
      toast({ tone: 'ok', title: t('v5.common.save') })
    } catch (err) {
      toast({
        tone: 'danger',
        title: t('v5.cfg.customInstructions'),
        description: err instanceof Error ? err.message : String(err),
      })
    } finally {
      setBusy(false)
    }
  }

  const handleApplyPreset = async (): Promise<void> => {
    if (!selectedPresetId) {
      return
    }
    setBusy(true)
    try {
      await applyTeamPreset(selectedPresetId)
      toast({ tone: 'ok', title: t('v5.cfg.presetApplied') })
      await loadAll()
    } catch (err) {
      toast({
        tone: 'danger',
        title: t('v5.cfg.applyPreset'),
        description: err instanceof Error ? err.message : String(err),
      })
    } finally {
      setBusy(false)
    }
  }

  const handleCreateMember = async (): Promise<void> => {
    const trimmed = newMemberName.trim()
    if (!trimmed) {
      return
    }
    setBusy(true)
    try {
      const created = await createTeamMember({ name: trimmed, base_role: newMemberRole })
      setMembers((prev) => [...prev, created])
      setNewMemberName('')
    } catch (err) {
      toast({
        tone: 'danger',
        title: t('v5.cfg.addMember'),
        description: err instanceof Error ? err.message : String(err),
      })
    } finally {
      setBusy(false)
    }
  }

  const boundValue =
    selectedRole?.provider_id && selectedRole?.model
      ? `${selectedRole.provider_id}\u0000${selectedRole.model}`
      : null

  return (
    <div className="cfg-container">
      <div className="cfg-intro">
        <div>
          <h1 className="cfg-intro__h1">{t('v5.cfg.tabTeam')}</h1>
          <p className="cfg-intro__desc">{t('v5.cfg.teamDesc')}</p>
        </div>
        {presets.length > 0 ? (
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 260 }}>
            <div style={{ flex: 1 }}>
              <Select
                size="sm"
                groups={presetGroups}
                value={selectedPresetId}
                onChange={setSelectedPresetId}
                placeholder={t('v5.cfg.teamPresets')}
              />
            </div>
            <Button
              size="sm"
              variant="secondary"
              disabled={!selectedPresetId || busy}
              onClick={() => void handleApplyPreset()}
            >
              {t('v5.cfg.applyPreset')}
            </Button>
          </div>
        ) : null}
      </div>

      {loading ? (
        <div className="kv-muted">{t('common.loading')}</div>
      ) : (
        <div className="cfg-team-grid">
          <div className="cfg-team-list">
            {roles.map((r) => {
              const active = selectedRole?.role === r.role
              return (
                <button
                  key={r.role}
                  type="button"
                  className={`cfg-role-tab${active ? ' is-active' : ''}`}
                  onClick={() => setSelectedRoleId(r.role)}
                >
                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
                    <RoleAvatar role={r.role} size={22} />
                    <span style={{ fontSize: 12.5, fontWeight: 600 }}>
                      {resolveRoleLabel(r.role, t)}
                    </span>
                  </span>
                  <span
                    className="kv-mono"
                    style={{
                      fontSize: 10.5,
                      color: 'var(--muted)',
                      overflow: 'hidden',
                      textOverflow: 'ellipsis',
                      maxWidth: 96,
                      whiteSpace: 'nowrap',
                    }}
                  >
                    {r.model || t('v5.common.unknown')}
                  </span>
                </button>
              )
            })}
          </div>

          {selectedRole ? (
            <div className="cfg-team-detail">
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                  <RoleAvatar role={selectedRole.role} size={32} />
                  <div>
                    <div style={{ fontWeight: 600, fontSize: 14 }}>
                      {resolveRoleLabel(selectedRole.role, t)}
                    </div>
                    <div className="kv-mono" style={{ fontSize: 11, color: 'var(--muted)' }}>
                      {t('v5.cfg.skillBudget')}: {selectedRole.skill_budget_chars}
                    </div>
                  </div>
                </div>
                <Badge tone="neutral">{selectedRole.role}</Badge>
              </div>

              <div className="kv-section-block">
                <div className="kv-config-row">
                  <div className="kv-config-row__info">
                    <div className="kv-config-row__label">{t('v5.cfg.roleBinding')}</div>
                  </div>
                  <div className="kv-config-row__ctrl" style={{ width: 260 }}>
                    <Select
                      size="sm"
                      searchable
                      searchPlaceholder={t('v5.chat.searchModel')}
                      placeholder={t('v5.chat.selectModel')}
                      groups={modelGroups}
                      value={boundValue}
                      onChange={(val) => void handleModelBind(val)}
                      disabled={busy || modelGroups.length === 0}
                    />
                  </div>
                </div>

                <div className="kv-config-row">
                  <div className="kv-config-row__info">
                    <div className="kv-config-row__label">{t('v5.cfg.reasoningEffort')}</div>
                  </div>
                  <div className="kv-config-row__ctrl">
                    <SegmentedControl
                      size="sm"
                      value={selectedRole.reasoning_effort}
                      onChange={(v) => void handleEffortChange(v as 'low' | 'medium' | 'high')}
                      options={[
                        { value: 'low', label: 'low' },
                        { value: 'medium', label: 'medium' },
                        { value: 'high', label: 'high' },
                      ]}
                    />
                  </div>
                </div>
              </div>

              {Object.keys(selectedRole.tool_overrides).length > 0 ? (
                <div className="cfg-skill-list">
                  {Object.entries(selectedRole.tool_overrides).map(([toolKey, enabled]) => (
                    <div key={toolKey} className="cfg-skill-row">
                      <span className="kv-mono" style={{ fontSize: 12 }}>
                        {toolKey}
                      </span>
                      <Switch
                        checked={enabled}
                        disabled={busy}
                        onChange={(next) => void handleToggleTool(toolKey, next)}
                      />
                    </div>
                  ))}
                </div>
              ) : null}

              <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                <label style={{ fontSize: 12, fontWeight: 600 }}>
                  {t('v5.cfg.customInstructions')}
                </label>
                <Textarea
                  value={instructionsDraft}
                  onChange={(e) => setInstructionsDraft(e.target.value)}
                  disabled={busy}
                />
                <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
                  <Button
                    size="sm"
                    variant="primary"
                    disabled={busy}
                    onClick={() => void handleSaveInstructions()}
                  >
                    {t('v5.common.save')}
                  </Button>
                </div>
              </div>
            </div>
          ) : null}
        </div>
      )}

      <div className="kv-section-block">
        <div className="kv-section-block__head">
          <div className="kv-section-block__title">
            <KvIcon name="team" size={14} />
            <span>{t('v5.cfg.membersTitle')}</span>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <Input
              size="sm"
              value={newMemberName}
              onChange={(e) => setNewMemberName(e.target.value)}
              placeholder={t('v5.cfg.memberName')}
              style={{ width: 150 }}
            />
            <div style={{ width: 130 }}>
              <Select
                size="sm"
                groups={roleGroups}
                value={newMemberRole}
                onChange={(val) => setNewMemberRole(val as RoleId)}
                placeholder={t('v5.cfg.memberRole')}
              />
            </div>
            <Button
              size="sm"
              variant="primary"
              disabled={busy || !newMemberName.trim()}
              onClick={() => void handleCreateMember()}
            >
              {t('v5.cfg.addMember')}
            </Button>
          </div>
        </div>

        {members.length === 0 ? (
          <div className="kv-config-row">
            <span className="kv-muted">{t('v5.ws.noSessions')}</span>
          </div>
        ) : (
          members.map((member) => (
            <div key={member.id} className="kv-config-row">
              <div className="kv-config-row__info" style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <RoleAvatar role={member.base_role} size={22} />
                <div>
                  <div className="kv-config-row__label">{member.name}</div>
                  <div className="kv-config-row__desc">{resolveRoleLabel(member.base_role, t)}</div>
                </div>
              </div>
              <div className="kv-config-row__ctrl">
                {member.custom ? (
                  <Button
                    size="xs"
                    variant="ghost"
                    disabled={busy}
                    onClick={async () => {
                      await archiveTeamMember(member.id)
                      setMembers((prev) => prev.filter((item) => item.id !== member.id))
                    }}
                  >
                    {t('v5.cfg.archiveMember')}
                  </Button>
                ) : (
                  <Badge tone="neutral">builtin</Badge>
                )}
              </div>
            </div>
          ))
        )}
      </div>
    </div>
  )
}
