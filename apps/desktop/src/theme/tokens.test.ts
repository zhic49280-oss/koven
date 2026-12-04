/**
 * CSS 令牌守卫（index.css / tokens.css / scale.css）。
 *
 * 为什么是源码断言而不是渲染断言：渲染层单测跑在 node 环境，没有 CSSOM 去
 * resolve `var(--x)`；而令牌写错/改名时的真实故障就是「变量未定义 → 颜色、
 * 圆角、字号静默失效」。这里直接解析 CSS 源文本把这条链路钉住：
 *
 * - index.css 里出现的每个 `var(--*)` 必须在 tokens.css / scale.css / index.css
 *   有定义（防止这次 4px/8px/999px/遮罩令牌化后留下悬空引用）；
 * - `.ds-send` 有 hover 态且走 `--ds-accent-hover`；
 * - 工具行只剩一套实现：`.ds-toolsum-row` 与 `.ds-tool-summary` 共用同一规则；
 * - 手写圆角/字号/遮罩不再回潮。
 */

import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

function readCss(relPath: string): string {
  return readFileSync(new URL(relPath, import.meta.url), 'utf8')
}

/** 去掉注释，避免说明文字里的数值/选择器把断言带偏。 */
function stripComments(css: string): string {
  return css.replace(/\/\*[\s\S]*?\*\//g, '')
}

const indexCss = stripComments(readCss('../index.css'))
const tokensCss = stripComments(readCss('./tokens.css'))
const scaleCss = stripComments(readCss('./scale.css'))

/** 按 `选择器 { 声明 }` 粗切规则；令牌值里没有花括号，够用。 */
function ruleBodies(css: string): Array<{ selector: string; body: string }> {
  const rules: Array<{ selector: string; body: string }> = []
  const re = /([^{}]+)\{([^{}]*)\}/g
  let match: RegExpExecArray | null
  while ((match = re.exec(css)) !== null) {
    rules.push({ selector: match[1].replace(/\s+/g, ' ').trim(), body: match[2] })
  }
  return rules
}

function definedVariables(css: string): Set<string> {
  const names = new Set<string>()
  for (const m of css.matchAll(/(--[a-z0-9-]+)\s*:/gi)) names.add(m[1])
  return names
}

describe('CSS tokens', () => {
  it('index.css 里引用的每个自定义属性都有定义', () => {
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

  it('--r-xs 与 --ds-scrim 在主题事实源里有明暗两套值', () => {
    expect(tokensCss).toMatch(/--r-xs:\s*4px;/)
    // light(:root) + prefers-color-scheme dark + [data-theme="dark"]
    const scrims = [...tokensCss.matchAll(/--ds-scrim:\s*([^;]+);/g)].map((m) => m[1].trim())
    expect(scrims).toHaveLength(3)
    expect(scrims.filter((v) => v === 'rgba(15, 23, 42, .55)')).toHaveLength(1)
    expect(scrims.filter((v) => v === 'rgba(0, 0, 0, .72)')).toHaveLength(2)
  })

  it('index.css 不再手写圆角 / 字号 / 遮罩的裸值', () => {
    expect(indexCss).not.toMatch(/border-radius:\s*(?:4px|8px|999px)\b/)
    expect(indexCss).not.toMatch(/font-size:\s*18px\b/)
    expect(indexCss).not.toMatch(/rgba\(\s*0,\s*0,\s*0,\s*0\.72\s*\)/)
  })
})

describe('send button', () => {
  it('hover 走 --ds-accent-hover，disabled 外观仍由现有规则接管', () => {
    const hover = ruleBodies(indexCss).find((r) => /^\.ds-send:hover/.test(r.selector))
    expect(hover, '缺少 .ds-send:hover 规则').toBeTruthy()
    expect(hover?.body).toMatch(/background:\s*var\(--ds-accent-hover\)/)
    expect(indexCss).toMatch(/\.ds-composer \.ds-send:disabled\s*\{[^}]*opacity:\s*0\.45;/)
  })
})

describe('工具行单一实现', () => {
  it('.ds-tool-summary 是 .ds-toolsum-row 的别名，共用同一条基础规则', () => {
    const shared = ruleBodies(indexCss).filter(
      (r) => r.selector.includes('.ds-toolsum-row') && r.selector.includes('.ds-tool-summary'),
    )
    const rowRule = shared.find((r) => !r.selector.includes(':hover') && !r.selector.includes('marker'))
    expect(rowRule, '两个类名没有共用基础规则').toBeTruthy()
    expect(rowRule?.selector).toBe('.ds-toolsum-row, .ds-tool-summary')
    expect(rowRule?.body).toMatch(/display:\s*flex;/)
  })

  it('hover 两个类名共用，且 .ds-tool-summary 不再有独立规则块', () => {
    const hover = ruleBodies(indexCss).find(
      (r) => r.selector.includes('.ds-toolsum-row:hover') && r.selector.includes('.ds-tool-summary:hover'),
    )
    expect(hover, '缺少共用的 hover 规则').toBeTruthy()
    expect(hover?.body).toMatch(/color:\s*var\(--ds-text\)/)
    const standalone = ruleBodies(indexCss).filter((r) => r.selector === '.ds-tool-summary')
    expect(standalone).toEqual([])
  })
})
