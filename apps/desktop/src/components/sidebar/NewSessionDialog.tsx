/**
 * 新建 Swarm 对话（03 §2.2-2 顶部工具条）：
 * 标题 + 隔离策略（Git 用 `isolated_worktree`，只读用 `readonly_head`）。
 *
 * 提交走 `sidebarApi.createSwarmSession`（可注入），创建成功交给上层刷新
 * 会话列表并切到新会话；失败只把错误文案交给 App 的错误条，不弹二级报错屏。
 */

import { useState } from 'react'
import type { FormEvent, JSX } from 'react'
import { useT } from '@/i18n'
import type { Project, SwarmSession } from '@/types/swarm'
import { createSwarmSession } from './sidebarApi'
import type { CreateSessionInput } from './sidebarApi'

export interface NewSessionDialogProps {
  open: boolean
  project: Project | null
  onClose: () => void
  onCreated: (session: SwarmSession) => void
  onError: (message: string) => void
  /** 单测注入点；生产走真实 `POST /projects/{id}/sessions`。 */
  create?: (projectId: string, input: CreateSessionInput) => Promise<SwarmSession>
}

function defaultMode(project: Project | null): CreateSessionInput['workspaceMode'] {
  return project !== null && project.vcs_type === 'git' ? 'isolated_worktree' : 'readonly_head'
}

export default function NewSessionDialog({
  open,
  project,
  onClose,
  onCreated,
  onError,
  create = createSwarmSession,
}: NewSessionDialogProps): JSX.Element | null {
  const t = useT()
  const [title, setTitle] = useState('')
  const [mode, setMode] = useState<CreateSessionInput['workspaceMode']>(defaultMode(project))
  const [busy, setBusy] = useState(false)

  if (!open) {
    return null
  }

  const gitProject = project !== null && project.vcs_type === 'git'

  const submit = (event: FormEvent<HTMLFormElement>): void => {
    event.preventDefault()
    if (project === null || busy) {
      return
    }
    setBusy(true)
    void (async () => {
      try {
        const session = await create(project.id, {
          title: title.trim().length > 0 ? title : t('chat.untitled'),
          workspaceMode: mode,
        })
        setTitle('')
        onCreated(session)
      } catch (error) {
        onError(error instanceof Error ? error.message : String(error))
      } finally {
        setBusy(false)
      }
    })()
  }

  return (
    <form className="ds-newdialog" onSubmit={submit} data-testid="new-session-dialog">
      <div className="ds-sec-label">
        <span>{t('empty.newChat')}</span>
        <button type="button" className="ds-icon-btn" onClick={onClose} aria-label={t('common.close')}>
          ×
        </button>
      </div>

      <label className="ds-field">
        <span>{t('form.title')}</span>
        <input
          className="ds-input-text"
          value={title}
          maxLength={200}
          placeholder={t('form.titlePlaceholder')}
          data-testid="new-session-title"
          onChange={(event) => {
            setTitle(event.target.value)
          }}
        />
      </label>

      <label className="ds-field">
        <span>{t('form.workMode')}</span>
        <select
          className="ds-input-text"
          value={mode}
          data-testid="new-session-mode"
          onChange={(event) => {
            setMode(event.target.value === 'isolated_worktree' ? 'isolated_worktree' : 'readonly_head')
          }}
        >
          <option value="isolated_worktree" disabled={!gitProject}>
            {t('form.isolated')}
          </option>
          <option value="readonly_head">{t('form.readonly')}</option>
        </select>
      </label>

      {!gitProject ? <p className="ds-field-hint">{t('form.plainHint')}</p> : null}

      <div className="ds-dialog-actions">
        <button type="button" className="ds-btn-quiet" onClick={onClose}>
          {t('common.cancel')}
        </button>
        <button type="submit" className="ds-btn-primary" disabled={busy || project === null} data-testid="new-session-submit">
          {busy ? t('form.creating') : t('empty.newChat')}
        </button>
      </div>
    </form>
  )
}
