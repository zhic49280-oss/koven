/**
 * 32×32 像素矢量角色精灵（P4-03）。
 *
 * - body 数据来自 `spriteData.ts`（由 P0-01 的 `sprite_data.js` 逐字转写），
 *   填充全部走 `var(--sp-*)`，本组件不写任何颜色值；
 * - 24 / 32 / 48 三档：24px 自动切 compact body（All 无 compact，退回标准体）；
 * - `activity` 只映射后端 `payload.activity_kind`，前端不推断状态；
 * - `theme` 显式选择 `(theme, role)` 精灵调色板，`system` 时跟随
 *   `prefers-reduced-motion` 同一套媒体查询机制；
 * - 动画全部由 `theme/tokens.css` 的 `@keyframes ds-act-*` 驱动，
 *   `prefers-reduced-motion: reduce` 时静止但仍保留可读末态。
 */

import { useEffect, useState } from 'react'
import type { JSX } from 'react'
import { useT } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import type { ActivityKind } from '@/types/swarm'
import {
  ROLE_SPRITES,
  bodyFor,
  hasCompactBody,
  type SpriteRoleId,
} from './spriteData'

export type SpriteSize = 24 | 32 | 48
export type SpriteTheme = 'light' | 'dark' | 'system'

export interface RoleAvatarProps {
  /** 7 角色之一，或 `all` 聚合徽章。 */
  role: SpriteRoleId
  /** 24（过滤轨/compact）/ 32（Roster）/ 48（设置页）。 */
  size?: SpriteSize
  /** 后端 `payload.activity_kind`；缺省 `idle`。 */
  activity?: ActivityKind
  /** 覆盖当前主题；`system` 跟随操作系统。 */
  theme?: SpriteTheme
  /** 后端 `members[].presence === 'offline'`；只有离线才画 Zzz。 */
  offline?: boolean
  /** 附加类名（布局用，不得承载颜色）。 */
  className?: string
}

/** 动作 → 文案 key（界面文案一律走 i18n；下面的中文表仅保留给旧测试/调试）。 */
export const ACTIVITY_LABEL_KEYS: Record<ActivityKind, MessageKey> = {
  reading: 'activity.reading',
  writing: 'activity.writing',
  running_cmd: 'activity.running_cmd',
  searching: 'activity.searching',
  thinking: 'activity.thinking',
  blocked: 'activity.blocked',
  idle: 'activity.idle',
  done: 'activity.done',
}

const ROLE_KEY: Record<string, MessageKey> = {
  architect: 'roles.architect',
  researcher: 'roles.researcher',
  frontend: 'roles.frontend',
  backend: 'roles.backend',
  security: 'roles.security',
  docs: 'roles.docs',
  verifier: 'roles.verifier',
  all: 'roles.all',
}

function systemTheme(): 'light' | 'dark' {
  if (
    typeof window === 'undefined' ||
    typeof window.matchMedia !== 'function'
  ) {
    return 'light'
  }
  return window.matchMedia('(prefers-color-scheme: dark)').matches
    ? 'dark'
    : 'light'
}

function useResolvedTheme(theme: SpriteTheme): 'light' | 'dark' {
  const [resolved, setResolved] = useState<'light' | 'dark'>(() =>
    theme === 'system' ? systemTheme() : theme
  )

  useEffect(() => {
    if (theme !== 'system') {
      setResolved(theme)
      return
    }
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
      setResolved('light')
      return
    }
    const query = window.matchMedia('(prefers-color-scheme: dark)')
    const apply = (event: MediaQueryList | MediaQueryListEvent): void => {
      setResolved(event.matches ? 'dark' : 'light')
    }
    apply(query)
    if (typeof query.addEventListener === 'function') {
      query.addEventListener('change', apply)
      return () => {
        query.removeEventListener('change', apply)
      }
    }
    return undefined
  }, [theme])

  return resolved
}

/** 每种 activity 的 overlay DOM；CSS 默认 opacity:0，只有命中状态才可见。 */
function ActivityOverlay({
  activity,
  offline,
}: {
  activity: ActivityKind
  offline: boolean
}): JSX.Element | null {
  if (offline) {
    // 只有后端明确 offline 时才画 Zzz；在线待命（idle）绝不睡觉。
    return (
      <span className="sp-zzz" aria-hidden="true">
        <i>z</i>
        <i>Z</i>
      </span>
    )
  }
  switch (activity) {
    case 'reading':
      return <span className="sp-beam" aria-hidden="true" />
    case 'writing':
      return <span className="sp-nib" aria-hidden="true" />
    case 'running_cmd':
      return (
        <>
          <span className="sp-cursor" aria-hidden="true" />
          <span className="sp-scan" aria-hidden="true" />
        </>
      )
    case 'searching':
      return (
        <span className="sp-radar" aria-hidden="true">
          <i />
          <i />
        </span>
      )
    case 'thinking':
      return <span className="sp-breath" aria-hidden="true" />
    case 'blocked':
      return <span className="sp-alert" aria-hidden="true" />
    case 'idle':
      // 待命不是睡觉：presence=online 的 idle 不画任何 overlay。
      return null
    case 'done':
      return (
        <span className="sp-done" aria-hidden="true">
          ✓
        </span>
      )
    default:
      return null
  }
}

export default function RoleAvatar({
  role,
  size = 32,
  activity = 'idle',
  theme = 'system',
  offline = false,
  className,
}: RoleAvatarProps): JSX.Element {
  const t = useT()
  const resolvedTheme = useResolvedTheme(theme)
  const sprite = ROLE_SPRITES[role]
  // 24px 是唯一使用 compact body 的档位；All 没有 compact 时自动退回标准体。
  const compact = size === 24 && hasCompactBody(role)
  const body = bodyFor(role, { compact })

  const classes = [
    'ds-sprite',
    `ds-sprite--${size}`,
    `ds-activity--${activity}`,
    className ?? '',
  ]
    .filter((value) => value.length > 0)
    .join(' ')

  const label =
    sprite === undefined
      ? t('roles.unknown')
      : `${t(ROLE_KEY[role] ?? 'roles.unknown')} · ${t(ACTIVITY_LABEL_KEYS[activity])}`

  return (
    <span
      className={classes}
      data-role={role}
      data-activity={activity}
      data-presence={offline ? 'offline' : 'online'}
      data-sprite-theme={resolvedTheme}
      data-compact={compact ? 'true' : 'false'}
      role="img"
      aria-label={label}
      title={
        sprite === undefined
          ? undefined
          : `${t(ROLE_KEY[role] ?? 'roles.unknown')} — ${t(ACTIVITY_LABEL_KEYS[activity])}`
      }
    >
      <svg
        viewBox="0 0 32 32"
        shapeRendering="crispEdges"
        aria-hidden="true"
        focusable="false"
        // body 是构建期常量（docs/design 静态数据），不含用户输入。
        dangerouslySetInnerHTML={{ __html: body }}
      />
      <ActivityOverlay activity={activity} offline={offline} />
    </span>
  )
}
