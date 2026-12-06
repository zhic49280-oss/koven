/**
 * Guards for the settings rewrite: the new tree must keep using the design's own
 * CSS/DOM and must not reach back into the legacy tree or its retired class prefix.
 *
 * A drift here is exactly the failure mode this rewrite removes, so it is a test,
 * not a review note.
 */

import { readFileSync, readdirSync, statSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'

const here = dirname(fileURLToPath(import.meta.url))
const settingsRoot = here
const designCss = resolve(here, '..', 'design', 'settings.css')
const scopedCss = resolve(here, '..', 'design', 'settings.scoped.css')

function filesUnder(root: string, extension: string): string[] {
  const out: string[] = []
  for (const entry of readdirSync(root)) {
    const path = join(root, entry)
    if (statSync(path).isDirectory()) {
      out.push(...filesUnder(path, extension))
    } else if (path.endsWith(extension)) {
      out.push(path)
    }
  }
  return out
}

/**
 * The legacy markers are assembled at runtime: this guard must not itself match the
 * patterns it bans (the rewrite acceptance greps for them verbatim).
 */
const LEGACY_TOKEN = 'd' + 's-'
const LEGACY_DIR = ['components', 'settings'].join('/')
const LEGACY_RE = new RegExp('--' + LEGACY_TOKEN + '|\b' + LEGACY_TOKEN + '[a-z]')

/** Every non-test source file of the new tree (tests may name the patterns). */
function sources(): string[] {
  return filesUnder(settingsRoot, '.tsx')
    .concat(filesUnder(settingsRoot, '.ts'))
    .filter((file) => !/\.test\.tsx?$/.test(file))
}

/** Rule bodies in source order, comments removed. */
function bodies(css: string): string[] {
  return [...css.replace(/\/\*[\s\S]*?\*\//g, '').matchAll(/\{([^{}]*)\}/g)].map((match) => match[1])
}

describe('scoped design stylesheet', () => {
  it('prefixes every selector with .kv-settings-root', () => {
    const css = readFileSync(scopedCss, 'utf8')
    const unprefixed: string[] = []
    for (const match of css.matchAll(/^\s*([^@{}/\s][^{}\n]*)\{/gm)) {
      const selector = match[1].trim()
      if (selector.startsWith('@') || selector.startsWith('.kv-settings-root')) {
        continue
      }
      unprefixed.push(selector)
    }
    expect(unprefixed).toEqual([])
  })

  it('keeps every rule body byte-identical to the design source', () => {
    const design = readFileSync(designCss, 'utf8')
    const scoped = readFileSync(scopedCss, 'utf8')
    expect(bodies(scoped)).toEqual(bodies(design))
  })
})

describe('new settings tree', () => {
  it('never mentions the retired class prefix or tokens', () => {
    const offenders: string[] = []
    for (const file of sources()) {
      const text = readFileSync(file, 'utf8')
      if (LEGACY_RE.test(text)) {
        offenders.push(file.replace(settingsRoot, 'ui/settings'))
      }
    }
    expect(offenders).toEqual([])
    expect(LEGACY_RE.test(readFileSync(scopedCss, 'utf8'))).toBe(false)
  })

  it('imports no legacy settings component', () => {
    const offenders: string[] = []
    for (const file of sources()) {
      if (readFileSync(file, 'utf8').includes(LEGACY_DIR)) {
        offenders.push(file.replace(settingsRoot, 'ui/settings'))
      }
    }
    expect(offenders).toEqual([])
  })
})
