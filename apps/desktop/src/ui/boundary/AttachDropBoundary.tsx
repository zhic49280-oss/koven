/**
 * S8 §17 Attach — drag-and-drop with five real attachment states.
 *
 * Wired to the existing multipart upload (`api/chat.ts` `uploadAttachment`,
 * `POST /projects/{id}/attachments`). Nothing here pretends to upload:
 *
 * - drag-over highlights the input area only;
 * - an unsupported extension or an oversize file becomes a red bar with the
 *   real reason (no request is made);
 * - uploading shows a bar; the upload has no progress stream, so no fake %;
 * - a failed upload keeps the `File` and offers a retry that really re-sends;
 * - done bars show the size the server returned (or the local file size).
 *
 * The size/count limits are the design's (25 MB each, 100 MB total, 10 files).
 */

import { useCallback, useEffect, useImperativeHandle, useMemo, useRef, useState } from 'react'
import type { DragEvent, JSX, ReactNode, Ref } from 'react'
import { useT } from '@/i18n'
import { uploadAttachment } from '@/api/chat'
import type { AttachmentRef, UploadContext } from '@/api/chat'
import { errorText, formatBytes } from './util'
import './boundary.css'

export const ATTACH_MAX_BYTES = 25 * 1024 * 1024
export const ATTACH_MAX_TOTAL_BYTES = 100 * 1024 * 1024
export const ATTACH_MAX_COUNT = 10
export const ATTACH_ALLOWED_EXTENSIONS: readonly string[] = [
  'png',
  'jpg',
  'jpeg',
  'md',
  'txt',
  'log',
  'zip',
]

export type AttachmentItemStatus = 'uploading' | 'done' | 'error' | 'too-large' | 'illegal'

export interface AttachmentItem {
  key: string
  name: string
  size: number
  status: AttachmentItemStatus
  file?: File
  ref?: AttachmentRef
  error?: string
}

export type UploadAttachmentFn = (file: File, context: UploadContext) => Promise<AttachmentRef>

/** Imperative seam for hosts that own their own 「+」 picker (the composer). */
export interface AttachDropBoundaryHandle {
  /** Gate + upload files exactly like a drop does. */
  addFiles: (files: File[]) => void
  /** Forget an uploaded file (the host removed its chip), freeing the quota. */
  forget: (refId: string) => void
}

export interface AttachDropBoundaryProps {
  /** Real project/session ids; required for the multipart endpoint. */
  projectId: string
  sessionId: string
  upload?: UploadAttachmentFn
  maxFileSizeBytes?: number
  maxTotalBytes?: number
  maxCount?: number
  onUploaded?: (ref: AttachmentRef, file: File) => void
  /** Number of files currently in flight, so the host can lock its send button. */
  onBusyChange?: (count: number) => void
  /**
   * Inline mode: no demo card/h3/placeholder. `children` (the host's composer
   * box) is rendered inside the drop zone, and only the non-done bars (uploading
   * / failed / rejected) are drawn above it — finished files are the host's.
   */
  inline?: boolean
  children?: ReactNode
  ref?: Ref<AttachDropBoundaryHandle>
}

/** Extension gate shared by drop and picker; `null` means the file is allowed. */
export function attachmentProblem(
  file: File,
  remainingBytes: number,
  maxFileSizeBytes: number
): 'illegal' | 'too-large' | 'total-limit' | null {
  const name = file.name.toLowerCase()
  const dot = name.lastIndexOf('.')
  const extension = dot >= 0 ? name.slice(dot + 1) : ''
  if (!ATTACH_ALLOWED_EXTENSIONS.includes(extension)) {
    return 'illegal'
  }
  if (file.size > maxFileSizeBytes) {
    return 'too-large'
  }
  if (file.size > remainingBytes) {
    return 'total-limit'
  }
  return null
}

function fileIcon(name: string): JSX.Element {
  const lower = name.toLowerCase()
  if (/\.(png|jpe?g)$/.test(lower)) {
    return (
      <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5">
        <rect x="2.5" y="3.5" width="11" height="9" rx="1.6" />
        <path d="m3.4 11 3.2-3.4 2.3 2.2 1.7-1.8 2.4 3" />
      </svg>
    )
  }
  if (/\.(md|txt|log)$/.test(lower)) {
    return (
      <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5">
        <path d="M5.5 4 3 8l2.5 4M10.5 4 13 8l-2.5 4" />
      </svg>
    )
  }
  return (
    <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6">
      <circle cx="8" cy="8" r="5.8" />
      <path d="M8 5v3.6M8 11h.01" />
    </svg>
  )
}

export default function AttachDropBoundary({
  projectId,
  sessionId,
  upload = uploadAttachment,
  maxFileSizeBytes = ATTACH_MAX_BYTES,
  maxTotalBytes = ATTACH_MAX_TOTAL_BYTES,
  maxCount = ATTACH_MAX_COUNT,
  onUploaded,
  onBusyChange,
  inline = false,
  children,
  ref,
}: AttachDropBoundaryProps): JSX.Element {
  const t = useT()
  const [items, setItems] = useState<AttachmentItem[]>([])
  const [dragging, setDragging] = useState(false)
  const [notice, setNotice] = useState<'limit' | 'total' | null>(null)
  const inputRef = useRef<HTMLInputElement | null>(null)
  const nextKey = useRef(0)

  const uploadingCount = items.filter((item) => item.status === 'uploading').length
  useEffect(() => {
    onBusyChange?.(uploadingCount)
  }, [onBusyChange, uploadingCount])

  const totalBytes = useMemo(
    () => items.reduce((sum, item) => (item.status === 'uploading' || item.status === 'done' ? sum + item.size : sum), 0),
    [items]
  )

  const runUpload = useCallback(
    (item: AttachmentItem): void => {
      const file = item.file
      if (file === undefined) {
        return
      }
      void (async () => {
        try {
          const ref = await upload(file, { projectId, sessionId })
          setItems((current) =>
            current.map((row) =>
              row.key === item.key
                ? { ...row, status: 'done', ref, size: ref.size ?? row.size }
                : row
            )
          )
          onUploaded?.(ref, file)
        } catch (error) {
          setItems((current) =>
            current.map((row) =>
              row.key === item.key ? { ...row, status: 'error', error: errorText(error) } : row
            )
          )
        }
      })()
    },
    [onUploaded, projectId, sessionId, upload]
  )

  const addFiles = useCallback(
    (files: File[]): void => {
      if (files.length === 0) {
        return
      }
      setNotice(null)
      let count = items.length
      let used = totalBytes
      const additions: AttachmentItem[] = []
      let limitHit = false
      let totalHit = false

      for (const file of files) {
        if (count >= maxCount) {
          limitHit = true
          break
        }
        const problem = attachmentProblem(file, maxTotalBytes - used, maxFileSizeBytes)
        if (problem === 'total-limit') {
          totalHit = true
          break
        }
        nextKey.current += 1
        const item: AttachmentItem = {
          key: `att-${String(nextKey.current)}`,
          name: file.name,
          size: file.size,
          status: problem ?? 'uploading',
          file,
          error: problem === 'illegal' ? t('boundary.attach.illegal') : problem === 'too-large' ? t('boundary.attach.tooLarge', { max: formatBytes(maxFileSizeBytes) }) : undefined,
        }
        additions.push(item)
        count += 1
        if (problem === null) {
          used += file.size
        }
      }

      if (additions.length > 0) {
        setItems((current) => [...current, ...additions])
        for (const item of additions) {
          if (item.status === 'uploading') {
            runUpload(item)
          }
        }
      }
      if (limitHit) {
        setNotice('limit')
      } else if (totalHit) {
        setNotice('total')
      }
    },
    [items.length, maxCount, maxFileSizeBytes, maxTotalBytes, runUpload, t, totalBytes]
  )

  const removeItem = useCallback((key: string): void => {
    setItems((current) => current.filter((item) => item.key !== key))
  }, [])

  const retryItem = useCallback(
    (key: string): void => {
      const target = items.find((item) => item.key === key)
      if (target === undefined) {
        return
      }
      const next: AttachmentItem = { ...target, status: 'uploading', error: undefined }
      setItems((current) => current.map((item) => (item.key === key ? next : item)))
      runUpload(next)
    },
    [items, runUpload]
  )

  const handleDrop = useCallback(
    (event: DragEvent<HTMLDivElement>): void => {
      event.preventDefault()
      setDragging(false)
      addFiles(Array.from(event.dataTransfer.files))
    },
    [addFiles]
  )

  useImperativeHandle(
    ref,
    () => ({
      addFiles,
      forget: (refId: string) => {
        setItems((current) => current.filter((item) => item.ref?.id !== refId))
      },
    }),
    [addFiles]
  )

  const itemSizeLabel = (item: AttachmentItem): string => {
    if (item.status === 'uploading') {
      return t('boundary.attach.uploading')
    }
    if (item.status === 'too-large') {
      return `${formatBytes(item.size)} · ${t('boundary.attach.tooLarge', { max: formatBytes(maxFileSizeBytes) })}`
    }
    if (item.status === 'illegal') {
      return t('boundary.attach.illegal')
    }
    if (item.status === 'error') {
      return t('boundary.attach.failed')
    }
    return formatBytes(item.size)
  }

  const renderBar = (item: AttachmentItem): JSX.Element => (
    <span
      key={item.key}
      className={`att${item.status === 'error' || item.status === 'too-large' || item.status === 'illegal' ? ' err' : ''}`}
      data-state={item.status}
      data-testid={`attach-item-${item.key}`}
    >
      <span className="ico">{fileIcon(item.name)}</span>
      {item.name}
      <span className="sz" title={item.error}>
        {itemSizeLabel(item)}
      </span>
      {item.status === 'error' ? (
        <button
          type="button"
          className="rm retry"
          aria-label={t('boundary.attach.retry')}
          title={item.error ?? t('boundary.attach.retry')}
          data-testid={`attach-retry-${item.key}`}
          onClick={() => {
            retryItem(item.key)
          }}
        >
          <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.8">
            <path d="M13 8a5 5 0 1 1-1.5-3.6" />
            <path d="M13 3v3h-3" />
          </svg>
        </button>
      ) : null}
      <button
        type="button"
        className="rm"
        aria-label={t('boundary.attach.remove', { name: item.name })}
        onClick={() => {
          removeItem(item.key)
        }}
      >
        <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="2.2">
          <path d="M4 4l8 8M12 4l-8 8" />
        </svg>
      </button>
    </span>
  )

  const dragHandlers = {
    onDragEnter: (event: DragEvent<HTMLDivElement>): void => {
      event.preventDefault()
      setDragging(true)
    },
    onDragOver: (event: DragEvent<HTMLDivElement>): void => {
      event.preventDefault()
      setDragging(true)
    },
    onDragLeave: (event: DragEvent<HTMLDivElement>): void => {
      if (!event.currentTarget.contains(event.relatedTarget as Node | null)) {
        setDragging(false)
      }
    },
    onDrop: handleDrop,
  }

  const overlay = (
    <div className={`dd-overlay${dragging ? ' on' : ''}`} aria-hidden={!dragging} data-testid="attach-overlay">
      <div>
        <b>{t('boundary.attach.dropTitle')}</b>
        <span>{t('boundary.attach.dropHint', { max: formatBytes(maxFileSizeBytes) })}</span>
      </div>
    </div>
  )

  const limitNotices = (
    <>
      {notice === 'limit' ? (
        <p className="hint err" data-testid="attach-limit">
          {t('boundary.attach.limit', { max: maxCount })}
        </p>
      ) : null}
      {notice === 'total' ? (
        <p className="hint err" data-testid="attach-total">
          {t('boundary.attach.totalLimit', { total: formatBytes(maxTotalBytes) })}
        </p>
      ) : null}
    </>
  )

  const hiddenInput = (
    <input
      ref={inputRef}
      type="file"
      multiple
      hidden
      data-testid="attach-input"
      onChange={(event) => {
        addFiles(Array.from(event.target.files ?? []))
        event.target.value = ''
      }}
    />
  )

  // Inline: the host's composer box is the drop zone. Finished files are the
  // host's to draw; only the bars that still need the user (uploading / failed /
  // rejected) stay here, so a failed upload keeps its real retry. The states
  // root wraps only the bars and the overlay — the host's box must not inherit
  // the states reset (buttons would lose their own design).
  if (inline) {
    const bars = items.filter((item) => item.status !== 'done')
    return (
      <div
        className="kv-attach-host"
        data-testid="attach-boundary"
        onDragEnter={dragHandlers.onDragEnter}
        onDragOver={dragHandlers.onDragOver}
        onDragLeave={dragHandlers.onDragLeave}
        onDrop={dragHandlers.onDrop}
      >
        <div className="attach-zone" data-testid="attach-zone">
          {bars.length > 0 ? (
            <div className="kv-states-root attach-inline">
              <div className="atts" data-testid="attach-list">
                {bars.map(renderBar)}
              </div>
            </div>
          ) : null}
          {children}
          <div className="kv-states-root attach-inline attach-overlay">
            <div className={`dd-overlay${dragging ? ' on' : ''}`} aria-hidden={!dragging} data-testid="attach-overlay">
              <div>
                <b>{t('boundary.attach.dropTitle')}</b>
                <span>{t('boundary.attach.dropHint', { max: formatBytes(maxFileSizeBytes) })}</span>
              </div>
            </div>
          </div>
        </div>
        {hiddenInput}
        {notice === null ? null : <div className="kv-states-root attach-inline">{limitNotices}</div>}
      </div>
    )
  }

  return (
    <div className="kv-states-root" data-testid="attach-boundary">
      <div className="demo">
        <h3>{t('boundary.attach.title')}</h3>
        <div className="composer-demo" data-testid="attach-zone" {...dragHandlers}>
          <div className="atts" data-testid="attach-list">
            {items.map(renderBar)}
          </div>
          <div className="cm-input">{t('boundary.attach.placeholder')}</div>
          <div className="cm-foot">
            <span className="sp">{t('boundary.attach.foot', { max: formatBytes(maxFileSizeBytes), total: formatBytes(maxTotalBytes) })}</span>
          </div>
          {overlay}
        </div>
        <div className="row" style={{ marginTop: 9 }}>
          {hiddenInput}
          <button
            type="button"
            className="btn sm"
            data-testid="attach-browse"
            onClick={() => {
              inputRef.current?.click()
            }}
          >
            {t('boundary.attach.browse')}
          </button>
        </div>
        {limitNotices}
        <div className="note">{t('boundary.attach.note')}</div>
      </div>
    </div>
  )
}
