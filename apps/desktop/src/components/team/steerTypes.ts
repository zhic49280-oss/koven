/** 双抽屉与 Members 共用的 steer 载荷（P4-05）。 */

import type { RoleId } from '@/types/swarm'
import type { TeamAttachment } from '@/stores/teamStore'

export interface SteerPayload {
  cardId: string | null
  role: RoleId | null
  body: string
  attachments: TeamAttachment[]
}
