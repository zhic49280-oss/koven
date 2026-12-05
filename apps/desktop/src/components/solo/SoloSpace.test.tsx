/**
 * SoloSpace (W2): rail, greeting/suggestions, empty states, mainline wiring.
 *
 * Rendering assertions use the real zh-CN values (no duplicated copy) and only
 * observable markup. Store state is injected through `workspaceStore`, which is
 * the same path the app uses, so the component is exercised with real shapes.
 */

import { beforeEach, describe, expect, it } from 'vitest'
import { renderMarkup } from '@/test/render'
import { zhCN } from '@/i18n/locales/zh-CN'
import { workspaceStore } from '@/stores/workspaceStore'
import type { SessionSnapshot } from '@/api/client'
import type { ChatTurn, Project, SwarmSession } from '@/types/swarm'
import SoloSpace from './SoloSpace'
import { SOLO_SUGGESTION_KEYS, todayLabel } from './soloModel'

function project(overrides: Partial<Project> = {}): Project {
  return {
    id: 'p1',
    name: 'koven-agent',
    root_path: 'C:/repo/koven-agent',
    vcs_type: 'git',
    default_base_branch: 'main',
    created_at: 1_700_000_000,
    updated_at: 1_700_000_000,
    ...overrides,
  }
}

function session(overrides: Partial<SwarmSession> = {}): SwarmSession {
  return {
    id: 's1',
    project_id: 'p1',
    title: '会话存储并发写',
    status: 'idle',
    workspace_path: 'C:/repo/koven-agent/workspaces/s1',
    created_at: 1_700_000_000,
    updated_at: 1_700_000_600,
    ...overrides,
  }
}

function turn(overrides: Partial<ChatTurn> = {}): ChatTurn {
  return {
    id: 't1',
    session_id: 's1',
    seq: 1,
    role: 'user',
    content: '先修并发写',
    created_at: 1_700_000_000,
    ...overrides,
  }
}

function snapshot(overrides: Partial<SessionSnapshot> = {}): SessionSnapshot {
  return {
    project: project(),
    session: session(),
    runs: [],
    messages: [],
    board: [],
    since_seq: 0,
    snapshot_seq: 7,
    turns: [],
    anchors: { fresh: 0, stale: 0, missing: 0, unknown: 0, total: 0, items: [] },
    memory: {},
    rejections: [],
    ...overrides,
  }
}

function render(): string {
  return renderMarkup(<SoloSpace reportError={() => undefined} />)
}

beforeEach(() => {
  workspaceStore.reset()
})

describe('SoloSpace · rail', () => {
  it('渲染 64px 左轨的四个入口与底部形象（aria-label 走 i18n）', () => {
    const html = render()
    expect(html).toContain('data-testid="solo-space"')
    for (const key of [
      'solo.rail.new',
      'solo.rail.history',
      'solo.rail.memory',
      'solo.rail.settings',
      'solo.rail.account',
    ] as const) {
      expect(html).toContain(`aria-label="${zhCN[key]}"`)
    }
    expect(html).toContain('data-testid="solo-me"')
    // Portrait 是 SVG 形象，不是真人头像图片。
    expect(html).toContain('kv-pt')
    expect(html).not.toContain('<img')
  })
})

describe('SoloSpace · hero', () => {
  it('日期行 + 问候标题 + 说明 + 三个建议 chips（chips 只带预填文案）', () => {
    const html = render()
    expect(html).toContain(todayLabel('zh-CN'))
    expect(html).toContain(zhCN['solo.hero.title'])
    expect(html).toContain(zhCN['solo.hero.lede'])
    expect(html).toContain(zhCN['solo.suggest.hint'])
    const prompts = html.match(/data-prompt="[^"]*"/g) ?? []
    expect(prompts).toHaveLength(3)
    for (const key of SOLO_SUGGESTION_KEYS) {
      expect(html).toContain(`data-prompt="${zhCN[key]}"`)
    }
  })
})

describe('SoloSpace · empty states', () => {
  it('没有项目：给「添加文件夹 / 打开设置」两个真实下一步，侧卡不编路径', () => {
    const html = render()
    expect(html).toContain(zhCN['solo.empty.noProject'])
    expect(html).toContain(zhCN['solo.empty.noProjectHint'])
    expect(html).toContain('data-testid="solo-add-project"')
    expect(html).toContain('data-testid="solo-open-settings"')
    expect(html).toContain(zhCN['solo.side.noWorkspace'])
    expect(html).toContain('data-testid="solo-side"')
  })

  it('有项目没会话：给新建对话入口，不渲染假的主线', () => {
    workspaceStore.setProjects([project()])
    const html = render()
    expect(html).toContain(zhCN['solo.empty.noSession'])
    expect(html).toContain('data-testid="solo-empty-new"')
    expect(html).not.toContain('data-testid="transcript-feed"')
    expect(html).not.toContain('data-testid="solo-summary"')
  })

  it('有会话没有消息：只给一句真实的开头提示', () => {
    workspaceStore.hydrateSnapshot(snapshot())
    const html = render()
    expect(html).toContain('data-testid="solo-first-run"')
    expect(html).toContain(zhCN['solo.firstRun'])
    expect(html).not.toContain('data-testid="solo-empty"')
  })
})

describe('SoloSpace · mainline', () => {
  it('有消息时渲染 Mainline 工作日志，并把工作区路径交给侧卡', () => {
    workspaceStore.hydrateSnapshot(
      snapshot({
        messages: [turn(), turn({ id: 't2', seq: 2, role: 'architect', content: '范围收窄到 3 个文件。' })],
      })
    )
    const html = render()
    expect(html).toContain('data-testid="transcript-feed"')
    expect(html).toContain('data-mode="solo"')
    expect(html).toContain('先修并发写')
    expect(html).toContain('范围收窄到 3 个文件。')
    expect(html).not.toContain('data-testid="solo-first-run"')
    expect(html).toContain('C:/repo/koven-agent/workspaces/s1')
  })
})
