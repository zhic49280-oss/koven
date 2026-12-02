/**
 * 极简安全 Markdown 渲染（P4-04 TranscriptFeed）。
 *
 * 安全模型：**先转义整段 HTML，再只还原白名单语法**。任何 `<img onerror>`、
 * `<script>` 都只会以 `&lt;...` 文本出现；链接只允许 `http(s)://`，
 * `javascript:` / `data:` 一律保持纯文本，不生成 `<a href>`。
 *
 * 不引入第三方 markdown 依赖（P4-04 禁止新增依赖），只覆盖对话流高频语法：
 * 标题、无序/有序列表、引用、代码块、行内代码、粗体/斜体、http(s) 链接。
 */

export function escapeHtml(input: string): string {
  return input
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
}

const CODE_SLOT = '\u0000CODE_SLOT_'

function renderInline(escaped: string): string {
  const codes: string[] = []
  let text = escaped.replace(/`([^`\n]+)`/g, (_match: string, code: string) => {
    codes.push(`<code>${code}</code>`)
    return `${CODE_SLOT}${String(codes.length - 1)}\u0000`
  })

  text = text.replace(
    /\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/g,
    (_match: string, label: string, url: string) => {
      const safeUrl = url.replace(/&quot;|&#39;/g, '')
      return `<a href="${safeUrl}" target="_blank" rel="noreferrer noopener">${label}</a>`
    }
  )
  text = text.replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>')
  text = text.replace(/(^|[^*])\*([^*\n]+)\*/g, '$1<em>$2</em>')
  text = text.replace(new RegExp(`${CODE_SLOT}(\\d+)\\u0000`, 'g'), (_match: string, index: string) => {
    return codes[Number(index)] ?? ''
  })
  return text
}

export function renderMarkdown(source: string): string {
  const lines = source.replace(/\r\n?/g, '\n').split('\n')
  const out: string[] = []
  let paragraph: string[] = []
  let listType: 'ul' | 'ol' | null = null
  let listItems: string[] = []

  const flushParagraph = (): void => {
    if (paragraph.length === 0) {
      return
    }
    const joined = paragraph.map((line) => renderInline(escapeHtml(line))).join('<br/>')
    out.push(`<p>${joined}</p>`)
    paragraph = []
  }

  const flushList = (): void => {
    if (listType === null || listItems.length === 0) {
      listType = null
      listItems = []
      return
    }
    const items = listItems.map((item) => `<li>${renderInline(escapeHtml(item))}</li>`).join('')
    out.push(`<${listType}>${items}</${listType}>`)
    listType = null
    listItems = []
  }

  const flushAll = (): void => {
    flushParagraph()
    flushList()
  }

  let index = 0
  while (index < lines.length) {
    const line = lines[index]

    if (/^\s*```/.test(line)) {
      flushAll()
      const lang = line.replace(/^\s*```/, '').trim()
      index += 1
      const code: string[] = []
      while (index < lines.length && !/^\s*```/.test(lines[index])) {
        code.push(lines[index])
        index += 1
      }
      index += 1 // 跳过收尾 ```
      const langAttr = lang.length > 0 ? ` data-lang="${escapeHtml(lang)}"` : ''
      out.push(`<pre class="ds-code"${langAttr}><code>${escapeHtml(code.join('\n'))}</code></pre>`)
      continue
    }

    if (line.trim().length === 0) {
      flushAll()
      index += 1
      continue
    }

    const heading = /^(#{1,6})\s+(.*)$/.exec(line)
    if (heading !== null) {
      flushAll()
      const level = heading[1].length
      out.push(`<h${String(level)}>${renderInline(escapeHtml(heading[2]))}</h${String(level)}>`)
      index += 1
      continue
    }

    if (/^\s*([-*]|\d+\.)\s+/.test(line)) {
      flushParagraph()
      const ordered = /^\s*\d+\.\s+/.test(line)
      const nextType: 'ul' | 'ol' = ordered ? 'ol' : 'ul'
      if (listType !== null && listType !== nextType) {
        flushList()
      }
      listType = nextType
      listItems.push(line.replace(/^\s*([-*]|\d+\.)\s+/, ''))
      index += 1
      continue
    }

    const quote = /^>\s?(.*)$/.exec(line)
    if (quote !== null) {
      flushAll()
      out.push(`<blockquote>${renderInline(escapeHtml(quote[1]))}</blockquote>`)
      index += 1
      continue
    }

    if (/^\s*([-*_])\1{2,}\s*$/.test(line)) {
      flushAll()
      out.push('<hr/>')
      index += 1
      continue
    }

    flushList()
    paragraph.push(line)
    index += 1
  }

  flushAll()
  return out.join('')
}
