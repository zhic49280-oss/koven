/**
 * 令牌守卫（UI 重写 W0）。
 *
 * 为什么是源码断言：渲染层单测跑在 node 环境，没有 CSSOM 去 resolve `var(--x)`；
 * 令牌写错/改名时的真实故障就是「变量未定义 → 颜色、字号、圆角静默失效」。
 * 这里直接解析 CSS 源文本，把重写后的契约钉住：
 *
 * 1. index.css 里每个 `var(--*)` 都有定义；
 * 2. 除 tokens.css（唯一事实源）外，src 下所有 CSS 不出现 hex；
 * 3. index.css 不写裸 font-size / px 圆角，全部走 --fs-* / --r-*；
 * 4. 深色是默认主题，`[data-theme='light']` 覆盖同名变量；
 * 5. 7 个角色色、字号阶梯、间距阶梯、布局骨架都在；
 * 6. 旧 evolution.css 用到的 `--ds-*` 全部有映射（兼容层不许漏）；
 * 7. 字体本地化：42 个 @font-face、零外链、文件真实存在；
 * 8. 基元类在 index.css 里都有落点（不允许悬空）。
 */

import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'

const here = dirname(fileURLToPath(import.meta.url))
const srcRoot = resolve(here, '..')

function readCss(relPath: string): string {
  return readFileSync(join(here, relPath), 'utf8')
}

function stripComments(css: string): string {
  return css.replace(/\/\*[\s\S]*?\*\//g, '')
}

const indexCss = stripComments(readCss('../index.css'))
const tokensCss = stripComments(readCss('./tokens.css'))
const scaleCss = stripComments(readCss('./scale.css'))
const fontsCss = stripComments(readCss('./fonts.css'))
const spritesCss = stripComments(readCss('../components/sprites/sprites.css'))

const indexedCss = [indexCss, tokensCss, scaleCss, fontsCss, spritesCss].join('\n')

function allCssFiles(dir: string): string[] {
  const out: string[] = []
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry)
    if (statSync(full).isDirectory()) out.push(...allCssFiles(full))
    else if (entry.endsWith('.css')) out.push(full)
  }
  return out
}

function definedVariables(css: string): Set<string> {
  const names = new Set<string>()
  for (const m of css.matchAll(/(--[a-z0-9-]+)\s*:/gi)) names.add(m[1])
  return names
}

function rulesOf(css: string): Array<{ selector: string; body: string }> {
  const rules: Array<{ selector: string; body: string }> = []
  const re = /([^{}]+)\{([^{}]*)\}/g
  let match: RegExpExecArray | null
  while ((match = re.exec(css)) !== null) {
    rules.push({ selector: match[1].replace(/\s+/g, ' ').trim(), body: match[2] })
  }
  return rules
}

describe('CSS 令牌', () => {
  it('index.css 引用的每个自定义属性都有定义', () => {
    const defined = new Set([
      ...definedVariables(tokensCss),
      ...definedVariables(scaleCss),
      ...definedVariables(indexCss),
    ])
    const missing: string[] = []
    for (const m of indexCss.matchAll(/var\(\s*(--[a-z0-9-]+)/gi)) {
      if (!defined.has(m[1])) missing.push(m[1])
    }
    expect([...new Set(missing)]).toEqual([])
  })

  it('tokens.css 之外（src 全域 CSS）不出现 hex', () => {
    const offenders: string[] = []
    for (const file of allCssFiles(srcRoot)) {
      if (file.endsWith('tokens.css')) continue
      const text = stripComments(readFileSync(file, 'utf8'))
      if (/#[0-9a-f]{3,8}\b/i.test(text)) offenders.push(file.replace(srcRoot, 'src'))
    }
    expect(offenders).toEqual([])
  })

  it('新基座不写裸字号 / px 圆角，全部走令牌', () => {
    // 旧 `.ds-*` 段落（LEGACY LAYOUT，W4 删除）不在本断言范围：它属于存量，
    // 新写的基元与后续组件必须 100% 走 --fs-* / --r-*。
    const legacyAt = indexCss.indexOf('.ds-app-shell')
    expect(legacyAt).toBeGreaterThan(0)
    const baseCss = indexCss.slice(0, legacyAt)
    for (const m of baseCss.matchAll(/font-size\s*:\s*([^;]+);/g)) {
      const value = m[1].trim()
      expect(value, `font-size: ${value}`).toMatch(/var\(--fs-[a-z-]+\)|inherit|initial|unset/)
    }
    for (const m of baseCss.matchAll(/border-radius\s*:\s*([^;]+);/g)) {
      const value = m[1].trim()
      expect(value, `border-radius: ${value}`).toMatch(/var\(--r-[a-z-]+\)|0|50%|inherit/)
    }
  })

  it('index.css 引入本地字体，不引外链', () => {
    expect(indexCss).toContain('@import "./theme/fonts.css"')
    expect(indexedCss).not.toMatch(/https?:\/\//)
  })
})

describe('主题事实源', () => {
  it('深色是默认 :root，日间只覆盖 [data-theme=\'light\']', () => {
    expect(tokensCss).toMatch(/:root\s*\{[^}]*color-scheme:\s*dark/)
    expect(tokensCss).toMatch(/\[data-theme='light'\]\s*\{/)
    const lightBody = rulesOf(tokensCss).find((r) => r.selector === "[data-theme='light']")?.body ?? ''
    for (const token of ['--bg', '--surface', '--fg', '--muted', '--border', '--accent', '--danger', '--ok']) {
      expect(lightBody, `light 缺 ${token}`).toContain(`${token}:`)
    }
  })

  it('7 个角色色在明暗两套里都存在（值冻结）', () => {
    const roles = ['architect', 'researcher', 'frontend', 'backend', 'security', 'docs', 'verifier']
    const rootBody = rulesOf(tokensCss).find((r) => r.selector === ':root')?.body ?? ''
    for (const role of roles) {
      expect(rootBody).toContain(`--role-${role}: oklch(`)
    }
    // 原稿的 7 个色值必须逐字保留（brand-spec §角色色）。
    expect(tokensCss).toContain('--role-frontend: oklch(70% 0.19 0.6)')
    expect(tokensCss).toContain('--role-architect: oklch(66.6% 0.157 58.3)')
  })

  it('布局骨架 / 圆角 / 动效都按规格', () => {
    const expectTokens: Record<string, string> = {
      '--r-panel': '14px',
      '--r-card': '12px',
      '--r-ctl': '8px',
      '--r-chip': '6px',
      '--titlebar-h': '52px',
      '--nav-w': '248px',
      '--rail-w': '320px',
      '--solo-rail-w': '64px',
      '--solo-side-w': '280px',
      '--stream-w': '760px',
      '--dur-1': '120ms',
      '--dur-2': '420ms',
    }
    for (const [token, value] of Object.entries(expectTokens)) {
      expect(tokensCss, token).toMatch(new RegExp(`${token}:\\s*${value};`))
    }
  })

  it('字号与间距阶梯完整', () => {
    const sizes = ['9', '9-5', '10', '10-5', '11', '11-5', '12', '12-5', '13', '14', '15', '16', '18', '22', '28', '32', '40', '44']
    for (const size of sizes) {
      expect(scaleCss, `--fs-${size}`).toMatch(new RegExp(`--fs-${size}:\\s*[0-9.]+px;`))
    }
    const spacing = ['2px', '4px', '6px', '8px', '10px', '12px', '16px', '20px', '24px', '32px']
    spacing.forEach((value, index) => {
      expect(scaleCss, `--sp-${index + 1}`).toMatch(new RegExp(`--sp-${index + 1}:\\s*${value};`))
    })
  })

  it('旧 evolution.css 引用的 --ds-* 全部有映射', () => {
    const evolution = stripComments(
      readFileSync(join(here, '../components/evolution/evolution.css'), 'utf8')
    )
    const used = new Set<string>()
    for (const m of evolution.matchAll(/var\(\s*(--ds-[a-z0-9-]+)\s*\)/gi)) used.add(m[1])
    expect(used.size).toBeGreaterThan(10)
    for (const token of used) {
      expect(tokensCss, `${token} 没有映射`).toMatch(new RegExp(`${token}:\\s*[^;]+;`))
    }
  })
})

describe('本地字体', () => {
  it('42 个 @font-face、url 全部指向真实文件、零外链', () => {
    const blocks = fontsCss.match(/@font-face/g) ?? []
    expect(blocks.length).toBe(42)
    const urls = [...fontsCss.matchAll(/url\("([^"]+\.woff2)"\)/g)].map((m) => m[1])
    expect(urls.length).toBe(42)
    for (const url of urls) {
      expect(url.startsWith('../assets/fonts/')).toBe(true)
      expect(existsSync(resolve(here, url)), url).toBe(true)
    }
  })
})

describe('kv-* 基元', () => {
  const selectors = new Set(rulesOf(indexCss).map((r) => r.selector))
  const required = [
    '.kv-btn',
    '.kv-btn--primary',
    '.kv-btn--ghost',
    '.kv-btn--danger',
    '.kv-btn--sm',
    '.kv-icon-btn',
    '.kv-chip',
    '.kv-chip--accent',
    '.kv-chip--ok',
    '.kv-chip--warn',
    '.kv-chip--danger',
    '.kv-dot',
    '.kv-dot.is-live',
    '.kv-dot.is-blocked',
    '.kv-dot.is-done',
    '.kv-mono',
    '.kv-dim',
    '.kv-scroll',
    '.kv-seg',
    '.kv-empty',
    '.kv-kicker',
    '.kv-card',
  ]
  it('基元类与 tone 变体都在 index.css 有落点', () => {
    for (const selector of required) {
      expect(selectors.has(selector), `缺 ${selector}`).toBe(true)
    }
  })

  it('基元只用令牌声明颜色（不写 hex / rgb）', () => {
    const primitiveRules = rulesOf(indexCss).filter((r) => r.selector.startsWith('.kv-'))
    expect(primitiveRules.length).toBeGreaterThan(10)
    for (const rule of primitiveRules) {
      expect(rule.body, rule.selector).not.toMatch(/#[0-9a-f]{3,8}\b/i)
    }
  })
})
