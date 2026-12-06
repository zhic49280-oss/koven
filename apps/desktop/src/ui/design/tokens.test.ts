/**
 * 令牌守卫：`ui/design/tokens.css` 是浅色/深色唯一取值来源（拷贝自
 * `docs/ui-redesign/tokens.css`）。这里把三条「看起来没事、跑起来才坏」的情况钉死：
 *
 * 1. CSS 里 `var(--x)` 用了没定义的令牌 —— 自定义属性未定义时整条声明在计算值阶段
 *    失效（`padding:24px var(--sat) 8px` → 内边距塌成 0，且没有任何报错）；
 * 2. 深色 `:root` 有、浅色 `[data-theme="light"]` 漏了的**颜色**令牌 —— 浅色下会
 *    继续用深色值（例如深底浅字），肉眼只看到「这块没跟着变」；
 * 3. 对比度跌破品牌底线 —— 浅色章节 (brand-spec §6) 的实测值在 CI 里可复算。
 */

import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative, resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

const uiRoot = resolve(import.meta.dirname, '..')
const tokensPath = resolve(uiRoot, 'design', 'tokens.css')
const tokens = readFileSync(tokensPath, 'utf8')

function walk(root: string, extension: string): string[] {
  const out: string[] = []
  for (const entry of readdirSync(root)) {
    const path = join(root, entry)
    if (statSync(path).isDirectory()) {
      out.push(...walk(path, extension))
    } else if (path.endsWith(extension) && !path.endsWith('.test.ts')) {
      out.push(path)
    }
  }
  return out
}

/** 一个选择器块里的 `--token: value;` 声明。 */
function blockOf(selector: RegExp): Map<string, string> {
  const match = selector.exec(tokens)
  if (match === null) {
    throw new Error(`tokens.css 里找不到 ${selector}`)
  }
  const body = tokens.slice(tokens.indexOf('{', match.index), tokens.indexOf('\n}', match.index))
  const out = new Map<string, string>()
  for (const decl of body.matchAll(/(--[a-z0-9-]+)\s*:\s*([^;]+);/g)) {
    out.set(decl[1], decl[2].trim())
  }
  return out
}

const darkTokens = blockOf(/^:root\s*\{/m)
const lightTokens = blockOf(/^html\[data-theme="light"\]\s*\{/m)

const cssFiles = walk(uiRoot, '.css')
const codeFiles = walk(uiRoot, '.ts').concat(walk(uiRoot, '.tsx'))

/** 定义点：tokens.css + 各页面 CSS + 组件内联 `--x:`（构建期角色色/肤色变量）。 */
const defined = new Set<string>(darkTokens.keys())
for (const file of cssFiles) {
  const text = readFileSync(file, 'utf8')
  for (const decl of text.matchAll(/(--[a-z0-9-]+)\s*:/g)) {
    defined.add(decl[1])
  }
}
for (const file of codeFiles) {
  const text = readFileSync(file, 'utf8')
  for (const decl of text.matchAll(/(--[a-z0-9-]+)['"]?\s*:/g)) {
    defined.add(decl[1])
  }
}

/** 使用点：`var(--x)`；模板插值拼出来的名字（`var(--role-${role})`）跳过。 */
const used = new Map<string, string[]>()
for (const file of cssFiles.concat(codeFiles)) {
  const text = readFileSync(file, 'utf8')
  for (const ref of text.matchAll(/var\((--[a-z0-9-]+)/g)) {
    const name = ref[1]
    if (name.endsWith('-')) {
      continue
    }
    const list = used.get(name) ?? []
    if (!list.includes(file)) {
      list.push(file)
    }
    used.set(name, list)
  }
}

describe('tokens.css is the only token source', () => {
  it('defines every token the ui tree references', () => {
    const missing = [...used.keys()].filter((name) => !defined.has(name)).sort()
    const where = missing.map((name) => `${name} ← ${relative(uiRoot, used.get(name)![0])}`)
    expect(where).toEqual([])
  })

  it('keeps both themes on the same colour token names', () => {
    const colourInDark = [...darkTokens].filter(([, value]) => value.startsWith('oklch')).map(([name]) => name)
    const missingInLight = colourInDark.filter((name) => !lightTokens.has(name)).sort()
    expect(missingInLight).toEqual([])
    expect(lightTokens.size).toBeGreaterThanOrEqual(colourInDark.length)
  })

  it('ships neither the retired prefix nor a third @media theme branch', () => {
    const retired = '--' + 'd' + 's-'
    const offenders: string[] = []
    for (const file of cssFiles.concat(codeFiles)) {
      const text = readFileSync(file, 'utf8')
      if (text.includes(retired)) {
        offenders.push(relative(uiRoot, file))
      }
    }
    expect(offenders).toEqual([])
    expect(tokens.includes('prefers-color-scheme')).toBe(false)
  })
})

// ---------------------------------------------------------------------------
// WCAG 对比度：把 oklch 换算成 sRGB 亮度，复算 brand-spec §6 的实测表。
// ---------------------------------------------------------------------------

function oklchToSrgb(value: string): [number, number, number] {
  const match = /oklch\(\s*([\d.]+)%\s+([\d.]+)\s+([\d.]+)/.exec(value)
  if (match === null) {
    throw new Error(`not an oklch triple: ${value}`)
  }
  const lightness = Number(match[1]) / 100
  const chroma = Number(match[2])
  const hue = (Number(match[3]) * Math.PI) / 180
  const a = chroma * Math.cos(hue)
  const b = chroma * Math.sin(hue)
  const l = (lightness + 0.3963377774 * a + 0.2158037573 * b) ** 3
  const m = (lightness - 0.1055613458 * a - 0.0638541728 * b) ** 3
  const s = (lightness - 0.0894841775 * a - 1.291485548 * b) ** 3
  const encode = (channel: number): number =>
    channel <= 0.0031308 ? 12.92 * channel : 1.055 * channel ** (1 / 2.4) - 0.055
  return [
    encode(4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s),
    encode(-1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s),
    encode(-0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s),
  ].map((channel) => Math.min(1, Math.max(0, channel))) as [number, number, number]
}

function luminance(value: string): number {
  const [r, g, b] = oklchToSrgb(value).map((channel) =>
    channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4
  )
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}

function contrast(theme: Map<string, string>, fg: string, bg: string): number {
  const a = luminance(theme.get(fg) ?? '')
  const b = luminance(theme.get(bg) ?? '')
  return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05)
}

const ROLES = [
  '--role-architect',
  '--role-researcher',
  '--role-frontend',
  '--role-backend',
  '--role-security',
  '--role-docs',
  '--role-verifier',
]

describe.each([
  ['dark', darkTokens],
  ['light', lightTokens],
] as const)('%s theme contrast floors', (_name, theme) => {
  it('keeps body text well above WCAG AA', () => {
    expect(contrast(theme, '--fg', '--panel')).toBeGreaterThan(12)
    expect(contrast(theme, '--fg', '--bg')).toBeGreaterThan(12)
    expect(contrast(theme, '--fg-2', '--panel')).toBeGreaterThan(9)
    expect(contrast(theme, '--muted', '--panel')).toBeGreaterThan(6)
  })

  it('keeps accent, status and role colours readable on panels', () => {
    expect(contrast(theme, '--accent-ink', '--accent')).toBeGreaterThan(4.5)
    expect(contrast(theme, '--accent', '--panel')).toBeGreaterThan(4.5)
    expect(contrast(theme, '--ac-text', '--panel')).toBeGreaterThan(4.5)
    expect(contrast(theme, '--danger', '--panel')).toBeGreaterThan(4.5)
    expect(contrast(theme, '--dg-text', '--panel')).toBeGreaterThan(4.5)
    expect(contrast(theme, '--am-text', '--panel')).toBeGreaterThan(4.5)
    expect(contrast(theme, '--ok-text', '--panel')).toBeGreaterThan(4.5)
    for (const role of ROLES) {
      expect(contrast(theme, role, '--panel')).toBeGreaterThan(4.5)
    }
  })
})

describe('light theme meets the brand-spec light chapter', () => {
  it('hints stay readable, body text stays far above AA', () => {
    // brand-spec §6: 浅色 --fg-4 5.5:1 / --fg-5 4.3:1 on #fff
    expect(contrast(lightTokens, '--fg-4', '--panel')).toBeGreaterThan(4.5)
    expect(contrast(lightTokens, '--fg-5', '--panel')).toBeGreaterThan(4)
  })

  it('light tint layers are pale with a darker outline, not the dark hues', () => {
    const lightness = (token: string): number => {
      const match = /oklch\(\s*([\d.]+)%/.exec(lightTokens.get(token) ?? '')
      return Number(match?.[1] ?? '0')
    }
    for (const tint of ['--dg-tint', '--ac-tint', '--am-tint', '--ok-tint']) {
      expect(lightness(tint)).toBeGreaterThan(88)
    }
    expect(lightness('--ac-wash')).toBeGreaterThan(88)
    for (const line of ['--dg-line', '--am-line', '--ok-line']) {
      expect(lightness(line)).toBeGreaterThan(74)
      expect(lightness(line)).toBeLessThan(86)
    }
    expect(lightness('--border-soft')).toBeGreaterThan(lightness('--border'))
    expect(lightness('--border')).toBeGreaterThan(lightness('--border-2'))
  })
})
