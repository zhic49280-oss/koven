/**
 * Unified Diff → 双列展示模型（P4-08）。
 *
 * 后端（`dev_swarm.evolution.diffs`）只产出**单文件、多 hunk** 的 unified diff：
 * `@@ -10,4 +10,4 @@` + ` ` / `-` / `+` 行。前端不重新做 diff 算法，只把同一份行做
 * **左右对齐**：
 * - 删除行落在左列（当前文件，红）；
 * - 新增行落在右列（提案后，绿）；
 * - 上下文行两侧同号（灰）；
 * - 连续变更块里第 i 条删除对第 i 条新增，多出的一侧补空行，保证行高一致。
 *
 * 解析失败不抛异常：返回 `[]`，由弹窗显示「Diff 不可读」，绝不猜内容。
 */

export type DiffSideKind = 'ctx' | 'add' | 'del' | 'empty'

export interface DiffCell {
  /** 源文件行号（右侧为提案后行号）；空行补位为 null。 */
  no: number | null
  text: string
  kind: DiffSideKind
}

export type DiffRowKind = 'hunk' | 'line'

export interface DiffRow {
  key: string
  kind: DiffRowKind
  /** hunk 头（`@@ ... @@`）或右侧附注；仅 `kind === 'hunk'` 时展示。 */
  hunk: string | null
  left: DiffCell
  right: DiffCell
}

const HUNK_RE = /^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@/

const EMPTY_CELL: DiffCell = { kind: 'empty', no: null, text: '' }

function stripPrefix(line: string): string {
  return line.length > 0 ? line.slice(1) : ''
}

/**
 * 解析 unified diff。头部（`--- a/x` / `+++ b/x` / `diff --git`）跳过，
 * 只保留 hunk 及其行。空 diff / 解析不出 hunk → `[]`。
 */
export function parseUnifiedDiff(diff: string): DiffRow[] {
  const text = String(diff ?? '')
  if (text.trim().length === 0) {
    return []
  }
  const lines = text.split('\n')
  const rows: DiffRow[] = []
  let inHunk = false
  let oldNo = 0
  let newNo = 0
  let buffer: Array<{ tag: '-' | '+'; text: string; oldNo: number; newNo: number }> = []

  const flush = (): void => {
    if (buffer.length === 0) {
      return
    }
    const dels = buffer.filter((item) => item.tag === '-')
    const adds = buffer.filter((item) => item.tag === '+')
    const count = Math.max(dels.length, adds.length)
    for (let index = 0; index < count; index += 1) {
      const del = dels[index]
      const add = adds[index]
      rows.push({
        key: `chg-${rows.length}`,
        kind: 'line',
        hunk: null,
        left: del
          ? { kind: 'del', no: del.oldNo, text: del.text }
          : EMPTY_CELL,
        right: add
          ? { kind: 'add', no: add.newNo, text: add.text }
          : EMPTY_CELL,
      })
    }
    buffer = []
  }

  for (const raw of lines) {
    const line = raw.endsWith('\r') ? raw.slice(0, -1) : raw
    if (line.startsWith('\\ No newline at end of file')) {
      continue
    }
    if (line.startsWith('@@')) {
      flush()
      const match = HUNK_RE.exec(line)
      if (match === null) {
        inHunk = false
        continue
      }
      oldNo = Number.parseInt(match[1], 10)
      newNo = Number.parseInt(match[3], 10)
      inHunk = true
      rows.push({
        key: `hunk-${rows.length}`,
        kind: 'hunk',
        hunk: line,
        left: EMPTY_CELL,
        right: EMPTY_CELL,
      })
      continue
    }
    if (!inHunk) {
      continue // 文件头 / git 头：没有行号语义，不展示。
    }
    if (line.length === 0) {
      // 没有前导空格的空上下文行：容忍生成器的轻微不规范。
      flush()
      rows.push({
        key: `ctx-${rows.length}`,
        kind: 'line',
        hunk: null,
        left: { kind: 'ctx', no: oldNo, text: '' },
        right: { kind: 'ctx', no: newNo, text: '' },
      })
      oldNo += 1
      newNo += 1
      continue
    }
    const tag = line[0]
    if (tag === ' ') {
      flush()
      rows.push({
        key: `ctx-${rows.length}`,
        kind: 'line',
        hunk: null,
        left: { kind: 'ctx', no: oldNo, text: stripPrefix(line) },
        right: { kind: 'ctx', no: newNo, text: stripPrefix(line) },
      })
      oldNo += 1
      newNo += 1
    } else if (tag === '-') {
      buffer.push({ tag: '-', text: stripPrefix(line), oldNo, newNo: newNo })
      oldNo += 1
    } else if (tag === '+') {
      buffer.push({ tag: '+', text: stripPrefix(line), oldNo, newNo })
      newNo += 1
    } else {
      // 未知行（例如二进制提示）：结束当前变更块，忽略该行。
      flush()
    }
  }
  flush()
  return rows
}

/** Diff 统计：用于工具栏「+n −m」。 */
export function countDiff(rows: DiffRow[]): { added: number; removed: number } {
  let added = 0
  let removed = 0
  for (const row of rows) {
    if (row.kind !== 'line') {
      continue
    }
    if (row.right.kind === 'add') {
      added += 1
    }
    if (row.left.kind === 'del') {
      removed += 1
    }
  }
  return { added, removed }
}

/** 只展示短哈希，避免标题栏/弹窗被 64 位撑开。 */
export function shortSha(sha: string): string {
  const clean = String(sha ?? '').trim()
  if (clean.length <= 12) {
    return clean
  }
  return `${clean.slice(0, 6)}…${clean.slice(-5)}`
}
