/**
 * 消息附件展示（B-A6）：图片附件出 32px 缩略图，其余保持 chip。
 *
 * 后端 `attachments_json` 只存引用（id/mime/size），原图需带 Bearer 下载；
 * `<img src>` 无法附加鉴权头，所以缩略图由组件按 id 取 blob → objectURL。
 */

export interface MessageAttachmentItem {
  id: string
  mime: string
}

/** 与后端落盘白名单一致：只给安全位图做缩略图，SVG 等一律不预览。 */
export const THUMBNAIL_MIMES: ReadonlySet<string> = new Set([
  'image/png',
  'image/jpeg',
  'image/jpg',
  'image/webp',
  'image/gif',
])

export function isPreviewableImage(mime: string): boolean {
  return THUMBNAIL_MIMES.has(mime.trim().toLowerCase())
}

/**
 * 把 `attachments_json` 行收窄成 id/mime；缺 id 的行直接丢弃（无法下载）。
 * 只接受数组，坏 JSON/单对象一律当空，避免一条坏数据拖垮整条消息。
 */
export function messageAttachmentItems(raw: unknown): MessageAttachmentItem[] {
  if (!Array.isArray(raw)) {
    return []
  }
  const items: MessageAttachmentItem[] = []
  for (const row of raw) {
    if (typeof row !== 'object' || row === null) {
      continue
    }
    const record = row as Record<string, unknown>
    if (typeof record.id !== 'string' || record.id.trim().length === 0) {
      continue
    }
    items.push({
      id: record.id,
      mime: typeof record.mime === 'string' ? record.mime : '',
    })
  }
  return items
}
