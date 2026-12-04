/**
 * 消息附件列表（B-A6）：
 * - png/jpeg/webp/gif → 32px 缩略图，点击在遮罩里看原图；
 * - 其他附件维持 chip（文件名/附件 id），不伪造缩略图；
 * - 原图下载失败或环境不支持 objectURL 时退回 chip，不显示破图。
 */

import { useEffect, useRef, useState } from 'react'
import type { JSX } from 'react'
import { useT } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import { revokePreviewUrl } from './attachments'
import { isPreviewableImage } from './attachmentItems'
import type { MessageAttachmentItem } from './attachmentItems'

type Translate = (key: MessageKey, vars?: Record<string, string | number>) => string

export function attachmentLabel(item: MessageAttachmentItem, t: Translate): string {
  const kind = item.mime.toLowerCase().startsWith('image/') ? t('chat.image') : t('chat.file')
  return `${kind} · ${item.id}`
}

export interface AttachmentPreviewProps {
  src: string
  label: string
  onClose: () => void
}

/** 全屏遮罩预览；点击遮罩/按钮关闭，图片本身不触发关闭。 */
export function AttachmentPreview({ src, label, onClose }: AttachmentPreviewProps): JSX.Element {
  const t = useT()
  // Esc 关闭；遮罩本身也能点，键盘用户不用找关闭按钮。
  useEffect(() => {
    const handleKey = (event: globalThis.KeyboardEvent): void => {
      if (event.key === 'Escape') {
        onClose()
      }
    }
    document.addEventListener('keydown', handleKey)
    return () => {
      document.removeEventListener('keydown', handleKey)
    }
  }, [onClose])
  return (
    <div
      className="ds-attachment-preview"
      role="dialog"
      aria-modal="true"
      aria-label={t('chat.attachmentPreview')}
      data-testid="attachment-preview"
      onClick={onClose}
    >
      <button
        type="button"
        className="ds-attachment-preview-close"
        aria-label={t('chat.attachmentClose')}
        data-testid="attachment-preview-close"
        onClick={onClose}
      >
        ×
      </button>
      <img
        className="ds-attachment-preview-img"
        src={src}
        alt={label}
        data-testid="attachment-preview-img"
        onClick={(event) => {
          event.stopPropagation()
        }}
      />
    </div>
  )
}

export interface MessageAttachmentsProps {
  items: MessageAttachmentItem[]
  /** 已解析好的 objectURL（单测/缓存注入）；缺省时组件按 id 自行下载。 */
  urls?: Record<string, string>
  /** 生产默认走 `fetchAttachmentObjectUrl`；注入点仅用于测试。 */
  load?: (id: string) => Promise<string | null>
}

function AttachmentThumb({
  item,
  src,
  load,
  onOpen,
}: {
  item: MessageAttachmentItem
  src: string | null
  load?: (id: string) => Promise<string | null>
  onOpen: (src: string, label: string) => void
}): JSX.Element {
  const t = useT()
  const [loaded, setLoaded] = useState<string | null>(null)
  const [failed, setFailed] = useState(false)
  const createdRef = useRef<string | null>(null)

  useEffect(() => {
    if (src !== null || !isPreviewableImage(item.mime) || load === undefined) {
      return
    }
    let live = true
    void load(item.id)
      .then((url) => {
        if (!live) {
          revokePreviewUrl(url)
          return
        }
        createdRef.current = url
        setLoaded(url)
      })
      .catch(() => {
        if (live) {
          setFailed(true)
        }
      })
    return () => {
      live = false
      revokePreviewUrl(createdRef.current)
      createdRef.current = null
    }
  }, [item.id, item.mime, src, load])

  const url = isPreviewableImage(item.mime) ? (src ?? loaded) : null
  const label = attachmentLabel(item, t)

  if (url === null || failed) {
    return (
      <span className="ds-attachment-chip" data-testid="attachment-chip">
        {label}
      </span>
    )
  }

  return (
    <button
      type="button"
      className="ds-attachment-thumb"
      title={label}
      aria-label={t('chat.attachmentOpen', { name: label })}
      data-testid="attachment-thumb"
      onClick={() => {
        onOpen(url, label)
      }}
    >
      <img
        className="ds-attachment-thumb-img"
        src={url}
        alt={label}
        width={32}
        height={32}
        data-testid="attachment-thumb-img"
      />
    </button>
  )
}

export default function MessageAttachments({
  items,
  urls = {},
  load,
}: MessageAttachmentsProps): JSX.Element {
  const [preview, setPreview] = useState<{ src: string; label: string } | null>(null)
  return (
    <>
      <div className="ds-msg-attachments" data-testid="message-attachments">
        {items.map((item, index) => (
          <AttachmentThumb
            key={`${item.id}:${String(index)}`}
            item={item}
            src={urls[item.id] ?? null}
            load={load}
            onOpen={(src, label) => {
              setPreview({ src, label })
            }}
          />
        ))}
      </div>
      {preview === null ? null : (
        <AttachmentPreview
          src={preview.src}
          label={preview.label}
          onClose={() => {
            setPreview(null)
          }}
        />
      )}
    </>
  )
}
