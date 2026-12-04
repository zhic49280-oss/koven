/**
 * 普通 / 开发两种工作模式（纯函数，无 React 依赖）。
 *
 * 为什么把「模式 → 项目 / agent_mode」的映射抽出来：渲染层单测是 SSR
 * （`renderToStaticMarkup`），点不了按钮，也断不了异步；把判断收敛到这里就能在
 * node 环境直接断言，UI 只负责画。
 *
 * 两种模式与后端的对应关系：
 * - 普通（normal）：默认工作区（项目 id `default`），agent_mode=chat；
 * - 开发（dev）：用户自己选文件夹，agent_mode=collab（团队协作）。
 *
 * 切换模式**不**改已存在会话的 agent_mode；只有新建会话与用户手动点会话头部
 * 的模式 chip 才会 PATCH。这条边界也由本文件的纯函数表达。
 */

import type { Project } from '@/types/swarm'

/** 左栏顶部两段切换的取值。 */
export type WorkMode = 'normal' | 'dev'

/** 会话运行模式（与后端 `SessionOut.agent_mode` 一致）。 */
export type WorkModeAgentMode = 'chat' | 'collab'

/** localStorage key：只记偏好，不存服务端状态。 */
export const WORK_MODE_STORAGE_KEY = 'koven.desktop.workMode'

/** 默认普通模式：新装用户不需要先选文件夹。 */
export const DEFAULT_WORK_MODE: WorkMode = 'normal'

/** 普通模式固定使用的默认项目 id（由引擎启动时自动登记）。 */
export const DEFAULT_PROJECT_ID = 'default'

/** 只有显式 `dev` 才算开发模式；未知/空值一律回落普通（不擅自开团队模式）。 */
export function parseWorkMode(raw: string | null | undefined): WorkMode {
  return raw === 'dev' ? 'dev' : 'normal'
}

/** localStorage 子集：便于单测注入假存储，也避开 SSR 没有 window 的情况。 */
export type WorkModeStorage = Pick<Storage, 'getItem' | 'setItem'>

function browserStorage(): WorkModeStorage | null {
  if (typeof window === 'undefined') {
    return null
  }
  try {
    return window.localStorage
  } catch {
    // 隐私模式 / 存储被禁用：读不到就按默认处理，不能因为偏好读失败就白屏。
    return null
  }
}

/** 读偏好：无 localStorage（SSR/隐私模式）或值损坏时返回普通模式。 */
export function readWorkMode(storage: WorkModeStorage | null = browserStorage()): WorkMode {
  if (storage === null) {
    return DEFAULT_WORK_MODE
  }
  try {
    return parseWorkMode(storage.getItem(WORK_MODE_STORAGE_KEY))
  } catch {
    return DEFAULT_WORK_MODE
  }
}

/** 写偏好：失败（配额/禁用）只影响下次启动的默认值，不打断当前操作。 */
export function writeWorkMode(
  mode: WorkMode,
  storage: WorkModeStorage | null = browserStorage()
): void {
  if (storage === null) {
    return
  }
  try {
    storage.setItem(WORK_MODE_STORAGE_KEY, mode)
  } catch {
    // Ignore storage failures; the live state already carries the choice.
  }
}

/** 模式 → 新建会话的 agent_mode：普通=chat，开发=collab。 */
export function agentModeForWorkMode(mode: WorkMode): WorkModeAgentMode {
  return mode === 'dev' ? 'collab' : 'chat'
}

/** 会话 agent_mode → 模式：只有 collab 算开发；缺字段按 chat（后端默认）。 */
export function workModeForAgentMode(
  agentMode: WorkModeAgentMode | null | undefined
): WorkMode {
  return agentMode === 'collab' ? 'dev' : 'normal'
}

/** 当前会话在：「普通 / 开发」里的位置；没有会话时返回 null（不显示 chip）。 */
export function workModeForSession(
  session: { agent_mode?: WorkModeAgentMode } | null
): WorkMode | null {
  if (session === null) {
    return null
  }
  return workModeForAgentMode(session.agent_mode)
}

/**
 * 点击会话模式 chip 的目标 agent_mode：chat → collab → chat。
 * 缺字段按 chat 处理（后端默认），所以第一次点击一定是切到开发。
 */
export function nextSessionAgentMode(
  session: { agent_mode?: WorkModeAgentMode } | null
): WorkModeAgentMode {
  return session?.agent_mode === 'collab' ? 'chat' : 'collab'
}

/** 默认项目是否已出现在 `GET /projects` 里。 */
export function defaultProjectOf(projects: Project[]): Project | null {
  return projects.find((project) => project.id === DEFAULT_PROJECT_ID) ?? null
}

/**
 * 模式切换后应选中的项目：
 * - 普通 → 永远落到 `default`；缺失时返回 null（调用方显示「默认工作区未就绪」，
 *   不许偷选第一个项目，否则用户会以为自己在默认工作区里）；
 * - 开发 → 保持当前选择不动；但 `default` 不是用户项目，绝不作为开发模式的选中项，
 *   落在它上面时返回 null（调用方显示「选一个项目看它的对话」）。
 */
export function projectIdForMode(
  projects: Project[],
  mode: WorkMode,
  currentProjectId: string | null
): string | null {
  if (mode === 'dev') {
    return currentProjectId === DEFAULT_PROJECT_ID ? null : currentProjectId
  }
  return defaultProjectOf(projects)?.id ?? null
}

/** 会话模式 chip 的文案 key（普通 / 开发）。 */
export function workModeLabelKey(mode: WorkMode): 'mode.normal' | 'mode.dev' {
  return mode === 'dev' ? 'mode.dev' : 'mode.normal'
}
