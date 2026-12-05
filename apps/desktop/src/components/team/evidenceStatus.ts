import type { MessageKey } from '@/i18n/types'

/**
 * 后端 `evidence_gate.evidence_status` 的取值 → 文案 key。
 *
 * 事实源：`backend/koven/core/evidence_gate.py` 的 `EvidenceReport.evidence_status`，
 * 只返回 `ok` / `stale` / `missing`（`ok` 表示验收通过）。
 *
 * 后端新增取值时必须同步这里，否则界面会把真实状态落到「未知」——
 * 2026-12-05 审计就是这么发现「验收通过的卡显示未知」的。测试见 `evidenceStatus.test.ts`。
 */
export const EVIDENCE_STATUS_KEY: Record<string, MessageKey> = {
  ok: 'team.read.fresh',
  /** 旧快照 / 测试夹具仍可能用 fresh；与 ok 同义，保留兼容。 */
  fresh: 'team.read.fresh',
  stale: 'team.read.stale',
  missing: 'team.read.missing',
  unknown: 'team.read.unknown',
}

export function evidenceStatusKey(status: string): MessageKey {
  return EVIDENCE_STATUS_KEY[status] ?? 'team.read.unknown'
}
