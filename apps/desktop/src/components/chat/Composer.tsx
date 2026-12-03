/**
 * 中栏多模态输入区（03 §2.3-4）：
 * - `Ctrl+V` 粘贴截图 / 拖拽 / 选择文件 → 立即 `POST /projects/{id}/attachments`；
 * - 上传成功只保留附件引用（缩略图用本地 objectURL），消息正文绝不带 Base64；
 * - `Enter` 发送、`Shift+Enter` 换行；发送成功回调让上层拉 snapshot 校准。
 */

import { useEffect, useRef, useState } from 'react'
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
  /** 会话类型：只读 / 独立分支。只决定「能不能写」，不是输入区的模式。 */
  workspaceMode?: 'readonly_head' | 'isolated_worktree' | null
  /** 当前 run 是否在跑：为真时发送键变「停止」，且允许继续发消息作为引导。 */
  runActive?: boolean
  onSent: () => void
  onError: (message: string) => void
  /** 乐观气泡：消息发出前先把文字放进列表，避免「点了没反应」。 */
  onOptimistic?: (text: string) => void
  /** 停止当前运行。 */
  onStop?: () => void
  /** 运行中继续发消息 = 引导（steer），不是开新一轮。 */
  onSteer?: (text: string) => Promise<void> | void
  /** 单测注入点；生产走真实 multipart 上传。 */
  upload?: (file: File) => Promise<AttachmentRef>
  /** 单测注入点；生产走 `POST /sessions/{id}/turns`。 */
  send?: typeof sendTurn
}

/** 运行方式：只影响「怎么跑」，与会话能不能写无关。只读会话固定 audit。 */
const RUN_MODES: ReadonlyArray<{ id: 'collab' | 'goal'; labelKey: MessageKey }> = [
  { id: 'collab', labelKey: 'composer.mode.collab' },
  { id: 'goal', labelKey: 'composer.mode.goal' },
]

type RunMode = (typeof RUN_MODES)[number]['id']
type Mode = 'collab' | 'audit' | 'goal' 

function describe(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
}

export default function Composer({
  projectId,
  sessionId,
  workspaceMode = null,
  runActive = false,
  onSent,
  onError,
  onOptimistic,
  onStop,
  onSteer,
  upload,
  send = sendTurn,
}: ComposerProps): JSX.Element {
  const t = useT()
  const [text, setText] = useState('')
  const readOnly = workspaceMode === 'readonly_head'
  const [runMode, setRunMode] = useState<RunMode>('collab')
  // 只读会话没有写权限，运行方式只能是 audit（不展示给用户选）。
  const mode: Mode = readOnly ? 'audit' : runMode
  const [drafts, setDrafts] = useState<Draft[]>([])
  const [uploading, setUploading] = useState(0)
  const [sending, setSending] = useState(false)
  const fileInput = useRef<HTMLInputElement | null>(null)
  const textarea = useRef<HTMLTextAreaElement | null>(null)

  // 新建/切换会话后立刻能打字：输入框从禁用变可用时把焦点交过去。
  // 为什么不是 autoFocus：Composer 只在应用启动时挂载一次，那时还没有会话。
  useEffect(() => {
    if (sessionId !== null) {
      textarea.current?.focus()
    }
  }, [sessionId])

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
    const payload = text.trim()
    const body = buildTurnBody(
      payload,
      drafts.map((draft) => draft.ref),
      mode
    )
    const pendingDrafts = drafts
    setSending(true)
    // 先把输入区的状态清掉并上屏，再发请求：慢的时候用户也能看到自己发出去了。
    setText('')
    setDrafts([])
    for (const draft of pendingDrafts) {
      revokePreviewUrl(draft.previewUrl)
    }
    onOptimistic?.(payload)

    void (async () => {
      try {
        if (runActive && onSteer !== undefined) {
          // 运行中继续发消息 = 引导当前这轮，而不是开新一轮。
          await onSteer(payload)
        } else {
          await send(sessionId, body)
        }
        onSent()
      } catch (error) {
        // 发失败绝不吞掉用户输入：文字放回输入框，并如实报错。
        setText((current) => (current.length > 0 ? current : payload))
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
      {/* row 1: session-kind badge + run mode + attach + shortcut hint */}
      <div className="ds-composer-modes">
        {workspaceMode !== null ? (
          <span
            className={`ds-caps-badge${readOnly ? ' is-readonly' : ''}`}
            data-testid="composer-workspace-mode"
            title={readOnly ? t('composer.readonlyHint') : t('composer.writableHint')}
          >
            {readOnly ? t('composer.readonly') : t('composer.writable')}
          </span>
        ) : null}
        {readOnly ? null : (
          <>
            <span className="ds-composer-label">{t('composer.runModeLabel')}</span>
            {RUN_MODES.map((item) => (
              <button
                key={item.id}
                type="button"
                className={`ds-mode-pill${runMode === item.id ? ' is-active' : ''}`}
                onClick={() => {
                  setRunMode(item.id)
                }}
                aria-pressed={runMode === item.id}
              >
                {t(item.labelKey)}
              </button>
            ))}
          </>
        )}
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
            ref={textarea}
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

        {runActive && onStop !== undefined ? (
          <button
            type="button"
            className="ds-send ds-send--stop"
            onClick={onStop}
            aria-label={t('composer.stop')}
            title={t('composer.stopHint')}
            data-testid="composer-stop"
          >
            ■
          </button>
        ) : null}
        <button
          type="button"
          className="ds-send"
          onClick={submit}
          disabled={!canSend}
          aria-label={runActive ? t('composer.steer') : t('composer.send')}
          data-testid="composer-send"
        >
          {sending ? '…' : '➤'}
        </button>
      </div>
    </div>
  )
}
