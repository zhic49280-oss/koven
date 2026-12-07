import type { JSX } from 'react'
import type { UpdateCheckResult } from '@/api/updates'
import { useT } from '@/i18n'
import { KvIcon } from '@/ui/assets'
import { Badge, Button, Modal, useToast } from '@/ui/primitives'

export interface UpdateModalProps {
  open: boolean
  info: UpdateCheckResult | null
  onClose: () => void
}

export function UpdateModal({ open, info, onClose }: UpdateModalProps): JSX.Element | null {
  const t = useT()
  const { toast } = useToast()

  const latest = info?.latest ?? t('v5.common.unknown')
  const current = info?.current_version ?? t('v5.common.unknown')

  const handleCopyCommand = async (): Promise<void> => {
    try {
      await navigator.clipboard.writeText('koven update')
      toast({ tone: 'ok', title: t('v5.common.copied'), description: 'koven update' })
    } catch {
      toast({ tone: 'info', title: 'koven update' })
    }
  }

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={t('v5.update.modalTitle')}
      icon="refresh"
      closeLabel={t('v5.common.close')}
      footer={
        <>
          {info?.url ? (
            <Button
              variant="secondary"
              onClick={() => window.open(info.url!, '_blank', 'noopener,noreferrer')}
            >
              <KvIcon name="export" size={13} />
              <span>{t('v5.update.openRelease')}</span>
            </Button>
          ) : null}
          <Button variant="primary" onClick={onClose}>
            {t('v5.common.close')}
          </Button>
        </>
      }
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
          <span style={{ fontWeight: 600, fontSize: 13 }}>
            {t('v5.update.versionCompare', { current, latest })}
          </span>
          <Badge tone={info?.update_available ? 'accent' : 'ok'}>
            {info?.latest ? `v${info.latest}` : t('v5.common.unknown')}
          </Badge>
        </div>

        <div className="kv-section-block">
          <div className="kv-section-block__head">
            <div className="kv-section-block__title">{t('v5.update.notesTitle')}</div>
          </div>
          <div
            style={{
              padding: '10px 12px',
              fontSize: 12.5,
              lineHeight: 1.55,
              color: 'var(--fg-secondary)',
              maxHeight: 200,
              overflowY: 'auto',
              whiteSpace: 'pre-wrap',
            }}
          >
            {info?.notes || t('v5.update.noNotes')}
          </div>
        </div>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
          <span style={{ fontSize: 12, color: 'var(--fg-secondary)' }}>{t('v5.update.cliHint')}</span>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <code
              className="kv-mono"
              style={{
                flex: 1,
                padding: '6px 10px',
                borderRadius: 'var(--r-sm)',
                background: 'var(--surface-recessed)',
                border: '1px solid var(--border)',
                fontSize: 12,
              }}
            >
              koven update
            </code>
            <Button size="sm" variant="secondary" onClick={() => void handleCopyCommand()}>
              <KvIcon name="copy" size={12} />
              <span>{t('v5.update.copyCmd')}</span>
            </Button>
          </div>
        </div>
      </div>
    </Modal>
  )
}
