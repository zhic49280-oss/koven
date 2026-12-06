/**
 * The 14 navigation icons of the settings screen.
 *
 * Paths are copied verbatim from `docs/ui-redesign/koven-settings.html` (`I` map,
 * 16×16, stroke 1.4). They are data, not JSX children, so the copy gate does not
 * see them as text nodes.
 */

import type { JSX } from 'react'

export type SettingsIconName =
  | 'general'
  | 'gateway'
  | 'models'
  | 'account'
  | 'chat'
  | 'shield'
  | 'memory'
  | 'roles'
  | 'terminal'
  | 'delegate'
  | 'search'
  | 'tools'
  | 'extensions'
  | 'about'

const PATHS: Record<SettingsIconName, string> = {
  general:
    '<path d="M3 5h10M3 11h10"/><circle cx="6" cy="5" r="1.8"/><circle cx="11" cy="11" r="1.8"/>',
  gateway: '<path d="M5.5 3v4M10.5 3v4M3.5 7h9v2a4.5 4.5 0 0 1-9 0z"/><path d="M8 13.5v1"/>',
  models:
    '<rect x="4.5" y="4.5" width="7" height="7" rx="1.5"/><path d="M6.5 1.8v2.7M9.5 1.8v2.7M6.5 11.5v2.7M9.5 11.5v2.7M1.8 6.5h2.7M1.8 9.5h2.7M11.5 6.5h2.7M11.5 9.5h2.7"/>',
  account:
    '<circle cx="8" cy="5.6" r="2.6"/><path d="M3 13.4c.6-2.4 2.6-3.6 5-3.6s4.4 1.2 5 3.6"/>',
  chat: '<path d="M2.5 3.5h11v7h-6l-3 2.5v-2.5h-2z"/>',
  shield: '<path d="M8 2 3 3.8v4.4c0 3 2.2 5.2 5 6 2.8-.8 5-3 5-6V3.8z"/>',
  memory:
    '<path d="M8 2.5c1.8 0 2.8.9 2.8 2.1 1.3.3 2 1.2 2 2.4 0 .8-.3 1.5-.9 1.9.6.4.9 1.1.9 1.9 0 1.5-1.1 2.3-2.8 2.4-.3.9-1 1.4-2 1.4"/><path d="M8 2.5c-1.8 0-2.8.9-2.8 2.1-1.3.3-2 1.2-2 2.4 0 .8.3 1.5.9 1.9-.6.4-.9 1.1-.9 1.9 0 1.5 1.1 2.3 2.8 2.4.3.9 1 1.4 2 1.4M8 2.5v11.7"/>',
  roles:
    '<circle cx="5.6" cy="5.4" r="2.2"/><circle cx="11" cy="6.2" r="1.7"/><path d="M1.8 13.4c.4-2.2 1.9-3.3 3.8-3.3s3.4 1.1 3.8 3.3M9.4 10.2c1.7 0 3 .8 3.5 2.6"/>',
  terminal:
    '<rect x="2" y="3" width="12" height="10" rx="2"/><path d="m4.8 6.6 2 1.9-2 1.9M8.6 10.4h3"/>',
  delegate:
    '<circle cx="8" cy="4.4" r="2.1"/><path d="M3.4 13.6c.4-2.4 2.2-3.6 4.6-3.6s4.2 1.2 4.6 3.6"/><path d="M12 7.2l2 2-2 2"/>',
  search: '<circle cx="7" cy="7" r="4.2"/><path d="m10.2 10.2 3 3"/>',
  tools:
    '<path d="M9.8 2.4a3.2 3.2 0 0 0-3.4 4.9l-4 4 1.6 1.6 4-4a3.2 3.2 0 0 0 4.9-3.4l-2 2-1.6-1.6z"/>',
  extensions:
    '<path d="M6 2.5h4v2.2a1.6 1.6 0 0 0 2.7 1.1l.6-.5 2 3.3-.6.5a1.6 1.6 0 0 0 .6 2.8l.7.2v3H12l-.2-.7a1.6 1.6 0 0 0-2.8-.6l-.5.6-2.6-1.5"/><path d="M2.5 6.5h3v3h-3z"/>',
  about: '<circle cx="8" cy="8" r="6"/><path d="M8 7.2v4M8 4.8v.4"/>',
}

export function iconMarkup(name: SettingsIconName): string {
  return PATHS[name] ?? PATHS.general
}

export default function SettingsIcon({ name }: { name: SettingsIconName }): JSX.Element {
  return (
    <svg
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.4"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      dangerouslySetInnerHTML={{ __html: iconMarkup(name) }}
    />
  )
}
