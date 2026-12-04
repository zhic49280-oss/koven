/**
 * B-A6：`@file` token 解析、路径过滤与替换；补全浮层只渲染过滤后的路径。
 */

import { describe, expect, it } from 'vitest'
import { renderMarkup } from '@/test/render'
import { MentionMenu } from './Composer'
import { parseProjectFiles } from './chatApi'
import { filterProjectFiles, findMentionToken, insertMention } from './mentions'

const FILES = [
  'README.md',
  'src/app.ts',
  'src/components/Button.tsx',
  'src/components/button.css',
  'deep/dir/target.ts',
  'src/target.ts',
  'src/other/target-helper.ts',
]

describe('findMentionToken', () => {
  it('光标处的 @query 定位到 @ 下标', () => {
    const text = 'please review @src/comp'
    expect(findMentionToken(text, text.length)).toEqual({
      start: text.indexOf('@'),
      query: 'src/comp',
    })
  })

  it('行首 @ 与换行后的 @ 都能触发；空 query 列出全部', () => {
    expect(findMentionToken('@REA', 4)).toEqual({ start: 0, query: 'REA' })
    expect(findMentionToken('line1\n@x', 8)).toEqual({ start: 6, query: 'x' })
    expect(findMentionToken('@', 1)).toEqual({ start: 0, query: '' })
  })

  it('邮件中间 @、@ 后已有空格、跨词都不触发', () => {
    expect(findMentionToken('mail a@b.com', 12)).toBeNull()
    expect(findMentionToken('@src ', 5)).toBeNull()
    expect(findMentionToken('plain text', 10)).toBeNull()
  })
})

describe('insertMention', () => {
  it('只替换 token，保留后续文字且不重复空格', () => {
    const text = 'fix @src/comp now'
    const token = findMentionToken(text, 'fix @src/comp'.length)
    expect(token).not.toBeNull()
    const next = insertMention(text, token!, 'src/components/Button.tsx')
    expect(next.text).toBe('fix @src/components/Button.tsx now')
    expect(next.caret).toBe(next.text.indexOf(' now'))
  })

  it('token 位于末尾时补一个空格，方便继续输入', () => {
    const text = 'see @READ'
    const token = findMentionToken(text, text.length)
    const next = insertMention(text, token!, 'README.md')
    expect(next.text).toBe('see @README.md ')
    expect(next.caret).toBe(next.text.length)
  })
})

describe('filterProjectFiles（@ 补全过滤）', () => {
  it('大小写不敏感，文件名前缀优先于路径包含', () => {
    expect(filterProjectFiles(FILES, 'BUTTON')).toEqual([
      'src/components/button.css',
      'src/components/Button.tsx',
    ])
  })

  it('同名 target：浅层优先，文件名包含排最后', () => {
    expect(filterProjectFiles(FILES, 'target')).toEqual([
      'src/target.ts',
      'deep/dir/target.ts',
      'src/other/target-helper.ts',
    ])
  })

  it('空 query 保留原始顺序并受 limit 限制', () => {
    expect(filterProjectFiles(FILES, '', 2)).toEqual(['README.md', 'src/app.ts'])
    expect(filterProjectFiles(FILES, 'zzz')).toEqual([])
  })
})

describe('parseProjectFiles', () => {
  it('只保留非空字符串路径', () => {
    expect(parseProjectFiles({ files: ['a.ts', 3, '', '  ', 'b/c.ts'] })).toEqual([
      'a.ts',
      'b/c.ts',
    ])
    expect(parseProjectFiles({ files: 'nope' })).toEqual([])
    expect(parseProjectFiles(null)).toEqual([])
  })
})

describe('MentionMenu', () => {
  it('渲染过滤后的路径，并标出当前高亮项', () => {
    const paths = filterProjectFiles(FILES, 'but')
    const html = renderMarkup(
      <MentionMenu items={paths} activeIndex={1} loading={false} onPick={() => undefined} />
    )
    expect(html).toContain('data-testid="mention-menu"')
    expect(html.match(/data-testid="mention-option"/g)).toHaveLength(paths.length)
    expect(html).toContain('src/components/Button.tsx')
    expect(html).toMatch(/aria-selected="true"[^>]*data-testid="mention-option"/)
  })

  it('无匹配时显示空态而不是假装有结果', () => {
    const html = renderMarkup(
      <MentionMenu items={[]} activeIndex={0} loading={false} onPick={() => undefined} />
    )
    expect(html).toContain('data-testid="mention-empty"')
    expect(html).toContain('没有匹配的文件')
    expect(html).not.toContain('data-testid="mention-option"')
  })
})
