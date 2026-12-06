/** Wave 结算卡派生（03 §2.3-3）：只读 snapshot.runs[].waves，不造波次。 */

import type { SnapshotRun } from '@/api/client'

export interface WaveCardData {
  key: string
  runId: string
  runTitle: string
  wave: number
  status: string
  totalCards: number
  doneCards: number
  /** 该波次卡片累计被打回次数（真实 `cards[].rejections` 之和）。 */
  rejected?: number
  /** 波次耗时（`updated_at - created_at`）；缺时间戳就是 null，不估算。 */
  durationMs?: number | null
}

/** 后端时间戳是 Unix 秒（float）；与 sidebar/format.ts 同一套判定。 */
function toMillis(value: number | null | undefined): number | null {
  if (typeof value !== 'number' || !Number.isFinite(value) || value <= 0) {
    return null
  }
  return value < 1_000_000_000_000 ? value * 1000 : value
}

export function extractWaveCards(runs: SnapshotRun[]): WaveCardData[] {
  const cards: WaveCardData[] = []
  for (const run of runs) {
    for (const wave of run.waves ?? []) {
      const total = wave.cards.length
      const done = wave.cards.filter((card) => card.status === 'done').length
      const rejected = wave.cards.reduce((sum, card) => sum + (card.rejections ?? 0), 0)
      const start = toMillis(wave.created_at)
      const end = toMillis(wave.updated_at)
      cards.push({
        key: `${run.id}:${String(wave.wave)}`,
        runId: run.id,
        runTitle: run.title,
        wave: wave.wave,
        status: wave.status,
        totalCards: total,
        doneCards: done,
        rejected,
        durationMs: start !== null && end !== null && end > start ? end - start : null,
      })
    }
  }
  return cards.sort((left, right) => left.wave - right.wave)
}
