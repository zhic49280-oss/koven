/**
 * Shared icon resolution for the settings pages (tools + extensions).
 *
 * One rule, two consumers:
 * - a real brand image when the repository ships one (`assets/tools` first,
 *   then `assets/providers`, both keyed by the backend catalog id);
 * - otherwise a category/source glyph from `assets/capabilities` (24×24,
 *   currentColor, inlined so it follows the theme);
 * - never a first-letter / CJK monogram block.
 *
 * The extension page and the tools page used to grow two different fallbacks;
 * keeping the chain here makes "no logo" a normal state instead of a defect.
 */

import { providerLogoSrc } from './providerIcons'

const TOOL_ICON_FILES = import.meta.glob('../../assets/tools/*.{png,ico}', {
  eager: true,
  query: '?url',
  import: 'default',
}) as Record<string, string>

const TOOL_ICON_SRC: Record<string, string> = {}
for (const [path, url] of Object.entries(TOOL_ICON_FILES)) {
  const file = path.split('/').pop() ?? ''
  TOOL_ICON_SRC[file.replace(/\.[a-z0-9]+$/i, '')] = url
}

/** Image shipped in `assets/tools` for this id; undefined means "try providers". */
export function toolLogoSrc(id: string): string | undefined {
  return TOOL_ICON_SRC[id]
}

/**
 * Tool id → provider brand id for entries that share another product's logo
 * (`openai-image` → `openai`). The provider catalog owns the alias table, so
 * this map only covers tool-only entry names.
 */
const TOOL_LOGO_ID: Record<string, string> = {
  'openai-image': 'openai',
  'gemini-image': 'gemini',
  'google-image-sub': 'gemini',
  'codex-image': 'openai',
  'hermes-image': 'nous',
}

export function toolLogoId(idOrItem: string | { id: string }): string {
  const id = typeof idOrItem === 'string' ? idOrItem : idOrItem.id
  return TOOL_LOGO_ID[id] ?? id
}

/** Full brand chain: `assets/tools/<id>` → `assets/providers/<id or alias>`. */
export function brandLogoSrc(id: string): string | undefined {
  return toolLogoSrc(id) ?? providerLogoSrc(toolLogoId(id))
}

const CAPABILITY_ICON_FILES = import.meta.glob('../../assets/capabilities/*.svg', {
  eager: true,
  query: '?raw',
  import: 'default',
}) as Record<string, string>

const CAPABILITY_SVG: Record<string, string> = {}
for (const [path, svg] of Object.entries(CAPABILITY_ICON_FILES)) {
  const file = path.split('/').pop() ?? ''
  CAPABILITY_SVG[file.replace(/\.svg$/i, '')] = svg
}

/** Linear glyphs bundled under `assets/capabilities`. */
export type CapabilityIconName =
  | 'files'
  | 'terminal'
  | 'search'
  | 'web_extract'
  | 'browser'
  | 'computer_use'
  | 'extension'

/** Where a skill / plugin came from; the glyph says source, the row says name. */
export type SourceIconName = 'source-builtin' | 'source-market' | 'source-local' | 'source-team'

export type ExtensionIconName = CapabilityIconName | SourceIconName

/** Raw inline SVG so `currentColor` follows the surrounding theme. */
export function iconSvg(name: ExtensionIconName): string {
  return CAPABILITY_SVG[name] ?? CAPABILITY_SVG.extension ?? ''
}

export type ExtensionIcon =
  | { kind: 'logo'; src: string }
  | { kind: 'svg'; name: ExtensionIconName }

const BUILTIN_ICON: Record<string, CapabilityIconName> = {
  files: 'files',
  terminal: 'terminal',
  search: 'search',
  web_extract: 'web_extract',
  browser: 'browser',
  computer_use: 'computer_use',
}

/** Built-in capability id → functional glyph (never a brand image). */
export function builtinIcon(id: string): ExtensionIcon {
  return { kind: 'svg', name: BUILTIN_ICON[id] ?? 'extension' }
}

/** MCP catalog category → fallback glyph when no brand image exists. */
const MCP_CATEGORY_ICON: Record<string, CapabilityIconName> = {
  files: 'files',
  filesystem: 'files',
  database: 'files',
  web: 'web_extract',
  fetch: 'web_extract',
  browser: 'browser',
  search: 'search',
  vcs: 'terminal',
  code: 'terminal',
  terminal: 'terminal',
  'computer-use': 'computer_use',
  computer: 'computer_use',
  desktop: 'computer_use',
  builtin: 'extension',
}

/** Brand image first, then the catalog category glyph. */
export function mcpIcon(id: string, category: string): ExtensionIcon {
  const logo = brandLogoSrc(id)
  if (logo !== undefined) {
    return { kind: 'logo', src: logo }
  }
  return { kind: 'svg', name: MCP_CATEGORY_ICON[category] ?? 'extension' }
}

/** Skills show their source, not a guessed product logo. */
export function skillIcon(source: string, id: string): ExtensionIcon {
  const normalized = source.trim().toLowerCase()
  if (normalized === 'builtin' || id.startsWith('builtin/')) {
    return { kind: 'svg', name: 'source-builtin' }
  }
  if (normalized === 'plugin' || id.startsWith('plugin/')) {
    return { kind: 'svg', name: 'source-market' }
  }
  if (normalized === 'team') {
    return { kind: 'svg', name: 'source-team' }
  }
  return { kind: 'svg', name: 'source-local' }
}

/** Plugins are installed from a local folder or zip, so they carry the local source glyph. */
export function pluginIcon(): ExtensionIcon {
  return { kind: 'svg', name: 'source-local' }
}
