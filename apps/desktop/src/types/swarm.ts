/**
 * 前后端共享类型（唯一事实源为 backend/dev_swarm/api/schemas.py，P0-06 起由
 * scripts/check_schema_sync.py 门禁校验）。字段名保持 snake_case 与后端一致。
 */

/** 八种动作状态，必须由后端事件 payload.activity_kind 携带，前端不得自行推断。 */
export type ActivityKind =
  | 'reading'
  | 'writing'
  | 'running_cmd'
  | 'searching'
  | 'thinking'
  | 'blocked'
  | 'idle'
  | 'done'

export type SwarmMode = 'collab' | 'audit' | 'goal'

export type SessionStatus = 'idle' | 'running' | 'paused' | 'done' | 'failed'

export type CardStatus = 'todo' | 'in_progress' | 'review' | 'done' | 'blocked'

export interface Project {
  id: string
  name: string
  root_path: string
  default_branch: string
  created_at: string
}

export interface SwarmSession {
  id: string
  project_id: string
  title: string
  mode: SwarmMode
  status: SessionStatus
  created_at: string
  updated_at: string
}

export interface Card {
  id: string
  session_id: string
  title: string
  body: string
  status: CardStatus
  activity_kind: ActivityKind
  assignee_role: string | null
  depends_on: string[]
  created_at: string
  updated_at: string
}
