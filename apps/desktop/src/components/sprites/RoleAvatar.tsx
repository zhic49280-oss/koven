/**
 * 角色头像（P4-03）：`assets/roles/` 下的 24×24 线性 SVG。
 *
 * - 7 个角色各一份 SVG，加 `all`（过滤轨「全部」徽章），用 Vite `?raw` 内联，
 *   `stroke="currentColor"` 让颜色跟随外层 `color`；
 * - 外层只设 `color: var(--role-<id>)`（`all` 用 `--ds-text-secondary`），
 *   具体色值仍然只在 `theme/tokens.css` 里；
 * - 24 / 32 / 48 只换外框尺寸：线性图标本身是矢量的，不再有 compact body；
 * - `activity` 只映射后端 `payload.activity_kind`，前端不推断状态；
 *   overlay 与 `ds-act-*` 动画仍由 `theme/tokens.css` 驱动；
 * - `offline` 时整体降低不透明度并画 Zzz；在线待命（idle）绝不睡觉。
 */

import { useEffect, useState } from 'react'
import type { JSX } from 'react'
import architectSvg from '@/assets/roles/architect.svg?raw'
import researcherSvg from '@/assets/roles/researcher.svg?raw'
import frontendSvg from '@/assets/roles/frontend.svg?raw'
import backendSvg from '@/assets/roles/backend.svg?raw'
import securitySvg from '@/assets/roles/security.svg?raw'
import docsSvg from '@/assets/roles/docs.svg?raw'
import verifierSvg from '@/assets/roles/verifier.svg?raw'
import allSvg from '@/assets/roles/all.svg?raw'
import { useT } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import type { ActivityKind, RoleId } from '@/types/swarm'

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
  /** 覆盖当前主题；`system` 跟随操作系统。 */
  theme?: SpriteTheme
  /** 后端 `members[].presence === 'offline'`；只有离线才画 Zzz。 */
  offline?: boolean
  /** 附加类名（布局用，不得承载颜色）。 */
  className?: string
}

/** 动作 → 文案 key（界面文案一律走 i18n）。 */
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

const ROLE_KEY: Record<SpriteRoleId, MessageKey> = {
  architect: 'roles.architect',
  researcher: 'roles.researcher',
  frontend: 'roles.frontend',
  backend: 'roles.backend',
  security: 'roles.security',
  docs: 'roles.docs',
  verifier: 'roles.verifier',
  all: 'roles.all',
}

/** 角色身份色：全部来自主题令牌，组件内不写死颜色。 */
const ROLE_COLOR: Record<SpriteRoleId, string> = {
  architect: 'var(--role-architect)',
  researcher: 'var(--role-researcher)',
  frontend: 'var(--role-frontend)',
  backend: 'var(--role-backend)',
  security: 'var(--role-security)',
  docs: 'var(--role-docs)',
  verifier: 'var(--role-verifier)',
  all: 'var(--ds-text-secondary)',
}

/** 构建期常量：`?raw` 引进来的是整份 SVG 文本。 */
const ROLE_SVG: Record<SpriteRoleId, string> = {
  architect: architectSvg,
  researcher: researcherSvg,
  frontend: frontendSvg,
  backend: backendSvg,
  security: securitySvg,
  docs: docsSvg,
  verifier: verifierSvg,
  all: allSvg,
}

/**
 * 只取 `<svg>` 的内部形状：根元素由本组件渲染，viewBox / stroke / 尺寸都归一处管，
 * 免得 8 份文件各写一遍还互相漂移。
 */
function innerSvg(raw: string): string {
  const body = raw.slice(raw.indexOf('>') + 1)
  return body.slice(0, body.lastIndexOf('</svg>'))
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
  const raw = ROLE_SVG[role]

  const classes = [
    'ds-sprite',
    `ds-sprite--${size}`,
    `ds-activity--${activity}`,
    className ?? '',
  ]
    .filter((value) => value.length > 0)
    .join(' ')

  const roleLabel = t(ROLE_KEY[role] ?? 'roles.unknown')
  const activityLabel = t(ACTIVITY_LABEL_KEYS[activity])

  return (
    <span
      className={classes}
      data-role={role}
      data-activity={activity}
      data-presence={offline ? 'offline' : 'online'}
      data-sprite-theme={resolvedTheme}
      style={{
        color: ROLE_COLOR[role] ?? 'currentColor',
        opacity: offline ? 0.45 : undefined,
      }}
      role="img"
      aria-label={`${roleLabel} · ${activityLabel}`}
      title={raw === undefined ? undefined : `${roleLabel} — ${activityLabel}`}
    >
      <svg
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth={1.6}
        strokeLinecap="round"
        strokeLinejoin="round"
        // `theme/tokens.css` 给旧像素精灵钉了 `shape-rendering: crispEdges`；
        // 线性图标要用几何抗锯齿，而 theme/ 不在本卡改动范围，只能内联覆盖。
        style={{ shapeRendering: 'geometricPrecision' }}
        aria-hidden="true"
        focusable="false"
        // 构建期常量（assets/roles/*.svg），不含用户输入。
        dangerouslySetInnerHTML={{ __html: raw === undefined ? '' : innerSvg(raw) }}
      />
      <ActivityOverlay activity={activity} offline={offline} />
    </span>
  )
}
