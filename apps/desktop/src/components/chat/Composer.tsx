/**
 * 中栏多模态输入区（03 §2.3-4）：
 * - `Ctrl+V` 粘贴截图 / 拖拽 / 选择文件 → 立即 `POST /projects/{id}/attachments`；
 * - 上传成功只保留附件引用（缩略图用本地 objectURL），消息正文绝不带 Base64；
 * - `Enter` 发送、`Shift+Enter` 换行；发送成功回调让上层拉 snapshot 校准。
 */

import { useRef, useState } from 'react'
import type { ChangeEvent, ClipboardEvent, DragEvent, JSX, KeyboardEvent } from 'react'
import { useT } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import type { AttachmentRef } from './chatApi'
import { buildTurnBody, sendTurn, uploadAttachment } from './chatApi'
import { createPreviewUrl, fileFromClipboardPng, imageFilesFromList, revokePreviewUrl } from './attachments'

interface Draft {
  ref: AttachmentRef
  previewUrl: string | null
}

export interface ComposerProps {
  projectId: string | null
  sessionId: string | null
  onSent: () => void
  onError: (message: string) => void
  /** 单测注入点；生产走真实 multipart 上传。 */
  upload?: (file: File) => Promise<AttachmentRef>
  /** 单测注入点；生产走 `POST /sessions/{id}/turns`。 */
  send?: typeof sendTurn
}

const MODES: ReadonlyArray<{ id: 'collab' | 'audit' | 'goal'; labelKey: MessageKey }> = [
  { id: 'collab', labelKey: 'composer.mode.collab' },
  { id: 'audit', labelKey: 'composer.mode.audit' },
  { id: 'goal', labelKey: 'composer.mode.goal' },
]

type Mode = (typeof MODES)[number]['id']

function describe(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
}

export default function Composer({
  projectId,
  sessionId,
  onSent,
  onError,
  upload,
  send = sendTurn,
}: ComposerProps): JSX.Element {
  const t = useT()
  const [text, setText] = useState('')
  const [mode, setMode] = useState<Mode>('collab')
  const [drafts, setDrafts] = useState<Draft[]>([])
  const [uploading, setUploading] = useState(0)
  const [sending, setSending] = useState(false)
  const fileInput = useRef<HTMLInputElement | null>(null)

  const canSend =
    sessionId !== null && !sending && uploading === 0 && (text.trim().length > 0 || drafts.length > 0)

  const addFiles = async (files: File[]): Promise<void> => {
    if (projectId === null || sessionId === null || files.length === 0) {
      return
    }
    const imageFiles = imageFilesFromList(files)
    if (imageFiles.length === 0) {
      onError(t('composer.imageOnly'))
      return
    }
    setUploading((count) => count + imageFiles.length)
    for (const file of imageFiles) {
      try {
        const ref =
          upload !== undefined
            ? await upload(file)
            : await uploadAttachment(file, { projectId, sessionId })
        setDrafts((current) => [...current, { ref, previewUrl: createPreviewUrl(file) }])
      } catch (error) {
        onError(describe(error))
      } finally {
        setUploading((count) => Math.max(0, count - 1))
      }
    }
  }

  const handlePaste = (event: ClipboardEvent<HTMLTextAreaElement>): void => {
    const files = imageFilesFromList(event.clipboardData.files)
    if (files.length > 0) {
      event.preventDefault()
      void addFiles(files)
      return
    }
    // Windows CF_DIB：网页 paste 可能既无文件也无文本，走 Electron 主进程兜底。
    if (event.clipboardData.getData('text').length > 0) {
      return
    }
    void (async () => {
      const bridge = typeof window === 'undefined' ? undefined : window.ds
      if (bridge === undefined || typeof bridge.readClipboardImage !== 'function') {
        return
      }
      try {
        const bytes = await bridge.readClipboardImage()
        if (bytes !== null) {
          event.preventDefault()
          await addFiles([fileFromClipboardPng(bytes)])
        }
      } catch (error) {
        onError(describe(error))
      }
    })()
  }

  const handleDrop = (event: DragEvent<HTMLDivElement>): void => {
    event.preventDefault()
    void addFiles(Array.from(event.dataTransfer.files))
  }

  const handleFilePicker = (event: ChangeEvent<HTMLInputElement>): void => {
    const picked = event.target.files === null ? [] : Array.from(event.target.files)
    event.target.value = ''
    void addFiles(picked)
  }

  const removeDraft = (index: number): void => {
    setDrafts((current) => {
      const next = [...current]
      const [removed] = next.splice(index, 1)
      revokePreviewUrl(removed.previewUrl)
      return next
    })
  }

  const submit = (): void => {
    if (!canSend || sessionId === null) {
      return
    }
    const body = buildTurnBody(
      text.trim(),
      drafts.map((draft) => draft.ref),
      mode
    )
    setSending(true)
    void (async () => {
      try {
        await send(sessionId, body)
        setText('')
        for (const draft of drafts) {
          revokePreviewUrl(draft.previewUrl)
        }
        setDrafts([])
        onSent()
      } catch (error) {
        onError(describe(error))
      } finally {
        setSending(false)
      }
    })()
  }

  const handleKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>): void => {
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault()
      submit()
    }
  }

  return (
    <div className="ds-composer" data-testid="composer">
      {/* row 1: mode chips + attach + shortcut hint */}
      <div className="ds-composer-modes">
        <span className="ds-composer-label">{t('composer.modeLabel')}</span>
        {MODES.map((item) => (
          <button
            key={item.id}
            type="button"
            className={`ds-mode-pill${mode === item.id ? ' is-active' : ''}`}
            onClick={() => {
              setMode(item.id)
            }}
            aria-pressed={mode === item.id}
          >
            {t(item.labelKey)}
          </button>
        ))}
        <button
          type="button"
          className="ds-btn-quiet ds-btn-sm"
          onClick={() => {
            fileInput.current?.click()
          }}
          disabled={sessionId === null}
        >
          + {t('composer.attach')}
        </button>
        <input
          ref={fileInput}
          type="file"
          accept="image/png,image/jpeg,image/webp,image/gif"
          multiple
          hidden
          onChange={handleFilePicker}
        />
        <span className="ds-composer-spacer" />
        <span className="ds-hint ds-composer-hint">
          {uploading > 0 ? t('composer.uploading', { count: uploading }) : t('composer.hint')}
        </span>
      </div>

      {/* row 2: input + send */}
      <div className="ds-input ds-input-drop" onDragOver={(event) => event.preventDefault()} onDrop={handleDrop}>
        <div className="ds-input-main">
          <textarea
            className="ds-input-area"
            value={text}
            placeholder={
              sessionId === null ? t('composer.placeholderNoChat') : t('composer.placeholder')
            }
            rows={2}
            disabled={sessionId === null}
            onChange={(event) => {
              setText(event.target.value)
            }}
            onPaste={handlePaste}
            onKeyDown={handleKeyDown}
            data-testid="composer-input"
          />

          {drafts.length > 0 ? (
            <div className="ds-draft-row" data-testid="draft-row">
              {drafts.map((draft, index) => (
                <span key={draft.ref.id} className="ds-draft">
                  {draft.previewUrl !== null ? (
                    <img className="ds-draft-thumb" src={draft.previewUrl} alt={t('composer.draftAlt')} />
                  ) : (
                    <span className="ds-draft-fallback" aria-hidden="true">
                      {t('chat.image')}
                    </span>
                  )}
                  <span className="ds-draft-name">{draft.ref.id}</span>
                  <button
                    type="button"
                    className="ds-draft-remove"
                    aria-label={t('composer.removeImage')}
                    onClick={() => {
                      removeDraft(index)
                    }}
                  >
                    ×
                  </button>
                </span>
              ))}
            </div>
          ) : null}
        </div>

        <button
          type="button"
          className="ds-send"
          onClick={submit}
          disabled={!canSend}
          aria-label={t('composer.send')}
          data-testid="composer-send"
        >
          {sending ? '…' : '➤'}
        </button>
      </div>
    </div>
  )
}
