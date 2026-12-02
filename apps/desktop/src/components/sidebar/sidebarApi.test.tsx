/**
 * P4-04 会话写操作契约测试：断言「点下去到底发了什么请求」。
 * 用注入的 post 记录器，不联网、不 mock 模块。
 */

import { describe, expect, it } from 'vitest'
import type { SwarmSession } from '@/types/swarm'
import {
  addProject,
  buildCreateSessionBody,
  buildForkBody,
  createSwarmSession,
  forkSwarmSession,
} from './sidebarApi'

const SESSION: SwarmSession = {
  id: 'sess-1',
  project_id: 'p1',
  title: '修复登录态',
  status: 'active',
  workspace_mode: 'isolated_worktree',
  session_branch: 'swarm/sess-1',
  created_at: 1,
  updated_at: 2,
}

describe('createSwarmSession', () => {
  it('POST /projects/{id}/sessions 携带标题与 worktree 隔离策略', async () => {
    const calls: Array<{ path: string; body: unknown }> = []
    const post = <T,>(path: string, body: unknown): Promise<T> => {
      calls.push({ path, body })
      return Promise.resolve(SESSION as T)
    }

    const created = await createSwarmSession(
      'p1',
      { title: '  修复登录态  ', workspaceMode: 'isolated_worktree' },
      post
    )

    expect(created.id).toBe('sess-1')
    expect(calls).toHaveLength(1)
    expect(calls[0].path).toBe('/projects/p1/sessions')
    expect(calls[0].body).toEqual({
      title: '修复登录态',
      workspace_mode: 'isolated_worktree',
      base_branch: '',
    })
  })

  it('只读会话发送 readonly_head', () => {
    expect(
      buildCreateSessionBody({ title: '审计', workspaceMode: 'readonly_head', baseBranch: 'main' })
    ).toEqual({ title: '审计', workspace_mode: 'readonly_head', base_branch: 'main' })
  })
})

describe('forkSwarmSession', () => {
  it('Fork 只带 from_turn_id，不伪造 wave', async () => {
    const calls: Array<{ path: string; body: unknown }> = []
    const post = <T,>(path: string, body: unknown): Promise<T> => {
      calls.push({ path, body })
      return Promise.resolve(SESSION as T)
    }
    await forkSwarmSession('sess-1', { fromTurnId: 'turn-9', title: '从检查点继续' }, post)
    expect(calls[0].path).toBe('/sessions/sess-1/fork')
    expect(calls[0].body).toEqual({
      inherit_memory: true,
      from_turn_id: 'turn-9',
      title: '从检查点继续',
    })
    expect(buildForkBody({ fromWave: 3 })).toEqual({ inherit_memory: true, from_wave: 3 })
  })
})

describe('addProject', () => {
  it('POST /projects 只提交 root_path', async () => {
    const calls: Array<{ path: string; body: unknown }> = []
    const post = <T,>(path: string, body: unknown): Promise<T> => {
      calls.push({ path, body })
      return Promise.resolve({ id: 'p1' } as T)
    }
    await addProject('E:/demo', post)
    expect(calls).toEqual([{ path: '/projects', body: { root_path: 'E:/demo' } }])
  })
})
