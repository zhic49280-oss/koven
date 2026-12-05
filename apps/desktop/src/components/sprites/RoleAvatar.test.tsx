/**
 * 角色头像测试（react-dom/server，不依赖 jsdom）：
 * - 7 角色 + `all` 各渲染一份 `assets/roles/*.svg` 线性图标；
 * - 图标只吃 `currentColor`，组件输出不含任何硬编码 hex；
 * - 24 / 32 / 48 只换外框档位，没有 compact body；
 * - 每种 activity_kind 输出对应 class 与 overlay；只有 offline 才画 Zzz。
 */

import { describe, expect, it } from 'vitest'
import { renderMarkup } from '@/test/render'
import { ACTIVITY_KINDS, ROLE_IDS } from '@/types/swarm'
import RoleAvatar, { ACTIVITY_LABEL_KEYS } from './RoleAvatar'

const ALL_ROLES = [...ROLE_IDS, 'all'] as const
const HEX = /#[0-9a-f]{6}/gi

describe('RoleAvatar', () => {
  it('7 角色 + All 都渲染成 24×24 线性 SVG', () => {
    for (const role of ALL_ROLES) {
      const html = renderMarkup(<RoleAvatar role={role} size={32} theme="light" />)
      expect(html).toContain(`data-role="${role}"`)
      expect(html).toContain('viewBox="0 0 24 24"')
      expect(html).toContain('fill="none"')
      expect(html).toContain('stroke="currentColor"')
      expect(html).toContain('stroke-width="1.6"')
      expect(html).toContain('stroke-linecap="round"')
      expect(html).toContain('stroke-linejoin="round"')
      expect(html.match(HEX)).toBeNull()
    }
  })

  it('8 个角色的图形互不相同（每个 RoleId 一份 SVG）', () => {
    const bodies = ALL_ROLES.map((role) =>
      renderMarkup(<RoleAvatar role={role} size={32} theme="light" />)
    )
    expect(new Set(bodies).size).toBe(ALL_ROLES.length)
    for (const html of bodies) {
      // 每个图标至少有一条真实路径/形状，空文件会让下面这条红。
      expect(html).toMatch(/<(path|rect|circle|ellipse) /)
    }
  })

  it('24/32/48 三档尺寸 class，且不再输出 compact 标记', () => {
    for (const size of [24, 32, 48] as const) {
      const html = renderMarkup(<RoleAvatar role="architect" size={size} theme="light" />)
      expect(html).toContain(`ds-sprite--${size}`)
      expect(html).not.toContain('data-compact')
    }
  })

  it('8 种 activity_kind 各自输出动画 class 与 overlay（idle 不画 Zzz）', () => {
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
      expect(html).toContain('data-sprite-theme="dark"')
      const overlay = overlayByKind[activity]
      if (overlay === null) {
        expect(html).not.toContain('sp-zzz')
      } else {
        expect(html).toContain(overlay as string)
      }
    }
  })

  it('ACTIVITY_LABEL_KEYS 覆盖全部 activity_kind', () => {
    expect(Object.keys(ACTIVITY_LABEL_KEYS).sort()).toEqual([...ACTIVITY_KINDS].sort())
  })

  it('主题 prop 决定 data-sprite-theme 标记', () => {
    const light = renderMarkup(<RoleAvatar role="docs" size={32} theme="light" />)
    const dark = renderMarkup(<RoleAvatar role="docs" size={32} theme="dark" />)
    expect(light).toContain('data-sprite-theme="light"')
    expect(dark).toContain('data-sprite-theme="dark"')
  })

  it('颜色走角色令牌，All 用次级文本色；className 透传', () => {
    const architect = renderMarkup(
      <RoleAvatar role="architect" size={32} theme="light" className="ov-card__avatar" />
    )
    expect(architect).toContain('color:var(--role-architect)')
    expect(architect).toContain('ov-card__avatar')

    const all = renderMarkup(<RoleAvatar role="all" size={24} theme="light" />)
    expect(all).toContain('color:var(--ds-text-secondary)')
  })

  it('只有 offline 才降透明度并画 Zzz；在线待命永不画', () => {
    const offline = renderMarkup(<RoleAvatar role="docs" size={32} activity="idle" offline />)
    expect(offline).toContain('data-presence="offline"')
    expect(offline).toContain('sp-zzz')
    expect(offline).toContain('opacity:0.45')

    const online = renderMarkup(<RoleAvatar role="docs" size={32} activity="idle" />)
    expect(online).toContain('data-presence="online"')
    expect(online).not.toContain('sp-zzz')
    expect(online).not.toContain('opacity:0.45')
  })
})
