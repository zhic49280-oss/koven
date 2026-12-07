import type { JSX, ReactNode } from 'react'

export function KovenAppIcon({ size = 24 }: { size?: number }): JSX.Element {
  return (
    <svg width={size} height={size} viewBox="0 0 40 40" fill="none" aria-hidden="true">
      <rect
        x="1.5"
        y="1.5"
        width="37"
        height="37"
        rx="9"
        fill="var(--surface)"
        stroke="var(--border-strong)"
        strokeWidth="1.5"
      />
      <path
        d="M5.5 11.5L11.5 5.5H34.5V28.5L28.5 34.5H5.5V11.5Z"
        fill="var(--bg)"
        stroke="var(--border)"
        strokeWidth="1"
      />
      <rect x="11.5" y="10.5" width="4" height="19" rx="1" fill="var(--fg)" />
      <path d="M18.2 19.2L26.8 10.5H31.2L22.2 19.6L18.2 19.2Z" fill="var(--fg)" />
      <path d="M18.8 21.2L22.6 19.8L31.4 29.5H26.4L18.8 21.2Z" fill="var(--fg-secondary)" />
      <rect x="17.2" y="18.2" width="4.4" height="4.4" rx="1.1" fill="var(--accent)" />
    </svg>
  )
}

export function KovenLogoLockup({
  size = 22,
  tag,
}: {
  size?: number
  tag?: string
}): JSX.Element {
  return (
    <span className="kv-brand-lockup" style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
      <KovenAppIcon size={size} />
      <span style={{ display: 'inline-flex', alignItems: 'baseline', gap: 6 }}>
        <span
          style={{
            fontFamily: 'var(--font-display)',
            fontWeight: 600,
            fontSize: Math.round(size * 0.64),
            letterSpacing: '-0.02em',
            color: 'var(--fg)',
            lineHeight: 1,
          }}
        >
          Koven
        </span>
        {tag ? (
          <span className="kv-overline" style={{ fontSize: 10, color: 'var(--accent-text)' }}>
            {tag}
          </span>
        ) : null}
      </span>
    </span>
  )
}

export type KvIconName =
  | 'workbench'
  | 'projects'
  | 'team'
  | 'extensions'
  | 'settings'
  | 'command'
  | 'sidebar'
  | 'panel-right'
  | 'plus'
  | 'search'
  | 'fork'
  | 'archive'
  | 'compress'
  | 'prune'
  | 'export'
  | 'link-ref'
  | 'paperclip'
  | 'rename'
  | 'trash'
  | 'git-branch'
  | 'git-merge'
  | 'diff'
  | 'kanban'
  | 'terminal'
  | 'browser'
  | 'tokens'
  | 'check-circle'
  | 'x-circle'
  | 'swarm'
  | 'send'
  | 'play'
  | 'pause'
  | 'stop'
  | 'guide'
  | 'shield-alert'
  | 'message-link'
  | 'gateway'
  | 'pulse'
  | 'key'
  | 'globe'
  | 'desktop'
  | 'folder-open'
  | 'folder-code'
  | 'cube'
  | 'database'
  | 'layers'
  | 'cpu'
  | 'compass'
  | 'file-code'
  | 'file-doc'
  | 'image'
  | 'skill'
  | 'mcp'
  | 'evolution'
  | 'memory'
  | 'bell'
  | 'sun'
  | 'moon'
  | 'languages'
  | 'refresh'
  | 'copy'
  | 'eye'
  | 'eye-off'
  | 'chevron-down'
  | 'check'
  | 'x'
  | 'star'
  | 'alert'
  | 'info'

const ICON_GLYPHS: Record<KvIconName, ReactNode> = {
  workbench: (
    <>
      <rect x="2.5" y="3.5" width="15" height="13" rx="2" />
      <path d="M7.5 3.5v13M10.5 8h4M10.5 11.5h2.5" />
    </>
  ),
  projects: (
    <path d="M2.5 5.5a1.5 1.5 0 0 1 1.5-1.5h4l1.6 2h6.4a1.5 1.5 0 0 1 1.5 1.5v7A1.5 1.5 0 0 1 16 16H4a1.5 1.5 0 0 1-1.5-1.5v-9Z" />
  ),
  team: (
    <>
      <circle cx="10" cy="6.5" r="2.3" />
      <path d="M5.5 15.5c.4-2.4 2.1-3.8 4.5-3.8s4.1 1.4 4.5 3.8" />
      <circle cx="4.5" cy="8.5" r="1.6" />
      <circle cx="15.5" cy="8.5" r="1.6" />
    </>
  ),
  extensions: (
    <>
      <rect x="3" y="3" width="5.5" height="5.5" rx="1.2" />
      <rect x="11.5" y="3" width="5.5" height="5.5" rx="1.2" />
      <rect x="3" y="11.5" width="5.5" height="5.5" rx="1.2" />
      <path d="M14.25 11.5v5.5M11.5 14.25H17" />
    </>
  ),
  settings: (
    <>
      <circle cx="10" cy="10" r="2.6" />
      <path d="M10 2.5v2M10 15.5v2M2.5 10h2M15.5 10h2M4.7 4.7l1.4 1.4M13.9 13.9l1.4 1.4M15.3 4.7l-1.4 1.4M6.1 13.9l-1.4 1.4" />
    </>
  ),
  command: (
    <path d="M7.5 7.5V5.75a1.75 1.75 0 1 0-1.75 1.75h8.5a1.75 1.75 0 1 0-1.75-1.75v8.5a1.75 1.75 0 1 0 1.75-1.75h-8.5a1.75 1.75 0 1 0 1.75 1.75V7.5Z" />
  ),
  sidebar: (
    <>
      <rect x="2.5" y="3.5" width="15" height="13" rx="2" />
      <path d="M7 3.5v13" />
    </>
  ),
  'panel-right': (
    <>
      <rect x="2.5" y="3.5" width="15" height="13" rx="2" />
      <path d="M13 3.5v13" />
    </>
  ),
  plus: <path d="M10 4v12M4 10h12" />,
  search: (
    <>
      <circle cx="9" cy="9" r="5.2" />
      <path d="M13 13l3.8 3.8" />
    </>
  ),
  fork: (
    <>
      <circle cx="6" cy="4.8" r="1.8" />
      <circle cx="14" cy="4.8" r="1.8" />
      <circle cx="10" cy="15.2" r="1.8" />
      <path d="M6 6.6v1.6a2.8 2.8 0 0 0 2.8 2.8H10v2.4M14 6.6v1.6A2.8 2.8 0 0 1 11.2 11H10" />
    </>
  ),
  archive: (
    <>
      <rect x="2.5" y="3.5" width="15" height="3.5" rx="1" />
      <path d="M4 7v8a1.5 1.5 0 0 0 1.5 1.5h9A1.5 1.5 0 0 0 16 15V7M8 10.5h4" />
    </>
  ),
  compress: (
    <path d="M4 4l3.5 3.5M7.5 4.5v3h-3M16 16l-3.5-3.5M12.5 15.5v-3h3M16 4l-3.5 3.5M15.5 7.5h-3v-3M4 16l3.5-3.5M4.5 12.5h3v3" />
  ),
  prune: (
    <>
      <circle cx="6" cy="6" r="2" />
      <circle cx="6" cy="14" r="2" />
      <path d="M7.7 7.2L16 14.5M7.7 12.8L16 5.5" />
    </>
  ),
  export: (
    <>
      <path d="M10 12.5V3.5M6.5 7L10 3.5 13.5 7" />
      <path d="M3.5 12.5v2.5A1.5 1.5 0 0 0 5 16.5h10a1.5 1.5 0 0 0 1.5-1.5v-2.5" />
    </>
  ),
  'link-ref': (
    <>
      <path d="M8.5 11.5l3-3" />
      <path d="M6.8 9.2L5 11a2.8 2.8 0 1 0 4 4l1.8-1.8M13.2 10.8L15 9a2.8 2.8 0 0 0-4-4L9.2 6.8" />
    </>
  ),
  paperclip: (
    <path d="M14.5 9.2l-5.6 5.6a3 3 0 1 1-4.2-4.2l6.4-6.4a2 2 0 1 1 2.8 2.8L7.5 13.4a1 1 0 1 1-1.4-1.4l5.6-5.6" />
  ),
  rename: <path d="M13.5 3.5l3 3-9.2 9.2-3.8.8.8-3.8 9.2-9.2Z" />,
  trash: (
    <path d="M3.5 5.5h13M7.5 5.5V4a1 1 0 0 1 1-1h3a1 1 0 0 1 1 1v1.5M5.5 5.5l.8 10.2a1.3 1.3 0 0 0 1.3 1.3h4.8a1.3 1.3 0 0 0 1.3-1.3l.8-10.2" />
  ),
  'git-branch': (
    <>
      <circle cx="6" cy="4.8" r="1.8" />
      <circle cx="6" cy="15.2" r="1.8" />
      <circle cx="14.5" cy="7.5" r="1.8" />
      <path d="M6 6.6v6.8M14.5 9.3c0 2.5-1.8 3.6-5.5 3.6H6" />
    </>
  ),
  'git-merge': (
    <>
      <circle cx="6" cy="4.8" r="1.8" />
      <circle cx="6" cy="15.2" r="1.8" />
      <circle cx="14.5" cy="13" r="1.8" />
      <path d="M6 6.6v6.8M6 6.8c0 3 2.3 5.2 6.7 5.8" />
    </>
  ),
  diff: (
    <>
      <rect x="3" y="3" width="14" height="14" rx="2" />
      <path d="M10 3v14M5.5 8h2M6.5 7v2M12.5 12h2" />
    </>
  ),
  kanban: (
    <>
      <rect x="2.5" y="3.5" width="4" height="12" rx="1" />
      <rect x="8" y="3.5" width="4" height="8" rx="1" />
      <rect x="13.5" y="3.5" width="4" height="10" rx="1" />
    </>
  ),
  terminal: (
    <>
      <rect x="2.5" y="3.5" width="15" height="13" rx="2" />
      <path d="M6 8l2.5 2L6 12M10.5 12h3.5" />
    </>
  ),
  browser: (
    <>
      <rect x="2.5" y="3.5" width="15" height="13" rx="2" />
      <path d="M2.5 7.2h15M5.2 5.4h.01M7.6 5.4h.01" />
    </>
  ),
  tokens: <path d="M4 15.5V10M8 15.5V6.5M12 15.5V9M16 15.5V4.5" />,
  'check-circle': (
    <>
      <circle cx="10" cy="10" r="7" />
      <path d="M7 10.2l2 2 4-4.2" />
    </>
  ),
  'x-circle': (
    <>
      <circle cx="10" cy="10" r="7" />
      <path d="M7.5 7.5l5 5M12.5 7.5l-5 5" />
    </>
  ),
  swarm: (
    <>
      <circle cx="10" cy="10" r="2.2" />
      <circle cx="4.5" cy="5.5" r="1.6" />
      <circle cx="15.5" cy="5.5" r="1.6" />
      <circle cx="10" cy="16.2" r="1.6" />
      <path d="M6 6.6l2.3 1.9M14 6.6l-2.3 1.9M10 12.2v2.4" />
    </>
  ),
  send: (
    <path d="M16.5 3.5L9.2 10.8M16.5 3.5l-4.6 13-2.7-5.7-5.7-2.7 13-4.6Z" />
  ),
  play: <path d="M6 4.5l9.5 5.5L6 15.5V4.5Z" />,
  pause: (
    <>
      <rect x="5.5" y="4.5" width="3" height="11" rx="0.8" />
      <rect x="11.5" y="4.5" width="3" height="11" rx="0.8" />
    </>
  ),
  stop: <rect x="5" y="5" width="10" height="10" rx="1.6" />,
  guide: (
    <>
      <circle cx="10" cy="10" r="7" />
      <path d="M13.2 6.8l-2 5.2-5.2 2 2-5.2 5.2-2Z" />
    </>
  ),
  'shield-alert': (
    <>
      <path d="M10 2.8l6 2.5v4.5c0 3.7-2.5 6.4-6 7.5-3.5-1.1-6-3.8-6-7.5V5.3l6-2.5Z" />
      <path d="M10 7.2v3.3M10 13.2h.01" />
    </>
  ),
  'message-link': (
    <>
      <path d="M3.5 5.5a1.5 1.5 0 0 1 1.5-1.5h10a1.5 1.5 0 0 1 1.5 1.5v7A1.5 1.5 0 0 1 15 14H8l-3.5 2.5V14H5a1.5 1.5 0 0 1-1.5-1.5v-7Z" />
      <path d="M7 8.5h6M7 11h3.5" />
    </>
  ),
  gateway: (
    <>
      <rect x="3" y="4" width="14" height="4.5" rx="1.2" />
      <rect x="3" y="11.5" width="14" height="4.5" rx="1.2" />
      <circle cx="6" cy="6.25" r="0.7" fill="currentColor" />
      <circle cx="6" cy="13.75" r="0.7" fill="currentColor" />
      <path d="M12.5 6.25h2M12.5 13.75h2" />
    </>
  ),
  pulse: <path d="M2.5 10h3l2-5 3 10 2-5h5" />,
  key: (
    <>
      <circle cx="6.8" cy="10" r="3.2" />
      <path d="M10 10h7.2M14.5 10v2.5M17 10v1.8" />
    </>
  ),
  globe: (
    <>
      <circle cx="10" cy="10" r="7" />
      <path d="M3 10h14M10 3a10.5 10.5 0 0 1 0 14M10 3a10.5 10.5 0 0 0 0 14" />
    </>
  ),
  desktop: (
    <>
      <rect x="2.5" y="3.5" width="15" height="10.5" rx="1.6" />
      <path d="M7 16.5h6M10 14v2.5" />
    </>
  ),
  'folder-open': (
    <>
      <path d="M2.5 6a1.5 1.5 0 0 1 1.5-1.5h3.5l1.5 1.8h6.5a1.2 1.2 0 0 1 1.2 1.2V9H4.8L3 15.2A1.3 1.3 0 0 1 2.5 14V6Z" />
      <path d="M3.2 15.5l1.7-6.5h12.6l-1.7 6.5H3.2Z" />
    </>
  ),
  'folder-code': (
    <>
      <path d="M2.5 5.5a1.5 1.5 0 0 1 1.5-1.5h4l1.6 2h6.4a1.5 1.5 0 0 1 1.5 1.5v7A1.5 1.5 0 0 1 16 16H4a1.5 1.5 0 0 1-1.5-1.5v-9Z" />
      <path d="M8.5 10.2l-1.5 1.3 1.5 1.3M11.5 10.2l1.5 1.3-1.5 1.3" />
    </>
  ),
  cube: (
    <>
      <path d="M10 2.8l6.2 3.5v7.4L10 17.2l-6.2-3.5V6.3L10 2.8Z" />
      <path d="M3.8 6.3L10 10l6.2-3.7M10 10v7.2" />
    </>
  ),
  database: (
    <>
      <ellipse cx="10" cy="5.2" rx="6" ry="2.2" />
      <path d="M4 5.2v9.6c0 1.2 2.7 2.2 6 2.2s6-1 6-2.2V5.2M4 10c0 1.2 2.7 2.2 6 2.2s6-1 6-2.2" />
    </>
  ),
  layers: (
    <>
      <path d="M10 3.2L3 7l7 3.8L17 7l-7-3.8Z" />
      <path d="M3 10.5l7 3.8 7-3.8M3 13.8l7 3.5 7-3.5" />
    </>
  ),
  cpu: (
    <>
      <rect x="5.5" y="5.5" width="9" height="9" rx="1.5" />
      <path d="M8 2.8v2.7M12 2.8v2.7M8 14.5v2.7M12 14.5v2.7M2.8 8h2.7M2.8 12h2.7M14.5 8h2.7M14.5 12h2.7" />
    </>
  ),
  compass: (
    <>
      <circle cx="10" cy="10" r="7" />
      <path d="M12.8 7.2l-1.7 4.5-4.5 1.7 1.7-4.5 4.5-1.7Z" />
    </>
  ),
  'file-code': (
    <>
      <path d="M5 2.8h6.5L15 6.3v10.9H5V2.8Z" />
      <path d="M11.5 2.8v3.5H15M8.2 10.8L6.8 12l1.4 1.2M11.8 10.8l1.4 1.2-1.4 1.2" />
    </>
  ),
  'file-doc': (
    <>
      <path d="M5 2.8h6.5L15 6.3v10.9H5V2.8Z" />
      <path d="M11.5 2.8v3.5H15M7.5 10h5M7.5 13h3.5" />
    </>
  ),
  image: (
    <>
      <rect x="3" y="3.5" width="14" height="13" rx="2" />
      <circle cx="7.2" cy="7.5" r="1.2" />
      <path d="M17 13l-3.8-3.5L7.5 15" />
    </>
  ),
  skill: <path d="M11 2.5L4.5 11h5l-1 6.5L15.5 9h-5l.5-6.5Z" />,
  mcp: (
    <>
      <path d="M6 6.5v7M14 6.5v7M6 10h8" />
      <circle cx="6" cy="5" r="1.5" />
      <circle cx="14" cy="5" r="1.5" />
      <circle cx="6" cy="15" r="1.5" />
      <circle cx="14" cy="15" r="1.5" />
    </>
  ),
  evolution: (
    <>
      <path d="M4.5 14.5c2-4.5 4.5-7.5 10.5-9.5" />
      <path d="M11.5 4.5H15V8" />
      <circle cx="5" cy="14.5" r="1.5" />
    </>
  ),
  memory: (
    <path d="M4 5.5A2.5 2.5 0 0 1 6.5 3H10v14H6.5A2.5 2.5 0 0 1 4 14.5v-9ZM16 5.5A2.5 2.5 0 0 0 13.5 3H10v14h3.5a2.5 2.5 0 0 0 2.5-2.5v-9Z" />
  ),
  bell: (
    <path d="M15 13.5H5c1-1.2 1.3-2.6 1.3-4.5a3.7 3.7 0 0 1 7.4 0c0 1.9.3 3.3 1.3 4.5ZM8.5 16a1.6 1.6 0 0 0 3 0" />
  ),
  sun: (
    <>
      <circle cx="10" cy="10" r="3.2" />
      <path d="M10 2.5v1.8M10 15.7v1.8M2.5 10h1.8M15.7 10h1.8M4.7 4.7l1.3 1.3M14 14l1.3 1.3M15.3 4.7L14 6M6 14l-1.3 1.3" />
    </>
  ),
  moon: <path d="M15.5 12.2A5.8 5.8 0 0 1 7.8 4.5a6.2 6.2 0 1 0 7.7 7.7Z" />,
  languages: (
    <path d="M3.5 5.5h8M7.5 3.5v2M9.5 5.5c-.6 3-2.5 5.5-5.5 7M5.5 8c1 1.6 2.5 3 4.3 3.8M11 16.5l2.5-7 2.5 7M11.8 14.2h3.4" />
  ),
  refresh: (
    <>
      <path d="M15.8 9.2A5.8 5.8 0 1 0 14.5 14" />
      <path d="M16 4.8v4.5h-4.5" />
    </>
  ),
  copy: (
    <>
      <rect x="7" y="7" width="9.5" height="9.5" rx="1.6" />
      <path d="M13 7V5a1.5 1.5 0 0 0-1.5-1.5H5A1.5 1.5 0 0 0 3.5 5v6.5A1.5 1.5 0 0 0 5 13h2" />
    </>
  ),
  eye: (
    <>
      <path d="M2.5 10s2.8-5 7.5-5 7.5 5 7.5 5-2.8 5-7.5 5-7.5-5-7.5-5Z" />
      <circle cx="10" cy="10" r="2.2" />
    </>
  ),
  'eye-off': (
    <>
      <path d="M3 3l14 14M8.5 8.5a2.2 2.2 0 0 0 3 3M5.6 5.9C3.9 7.1 2.5 10 2.5 10s2.8 5 7.5 5c1.5 0 2.8-.5 4-1.2M10 5c4.7 0 7.5 5 7.5 5a13 13 0 0 1-1.9 2.6" />
    </>
  ),
  'chevron-down': <path d="M5.5 7.8L10 12.2l4.5-4.4" />,
  check: <path d="M4.5 10.5l3.5 3.5 7.5-8" />,
  x: <path d="M5.5 5.5l9 9M14.5 5.5l-9 9" />,
  star: (
    <path d="M10 3.2l2.1 4.3 4.7.7-3.4 3.3.8 4.7-4.2-2.2-4.2 2.2.8-4.7-3.4-3.3 4.7-.7L10 3.2Z" />
  ),
  alert: (
    <>
      <path d="M10 3.2L17.2 16H2.8L10 3.2Z" />
      <path d="M10 8v3.5M10 13.8h.01" />
    </>
  ),
  info: (
    <>
      <circle cx="10" cy="10" r="7" />
      <path d="M10 9.2v4.2M10 6.8h.01" />
    </>
  ),
}

export function KvIcon({
  name,
  size = 16,
  className = '',
}: {
  name: KvIconName
  size?: number
  className?: string
}): JSX.Element {
  return (
    <svg
      className={className || undefined}
      width={size}
      height={size}
      viewBox="0 0 20 20"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.65"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {ICON_GLYPHS[name]}
    </svg>
  )
}
