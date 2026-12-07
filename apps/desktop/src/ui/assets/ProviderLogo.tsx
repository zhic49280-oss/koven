import type { JSX } from 'react'
import { brandLogoSrc } from '@/lib/settings/toolIcons'
import { providerMonogram } from '@/lib/settings/providerIcons'

export type ProviderPlateSize = 'sm' | 'md' | 'lg'
export type ProviderPlateTone = 'default' | 'light-plate' | 'mono'

export interface ProviderLogoProps {
  id: string
  name: string
  size?: ProviderPlateSize
  tone?: ProviderPlateTone
  className?: string
}

const LIGHT_PLATE_IDS = new Set([
  'anthropic',
  'openai',
  'codex',
  'github',
  'openrouter',
  'groq',
  'together',
  'fireworks',
  'vercel',
  'xai',
  'grok',
  'ollama',
  'lmstudio',
])

export function ProviderLogo({
  id,
  name,
  size = 'md',
  tone,
  className = '',
}: ProviderLogoProps): JSX.Element {
  const src = brandLogoSrc(id)
  const mono = src === undefined ? providerMonogram(id) : undefined
  const resolvedTone =
    tone ?? (LIGHT_PLATE_IDS.has(id.toLowerCase()) ? 'light-plate' : 'default')

  const sizeClass =
    size === 'sm'
      ? ' kv-vendor-plate--sm'
      : size === 'lg'
        ? ' kv-vendor-plate--lg'
        : ''
  const toneClass =
    resolvedTone === 'light-plate'
      ? ' kv-vendor-plate--light-plate'
      : resolvedTone === 'mono'
        ? ' kv-vendor-plate--mono'
        : ''

  if (src !== undefined) {
    return (
      <span
        className={`kv-vendor-plate${sizeClass}${toneClass}${className ? ` ${className}` : ''}`}
        title={name}
      >
        <img
          src={src}
          alt=""
          loading="lazy"
          style={{ width: '68%', height: '68%', objectFit: 'contain', display: 'block' }}
        />
      </span>
    )
  }

  return (
    <span
      className={`kv-vendor-plate${sizeClass}${className ? ` ${className}` : ''}`}
      title={name}
      aria-hidden="true"
      style={{
        fontFamily: 'var(--font-mono)',
        fontSize: size === 'sm' ? 9 : size === 'lg' ? 12 : 10,
        fontWeight: 700,
      }}
    >
      {mono?.text ?? name.slice(0, 2).toUpperCase()}
    </span>
  )
}
