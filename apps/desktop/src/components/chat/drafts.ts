/**
 * 输入框草稿按会话隔离（P4）。
 *
 * 之前输入框正文是 Composer 内部的一个 state，所有会话共用一个值：在 A 打了半句，
 * 切到 B 还能看到。这里把「会话 → 草稿」的读写抽成纯函数，App 用它们维护
 * `Record<sessionId | '__new__', string>`，Composer 只做受控输入。
 *
 * 不落盘：重启后草稿允许丢失（计划 §7）。
 */

/** 没有选中会话（还没建/正在建）时草稿挂在固定键上。 */
export const NEW_SESSION_KEY = '__new__'

export type DraftMap = Record<string, string>

/** 会话 id → 草稿键；`null` 落到新会话键。 */
export function draftKey(sessionId: string | null): string {
  return sessionId ?? NEW_SESSION_KEY
}

/** 读某个会话的草稿；没有就是空串（不返回 undefined，受控输入框好接）。 */
export function draftOf(drafts: DraftMap, sessionId: string | null): string {
  return drafts[draftKey(sessionId)] ?? ''
}

/**
 * 写某个会话的草稿。写空串等于删除该键（避免「空草稿」占位把别的会话判成有内容）。
 * 值没变时返回原对象，减少无谓重渲染。
 */
export function setDraft(drafts: DraftMap, sessionId: string | null, text: string): DraftMap {
  const key = draftKey(sessionId)
  if ((drafts[key] ?? '') === text) {
    return drafts
  }
  if (text.length === 0) {
    if (!(key in drafts)) {
      return drafts
    }
    const next = { ...drafts }
    delete next[key]
    return next
  }
  return { ...drafts, [key]: text }
}
