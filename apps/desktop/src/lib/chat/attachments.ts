/**
 * 贴图草稿（P4-04 多模态输入）：剪贴板文件 → 安全校验 → 上传 → 只留引用。
 *
 * 预览用本地 `URL.createObjectURL`（仅渲染层内存），上传后组件丢弃本地
 * Base64/blob，消息正文只带附件 id（05 P4-04 防敷衍红线）。
 */

import type { AttachmentRef } from '@/api/chat'

export function isImageFile(file: File): boolean {
  return file.type.startsWith('image/')
}

export function imageFilesFromList(files: ArrayLike<File>): File[] {
  const picked: File[] = []
  for (let index = 0; index < files.length; index += 1) {
    const file = files[index]
    if (file instanceof File && isImageFile(file)) {
      picked.push(file)
    }
  }
  return picked
}

/**
 * 非图片附件只生成「引用」：不上传、不预览，消息体里只带 id/mime/size。
 * id 带时间戳，保证同名同体积文件重复选择时 React key 不冲突。
 */
export function createLocalFileRef(file: File, nonce: number = Date.now()): AttachmentRef {
  return {
    id: `file:${file.name}:${String(file.size)}:${String(nonce)}`,
    mime: file.type.length > 0 ? file.type : 'application/octet-stream',
    size: file.size,
  }
}

/** 文件夹路径、URL 等文本附件直接拼进输入框，不产生上传请求。 */
export function appendTextEntry(current: string, entry: string): string {
  const value = entry.trim()
  if (value.length === 0) {
    return current
  }
  return current.trim().length === 0 ? value : `${current.replace(/\s+$/, '')}\n${value}`
}

/** 逐张上传；任一张失败即抛出，调用方把错误落到错误条（不吞掉半成功）。 */
export async function uploadImages(
  files: File[],
  upload: (file: File) => Promise<AttachmentRef>
): Promise<AttachmentRef[]> {
  const uploaded: AttachmentRef[] = []
  for (const file of files) {
    uploaded.push(await upload(file))
  }
  return uploaded
}

/** 生成缩略图预览 URL；node/测试环境无 createObjectURL 时返回 null。 */
export function createPreviewUrl(file: File): string | null {
  if (typeof URL === 'undefined' || typeof URL.createObjectURL !== 'function') {
    return null
  }
  return URL.createObjectURL(file)
}

export function revokePreviewUrl(url: string | null): void {
  if (url !== null && typeof URL !== 'undefined' && typeof URL.revokeObjectURL === 'function') {
    URL.revokeObjectURL(url)
  }
}

/** Electron `readClipboardImage()` 的 PNG 字节 → File（拷贝到独立 ArrayBuffer）。 */
export function fileFromClipboardPng(bytes: Uint8Array): File {
  const buffer = new ArrayBuffer(bytes.byteLength)
  new Uint8Array(buffer).set(bytes)
  return new File([buffer], `clipboard-${String(Date.now())}.png`, { type: 'image/png' })
}
