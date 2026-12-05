/**
 * 角色头像测试（react-dom/server，不依赖 jsdom）——UI 重写 W0 后的实现：
 * - 7 角色 + `all` 都渲染同一套 Portrait 半身像（viewBox 96），图形互不相同；
 * - 颜色只走 `.kv-pt__*` 类，组件输出不含任何硬编码 hex；
 * - 24 / 32 / 48 只改边长（data-size + inline width/height）；
 * - 8 种 activity_kind 输出 data-activity，非 idle 才画活动点；
 * - 可访问名 = 角色名 + 活动名（zh-CN），offline 时 `data-presence="offline"`。
 */

import { describe, expect, it } from 'vitest'
import { renderMarkup } from '@/test/render'
import { zhCN } from '@/i18n/locales/zh-CN'
import { ACTIVITY_KINDS, ROLE_IDS } from '@/types/swarm'
import RoleAvatar, { ACTIVITY_LABEL_KEYS } from './RoleAvatar'

const ALL_ROLES = [...ROLE_IDS, 'all'] as const
const HEX = /#[0-9a-f]{3,8}\b/gi

describe('RoleAvatar（Portrait 实现）', () => {
  it('7 角色 + All 都渲染 96 单位半身像，颜色只走变量', () => {
    for (const role of ALL_ROLES) {
      const html = renderMarkup(<RoleAvatar role={role} size={32} />)
      expect(html).toContain(`data-role="${role}"`)
      expect(html).toContain('kv-pt')
      expect(html).toContain('viewBox="0 0 96 96"')
      expect(html).toContain('class="kv-pt__garment"')
      expect(html.match(HEX)).toBeNull()
    }
  })

  it('8 个角色的图形互不相同', () => {
    const bodies = ALL_ROLES.map((role) => renderMarkup(<RoleAvatar role={role} size={32} />))
    expect(new Set(bodies).size).toBe(ALL_ROLES.length)
    for (const html of bodies) {
      expect(html).toMatch(/<(path|rect|circle|ellipse) /)
    }
  })

  it('24/32/48 三档只换边长，标记与内联尺寸一致', () => {
    for (const size of [24, 32, 48] as const) {
      const html = renderMarkup(<RoleAvatar role="architect" size={size} />)
      expect(html).toContain(`data-size="${size}"`)
      expect(html).toContain(`width:${size}px;height:${size}px`)
    }
  })

  it('8 种 activity_kind 输出 data-activity；只有非 idle 画活动点', () => {
    for (const activity of ACTIVITY_KINDS) {
      const html = renderMarkup(<RoleAvatar role="frontend" size={32} activity={activity} />)
      expect(html).toContain(`data-activity="${activity}"`)
      if (activity === 'idle') {
        expect(html).not.toContain('kv-pt__activity')
      } else {
        expect(html).toContain('kv-pt__activity')
      }
    }
  })

  it('ACTIVITY_LABEL_KEYS 覆盖全部 activity_kind', () => {
    expect(Object.keys(ACTIVITY_LABEL_KEYS).sort()).toEqual([...ACTIVITY_KINDS].sort())
  })

  it('可访问名包含角色名与活动名', () => {
    const html = renderMarkup(<RoleAvatar role="docs" size={32} activity="reading" />)
    const label = `${zhCN['roles.docs']} · ${zhCN['activity.reading']}`
    expect(html).toContain(`aria-label="${label}"`)
    expect(html).toContain('role="img"')
  })

  it('offline 标记来自 presence，且不画活动点', () => {
    const offline = renderMarkup(<RoleAvatar role="docs" size={32} activity="idle" offline />)
    expect(offline).toContain('data-presence="offline"')
    expect(offline).not.toContain('kv-pt__activity')

    const online = renderMarkup(<RoleAvatar role="docs" size={32} activity="idle" />)
    expect(online).toContain('data-presence="online"')
  })

  it('className 透传，角色色由 data-role 决定（组件不内联颜色）', () => {
    const html = renderMarkup(
      <RoleAvatar role="architect" size={32} className="ov-card__avatar" />
    )
    expect(html).toContain('ov-card__avatar')
    expect(html).not.toMatch(/style="[^"]*color:/)
  })
})
