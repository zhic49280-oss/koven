import { Fragment, useEffect, useRef, useState } from 'react'
import type { JSX, ReactNode } from 'react'
import { decideApproval, type ApprovalItem } from '@/api/approvals'
import { compactSession, exportSession, pruneSession } from '@/api/chat'
import { advanceRun, type SnapshotRun } from '@/api/client'
import { forkSwarmSession, patchSessionTitle } from '@/api/sidebar'
import { useT } from '@/i18n'
import { canonicalToolName, type ChatTurn, type SwarmSession } from '@/types/swarm'
import { KovenAppIcon, KvIcon, RoleAvatar } from '@/ui/assets'
import { Badge, Button, Input, useToast } from '@/ui/primitives'
import { formatUnixTime, resolveRoleLabel } from './types'

export interface OptimisticUserMessage {
  id: string
  content: string
  created_at: number
}

export interface ChatPaneProps {
  session: SwarmSession | null
  messages: readonly ChatTurn[]
  runs: readonly SnapshotRun[]
  approvals: readonly ApprovalItem[]
  streamingText: string
  streamingReasoning?: string
  activeToolName?: string | null
  pendingResponse?: boolean
  optimisticUserMessage?: OptimisticUserMessage | null
  rightDockOpen: boolean
  onToggleRightDock: () => void
  onToggleRightDockTab?: (tab: 'swarm' | 'files' | 'diff' | 'merges' | 'terminal' | 'preview') => void
  onOpenFile: (path: string) => void
  onOpenPreview: (url: string) => void
  onOpenReferences: () => void
  onSelectForkedSession: (projectId: string, sessionId: string) => void
  onStopRun: (runId: string) => Promise<void> | void
  onSteerRun: (text: string) => Promise<void> | void
  onRefreshSessions: () => Promise<void> | void
  onRefreshSnapshot: () => Promise<void> | void
  onRefreshApprovals: () => Promise<void> | void
}

const FILE_OR_URL_REGEX =
  /(https?:\/\/[^\s"'<>`]+|(?:apps|backend|docs|scripts|src|tests)\/[A-Za-z0-9_.\-\/]+\.[A-Za-z0-9]+)/g

function renderRichContent(
  text: string,
  onOpenFile: (path: string) => void,
  onOpenPreview: (url: string) => void
): ReactNode {
  const parts = text.split(FILE_OR_URL_REGEX)
  return parts.map((part, idx) => {
    if (!part) {
      return null
    }
    if (part.startsWith('http://') || part.startsWith('https://')) {
      return (
        <button
          key={idx}
          type="button"
          className="ws-inline-link ws-inline-link--url"
          onClick={() => onOpenPreview(part)}
        >
          <KvIcon name="browser" size={11} />
          <span>{part}</span>
        </button>
      )
    }
    if (/^(?:apps|backend|docs|scripts|src|tests)\/.+\.[A-Za-z0-9]+$/.test(part)) {
      return (
        <button
          key={idx}
          type="button"
          className="ws-inline-link"
          onClick={() => onOpenFile(part)}
        >
          <KvIcon name="file-code" size={11} />
          <span>{part}</span>
        </button>
      )
    }
    return <Fragment key={idx}>{part}</Fragment>
  })
}

export function ChatPane({
  session,
  messages,
  runs,
  approvals,
  streamingText,
  streamingReasoning = '',
  activeToolName = null,
  pendingResponse = false,
  optimisticUserMessage = null,
  rightDockOpen,
  onToggleRightDock,
  onOpenFile,
  onOpenPreview,
  onOpenReferences,
  onSelectForkedSession,
  onStopRun,
  onSteerRun,
  onRefreshSessions,
  onRefreshSnapshot,
  onRefreshApprovals,
}: ChatPaneProps): JSX.Element {
  const t = useT()
  const { toast } = useToast()
  const scrollRef = useRef<HTMLDivElement | null>(null)

  const [editingTitle, setEditingTitle] = useState(false)
  const [titleDraft, setTitleDraft] = useState('')
  const [steerOpen, setSteerOpen] = useState(false)
  const [steerDraft, setSteerDraft] = useState('')
  const [busyApprovalId, setBusyApprovalId] = useState<string | null>(null)

  useEffect(() => {
    setEditingTitle(false)
    setSteerOpen(false)
  }, [session?.id])

  useEffect(() => {
    const el = scrollRef.current
    if (el) {
      el.scrollTop = el.scrollHeight
    }
  }, [messages.length, streamingText, streamingReasoning, activeToolName, pendingResponse, optimisticUserMessage?.id])

  const activeRun =
    runs.find((r) => r.phase !== 'done' && r.phase !== 'failed' && r.phase !== 'interrupted') ??
    null

  const handleRenameSubmit = async (): Promise<void> => {
    if (!session) {
      return
    }
    const next = titleDraft.trim()
    setEditingTitle(false)
    if (!next || next === session.title) {
      return
    }
    try {
      await patchSessionTitle(session.id, next)
      await onRefreshSessions()
      await onRefreshSnapshot()
    } catch (err) {
      toast({
        tone: 'danger',
        title: t('v5.ws.rename'),
        description: err instanceof Error ? err.message : String(err),
      })
    }
  }

  const handleApprovalDecision = async (
    item: ApprovalItem,
    decision: 'allow' | 'deny',
    scope: 'once' | 'session' = 'once'
  ): Promise<void> => {
    setBusyApprovalId(item.id)
    try {
      await decideApproval(item.id, { decision, scope })
      await onRefreshApprovals()
    } catch (err) {
      toast({
        tone: 'danger',
        title: t('v5.chat.approvalTitle'),
        description: err instanceof Error ? err.message : String(err),
      })
    } finally {
      setBusyApprovalId(null)
    }
  }

  if (!session) {
    return (
      <div className="ws-empty-state">
        <KvIcon name="workbench" size={24} />
        <div className="ws-empty-state__title">{t('v5.ws.selectOrCreate')}</div>
      </div>
    )
  }

  return (
    <>
      <div className="ws-stage-head">
        <div className="ws-stage-head__left">
          <KvIcon
            name={session.agent_mode === 'collab' ? 'swarm' : 'workbench'}
            size={14}
          />
          {editingTitle ? (
            <Input
              size="sm"
              value={titleDraft}
              autoFocus
              onChange={(e) => setTitleDraft(e.target.value)}
              onBlur={() => void handleRenameSubmit()}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault()
                  void handleRenameSubmit()
                } else if (e.key === 'Escape') {
                  setEditingTitle(false)
                }
              }}
              style={{ maxWidth: 260 }}
            />
          ) : (
            <button
              type="button"
              className="ws-stage-head__title"
              style={{
                border: 0,
                background: 'transparent',
                cursor: 'pointer',
                textAlign: 'left',
              }}
              onClick={() => {
                setTitleDraft(session.title || '')
                setEditingTitle(true)
              }}
              title={t('v5.ws.rename')}
            >
              {session.title || t('v5.ws.untitledSession')}
            </button>
          )}
          <Badge tone={session.agent_mode === 'collab' ? 'accent' : 'neutral'}>
            {session.agent_mode === 'collab' ? t('v5.ws.modeCollab') : t('v5.ws.modeChat')}
          </Badge>
        </div>

        <div className="ws-stage-head__tools">
          <Button size="xs" variant="ghost" onClick={onOpenReferences}>
            <KvIcon name="link-ref" size={12} />
            <span>{t('v5.chat.references')}</span>
          </Button>
          <Button
            size="xs"
            variant="ghost"
            onClick={async () => {
              const forked = await forkSwarmSession(session.id, {})
              await onRefreshSessions()
              onSelectForkedSession(forked.project_id, forked.id)
              toast({ tone: 'ok', title: t('v5.chat.forkSuccess') })
            }}
          >
            <KvIcon name="fork" size={12} />
            <span>{t('v5.ws.fork')}</span>
          </Button>
          <Button
            size="xs"
            variant="ghost"
            onClick={async () => {
              await compactSession(session.id)
              toast({ tone: 'ok', title: t('v5.chat.compactDone') })
              await onRefreshSnapshot()
            }}
          >
            <KvIcon name="compress" size={12} />
            <span>{t('v5.chat.compact')}</span>
          </Button>
          <Button
            size="xs"
            variant="ghost"
            onClick={async () => {
              await pruneSession(session.id)
              toast({ tone: 'ok', title: t('v5.chat.pruneDone') })
              await onRefreshSnapshot()
            }}
          >
            <KvIcon name="prune" size={12} />
            <span>{t('v5.chat.prune')}</span>
          </Button>
          <Button
            size="xs"
            variant="ghost"
            onClick={async () => {
              const res = await exportSession(session.id, 'md')
              toast({
                tone: 'ok',
                title: t('v5.chat.exportDone'),
                description: res.path ?? res.reason,
              })
            }}
          >
            <KvIcon name="export" size={12} />
            <span>{t('v5.chat.export')}</span>
          </Button>
          {!rightDockOpen ? (
            <Button size="xs" variant="secondary" onClick={onToggleRightDock}>
              <KvIcon name="panel-right" size={12} />
              <span>{t('v5.swarm.tabName')}</span>
            </Button>
          ) : null}
        </div>
      </div>

      <div ref={scrollRef} className="ws-chat-scroll">
        <div className="ws-chat-inner">
          {activeRun ? (
            <div className="ws-run-strip">
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
                <Badge tone="info">{activeRun.phase || t('v5.chat.runStatus')}</Badge>
                <span
                  style={{
                    fontWeight: 500,
                    color: 'var(--fg)',
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    whiteSpace: 'nowrap',
                  }}
                >
                  {activeRun.title || activeRun.goal}
                </span>
              </div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 5 }}>
                <Button
                  size="xs"
                  variant="secondary"
                  onClick={async () => {
                    await advanceRun(session.id, activeRun.id)
                    await onRefreshSnapshot()
                  }}
                >
                  <KvIcon name="play" size={11} />
                  <span>{t('v5.chat.runAdvance')}</span>
                </Button>
                <Button size="xs" variant="secondary" onClick={() => setSteerOpen((v) => !v)}>
                  <KvIcon name="guide" size={11} />
                  <span>{t('v5.chat.runSteer')}</span>
                </Button>
                <Button size="xs" variant="danger" onClick={() => void onStopRun(activeRun.id)}>
                  <KvIcon name="stop" size={11} />
                  <span>{t('v5.chat.runStop')}</span>
                </Button>
              </div>
            </div>
          ) : null}

          {activeRun && steerOpen ? (
            <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <div style={{ flex: 1 }}>
                <Input
                  value={steerDraft}
                  onChange={(e) => setSteerDraft(e.target.value)}
                  placeholder={t('v5.chat.steerPlaceholder')}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') {
                      e.preventDefault()
                      if (steerDraft.trim()) {
                        void onSteerRun(steerDraft.trim())
                        setSteerDraft('')
                        setSteerOpen(false)
                      }
                    }
                  }}
                />
              </div>
              <Button
                size="sm"
                variant="primary"
                disabled={!steerDraft.trim()}
                onClick={async () => {
                  await onSteerRun(steerDraft.trim())
                  setSteerDraft('')
                  setSteerOpen(false)
                }}
              >
                {t('v5.chat.steerSend')}
              </Button>
            </div>
          ) : null}

          {approvals.map((item) => {
            const isApproved = item.status === 'approved' || item.status === 'allowed'
            const isDenied = item.status === 'denied' || item.status === 'rejected'
            const stateClass = isApproved ? ' is-approved' : isDenied ? ' is-rejected' : ''
            const cmdPreview =
              typeof item.args?.command === 'string'
                ? item.args.command
                : JSON.stringify(item.args ?? {}, null, 2)
            return (
              <div key={item.id} className={`ws-approval-card${stateClass}`}>
                <div className="ws-approval-card__head">
                  <div style={{ display: 'flex', alignItems: 'center', gap: 7 }}>
                    <KvIcon name="shield-alert" size={14} />
                    <span style={{ fontWeight: 600, fontSize: 12 }}>
                      {t('v5.chat.approvalTitle')} · {resolveRoleLabel(item.role, t)}
                    </span>
                    <Badge tone="neutral">{canonicalToolName(item.tool_name)}</Badge>
                  </div>
                  <Badge tone={isApproved ? 'ok' : isDenied ? 'danger' : 'warn'}>
                    {item.status}
                  </Badge>
                </div>
                <div className="ws-approval-card__body">
                  {item.reason ? (
                    <div style={{ fontSize: 12, color: 'var(--fg-secondary)' }}>{item.reason}</div>
                  ) : null}
                  <pre className="ws-approval-cmd">{cmdPreview}</pre>
                  {item.status === 'pending' ? (
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                      <Button
                        size="xs"
                        variant="primary"
                        disabled={busyApprovalId === item.id}
                        onClick={() => void handleApprovalDecision(item, 'allow', 'once')}
                      >
                        <KvIcon name="check" size={12} />
                        <span>{t('v5.chat.approvalApprove')}</span>
                      </Button>
                      <Button
                        size="xs"
                        variant="secondary"
                        disabled={busyApprovalId === item.id}
                        onClick={() => void handleApprovalDecision(item, 'allow', 'session')}
                      >
                        <span>{t('v5.chat.approvalAlways')}</span>
                      </Button>
                      <Button
                        size="xs"
                        variant="danger"
                        disabled={busyApprovalId === item.id}
                        onClick={() => void handleApprovalDecision(item, 'deny', 'once')}
                      >
                        <KvIcon name="x" size={12} />
                        <span>{t('v5.chat.approvalDeny')}</span>
                      </Button>
                    </div>
                  ) : null}
                </div>
              </div>
            )
          })}

          {(() => {
            const isCollab = session.agent_mode === 'collab'
            const showOptimistic =
              optimisticUserMessage !== null &&
              !messages.some(
                (m) =>
                  m.role === 'user' &&
                  m.content === optimisticUserMessage.content &&
                  (m.created_at ?? 0) >= optimisticUserMessage.created_at - 5
              )
            const liveActive = Boolean(pendingResponse || streamingText || activeToolName)
            const showEmpty = messages.length === 0 && !showOptimistic && !liveActive

            const renderAssistantAvatar = (working = false): JSX.Element =>
              isCollab ? (
                <RoleAvatar
                  role="architect"
                  size={28}
                  status={working ? 'working' : undefined}
                  showStatus={working}
                />
              ) : (
                <span className={`ws-koven-avatar${working ? ' is-working' : ''}`}>
                  <KovenAppIcon size={28} />
                </span>
              )

            const assistantLabel = isCollab
              ? resolveRoleLabel('architect', t)
              : t('v5.chat.assistantName')

            return (
              <>
                {showEmpty ? (
                  <div className="ws-empty-state" style={{ marginTop: 32 }}>
                    {isCollab ? (
                      <RoleAvatar role="architect" size={38} status="idle" />
                    ) : (
                      <span className="ws-koven-avatar ws-koven-avatar--lg">
                        <KovenAppIcon size={38} />
                      </span>
                    )}
                    <div className="ws-empty-state__title">{t('v5.chat.emptyTitle')}</div>
                    <span>{t('v5.chat.emptyDesc')}</span>
                  </div>
                ) : (
                  messages.map((turn, idx) => {
                    const isUser = turn.role === 'user'
                    const prevTurn = idx > 0 ? messages[idx - 1] : null
                    const showCompactedDivider =
                      turn.is_compacted === 1 && prevTurn?.is_compacted !== 1

                    const toolCalls = Array.isArray(turn.tool_calls_json) ? turn.tool_calls_json : []
                    const isMainAssistant =
                      turn.role === 'assistant' || turn.role === 'architect'

                    return (
                      <Fragment key={turn.id}>
                        {showCompactedDivider ? (
                          <div className="ws-compacted-divider">
                            <span>{t('v5.chat.compactedDivider')}</span>
                          </div>
                        ) : null}
                        <div className={`ws-msg${isUser ? ' ws-msg--user' : ''}`}>
                          {!isUser ? (
                            isMainAssistant ? (
                              renderAssistantAvatar(false)
                            ) : (
                              <RoleAvatar role={turn.role} size={28} />
                            )
                          ) : null}
                          <div className="ws-msg__body">
                            <div className="ws-msg__head">
                              <span className="ws-msg__author">
                                {isUser
                                  ? t('v5.chat.you')
                                  : isMainAssistant
                                    ? assistantLabel
                                    : resolveRoleLabel(turn.role, t)}
                              </span>
                              <span className="ws-msg__meta">
                                {formatUnixTime(turn.created_at, t('v5.chat.telemetryUnknown'))}
                              </span>
                            </div>

                            {turn.content ? (
                              <div className="ws-msg__text">
                                {renderRichContent(turn.content, onOpenFile, onOpenPreview)}
                              </div>
                            ) : null}

                            {toolCalls.length > 0 ? (
                              <div className="ws-tool-list">
                                {toolCalls.map((tc, tIdx) => {
                                  const rawName =
                                    typeof tc.name === 'string'
                                      ? tc.name
                                      : typeof tc.tool_name === 'string'
                                        ? tc.tool_name
                                        : 'tool'
                                  return (
                                    <span key={tIdx} className="ws-tool-pill">
                                      <KvIcon name="terminal" size={11} />
                                      <span>{canonicalToolName(rawName)}</span>
                                    </span>
                                  )
                                })}
                              </div>
                            ) : null}
                          </div>
                        </div>
                      </Fragment>
                    )
                  })
                )}

                {showOptimistic && optimisticUserMessage ? (
                  <div className="ws-msg ws-msg--user">
                    <div className="ws-msg__body">
                      <div className="ws-msg__head">
                        <span className="ws-msg__author">{t('v5.chat.you')}</span>
                        <span className="ws-msg__meta">
                          {formatUnixTime(
                            optimisticUserMessage.created_at,
                            t('v5.chat.telemetryUnknown')
                          )}
                        </span>
                      </div>
                      <div className="ws-msg__text">
                        {renderRichContent(optimisticUserMessage.content, onOpenFile, onOpenPreview)}
                      </div>
                    </div>
                  </div>
                ) : null}

                {liveActive ? (
                  <div className="ws-msg ws-msg--live">
                    {renderAssistantAvatar(true)}
                    <div className="ws-msg__body">
                      <div className="ws-msg__head">
                        <span className="ws-msg__author">{assistantLabel}</span>
                        <span className="ws-msg__meta">
                          {activeToolName
                            ? t('v5.chat.callingTool', {
                                tool: canonicalToolName(activeToolName),
                              })
                            : t('v5.chat.streamThinking')}
                        </span>
                      </div>

                      {streamingReasoning && !streamingText ? (
                        <div className="ws-thinking-preview">
                          <div className="ws-thinking-preview__label">
                            {t('v5.chat.reasoningTitle')}
                          </div>
                          <div className="ws-thinking-preview__body">{streamingReasoning}</div>
                        </div>
                      ) : null}

                      {streamingText ? (
                        <div className="ws-msg__text">
                          {renderRichContent(streamingText, onOpenFile, onOpenPreview)}
                          <span className="ws-stream-cursor" aria-hidden="true" />
                        </div>
                      ) : activeToolName ? (
                        <div className="ws-live-status">
                          <span className="ws-thinking-dots" aria-hidden="true">
                            <i />
                            <i />
                            <i />
                          </span>
                          <span className="ws-tool-pill">
                            <KvIcon name="terminal" size={11} />
                            <span>{canonicalToolName(activeToolName)}</span>
                          </span>
                        </div>
                      ) : (
                        <div className="ws-live-status">
                          <span className="ws-thinking-dots" aria-hidden="true">
                            <i />
                            <i />
                            <i />
                          </span>
                          <span>{t('v5.chat.streamThinking')}</span>
                        </div>
                      )}
                    </div>
                  </div>
                ) : null}
              </>
            )
          })()}
        </div>
      </div>
    </>
  )
}
