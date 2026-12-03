/**
 * 记忆透视抽屉（03 §2.3-1，容器内 `absolute inset-0 z-30`，不盖 TitleBar）。
 *
 * 数据只来自 `snapshot.memory` 的四分区；人工纠偏：
 * - 废止（Supersede）：`PATCH /sessions/{id}/memory` `{status:'superseded'}`；
 * - 置顶（Pin）：`{pinned_by_user:true}`；
 * - `evidence_ledger` 是工具实测台账，只读不可篡改。
 */

import type { JSX } from 'react'
import { useT } from '@/i18n'
import type { MemoryItem } from '@/stores/workspaceStore'
import type { SwarmSession } from '@/types/swarm'
import { MEMORY_PARTITIONS, partitionItems, totalMemoryCount } from './memory'

export interface MemoryInspectorDrawerProps {
  open: boolean
  session: SwarmSession | null
  memory: Record<string, MemoryItem[]>
  busyId: string | null
  onClose: () => void
  onSupersede: (item: MemoryItem) => void
  onPin: (item: MemoryItem) => void
}

function statusLabel(status: string, t: (key: 'memory.active' | 'memory.disabled', vars?: Record<string, string | number>) => string): string {
  if (status === 'superseded') {
    return t('memory.disabled')
  }
  if (status === 'active') {
    return t('memory.active')
  }
  return status
}

export default function MemoryInspectorDrawer({
  open,
  session,
  memory,
  busyId,
  onClose,
  onSupersede,
  onPin,
}: MemoryInspectorDrawerProps): JSX.Element | null {
  const t = useT()
  if (!open) {
    return null
  }

  return (
    <div className="ds-drawer-scrim" role="presentation" data-testid="memory-drawer">
      <section
        className="ds-memory-drawer"
        role="dialog"
        aria-modal="true"
        aria-label={t('memory.title')}
      >
        <header className="ds-drawer-head">
          <div>
            <span className="ds-drawer-title">{t('memory.title')}</span>
            <span className="ds-drawer-sub">
              {t('memory.subtitle', {
                title: session?.title ?? t('memory.notSelected'),
                count: totalMemoryCount(memory),
              })}
            </span>
          </div>
          <button type="button" className="ds-icon-btn" onClick={onClose} aria-label={t('common.close')} data-testid="memory-close">
            ×
          </button>
        </header>

        <div className="ds-drawer-body">
          {MEMORY_PARTITIONS.map((partition) => {
            const items = partitionItems(memory, partition.key)
            return (
              <section key={partition.key} className="ds-memory-partition" data-testid={`memory-${partition.key}`}>
                <div className="ds-memory-partition-head">
                  <span className="ds-memory-partition-label">{t(partition.labelKey)}</span>
                  <span className="ds-memory-partition-hint">{t(partition.hintKey)}</span>
                  <span className="ds-memory-count">{items.length}</span>
                </div>

                {items.length === 0 ? (
                  <p className="ds-muted ds-memory-empty">{t('memory.empty')}</p>
                ) : (
                  <ul className="ds-memory-list">
                    {items.map((item) => {
                      const busy = busyId === item.id
                      return (
                        <li key={item.id} className={`ds-memory-item is-${item.status}`}>
                          <div className="ds-memory-item-head">
                            <span className="ds-memory-item-title">{item.title || item.id}</span>
                            <span className={`ds-memory-status is-${item.status}`}>
                              {statusLabel(item.status, t)}
                            </span>
                            {item.pinned_by_user ? (
                              <span className="ds-memory-pin">{t('memory.pin')}</span>
                            ) : null}
                            {item.source_role.length > 0 ? (
                              <span className="ds-memory-source">{item.source_role}</span>
                            ) : null}
                          </div>
                          <p className="ds-memory-item-body">{item.content}</p>
                          {partition.mutable ? (
                            <div className="ds-memory-item-actions">
                              <button
                                type="button"
                                className="ds-btn-quiet ds-btn-sm"
                                disabled={busy || item.pinned_by_user}
                                onClick={() => {
                                  onPin(item)
                                }}
                                data-testid={`memory-pin-${item.id}`}
                              >
                                {t('memory.pin')}
                              </button>
                              <button
                                type="button"
                                className="ds-btn-quiet ds-btn-sm"
                                disabled={busy || item.status === 'superseded'}
                                onClick={() => {
                                  onSupersede(item)
                                }}
                                data-testid={`memory-supersede-${item.id}`}
                              >
                                {t('memory.disable')}
                              </button>
                            </div>
                          ) : (
                            <span className="ds-memory-locked">{t('memory.locked')}</span>
                          )}
                        </li>
                      )
                    })}
                  </ul>
                )}
              </section>
            )
          })}
        </div>
      </section>
    </div>
  )
}
