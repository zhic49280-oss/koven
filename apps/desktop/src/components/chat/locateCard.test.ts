/**
 * B-A4: rejection card -> task card jump. SSR render tests cannot click, so the
 * crossing helper is verified against the real team store state.
 */

import { describe, expect, it } from 'vitest'
import { teamStore } from '@/stores/teamStore'
import { locateCardInBoard } from './locateCard'

describe('locateCardInBoard', () => {
  it('切到任务板并打开对应卡片抽屉', () => {
    teamStore.setTab('overview')
    teamStore.openLogs(null)

    locateCardInBoard('card-a4-01')

    const state = teamStore.getState()
    expect(state.tab).toBe('board')
    expect(state.selectedCardId).toBe('card-a4-01')
    expect(state.logsOpen).toBe(false)
  })

  it('空 id 不改变当前选择（不打开空卡）', () => {
    teamStore.setTab('overview')
    teamStore.closeCard()

    locateCardInBoard('   ')

    const state = teamStore.getState()
    expect(state.tab).toBe('overview')
    expect(state.selectedCardId).toBeNull()
  })
})
