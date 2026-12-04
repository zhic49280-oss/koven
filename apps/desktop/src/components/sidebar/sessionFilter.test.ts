/**
 * B-A1 会话筛选纯函数：计数与筛选结果都必须来自真实会话状态。
 */

import { describe, expect, it } from 'vitest'
import type { SwarmSession } from '@/types/swarm'
import {
  applySessionFilter,
  isSessionBlocked,
  isSessionInProgress,
  sessionFilterCounts,
} from './sessionFilter'

function session(id: string, status?: string): SwarmSession {
  return {
    id,
    project_id: 'p1',
    title: id,
    status,
    created_at: 1,
    updated_at: 2,
  }
}

const LIVE = session('live', 'live')
const RUNNING = session('running', 'running')
const PLANNING = session('planning', 'planning')
const BLOCKED = session('blocked', 'blocked')
const DONE = session('done', 'done')
const IDLE = session('idle', 'idle')
const NO_STATUS = session('none', undefined)

const ALL = [LIVE, RUNNING, PLANNING, BLOCKED, DONE, IDLE, NO_STATUS]

describe('sessionFilter', () => {
  it('进行中只认运行态，阻塞与完成/待命都不算', () => {
    expect(isSessionInProgress('live')).toBe(true)
    expect(isSessionInProgress('running')).toBe(true)
    expect(isSessionInProgress('planning')).toBe(true)
    expect(isSessionInProgress('paused')).toBe(true)
    expect(isSessionInProgress('blocked')).toBe(false)
    expect(isSessionInProgress('done')).toBe(false)
    expect(isSessionInProgress('idle')).toBe(false)
    expect(isSessionInProgress(undefined)).toBe(false)
    expect(isSessionInProgress('')).toBe(false)
    expect(isSessionBlocked('blocked')).toBe(true)
    expect(isSessionBlocked('live')).toBe(false)
  })

  it('计数按真实状态统计，全部=数组长度', () => {
    expect(sessionFilterCounts(ALL)).toEqual({ all: 7, active: 3, blocked: 1 })
    expect(sessionFilterCounts([])).toEqual({ all: 0, active: 0, blocked: 0 })
  })

  it('三个筛选返回的条数分别等于计数', () => {
    expect(applySessionFilter(ALL, 'all')).toHaveLength(7)
    expect(applySessionFilter(ALL, 'active').map((s) => s.id)).toEqual([
      'live',
      'running',
      'planning',
    ])
    expect(applySessionFilter(ALL, 'blocked').map((s) => s.id)).toEqual(['blocked'])
  })

  it('筛选不修改入参（纯函数）', () => {
    const before = ALL.slice()
    applySessionFilter(ALL, 'active')
    expect(ALL).toEqual(before)
  })
})
