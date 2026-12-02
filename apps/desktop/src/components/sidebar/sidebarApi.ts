/**
 * 左栏写操作（P4-04）：新建会话 / 检查点 Fork / 添加项目 / Git 状态探测。
 *
 * 全部复用 `api/client.ts` 的唯一请求入口（Bearer token 只来自 preload 桥）；
 * 本文件只声明 P4-04 需要的端点，不改动 `client.ts` 的 P4-03 契约。
 * 依赖以参数注入（默认用真实 client），便于 node 单测断言「点了到底发了什么」。
 */

import { getJson, postJson } from '@/api/client'
import type { Project, ProjectGitStatus, SwarmSession, WorkspaceMode } from '@/types/swarm'

/** 与 `postJson` 同签名；单测可注入记录器。 */
export type PostJson = <T>(path: string, body: unknown, signal?: AbortSignal) => Promise<T>

/** 与 `getJson` 同签名。 */
export type GetJson = <T>(path: string, signal?: AbortSignal) => Promise<T>

export interface CreateSessionInput {
  title: string
  /** 只暴露 Git 写隔离与只读两种；plain 项目由调用方降级为只读。 */
  workspaceMode: Extract<WorkspaceMode, 'isolated_worktree' | 'readonly_head'>
  baseBranch?: string
}

export interface SessionCreateBody {
  title: string
  workspace_mode: string
  base_branch: string
}

/** 纯函数：会话创建请求体（默认分支留空 → 后端取项目 default_base_branch）。 */
export function buildCreateSessionBody(input: CreateSessionInput): SessionCreateBody {
  return {
    title: input.title.trim(),
    workspace_mode: input.workspaceMode,
    base_branch: (input.baseBranch ?? '').trim(),
  }
}

/** `POST /projects/{id}/sessions`：真创建 Worktree/只读会话。 */
export async function createSwarmSession(
  projectId: string,
  input: CreateSessionInput,
  post: PostJson = postJson
): Promise<SwarmSession> {
  return post<SwarmSession>(
    `/projects/${encodeURIComponent(projectId)}/sessions`,
    buildCreateSessionBody(input)
  )
}

export interface ForkOptions {
  /** 从某条 chat_turn 检查点 Fork。 */
  fromTurnId?: string
  /** 从某个 Wave 结算点 Fork。 */
  fromWave?: number
  title?: string
  inheritMemory?: boolean
}

export interface SessionForkBody {
  from_turn_id?: string
  from_wave?: number
  title?: string
  inherit_memory: boolean
}

export function buildForkBody(options: ForkOptions): SessionForkBody {
  const body: SessionForkBody = { inherit_memory: options.inheritMemory ?? true }
  if (options.fromTurnId !== undefined && options.fromTurnId.length > 0) {
    body.from_turn_id = options.fromTurnId
  }
  if (options.fromWave !== undefined) {
    body.from_wave = options.fromWave
  }
  if (options.title !== undefined && options.title.trim().length > 0) {
    body.title = options.title.trim()
  }
  return body
}

/** `POST /sessions/{id}/fork`：二选一检查点（turn / wave），派生干净会话。 */
export async function forkSwarmSession(
  sessionId: string,
  options: ForkOptions,
  post: PostJson = postJson
): Promise<SwarmSession> {
  return post<SwarmSession>(
    `/sessions/${encodeURIComponent(sessionId)}/fork`,
    buildForkBody(options)
  )
}

/** `POST /projects`：注册本地文件夹（只写 DB 记录，不动磁盘源码）。 */
export async function addProject(rootPath: string, post: PostJson = postJson): Promise<Project> {
  return post<Project>('/projects', { root_path: rootPath })
}

/** `GET /projects/{id}/git-status`：当前分支 / HEAD / 脏状态（实时探测）。 */
export function fetchProjectGitStatus(
  projectId: string,
  get: GetJson = getJson,
  signal?: AbortSignal
): Promise<ProjectGitStatus> {
  return get<ProjectGitStatus>(`/projects/${encodeURIComponent(projectId)}/git-status`, signal)
}

export interface PickAndAddDeps {
  pickDirectory: (defaultPath?: string) => Promise<string | null>
  addProject: (rootPath: string) => Promise<Project>
}

function defaultPickDirectory(defaultPath?: string): Promise<string | null> {
  const bridge = typeof window === 'undefined' ? undefined : window.ds
  if (bridge === undefined || typeof bridge.pickDirectory !== 'function') {
    return Promise.reject(new Error('原生目录选择不可用（preload 桥未注入）'))
  }
  return bridge.pickDirectory(defaultPath)
}

/**
 * 原生选目录 → `POST /projects`。
 * 用户取消（`null`）返回 `null`，调用方不得当成错误。
 */
export async function pickAndAddProject(
  deps: PickAndAddDeps = { pickDirectory: defaultPickDirectory, addProject: (path) => addProject(path) }
): Promise<Project | null> {
  const selected = await deps.pickDirectory()
  if (selected === null || selected.trim().length === 0) {
    return null
  }
  return deps.addProject(selected.trim())
}
