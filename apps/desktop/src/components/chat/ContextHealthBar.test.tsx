/**
 * P4-04 上下文健康条：三态派生、顶栏瘦身后的详情层，以及 Esc 关闭。
 *
 * 顶栏只渲染标题 + 详情按钮，五个操作都在 `ContextHealthDetails` 里；
 * 单测直接渲染详情层验证测试钩子，并用假 target 验证 Esc 订阅逻辑。
 */

import { describe, expect, it, vi } from 'vitest'
import { renderMarkup } from '@/test/render'
import type { SnapshotAnchorOverview } from '@/api/client'
import type { SwarmSession } from '@/types/swarm'
import ContextHealthBar, {
  bindEscapeToClose,
  ContextHealthDetails,
  type KeydownTarget,
} from './ContextHealthBar'
import { deriveContextHealth } from './contextHealth'

const SESSION: SwarmSession = {
  id: 's1',
  project_id: 'p1',
  title: '修复登录',
  workspace_mode: 'isolated_worktree',
  session_branch: 'swarm/s1',
  head_commit_sha: '8f3a1c2d4e5f6a7b',
  created_at: 1,
  updated_at: 1,
}

const noop = (): void => undefined

function anchors(patch: Partial<SnapshotAnchorOverview>): SnapshotAnchorOverview {
  return { fresh: 0, stale: 0, missing: 0, unknown: 0, total: 0, items: [], ...patch }
}

function renderBar(session: SwarmSession | null, health: SnapshotAnchorOverview | null): string {
  return renderMarkup(
    <ContextHealthBar
      session={session}
      health={deriveContextHealth(health)}
      messageCount={4}
      syncing={false}
      regrounding={false}
      onOpenMemory={noop}
      onReground={noop}
      onFork={noop}
    />
  )
}

function renderDetails(session: SwarmSession | null, health: SnapshotAnchorOverview | null): string {
  return renderMarkup(
    <ContextHealthDetails
      session={session}
      health={deriveContextHealth(health)}
      messageCount={4}
      syncing={false}
      regrounding={false}
      onOpenMemory={noop}
      onReground={noop}
      onFork={noop}
    />
  )
}

/** 假 keydown 订阅目标：Node 环境没有 document，只验证绑定与触发。 */
function fakeKeydownTarget(): {
  target: KeydownTarget
  isBound: () => boolean
  press: (key: string) => void
} {
  let handler: ((event: KeyboardEvent) => void) | null = null
  const target: KeydownTarget = {
    addEventListener: (_type, next) => {
      handler = next
    },
    removeEventListener: (_type, removed) => {
      if (handler === removed) {
        handler = null
      }
    },
  }
  return {
    target,
    isBound: () => handler !== null,
    press: (key) => {
      handler?.({ key } as KeyboardEvent)
    },
  }
}

describe('deriveContextHealth', () => {
  it('无锚点 → missing', () => {
    expect(deriveContextHealth(null)).toEqual({
      state: 'missing',
      fresh: 0,
      stale: 0,
      missing: 0,
      total: 0,
      percent: 0,
    })
  })

  it('全部新鲜 → fresh 100%', () => {
    const health = deriveContextHealth(anchors({ fresh: 5, total: 5 }))
    expect(health.state).toBe('fresh')
    expect(health.percent).toBe(100)
  })

  it('有 stale → stale，缺失只算 missing', () => {
    expect(deriveContextHealth(anchors({ fresh: 6, stale: 2, total: 8 })).state).toBe('stale')
    const missing = deriveContextHealth(anchors({ fresh: 6, missing: 2, total: 8 }))
    expect(missing.state).toBe('missing')
    expect(missing.percent).toBe(75)
  })
})

describe('ContextHealthBar', () => {
  it('工具条只渲染会话标题与一个上下文健康点，五个控件默认收起', () => {
    const html = renderBar(SESSION, anchors({ fresh: 6, stale: 2, total: 8 }))
    expect(html).toContain('data-testid="context-health-bar"')
    expect(html).toContain('修复登录')
    expect(html).toContain('data-testid="context-details-toggle"')
    expect(html).toContain('ds-health-dot')
    expect(html).toContain('is-stale')
    expect(html).toContain('aria-expanded="false"')
    expect(html).toContain('aria-haspopup="dialog"')
    // 详情按钮的可见文字已移除，只剩一个点。
    expect(html).not.toContain('>详情<')

    expect(html).not.toContain('data-testid="context-health-popover"')
    expect(html).not.toContain('data-testid="health-pill"')
    expect(html).not.toContain('data-testid="reground"')
    expect(html).not.toContain('data-testid="fork-session-head"')
    expect(html).not.toContain('分支 · swarm/s1')
    expect(html).not.toContain('版本')
    expect(html).not.toContain('最近读取文件')
    expect(html).not.toContain('重新读取')
    expect(html).not.toContain('从这里新建对话')
    expect(html).not.toContain('条消息')
  })

  it('标题为空白时回落到现有的新对话文案', () => {
    const html = renderBar({ ...SESSION, title: '   ' }, anchors({ fresh: 1, total: 1 }))
    expect(html).toContain('新对话')
    expect(html).not.toContain('修复登录')
  })
})

describe('ContextHealthDetails', () => {
  it('详情层收齐版本、最近读取文件、重读、Fork 与消息数', () => {
    const html = renderDetails(SESSION, anchors({ fresh: 6, stale: 2, total: 8 }))
    expect(html).toContain('data-testid="context-health-details"')
    expect(html).toContain('2 个文件有改动，需要重读')
    expect(html).toContain('分支 · swarm/s1')
    expect(html).toContain('版本 8f3a1c2d')
    expect(html).toContain('data-testid="version-chip"')
    expect(html).toContain('最近读取文件')
    expect(html).toContain('data-testid="health-pill"')
    expect(html).toContain('is-stale')
    expect(html).toContain('data-testid="reground"')
    expect(html).toContain('重新读取')
    expect(html).toContain('data-testid="fork-session-head"')
    expect(html).toContain('从这里新建对话')
    expect(html).toContain('data-testid="message-count"')
    expect(html).toContain('4 条消息')
  })

  it('锚点缺失时显示无锚点并标记 is-missing', () => {
    const html = renderDetails(SESSION, null)
    expect(html).toContain('还没读过文件')
    expect(html).toContain('is-missing')
  })
})

describe('bindEscapeToClose', () => {
  it('只响应 Esc；解绑后不再触发关闭', () => {
    const onClose = vi.fn()
    const fake = fakeKeydownTarget()
    const unbind = bindEscapeToClose(fake.target, onClose)

    expect(fake.isBound()).toBe(true)
    fake.press('Enter')
    expect(onClose).not.toHaveBeenCalled()

    fake.press('Escape')
    expect(onClose).toHaveBeenCalledTimes(1)

    unbind()
    expect(fake.isBound()).toBe(false)
    fake.press('Escape')
    expect(onClose).toHaveBeenCalledTimes(1)
  })
})
