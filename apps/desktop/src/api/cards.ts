import { patchJson } from '@/api/client'
import type { CardStatus } from '@/types/swarm'

export interface CardPatchInput {
  status: CardStatus
  session_id?: string
}

export interface CardRecord {
  id: string
  session_id: string
  run_id: string
  wave: number
  role: string
  stage: string
  ui_mode: string
  title: string
  goal: string
  status: string
  ownership: string[]
  depends_on: string[]
  handle: Record<string, unknown>
  attempt: number
  rejections: number
  last_rejection_reason: string
  blocked_reason: string
  human_reply: string
  subagent_id: string
  verifier_subagent_id: string
  child_session_id: string
  correlation_id: string
  worktree_path: string
  worktree_branch: string
  base_commit_sha: string
  head_commit_sha: string
  evidence_status: string
  summary: string
  last_activity_at: number
  created_at: number
  updated_at: number
}

export function patchCard(
  cardId: string,
  payload: CardPatchInput,
  signal?: AbortSignal
): Promise<CardRecord> {
  return patchJson<CardRecord>(`/cards/${encodeURIComponent(cardId)}`, payload, signal)
}
