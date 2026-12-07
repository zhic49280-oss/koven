import { deleteJson, getJson, patchJson, postJson } from '@/api/client'

export interface TeamMember {
  id: string
  name: string
  base_role: string
  portrait: string
  color: string
  skills: string[]
  created_at: number | null
  archived: boolean
  builtin: boolean
  custom: boolean
}

export interface TeamMembersResponse {
  members: TeamMember[]
  runtime_note: string
  runtime_role_ids: string[]
}

export interface TeamMemberCreateInput {
  name: string
  base_role: string
  portrait?: string
  color?: string
  skills?: string[]
}

export interface TeamMemberPatchInput {
  name?: string
  base_role?: string
  portrait?: string
  color?: string
  skills?: string[]
}

export function listTeamMembers(
  includeArchived = false,
  signal?: AbortSignal
): Promise<TeamMembersResponse> {
  const params = new URLSearchParams({
    include_archived: includeArchived ? 'true' : 'false',
  })
  return getJson<TeamMembersResponse>(`/team/members?${params.toString()}`, signal)
}

export function createTeamMember(
  payload: TeamMemberCreateInput,
  signal?: AbortSignal
): Promise<TeamMember> {
  return postJson<TeamMember>('/team/members', payload, signal)
}

export function updateTeamMember(
  memberId: string,
  payload: TeamMemberPatchInput,
  signal?: AbortSignal
): Promise<TeamMember> {
  return patchJson<TeamMember>(`/team/members/${encodeURIComponent(memberId)}`, payload, signal)
}

export function archiveTeamMember(
  memberId: string,
  signal?: AbortSignal
): Promise<TeamMember> {
  return deleteJson<TeamMember>(`/team/members/${encodeURIComponent(memberId)}`, undefined, signal)
}
