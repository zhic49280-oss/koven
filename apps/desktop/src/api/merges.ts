import { getJson, postJson } from '@/api/client'

export interface MergeQueueRecord {
  id: number
  project_id: string
  session_id: string
  run_id: string
  card_id: string
  merge_level: string
  branch: string
  target_branch: string
  base_commit_sha: string
  head_commit_sha: string
  merged_commit_sha: string
  status: string
  detail: string
  pre_merge_sha: string
  changed_files: string[]
  conflict_files: string[]
  conflict_snippets: Record<string, string[]>
  dod_commands: string[]
  dod_rerun: boolean
  retry_count: number
  notify_seq: number | null
  notify: Record<string, unknown>
  repair_card_id: string
  created_at: number
  updated_at: number
}

export interface MergeCreateInput {
  run_id?: string
  merge_level?: 'session_to_base' | 'card_to_session'
  card_id?: string
  branch?: string
  dod_commands?: string[] | null
}

export interface MergeNotifyResult {
  merge_id: number
  project_id: string
  session_id: string
  branch: string
  target_branch: string
  conflict_files: string[]
  conflict_snippets: Record<string, string[]>
  repair_card_id: string
  board_message_seq: number
  board_thread_id: string
  reentry: string
  rebase_aborted: boolean
  notified_at: number
  reused: boolean
}

export function listMerges(
  projectId: string,
  options: { sessionId?: string; status?: string; limit?: number; signal?: AbortSignal } = {}
): Promise<MergeQueueRecord[]> {
  const params = new URLSearchParams()
  if (options.sessionId !== undefined && options.sessionId.length > 0) {
    params.set('session_id', options.sessionId)
  }
  if (options.status !== undefined && options.status.length > 0) {
    params.set('status', options.status)
  }
  if (options.limit !== undefined) {
    params.set('limit', String(options.limit))
  }
  const query = params.toString()
  return getJson<MergeQueueRecord[]>(
    `/projects/${encodeURIComponent(projectId)}/merges${query ? `?${query}` : ''}`,
    options.signal
  )
}

export function createMerge(
  sessionId: string,
  payload: MergeCreateInput = {},
  signal?: AbortSignal
): Promise<MergeQueueRecord> {
  return postJson<MergeQueueRecord>(
    `/sessions/${encodeURIComponent(sessionId)}/merges`,
    payload,
    signal
  )
}

export function retryMerge(
  mergeId: number,
  dodCommands?: string[] | null,
  signal?: AbortSignal
): Promise<MergeQueueRecord> {
  return postJson<MergeQueueRecord>(
    `/merges/${encodeURIComponent(String(mergeId))}/retry`,
    dodCommands !== undefined ? { dod_commands: dodCommands } : {},
    signal
  )
}

export function notifyArchitect(
  mergeId: number,
  signal?: AbortSignal
): Promise<MergeNotifyResult> {
  return postJson<MergeNotifyResult>(
    `/merges/${encodeURIComponent(String(mergeId))}/notify-architect`,
    {},
    signal
  )
}
