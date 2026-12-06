/**
 * Mainline — `.msg / .thread / .decision / .trace` from
 * `docs/ui-redesign/koven-workspace.html`.
 *
 * Reads only real rows: `snapshot.messages` (chat turns) and `snapshot.board`
 * (collaboration board). Nothing is synthesised:
 * - a turn renders exactly its stored content (markdown for the agent, plain
 *   text for the user);
 * - a board thread renders its stored hops, newest three visible, the rest folded
 *   behind 「展开交接链」 like the mock;
 * - an unanswered `question` becomes a decision card whose answers are the
 *   question's own `meta_json.options` — the answer is delivered by the space
 *   through `steer`, and nothing is shown as answered until that call succeeds;
 * - the trace line is a real count of this round's tool calls.
 */

import { useMemo, useState } from 'react'
import type { JSX } from 'react'
import { useT } from '@/i18n'
import { renderMarkdown } from '@/components/chat/markdown'
import type { SlashLine } from '@/components/chat/slash'
import type { BoardMessage, ChatTurn } from '@/types/swarm'
import {
  boardKindKey,
  boardKindTone,
  clockLabel,
  decisionOptions,
  groupThreads,
  roleOf,
  waitedLabel,
} from './model'
import type { ThreadGroup } from './model'

export interface MainlineProps {
  messages: readonly ChatTurn[]
  board: readonly BoardMessage[]
  /** Optimistic bubble: the text was sent but the snapshot has not arrived yet. */
  pendingText?: string | null
  /** Local `/` command failures (the only lines the command log keeps). */
  localLines?: readonly SlashLine[]
  /** Deliver an answer to a board `question`. */
  onAnswer?: (question: BoardMessage, answer: string) => void
  /** 「在看板中打开」 — the studio switches to its board view. */
  onOpenBoard?: () => void
  /** Real tool-call totals for the trace line. */
  calls?: number
  files?: number | null
}

const VISIBLE_HOPS = 3

function MessageBody({ text, markdown }: { text: string; markdown: boolean }): JSX.Element {
  if (!markdown) {
    return <p className="msg-body">{text}</p>
  }
  return <div className="msg-body" dangerouslySetInnerHTML={{ __html: renderMarkdown(text) }} />
}

function ThreadCard({
  thread,
  onOpenBoard,
}: {
  thread: ThreadGroup
  onOpenBoard?: () => void
}): JSX.Element {
  const t = useT()
  const [expanded, setExpanded] = useState(false)
  const folded = thread.messages.length > VISIBLE_HOPS
  const hidden = thread.messages.length - VISIBLE_HOPS

  return (
    <article className={`thread${expanded ? ' expanded' : ''}`} data-testid="workspace-thread">
      <header className="thread-head">
        <span className="tag">{t('chat.mainline.threadTag')}</span>
        <h2>{thread.title}</h2>
        {thread.question !== null ? (
          <span className="chip chip-block">
            <i className="dot" style={{ background: 'var(--amber)' }} aria-hidden="true" />
            {t('chat.mainline.threadBlocked')}
          </span>
        ) : null}
        <span className="spacer" />
        {folded ? (
          <button
            type="button"
            className="ghost"
            aria-expanded={expanded}
            onClick={() => {
              setExpanded((open) => !open)
            }}
          >
            {expanded ? t('chat.mainline.threadCollapse') : t('chat.mainline.threadExpand')}
          </button>
        ) : null}
      </header>
      <div className="thread-body">
        {thread.messages.map((hop, index) => {
          const role = roleOf(hop.author)
          const isExtra = folded && index < hidden
          return (
            <div className={`hop${isExtra ? ' extra' : ''}`} key={`${thread.id}-${hop.seq}`}>
              <div className="hop-rail">
                <span className="pt-frame s28" data-role={role ?? undefined}>
                  <svg className="pt" viewBox="0 0 96 96" aria-hidden="true" />
                </span>
                <span className="hop-line" />
              </div>
              <div className="hop-body">
                <div className="hop-head">
                  <b>{hop.author}</b>
                  <span className={`kind ${boardKindTone(hop.kind)}`}>{t(boardKindKey(hop.kind))}</span>
                  <time>{clockLabel(hop.created_at)}</time>
                </div>
                <p>{hop.body}</p>
              </div>
            </div>
          )
        })}
      </div>
      <footer className="thread-foot">
        <span>{t('chat.mainline.hopCount', { n: thread.messages.length })}</span>
        <span className="dim">{t('chat.mainline.waited', { time: waitedLabel(thread.lastAt) })}</span>
        {onOpenBoard === undefined ? null : (
          <button type="button" className="linkbtn" onClick={onOpenBoard}>
            {t('chat.mainline.openInBoard')} ↗
          </button>
        )}
      </footer>
    </article>
  )
}

function DecisionCard({
  question,
  onAnswer,
}: {
  question: BoardMessage
  onAnswer?: (question: BoardMessage, answer: string) => void
}): JSX.Element {
  const t = useT()
  const [text, setText] = useState('')
  const [submitted, setSubmitted] = useState('')
  const options = decisionOptions(question)
  const role = roleOf(question.author)
  const answered = submitted.length > 0

  const submit = (answer: string): void => {
    const value = answer.trim()
    if (value.length === 0 || onAnswer === undefined || answered) {
      return
    }
    onAnswer(question, value)
    setSubmitted(value)
    setText('')
  }

  return (
    <section className={`decision${answered ? ' answered' : ''}`} data-testid="workspace-decision">
      <div className="decision-head">
        <b>
          <i className="dot" style={{ background: 'var(--amber)' }} aria-hidden="true" />
          {t('chat.mainline.needsYou')}
          {role === null ? null : ` · ${question.author}`}
        </b>
        {answered ? (
          <time>{t('chat.mainline.answered')}</time>
        ) : (
          <time>{t('chat.mainline.waited', { time: waitedLabel(question.created_at) })}</time>
        )}
      </div>
      <p className="q">{question.body}</p>
      <div className="answers">
        {options.map((option, index) => (
          <button
            type="button"
            key={option}
            className={`btn${index === 0 ? ' btn-primary' : ''}`}
            disabled={answered || onAnswer === undefined}
            onClick={() => {
              submit(option)
            }}
          >
            {option}
          </button>
        ))}
      </div>
      <input
        className="free"
        value={text}
        placeholder={t('chat.mainline.answerPlaceholder')}
        aria-label={t('chat.mainline.answer')}
        disabled={answered || onAnswer === undefined}
        onChange={(event) => {
          setText(event.target.value)
        }}
        onKeyDown={(event) => {
          if (event.key === 'Enter' && !event.nativeEvent.isComposing) {
            event.preventDefault()
            submit(text)
          }
        }}
      />
    </section>
  )
}

export default function Mainline({
  messages,
  board,
  pendingText = null,
  localLines = [],
  onAnswer,
  onOpenBoard,
  calls = 0,
  files = null,
}: MainlineProps): JSX.Element {
  const t = useT()
  const threads = useMemo(() => groupThreads(board), [board])
  const questions = useMemo(
    () => threads.map((thread) => thread.question).filter((item): item is BoardMessage => item !== null),
    [threads]
  )

  return (
    <>
      {messages.map((turn) => {
        const isUser = turn.role === 'user'
        return (
          <article className={`msg${isUser ? ' user' : ''}`} key={turn.id} data-turn-id={turn.id}>
            {isUser ? (
              <div className="you" aria-hidden="true">
                {t('roles.you').slice(0, 1)}
              </div>
            ) : (
              <div className="pt-frame s32" data-role="architect">
                <svg className="pt" viewBox="0 0 96 96" aria-hidden="true" />
              </div>
            )}
            <div>
              <div className="msg-head">
                <b>{isUser ? t('roles.you') : t('chat.mainline.identity.captain')}</b>
                <time>{clockLabel(turn.created_at)}</time>
              </div>
              <MessageBody text={turn.content} markdown={!isUser} />
            </div>
          </article>
        )
      })}

      {pendingText !== null ? (
        <article className="msg user" data-pending="true" data-testid="workspace-pending-msg">
          <div className="you" aria-hidden="true">
            {t('roles.you').slice(0, 1)}
          </div>
          <div>
            <div className="msg-head">
              <b>{t('roles.you')}</b>
              <time>{clockLabel(Date.now())}</time>
            </div>
            <p className="msg-body">{pendingText}</p>
          </div>
        </article>
      ) : null}

      {threads.map((thread) => (
        <ThreadCard key={thread.id} thread={thread} onOpenBoard={onOpenBoard} />
      ))}

      {questions.map((question) => (
        <DecisionCard key={question.seq} question={question} onAnswer={onAnswer} />
      ))}

      {localLines.length > 0 ? (
        <article className="msg" data-testid="workspace-command-log">
          <div className="pt-frame s32" data-role="verifier">
            <svg className="pt" viewBox="0 0 96 96" aria-hidden="true" />
          </div>
          <div>
            <div className="msg-head">
              <b>{t('ws.commandLog')}</b>
            </div>
            <div className="msg-body">
              {localLines.map((line, index) => (
                <p key={`${index}-${line.text}`} className="mono">
                  {line.text}
                </p>
              ))}
            </div>
          </div>
        </article>
      ) : null}

      {calls > 0 ? (
        <button type="button" className="trace" data-wired="false" data-testid="workspace-trace">
          <span className="lead">{t('chat.mainline.trace')}</span>
          {t('chat.mainline.traceCalls', { n: calls })}
          {files === null ? null : ` · ${t('chat.mainline.traceFiles', { n: files })}`}
          <span className="chev">{t('ws.trace.expand')}</span>
        </button>
      ) : null}
    </>
  )
}
