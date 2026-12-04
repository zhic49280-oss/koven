/**
 * Settings → General → Appearance (BACKLOG B-A7).
 *
 * SSR-only component tests (the project has no jsdom): each of the three
 * preferences must render exactly one checked radio with its own label, the
 * removed "coming soon" badge must be gone, and GeneralTab must read the
 * current preference from the shared theme store.
 */

import { afterEach, describe, expect, it } from 'vitest'
import { renderMarkup } from '@/test/render'
import { themeStore } from '@/stores/themeStore'
import type { ThemePreference } from '@/theme/themeMode'
import { APPEARANCE_OPTIONS, AppearanceSection, GeneralTab } from './GeneralTab'

afterEach(() => {
  // Each test starts from the default state so SSR snapshots stay independent.
  themeStore.setPreference('system')
})

function checkedOption(html: string): string[] {
  return [...html.matchAll(/aria-checked="true" data-theme-choice="([a-z]+)"/g)].map(
    (match) => match[1]
  )
}

describe('AppearanceSection', () => {
  it('renders the three states in a radiogroup with a stable order', () => {
    const html = renderMarkup(
      <AppearanceSection preference="system" onChange={() => undefined} />
    )
    expect(html).toContain('role="radiogroup"')
    expect(APPEARANCE_OPTIONS.map((option) => option.value)).toEqual(['system', 'light', 'dark'])
    for (const option of APPEARANCE_OPTIONS) {
      expect(html).toContain(`data-theme-choice="${option.value}"`)
    }
    expect(html).toContain('跟随系统')
    expect(html).toContain('浅色')
    expect(html).toContain('深色')
    expect(checkedOption(html)).toEqual(['system'])
  })

  it('checks exactly the selected option for light and dark', () => {
    const preferences: ThemePreference[] = ['light', 'dark']
    for (const preference of preferences) {
      const html = renderMarkup(
        <AppearanceSection preference={preference} onChange={() => undefined} />
      )
      expect(checkedOption(html)).toEqual([preference])
      expect((html.match(/aria-checked="true"/g) ?? []).length).toBe(1)
    }
  })

  it('localizes labels in English', () => {
    const html = renderMarkup(
      <AppearanceSection preference="dark" onChange={() => undefined} />,
      'en-US'
    )
    expect(html).toContain('System')
    expect(html).toContain('Light')
    expect(html).toContain('Dark')
    expect(checkedOption(html)).toEqual(['dark'])
  })
})

describe('GeneralTab appearance wiring', () => {
  it('replaces the "coming soon" badge with the real three-state control', () => {
    const html = renderMarkup(<GeneralTab />)
    expect(html).not.toContain('即将开放')
    expect(html).not.toContain('data-cfg-soon')
    expect(html).toContain('data-settings-appearance')
    expect(html).toContain('data-theme-choices')
  })

  it('reflects the preference held by the theme store', () => {
    themeStore.setPreference('dark')
    const html = renderMarkup(<GeneralTab />)
    expect(checkedOption(html)).toEqual(['dark'])

    themeStore.setPreference('light')
    const lightHtml = renderMarkup(<GeneralTab />)
    expect(checkedOption(lightHtml)).toEqual(['light'])
  })
})
