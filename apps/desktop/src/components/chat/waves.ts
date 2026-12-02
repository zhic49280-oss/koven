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
}

export function extractWaveCards(runs: SnapshotRun[]): WaveCardData[] {
  const cards: WaveCardData[] = []
  for (const run of runs) {
    for (const wave of run.waves ?? []) {
      const total = wave.cards.length
      const done = wave.cards.filter((card) => card.status === 'done').length
      cards.push({
        key: `${run.id}:${String(wave.wave)}`,
        runId: run.id,
        runTitle: run.title,
        wave: wave.wave,
        status: wave.status,
        totalCards: total,
        doneCards: done,
      })
    }
  }
  return cards.sort((left, right) => left.wave - right.wave)
}
