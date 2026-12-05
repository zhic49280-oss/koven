/**
 * P4-04 贴图输入：粘贴图片必须走 upload，消息体只带附件引用（禁止 Base64）。
 */

import { describe, expect, it, vi } from 'vitest'
import { renderMarkup } from '@/test/render'
import Composer, { ComposerStatus, ReasoningPicker } from './Composer'
import { buildTurnBody, uploadAttachment } from './chatApi'
import type { AttachmentRef } from './chatApi'
import { fileFromClipboardPng, imageFilesFromList, uploadImages } from './attachments'

const PNG = new File([new Uint8Array([137, 80, 78, 71])], 'shot.png', { type: 'image/png' })
const TXT = new File(['hello'], 'note.txt', { type: 'text/plain' })

describe('Composer', () => {
  it('无会话时输入与发送禁用，仍渲染贴图入口', () => {
    const html = renderMarkup(
      <Composer
        projectId={null}
        sessionId={null}
        value=""
        onChange={() => undefined}
        onSent={() => undefined}
        onError={() => undefined}
      />
    )
    expect(html).toContain('data-testid="composer"')
    expect(html).toContain('先选择或新建一个对话')
    expect(html).toContain('添加附件')
    expect(html).toContain('disabled=""')
  })

  it('有会话时渲染发送按钮与 Ctrl+V 提示', () => {
    const html = renderMarkup(
      <Composer
        projectId="p1"
        sessionId="s1"
        value=""
        onChange={() => undefined}
        onSent={() => undefined}
        onError={() => undefined}
      />
    )
    expect(html).toContain('Ctrl+V 粘贴图片')
    expect(html).toContain('data-testid="composer-send"')
  })

  it('输入框下方是「模型按钮 + 用量状态行」；思考档位不再常驻主界面', () => {
    const html = renderMarkup(
      <Composer
        projectId="p1"
        sessionId="s1"
        value=""
        onChange={() => undefined}
        onSent={() => undefined}
        onError={() => undefined}
        onModelChange={() => undefined}
        onReasoningChange={() => undefined}
      />
    )
    expect(html).toContain('data-testid="composer-status"')
    expect(html).toContain('data-testid="composer-model-picker"')
    expect(html).toContain('data-testid="composer-model-button"')
    // 旧的两行控件（底部 footer + 常驻思考档位）已移除。
    expect(html).not.toContain('data-testid="composer-footer"')
    expect(html).not.toContain('data-testid="composer-reasoning-medium"')
    // 没有用量数据时状态行只剩模型按钮，不渲染 0/0。
    expect(html).not.toContain('data-testid="composer-usage"')
    expect(html).not.toContain('0/0')
  })
})

describe('用量状态行与详情', () => {
  const USAGE = {
    context: {
      used_tokens: 335000,
      window: 1000000,
      ratio: 0.335,
      baseline: 'usage',
      anchored_at_seq: 42,
    },
    cache: { prompt_tokens: 12000, cached_tokens: 12000, hit_ratio: 1 },
    speed: { completion_tokens: 640, latency_ms: 10000, tokens_per_second: 64 },
    model: { provider: 'xiaomi', model: 'mimo-v2.6-flash' },
    updated_at: '2026-12-05T12:30:00+08:00',
    sources: { window: 'model_catalog', usage: 'llm_requests' },
  }

  it('状态行显示模型名与上下文 / 缓存 / 速度', () => {
    const html = renderMarkup(
      <ComposerStatus
        usage={USAGE}
        modelControl={<span data-testid="fake-model-button">小米 MiMo</span>}
      />
    )
    expect(html).toContain('data-testid="composer-usage"')
    expect(html).toContain('上下文 335k/1M (34%)')
    expect(html).toContain('缓存 100%')
    expect(html).toContain('64 t/s')
    expect(html).toContain('data-testid="fake-model-button"')
  })

  it('全部 null 时状态行不渲染用量按钮', () => {
    const empty = {
      context: {
        used_tokens: null,
        window: null,
        ratio: null,
        baseline: null,
        anchored_at_seq: null,
      },
      cache: { prompt_tokens: null, cached_tokens: null, hit_ratio: null },
      speed: { completion_tokens: null, latency_ms: null, tokens_per_second: null },
      model: { provider: '', model: '' },
      updated_at: null,
      sources: { window: 'unavailable', usage: 'llm_requests' },
    }
    const html = renderMarkup(<ComposerStatus usage={empty} />)
    expect(html).toContain('data-testid="composer-status"')
    expect(html).not.toContain('data-testid="composer-usage"')
  })

  it('点开详情渲染明细行（输入 / 缓存 / 输出 / 耗时 / 上次调用 / 来源）', () => {
    const html = renderMarkup(<ComposerStatus usage={USAGE} detailOpen />)
    expect(html).toContain('data-testid="composer-usage-detail"')
    expect(html).toContain('data-testid="composer-usage-row-prompt"')
    expect(html).toContain('data-testid="composer-usage-row-cached"')
    expect(html).toContain('data-testid="composer-usage-row-completion"')
    expect(html).toContain('data-testid="composer-usage-row-latency"')
    expect(html).toContain('data-testid="composer-usage-row-model"')
    expect(html).toContain('data-testid="composer-usage-row-updated"')
    expect(html).toContain('data-testid="composer-usage-row-sources"')
    expect(html).toContain('12,000')
    expect(html).toContain('10s')
    expect(html).toContain('xiaomi · mimo-v2.6-flash')
  })

  it('思考档位收进弹层：单独渲染时默认 medium', () => {
    const html = renderMarkup(<ReasoningPicker value="medium" onChange={() => undefined} />)
    expect(html).toContain('data-testid="composer-reasoning"')
    expect(html).toContain('data-testid="composer-reasoning-low"')
    expect(html).toContain('data-testid="composer-reasoning-high"')
    expect(html).toMatch(/aria-pressed="true"[^>]*data-testid="composer-reasoning-medium"/)
    expect(html).toMatch(/aria-pressed="false"[^>]*data-testid="composer-reasoning-low"/)
  })
})

describe('输入框动作按钮与运行方式', () => {
  it('空闲时只有发送、没有停止，且不再渲染「运行方式 / 协作 / 自动」', () => {
    const html = renderMarkup(
      <Composer
        projectId="p1"
        sessionId="s1"
        value=""
        onChange={() => undefined}
        onSent={() => undefined}
        onError={() => undefined}
        onStop={() => undefined}
      />
    )
    expect(html).toContain('data-testid="composer-send"')
    expect(html).not.toContain('data-testid="composer-stop"')
    expect(html).not.toContain('运行方式')
    expect(html).not.toContain('协作')
    expect(html).not.toContain('自动')
  })

  it('runActive 时只有停止，发送按钮不渲染（两者不同时出现）', () => {
    const html = renderMarkup(
      <Composer
        projectId="p1"
        sessionId="s1"
        value=""
        onChange={() => undefined}
        runActive
        onSent={() => undefined}
        onError={() => undefined}
        onStop={() => undefined}
      />
    )
    expect(html).toContain('data-testid="composer-stop"')
    expect(html).not.toContain('data-testid="composer-send"')
    expect(html).toContain('aria-label="停止"')
  })

  it('运行时输入框提示改成引导（Enter 走 onSteer，不新开一轮）', () => {
    const html = renderMarkup(
      <Composer
        projectId="p1"
        sessionId="s1"
        value=""
        onChange={() => undefined}
        runActive
        onSent={() => undefined}
        onError={() => undefined}
        onStop={() => undefined}
        onSteer={() => undefined}
      />
    )
    expect(html).toContain('运行中：回车发送引导，不会新开一轮')
    expect(html).toContain('data-testid="composer-input"')
  })

  it('默认没有「处理中」与 toast（只有真实命令才出现）', () => {
    const html = renderMarkup(
      <Composer
        projectId="p1"
        sessionId="s1"
        value=""
        onChange={() => undefined}
        onSent={() => undefined}
        onError={() => undefined}
      />
    )
    expect(html).not.toContain('data-testid="composer-busy"')
    expect(html).not.toContain('data-testid="composer-toast"')
  })

  it('buildTurnBody 不含 mode 字段（后端按会话 agent_mode 决定）', () => {
    const body = buildTurnBody('你好', [{ id: 'att-1', mime: 'image/png' }])
    expect(Object.keys(body).sort()).toEqual(['attachments', 'content'])
    expect('mode' in body).toBe(false)
    expect(JSON.stringify(body)).not.toContain('"mode"')
    expect(body).toEqual({
      content: '你好',
      attachments: [{ id: 'att-1', mime: 'image/png' }],
    })
  })
})

describe('输入框 `/` 命令（P5）', () => {
  it('输入 `/` 弹出全部命令，默认高亮第一条', () => {
    const html = renderMarkup(
      <Composer
        projectId="p1"
        sessionId="s1"
        value="/"
        onChange={() => undefined}
        onSent={() => undefined}
        onError={() => undefined}
      />
    )
    expect(html).toContain('data-testid="slash-menu"')
    expect(html).toContain('data-testid="slash-option-new"')
    expect(html).toContain('data-testid="slash-option-model"')
    expect(html).toContain('data-testid="slash-option-clear"')
    expect(html).toContain('data-testid="slash-option-usage"')
    expect(html).toContain('data-testid="slash-option-models"')
    expect(html).toContain('data-testid="slash-option-refresh"')
    expect(html).toContain('data-testid="slash-option-export"')
    expect(html).toContain('data-testid="slash-option-compact"')
    expect(html).toContain('data-testid="slash-option-prune"')
    expect(html).toContain('/new')
    expect(html).toContain('/model')
    expect(html).toContain('/clear')
    expect(html).toContain('/usage')
    expect(html).toContain('/models')
    expect(html).toContain('/refresh')
    expect(html).toContain('/export')
    expect(html).toContain('/compact')
    expect(html).toContain('/prune')
    expect(html).toMatch(/aria-selected="true"[^>]*data-testid="slash-option-new"/)
  })

  it('输入前缀只留命中的命令', () => {
    const html = renderMarkup(
      <Composer
        projectId="p1"
        sessionId="s1"
        value="/mo"
        onChange={() => undefined}
        onSent={() => undefined}
        onError={() => undefined}
      />
    )
    expect(html).toContain('data-testid="slash-option-model"')
    expect(html).not.toContain('data-testid="slash-option-new"')
    expect(html).not.toContain('data-testid="slash-option-clear"')
  })

  it('普通正文不弹命令菜单', () => {
    const html = renderMarkup(
      <Composer
        projectId="p1"
        sessionId="s1"
        value="帮我改一下登录"
        onChange={() => undefined}
        onSent={() => undefined}
        onError={() => undefined}
      />
    )
    expect(html).not.toContain('data-testid="slash-menu"')
  })

  it('草稿来自上层 value（受控），组件不再自己持有正文', () => {
    const html = renderMarkup(
      <Composer
        projectId="p1"
        sessionId="s1"
        value="半句草稿"
        onChange={() => undefined}
        onSent={() => undefined}
        onError={() => undefined}
      />
    )
    expect(html).toContain('半句草稿')
  })
})

describe('粘贴图片上传', () => {
  it('只挑图片文件并逐张调用 upload', async () => {
    const picked = imageFilesFromList([PNG, TXT])
    expect(picked).toEqual([PNG])

    const upload = vi.fn<(file: File) => Promise<AttachmentRef>>().mockResolvedValue({
      id: 'att-1',
      mime: 'image/png',
      size: 4,
    })
    const uploaded = await uploadImages(picked, upload)
    expect(upload).toHaveBeenCalledTimes(1)
    expect(upload).toHaveBeenCalledWith(PNG)
    expect(uploaded).toEqual([{ id: 'att-1', mime: 'image/png', size: 4 }])
  })

  it('剪贴板 PNG 字节转 File 后可上传', async () => {
    const file = fileFromClipboardPng(new Uint8Array([137, 80, 78, 71]))
    expect(file.type).toBe('image/png')
    expect(file.name).toMatch(/^clipboard-\d+\.png$/)
    const upload = vi.fn().mockResolvedValue({ id: 'att-2', mime: 'image/png' })
    await uploadImages([file], upload)
    expect(upload).toHaveBeenCalledWith(file)
  })

  it('buildTurnBody 只保留附件 id/mime，不含 data: / base64', () => {
    const body = buildTurnBody('看看这个报错', [
      { id: 'att-1', mime: 'image/png', size: 4096, width: 100, height: 80 },
    ])
    const json = JSON.stringify(body)
    expect(json).not.toContain('data:')
    expect(json).not.toContain('base64')
    expect(json).not.toContain('4096')
    expect(body.attachments).toEqual([{ id: 'att-1', mime: 'image/png' }])
  })

  it('uploadAttachment 发送 multipart 到项目附件端点并带 Bearer', async () => {
    const calls: Array<{ url: string; init?: RequestInit }> = []
    const fetchImpl = vi.fn((url: string, init?: RequestInit) => {
      calls.push({ url, init })
      return Promise.resolve(
        new Response(JSON.stringify({ id: 'att-9', mime: 'image/png', size: 4 }), { status: 200 })
      )
    })

    const ref = await uploadAttachment(PNG, {
      projectId: 'proj-1',
      sessionId: 'sess-1',
      fetchImpl,
      runtime: () => Promise.resolve({ baseUrl: 'http://127.0.0.1:51234', token: 'tok' }),
    })

    expect(ref).toEqual({ id: 'att-9', mime: 'image/png', size: 4, width: null, height: null })
    expect(calls[0].url).toBe('http://127.0.0.1:51234/api/v1/projects/proj-1/attachments')
    const headers = calls[0].init?.headers as Record<string, string>
    expect(headers.Authorization).toBe('Bearer tok')
    const form = calls[0].init?.body as FormData
    expect(form.get('session_id')).toBe('sess-1')
    const uploaded = form.get('file') as File
    expect(uploaded.name).toBe('shot.png')
  })
})
