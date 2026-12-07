import type { CSSProperties, JSX } from 'react'
import type { RoleId } from '@/types/swarm'

export type AvatarStatus = 'idle' | 'working' | 'communicating' | 'waiting' | 'error'

export interface RoleAvatarProps {
  role: RoleId | 'qa' | string
  size?: number
  status?: AvatarStatus
  showStatus?: boolean
  title?: string
  className?: string
}

function normalizeRoleId(role: string): Exclude<RoleId, 'verifier'> | 'qa' {
  switch (role) {
    case 'architect':
    case 'researcher':
    case 'frontend':
    case 'backend':
    case 'security':
    case 'docs':
      return role
    case 'verifier':
    case 'qa':
    default:
      return 'qa'
  }
}

function renderRoleArt(key: ReturnType<typeof normalizeRoleId>): JSX.Element {
  switch (key) {
    case 'architect':
      return (
        <svg className="kv-avatar__svg" viewBox="0 0 64 64" fill="none" aria-hidden="true">
          <rect width="64" height="64" fill="var(--surface)" />
          <path d="M0 16H64M0 48H64M16 0V64M48 0V64" stroke="var(--border-subtle)" strokeWidth="1" />
          <path d="M12 64L16 49L25 46H39L48 49L52 64H12Z" fill="var(--bg)" stroke="var(--border-strong)" strokeWidth="1.4" />
          <path d="M25 46L32 52L39 46" stroke="var(--role-architect)" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
          <path d="M22 15L26 8H30L28 15M42 15L38 8H34L36 15" stroke="var(--role-architect)" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
          <rect x="29.5" y="10" width="5" height="4" rx="1" fill="var(--role-architect)" />
          <path d="M17 21L23 15H41L47 21V37L41 44H23L17 37V21Z" fill="var(--bg-elevated)" stroke="var(--fg)" strokeWidth="1.6" />
          <path d="M21 25H43V33.5L39 36H25L21 33.5V25Z" fill="var(--bg)" stroke="var(--border-strong)" strokeWidth="1.2" />
          <line x1="24.5" y1="30" x2="39.5" y2="30" stroke="var(--role-architect)" strokeWidth="2" strokeLinecap="round" />
          <circle cx="32" cy="30" r="3" fill="var(--role-architect)" />
          <circle cx="32" cy="30" r="1.1" fill="var(--bg)" />
          <path d="M24 39.5H28M36 39.5H40" stroke="var(--muted)" strokeWidth="1.4" strokeLinecap="round" />
        </svg>
      )
    case 'researcher':
      return (
        <svg className="kv-avatar__svg" viewBox="0 0 64 64" fill="none" aria-hidden="true">
          <rect width="64" height="64" fill="var(--surface)" />
          <circle cx="32" cy="32" r="24" stroke="var(--border-subtle)" strokeWidth="1" strokeDasharray="3 3" />
          <path d="M19 20L14 10" stroke="var(--role-researcher)" strokeWidth="1.8" strokeLinecap="round" />
          <circle cx="14" cy="10" r="2.6" fill="var(--role-researcher)" />
          <path d="M14 64L18 50L26 47H38L46 50L50 64H14Z" fill="var(--bg)" stroke="var(--border-strong)" strokeWidth="1.4" />
          <rect x="28" y="51" width="8" height="3" rx="1.5" fill="var(--role-researcher)" />
          <rect x="18" y="16" width="28" height="28" rx="11" fill="var(--bg-elevated)" stroke="var(--fg)" strokeWidth="1.6" />
          <rect x="21" y="23" width="22" height="13" rx="6.5" fill="var(--bg)" stroke="var(--border-strong)" strokeWidth="1.2" />
          <circle cx="26.5" cy="29.5" r="2.2" fill="var(--fg-secondary)" />
          <circle cx="37.5" cy="29.5" r="5.6" fill="var(--bg-elevated)" stroke="var(--role-researcher)" strokeWidth="2" />
          <circle cx="37.5" cy="29.5" r="2.3" fill="var(--role-researcher)" />
          <line x1="29" y1="40" x2="35" y2="40" stroke="var(--muted)" strokeWidth="1.5" strokeLinecap="round" />
        </svg>
      )
    case 'frontend':
      return (
        <svg className="kv-avatar__svg" viewBox="0 0 64 64" fill="none" aria-hidden="true">
          <rect width="64" height="64" fill="var(--surface)" />
          <rect x="8" y="8" width="48" height="48" rx="8" stroke="var(--border-subtle)" strokeWidth="1" />
          <path d="M13 64L17 50L26 47H38L47 50L51 64H13Z" fill="var(--bg)" stroke="var(--border-strong)" strokeWidth="1.4" />
          <path d="M22 16V12H36L40 16" fill="var(--role-frontend)" />
          <rect x="16.5" y="16" width="31" height="28" rx="8" fill="var(--bg-elevated)" stroke="var(--fg)" strokeWidth="1.6" />
          <rect x="20.5" y="21.5" width="23" height="15" rx="4" fill="var(--bg)" stroke="var(--border-strong)" strokeWidth="1.2" />
          <rect x="24.5" y="25.5" width="5" height="6.5" rx="2" fill="var(--role-frontend)" />
          <rect x="34.5" y="25.5" width="5" height="6.5" rx="2" fill="var(--role-frontend)" />
          <line x1="25" y1="39.8" x2="39" y2="39.8" stroke="var(--role-frontend)" strokeWidth="1.6" strokeLinecap="round" />
          <circle cx="44" cy="21" r="1.5" fill="var(--fg)" />
        </svg>
      )
    case 'backend':
      return (
        <svg className="kv-avatar__svg" viewBox="0 0 64 64" fill="none" aria-hidden="true">
          <rect width="64" height="64" fill="var(--surface)" />
          <path d="M12 0V64M52 0V64" stroke="var(--border-subtle)" strokeWidth="1" />
          <path d="M10 64L14 48L24 45H40L50 48L54 64H10Z" fill="var(--bg)" stroke="var(--border-strong)" strokeWidth="1.5" />
          <path d="M22 52H42M24 57H40" stroke="var(--border-strong)" strokeWidth="1.5" strokeLinecap="round" />
          <path d="M25 11V15M32 10V15M39 11V15" stroke="var(--role-backend)" strokeWidth="2.2" strokeLinecap="round" />
          <path d="M17 19L21 15H43L47 19V40L43 44H21L17 40V19Z" fill="var(--bg-elevated)" stroke="var(--fg)" strokeWidth="1.6" />
          <rect x="21" y="22" width="22" height="15" rx="2.5" fill="var(--bg)" stroke="var(--border-strong)" strokeWidth="1.2" />
          <rect x="24.5" y="25" width="10" height="2.4" rx="1" fill="var(--role-backend)" />
          <circle cx="38.5" cy="26.2" r="1.3" fill="var(--fg)" />
          <rect x="24.5" y="29.4" width="15" height="2.4" rx="1" fill="var(--role-backend)" opacity="0.82" />
          <rect x="24.5" y="33.8" width="7" height="2.2" rx="1" fill="var(--fg-secondary)" />
          <circle cx="38.5" cy="34.9" r="1.2" fill="var(--role-backend)" />
        </svg>
      )
    case 'security':
      return (
        <svg className="kv-avatar__svg" viewBox="0 0 64 64" fill="none" aria-hidden="true">
          <rect width="64" height="64" fill="var(--surface)" />
          <path d="M32 6L54 18V46L32 58L10 46V18L32 6Z" stroke="var(--border-subtle)" strokeWidth="1" />
          <path d="M12 64L16 48L24 44L32 49L40 44L48 48L52 64H12Z" fill="var(--bg)" stroke="var(--border-strong)" strokeWidth="1.5" />
          <path d="M32 12L46 19V35L32 45L18 35V19L32 12Z" fill="var(--bg-elevated)" stroke="var(--fg)" strokeWidth="1.6" strokeLinejoin="round" />
          <line x1="32" y1="12" x2="32" y2="21" stroke="var(--role-security)" strokeWidth="2" strokeLinecap="round" />
          <path d="M21 25L32 28.5L43 25V31.5L32 35L21 31.5V25Z" fill="var(--bg)" stroke="var(--border-strong)" strokeWidth="1.2" />
          <path d="M24 28.2L32 31L40 28.2" stroke="var(--role-security)" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
          <rect x="30.2" y="29.2" width="3.6" height="3.6" transform="rotate(45 32 31)" fill="var(--fg)" />
        </svg>
      )
    case 'docs':
      return (
        <svg className="kv-avatar__svg" viewBox="0 0 64 64" fill="none" aria-hidden="true">
          <rect width="64" height="64" fill="var(--surface)" />
          <path d="M10 18H54M10 46H54" stroke="var(--border-subtle)" strokeWidth="1" />
          <path d="M14 64L18 50L26 47H38L46 50L50 64H14Z" fill="var(--bg)" stroke="var(--border-strong)" strokeWidth="1.4" />
          <path d="M27 52H37" stroke="var(--role-docs)" strokeWidth="1.8" strokeLinecap="round" />
          <path d="M18 26C18 18.5 24 14 32 14C40 14 46 18.5 46 26V38C46 41.5 43 44 39.5 44H24.5C21 44 18 41.5 18 38V26Z" fill="var(--bg-elevated)" stroke="var(--fg)" strokeWidth="1.6" />
          <path d="M36 14.5V21L38.5 19.2L41 21V15.8" fill="var(--role-docs)" />
          <circle cx="26" cy="29.5" r="5" fill="var(--bg)" stroke="var(--role-docs)" strokeWidth="1.8" />
          <circle cx="38" cy="29.5" r="5" fill="var(--bg)" stroke="var(--role-docs)" strokeWidth="1.8" />
          <line x1="31" y1="29.5" x2="33" y2="29.5" stroke="var(--role-docs)" strokeWidth="1.8" />
          <circle cx="26" cy="29.5" r="1.8" fill="var(--fg)" />
          <circle cx="38" cy="29.5" r="1.8" fill="var(--fg)" />
          <path d="M27 38.5H37" stroke="var(--muted)" strokeWidth="1.5" strokeLinecap="round" />
        </svg>
      )
    case 'qa':
      return (
        <svg className="kv-avatar__svg" viewBox="0 0 64 64" fill="none" aria-hidden="true">
          <rect width="64" height="64" fill="var(--surface)" />
          <path d="M8 32H15M49 32H56M32 8V14" stroke="var(--border-subtle)" strokeWidth="1.2" />
          <path d="M23 16V11M41 16V11" stroke="var(--role-qa)" strokeWidth="2" strokeLinecap="round" />
          <circle cx="23" cy="10" r="1.8" fill="var(--role-qa)" />
          <circle cx="41" cy="10" r="1.8" fill="var(--role-qa)" />
          <path d="M13 64L17 49L26 46H38L47 49L51 64H13Z" fill="var(--bg)" stroke="var(--border-strong)" strokeWidth="1.4" />
          <rect x="17" y="16" width="30" height="28" rx="6" fill="var(--bg-elevated)" stroke="var(--fg)" strokeWidth="1.6" />
          <rect x="21" y="22.5" width="22" height="13.5" rx="3" fill="var(--bg)" stroke="var(--border-strong)" strokeWidth="1.2" />
          <path d="M25.5 29.5L29.5 33L38.5 25.5" stroke="var(--role-qa)" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" />
          <path d="M23 39.5H27M30 39.5H34M37 39.5H41" stroke="var(--role-qa)" strokeWidth="1.6" strokeLinecap="round" />
        </svg>
      )
  }
}

export function RoleAvatar({
  role,
  size = 36,
  status = 'idle',
  showStatus = true,
  title,
  className = '',
}: RoleAvatarProps): JSX.Element {
  const key = normalizeRoleId(role)
  const style: CSSProperties = { width: size, height: size }
  return (
    <span
      className={`kv-avatar${className ? ` ${className}` : ''}`}
      data-role={key}
      data-status={status}
      style={style}
      title={title}
    >
      {renderRoleArt(key)}
      {showStatus ? <span className="kv-avatar__status" aria-hidden="true" /> : null}
    </span>
  )
}
