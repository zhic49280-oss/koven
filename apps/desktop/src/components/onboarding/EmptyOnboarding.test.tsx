/**
 * P4-04 空态引导真实行为测试：
 * - 0 项目 / 0 Provider 时完整渲染 OD-06 两步引导；
 * - 步骤 2 在无项目时明确锁定；
 * - 「选择文件夹」按钮调原生 pickDirectory 并把路径交给 POST /projects。
 */

import { describe, expect, it, vi } from 'vitest'
import { renderMarkup } from '@/test/render'
import type { Project } from '@/types/swarm'
import EmptyOnboarding from './EmptyOnboarding'
import { pickAndAddProject } from '@/components/sidebar/sidebarApi'

const PROJECT: Project = {
  id: 'p1',
  name: 'demo',
  root_path: 'E:/demo',
  vcs_type: 'git',
  default_base_branch: 'main',
  created_at: 1,
  updated_at: 1,
}

function render(projectCount: number, providerCount: number): string {
  return renderMarkup(
    <EmptyOnboarding
      projectCount={projectCount}
      providerCount={providerCount}
      addingProject={false}
      onAddProject={() => undefined}
      onOpenSettings={() => undefined}
    />
  )
}

describe('EmptyOnboarding', () => {
  it('冷启动 0 项目 0 Provider 渲染完整 2 步引导与真实按钮', () => {
    const html = render(0, 0)
    expect(html).toContain('添加你正在写的代码文件夹')
    expect(html).toContain('连接一个模型服务')
    expect(html).toContain('添加文件夹')
    expect(html).toContain('连接模型')
    expect(html).toContain('先添加文件夹')
    expect(html).toContain('data-testid="onboarding-add-project"')
  })

  it('已有项目但 0 Provider 时步骤 2 可点且显示下一步', () => {
    const html = render(1, 0)
    expect(html).toContain('已添加 1 个')
    expect(html).toContain('下一步')
    expect(html).not.toContain('先添加文件夹')
    expect(html).toContain('aria-disabled="false"')
  })

  it('已配置 Provider 时步骤 2 显示已配置数量', () => {
    const html = render(2, 3)
    expect(html).toContain('已连接 3 个')
    expect(html).toContain('已添加 2 个')
  })
})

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
