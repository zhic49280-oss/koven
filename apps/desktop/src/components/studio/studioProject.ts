/**
 * Studio project resolution (real-device polish pass).
 *
 * `projectIdForMode` in `sidebar/workMode.ts` is the single source of truth for
 * "which project belongs to the current space". It deliberately refuses to use
 * the default workspace in dev mode, because `default` is not a user project.
 *
 * That rule breaks the first-run case: a user who has not added a folder yet
 * builds a conversation in 日常 (always `default`), switches to the studio and
 * loses it — the mode effect clears `activeProjectId`, which clears the session
 * list. This wrapper adds exactly one rule on top of the shared one: when the
 * user has **no project of their own**, dev falls back to the default
 * workspace. As soon as one real project exists the shared rule wins again, so
 * a user-picked folder is never overridden.
 */

import type { Project } from '@/types/swarm'
import { DEFAULT_PROJECT_ID, defaultProjectOf, projectIdForMode } from '../sidebar/workMode'
import type { WorkMode } from '../sidebar/workMode'

/** True when the user owns at least one folder project (the workspace is not). */
export function hasUserProjects(projects: readonly Project[]): boolean {
  return projects.some((project) => project.id !== DEFAULT_PROJECT_ID)
}

/**
 * Project id the current space should select.
 *
 * - 日常: the default workspace (via the shared rule);
 * - 工作室 with a user project: that project (never `default`);
 * - 工作室 with no user project at all: the default workspace, so the active
 *   session and the session list survive the switch;
 * - 工作室 with user projects but nothing selected: `null` (the user picks).
 */
export function resolveProjectForMode(
  projects: Project[],
  mode: WorkMode,
  currentProjectId: string | null
): string | null {
  const target = projectIdForMode(projects, mode, currentProjectId)
  if (target !== null || mode !== 'dev') {
    return target
  }
  if (hasUserProjects(projects)) {
    return null
  }
  return defaultProjectOf(projects)?.id ?? null
}
