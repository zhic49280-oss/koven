/**
 * 双列 Diff 解析测试（P4-08）。
 *
 * 只测「行对齐」这一层：后端 diff 已经过校验，前端不重做算法，
 * 但左右补位/行号必须正确，否则用户会看到错位的变更。
 */

import { describe, expect, it } from 'vitest'
import { countDiff, parseUnifiedDiff, shortSha } from './diff'

const DIFF = [
  'diff --git a/role_skills/backend/tdd.md b/role_skills/backend/tdd.md',
  '--- a/role_skills/backend/tdd.md',
  '+++ b/role_skills/backend/tdd.md',
  '@@ -10,4 +10,5 @@',
  ' ## 提交前检查',
  ' ',
  ' 每张卡交卷前，必须留下可复现的执行证据。',
  '-（旧）提交前请确保测试通过',
  '+修改文件后必须先跑 test 再交卷',
  '+evidence_ids 需绑定本次执行',
  ' - 未跑通命令的证据一律视为无效',
].join('\n')

describe('parseUnifiedDiff', () => {
  it('把删除行放左、新增行放右，并对齐行号', () => {
    const rows = parseUnifiedDiff(DIFF)
    expect(rows[0].kind).toBe('hunk')
    expect(rows[0].hunk).toBe('@@ -10,4 +10,5 @@')

    const context = rows.find((row) => row.left.text === ' ## 提交前检查'.trim())
    expect(context?.left.kind).toBe('ctx')
    expect(context?.right.kind).toBe('ctx')
    expect(context?.left.no).toBe(10)
    expect(context?.right.no).toBe(10)

    const change = rows.find((row) => row.left.kind === 'del')
    expect(change?.left.text).toBe('（旧）提交前请确保测试通过')
    expect(change?.left.no).toBe(13)
    expect(change?.right.kind).toBe('add')
    expect(change?.right.text).toBe('修改文件后必须先跑 test 再交卷')
    expect(change?.right.no).toBe(13)

    // 第二条新增没有对应删除：右侧有内容，左侧补空行，保持同一行高。
    const extra = rows.find((row) => row.right.text === 'evidence_ids 需绑定本次执行')
    expect(extra?.left.kind).toBe('empty')
    expect(extra?.left.no).toBeNull()
    expect(extra?.right.no).toBe(14)
  })

  it('统计新增/删除行数', () => {
    expect(countDiff(parseUnifiedDiff(DIFF))).toEqual({ added: 2, removed: 1 })
  })

  it('空 diff / 无 hunk 返回空数组，不抛异常', () => {
    expect(parseUnifiedDiff('')).toEqual([])
    expect(parseUnifiedDiff('--- a/x\n+++ b/x\n')).toEqual([])
  })

  it('短哈希保留首尾，便于弹窗展示', () => {
    const sha = '9f2c3d4e5f60718293a4b5c6d7e8f901234567890abcdef1234567890abcdefa41'
    expect(shortSha(sha)).toBe(`${sha.slice(0, 6)}…${sha.slice(-5)}`)
    expect(shortSha('abc123')).toBe('abc123')
  })
})
