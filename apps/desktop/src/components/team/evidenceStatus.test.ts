import { describe, expect, it } from 'vitest'
import { EVIDENCE_STATUS_KEY, evidenceStatusKey } from './evidenceStatus'

/**
 * 契约测试：卡片证据状态的词表必须覆盖后端 `evidence_status` 的全部返回值。
 *
 * 后端事实源：`backend/koven/core/evidence_gate.py` 的
 * `EvidenceReport.evidence_status`，当前只返回 ok / stale / missing。
 * 后端加值而这里没跟上时，界面会把真实状态显示成「未知」——本测试就是拦这个。
 */
describe('evidence_status 词表', () => {
  const BACKEND_VALUES = ['ok', 'stale', 'missing'] as const

  it('覆盖后端所有取值', () => {
    for (const value of BACKEND_VALUES) {
      expect(EVIDENCE_STATUS_KEY[value], `缺少 ${value} 的映射`).toBeDefined()
    }
  })

  it('验收通过（ok）不落到「未知」', () => {
    expect(evidenceStatusKey('ok')).toBe('team.read.fresh')
    expect(evidenceStatusKey('ok')).not.toBe('team.read.unknown')
  })

  it('未知取值才回落到 unknown', () => {
    expect(evidenceStatusKey('something-new')).toBe('team.read.unknown')
  })
})
