/**
 * Koven Portrait（UI 重写 W0）：docs/ui-redesign/assets/koven-portraits.js 的
 * 8 枚拟人半身像，内联成 React SVG（不注入 HTML 字符串）。
 *
 * - 形状写死在这份组件里，颜色只走 `.kv-pt__*` 类 → `--pt-*`（tokens.css）；
 * - 角色色相按 `data-role` 注入 `--pt-accent`，同一形态可配任意角色色；
 * - 24 / 40 / 64 三档只是容器尺寸：矢量图按比例缩放，五官仍可辨；
 * - `activity` / `offline` 只决定状态标记，不编造「在线」等未探测状态；
 * - 可访问名 = 角色名 + 活动名（i18n），装饰图形 aria-hidden。
 */

import type { JSX } from 'react'
import { useT } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import type { ActivityKind, RoleId } from '@/types/swarm'
import './sprites.css'

export type PortraitVariant =
  | 'architect'
  | 'researcher'
  | 'frontend'
  | 'backend'
  | 'security'
  | 'docs'
  | 'verifier'
  | 'neutral'

export interface PortraitProps {
  /** 7 个 RoleId 之一；`all` / 未知值落到中性形态。 */
  role: RoleId | string
  /** 容器边长（px）；常用 24 / 40 / 64。 */
  size?: number
  /** 后端 `payload.activity_kind`；缺省 idle（不画活动点）。 */
  activity?: ActivityKind
  /** `members[].presence === 'offline'`：降透明并去色。 */
  offline?: boolean
  /** 强制变暗（例如非当前会话的成员）。 */
  dim?: boolean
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

const VARIANTS: ReadonlySet<string> = new Set<PortraitVariant>([
  'architect',
  'researcher',
  'frontend',
  'backend',
  'security',
  'docs',
  'verifier',
  'neutral',
])

function variantOf(role: string): PortraitVariant {
  if (VARIANTS.has(role)) return role as PortraitVariant
  return 'neutral'
}

/** 肩线 / 颈 / 衣领：8 个形态共用（构造与设计稿一致）。 */
function Bust(): JSX.Element {
  return (
    <>
      <path className="kv-pt__skin" d="M41 56h14v11.5c0 5-14 5-14 0Z" />
      <path className="kv-pt__garment" d="M10 96c3-19 16-29 38-29s35 10 38 29Z" />
      <path
        className="kv-pt__garment-2"
        d="M38 68 48 79l10-11c6 2 10 6 12 11l-8 3-14 4-14-4-8-3c2-5 6-9 12-11Z"
      />
      <path
        className="kv-pt__accent-stroke"
        strokeWidth={1.6}
        opacity=".55"
        d="M38 68 48 79l10-11"
      />
    </>
  )
}

/** 耳 / 脸 / 眉 / 眼 / 嘴：肤色与瞳孔都取角色变量。 */
function Face(): JSX.Element {
  return (
    <>
      <circle className="kv-pt__shade" cx="32.6" cy="43" r="3.3" />
      <circle className="kv-pt__shade" cx="63.4" cy="43" r="3.3" />
      <ellipse className="kv-pt__skin" cx="48" cy="42" rx="15.6" ry="17.6" />
      <g className="kv-pt__brow" strokeWidth={1.7}>
        <path d="M37.6 36.4h5.2M53.2 36.4h5.2" />
        <path d="M48 42.6v4.6" />
        <path d="M43.6 51.6q4.4 2.6 8.8 0" />
      </g>
      <g className="kv-pt__ink">
        <circle cx="41" cy="43.2" r="1.85" />
        <circle cx="55" cy="43.2" r="1.85" />
      </g>
      <path className="kv-pt__mouth" strokeWidth={1.6} d="M41 57.5c4.5 1.4 9.5 1.4 14 0" />
    </>
  )
}

/** 8 个形态：只换发/头饰/眼镜/领口，脸与肩线共用。 */
const ART: Record<PortraitVariant, JSX.Element> = {
  architect: (
    <>
      <Bust />
      <Face />
      <circle className="kv-pt__hair" cx="48" cy="16.4" r="5.6" />
      <path
        className="kv-pt__hair"
        d="M32 44c-2-16 6-25.6 16-25.6S66 28 64 44c-1.6-6.6-5-10.4-9-11.4-3.6 2.4-12 2.4-15.6 0-4 1-6.6 5.4-7.4 11.4Z"
      />
      <path className="kv-pt__accent" opacity=".18" d="M38 68h20l-4 4H42Z" />
      <path
        className="kv-pt__accent-stroke"
        strokeWidth={1.5}
        opacity=".4"
        d="M62.8 30c1.4 13-2 23-8.8 28"
      />
    </>
  ),
  researcher: (
    <>
      <Bust />
      <path
        className="kv-pt__hair"
        d="M24 74c-4-31 8-45 24-45s28 14 24 45l-9-6c3-20-4-30-15-30s-18 10-15 30Z"
      />
      <path
        className="kv-pt__accent-stroke"
        strokeWidth={1.4}
        opacity=".35"
        d="M24 74c-4-31 8-45 24-45s28 14 24 45"
      />
      <Face />
      <path
        className="kv-pt__hair-2"
        d="M34 33c2-8 7-12 14-12s12 4 14 12c-4-2.4-8-3.4-14-3.4S38 30.6 34 33Z"
      />
      <path
        className="kv-pt__line"
        strokeWidth={3.4}
        d="M30 44c0-15 7.5-23 18-23s18 8 18 23"
      />
      <rect className="kv-pt__line-fill" x="26" y="40" width="6" height="10" rx="3" />
      <rect className="kv-pt__line-fill" x="64" y="40" width="6" height="10" rx="3" />
      <circle className="kv-pt__accent" cx="29" cy="45" r="1.4" />
    </>
  ),
  frontend: (
    <>
      <Bust />
      <Face />
      <path className="kv-pt__hair" d="M30 37c0-12 8-19 18-19s18 7 18 18l-1 5H31Z" />
      <path
        className="kv-pt__hair-2"
        d="M27 39.5h42c2.4 0 3 2.2.8 3.2-4 1.8-38 2-40-.2-1.2-1.2-2-2-2.8-3Z"
      />
      <rect className="kv-pt__accent" opacity=".85" x="44" y="24" width="8" height="4" rx="2" />
      <path
        className="kv-pt__line"
        strokeWidth={3.6}
        d="M29 43c0-16 8-24 19-24s19 8 19 24"
      />
      <rect className="kv-pt__line-fill" x="25" y="41" width="7" height="11" rx="3.4" />
      <rect className="kv-pt__line-fill" x="64" y="41" width="7" height="11" rx="3.4" />
      <circle className="kv-pt__accent" cx="28.5" cy="46.5" r="1.5" />
    </>
  ),
  backend: (
    <>
      <Bust />
      <Face />
      <path
        className="kv-pt__hair"
        d="M32.4 40c0-13 7-21 15.6-21S63.6 27 63.6 40c-2.6-6-5.6-9.6-8.6-10.6-4 2-10 2-14 0-3 1-6 4.6-8.6 10.6Z"
      />
      <path
        className="kv-pt__hair"
        opacity=".4"
        d="M35 45c-1 12 4 19 13 19s14-7 13-19c-1 9-6 13-13 13s-12-4-13-13Z"
      />
      <path className="kv-pt__garment-3" d="M33 68h30v6l-15 6-15-6Z" />
      <circle className="kv-pt__accent" cx="63" cy="44" r="1.6" />
    </>
  ),
  security: (
    <>
      <Bust />
      <Face />
      <path
        className="kv-pt__hair"
        d="M32.4 40c0-13 7-21 15.6-21S63.6 27 63.6 40c-3-5-6-7.6-9-8.2-4 1.6-10 1.6-14 0-3 .6-6 3.2-8.2 8.2Z"
      />
      <g className="kv-pt__accent-wash" strokeWidth={1.5}>
        <rect x="35.5" y="26" width="10.5" height="7" rx="2.6" />
        <rect x="50" y="26" width="10.5" height="7" rx="2.6" />
        <path d="M46 29.5h4" />
      </g>
      <path className="kv-pt__garment-3" d="M33 67h30v7l-15 7-15-7Z" />
      <path className="kv-pt__accent-stroke" strokeWidth={1.4} opacity=".6" d="M33 67h30" />
    </>
  ),
  docs: (
    <>
      <Bust />
      <Face />
      <circle className="kv-pt__hair" cx="64" cy="22" r="5" />
      <path
        className="kv-pt__hair"
        d="M32 43c-1-15 7-23 16-23s16 8 16 23c-2-7.4-6-10.6-9-11.6-4 2-11 2-15 0-4 1-7 4.2-8 11.6Z"
      />
      <g className="kv-pt__glass" strokeWidth={1.5}>
        <circle cx="41" cy="43" r="5.6" />
        <circle cx="55" cy="43" r="5.6" />
        <path d="M46.6 43h2.8" />
      </g>
      <path className="kv-pt__accent" opacity=".3" d="M34 68h28l-3 11H37Z" />
    </>
  ),
  verifier: (
    <>
      <Bust />
      <Face />
      <path
        className="kv-pt__hair"
        d="M33 38c1-12 8-19 15.6-19S63 26 63 38c-2-4-5-6.4-7-7.4-5 1.4-11 1.4-16 0-3 1-5 3.4-7 7.4Z"
      />
      <path className="kv-pt__hair" d="M31.6 42c.2-5 .8-8 1.8-10.4V42Z" />
      <g className="kv-pt__glass-2" strokeWidth={1.4}>
        <path d="M36.6 37.8 44 36.4M59.4 37.8 52 36.4" />
      </g>
      <path
        className="kv-pt__accent-stroke"
        strokeWidth={1.8}
        d="M62 44c3.4.4 4.6 3.6 3.4 7"
      />
      <circle className="kv-pt__accent" cx="65.6" cy="52.4" r="2" />
      <path className="kv-pt__garment-3" d="M33 68h30v5l-15 7-15-7Z" />
    </>
  ),
  neutral: (
    <>
      <Bust />
      <path
        className="kv-pt__hair"
        d="M27 66c-2-29 8-41 21-41s23 12 21 41l-8-4c2-19-4-27-13-27s-15 8-13 27Z"
      />
      <ellipse className="kv-pt__skin" cx="48" cy="42" rx="15.6" ry="17.6" />
      <rect
        className="kv-pt__accent"
        opacity=".62"
        x="35"
        y="38.4"
        width="26"
        height="7.4"
        rx="3.7"
      />
      <path className="kv-pt__mouth" strokeWidth={1.7} d="M43.6 51.6q4.4 2.6 8.8 0" />
    </>
  ),
}

export default function Portrait({
  role,
  size = 40,
  activity = 'idle',
  offline = false,
  dim = false,
  className,
}: PortraitProps): JSX.Element {
  const t = useT()
  const variant = variantOf(role)
  const roleKey = ROLE_KEY[role]
  const roleLabel = t(roleKey ?? 'roles.unknown')
  const activityLabel = t(ACTIVITY_LABEL_KEYS[activity])
  const label = `${roleLabel} · ${activityLabel}`

  const classes = ['kv-pt', dim ? 'is-dim' : '', className ?? '']
    .filter((value) => value.length > 0)
    .join(' ')

  return (
    <span
      className={classes}
      data-role={role}
      data-variant={variant}
      data-size={size}
      data-activity={activity}
      data-presence={offline ? 'offline' : 'online'}
      style={{ width: size, height: size }}
      role="img"
      aria-label={label}
      title={label}
    >
      <svg viewBox="0 0 96 96" aria-hidden="true" focusable="false">
        {ART[variant]}
      </svg>
      {offline || activity === 'idle' ? null : (
        <span className="kv-pt__activity" aria-hidden="true" />
      )}
    </span>
  )
}
