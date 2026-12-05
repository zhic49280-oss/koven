/**
 * `pickAndAddProject` contract (kept from the retired onboarding empty-state test).
 *
 * The native directory picker is injected, so the only thing under test is what
 * the helper does with the user's choice: a real path → POST, a cancel → nothing.
 */

import { describe, expect, it, vi } from 'vitest'
import type { Project } from '@/types/swarm'
import { pickAndAddProject } from './sidebarApi'

const PROJECT: Project = {
  id: 'p1',
  name: 'demo',
  root_path: 'E:/demo',
  vcs_type: 'git',
  default_base_branch: 'main',
  created_at: 1,
  updated_at: 1,
}

describe('pickAndAddProject', () => {
  it('选择目录后调用 addProject，并返回真实项目', async () => {
    const pickDirectory = vi.fn().mockResolvedValue('E:/demo')
    const addProject = vi.fn().mockResolvedValue(PROJECT)
    const project = await pickAndAddProject({ pickDirectory, addProject })
    expect(pickDirectory).toHaveBeenCalledTimes(1)
    expect(addProject).toHaveBeenCalledWith('E:/demo')
    expect(project).toEqual(PROJECT)
  })

  it('用户取消目录选择时不发 POST', async () => {
    const pickDirectory = vi.fn().mockResolvedValue(null)
    const addProject = vi.fn()
    const project = await pickAndAddProject({ pickDirectory, addProject })
    expect(project).toBeNull()
    expect(addProject).not.toHaveBeenCalled()
  })
})
