/**
 * Solo side card (280px): workspace path, recent files, session summary, memory.
 *
 * Every value comes from the snapshot:
 * - path: `activeSession.workspace_path` (absent → "路径未知", never a guess);
 * - recent files: `anchors.items[].target_path` + `status` — the contract has no
 *   timestamps, so no time is invented;
 * - summary: tool-call / file counts from `messages[].tool_calls_json` and the
 *   real context size from `/usage`; a missing metric removes its tile, and when
 *   nothing is known the whole block is not rendered;
 * - memory: the four snapshot partitions, with pin / supersede actions.
 */

import type { JSX, RefObject } from 'react'
import { ChevronRight, CircleSlash, FileText, Folder, Pin } from 'lucide-react'
import { useT } from '@/i18n'
import { formatTokenCount } from '@/components/chat/sessionUsage'
import { useRelativeLabel } from '@/components/sidebar/format'
import type { SnapshotAnchorOverview } from '@/api/client'
import type { MemoryItem, SessionMemory } from '@/stores/workspaceStore'
import {
  anchorCount,
  anchorStatus,
  hasSummary,
  memoryPartitions,
  recentFiles,
  type SoloSummary,
} from './soloModel'
import './solo.css'

export interface SoloSideCardProps {
  workspacePath: string | null
  anchors: SnapshotAnchorOverview | null
  summary: SoloSummary
  memory: SessionMemory
  /** Memory row currently waiting for the API; disables its own buttons only. */
  memoryBusyId: string | null
  memoryRef: RefObject<HTMLElement | null>
  onCollapse: () => void
  onPin: (item: MemoryItem) => void
  onSupersede: (item: MemoryItem) => void
}

function SideHead({ label, count }: { label: string; count?: number }): JSX.Element {
  return (
    <h2 className="kv-solo-sidehead">
      <span>{label}</span>
      {count === undefined ? null : <span className="kv-solo-sidecount">{count}</span>}
    </h2>
  )
}

export default function SoloSideCard({
  workspacePath,
  anchors,
  summary,
  memory,
  memoryBusyId,
  memoryRef,
  onCollapse,
  onPin,
  onSupersede,
}: SoloSideCardProps): JSX.Element {
  const t = useT()
  const timeLabel = useRelativeLabel()
  const files = recentFiles(anchors)
  const partitions = memoryPartitions(memory)
  const path = (workspacePath ?? '').trim()

  return (
    <aside className="kv-solo-side" data-testid="solo-side" aria-label={t('solo.side.aria')}>
      <div className="kv-solo-sidebar">
        <SideHead label={t('solo.side.workspace')} />
        <button
          type="button"
          className="kv-icon-btn"
          data-testid="solo-side-collapse"
          aria-label={t('solo.side.collapse')}
          title={t('solo.side.collapse')}
          onClick={onCollapse}
        >
          <ChevronRight aria-hidden="true" />
        </button>
      </div>

      <div className="kv-solo-wspath" data-testid="solo-workspace-path" title={path.length > 0 ? path : undefined}>
        <Folder aria-hidden="true" />
        <span>{path.length > 0 ? path : t('solo.side.noWorkspace')}</span>
      </div>

      <section className="kv-solo-sideblock">
        <SideHead label={t('solo.side.files')} count={anchorCount(anchors)} />
        {files.length === 0 ? (
          <p className="kv-solo-sidedim">{t('solo.side.noFiles')}</p>
        ) : (
          <ul className="kv-solo-filelist">
            {files.map((file) => {
              const view = anchorStatus(file.status)
              return (
                <li key={file.path}>
                  <span className="kv-solo-file" data-testid="solo-file" data-status={file.status} title={file.path}>
                    <FileText aria-hidden="true" />
                    <span className="kv-solo-filepath">{file.path}</span>
                    <span className="kv-solo-filestatus" data-status={file.status}>
                      {t(view.key)}
                    </span>
                  </span>
                </li>
              )
            })}
          </ul>
        )}
      </section>

      {hasSummary(summary) ? (
        <section className="kv-solo-sideblock" data-testid="solo-summary">
          <SideHead label={t('solo.side.summary')} />
          <div className="kv-solo-sumgrid">
            {summary.calls > 0 ? (
              <div className="kv-solo-sum" data-testid="solo-sum-calls">
                <b>{summary.calls}</b>
                <span>{t('solo.side.calls')}</span>
              </div>
            ) : null}
            {summary.files === null ? null : (
              <div className="kv-solo-sum" data-testid="solo-sum-files">
                <b>{summary.files}</b>
                <span>{t('solo.side.fileCount')}</span>
              </div>
            )}
            {summary.tokens === null ? null : (
              <div className="kv-solo-sum" data-testid="solo-sum-tokens">
                <b>{formatTokenCount(summary.tokens)}</b>
                <span>{t('solo.side.tokens')}</span>
              </div>
            )}
          </div>
        </section>
      ) : null}

      <section className="kv-solo-sideblock" data-testid="solo-memory-section" ref={memoryRef}>
        <SideHead
          label={t('solo.side.memory')}
          count={partitions.reduce((sum, view) => sum + view.items.length, 0)}
        />
        {partitions.length === 0 ? (
          <p className="kv-solo-sidedim">{t('solo.side.noMemory')}</p>
        ) : (
          partitions.map((view) => (
            <div className="kv-solo-memgroup" key={view.partition} data-partition={view.partition}>
              <div className="kv-solo-memlabel">
                {view.labelKey === null ? view.partition : t(view.labelKey)}
              </div>
              {view.items.map((item) => (
                <article
                  className="kv-solo-mem"
                  key={item.id}
                  data-testid="solo-memory-item"
                  data-pinned={item.pinned_by_user ? 'true' : 'false'}
                >
                  {item.title.trim().length > 0 ? (
                    <span className="kv-solo-memtitle">{item.title}</span>
                  ) : null}
                  {item.content.trim().length > 0 ? (
                    <p className="kv-solo-memtext">{item.content}</p>
                  ) : null}
                  <div className="kv-solo-memfoot">
                    {item.created_at > 0 ? (
                      <time className="kv-solo-memtime" data-testid="solo-memory-time">
                        {timeLabel(item.created_at)}
                      </time>
                    ) : null}
                    <span className="kv-solo-memacts">
                      {item.pinned_by_user ? (
                        <span className="kv-solo-mempin" title={t('solo.mem.pinned')}>
                          <Pin size={11} aria-hidden="true" />
                          <span className="kv-solo-sr">{t('solo.mem.pinned')}</span>
                        </span>
                      ) : (
                        <button
                          type="button"
                          className="kv-solo-memact"
                          data-testid="solo-mem-pin"
                          aria-label={t('solo.mem.pin')}
                          title={t('solo.mem.pin')}
                          disabled={memoryBusyId !== null}
                          onClick={() => {
                            onPin(item)
                          }}
                        >
                          <Pin size={11} aria-hidden="true" />
                        </button>
                      )}
                      {item.status === 'active' ? (
                        <button
                          type="button"
                          className="kv-solo-memact"
                          data-testid="solo-mem-supersede"
                          aria-label={t('solo.mem.supersede')}
                          title={t('solo.mem.supersede')}
                          disabled={memoryBusyId !== null}
                          onClick={() => {
                            onSupersede(item)
                          }}
                        >
                          <CircleSlash size={11} aria-hidden="true" />
                        </button>
                      ) : null}
                    </span>
                  </div>
                </article>
              ))}
            </div>
          ))
        )}
      </section>
    </aside>
  )
}
