/**
 * P4-04 会话写操作契约测试：断言「点下去到底发了什么请求」。
 * 用注入的 post 记录器，不联网、不 mock 模块。
 */

import { describe, expect, it } from 'vitest'
import type { SwarmSession } from '@/types/swarm'
import { WorkspaceStore } from '@/stores/workspaceStore'
import {
  addProject,
  buildCreateSessionBody,
  buildForkBody,
  buildQuickSessionInput,
  createSwarmSession,
  forkSwarmSession,
  initProjectGit,
  listSessions,
} from '@/api/sidebar'
import type { InitGitResult } from '@/api/sidebar'
import type { Project } from '@/types/swarm'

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
      base_branch: '',
    })
  })

  it('不再下发 workspace_mode：会话级只读/隔离已移除，交给后端默认 chat', () => {
    expect(
      buildCreateSessionBody({ title: '审计', workspaceMode: 'readonly_head', baseBranch: 'main' })
    ).toEqual({ title: '审计', base_branch: 'main' })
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

const GIT_PROJECT: Project = {
  id: 'p1',
  name: 'demo',
  root_path: 'E:/demo',
  vcs_type: 'git',
  default_base_branch: 'main',
  created_at: 1,
  updated_at: 1,
}

describe('buildQuickSessionInput', () => {
  it('「点一下即建」只给标题，运行模式交给后端默认（chat）', () => {
    expect(buildQuickSessionInput(GIT_PROJECT, '新对话')).toEqual({ title: '新对话' })
  })

  it('plain 项目同样只给标题，不再降级成只读会话', () => {
    expect(
      buildQuickSessionInput({ ...GIT_PROJECT, vcs_type: 'plain' }, '  新对话  ')
    ).toEqual({ title: '新对话' })
  })

  it('点一下即建的请求体不含 workspace_mode', async () => {
    const calls: Array<{ path: string; body: unknown }> = []
    const post = <T,>(path: string, body: unknown): Promise<T> => {
      calls.push({ path, body })
      return Promise.resolve(SESSION as T)
    }

    await createSwarmSession(GIT_PROJECT.id, buildQuickSessionInput(GIT_PROJECT, '新对话'), post)

    expect(calls).toEqual([
      {
        path: '/projects/p1/sessions',
        body: { title: '新对话', base_branch: '' },
      },
    ])
  })
})

describe('initProjectGit', () => {
  it('POST /projects/{id}/init-git，返回真实 branch/commit', async () => {
    const result: InitGitResult = {
      ok: true,
      project_id: 'p2',
      root_path: 'E:/notes',
      branch: 'master',
      commit: 'b'.repeat(40),
    }
    const calls: Array<{ path: string; body: unknown }> = []
    const post = <T,>(path: string, body: unknown): Promise<T> => {
      calls.push({ path, body })
      return Promise.resolve(result as T)
    }

    const created = await initProjectGit('p2', post)

    expect(created.commit).toBe('b'.repeat(40))
    expect(calls).toEqual([{ path: '/projects/p2/init-git', body: {} }])
  })
})

describe('工作模式的 agent_mode 下发', () => {
  it('普通模式显式下发 chat，开发模式显式下发 collab', () => {
    expect(buildCreateSessionBody({ title: ' 新对话 ', agentMode: 'chat' })).toEqual({
      title: '新对话',
      base_branch: '',
      agent_mode: 'chat',
    })
    expect(buildCreateSessionBody({ title: '协作', agentMode: 'collab' })).toEqual({
      title: '协作',
      base_branch: '',
      agent_mode: 'collab',
    })
  })

  it('不传 agentMode 时保持旧契约（不伪造字段）', () => {
    expect(buildCreateSessionBody({ title: '审计' })).toEqual({ title: '审计', base_branch: '' })
    expect(buildQuickSessionInput({ id: 'p1' } as Project, ' 新建 ')).toEqual({ title: '新建' })
  })

  it('点一下即建带上模式；POST 请求体同时带上 agent_mode', async () => {
    const input = buildQuickSessionInput({ id: 'p1' } as Project, '新对话', 'collab')
    expect(input).toEqual({ title: '新对话', agentMode: 'collab' })

    const calls: Array<{ path: string; body: unknown }> = []
    const post = <T,>(path: string, body: unknown): Promise<T> => {
      calls.push({ path, body })
      return Promise.resolve(SESSION as T)
    }
    await createSwarmSession('p1', input, post)
    expect(calls[0].body).toEqual({ title: '新对话', base_branch: '', agent_mode: 'collab' })
  })
})

describe('listSessions（P3：会话按项目取数）', () => {
  it('走项目级端点，include_archived 显式下发', async () => {
    const calls: Array<{ path: string; signal?: AbortSignal }> = []
    const get = <T,>(path: string, signal?: AbortSignal): Promise<T> => {
      calls.push({ path, signal })
      return Promise.resolve([SESSION] as T)
    }

    const rows = await listSessions('p1', { includeArchived: true }, get)

    expect(rows).toEqual([SESSION])
    expect(calls).toEqual([{ path: '/projects/p1/sessions?include_archived=true', signal: undefined }])
  })

  it('项目 id 做 URL 编码，limit 透传', async () => {
    const calls: string[] = []
    const get = <T,>(path: string): Promise<T> => {
      calls.push(path)
      return Promise.resolve([] as T)
    }
    await listSessions('a/b', { includeArchived: false, limit: 20 }, get)
    expect(calls).toEqual(['/projects/a%2Fb/sessions?include_archived=false&limit=20'])
  })

  it('两个项目各 1 个会话：切项目后列表只剩当前项目的 1 条', async () => {
    const byProject: Record<string, SwarmSession[]> = {
      p1: [{ ...SESSION, id: 'sess-a', project_id: 'p1' }],
      p2: [{ ...SESSION, id: 'sess-b', project_id: 'p2' }],
    }
    const get = <T,>(path: string): Promise<T> => {
      const projectId = decodeURIComponent(/\/projects\/([^/]+)\/sessions/.exec(path)?.[1] ?? '')
      return Promise.resolve((byProject[projectId] ?? []) as T)
    }
    const store = new WorkspaceStore()
    store.setProjects([
      { ...GIT_PROJECT, id: 'p1' },
      { ...GIT_PROJECT, id: 'p2', name: 'other' },
    ])

    const open = async (projectId: string): Promise<void> => {
      store.setActiveProject(projectId)
      store.setSessions(await listSessions(projectId, { includeArchived: true }, get))
    }

    await open('p1')
    expect(store.getState().sessions.map((item) => item.id)).toEqual(['sess-a'])
    await open('p2')
    expect(store.getState().sessions.map((item) => item.id)).toEqual(['sess-b'])
    await open('p1')
    expect(store.getState().sessions.map((item) => item.id)).toEqual(['sess-a'])
  })
})
