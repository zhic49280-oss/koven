import { useCallback, useEffect, useState } from 'react'
import type { JSX } from 'react'
import {
  createMerge,
  listMerges,
  notifyArchitect,
  retryMerge,
  type MergeQueueRecord,
} from '@/api/merges'
import { useT } from '@/i18n'
import { KvIcon } from '@/ui/assets'
import { Badge, Button, Input, useToast } from '@/ui/primitives'
import { formatUnixTime } from './types'

export interface MergesTabPaneProps {
  projectId: string | null
  sessionId: string | null
  onChanged?: () => void
}

export function MergesTabPane({
  projectId,
  sessionId,
  onChanged,
}: MergesTabPaneProps): JSX.Element {
  const t = useT()
  const { toast } = useToast()

  const [merges, setMerges] = useState<MergeQueueRecord[]>([])
  const [loading, setLoading] = useState(false)
  const [branchInput, setBranchInput] = useState('')
  const [busyId, setBusyId] = useState<number | 'create' | null>(null)

  const loadMerges = useCallback(async () => {
    if (!projectId) {
      setMerges([])
      return
    }
    setLoading(true)
    try {
      const items = await listMerges(projectId, {
        sessionId: sessionId ?? undefined,
        limit: 50,
      })
      setMerges(items)
    } catch (err) {
      toast({
        tone: 'danger',
        title: t('v5.merge.tabName'),
        description: err instanceof Error ? err.message : String(err),
      })
    } finally {
      setLoading(false)
    }
  }, [projectId, sessionId, toast, t])

  useEffect(() => {
    void loadMerges()
  }, [loadMerges])

  const handleQueueMerge = async (): Promise<void> => {
    if (!sessionId) {
      return
    }
    setBusyId('create')
    try {
      await createMerge(sessionId, {
        merge_level: 'session_to_base',
        ...(branchInput.trim() ? { branch: branchInput.trim() } : {}),
      })
      setBranchInput('')
      await loadMerges()
      onChanged?.()
    } catch (err) {
      toast({
        tone: 'danger',
        title: t('v5.merge.create'),
        description: err instanceof Error ? err.message : String(err),
      })
    } finally {
      setBusyId(null)
    }
  }

  const handleRetry = async (mergeId: number): Promise<void> => {
    setBusyId(mergeId)
    try {
      await retryMerge(mergeId)
      await loadMerges()
      onChanged?.()
    } catch (err) {
      toast({
        tone: 'danger',
        title: t('v5.merge.retry'),
        description: err instanceof Error ? err.message : String(err),
      })
    } finally {
      setBusyId(null)
    }
  }

  const handleNotify = async (mergeId: number): Promise<void> => {
    setBusyId(mergeId)
    try {
      await notifyArchitect(mergeId)
      toast({ tone: 'ok', title: t('v5.merge.notifySent') })
      await loadMerges()
      onChanged?.()
    } catch (err) {
      toast({
        tone: 'danger',
        title: t('v5.merge.notifyArchitect'),
        description: err instanceof Error ? err.message : String(err),
      })
    } finally {
      setBusyId(null)
    }
  }

  return (
    <div style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
      <div className="ws-pane-toolbar">
        <div className="ws-pane-toolbar__left" style={{ flex: 1 }}>
          <Input
            value={branchInput}
            onChange={(e) => setBranchInput(e.target.value)}
            placeholder={t('v5.merge.branchPlaceholder')}
            disabled={!sessionId || busyId === 'create'}
          />
        </div>
        <div className="ws-pane-toolbar__right">
          <Button
            size="xs"
            variant="primary"
            disabled={!sessionId || busyId === 'create'}
            onClick={() => void handleQueueMerge()}
          >
            <KvIcon name="git-merge" size={12} />
            <span>{t('v5.merge.create')}</span>
          </Button>
          <Button size="xs" variant="ghost" onClick={() => void loadMerges()}>
            <KvIcon name="refresh" size={12} />
          </Button>
        </div>
      </div>

      <div className="ws-pane-scroll">
        {loading ? (
          <div className="ws-empty-state">{t('common.loading')}</div>
        ) : merges.length === 0 ? (
          <div className="ws-empty-state">
            <KvIcon name="git-merge" size={18} />
            <span>{t('v5.merge.empty')}</span>
          </div>
        ) : (
          merges.map((item) => {
            const isConflict = item.conflict_files.length > 0 || item.status === 'conflict'
            const tone =
              item.status === 'merged' || item.status === 'done'
                ? 'ok'
                : isConflict || item.status === 'failed'
                  ? 'danger'
                  : 'warn'
            return (
              <div key={item.id} className="ws-merge-card">
                <div className="ws-merge-card__head">
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
                    <KvIcon name="git-branch" size={13} />
                    <span className="kv-mono" style={{ fontSize: 12, fontWeight: 600 }}>
                      {item.branch || item.card_id || `#${item.id}`} → {item.target_branch || 'HEAD'}
                    </span>
                    <Badge tone={tone}>{item.status}</Badge>
                  </div>
                  <span className="kv-mono" style={{ fontSize: 10.5, color: 'var(--muted)' }}>
                    {formatUnixTime(item.updated_at, t('v5.chat.telemetryUnknown'))}
                  </span>
                </div>

                {item.detail ? (
                  <div style={{ fontSize: 12, color: 'var(--fg-secondary)' }}>{item.detail}</div>
                ) : null}

                {isConflict ? (
                  <div
                    style={{
                      padding: '6px 8px',
                      borderRadius: 'var(--r-sm)',
                      background: 'var(--status-danger-bg)',
                      border: '1px solid var(--status-danger-border)',
                      fontSize: 11.5,
                    }}
                  >
                    <div style={{ fontWeight: 600, color: 'var(--status-danger)' }}>
                      {t('v5.merge.conflictTitle')}
                    </div>
                    <div className="kv-mono" style={{ marginTop: 4 }}>
                      {item.conflict_files.join(', ')}
                    </div>
                  </div>
                ) : null}

                <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                  <Button
                    size="xs"
                    variant="secondary"
                    disabled={busyId === item.id}
                    onClick={() => void handleRetry(item.id)}
                  >
                    <KvIcon name="refresh" size={12} />
                    <span>{t('v5.merge.retry')}</span>
                  </Button>
                  {isConflict ? (
                    <Button
                      size="xs"
                      variant="primary"
                      disabled={busyId === item.id}
                      onClick={() => void handleNotify(item.id)}
                    >
                      <KvIcon name="alert" size={12} />
                      <span>{t('v5.merge.notifyArchitect')}</span>
                    </Button>
                  ) : null}
                </div>
              </div>
            )
          })
        )}
      </div>
    </div>
  )
}
