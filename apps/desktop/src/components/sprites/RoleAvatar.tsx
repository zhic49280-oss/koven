/**
 * 角色头像（兼容层）：对外 props 不变，内部改画 W0 的 Portrait 形象。
 *
 * 旧实现是 `assets/roles/*.svg` 的 24×24 线性图标；UI 重写后角色改用
 * 拟人半身像（docs/ui-redesign/assets/koven-portraits.js）。调用方无需改动：
 * - `role` 仍是 7 个 RoleId 或 `all`；
 * - `size` 保留 24 / 32 / 48（48 与 Portrait 的 40/64 档同一矢量图，只是边长不同）；
 * - `activity` / `offline` 继续映射后端 `activity_kind` / `presence`；
 * - `theme` 仅为兼容保留：新形象的颜色来自角色令牌，不再需要明暗两套精灵调色板。
 */

import type { JSX } from 'react'
import type { ActivityKind, RoleId } from '@/types/swarm'
import Portrait from './Portrait'

export { ACTIVITY_LABEL_KEYS } from './Portrait'

export type SpriteSize = 24 | 32 | 48
export type SpriteTheme = 'light' | 'dark' | 'system'
export type SpriteRoleId = RoleId | 'all'

export interface RoleAvatarProps {
  /** 7 角色之一，或 `all` 聚合徽章。 */
  role: SpriteRoleId
  /** 24（过滤轨/列表）/ 32（Roster）/ 48（设置页）。 */
  size?: SpriteSize
  /** 后端 `payload.activity_kind`；缺省 `idle`。 */
  activity?: ActivityKind
  /** 兼容保留：新形象不分明暗两套调色板。 */
  theme?: SpriteTheme
  /** 后端 `members[].presence === 'offline'`。 */
  offline?: boolean
  /** 附加类名（布局用，不得承载颜色）。 */
  className?: string
}

export default function RoleAvatar({
  role,
  size = 32,
  activity = 'idle',
  offline = false,
  className,
}: RoleAvatarProps): JSX.Element {
  return (
    <Portrait
      role={role}
      size={size}
      activity={activity}
      offline={offline}
      className={className}
    />
  )
}
