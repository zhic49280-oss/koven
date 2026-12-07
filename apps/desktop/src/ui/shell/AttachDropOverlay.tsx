import type { JSX } from 'react'
import { useT } from '@/i18n'
import { KvIcon } from '@/ui/assets'

export function AttachDropOverlay({ visible }: { visible: boolean }): JSX.Element | null {
  const t = useT()
  if (!visible) {
    return null
  }
  return (
    <div className="kv-attach-overlay" aria-hidden="true">
      <div className="kv-attach-overlay__box">
        <div style={{ color: 'var(--accent)', marginBottom: 8 }}>
          <KvIcon name="paperclip" size={24} />
        </div>
        <div style={{ fontSize: 'var(--text-lg)', fontWeight: 600, color: 'var(--fg)' }}>
          {t('v5.drop.title')}
        </div>
        <div style={{ marginTop: 4, fontSize: 'var(--text-xs)', color: 'var(--fg-secondary)' }}>
          {t('v5.drop.desc')}
        </div>
      </div>
    </div>
  )
}
