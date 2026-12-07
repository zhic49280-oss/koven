/**
 * 左栏写操作（P4-04）：新建会话 / 检查点 Fork / 添加项目 / Git 状态探测。
 *
 * 全部复用 `api/client.ts` 的唯一请求入口（Bearer token 只来自 preload 桥）；
 * 本文件只声明 P4-04 需要的端点，不改动 `client.ts` 的 P4-03 契约。
 * 依赖以参数注入（默认用真实 client），便于 node 单测断言「点了到底发了什么」。
 */

import { apiRequest, deleteJson, getJson, patchJson, postJson } from '@/api/client'
import type {
  Project,
  ProjectDeleteResult,
  ProjectFileContent,
  ProjectFileTreeNode,
  ProjectGitStatus,
  SessionReference,
  SwarmSession,
  WorkspaceMode,
} from '@/types/swarm'

/** 与 `postJson` 同签名；单测可注入记录器。 */
export type PostJson = <T>(path: string, body: unknown, signal?: AbortSignal) => Promise<T>

/** 与 `getJson` 同签名。 */
export type GetJson = <T>(path: string, signal?: AbortSignal) => Promise<T>

export interface CreateSessionInput {
  title: string
  /**
   * 会话级隔离方式已成历史：后端默认 `agent_mode=chat`（迁移 v10）。
   * 字段保留为可选仅为兼容旧调用，传了也不会下发。
   */
  workspaceMode?: Extract<WorkspaceMode, 'isolated_worktree' | 'readonly_head'>
  baseBranch?: string
  /**
   * 新建会话的运行模式：普通模式传 `chat`，开发模式传 `collab`。
   * 缺省不下发，交给后端默认（chat）。
   */
  agentMode?: 'chat' | 'collab'
}

export interface SessionCreateBody {
  title: string
  base_branch: string
  /** 可选：仅在调用方显式指定运行模式时下发，默认交给后端（chat）。 */
  agent_mode?: 'chat' | 'collab'
}

/** 纯函数：会话创建请求体（不再下发 workspace_mode，默认分支留空 → 后端取项目 default_base_branch）。 */
export function buildCreateSessionBody(input: CreateSessionInput): SessionCreateBody {
  const body: SessionCreateBody = {
    title: input.title.trim(),
    base_branch: (input.baseBranch ?? '').trim(),
  }
  if (input.agentMode !== undefined) {
    body.agent_mode = input.agentMode
  }
  return body
}

export interface ProjectSessionsOptions {
  includeArchived?: boolean
  limit?: number
  signal?: AbortSignal
}

/**
 * `GET /projects/{id}/sessions`：左栏会话列表的唯一来源。
 *
 * 为什么按项目取而不是先拿全量再过滤：后端按 `project_id` 精确过滤并把条数限制在
 * 单项目内，切项目时旧项目的会话不可能残留在列表里（P3）。未选中项目时调用方
 * 不得发起请求。
 */
export function listSessions(
  projectId: string,
  options: ProjectSessionsOptions = {},
  get: GetJson = getJson
): Promise<SwarmSession[]> {
  const params = new URLSearchParams()
  if (options.includeArchived !== undefined) {
    params.set('include_archived', options.includeArchived ? 'true' : 'false')
  }
  if (options.limit !== undefined) {
    params.set('limit', String(options.limit))
  }
  const query = params.toString()
  const path = `/projects/${encodeURIComponent(projectId)}/sessions${query.length > 0 ? `?${query}` : ''}`
  return get<SwarmSession[]>(path, options.signal)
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

/**
 * 「点一下就建」的默认输入：标题 + 当前工作模式对应的 agent_mode。
 *
 * 为什么不用弹窗里的表单：新建会话是高频动作，每次都填标题/选模式会把
 * 「想开始干活」拖成三步；普通模式传 `chat`、开发模式传 `collab`，不依赖后端
 * 默认值，避免「界面显示开发、实际建成普通对话」的错位。
 */
export function buildQuickSessionInput(
  project: Project,
  title: string,
  agentMode?: 'chat' | 'collab'
): CreateSessionInput {
  void project
  return {
    title: title.trim(),
    ...(agentMode !== undefined ? { agentMode } : {}),
  }
}

export interface InitGitResult {
  ok: boolean
  project_id: string
  root_path: string
  branch: string
  commit: string
}

/**
 * `POST /projects/{id}/init-git`：非 Git 文件夹就地初始化（`git init` + 首个空提交）。
 *
 * 成功后后端已把项目 `vcs_type` 刷成 git；前端需重新拉 git-status/项目列表，
 * 独立分支才会真正解锁（不能只改本地布尔，否则创建会话仍会被拒）。
 */
export async function initProjectGit(
  projectId: string,
  post: PostJson = postJson
): Promise<InitGitResult> {
  return post<InitGitResult>(`/projects/${encodeURIComponent(projectId)}/init-git`, {})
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

/* ---------------------------------------------------------------------------
      会话模式（chat / collab）：展示 + 内联切换。

   后端 `SessionCreate.agent_mode` 默认 `chat`；`PATCH /sessions/{id}` 接受
   `{ agent_mode }`。这里不新增 client.ts 端点，复用唯一请求入口 `apiRequest`。
   ------------------------------------------------------------------------- */

/** 会话运行模式：`chat` 普通对话（默认），`collab` 多智能体协作。 */
export type SessionAgentMode = 'chat' | 'collab'

/**
 * 带 `agent_mode` 的会话视图。
 *
 * `types/swarm.ts` 的 `SwarmSession` 镜像目前还没有该字段（由后端 SessionOut
 * 的镜像卡补），这里用窄化读取兜底，缺字段时按后端默认 `chat` 处理。
 */
export type AgentModeSession = SwarmSession & { agent_mode?: SessionAgentMode }

/** PATCH 便捷函数的签名；`client.ts` 只导出 GET/POST，这里按需补一条。 */
export type PatchJson = <T>(path: string, body: unknown, signal?: AbortSignal) => Promise<T>

const localPatchJson: PatchJson = <T,>(path: string, body: unknown, signal?: AbortSignal) =>
  apiRequest<T>({ method: 'PATCH', path, body, signal })

/** 读会话模式：缺字段 / 未知值一律按 `chat`，不擅自把会话当团队模式。 */
export function sessionAgentMode(session: SwarmSession | null): SessionAgentMode {
  if (session === null) {
    return 'chat'
  }
  const raw = (session as AgentModeSession).agent_mode
  return raw === 'collab' ? 'collab' : 'chat'
}

/** 交替往返：对话 ↔ 团队。 */
export function toggleAgentMode(mode: SessionAgentMode): SessionAgentMode {
  return mode === 'collab' ? 'chat' : 'collab'
}

/**
 * `PATCH /sessions/{id}`：只提交 `agent_mode`，不覆盖 title/status/archived。
 * 返回后端回写后的会话（含真实 agent_mode）。
 */
export async function setSessionAgentMode(
  sessionId: string,
  mode: SessionAgentMode,
  patch: PatchJson = localPatchJson
): Promise<SwarmSession> {
  return patch<SwarmSession>(`/sessions/${encodeURIComponent(sessionId)}`, { agent_mode: mode })
}

export interface AgentModeSwitchHandlers {
  /** 请求发出前立即把界面切到新模式（乐观更新）。 */
  onOptimistic: (mode: SessionAgentMode) => void
  /** 请求失败时恢复到切换前（回滚）。 */
  onRollback: () => void
}

export interface AgentModeSwitchResult {
  ok: boolean
  /** 失败原因原样带回，调用方决定怎么展示。 */
  error: unknown
}

/**
 * 乐观切换编排：先 `onOptimistic`，再等后端确认；失败必须 `onRollback`。
 *
 * 抽成纯编排是为了能在 node 单测里断言「失败一定回滚」——渲染层没有 jsdom，
 * SSR markup 测不了点击后的时序。
 */
export async function commitAgentModeSwitch(
  sessionId: string,
  mode: SessionAgentMode,
  handlers: AgentModeSwitchHandlers,
  patch: (sessionId: string, mode: SessionAgentMode) => Promise<unknown> = setSessionAgentMode
): Promise<AgentModeSwitchResult> {
  handlers.onOptimistic(mode)
  try {
    await patch(sessionId, mode)
    return { ok: true, error: null }
  } catch (error) {
    handlers.onRollback()
    return { ok: false, error }
  }
}

export interface ProjectPatchInput {
  name?: string
  icon?: string
  color?: string
}

export function patchProject(
  projectId: string,
  patch: ProjectPatchInput,
  signal?: AbortSignal
): Promise<Project> {
  return patchJson<Project>(`/projects/${encodeURIComponent(projectId)}`, patch, signal)
}

export interface ProjectTreeResponse {
  project_id: string
  root_path: string
  nodes: ProjectFileTreeNode[]
  truncated: boolean
}

export function fetchProjectTree(
  projectId: string,
  options: { subPath?: string; maxDepth?: number; limit?: number; signal?: AbortSignal } = {}
): Promise<ProjectTreeResponse> {
  const params = new URLSearchParams()
  if (options.subPath !== undefined && options.subPath.length > 0) {
    params.set('sub_path', options.subPath)
  }
  if (options.maxDepth !== undefined) {
    params.set('max_depth', String(options.maxDepth))
  }
  if (options.limit !== undefined) {
    params.set('limit', String(options.limit))
  }
  const query = params.toString()
  return getJson<ProjectTreeResponse>(
    `/projects/${encodeURIComponent(projectId)}/tree${query ? `?${query}` : ''}`,
    options.signal
  )
}

export function fetchProjectFile(
  projectId: string,
  relPath: string,
  maxBytes?: number,
  signal?: AbortSignal
): Promise<ProjectFileContent> {
  const params = new URLSearchParams({ path: relPath })
  if (maxBytes !== undefined) {
    params.set('max_bytes', String(maxBytes))
  }
  return getJson<ProjectFileContent>(
    `/projects/${encodeURIComponent(projectId)}/file?${params.toString()}`,
    signal
  )
}

export function deleteProject(
  projectId: string,
  signal?: AbortSignal
): Promise<ProjectDeleteResult> {
  return deleteJson<ProjectDeleteResult>(
    `/projects/${encodeURIComponent(projectId)}`,
    undefined,
    signal
  )
}

export interface SessionDeleteResult {
  id: string
  deleted: boolean
  locks_released: number
  worktree_removed: boolean
  worktree_path: string
}

export function deleteSession(
  sessionId: string,
  signal?: AbortSignal
): Promise<SessionDeleteResult> {
  return deleteJson<SessionDeleteResult>(
    `/sessions/${encodeURIComponent(sessionId)}`,
    undefined,
    signal
  )
}

export interface SessionBatchItemResult {
  id: string
  ok: boolean
  error: string | null
  code: string
}

export interface SessionBatchResponse {
  results: SessionBatchItemResult[]
}

export function batchSessions(
  ids: string[],
  action: 'delete' | 'archive',
  signal?: AbortSignal
): Promise<SessionBatchResponse> {
  return postJson<SessionBatchResponse>('/sessions/batch', { ids, action }, signal)
}

export function patchSessionTitle(
  sessionId: string,
  title: string,
  signal?: AbortSignal
): Promise<SwarmSession> {
  return patchJson<SwarmSession>(`/sessions/${encodeURIComponent(sessionId)}`, { title }, signal)
}

export function archiveSession(
  sessionId: string,
  archived = true,
  signal?: AbortSignal
): Promise<SwarmSession> {
  return patchJson<SwarmSession>(`/sessions/${encodeURIComponent(sessionId)}`, { archived }, signal)
}

export interface SessionReferencePayload {
  target_session_id: string
  paths: string[]
  title?: string
}

export function listSessionReferences(
  sessionId: string,
  signal?: AbortSignal
): Promise<SessionReference[]> {
  return getJson<SessionReference[]>(
    `/sessions/${encodeURIComponent(sessionId)}/references`,
    signal
  )
}

export function addSessionReference(
  sessionId: string,
  body: SessionReferencePayload,
  signal?: AbortSignal
): Promise<SessionReference> {
  return postJson<SessionReference>(
    `/sessions/${encodeURIComponent(sessionId)}/references`,
    body,
    signal
  )
}

export interface ExternalTurnSummary {
  seq: number
  role: string
  excerpt: string
}

export interface ExternalTurnsResponse {
  target_session_id: string
  reference_id: string
  reference_status: string
  turns: ExternalTurnSummary[]
}

export function getReferenceTurns(
  sessionId: string,
  targetSessionId: string,
  signal?: AbortSignal
): Promise<ExternalTurnsResponse> {
  return getJson<ExternalTurnsResponse>(
    `/sessions/${encodeURIComponent(sessionId)}/references/${encodeURIComponent(targetSessionId)}/turns`,
    signal
  )
}
