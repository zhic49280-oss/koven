/**
 * 03 · Command approval — `docs/ui-redesign/koven-states.html` §03.
 *
 * The command, who asked and what it touches come first; the three choices are
 * ordered 本次 / 会话 / 拒绝 and "仅本次" is highlighted by default. Choosing
 * "本次运行总是允许" reveals a scope row, so one approval never becomes a silent
 * permanent grant. Denying needs a reason that goes back to the member.
 *
 * This build exposes no approval endpoint, so `onDecide` is absent: the whole
 * dialog is kept, the submit says `data-wired="false"` and stays disabled.
 */

import { useEffect, useState } from 'react'
import type { JSX } from 'react'
import Dialog from '../Dialog'
import FormField from '../FormField'
import { useToast } from '../Toast'
import { useT } from '@/i18n'

export type ApprovalDecision = 'once' | 'session' | 'deny'

export interface ApprovalMetaItem {
  label: string
  value: string
}

export interface ApprovalScope {
  id: string
  label: string
}

export interface CommandApprovalPayload {
  /** Short purpose shown in the title, already localised (e.g. 删除构建产物). */
  summary: string
  /** Command text exactly as the member asked to run it. */
  command: string
  cwd?: string
  roleLabel: string
  requesterName: string
  step?: number
  /** Real consequence lines (`影响 build/`, `已被 git 忽略 是`, ...). */
  meta?: ApprovalMetaItem[]
  /** Scope choices for "always allow this run". */
  scopes?: ApprovalScope[]
  /** Absent = no approval channel in this build. */
  onDecide?: (decision: { decision: ApprovalDecision; scopeId?: string; reason?: string }) => Promise<void> | void
}

export interface CommandApprovalDialogProps extends CommandApprovalPayload {
  open: boolean
  onClose: () => void
}

function shieldIcon(): JSX.Element {
  return (
    <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.7">
      <path d="M10 2.6 16.4 5v5c0 4-2.8 6.4-6.4 7.6C6.4 16.4 3.6 14 3.6 10V5Z" />
      <path d="M10 7v4M10 13h.01" />
    </svg>
  )
}

export default function CommandApprovalDialog({
  open,
  onClose,
  summary,
  command,
  cwd,
  roleLabel,
  requesterName,
  step,
  meta = [],
  scopes = [],
  onDecide,
}: CommandApprovalDialogProps): JSX.Element | null {
  const t = useT()
  const toast = useToast()
  const [decision, setDecision] = useState<ApprovalDecision>('once')
  const [scopeId, setScopeId] = useState(scopes[0]?.id ?? '')
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // Reset to the safe default every time it opens.
  useEffect(() => {
    if (!open) {
      setDecision('once')
      setScopeId('')
      setReason('')
      setError(null)
    }
  }, [open])

  // The design numbers the options 1 / 2 / 3 — honour that, but never steal a
  // keystroke that belongs to an input.
  useEffect(() => {
    if (!open) {
      return
    }
    const onKeyDown = (event: KeyboardEvent): void => {
      const tag = event.target instanceof HTMLElement ? event.target.tagName : ''
      if (tag === 'INPUT' || tag === 'SELECT' || tag === 'TEXTAREA') {
        return
      }
      if (event.key === '1') setDecision('once')
      if (event.key === '2') setDecision('session')
      if (event.key === '3') setDecision('deny')
    }
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('keydown', onKeyDown)
    }
  }, [open])

  if (!open) {
    return null
  }

  const wired = onDecide !== undefined
  const needsReason = decision === 'deny'
  const canSubmit = wired && !busy && (!needsReason || reason.trim().length > 0)

  const submit = (): void => {
    if (!canSubmit || onDecide === undefined) {
      return
    }
    setBusy(true)
    setError(null)
    void (async () => {
      try {
        await onDecide({
          decision,
          scopeId: decision === 'session' ? scopeId : undefined,
          reason: decision === 'deny' ? reason.trim() : undefined,
        })
        if (decision === 'deny') {
          toast.error(
            t('states.approval.deniedTitle'),
            t('states.approval.deniedDesc', { name: requesterName })
          )
        } else {
          toast.success(
            t('states.approval.allowedTitle'),
            t('states.approval.allowedDesc', { command })
          )
        }
        setBusy(false)
        onClose()
      } catch (failure) {
        setError(failure instanceof Error ? failure.message : String(failure))
        setBusy(false)
      }
    })()
  }

  const options: Array<{ id: ApprovalDecision; title: string; desc: string; key: string }> = [
    { id: 'once', title: t('states.approval.once'), desc: t('states.approval.onceDesc'), key: '1' },
    { id: 'session', title: t('states.approval.session'), desc: t('states.approval.sessionDesc'), key: '2' },
    { id: 'deny', title: t('states.approval.deny'), desc: t('states.approval.denyDesc'), key: '3' },
  ]

  return (
    <Dialog
      open={open}
      onClose={onClose}
      tone="danger"
      icon={shieldIcon()}
      title={t('states.approval.title', { summary })}
      subtitle={
        step === undefined
          ? t('states.approval.subNoStep', { role: roleLabel, name: requesterName })
          : t('states.approval.sub', { role: roleLabel, name: requesterName, step })
      }
      wide
      dismissible={!busy}
      testId="kv-command-approval"
      footerHint={t('states.approval.footHint')}
      actions={
        <>
          <button type="button" className="btn ghost" data-close="" disabled={busy} onClick={onClose}>
            {t('common.cancel')}
          </button>
          <button
            type="button"
            className={decision === 'deny' ? 'btn' : 'btn pri'}
            disabled={!canSubmit}
            data-wired={wired ? 'true' : 'false'}
            data-testid="kv-command-approval-confirm"
            onClick={submit}
          >
            {decision === 'deny' ? t('states.approval.denySubmit') : t('states.approval.allow')}
          </button>
        </>
      }
    >
      <div className="cmd">
        <span className="c">$</span> {command}
        {cwd === undefined ? null : (
          <>
            {'\n'}
            <span className="c">{t('states.approval.cwd', { cwd })}</span>
          </>
        )}
      </div>

      {meta.length === 0 ? null : (
        <div className="meta">
          {meta.map((item) => (
            <span key={item.label}>
              {item.label} <b>{item.value}</b>
            </span>
          ))}
        </div>
      )}

      <div role="radiogroup" aria-label={t('states.approval.group')} style={{ display: 'grid', gap: 6 }}>
        {options.map((option) => (
          <button
            key={option.id}
            type="button"
            className="opt"
            role="radio"
            aria-checked={decision === option.id}
            data-perm={option.id}
            onClick={() => {
              setDecision(option.id)
            }}
          >
            <span className="radio" />
            <span>
              <b>{option.title}</b>
              <small>{option.desc}</small>
            </span>
            <span className="k">{option.key}</span>
          </button>
        ))}
      </div>

      {decision === 'session' && scopes.length > 0 ? (
        <FormField
          id="kv-approval-scope"
          as="select"
          label={t('states.approval.scopeLabel')}
          value={scopeId.length > 0 ? scopeId : scopes[0]?.id ?? ''}
          options={scopes.map((scope) => ({ value: scope.id, label: scope.label }))}
          testId="kv-command-approval-scope"
          onChange={(value) => {
            setScopeId(value)
          }}
        />
      ) : null}

      {needsReason ? (
        <FormField
          id="kv-approval-reason"
          label={t('states.approval.reasonLabel')}
          required
          hint={t('states.approval.reasonHint', { name: requesterName })}
          error={reason.length > 0 && reason.trim().length === 0 ? t('states.approval.reasonPlaceholder') : null}
          value={reason}
          placeholder={t('states.approval.reasonPlaceholder')}
          autoComplete="off"
          testId="kv-command-approval-reason"
          onChange={(value) => {
            setReason(value)
          }}
        />
      ) : null}

      {wired ? null : (
        <p className="hint" data-testid="kv-unwired-note">
          {t('states.approval.unwired')}
        </p>
      )}
      {error === null ? null : <span className="hint err">{error}</span>}
    </Dialog>
  )
}
