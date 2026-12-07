import { getJson, postJson } from '@/api/client'

export interface DiffComment {
  id: string
  session_id: string
  file_path: string
  line_number: number
  author: string
  body: string
  created_at: number
}

export interface DiffLine {
  kind: 'context' | 'add' | 'delete'
  old: number
  new: number
  text: string
}

export interface DiffHunk {
  header: string
  lines: DiffLine[]
}

export interface DiffFile {
  path: string
  status: string
  additions: number
  deletions: number
  hunks: DiffHunk[]
  binary: boolean
}

export interface SessionDiffResponse {
  session_id: string
  workspace: string
  is_git: boolean
  reason: string
  truncated: boolean
  files: DiffFile[]
}

export interface ReviewDecisionInput {
  path: string
  decision: 'accept' | 'reject'
}

export interface ReviewDecisionResponse {
  session_id: string
  path: string
  decision: string
  tracked: boolean
  changed: boolean
  reverted: boolean
  changed_after: boolean
  detail: string
}

export interface DiffCommentCreateInput {
  file_path: string
  line_number: number
  body: string
  author?: string
}

export function fetchSessionDiff(
  sessionId: string,
  includeUntracked = true,
  signal?: AbortSignal
): Promise<SessionDiffResponse> {
  const params = new URLSearchParams({
    include_untracked: includeUntracked ? 'true' : 'false',
  })
  return getJson<SessionDiffResponse>(
    `/sessions/${encodeURIComponent(sessionId)}/diff?${params.toString()}`,
    signal
  )
}

export function reviewSessionDiff(
  sessionId: string,
  payload: ReviewDecisionInput,
  signal?: AbortSignal
): Promise<ReviewDecisionResponse> {
  return postJson<ReviewDecisionResponse>(
    `/sessions/${encodeURIComponent(sessionId)}/review`,
    payload,
    signal
  )
}

export function listDiffComments(
  sessionId: string,
  filePath?: string,
  signal?: AbortSignal
): Promise<DiffComment[]> {
  const params = new URLSearchParams()
  if (filePath !== undefined && filePath.length > 0) {
    params.set('file_path', filePath)
  }
  const query = params.toString()
  return getJson<DiffComment[]>(
    `/sessions/${encodeURIComponent(sessionId)}/diff/comments${query ? `?${query}` : ''}`,
    signal
  )
}

export function createDiffComment(
  sessionId: string,
  payload: DiffCommentCreateInput,
  signal?: AbortSignal
): Promise<DiffComment> {
  return postJson<DiffComment>(
    `/sessions/${encodeURIComponent(sessionId)}/diff/comments`,
    payload,
    signal
  )
}
