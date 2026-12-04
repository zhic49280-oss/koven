/**
 * 普通 / 开发工作模式的纯函数契约。
 *
 * UI 是 SSR 渲染（点不了按钮），所以「模式 → 项目 / agent_mode」的判断全部在
 * 这里做真实断言：默认值、localStorage 容错、默认项目缺失不偷选、会话 chip 往返。
 */

import { describe, expect, it } from 'vitest'
import type { Project } from '@/types/swarm'
import {
  DEFAULT_PROJECT_ID,
  DEFAULT_WORK_MODE,
  WORK_MODE_STORAGE_KEY,
  agentModeForWorkMode,
  defaultProjectOf,
  nextSessionAgentMode,
  parseWorkMode,
  projectIdForMode,
  readWorkMode,
  workModeForAgentMode,
  workModeForSession,
  writeWorkMode,
} from './workMode'
import type { WorkModeStorage } from './workMode'

function project(id: string, name = id): Project {
  return {
    id,
    name,
    root_path: `E:/${id}`,
    vcs_type: 'plain',
    created_at: 1,
    updated_at: 1,
  }
}

function memoryStorage(initial: Record<string, string> = {}): WorkModeStorage & {
  readonly data: Record<string, string>
} {
  const data: Record<string, string> = { ...initial }
  return {
    data,
    getItem: (key: string) => (key in data ? data[key] : null),
    setItem: (key: string, value: string) => {
      data[key] = value
    },
  }
}

describe('模式解析与持久化', () => {
  it('默认普通模式，只有显式 dev 才算开发', () => {
    expect(DEFAULT_WORK_MODE).toBe('normal')
    expect(parseWorkMode(null)).toBe('normal')
    expect(parseWorkMode('')).toBe('normal')
    expect(parseWorkMode('normal')).toBe('normal')
    expect(parseWorkMode('dev')).toBe('dev')
    // 未知值不擅自升级成团队模式。
    expect(parseWorkMode('collab')).toBe('normal')
  })

  it('localStorage 读到 dev 就恢复 dev，读不到/读失败回普通', () => {
    const stored = memoryStorage({ [WORK_MODE_STORAGE_KEY]: 'dev' })
    expect(readWorkMode(stored)).toBe('dev')
    expect(readWorkMode(memoryStorage())).toBe('normal')

    const broken: WorkModeStorage = {
      getItem: () => {
        throw new Error('storage disabled')
      },
      setItem: () => undefined,
    }
    expect(readWorkMode(broken)).toBe('normal')
    // SSR / 隐私模式没有 storage：不允许抛错。
    expect(readWorkMode(null)).toBe('normal')
  })

  it('写入用固定 key，写入失败不抛错', () => {
    const storage = memoryStorage()
    writeWorkMode('dev', storage)
    expect(storage.data[WORK_MODE_STORAGE_KEY]).toBe('dev')

    const broken: WorkModeStorage = {
      getItem: () => null,
      setItem: () => {
        throw new Error('quota exceeded')
      },
    }
    expect(() => {
      writeWorkMode('normal', broken)
    }).not.toThrow()
  })
})

describe('模式与 agent_mode 映射', () => {
  it('普通 → chat，开发 → collab', () => {
    expect(agentModeForWorkMode('normal')).toBe('chat')
    expect(agentModeForWorkMode('dev')).toBe('collab')
  })

  it('会话 agent_mode 缺字段按 chat（普通），collab 才算开发', () => {
    expect(workModeForAgentMode('chat')).toBe('normal')
    expect(workModeForAgentMode('collab')).toBe('dev')
    expect(workModeForAgentMode(undefined)).toBe('normal')
    expect(workModeForAgentMode(null)).toBe('normal')
    expect(workModeForSession(null)).toBeNull()
    expect(workModeForSession({})).toBe('normal')
    expect(workModeForSession({ agent_mode: 'collab' })).toBe('dev')
  })

  it('点 chip 在 chat ⇄ collab 之间往返；缺字段第一次点一定是 collab', () => {
    expect(nextSessionAgentMode({ agent_mode: 'chat' })).toBe('collab')
    expect(nextSessionAgentMode({ agent_mode: 'collab' })).toBe('chat')
    expect(nextSessionAgentMode({})).toBe('collab')
    expect(nextSessionAgentMode(null)).toBe('collab')
  })
})

describe('模式 → 项目选择', () => {
  const DEFAULT_PROJECT = project(DEFAULT_PROJECT_ID, '默认工作区')
  const OTHER = project('proj-2', 'my-app')

  it('普通模式选 default，即使它不是列表第一个', () => {
    const projects = [OTHER, DEFAULT_PROJECT]
    expect(defaultProjectOf(projects)).toEqual(DEFAULT_PROJECT)
    expect(projectIdForMode(projects, 'normal', 'proj-2')).toBe(DEFAULT_PROJECT_ID)
  })

  it('普通模式缺 default 时返回 null，不偷选第一个项目', () => {
    expect(projectIdForMode([OTHER], 'normal', 'proj-2')).toBeNull()
    expect(projectIdForMode([], 'normal', null)).toBeNull()
  })

  it('开发模式不改当前选择', () => {
    expect(projectIdForMode([OTHER, DEFAULT_PROJECT], 'dev', 'proj-2')).toBe('proj-2')
    expect(projectIdForMode([OTHER, DEFAULT_PROJECT], 'dev', DEFAULT_PROJECT_ID)).toBe(
      DEFAULT_PROJECT_ID
    )
    expect(projectIdForMode([OTHER], 'dev', null)).toBeNull()
  })
})
