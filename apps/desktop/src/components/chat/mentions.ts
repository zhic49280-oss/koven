/**
 * `@file` 提及（B-A6）：输入框里的 @ token 解析、文件过滤与替换。
 *
 * 纯函数集中在这里，Composer 只负责状态与键盘；过滤不区分大小写，
 * 排序优先「文件名前缀」，避免 `src/` 里的深层文件把最相关的顶下去。
 */

export interface MentionToken {
  /** `@` 在文本中的下标（含）。 */
  start: number
  /** `@` 与光标之间的查询串（可为空：刚敲下 @ 时列前 N 个文件）。 */
  query: string
}

/**
 * 从光标往回找 `@query`；只要 `@` 位于开头或空白之后。
 * `email@example.com` 这类中间 @ 不触发；跨行/空格即结束。
 */
export function findMentionToken(text: string, caret: number): MentionToken | null {
  if (caret < 0 || caret > text.length) {
    return null
  }
  const before = text.slice(0, caret)
  const match = /(?:^|[\s(])@([^\s@]*)$/.exec(before)
  if (match === null) {
    return null
  }
  const query = match[1] ?? ''
  return { start: caret - query.length - 1, query }
}

export interface MentionInsertion {
  text: string
  /** 替换后应放回输入框的光标位置（`@path ` 之后）。 */
  caret: number
}

/** 用选中路径替换 token；保留 token 之后的原文，避免重复空格。 */
export function insertMention(text: string, token: MentionToken, path: string): MentionInsertion {
  const before = text.slice(0, token.start)
  const after = text.slice(token.start + token.query.length + 1)
  const trailing = /^\s/.test(after) ? '' : ' '
  const inserted = `@${path}${trailing}`
  return { text: `${before}${inserted}${after}`, caret: before.length + inserted.length }
}

/**
 * 过滤后端返回的相对路径：空查询保留原始顺序；否则按
 * 文件名前缀 → 文件名包含 → 路径包含 分档，再按层级/长度稳定排序。
 */
export function filterProjectFiles(
  paths: readonly string[],
  query: string,
  limit = 8
): string[] {
  const needle = query.trim().toLowerCase()
  const max = Math.max(0, limit)
  if (needle.length === 0) {
    return paths.slice(0, max)
  }
  const ranked: Array<{ path: string; bucket: number; depth: number; length: number }> = []
  for (const path of paths) {
    const lowered = path.toLowerCase()
    const base = lowered.includes('/') ? lowered.slice(lowered.lastIndexOf('/') + 1) : lowered
    let bucket: number
    if (base.startsWith(needle)) {
      bucket = 0
    } else if (base.includes(needle)) {
      bucket = 1
    } else if (lowered.includes(needle)) {
      bucket = 2
    } else {
      continue
    }
    ranked.push({
      path,
      bucket,
      depth: lowered.split('/').length,
      length: lowered.length,
    })
  }
  ranked.sort(
    (a, b) =>
      a.bucket - b.bucket ||
      a.depth - b.depth ||
      a.length - b.length ||
      a.path.localeCompare(b.path)
  )
  return ranked.slice(0, max).map((item) => item.path)
}
