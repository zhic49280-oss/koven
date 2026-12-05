/**
 * 中栏多模态输入区（03 §2.3-4 / 批次 2 重设计）：
 *
 * - 收起态只有一块输入框 + 一行状态：`[+] [正文] [发送/停止]`，总高 ≤96px；
 * - 状态行 = 当前模型按钮 + 用量摘要（可点开详情），模型名取输入区自己的选择；
 * - 模型弹层见 `ModelPicker`，思考档位收进该弹层，不占主界面；
 * - `/` 命令结果按「结构化 / 改变了上下文 / 瞬时」分流，不再一律打成灰字；
 * - `Ctrl+V` 粘贴截图 / 拖拽 / 「+」菜单选择文件 → 图片立即 `POST /projects/{id}/attachments`；
 * - 上传成功只保留附件引用（缩略图用本地 objectURL），消息正文绝不带 Base64；
 * - `Enter` 发送、`Shift+Enter` 换行；运行中 Enter = 向当前轮发引导。
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import type { ChangeEvent, ClipboardEvent, CSSProperties, DragEvent, JSX, KeyboardEvent, ReactNode } from 'react'
import { useT } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import { ArrowUp, Square } from 'lucide-react'
import ModelPicker from './ModelPicker'
import type { ModelSelection } from './ModelPicker'
import type { ModelPickerValue } from '../settings/ModelPicker'
import type { AttachmentRef, SessionUsage } from './chatApi'
import { usageDetailRows, usageParts, USAGE_SEPARATOR } from './sessionUsage'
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
  routeSlashResult,
  slashQuery,
} from './slash'
import type {
  SlashApi,
  SlashCommandId,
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
import './composer.css'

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
  /** 快照被本地命令（压缩 / 裁剪）改变后，让上层重新拉一次（不造前端持久状态）。 */
  onSnapshotStale?: () => void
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
  /** 「添加 / 编辑模型…」：打开设置-模型页（唯一事实源）。 */
  onManageModels?: (mode: 'add' | 'edit') => void
  /** 单测注入点；生产走 `GET /projects/{id}/files`。 */
  files?: (projectId: string, query: string, signal?: AbortSignal) => Promise<string[]>
  /** 单测注入点：覆盖 `/usage`、`/models`、`/refresh`、`/export` 的后端调用。 */
  slashApi?: Partial<SlashApi>
  /** 单测注入点：状态行用量的读取函数；生产走 `GET /sessions/{id}/usage`。 */
  loadUsage?: (sessionId: string) => Promise<SessionUsage>
  /**
   * 命令的真实失败作为**错误输出**交给上层（`command log` 只留错误）。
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

/** 需要等网络的命令才显示「处理中…」，本地命令（/new /model /clear）不闪。 */
const SLOW_COMMANDS: ReadonlySet<SlashCommandId> = new Set<SlashCommandId>([
  'usage',
  'models',
  'refresh',
  'export',
  'compact',
  'prune',
])

/** 成功 toast 1.5s 消失；失败多留一会儿，足够读完原因。 */
const TOAST_OK_MS = 1500
const TOAST_ERROR_MS = 4000
/** 输入框最多长到 8 行左右，再长就内部滚动，避免挤掉消息区。 */
const TEXTAREA_MAX_PX = 120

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

/** 附件菜单浮层：输入区在窗口底部，所以向上展开。 */
const MENU_PANEL_STYLE: CSSProperties = {
  position: 'absolute',
  bottom: 'calc(100% + 4px)',
  left: 0,
  zIndex: 30,
  display: 'flex',
  flexDirection: 'column',
  gap: 2,
  minWidth: 176,
  padding: 4,
  border: 'var(--card-border)',
  borderRadius: 'var(--card-r-sm)',
  background: 'var(--surface)',
  boxShadow: 'var(--shadow-pop)',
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
      className="kv-composer-mention-menu"
      role="listbox"
      aria-label={t('composer.mention.label')}
      data-testid="mention-menu"
    >
      {loading && items.length === 0 ? (
        <div className="kv-composer-mention-empty" data-testid="mention-loading">
          {t('composer.mention.loading')}
        </div>
      ) : null}
      {!loading && items.length === 0 ? (
        <div className="kv-composer-mention-empty" data-testid="mention-empty">
          {t('composer.mention.empty')}
        </div>
      ) : null}
      {items.map((path, index) => (
        <button
          key={path}
          type="button"
          role="option"
          aria-selected={index === activeIndex}
          className={`kv-composer-mention-option${index === activeIndex ? ' is-active' : ''}`}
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

export interface ReasoningPickerProps {
  value: ReasoningLevel
  onChange: (level: ReasoningLevel) => void
}

/** 思考档位：收在模型弹层里，不常驻输入区（D1）。 */
export function ReasoningPicker({ value, onChange }: ReasoningPickerProps): JSX.Element {
  const t = useT()
  return (
    <div className="kv-reasoning" data-testid="composer-reasoning">
      <span className="kv-reasoning-label">{t('composer.model.reasoningSection')}</span>
      <div className="kv-reasoning-row">
        {REASONING_LEVELS.map((item) => (
          <button
            key={item.id}
            type="button"
            className={`kv-pill${value === item.id ? ' is-active' : ''}`}
            aria-pressed={value === item.id}
            title={t('composer.reasoning.hint')}
            data-testid={`composer-reasoning-${item.id}`}
            onClick={() => {
              onChange(item.id)
            }}
          >
            {t(item.labelKey)}
          </button>
        ))}
      </div>
    </div>
  )
}

export interface ComposerStatusProps {
  usage: SessionUsage | null
  /** 模型选择按钮（`ModelPicker`）；与用量摘要并排。 */
  modelControl?: ReactNode
  detailOpen?: boolean
  onToggleDetail?: () => void
}

/**
 * 输入框下方一行状态：`模型 · 上下文 335k/1M (32%) · 缓存 100% · 64 t/s`。
 * 后端没数据的段整段不出现；全空时只剩模型按钮，不渲染 `0/0`。
 */
export function ComposerStatus({
  usage,
  modelControl,
  detailOpen = false,
  onToggleDetail,
}: ComposerStatusProps): JSX.Element {
  const t = useT()
  const parts = usage === null ? [] : usageParts(usage, t)
  const rows = usageDetailRows(usage, t)
  return (
    <div className="kv-status" data-testid="composer-status">
      {modelControl}
      {parts.length > 0 ? (
        <button
          type="button"
          className="kv-status-usage"
          onClick={onToggleDetail}
          title={t('composer.usage.openDetail')}
          aria-label={t('composer.usage.openDetail')}
          aria-expanded={detailOpen}
          data-testid="composer-usage"
        >
          {parts.join(USAGE_SEPARATOR)}
        </button>
      ) : null}

      {detailOpen ? (
        <div
          className="kv-status-detail"
          role="dialog"
          aria-label={t('composer.usage.detail.title')}
          data-testid="composer-usage-detail"
        >
          <div className="kv-status-detail-head">
            <span className="kv-status-detail-title">{t('composer.usage.detail.title')}</span>
            <button
              type="button"
              className="kv-status-detail-close"
              onClick={onToggleDetail}
              aria-label={t('composer.usage.detail.close')}
            >
              ×
            </button>
          </div>
          {rows.length > 0 ? (
            <dl className="kv-status-detail-list">
              {rows.map((row) => (
                <div
                  className="kv-status-detail-row"
                  key={row.key}
                  data-testid={`composer-usage-row-${row.key}`}
                >
                  <dt>{row.label}</dt>
                  <dd>{row.value}</dd>
                </div>
              ))}
            </dl>
          ) : (
            <div className="kv-status-detail-empty" data-testid="composer-usage-detail-empty">
              {t('composer.usage.detail.empty')}
            </div>
          )}
        </div>
      ) : null}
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
  onSnapshotStale,
  onError,
  onOptimistic,
  onStop,
  onSteer,
  upload,
  send = sendTurn,
  onModelChange,
  onReasoningChange,
  onManageModels,
  files,
  slashApi,
  loadUsage,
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
  // 用量状态行：会话级数据，404（还没有 turn）静默隐藏。
  const [usage, setUsage] = useState<SessionUsage | null>(null)
  const [usageTick, setUsageTick] = useState(0)
  const [detailOpen, setDetailOpen] = useState(false)
  // 命令执行态：只有会等网络的命令才显示「处理中…」并禁用发送。
  const [busyCommand, setBusyCommand] = useState<SlashCommandId | null>(null)
  const [toast, setToast] = useState<{ text: string; ok: boolean } | null>(null)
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
  const toastTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const previousRunActive = useRef(runActive)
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

  // 输入框随内容长高，封顶后内部滚动（折叠态只有一行）。
  useEffect(() => {
    const element = textarea.current
    if (element === null) {
      return
    }
    element.style.height = 'auto'
    element.style.height = `${Math.min(element.scrollHeight, TEXTAREA_MAX_PX)}px`
  }, [value])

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

  useEffect(() => {
    return () => {
      if (toastTimer.current !== null) {
        clearTimeout(toastTimer.current)
      }
    }
  }, [])

  // 切会话：先清掉上一条会话的用量，避免串台。
  useEffect(() => {
    setUsage(null)
    setDetailOpen(false)
  }, [sessionId])

  // 用量刷新时机：切会话 / turn 结束 / 点开详情（`usageTick`）。不轮询。
  useEffect(() => {
    if (sessionId === null) {
      return
    }
    let alive = true
    void (loadUsage ?? fetchSessionUsage)(sessionId)
      .then((next) => {
        if (alive) {
          setUsage(next)
        }
      })
      .catch((error: unknown) => {
        // 404 = 会话还没有用量，静默隐藏状态行；网络失败也不打断输入。
        if (
          alive &&
          typeof error === 'object' &&
          error !== null &&
          (error as { status?: unknown }).status === 404
        ) {
          setUsage(null)
        }
      })
    return () => {
      alive = false
    }
  }, [sessionId, usageTick, loadUsage])

  // run 从「在跑」落到「结束」时刷新一次用量（turn 完成即最新一条调用记录）。
  useEffect(() => {
    if (previousRunActive.current && !runActive) {
      setUsageTick((tick) => tick + 1)
    }
    previousRunActive.current = runActive
  }, [runActive])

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
    sessionId !== null &&
    !sending &&
    busyCommand === null &&
    uploading === 0 &&
    (value.trim().length > 0 || drafts.length > 0)

  const showToast = useCallback((text: string, ok: boolean): void => {
    if (toastTimer.current !== null) {
      clearTimeout(toastTimer.current)
    }
    setToast({ text, ok })
    toastTimer.current = setTimeout(
      () => {
        setToast(null)
        toastTimer.current = null
      },
      ok ? TOAST_OK_MS : TOAST_ERROR_MS
    )
  }, [])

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
   * 所有 `/` 命令都走注册表：`Composer` 不按 id 写分支。
   *
   * 先清空输入框再 `await`，后端慢也不会卡住继续打字；需要参数的命令失败时，
   * 只有输入框仍为空才把原行放回（不吞用户输入）。结果按 `routeSlashResult` 分流：
   * `/usage` 更新状态行 + 开详情，`/compact` `/prune` 出 toast 并让上层重拉快照，
   * 其它命令出 1.5s toast；失败出红色 toast 并保留一条错误输出。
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
      if (!result.ok && spec.needsArg && valueRef.current.trim().length === 0) {
        onChange(executed)
      }
      const delivery = routeSlashResult(spec.id, result, t)
      if (delivery === null) {
        // 会话还没有用量：静默隐藏状态行，不是失败。
        setUsage(null)
        setDetailOpen(false)
        return
      }
      if (delivery.channel === 'usage') {
        setUsageTick((tick) => tick + 1)
        setDetailOpen(true)
        return
      }
      if (delivery.channel === 'error') {
        showToast(delivery.text, false)
        // `command log` 只留真正的错误输出。
        if (onLocalLine !== undefined) {
          onLocalLine({ text: delivery.text, ok: false })
        } else {
          onError(delivery.text)
        }
        return
      }
      showToast(delivery.text, true)
      if (spec.id === 'compact' || spec.id === 'prune') {
        // 分隔行由后端 turn 提供；这里只让上层重拉快照，不造前端持久状态。
        onSnapshotStale?.()
        setUsageTick((tick) => tick + 1)
      }
    }
    if (SLOW_COMMANDS.has(spec.id)) {
      setBusyCommand(spec.id)
    }
    void spec
      .run(ctx)
      .then(deliver)
      .catch((error: unknown) => {
        const message = describe(error)
        showToast(message, false)
        if (onLocalLine !== undefined) {
          onLocalLine({ text: message, ok: false })
        } else {
          onError(message)
        }
      })
      .finally(() => {
        setBusyCommand(null)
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

  const handleModelChange = (selection: ModelSelection): void => {
    // 记录当前供应商/模型，`/models` 才能列出用户真正在用的那一家
    // （否则手动切换后仍会去问第一家的模型列表）。
    setModelSelection({ providerId: selection.providerId, model: selection.model })
    onModelChange?.(selection)
  }

  const handleModelResolve = (selection: ModelSelection): void => {
    // 初始默认模型也要进状态行；这里只同步本地选择，不算用户主动切换。
    setModelSelection({ providerId: selection.providerId, model: selection.model })
  }

  const handleReasoning = (level: ReasoningLevel): void => {
    setReasoning(level)
    onReasoningChange?.(level)
  }

  const placeholder =
    sessionId === null
      ? t('composer.placeholderNoChat')
      : runActive
        ? t('composer.placeholderSteer')
        : t('composer.placeholder')

  const modelControl = (
    <ModelPicker
      onChange={handleModelChange}
      onResolve={handleModelResolve}
      selection={modelSelection}
      onModels={setModelOptions}
      footer={<ReasoningPicker value={reasoning} onChange={handleReasoning} />}
      onManage={(mode) => {
        onManageModels?.(mode)
      }}
    />
  )

  return (
    <div className="kv-composer" data-testid="composer">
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

      {busyCommand !== null ? (
        <div className="kv-composer-note is-busy" role="status" data-testid="composer-busy">
          <span className="kv-composer-pulse" aria-hidden="true" />
          {t('composer.slash.running')}
        </div>
      ) : null}

      {toast !== null ? (
        <div
          className={`kv-composer-note${toast.ok ? '' : ' is-error'}`}
          role="status"
          data-testid="composer-toast"
        >
          {toast.text}
        </div>
      ) : null}

      <div
        className="kv-composer-box"
        onDragOver={(event) => event.preventDefault()}
        onDrop={handleDrop}
      >
        <div className="kv-composer-bar">
          <span className="kv-composer-attach" ref={menuRoot}>
            <button
              type="button"
              className="kv-composer-plus"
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
                  className="kv-btn kv-btn--quiet kv-btn--sm"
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
                  className="kv-btn kv-btn--quiet kv-btn--sm"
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
                  className="kv-btn kv-btn--quiet kv-btn--sm"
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
                  className="kv-btn kv-btn--quiet kv-btn--sm"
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
                  className="kv-btn kv-btn--quiet kv-btn--sm"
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
                      borderTop: '1px solid var(--border)',
                    }}
                  >
                    <input
                      className="kv-input"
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
                        className="kv-btn kv-btn--quiet kv-btn--sm"
                        onClick={() => {
                          setUrlValue(null)
                        }}
                      >
                        {t('composer.urlCancel')}
                      </button>
                      <button
                        type="submit"
                        className="kv-btn kv-btn--quiet kv-btn--sm"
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

          <span className="kv-composer-model">{modelControl}</span>

          <div className="kv-composer-field">
            <textarea
              ref={textarea}
              className="kv-composer-text"
              value={value}
              placeholder={placeholder}
              title={t('composer.inputTitle')}
              rows={1}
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
                className="kv-composer-mention-menu"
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
                    className={`kv-composer-mention-option${index === slashIndex ? ' is-active' : ''}`}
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
              <div className="kv-composer-draft-row" data-testid="draft-row">
                {drafts.map((draft, index) => (
                  <span key={draft.ref.id} className="kv-composer-draft">
                    {draft.previewUrl !== null ? (
                      <img className="kv-composer-draft-thumb" src={draft.previewUrl} alt={t('composer.draftAlt')} />
                    ) : (
                      <span className="kv-composer-draft-fallback" aria-hidden="true">
                        {draft.image ? t('chat.image') : t('composer.fileBadge')}
                      </span>
                    )}
                    <span className="kv-composer-draft-name" title={draft.image ? draft.ref.id : draft.name}>
                      {draft.image ? draft.ref.id : draft.name}
                    </span>
                    <button
                      type="button"
                      className="kv-composer-draft-remove"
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

          {uploading > 0 ? (
            <span className="kv-composer-hint">{t('composer.uploading', { count: uploading })}</span>
          ) : (
            <span className="kv-composer-kbd">{t('composer.hintCompact')}</span>
          )}

          {/*
            Exactly one action button. While a run is active it is the stop button;
            steering is still reachable with Enter.
          */}
          {runActive ? (
            <button
              type="button"
              className="kv-composer-send is-stop"
              onClick={() => {
                onStop?.()
              }}
              disabled={onStop === undefined}
              aria-label={t('composer.stop')}
              title={t('composer.stopHint')}
              data-testid="composer-stop"
            >
              <Square size={13} aria-hidden="true" />
            </button>
          ) : (
            <button
              type="button"
              className={`kv-composer-send${canSend ? ' is-ready' : ''}`}
              onClick={submit}
              disabled={!canSend}
              aria-label={t('composer.send')}
              data-testid="composer-send"
            >
              {sending ? <span className="kv-composer-ellipsis">…</span> : <ArrowUp size={15} aria-hidden="true" />}
            </button>
          )}
        </div>
      </div>

      <ComposerStatus
        usage={usage}
        detailOpen={detailOpen}
        onToggleDetail={() => {
          setDetailOpen((open) => !open)
          if (!detailOpen) {
            setUsageTick((tick) => tick + 1)
          }
        }}
      />
    </div>
  )
}
