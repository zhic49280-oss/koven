import { getJson, postJson } from '@/api/client'

export interface ApprovalItem {
  id: string
  session_id: string
  run_id: string
  card_id: string
  worker_id: string
  role: string
  tool_name: string
  args: Record<string, unknown>
  reason: string
  status: string
  scope: string
  decided_by: string
  decision_note: string
  requested_at: number
  expires_at: number
  decided_at: number | null
}

export interface ApprovalListResponse {
  items: ApprovalItem[]
  pending: number
}

export interface ApprovalDecisionInput {
  decision: 'allow' | 'deny'
  scope?: 'once' | 'session'
  note?: string
}

export function listApprovals(
  options: { sessionId?: string; status?: string; limit?: number; signal?: AbortSignal } = {}
): Promise<ApprovalListResponse> {
  const params = new URLSearchParams()
  if (options.sessionId !== undefined && options.sessionId.length > 0) {
    params.set('session_id', options.sessionId)
  }
  if (options.status !== undefined) {
    params.set('status', options.status)
  }
  if (options.limit !== undefined) {
    params.set('limit', String(options.limit))
  }
  const query = params.toString()
  return getJson<ApprovalListResponse>(`/approvals${query ? `?${query}` : ''}`, options.signal)
}

export function getApproval(approvalId: string, signal?: AbortSignal): Promise<ApprovalItem> {
  return getJson<ApprovalItem>(`/approvals/${encodeURIComponent(approvalId)}`, signal)
}

export function decideApproval(
  approvalId: string,
  payload: ApprovalDecisionInput,
  signal?: AbortSignal
): Promise<ApprovalItem> {
  return postJson<ApprovalItem>(
    `/approvals/${encodeURIComponent(approvalId)}/decide`,
    {
      decision: payload.decision,
      scope: payload.scope ?? 'once',
      note: payload.note ?? '',
    },
    signal
  )
}
