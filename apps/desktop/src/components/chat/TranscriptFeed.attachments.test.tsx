/**
 * B-A6：消息附件缩略图 / chip / 预览，以及附件行收窄。
 *
 * 只断言可观察渲染：图片 mime + 已解析 URL → 32px <img>；非图片 → chip；
 * objectURL 缺失时退回 chip，绝不显示破图。
 */

import { describe, expect, it } from 'vitest'
import { renderMarkup } from '@/test/render'
import type { ChatTurn } from '@/types/swarm'
import TranscriptFeed from './TranscriptFeed'
import MessageAttachments, { AttachmentPreview } from './MessageAttachments'
import { isPreviewableImage, messageAttachmentItems } from './attachmentItems'

function turn(overrides: Partial<ChatTurn>): ChatTurn {
  return {
    id: 't1',
    session_id: 's1',
    seq: 1,
    role: 'user',
    content: 'look',
    created_at: Date.now(),
    ...overrides,
  }
}

describe('messageAttachmentItems', () => {
  it('只保留有 id 的行，mime 缺失按空串，坏数组当空', () => {
    expect(
      messageAttachmentItems([
        { id: 'att-1', mime: 'image/png' },
        { mime: 'image/png' },
        { id: '  ' },
        'nope',
        null,
      ])
    ).toEqual([{ id: 'att-1', mime: 'image/png' }])
    expect(messageAttachmentItems('not-an-array')).toEqual([])
    expect(messageAttachmentItems(undefined)).toEqual([])
  })

  it('只给 png/jpeg/webp/gif 走缩略图，SVG 不预览', () => {
    expect(isPreviewableImage('image/png')).toBe(true)
    expect(isPreviewableImage('IMAGE/JPEG')).toBe(true)
    expect(isPreviewableImage('image/jpg')).toBe(true)
    expect(isPreviewableImage('image/webp')).toBe(true)
    expect(isPreviewableImage('image/gif')).toBe(true)
    expect(isPreviewableImage('image/svg+xml')).toBe(false)
    expect(isPreviewableImage('application/pdf')).toBe(false)
  })
})

describe('消息附件渲染', () => {
  it('图片附件渲染 32px 缩略图（不再只显示 chip）', () => {
    const html = renderMarkup(
      <TranscriptFeed
        messages={[
          turn({ attachments_json: [{ id: 'att-1', mime: 'image/png', size: 4 }] }),
        ]}
        waves={[]}
        attachmentUrls={{ 'att-1': 'blob:thumb-1' }}
      />
    )
    expect(html).toContain('data-testid="attachment-thumb"')
    expect(html).toContain('data-testid="attachment-thumb-img"')
    expect(html).toContain('src="blob:thumb-1"')
    expect(html).toContain('width="32"')
    expect(html).toContain('height="32"')
    expect(html).not.toContain('data-testid="attachment-chip"')
  })

  it('非图片附件保持 chip，不生成 <img>', () => {
    const html = renderMarkup(
      <TranscriptFeed
        messages={[
          turn({ attachments_json: [{ id: 'att-2', mime: 'application/pdf', size: 9 }] }),
        ]}
        waves={[]}
        attachmentUrls={{ 'att-2': 'blob:should-not-be-used' }}
      />
    )
    expect(html).toContain('data-testid="attachment-chip"')
    expect(html).toContain('附件 · att-2')
    expect(html).not.toContain('<img')
    expect(html).not.toContain('blob:should-not-be-used')
  })

  it('图片 URL 还没解析出来时退回 chip，不渲染破图', () => {
    const html = renderMarkup(
      <TranscriptFeed
        messages={[turn({ attachments_json: [{ id: 'att-3', mime: 'image/png' }] })]}
        waves={[]}
      />
    )
    expect(html).toContain('data-testid="attachment-chip"')
    expect(html).not.toContain('data-testid="attachment-thumb-img"')
  })

  it('点击预览用的遮罩独立组件可渲染原图', () => {
    const html = renderMarkup(
      <AttachmentPreview src="blob:full" label="图片 · att-1" onClose={() => undefined} />
    )
    expect(html).toContain('role="dialog"')
    expect(html).toContain('data-testid="attachment-preview"')
    expect(html).toContain('data-testid="attachment-preview-img"')
    expect(html).toContain('src="blob:full"')
    expect(html).toContain('关闭预览')
  })

  it('混合附件：图片出缩略图，非图片仍 chip', () => {
    const html = renderMarkup(
      <MessageAttachments
        items={[
          { id: 'att-img', mime: 'image/webp' },
          { id: 'att-doc', mime: 'text/markdown' },
        ]}
        urls={{ 'att-img': 'blob:webp' }}
      />
    )
    expect(html).toContain('src="blob:webp"')
    expect(html).toContain('附件 · att-doc')
    expect(html.match(/data-testid="attachment-chip"/g)).toHaveLength(1)
  })
})
