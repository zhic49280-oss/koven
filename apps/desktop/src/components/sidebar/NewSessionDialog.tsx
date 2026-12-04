/**
 * 新建 Swarm 对话的「高级新建」（03 §2.2-2 顶部工具条）：
 * 标题 + 创建。会话级只读 / 独立分支已从界面移除，新建默认走后端 chat 模式。
 *
 * 为什么还留着这个表单：默认路径已经是「点一下即建」（Sidebar 直接调
 * `buildQuickSessionInput`），但用户偶尔需要指定标题，所以保留为高级入口
 * （Ctrl+Shift+N 或侧栏「新建对话」右键）。
 *
 * `gitStatus` / `onGitInitialized` 只为兼容 Sidebar 现有接线而保留，本组件
 * 不再读取 Git 状态，也不再提供「初始化 git 仓库」。
 *
 * 提交走 `sidebarApi.createSwarmSession`（可注入），创建成功交给上层刷新
 * 会话列表并切到新会话；失败只把错误文案交给 App 的错误条，不弹二级报错屏。
 */

import { useState } from 'react'
import type { FormEvent, JSX } from 'react'
import { useT } from '@/i18n'
import type { Project, ProjectGitStatus, SwarmSession } from '@/types/swarm'
import { createSwarmSession } from './sidebarApi'
import type { CreateSessionInput } from './sidebarApi'

export interface NewSessionDialogProps {
  open: boolean
  project: Project | null
  /** @deprecated 仅为 Sidebar 现有接线保留；本组件不再读取 Git 状态。 */
  gitStatus?: ProjectGitStatus | null
  /** 新建会话的运行模式：开发模式传 `collab`；缺省交给后端（chat）。 */
  agentMode?: 'chat' | 'collab'
  onClose: () => void
  onCreated: (session: SwarmSession) => void
  onError: (message: string) => void
  /** @deprecated 初始化 git 的入口已移除，保留仅为兼容 Sidebar 的现有 prop。 */
  onGitInitialized?: () => void
  /** 单测注入点；生产走真实 `POST /projects/{id}/sessions`。 */
  create?: (projectId: string, input: CreateSessionInput) => Promise<SwarmSession>
}

export default function NewSessionDialog({
  open,
  project,
  agentMode,
  onClose,
  onCreated,
  onError,
  create = createSwarmSession,
}: NewSessionDialogProps): JSX.Element | null {
  const t = useT()
  const [title, setTitle] = useState('')
  const [busy, setBusy] = useState(false)

  if (!open) {
    return null
  }

  const submit = (event: FormEvent<HTMLFormElement>): void => {
    event.preventDefault()
    if (project === null || busy) {
      return
    }
    setBusy(true)
    void (async () => {
      try {
        // 后端默认 agent_mode=chat（迁移 v10）：这里只传标题，不再指定会话级
        // 隔离方式；序列化会省略未定义的 workspace_mode，交给后端取默认值。
        const input = {
          title: title.trim().length > 0 ? title : t('chat.untitled'),
          ...(agentMode !== undefined ? { agentMode } : {}),
        } as CreateSessionInput
        const session = await create(project.id, input)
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
        <span>{t('newsession.advancedTitle')}</span>
        <button type="button" className="ds-icon-btn" onClick={onClose} aria-label={t('common.close')}>
          ×
        </button>
      </div>

      <p className="ds-field-hint">
        {t(agentMode === 'collab' ? 'newsession.titleHintCollab' : 'newsession.titleHint')}
      </p>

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
