/**
 * Studio project resolution — the one rule this polish pass adds.
 *
 * The demo that failed on a real device: build a conversation in 日常 (always
 * the default workspace), switch to 工作室, and the session disappears because
 * `default` is not a user project. These cases pin the fix and the limits of it.
 */

import { describe, expect, it } from 'vitest'
import type { Project } from '@/types/swarm'
import { DEFAULT_PROJECT_ID } from '../sidebar/workMode'
import { hasUserProjects, resolveProjectForMode } from './studioProject'

function project(id: string, name = id): Project {
  return {
    id,
    name,
    root_path: `E:/work/${id}`,
    default_base_branch: 'main',
    created_at: 1,
    updated_at: 1,
  }
}

const WORKSPACE = project(DEFAULT_PROJECT_ID, '默认工作区')
const USER_PROJECT = project('p1', 'koven-agent')

describe('hasUserProjects', () => {
  it('ignores the default workspace', () => {
    expect(hasUserProjects([])).toBe(false)
    expect(hasUserProjects([WORKSPACE])).toBe(false)
    expect(hasUserProjects([WORKSPACE, USER_PROJECT])).toBe(true)
  })
})

describe('resolveProjectForMode', () => {
  it('日常 always selects the default workspace', () => {
    expect(resolveProjectForMode([WORKSPACE], 'normal', 'p1')).toBe(DEFAULT_PROJECT_ID)
    expect(resolveProjectForMode([WORKSPACE, USER_PROJECT], 'normal', 'p1')).toBe(DEFAULT_PROJECT_ID)
    // Missing default: null instead of stealing the first project.
    expect(resolveProjectForMode([USER_PROJECT], 'normal', 'p1')).toBeNull()
  })

  it('工作室 keeps the default workspace when the user has no project of their own', () => {
    expect(resolveProjectForMode([WORKSPACE], 'dev', null)).toBe(DEFAULT_PROJECT_ID)
    // Already on it (the 日常 → 工作室 switch): stay, so sessions and the active
    // session id are not cleared by the selection effect.
    expect(resolveProjectForMode([WORKSPACE], 'dev', DEFAULT_PROJECT_ID)).toBe(DEFAULT_PROJECT_ID)
  })

  it('never overrides a user project, and never falls back once one exists', () => {
    expect(resolveProjectForMode([WORKSPACE, USER_PROJECT], 'dev', 'p1')).toBe('p1')
    expect(resolveProjectForMode([WORKSPACE, USER_PROJECT], 'dev', null)).toBeNull()
    expect(resolveProjectForMode([WORKSPACE, USER_PROJECT], 'dev', DEFAULT_PROJECT_ID)).toBeNull()
  })

  it('stays null when there is no project at all', () => {
    expect(resolveProjectForMode([], 'dev', null)).toBeNull()
    expect(resolveProjectForMode([], 'normal', null)).toBeNull()
  })
})
