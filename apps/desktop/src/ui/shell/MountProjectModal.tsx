import { useState } from 'react'
import type { JSX } from 'react'
import { ApiError } from '@/api/client'
import { addProject, patchProject } from '@/api/sidebar'
import { getPlatformCapabilities, pickDirectory } from '@/lib/platform'
import { useT } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import type { Project } from '@/types/swarm'
import { KvIcon } from '@/ui/assets'
import type { KvIconName } from '@/ui/assets'
import { Button, Input, Modal, useToast } from '@/ui/primitives'

export const PROJECT_ICON_OPTIONS: readonly { id: KvIconName; labelKey: MessageKey }[] = [
  { id: 'folder-code', labelKey: 'v5.mount.iconCode' },
  { id: 'cube', labelKey: 'v5.mount.iconService' },
  { id: 'database', labelKey: 'v5.mount.iconData' },
  { id: 'layers', labelKey: 'v5.mount.iconUi' },
  { id: 'cpu', labelKey: 'v5.mount.iconEngine' },
  { id: 'compass', labelKey: 'v5.mount.iconLab' },
]

export const PROJECT_SWATCH_OPTIONS: readonly { id: string; cssVar: string; labelKey: MessageKey }[] = [
  { id: 'copper', cssVar: 'var(--swatch-copper)', labelKey: 'v5.mount.colorCopper' },
  { id: 'jade', cssVar: 'var(--swatch-jade)', labelKey: 'v5.mount.colorJade' },
  { id: 'steel', cssVar: 'var(--swatch-steel)', labelKey: 'v5.mount.colorSteel' },
  { id: 'ochre', cssVar: 'var(--swatch-ochre)', labelKey: 'v5.mount.colorOchre' },
  { id: 'cobalt', cssVar: 'var(--swatch-cobalt)', labelKey: 'v5.mount.colorCobalt' },
  { id: 'plum', cssVar: 'var(--swatch-plum)', labelKey: 'v5.mount.colorPlum' },
  { id: 'coral', cssVar: 'var(--swatch-coral)', labelKey: 'v5.mount.colorCoral' },
  { id: 'slate', cssVar: 'var(--swatch-slate)', labelKey: 'v5.mount.colorSlate' },
]

export function projectColorCss(color?: string): string {
  if (!color) {
    return 'var(--swatch-steel)'
  }
  const match = PROJECT_SWATCH_OPTIONS.find((item) => item.id === color)
  return match ? match.cssVar : color
}

export interface MountProjectModalProps {
  open: boolean
  onClose: () => void
  onCreated: (project: Project) => void
}

export function MountProjectModal({
  open,
  onClose,
  onCreated,
}: MountProjectModalProps): JSX.Element | null {
  const t = useT()
  const { toast } = useToast()
  const caps = getPlatformCapabilities()

  const [rootPath, setRootPath] = useState('')
  const [name, setName] = useState('')
  const [icon, setIcon] = useState<KvIconName>('folder-code')
  const [color, setColor] = useState('jade')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const handleBrowse = async (): Promise<void> => {
    const picked = await pickDirectory(rootPath || undefined)
    if (picked) {
      setRootPath(picked)
      setError(null)
    }
  }

  const handleSubmit = async (): Promise<void> => {
    const trimmed = rootPath.trim()
    if (!trimmed) {
      setError(t('v5.mount.pathRequired'))
      return
    }
    setBusy(true)
    setError(null)
    try {
      const created = await addProject(trimmed)
      const patched = await patchProject(created.id, {
        ...(name.trim() ? { name: name.trim() } : {}),
        icon,
        color,
      })
      toast({ tone: 'ok', title: t('v5.mount.added'), description: patched.name })
      setRootPath('')
      setName('')
      onCreated(patched)
      onClose()
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.hint ? `${err.message} — ${err.hint}` : err.message)
      } else {
        setError(err instanceof Error ? err.message : String(err))
      }
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={t('v5.mount.title')}
      icon="projects"
      closeLabel={t('v5.common.close')}
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={busy}>
            {t('v5.common.cancel')}
          </Button>
          <Button variant="primary" onClick={() => void handleSubmit()} disabled={busy}>
            {busy ? t('v5.mount.submitting') : t('v5.mount.submit')}
          </Button>
        </>
      }
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
        <div>
          <label style={{ display: 'block', fontSize: 'var(--text-xs)', color: 'var(--fg-secondary)', marginBottom: 6 }}>
            {t('v5.mount.pathLabel')}
          </label>
          <div style={{ display: 'flex', gap: 6 }}>
            <Input
              mono
              value={rootPath}
              onChange={(event) => {
                setRootPath(event.target.value)
                setError(null)
              }}
              placeholder={t('v5.mount.pathPlaceholder')}
              invalid={error !== null}
            />
            {caps.canPickDirectory ? (
              <Button variant="secondary" onClick={() => void handleBrowse()}>
                <KvIcon name="folder-open" size={14} />
                <span>{t('v5.mount.browse')}</span>
              </Button>
            ) : null}
          </div>
          {error ? (
            <div style={{ marginTop: 6, fontSize: 'var(--text-xs)', color: 'var(--status-danger)' }}>
              {error}
            </div>
          ) : null}
        </div>

        <div>
          <label style={{ display: 'block', fontSize: 'var(--text-xs)', color: 'var(--fg-secondary)', marginBottom: 6 }}>
            {t('v5.mount.nameLabel')}
          </label>
          <Input
            value={name}
            onChange={(event) => setName(event.target.value)}
            placeholder={t('v5.mount.namePlaceholder')}
          />
        </div>

        <div>
          <div style={{ fontSize: 'var(--text-xs)', color: 'var(--fg-secondary)', marginBottom: 6 }}>
            {t('v5.mount.iconLabel')}
          </div>
          <div className="kv-icon-picker" role="radiogroup" aria-label={t('v5.mount.iconLabel')}>
            {PROJECT_ICON_OPTIONS.map((opt) => (
              <button
                key={opt.id}
                type="button"
                role="radio"
                aria-checked={icon === opt.id}
                className="kv-icon-pick"
                onClick={() => setIcon(opt.id)}
              >
                <KvIcon name={opt.id} size={16} />
                <span>{t(opt.labelKey)}</span>
              </button>
            ))}
          </div>
        </div>

        <div>
          <div style={{ fontSize: 'var(--text-xs)', color: 'var(--fg-secondary)', marginBottom: 6 }}>
            {t('v5.mount.colorLabel')}
          </div>
          <div className="kv-swatch-picker" role="radiogroup" aria-label={t('v5.mount.colorLabel')}>
            {PROJECT_SWATCH_OPTIONS.map((opt) => (
              <button
                key={opt.id}
                type="button"
                role="radio"
                aria-checked={color === opt.id}
                className="kv-swatch-pick"
                onClick={() => setColor(opt.id)}
              >
                <span className="kv-swatch-pick__dot" style={{ background: opt.cssVar }} />
                <span>{t(opt.labelKey)}</span>
              </button>
            ))}
          </div>
        </div>
      </div>
    </Modal>
  )
}
