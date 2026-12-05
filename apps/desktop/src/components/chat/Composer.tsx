/**
 * 中栏多模态输入区（03 §2.3-4）：
 * - `Ctrl+V` 粘贴截图 / 拖拽 / 「+」菜单选择文件 → 图片立即 `POST /projects/{id}/attachments`；
 * - 上传成功只保留附件引用（缩略图用本地 objectURL），消息正文绝不带 Base64；
 * - 非图片文件只保留引用（chip 展示文件名，不预览）；文件夹路径 / URL 作为文本插入输入框；
 * - `Enter` 发送、`Shift+Enter` 换行；发送成功回调让上层拉 snapshot 校准。
 */

import { useEffect, useRef, useState } from 'react'
import type { ChangeEvent, ClipboardEvent, CSSProperties, DragEvent, JSX, KeyboardEvent } from 'react'
import { useT } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import ModelPicker from './ModelPicker'
import type { ModelSelection } from './ModelPicker'
import type { ModelPickerValue } from '../settings/ModelPicker'
import type { AttachmentRef } from './chatApi'
import {
  buildTurnBody,
  compactSession,
  exportSession,
  fetchProjectFiles,
  fetchProviderModels,
  fetchSessionUsage,
  pruneSession,
  refreshModelCatalog,
  sendTurn,
  uploadAttachment,
} from './chatApi'
import { filterProjectFiles, findMentionToken, insertMention } from './mentions'
import type { MentionToken } from './mentions'
import {
  findSlashCommand,
  filterSlashCommands,
  moveSlashIndex,
  parseSlashCommand,
  slashQuery,
} from './slash'
import type {
  SlashApi,
  SlashCommandInput,
  SlashCommandSpec,
  SlashContext,
  SlashLine,
  SlashModelOption,
  SlashResult,
} from './slash'
import {
  appendTextEntry,
  createLocalFileRef,
  createPreviewUrl,
  fileFromClipboardPng,
  imageFilesFromList,
  isImageFile,
  revokePreviewUrl,
} from './attachments'

interface Draft {
  ref: AttachmentRef
  previewUrl: string | null
  /** 非图片附件只展示文件名，不进预览。 */
  name: string
  image: boolean
}

export interface ComposerProps {
  projectId: string | null
  sessionId: string | null
  /**
   * 草稿正文：由上层按会话保存（P4）。Composer 不再自己持有正文状态，否则
   * 所有会话会共用同一个输入框内容。
   */
  value: string
  onChange: (next: string) => void
  /** `/new`：开一条新对话；项目由上层决定（没有项目时上层给提示）。 */
  onNewChat?: () => void
  /** 当前 run 是否在跑：为真时只显示「停止」；Enter 仍可向当前轮发引导。 */
  runActive?: boolean
  onSent: () => void
  onError: (message: string) => void
  /** 乐观气泡：消息发出前先把文字放进列表，避免「点了没反应」。 */
  onOptimistic?: (text: string) => void
  /** 停止当前运行。 */
  onStop?: () => void
  /** 运行中继续发消息 = 引导（steer），不是开新一轮。 */
  onSteer?: (text: string) => Promise<void> | void
  /** 单测注入点；生产走真实 multipart 上传。 */
  upload?: (file: File) => Promise<AttachmentRef>
  /** 单测注入点；生产走 `POST /sessions/{id}/turns`。 */
  send?: typeof sendTurn
  /** 切换「供应商 + 模型」后回调；不改变发送签名。 */
  onModelChange?: (selection: ModelSelection) => void
  /** 切换思考等级后回调；默认 medium。 */
  onReasoningChange?: (level: ReasoningLevel) => void
  /** 单测注入点；生产走 `GET /projects/{id}/files`。 */
  files?: (projectId: string, query: string, signal?: AbortSignal) => Promise<string[]>
  /** 单测注入点：覆盖 `/usage`、`/models`、`/refresh`、`/export` 的后端调用。 */
  slashApi?: Partial<SlashApi>
  /**
   * 命令结果作为**本地系统行**交给上层渲染（ok=false 用错误样式）。
   * 未提供时失败回落到 `onError`，保证失败不静默。
   */
  onLocalLine?: (line: SlashLine) => void
}

// Run-mode pills (collab / goal) were removed: the backend picks the loop from
// the session's agent_mode, so the composer no longer sends `mode`.

/** 思考等级与后端 reasoning_effort 的取值保持一致。 */
export type ReasoningLevel = 'low' | 'medium' | 'high'

const REASONING_LEVELS: ReadonlyArray<{ id: ReasoningLevel; labelKey: MessageKey }> = [
  { id: 'low', labelKey: 'composer.reasoning.low' },
  { id: 'medium', labelKey: 'composer.reasoning.medium' },
  { id: 'high', labelKey: 'composer.reasoning.high' },
]

/** 圆形「+」按钮：只借几何内联样式，颜色/边框继续走 ds 主题变量。 */
const ATTACH_BUTTON_STYLE: CSSProperties = {
  width: 24,
  height: 24,
  padding: 0,
  borderRadius: '999px',
  justifyContent: 'center',
  fontSize: 16,
  lineHeight: 1,
}

/** 附件菜单浮层：复用 ds 卡片变量，不新增全局 CSS。 */
const MENU_PANEL_STYLE: CSSProperties = {
  position: 'absolute',
  top: 'calc(100% + 4px)',
  left: 0,
  zIndex: 20,
  display: 'flex',
  flexDirection: 'column',
  gap: 2,
  minWidth: 176,
  padding: 4,
  border: 'var(--card-border)',
  borderRadius: 'var(--card-r-sm)',
  background: 'var(--ds-surface-0)',
  boxShadow: 'var(--ds-shadow-2)',
}

const MENU_ITEM_STYLE: CSSProperties = {
  width: '100%',
  justifyContent: 'flex-start',
  whiteSpace: 'nowrap',
}

export interface MentionMenuProps {
  items: string[]
  activeIndex: number
  loading: boolean
  onPick: (path: string) => void
}

/** `@file` 补全浮层：只渲染后端列举 + 纯函数过滤后的真实路径。 */
export function MentionMenu({ items, activeIndex, loading, onPick }: MentionMenuProps): JSX.Element {
  const t = useT()
  return (
    <div
      className="ds-mention-menu"
      role="listbox"
      aria-label={t('composer.mention.label')}
      data-testid="mention-menu"
    >
      {loading && items.length === 0 ? (
        <div className="ds-mention-empty" data-testid="mention-loading">
          {t('composer.mention.loading')}
        </div>
      ) : null}
      {!loading && items.length === 0 ? (
        <div className="ds-mention-empty" data-testid="mention-empty">
          {t('composer.mention.empty')}
        </div>
      ) : null}
      {items.map((path, index) => (
        <button
          key={path}
          type="button"
          role="option"
          aria-selected={index === activeIndex}
          className={`ds-mention-option${index === activeIndex ? ' is-active' : ''}`}
          data-testid="mention-option"
          onMouseDown={(event) => {
            // 保持 textarea 焦点，避免 blur 先把列表收起来。
            event.preventDefault()
          }}
          onClick={() => {
            onPick(path)
          }}
        >
          {path}
        </button>
      ))}
    </div>
  )
}

function describe(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
}

export default function Composer({
  projectId,
  sessionId,
  value,
  onChange,
  onNewChat,
  runActive = false,
  onSent,
  onError,
  onOptimistic,
  onStop,
  onSteer,
  upload,
  send = sendTurn,
  onModelChange,
  onReasoningChange,
  files,
  slashApi,
  onLocalLine,
}: ComposerProps): JSX.Element {
  const t = useT()
  // 正文不受控在本组件：value/onChange 由上层按会话维护（P4）。
  // 思考等级是输入区偏好，默认 medium 与后端角色配置默认值一致。
  const [reasoning, setReasoning] = useState<ReasoningLevel>('medium')
  // `/model` 需要知道可选模型：由底部 ModelPicker 加载完成后回填。
  const [modelOptions, setModelOptions] = useState<SlashModelOption[]>([])
  // 受控的模型选择：`null` 表示仍用 ModelPicker 自己的默认（首个启用的默认模型）。
  const [modelSelection, setModelSelection] = useState<ModelPickerValue | null>(null)
  const [drafts, setDrafts] = useState<Draft[]>([])
  const [uploading, setUploading] = useState(0)
  const [sending, setSending] = useState(false)
  const [menuOpen, setMenuOpen] = useState(false)
  const [urlValue, setUrlValue] = useState<string | null>(null)
  // @file 补全（B-A6）：token 定位 + 后端目录列举后的过滤结果。
  const [mention, setMention] = useState<MentionToken | null>(null)
  const [mentionFiles, setMentionFiles] = useState<string[]>([])
  const [mentionIndex, setMentionIndex] = useState(0)
  const [mentionLoading, setMentionLoading] = useState(false)
  // `/` 命令补全：输入以 `/` 开头且还没写参数时展开（P5）。
  const slashToken = slashQuery(value)
  const slashItems = slashToken === null ? [] : filterSlashCommands(slashToken)
  const [slashIndex, setSlashIndex] = useState(0)
  const imageInput = useRef<HTMLInputElement | null>(null)
  const anyFileInput = useRef<HTMLInputElement | null>(null)
  const menuRoot = useRef<HTMLSpanElement | null>(null)
  const textarea = useRef<HTMLTextAreaElement | null>(null)
  // 命令异步执行时需要判断「用户有没有在等待期间重新输入」，闭包里的 value 会过期。
  const valueRef = useRef(value)
  valueRef.current = value

  // 新建/切换会话后立刻能打字：输入框从禁用变可用时把焦点交过去。
  // 为什么不是 autoFocus：Composer 只在应用启动时挂载一次，那时还没有会话。
  useEffect(() => {
    if (sessionId !== null) {
      textarea.current?.focus()
    }
  }, [sessionId])

  // 点击菜单外部或按 Esc 收起；URL 输入面板也一并复位。
  useEffect(() => {
    if (!menuOpen) {
      return
    }
    const handlePointerDown = (event: globalThis.MouseEvent): void => {
      const root = menuRoot.current
      if (root !== null && event.target instanceof Node && root.contains(event.target)) {
        return
      }
      setMenuOpen(false)
      setUrlValue(null)
    }
    const handleEscape = (event: globalThis.KeyboardEvent): void => {
      if (event.key === 'Escape') {
        setMenuOpen(false)
        setUrlValue(null)
      }
    }
    document.addEventListener('mousedown', handlePointerDown)
    document.addEventListener('keydown', handleEscape)
    return () => {
      document.removeEventListener('mousedown', handlePointerDown)
      document.removeEventListener('keydown', handleEscape)
    }
  }, [menuOpen])

  // @file 补全：token 变化时按当前 query 读一次后端目录列举；失败静默回空。
  useEffect(() => {
    if (mention === null || projectId === null) {
      setMentionFiles([])
      setMentionLoading(false)
      return
    }
    let live = true
    const controller = typeof AbortController === 'undefined' ? null : new AbortController()
    setMentionFiles([])
    setMentionLoading(true)
    // 目录列举是同步 IO：连续敲字时防抖，避免每键都扫一遍项目树。
    const timer = setTimeout(() => {
      void (files ?? fetchProjectFiles)(projectId, mention.query, controller?.signal ?? undefined)
        .then((paths) => {
          if (!live) {
            return
          }
          setMentionFiles(filterProjectFiles(paths, mention.query))
          setMentionIndex(0)
        })
        .catch(() => {
          if (live) {
            setMentionFiles([])
          }
        })
        .finally(() => {
          if (live) {
            setMentionLoading(false)
          }
        })
    }, 120)
    return () => {
      live = false
      clearTimeout(timer)
      controller?.abort()
    }
  }, [mention, projectId, files])

  const canSend =
    sessionId !== null && !sending && uploading === 0 && (value.trim().length > 0 || drafts.length > 0)

  /**
   * 图片走既有上传链路；非图片只生成引用。
   * `imagesOnly` 保留粘贴/拖拽的旧语义（只收图片并给出提示）。
   */
  const addFiles = async (files: File[], imagesOnly: boolean): Promise<void> => {
    if (projectId === null || sessionId === null || files.length === 0) {
      return
    }
    const imageFiles = imageFilesFromList(files)
    if (imagesOnly && imageFiles.length === 0) {
      onError(t('composer.imageOnly'))
      return
    }
    const otherFiles = imagesOnly ? [] : files.filter((file) => !isImageFile(file))

    setUploading((count) => count + imageFiles.length)
    for (const file of imageFiles) {
      try {
        const ref =
          upload !== undefined
            ? await upload(file)
            : await uploadAttachment(file, { projectId, sessionId })
        setDrafts((current) => [
          ...current,
          { ref, previewUrl: createPreviewUrl(file), name: file.name, image: true },
        ])
      } catch (error) {
        onError(describe(error))
      } finally {
        setUploading((count) => Math.max(0, count - 1))
      }
    }

    // 非图片附件只存引用：不进预览、不发上传请求，消息里只带 id/mime。
    for (const file of otherFiles) {
      setDrafts((current) => [
        ...current,
        { ref: createLocalFileRef(file), previewUrl: null, name: file.name, image: false },
      ])
    }
  }

  const handlePaste = (event: ClipboardEvent<HTMLTextAreaElement>): void => {
    const files = imageFilesFromList(event.clipboardData.files)
    if (files.length > 0) {
      event.preventDefault()
      void addFiles(files, true)
      return
    }
    // Windows CF_DIB：网页 paste 可能既无文件也无文本，走 Electron 主进程兜底。
    if (event.clipboardData.getData('text').length > 0) {
      return
    }
    void (async () => {
      const bridge = typeof window === 'undefined' ? undefined : window.ds
      if (bridge === undefined || typeof bridge.readClipboardImage !== 'function') {
        return
      }
      try {
        const bytes = await bridge.readClipboardImage()
        if (bytes !== null) {
          event.preventDefault()
          await addFiles([fileFromClipboardPng(bytes)], true)
        }
      } catch (error) {
        onError(describe(error))
      }
    })()
  }

  const handleDrop = (event: DragEvent<HTMLDivElement>): void => {
    event.preventDefault()
    void addFiles(Array.from(event.dataTransfer.files), true)
  }

  const handleImagePicker = (event: ChangeEvent<HTMLInputElement>): void => {
    const picked = event.target.files === null ? [] : Array.from(event.target.files)
    event.target.value = ''
    void addFiles(picked, true)
  }

  const handleAnyFilePicker = (event: ChangeEvent<HTMLInputElement>): void => {
    const picked = event.target.files === null ? [] : Array.from(event.target.files)
    event.target.value = ''
    void addFiles(picked, false)
  }

  const removeDraft = (index: number): void => {
    setDrafts((current) => {
      const next = [...current]
      const [removed] = next.splice(index, 1)
      revokePreviewUrl(removed.previewUrl)
      return next
    })
  }

  /** 文件夹路径 / URL 作为文本附件插入，不产生上传请求。 */
  const insertTextEntry = (entry: string): void => {
    onChange(appendTextEntry(value, entry))
    textarea.current?.focus()
  }

  const closeMention = (): void => {
    setMention(null)
    setMentionFiles([])
  }

  /** 输入变化时重新定位 @token；token 消失就立刻收起补全列表。 */
  const handleTextChange = (event: ChangeEvent<HTMLTextAreaElement>): void => {
    const next = event.target.value
    onChange(next)
    setSlashIndex(0)
    const caret = event.target.selectionStart ?? next.length
    const token = findMentionToken(next, caret)
    if (token === null) {
      closeMention()
      return
    }
    setMention(token)
    setMentionIndex(0)
  }

  /** 选中补全项：用 `@相对路径 ` 替换 token，并把光标放到路径之后。 */
  const pickMention = (path: string): void => {
    if (mention === null) {
      return
    }
    const next = insertMention(value, mention, path)
    onChange(next.text)
    closeMention()
    const element = textarea.current
    if (element !== null) {
      const caret = next.caret
      const place = (): void => {
        element.focus()
        element.setSelectionRange(caret, caret)
      }
      if (typeof window !== 'undefined' && typeof window.requestAnimationFrame === 'function') {
        window.requestAnimationFrame(place)
      } else {
        place()
      }
    }
  }

  const pickFolder = async (): Promise<void> => {
    setMenuOpen(false)
    const bridge = typeof window === 'undefined' ? undefined : window.ds
    if (bridge === undefined || typeof bridge.pickDirectory !== 'function') {
      onError(t('composer.folderUnavailable'))
      return
    }
    try {
      const path = await bridge.pickDirectory()
      if (path !== null && path.trim().length > 0) {
        insertTextEntry(path)
      }
    } catch (error) {
      onError(describe(error))
    }
  }

  const pasteImage = async (): Promise<void> => {
    setMenuOpen(false)
    const bridge = typeof window === 'undefined' ? undefined : window.ds
    if (bridge === undefined || typeof bridge.readClipboardImage !== 'function') {
      onError(t('composer.pasteUnavailable'))
      return
    }
    try {
      const bytes = await bridge.readClipboardImage()
      if (bytes === null) {
        onError(t('composer.pasteEmpty'))
        return
      }
      await addFiles([fileFromClipboardPng(bytes)], true)
    } catch (error) {
      onError(describe(error))
    }
  }

  const submitUrl = (event: { preventDefault: () => void }): void => {
    event.preventDefault()
    if (urlValue === null) {
      return
    }
    const link = urlValue.trim()
    if (link.length === 0) {
      return
    }
    insertTextEntry(link)
    setUrlValue(null)
    setMenuOpen(false)
  }

  /** 清空待发附件：撤销本地的 objectURL，避免内存泄漏。 */
  const clearAttachmentDrafts = (): void => {
    for (const draft of drafts) {
      revokePreviewUrl(draft.previewUrl)
    }
    setDrafts([])
  }

  /**
   * 所有 `/` 命令都走注册表：`Composer` 不再按 id 写分支。
   *
   * 先清空输入框再 `await`，后端慢也不会卡住继续打字；需要参数的命令失败时，
   * 只有输入框仍为空才把原行放回（不吞用户输入）。结果作为本地系统行交出。
   */
  const runSlashCommand = (command: SlashCommandInput): void => {
    const spec = findSlashCommand(command.id)
    if (spec === null) {
      return
    }
    const executed = value
    onChange('')
    closeMention()
    const selectedOption =
      modelSelection === null
        ? modelOptions[0]
        : modelOptions.find((item: SlashModelOption) => item.providerId === modelSelection.providerId)
    const provider =
      selectedOption === undefined
        ? null
        : { id: selectedOption.providerId, name: selectedOption.providerName }
    const ctx: SlashContext = {
      arg: command.arg,
      sessionId,
      t,
      runActive,
      modelOptions,
      currentProvider: provider,
      selectModel: (option) => {
        setModelSelection({ providerId: option.providerId, model: option.model })
        onModelChange?.({
          providerId: option.providerId,
          providerName: option.providerName,
          model: option.model,
        })
      },
      newChat: () => {
        if (onNewChat === undefined) {
          return false
        }
        onNewChat()
        return true
      },
      clearComposer: () => {
        clearAttachmentDrafts()
      },
      api: {
        usage: slashApi?.usage ?? fetchSessionUsage,
        providerModels: slashApi?.providerModels ?? fetchProviderModels,
        refresh: slashApi?.refresh ?? refreshModelCatalog,
        exportSession: slashApi?.exportSession ?? exportSession,
        compact: slashApi?.compact ?? compactSession,
        prune: slashApi?.prune ?? pruneSession,
      },
    }
    const deliver = (result: SlashResult): void => {
      if (result.message.length === 0) {
        return
      }
      if (onLocalLine !== undefined) {
        onLocalLine({ text: result.message, ok: result.ok })
      } else if (!result.ok) {
        // 没有系统行落点时至少走错误提示，绝不静默。
        onError(result.message)
      }
    }
    void spec
      .run(ctx)
      .then((result) => {
        if (!result.ok && spec.needsArg && valueRef.current.trim().length === 0) {
          onChange(executed)
        }
        deliver(result)
      })
      .catch((error: unknown) => {
        const message = describe(error)
        if (onLocalLine !== undefined) {
          onLocalLine({ text: message, ok: false })
        } else {
          onError(message)
        }
      })
  }

  /** 点补全菜单：无参数命令直接执行；`/model` 先把命令写进输入框等参数。 */
  const pickSlash = (command: SlashCommandSpec): void => {
    if (command.needsArg) {
      onChange(`/${command.name} `)
      textarea.current?.focus()
      return
    }
    runSlashCommand({ id: command.id, arg: '' })
  }

  const submit = (): void => {
    // 补全菜单还开着时，Enter / 点发送 = 确认当前高亮的命令，绝不把 `/` 当消息发出。
    if (slashItems.length > 0) {
      pickSlash(slashItems[Math.min(slashIndex, slashItems.length - 1)] ?? slashItems[0])
      return
    }
    // 命令在发送前拦截：认识的三条命令只在本地执行，不发到引擎。
    const command = parseSlashCommand(value)
    if (command !== null) {
      runSlashCommand(command)
      return
    }
    if (!canSend || sessionId === null) {
      return
    }
    // 运行中唯一可见按钮是「停止」，发送按钮不渲染；键盘 Enter 仍复用
    // 下面的 steer 分支向当前这轮补充引导，不新开一轮。
    const payload = value.trim()
    const body = buildTurnBody(payload, drafts.map((draft) => draft.ref))
    const pendingDrafts = drafts
    setSending(true)
    // 先把输入区的状态清掉并上屏，再发请求：慢的时候用户也能看到自己发出去了。
    onChange('')
    setDrafts([])
    closeMention()
    for (const draft of pendingDrafts) {
      revokePreviewUrl(draft.previewUrl)
    }
    onOptimistic?.(payload)

    void (async () => {
      try {
        if (runActive && onSteer !== undefined) {
          // 运行中继续发消息 = 引导当前这轮，而不是开新一轮。
          await onSteer(payload)
        } else {
          await send(sessionId, body)
        }
        onSent()
      } catch (error) {
        // 发失败绝不吞掉用户输入：文字放回输入框，并如实报错。
        onChange(value.length > 0 ? value : payload)
        onError(describe(error))
      } finally {
        setSending(false)
      }
    })()
  }

  const handleKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>): void => {
    // `/` 命令菜单优先：方向键移动、Enter/Tab 确认、Esc 收起。
    if (slashItems.length > 0) {
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        event.preventDefault()
        const delta = event.key === 'ArrowDown' ? 1 : -1
        setSlashIndex((current: number) => moveSlashIndex(current, delta, slashItems.length))
        return
      }
      if (event.key === 'Enter' || event.key === 'Tab') {
        event.preventDefault()
        pickSlash(slashItems[Math.min(slashIndex, slashItems.length - 1)] ?? slashItems[0])
        return
      }
      if (event.key === 'Escape') {
        event.preventDefault()
        onChange('')
        return
      }
    }
    // @file 列表优先吃掉方向键 / Enter / Tab / Esc；否则 Enter 仍然是发送。
    if (mention !== null) {
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        event.preventDefault()
        const total = mentionFiles.length
        if (total > 0) {
          const delta = event.key === 'ArrowDown' ? 1 : -1
          setMentionIndex((current) => (current + delta + total) % total)
        }
        return
      }
      if ((event.key === 'Enter' || event.key === 'Tab') && mentionFiles.length > 0) {
        event.preventDefault()
        pickMention(mentionFiles[Math.min(mentionIndex, mentionFiles.length - 1)] ?? mentionFiles[0])
        return
      }
      if (event.key === 'Escape') {
        event.preventDefault()
        closeMention()
        return
      }
    }
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault()
      submit()
    }
  }

  return (
    <div className="ds-composer" data-testid="composer">
      {/* row 1: attach menu only — run-mode pills removed, backend picks per session */}
      <div className="ds-composer-modes">
        <span ref={menuRoot} style={{ position: 'relative', display: 'inline-flex' }}>
          <button
            type="button"
            className="ds-btn-quiet ds-btn-sm"
            style={ATTACH_BUTTON_STYLE}
            onClick={() => {
              if (menuOpen) {
                setUrlValue(null)
                setMenuOpen(false)
              } else {
                setMenuOpen(true)
              }
            }}
            disabled={sessionId === null}
            aria-haspopup="menu"
            aria-expanded={menuOpen}
            aria-label={t('composer.attachMenu')}
            title={t('composer.attachMenu')}
            data-testid="composer-attach"
          >
            +
          </button>
          {menuOpen ? (
            <div role="menu" data-testid="composer-attach-menu" style={MENU_PANEL_STYLE}>
              <button
                type="button"
                role="menuitem"
                className="ds-btn-quiet ds-btn-sm"
                style={MENU_ITEM_STYLE}
                onClick={() => {
                  setMenuOpen(false)
                  setUrlValue(null)
                  anyFileInput.current?.click()
                }}
              >
                {t('composer.menu.file')}
              </button>
              <button
                type="button"
                role="menuitem"
                className="ds-btn-quiet ds-btn-sm"
                style={MENU_ITEM_STYLE}
                onClick={() => {
                  void pickFolder()
                }}
              >
                {t('composer.menu.folder')}
              </button>
              <button
                type="button"
                role="menuitem"
                className="ds-btn-quiet ds-btn-sm"
                style={MENU_ITEM_STYLE}
                onClick={() => {
                  setMenuOpen(false)
                  setUrlValue(null)
                  imageInput.current?.click()
                }}
              >
                {t('composer.menu.image')}
              </button>
              <button
                type="button"
                role="menuitem"
                className="ds-btn-quiet ds-btn-sm"
                style={MENU_ITEM_STYLE}
                onClick={() => {
                  void pasteImage()
                }}
              >
                {t('composer.menu.paste')}
              </button>
              <button
                type="button"
                role="menuitem"
                className="ds-btn-quiet ds-btn-sm"
                style={MENU_ITEM_STYLE}
                onClick={() => {
                  setUrlValue('')
                }}
              >
                {t('composer.menu.url')}
              </button>
              {urlValue !== null ? (
                <form
                  onSubmit={submitUrl}
                  style={{
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 4,
                    padding: 4,
                    borderTop: '1px solid var(--ds-border)',
                  }}
                >
                  <input
                    className="ds-input-text"
                    style={{ minWidth: 0 }}
                    value={urlValue}
                    placeholder={t('composer.urlPlaceholder')}
                    aria-label={t('composer.urlPlaceholder')}
                    autoFocus
                    onChange={(event) => {
                      setUrlValue(event.target.value)
                    }}
                  />
                  <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 4 }}>
                    <button
                      type="button"
                      className="ds-btn-quiet ds-btn-sm"
                      onClick={() => {
                        setUrlValue(null)
                      }}
                    >
                      {t('composer.urlCancel')}
                    </button>
                    <button
                      type="submit"
                      className="ds-btn-quiet ds-btn-sm"
                      disabled={urlValue.trim().length === 0}
                    >
                      {t('composer.urlAdd')}
                    </button>
                  </div>
                </form>
              ) : null}
            </div>
          ) : null}
        </span>
        <input
          ref={imageInput}
          type="file"
          accept="image/png,image/jpeg,image/webp,image/gif"
          multiple
          hidden
          onChange={handleImagePicker}
        />
        <input
          ref={anyFileInput}
          type="file"
          multiple
          hidden
          onChange={handleAnyFilePicker}
        />
        <span className="ds-composer-spacer" />
        {uploading > 0 ? (
          <span className="ds-hint ds-composer-hint">
            {t('composer.uploading', { count: uploading })}
          </span>
        ) : null}
      </div>

      {/* row 2: input + send */}
      <div className="ds-input ds-input-drop" onDragOver={(event) => event.preventDefault()} onDrop={handleDrop}>
        <div className="ds-input-main">
          <textarea
            ref={textarea}
            className="ds-input-area"
            value={value}
            placeholder={
              sessionId === null ? t('composer.placeholderNoChat') : t('composer.placeholder')
            }
            title={t('composer.inputTitle')}
            rows={2}
            disabled={sessionId === null}
            onChange={handleTextChange}
            onBlur={(event) => {
              // 焦点移进补全列表时不收起（菜单 onMouseDown 已 preventDefault）。
              const next = event.relatedTarget
              if (next instanceof Node && event.currentTarget.parentElement?.contains(next)) {
                return
              }
              closeMention()
            }}
            onPaste={handlePaste}
            onKeyDown={handleKeyDown}
            data-testid="composer-input"
          />

          {mention !== null ? (
            <MentionMenu
              items={mentionFiles}
              activeIndex={mentionIndex}
              loading={mentionLoading}
              onPick={pickMention}
            />
          ) : null}

          {slashItems.length > 0 ? (
            <div
              className="ds-mention-menu"
              role="listbox"
              aria-label={t('composer.slash.label')}
              data-testid="slash-menu"
            >
              {slashItems.map((command, index) => (
                <button
                  key={command.id}
                  type="button"
                  role="option"
                  aria-selected={index === slashIndex}
                  className={`ds-mention-option${index === slashIndex ? ' is-active' : ''}`}
                  data-testid={`slash-option-${command.id}`}
                  onMouseDown={(event) => {
                    // Keep the textarea focused so the menu does not close on blur.
                    event.preventDefault()
                  }}
                  onClick={() => {
                    pickSlash(command)
                  }}
                >
                  {`/${command.name} · ${t(command.summaryKey)}`}
                </button>
              ))}
            </div>
          ) : null}

          {drafts.length > 0 ? (
            <div className="ds-draft-row" data-testid="draft-row">
              {drafts.map((draft, index) => (
                <span key={draft.ref.id} className="ds-draft">
                  {draft.previewUrl !== null ? (
                    <img className="ds-draft-thumb" src={draft.previewUrl} alt={t('composer.draftAlt')} />
                  ) : (
                    <span className="ds-draft-fallback" aria-hidden="true">
                      {draft.image ? t('chat.image') : t('composer.fileBadge')}
                    </span>
                  )}
                  <span className="ds-draft-name" title={draft.image ? draft.ref.id : draft.name}>
                    {draft.image ? draft.ref.id : draft.name}
                  </span>
                  <button
                    type="button"
                    className="ds-draft-remove"
                    aria-label={draft.image ? t('composer.removeImage') : t('composer.removeAttachment')}
                    onClick={() => {
                      removeDraft(index)
                    }}
                  >
                    ×
                  </button>
                </span>
              ))}
            </div>
          ) : null}
        </div>

        {/*
          Exactly one action button. While a run is active it is the stop button;
          the send button is hidden instead of relabelled, so two buttons never
          sit side by side with unclear meaning. Steering during a run is still
          reachable with Enter (submit's steer branch) and keeps its steer
          semantics.
        */}
        {runActive ? (
          <button
            type="button"
            className="ds-send ds-send--stop"
            onClick={() => {
              onStop?.()
            }}
            disabled={onStop === undefined}
            aria-label={t('composer.stop')}
            title={t('composer.stopHint')}
            data-testid="composer-stop"
          >
            ■
          </button>
        ) : (
          <button
            type="button"
            className="ds-send"
            onClick={submit}
            disabled={!canSend}
            aria-label={t('composer.send')}
            data-testid="composer-send"
          >
            {sending ? '…' : '➤'}
          </button>
        )}
      </div>

      <div className="ds-composer-modes" data-testid="composer-footer">
        <ModelPicker
          onChange={(selection) => {
            // 记录当前供应商/模型，`/models` 才能列出用户真正在用的那一家
            // （否则手动下拉切换后仍会去问第一家的模型列表）。
            setModelSelection({ providerId: selection.providerId, model: selection.model })
            onModelChange?.(selection)
          }}
          selection={modelSelection}
          onModels={setModelOptions}
        />
        <span className="ds-composer-spacer" />
        <span className="ds-composer-label">{t('composer.reasoning.label')}</span>
        {REASONING_LEVELS.map((item) => (
          <button
            key={item.id}
            type="button"
            className={`ds-mode-pill${reasoning === item.id ? ' is-active' : ''}`}
            aria-pressed={reasoning === item.id}
            title={t('composer.reasoning.hint')}
            data-testid={`composer-reasoning-${item.id}`}
            onClick={() => {
              setReasoning(item.id)
              onReasoningChange?.(item.id)
            }}
          >
            {t(item.labelKey)}
          </button>
        ))}
      </div>
    </div>
  )
}
