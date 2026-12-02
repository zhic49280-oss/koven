/** MemoryInspectorDrawer 的四分区元数据（03 §2.3-1）。 */

import type { MessageKey } from '@/i18n/types'
import type { MemoryItem, SessionMemory } from '@/stores/workspaceStore'

export interface MemoryPartitionMeta {
  key: string
  labelKey: MessageKey
  hintKey: MessageKey
  /** `evidence_ledger` 不可篡改：只读，不提供废止/置顶。 */
  mutable: boolean
}

export const MEMORY_PARTITIONS: readonly MemoryPartitionMeta[] = [
  { key: 'pinned_fact', labelKey: 'memory.pinnedFact', hintKey: 'memory.pinnedFactHint', mutable: true },
  { key: 'decision', labelKey: 'memory.decision', hintKey: 'memory.decisionHint', mutable: true },
  { key: 'open_question', labelKey: 'memory.question', hintKey: 'memory.questionHint', mutable: true },
  { key: 'evidence_ledger', labelKey: 'memory.evidence', hintKey: 'memory.evidenceHint', mutable: false },
]

export function partitionItems(memory: SessionMemory, key: string): MemoryItem[] {
  return memory[key] ?? []
}

export function totalMemoryCount(memory: SessionMemory): number {
  return Object.values(memory).reduce((sum, items) => sum + items.length, 0)
}
