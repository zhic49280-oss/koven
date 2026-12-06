/**
 * 品牌 logo 接线的守卫：来源表 / 连接行必须用 `src-logo` 和仓库里的真图
 * （`assets/tools` → `assets/providers`，别名为同一品牌只留一张），抓不到图的 id
 * 才落两字缩写，且缩写的配色只能来自设计令牌 —— 内联品牌色在浅色主题里会变成
 * 深字压深底。
 */

import { readdirSync } from 'node:fs'
import { resolve } from 'node:path'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { providerLogoSrc, providerMonogram } from '@/lib/settings/providerIcons'
import { SourceLogo } from '../SourceLogo'

const assetsDir = resolve(import.meta.dirname, '..', '..', '..', 'assets', 'providers')

describe('provider brand art', () => {
  it('resolves a real asset for every committed provider image', () => {
    const stems = readdirSync(assetsDir)
      .map((file) => file.replace(/\.[a-z0-9]+$/i, ''))
      .sort()
    expect(stems.length).toBeGreaterThan(10)
    const unresolved = stems.filter((stem) => providerLogoSrc(stem) === undefined)
    expect(unresolved).toEqual([])
  })

  it('shares one image per brand through the catalog alias table', () => {
    expect(providerLogoSrc('codex')).toBe(providerLogoSrc('openai'))
    expect(providerLogoSrc('qwen')).toBe(providerLogoSrc('dashscope-qwen'))
    expect(providerLogoSrc('minimax-cn')).toBe(providerLogoSrc('minimax'))
  })

  it('renders the artwork as <img class="src-logo">, not a letter tile', () => {
    const markup = renderToStaticMarkup(<SourceLogo id="openai" name="OpenAI" />)
    expect(markup).toContain('class="src-logo"')
    expect(markup).toContain('<img')
    expect(markup).toContain('src="')
    expect(markup).not.toContain('data-mono')
  })

  it('falls back to a token-styled monogram only when no image exists', () => {
    const mono = providerMonogram('custom')
    expect(mono).toBeDefined()
    expect(providerLogoSrc('custom')).toBeUndefined()
    const markup = renderToStaticMarkup(<SourceLogo id="custom" name="Custom" />)
    expect(markup).not.toContain('<img')
    expect(markup).toContain('class="src-logo"')
    expect(markup).toContain('data-mono="true"')
    expect(markup).toContain(mono?.text ?? '')
    // 无内联颜色：浅色主题下这块与其它 `.src-logo` 一样从设计令牌取色。
    expect(markup).not.toContain('background')
    expect(markup).not.toContain('#')
  })

  it('uses the first letter when even the monogram table has no entry', () => {
    const markup = renderToStaticMarkup(<SourceLogo id="totally-unknown" name="zeta" />)
    expect(markup).toContain('>Z<')
  })
})
