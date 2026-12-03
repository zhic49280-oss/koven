/**
 * 新建 Swarm 对话的「高级新建」（03 §2.2-2 顶部工具条）：
 * 标题 + 隔离策略（Git 用 `isolated_worktree`，只读用 `readonly_head`）。
 *
 * 为什么还留着这个表单：默认路径已经是「点一下即建」（Sidebar 直接调
 * `buildQuickSessionInput`），但用户偶尔需要指定标题/隔离方式，所以降级为
 * 高级入口（Ctrl+Shift+N 或侧栏「新建对话」右键），不删代码。
 *
 * 非 Git 项目：不给一句「只能只读」就完事，而是给一块可操作面板 ——
 * 「初始化 git 仓库」按钮调 `POST /projects/{id}/init-git`，成功后重新拉
 * git-status（`onGitInitialized`）并原地把「独立分支」置为可选。
 *
 * 提交走 `sidebarApi.createSwarmSession`（可注入），创建成功交给上层刷新
 * 会话列表并切到新会话；失败只把错误文案交给 App 的错误条，不弹二级报错屏。
 */

import { useState } from 'react'
import type { FormEvent, JSX } from 'react'
import { useT } from '@/i18n'
import type { Project, ProjectGitStatus, SwarmSession } from '@/types/swarm'
import { createSwarmSession, initProjectGit } from './sidebarApi'
import type { CreateSessionInput, InitGitResult } from './sidebarApi'

export interface NewSessionDialogProps {
  open: boolean
  project: Project | null
  /** 实时 Git 探测：项目列表是注册时快照，刚初始化 git 的项目要靠它解锁。 */
  gitStatus?: ProjectGitStatus | null
  onClose: () => void
  onCreated: (session: SwarmSession) => void
  onError: (message: string) => void
  /** 初始化 git 成功：由上层重新拉 git-status 与项目列表（不在本组件改全局状态）。 */
  onGitInitialized?: () => void
  /** 单测注入点；生产走真实 `POST /projects/{id}/sessions`。 */
  create?: (projectId: string, input: CreateSessionInput) => Promise<SwarmSession>
  /** 单测注入点；生产走真实 `POST /projects/{id}/init-git`。 */
  initGit?: (projectId: string) => Promise<InitGitResult>
}

function defaultMode(project: Project | null): CreateSessionInput['workspaceMode'] {
  return project !== null && project.vcs_type === 'git' ? 'isolated_worktree' : 'readonly_head'
}

export default function NewSessionDialog({
  open,
  project,
  gitStatus = null,
  onClose,
  onCreated,
  onError,
  onGitInitialized,
  create = createSwarmSession,
  initGit = initProjectGit,
}: NewSessionDialogProps): JSX.Element | null {
  const t = useT()
  const [title, setTitle] = useState('')
  const [mode, setMode] = useState<CreateSessionInput['workspaceMode']>(defaultMode(project))
  const [busy, setBusy] = useState(false)
  const [initBusy, setInitBusy] = useState(false)

  if (!open) {
    return null
  }

  // 注册快照可能是 plain，但实时探测已经是 git（用户刚点过「初始化」）→ 以实时为准。
  const gitProject = project !== null && (project.vcs_type === 'git' || gitStatus?.vcs_type === 'git')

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

  const initRepository = (): void => {
    if (project === null || initBusy) {
      return
    }
    setInitBusy(true)
    void (async () => {
      try {
        await initGit(project.id)
        // 初始化目的就是能用独立分支：直接切过去，别让用户再点一次下拉。
        setMode('isolated_worktree')
        onGitInitialized?.()
      } catch (error) {
        onError(error instanceof Error ? error.message : String(error))
      } finally {
        setInitBusy(false)
      }
    })()
  }

  return (
    <form className="ds-newdialog" onSubmit={submit} data-testid="new-session-dialog">
      <div className="ds-sec-label">
        <span>{t('newsession.advancedTitle')}</span>
        <button type="button" className="ds-icon-btn" onClick={onClose} aria-label={t('common.close')}>
          ×
        </button>
      </div>

      <p className="ds-field-hint">{t('newsession.advancedHint')}</p>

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

      {!gitProject ? (
        <div className="ds-git-init" data-testid="git-init-panel">
          <p className="ds-field-hint">{t('newsession.notGit')}</p>
          <button
            type="button"
            className="ds-btn-quiet ds-btn-sm"
            data-testid="git-init"
            disabled={initBusy || project === null}
            onClick={initRepository}
          >
            {initBusy ? t('newsession.initGitBusy') : t('newsession.initGit')}
          </button>
        </div>
      ) : null}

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
