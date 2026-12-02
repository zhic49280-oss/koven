/**
 * Image + text guidance composer (P4-05): inline in Members / reused by the task drawer.
 *
 * Only previews locally and calls back on submit; delivery is decided by the injected
 * `onSend`. Supports the picker button, Ctrl+V paste and drag & drop, with a MIME
 * allow-list limited to safe bitmap formats.
 */

import { useRef, useState } from 'react'
import type { ChangeEvent, ClipboardEvent, DragEvent, JSX } from 'react'
import { useT } from '@/i18n'
import type { TeamAttachment } from '@/stores/teamStore'

const ALLOWED_MIME = new Set(['image/png', 'image/jpeg', 'image/webp', 'image/gif'])

export interface SteerComposerProps {
  placeholder: string
  onSend: (body: string, attachments: TeamAttachment[]) => Promise<void> | void
  compact?: boolean
}

let attachmentSeed = 0

function toAttachments(files: File[]): TeamAttachment[] {
  const accepted = files.filter((file) => ALLOWED_MIME.has(file.type))
  return accepted.map((file) => {
    attachmentSeed += 1
    const canPreview = typeof URL !== 'undefined' && typeof URL.createObjectURL === 'function'
    return {
      id: `att-${String(attachmentSeed)}`,
      name: file.name,
      url: canPreview ? URL.createObjectURL(file) : '',
    }
  })
}

export default function SteerComposer({
  placeholder,
  onSend,
  compact = false,
}: SteerComposerProps): JSX.Element {
  const t = useT()
  const [body, setBody] = useState('')
  const [attachments, setAttachments] = useState<TeamAttachment[]>([])
  const [sending, setSending] = useState(false)
  const fileInput = useRef<HTMLInputElement>(null)

  const canSend = (body.trim().length > 0 || attachments.length > 0) && !sending

  const appendFiles = (files: File[]): void => {
    if (files.length === 0) {
      return
    }
    setAttachments((current) => [...current, ...toAttachments(files)])
  }

  const handleFileChange = (event: ChangeEvent<HTMLInputElement>): void => {
    appendFiles(Array.from(event.target.files ?? []))
    event.target.value = ''
  }

  const handlePaste = (event: ClipboardEvent<HTMLTextAreaElement>): void => {
    const files = Array.from(event.clipboardData.files)
    if (files.length > 0) {
      event.preventDefault()
      appendFiles(files)
    }
  }

  const handleDrop = (event: DragEvent<HTMLDivElement>): void => {
    event.preventDefault()
    appendFiles(Array.from(event.dataTransfer.files))
  }

  const submit = async (): Promise<void> => {
    if (!canSend) {
      return
    }
    setSending(true)
    try {
      await onSend(body.trim(), attachments)
      setBody('')
      setAttachments([])
    } catch {
      // The parent records delivery failures in the store; keep the draft so a
      // single network error never throws away what the user typed.
    } finally {
      setSending(false)
    }
  }

  return (
    <div
      className={`ds-steer-composer${compact ? ' is-compact' : ''}`}
      onDrop={handleDrop}
      onDragOver={(event) => {
        event.preventDefault()
      }}
    >
      {attachments.length > 0 ? (
        <div className="ds-steer-attachments" aria-label={t('composer.draftAlt')}>
          {attachments.map((attachment) => (
            <span className="ds-steer-attachment" key={attachment.id}>
              {attachment.url.length > 0 ? (
                <img src={attachment.url} alt={attachment.name} />
              ) : (
                <span className="ds-steer-attachment-fallback" aria-hidden="true">
                  {t('team.imageGlyph')}
                </span>
              )}
              <button
                type="button"
                aria-label={t('team.removeAttachment', { name: attachment.name })}
                onClick={() => {
                  setAttachments((current) => current.filter((item) => item.id !== attachment.id))
                }}
              >
                ×
              </button>
            </span>
          ))}
        </div>
      ) : null}
      <textarea
        className="ds-steer-input"
        value={body}
        rows={compact ? 2 : 3}
        placeholder={placeholder}
        onChange={(event) => {
          setBody(event.target.value)
        }}
        onPaste={handlePaste}
        onKeyDown={(event) => {
          if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
            event.preventDefault()
            void submit()
          }
        }}
      />
      <div className="ds-steer-actions">
        <button
          type="button"
          className="ds-team-btn ds-team-btn--ghost ds-team-btn--icon"
          title={t('team.pickImage')}
          aria-label={t('composer.attach')}
          onClick={() => {
            fileInput.current?.click()
          }}
        >
          {t('team.image')}
        </button>
        <input
          ref={fileInput}
          type="file"
          accept="image/png,image/jpeg,image/webp,image/gif"
          multiple
          hidden
          onChange={handleFileChange}
        />
        <span className="ds-steer-hint">{t('team.pasteHint')}</span>
        <button
          type="button"
          className="ds-team-btn ds-team-btn--primary"
          disabled={!canSend}
          onClick={() => {
            void submit()
          }}
        >
          {sending ? t('team.sending') : t('team.steer')}
        </button>
      </div>
    </div>
  )
}
