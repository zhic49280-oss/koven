import { useCallback, useEffect, useMemo, useState } from 'react'
import type { JSX } from 'react'
import {
  addSessionReference,
  getReferenceTurns,
  listSessionReferences,
  type ExternalTurnSummary,
} from '@/api/sidebar'
import { useT } from '@/i18n'
import type { SessionReference, SwarmSession } from '@/types/swarm'
import { KvIcon } from '@/ui/assets'
import { Badge, Button, Modal, Select, type SelectGroup, useToast } from '@/ui/primitives'

export interface ReferencesModalProps {
  open: boolean
  sessionId: string | null
  sessions: readonly SwarmSession[]
  onClose: () => void
}

export function ReferencesModal({
  open,
  sessionId,
  sessions,
  onClose,
}: ReferencesModalProps): JSX.Element | null {
  const t = useT()
  const { toast } = useToast()

  const [refs, setRefs] = useState<SessionReference[]>([])
  const [selectedTarget, setSelectedTarget] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [loading, setLoading] = useState(false)
  const [turnsByTarget, setTurnsByTarget] = useState<Record<string, ExternalTurnSummary[]>>({})

  const loadRefs = useCallback(async () => {
    if (!sessionId) {
      setRefs([])
      return
    }
    setLoading(true)
    try {
      const items = await listSessionReferences(sessionId)
      setRefs(items)
    } catch (err) {
      toast({
        tone: 'danger',
        title: t('v5.refs.title'),
        description: err instanceof Error ? err.message : String(err),
      })
    } finally {
      setLoading(false)
    }
  }, [sessionId, toast, t])

  useEffect(() => {
    if (open) {
      void loadRefs()
    }
  }, [open, loadRefs])

  const candidateGroups = useMemo<SelectGroup[]>(() => {
    const existingTargets = new Set(refs.map((r) => r.target_session_id))
    const available = sessions.filter(
      (s) => s.id !== sessionId && !existingTargets.has(s.id)
    )
    if (available.length === 0) {
      return []
    }
    return [
      {
        label: t('v5.refs.pickSession'),
        options: available.map((s) => ({
          value: s.id,
          label: s.title || t('v5.ws.untitledSession'),
          meta: s.agent_mode === 'collab' ? t('v5.ws.modeCollab') : t('v5.ws.modeChat'),
        })),
      },
    ]
  }, [refs, sessions, sessionId, t])

  const handleAdd = async (): Promise<void> => {
    if (!sessionId || !selectedTarget) {
      return
    }
    const targetSession = sessions.find((s) => s.id === selectedTarget)
    setBusy(true)
    try {
      await addSessionReference(sessionId, {
        target_session_id: selectedTarget,
        paths: [],
        title: targetSession?.title || selectedTarget,
      })
      setSelectedTarget(null)
      await loadRefs()
    } catch (err) {
      toast({
        tone: 'danger',
        title: t('v5.refs.addRef'),
        description: err instanceof Error ? err.message : String(err),
      })
    } finally {
      setBusy(false)
    }
  }

  const handleLoadTurns = async (targetSessionId: string): Promise<void> => {
    if (!sessionId) {
      return
    }
    if (turnsByTarget[targetSessionId]) {
      setTurnsByTarget((prev) => {
        const next = { ...prev }
        delete next[targetSessionId]
        return next
      })
      return
    }
    try {
      const resp = await getReferenceTurns(sessionId, targetSessionId)
      setTurnsByTarget((prev) => ({ ...prev, [targetSessionId]: resp.turns }))
    } catch (err) {
      toast({
        tone: 'danger',
        title: t('v5.refs.turnsTitle'),
        description: err instanceof Error ? err.message : String(err),
      })
    }
  }

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={t('v5.refs.title')}
      icon="link-ref"
      closeLabel={t('v5.common.close')}
      footer={
        <Button variant="ghost" onClick={onClose}>
          {t('v5.common.close')}
        </Button>
      }
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
        <p style={{ fontSize: 12, color: 'var(--fg-secondary)' }}>{t('v5.refs.desc')}</p>

        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <div style={{ flex: 1 }}>
            <Select
              groups={candidateGroups}
              value={selectedTarget}
              onChange={(val) => setSelectedTarget(val)}
              placeholder={t('v5.refs.pickSession')}
              searchable
              emptyText={t('v5.ws.noSessions')}
              disabled={busy || candidateGroups.length === 0}
            />
          </div>
          <Button
            variant="primary"
            disabled={!selectedTarget || busy}
            onClick={() => void handleAdd()}
          >
            {t('v5.refs.addRef')}
          </Button>
        </div>

        {loading ? (
          <div className="kv-muted">{t('common.loading')}</div>
        ) : refs.length === 0 ? (
          <div className="ws-empty-state" style={{ padding: '18px 12px' }}>
            <KvIcon name="link-ref" size={18} />
            <span>{t('v5.refs.empty')}</span>
          </div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            {refs.map((ref) => {
              const expandedTurns = turnsByTarget[ref.target_session_id]
              return (
                <div key={ref.id} className="kv-section-block">
                  <div className="kv-section-block__head">
                    <div className="kv-section-block__title">
                      <KvIcon name="message-link" size={14} />
                      <span>{ref.title || ref.target_session_id}</span>
                      {ref.status ? <Badge tone="neutral">{ref.status}</Badge> : null}
                    </div>
                    <Button
                      size="xs"
                      variant="ghost"
                      onClick={() => void handleLoadTurns(ref.target_session_id)}
                    >
                      {t('v5.refs.viewTurns')}
                    </Button>
                  </div>
                  {expandedTurns ? (
                    <div style={{ padding: '8px 12px', display: 'flex', flexDirection: 'column', gap: 6 }}>
                      {expandedTurns.length === 0 ? (
                        <span className="kv-muted">{t('v5.common.unknown')}</span>
                      ) : (
                        expandedTurns.map((turn) => (
                          <div
                            key={turn.seq}
                            style={{
                              fontSize: 12,
                              padding: '6px 8px',
                              borderRadius: 'var(--r-sm)',
                              background: 'var(--surface)',
                              border: '1px solid var(--border-subtle)',
                            }}
                          >
                            <div className="kv-mono" style={{ fontSize: 10.5, color: 'var(--muted)' }}>
                              #{turn.seq} · {turn.role}
                            </div>
                            <div style={{ marginTop: 2, color: 'var(--fg-secondary)' }}>{turn.excerpt}</div>
                          </div>
                        ))
                      )}
                    </div>
                  ) : null}
                </div>
              )
            })}
          </div>
        )}
      </div>
    </Modal>
  )
}
