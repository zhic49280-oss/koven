import { useCallback, useEffect, useState } from 'react'
import type { JSX } from 'react'
import {
  createDiffComment,
  fetchSessionDiff,
  listDiffComments,
  reviewSessionDiff,
  type DiffFile,
  type SessionDiffResponse,
} from '@/api/diff'
import { useT } from '@/i18n'
import type { DiffComment } from '@/types/swarm'
import { KvIcon } from '@/ui/assets'
import { Badge, Button, Input, useToast } from '@/ui/primitives'
import { formatUnixTime } from './types'

export interface DiffTabPaneProps {
  sessionId: string | null
  onOpenFile?: (path: string, line?: number) => void
}

export function DiffTabPane({ sessionId, onOpenFile }: DiffTabPaneProps): JSX.Element {
  const t = useT()
  const { toast } = useToast()

  const [diff, setDiff] = useState<SessionDiffResponse | null>(null)
  const [comments, setComments] = useState<DiffComment[]>([])
  const [loading, setLoading] = useState(false)
  const [activeCommentTarget, setActiveCommentTarget] = useState<{
    filePath: string
    lineNumber: number
  } | null>(null)
  const [commentDraft, setCommentDraft] = useState('')
  const [posting, setPosting] = useState(false)

  const loadAll = useCallback(async () => {
    if (!sessionId) {
      setDiff(null)
      setComments([])
      return
    }
    setLoading(true)
    try {
      const [diffResp, commentResp] = await Promise.all([
        fetchSessionDiff(sessionId),
        listDiffComments(sessionId),
      ])
      setDiff(diffResp)
      setComments(commentResp)
    } catch (err) {
      toast({
        tone: 'danger',
        title: t('v5.diff.tabName'),
        description: err instanceof Error ? err.message : String(err),
      })
    } finally {
      setLoading(false)
    }
  }, [sessionId, toast, t])

  useEffect(() => {
    void loadAll()
  }, [loadAll])

  const handleReviewFile = async (
    file: DiffFile,
    decision: 'accept' | 'reject'
  ): Promise<void> => {
    if (!sessionId) {
      return
    }
    try {
      await reviewSessionDiff(sessionId, { path: file.path, decision })
      toast({
        tone: 'ok',
        title: t('v5.diff.reviewTriggered'),
        description: file.path,
      })
      await loadAll()
    } catch (err) {
      toast({
        tone: 'danger',
        title: file.path,
        description: err instanceof Error ? err.message : String(err),
      })
    }
  }

  const handlePostComment = async (filePath: string, lineNumber: number): Promise<void> => {
    const body = commentDraft.trim()
    if (!sessionId || !body) {
      return
    }
    setPosting(true)
    try {
      const created = await createDiffComment(sessionId, {
        file_path: filePath,
        line_number: lineNumber,
        body,
      })
      setComments((prev) => [...prev, created])
      setCommentDraft('')
      setActiveCommentTarget(null)
    } catch (err) {
      toast({
        tone: 'danger',
        title: t('v5.diff.comments'),
        description: err instanceof Error ? err.message : String(err),
      })
    } finally {
      setPosting(false)
    }
  }

  if (!sessionId) {
    return (
      <div className="ws-empty-state">
        <KvIcon name="diff" size={18} />
        <span>{t('v5.diff.noDiff')}</span>
      </div>
    )
  }

  const files = diff?.files ?? []

  return (
    <div style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
      <div className="ws-pane-toolbar">
        <div className="ws-pane-toolbar__left">
          <Badge tone={files.length > 0 ? 'info' : 'neutral'}>
            {t('v5.diff.changedFiles', { count: files.length })}
          </Badge>
          {diff?.truncated ? <Badge tone="warn">truncated</Badge> : null}
        </div>
        <div className="ws-pane-toolbar__right">
          <Button size="xs" variant="ghost" onClick={() => void loadAll()}>
            <KvIcon name="refresh" size={12} />
            <span>{t('v5.diff.refresh')}</span>
          </Button>
        </div>
      </div>

      <div className="ws-pane-scroll">
        {loading ? (
          <div className="ws-empty-state">{t('common.loading')}</div>
        ) : files.length === 0 ? (
          <div className="ws-empty-state">
            <KvIcon name="diff" size={18} />
            <span>{diff?.reason || t('v5.diff.noDiff')}</span>
          </div>
        ) : (
          files.map((file) => {
            const fileComments = comments.filter((c) => c.file_path === file.path)
            const isDraftingForFile = activeCommentTarget?.filePath === file.path
            return (
              <div key={file.path} className="ws-diff-card">
                <div className="ws-diff-card__head">
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
                    <button
                      type="button"
                      className="ws-inline-link"
                      onClick={() => onOpenFile?.(file.path)}
                    >
                      <KvIcon name="file-code" size={12} />
                      <span>{file.path}</span>
                    </button>
                    <Badge tone="neutral">{file.status}</Badge>
                    <span className="kv-mono" style={{ fontSize: 11, color: 'var(--status-ok)' }}>
                      +{file.additions}
                    </span>
                    <span className="kv-mono" style={{ fontSize: 11, color: 'var(--status-danger)' }}>
                      -{file.deletions}
                    </span>
                  </div>
                  <div style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                    <Button
                      size="xs"
                      variant="ghost"
                      onClick={() =>
                        setActiveCommentTarget({ filePath: file.path, lineNumber: 0 })
                      }
                    >
                      <KvIcon name="message-link" size={12} />
                      <span>{t('v5.diff.comments')}</span>
                    </Button>
                    <Button
                      size="xs"
                      variant="ghost"
                      onClick={() => void handleReviewFile(file, 'accept')}
                    >
                      <KvIcon name="check" size={12} />
                    </Button>
                    <Button
                      size="xs"
                      variant="ghost"
                      onClick={() => void handleReviewFile(file, 'reject')}
                    >
                      <KvIcon name="x" size={12} />
                    </Button>
                  </div>
                </div>

                {file.binary ? (
                  <div style={{ padding: 10, fontSize: 12, color: 'var(--muted)' }}>
                    {t('v5.files.binaryNotice')}
                  </div>
                ) : (
                  file.hunks.map((hunk, hIdx) => (
                    <div key={`${file.path}-${hIdx}`}>
                      <div
                        className="kv-mono"
                        style={{
                          padding: '3px 10px',
                          fontSize: 11,
                          background: 'var(--surface-recessed)',
                          color: 'var(--muted)',
                        }}
                      >
                        {hunk.header}
                      </div>
                      {hunk.lines.map((line, lIdx) => {
                        const lineNo = line.new || line.old || 0
                        const cls =
                          line.kind === 'add'
                            ? 'ws-diff-line ws-diff-line--add is-clickable'
                            : line.kind === 'delete'
                              ? 'ws-diff-line ws-diff-line--del is-clickable'
                              : 'ws-diff-line is-clickable'
                        return (
                          <div
                            key={`${hIdx}-${lIdx}`}
                            className={cls}
                            onClick={() =>
                              setActiveCommentTarget({ filePath: file.path, lineNumber: lineNo })
                            }
                          >
                            <span className="ws-diff-line__ln">{lineNo > 0 ? lineNo : ''}</span>
                            <span className="ws-diff-line__code">
                              {line.kind === 'add' ? '+ ' : line.kind === 'delete' ? '- ' : '  '}
                              {line.text}
                            </span>
                          </div>
                        )
                      })}
                    </div>
                  ))
                )}

                {fileComments.map((comment) => (
                  <div key={comment.id} className="ws-annotation-box">
                    <Badge tone="info">
                      {comment.line_number > 0
                        ? t('v5.diff.lineLabel', { line: comment.line_number })
                        : file.path}
                    </Badge>
                    <div style={{ flex: 1, minWidth: 0 }}>
                      <div style={{ fontSize: 11, color: 'var(--muted)', marginBottom: 2 }}>
                        {comment.author} ·{' '}
                        {formatUnixTime(comment.created_at, t('v5.chat.telemetryUnknown'))}
                      </div>
                      <div style={{ color: 'var(--fg)' }}>{comment.body}</div>
                    </div>
                  </div>
                ))}

                {isDraftingForFile ? (
                  <div className="ws-diff-comment-form">
                    <Badge tone="neutral">
                      {activeCommentTarget.lineNumber > 0
                        ? t('v5.diff.lineLabel', { line: activeCommentTarget.lineNumber })
                        : file.path}
                    </Badge>
                    <div style={{ flex: 1 }}>
                      <Input
                        value={commentDraft}
                        onChange={(e) => setCommentDraft(e.target.value)}
                        placeholder={t('v5.diff.commentPlaceholder')}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter' && !e.shiftKey) {
                            e.preventDefault()
                            void handlePostComment(file.path, activeCommentTarget.lineNumber)
                          }
                        }}
                      />
                    </div>
                    <Button
                      size="sm"
                      variant="primary"
                      disabled={posting || !commentDraft.trim()}
                      onClick={() =>
                        void handlePostComment(file.path, activeCommentTarget.lineNumber)
                      }
                    >
                      {t('v5.diff.submitComment')}
                    </Button>
                  </div>
                ) : null}
              </div>
            )
          })
        )}
      </div>
    </div>
  )
}
