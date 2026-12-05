/**
 * P4-03 精灵数据/组件测试（react-dom/server，不依赖 jsdom）：
 * - 7 角色 + All 与 12 预设全部保留，body 只用 --sp-* 变量；
 * - 24px 走 compact，32/48px 走标准体；
 * - 每种 activity_kind 输出对应动画 class 与 overlay；
 * - 组件输出不含任何硬编码 hex。
 */

import { describe, expect, it } from 'vitest'
import { renderMarkup } from '@/test/render'
import { ACTIVITY_KINDS } from '@/types/swarm'
import RoleAvatar from './RoleAvatar'
import {
  PRESET_SPRITES,
  ROLE_SPRITES,
  SPRITE_ROLE_ORDER,
  bodyFor,
  hasCompactBody,
} from './spriteData'

const SEVEN_ROLES = [
  'architect',
  'researcher',
  'frontend',
  'backend',
  'security',
  'docs',
  'verifier',
] as const

const HEX = /#[0-9a-f]{6}/gi

describe('spriteData', () => {
  it('保留 7 角色 + All，顺序稳定', () => {
    expect(SPRITE_ROLE_ORDER).toHaveLength(8)
    expect(SPRITE_ROLE_ORDER.slice(0, 7)).toEqual([...SEVEN_ROLES])
    expect(SPRITE_ROLE_ORDER[7]).toBe('all')
    for (const role of SPRITE_ROLE_ORDER) {
      expect(ROLE_SPRITES[role].body.length).toBeGreaterThan(0)
    }
  })

  it('保留 12 套预设精灵且每套有 body/bodyCompact', () => {
    expect(PRESET_SPRITES).toHaveLength(12)
    const ids = new Set(PRESET_SPRITES.map((preset) => preset.id))
    expect(ids.size).toBe(12)
    for (const preset of PRESET_SPRITES) {
      expect(preset.body).toContain('var(--sp-shell)')
      expect(preset.bodyCompact.length).toBeGreaterThan(0)
    }
  })

  it('24px compact 与标准体不同，All 无 compact', () => {
    for (const role of SEVEN_ROLES) {
      expect(hasCompactBody(role)).toBe(true)
      expect(bodyFor(role, { compact: true })).not.toBe(bodyFor(role))
    }
    expect(hasCompactBody('all')).toBe(false)
    expect(bodyFor('all', { compact: true })).toBe(bodyFor('all'))
  })

  it('所有 body 不含硬编码 hex，只用 --sp-* / --role-* 变量', () => {
    for (const role of SPRITE_ROLE_ORDER) {
      const body = ROLE_SPRITES[role].body
      expect(body.match(HEX)).toBeNull()
      expect(body).toContain('var(--sp-shell)')
    }
    for (const preset of PRESET_SPRITES) {
      expect(preset.body.match(HEX)).toBeNull()
      expect(preset.bodyCompact.match(HEX)).toBeNull()
    }
  })
})

describe('RoleAvatar', () => {
  it('7 角色 + All 都能渲染 svg 与 data-role', () => {
    for (const role of SPRITE_ROLE_ORDER) {
      const html = renderMarkup(<RoleAvatar role={role} size={32} theme="light" />)
      expect(html).toContain(`data-role="${role}"`)
      expect(html).toContain('viewBox="0 0 32 32"')
      expect(html).toContain('shape-rendering="crispEdges"')
      expect(html.match(HEX)).toBeNull()
    }
  })

  it('24/32/48 三档尺寸 class 与 compact 切换', () => {
    const small = renderMarkup(<RoleAvatar role="architect" size={24} theme="light" />)
    expect(small).toContain('ds-sprite--24')
    expect(small).toContain('data-compact="true"')

    const medium = renderMarkup(<RoleAvatar role="architect" size={32} theme="light" />)
    expect(medium).toContain('ds-sprite--32')
    expect(medium).toContain('data-compact="false"')

    const large = renderMarkup(<RoleAvatar role="architect" size={48} theme="light" />)
    expect(large).toContain('ds-sprite--48')
    expect(large).toContain('data-compact="false"')
  })

  it('8 种 activity_kind 各自输出动画 class 与 overlay（idle 不再画 Zzz）', () => {
    const overlayByKind: Record<string, string | null> = {
      reading: 'sp-beam',
      writing: 'sp-nib',
      running_cmd: 'sp-cursor',
      searching: 'sp-radar',
      thinking: 'sp-breath',
      blocked: 'sp-alert',
      idle: null,
      done: 'sp-done',
    }
    for (const activity of ACTIVITY_KINDS) {
      const html = renderMarkup(
        <RoleAvatar role="frontend" size={32} activity={activity} theme="dark" />
      )
      expect(html).toContain(`ds-activity--${activity}`)
      expect(html).toContain(`data-activity="${activity}"`)
      const overlay = overlayByKind[activity]
      if (overlay === null) {
        // 前端没有 presence 字段：待命 ≠ 睡觉，任何情况下都不许出 Zzz。
        expect(html).not.toContain('sp-zzz')
      } else {
        expect(html).toContain(overlay as string)
      }
      expect(html).toContain('data-sprite-theme="dark"')
    }
  })

  it('主题 prop 决定精灵调色板标记', () => {
    const light = renderMarkup(<RoleAvatar role="docs" size={32} theme="light" />)
    const dark = renderMarkup(<RoleAvatar role="docs" size={32} theme="dark" />)
    expect(light).toContain('data-sprite-theme="light"')
    expect(dark).toContain('data-sprite-theme="dark"')
  })

  it('只有 offline 才画 Zzz；在线待命（含旧后端缺 presence）永不画', () => {
    const offline = renderMarkup(<RoleAvatar role="docs" size={32} activity="idle" offline />)
    expect(offline).toContain('data-presence="offline"')
    expect(offline).toContain('sp-zzz')

    const online = renderMarkup(<RoleAvatar role="docs" size={32} activity="idle" />)
    expect(online).toContain('data-presence="online"')
    expect(online).not.toContain('sp-zzz')
  })
})
