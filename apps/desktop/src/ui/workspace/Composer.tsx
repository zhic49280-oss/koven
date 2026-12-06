/**
 * Composer — `.composer / .composer-box / .composer-bar` from
 * `docs/ui-redesign/koven-workspace.html`.
 *
 * Behaviour carried over from the old composer (send / stop / steer / slash
 * commands / attachments / model chip) with the mock's DOM and class names:
 *
 * - `Enter` sends, `Shift+Enter` breaks the line, IME composition is respected;
 * - while a run is active the single action button is 停止 and `Enter` steers the
 *   current round instead of starting a new one;
 * - `/` opens the command list; the registry in `chat/slash.ts` executes it and
 *   `routeSlashResult` decides where the outcome goes (toast / usage / error);
 * - images are uploaded through `POST /projects/{id}/attachments`, other files
 *   keep a local reference — the message body never carries Base64;
 * - `.model-chip` shows the real catalog default model and only *reads*: the
 *   picker itself is not wired yet (`data-wired="false"`), `/model` is the path
 *   that actually changes the selection.
 *
 * Only pure logic modules are imported (`chatApi`, `slash`, `attachments`,
 * `drafts`); no old render component is reused.
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import type { ChangeEvent, ClipboardEvent, JSX, KeyboardEvent } from 'react'
import { useI18n } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import type { AttachmentRef } from '@/api/chat'
import {
  buildTurnBody,
  compactSession,
  exportSession,
  fetchProviderModels,
  fetchProviders,
  fetchSessionUsage,
  pruneSession,
  refreshModelCatalog,
  sendTurn,
  uploadAttachment,
} from '@/api/chat'
import {
  findSlashCommand,
  filterSlashCommands,
  moveSlashIndex,
  parseSlashCommand,
  routeSlashResult,
  slashQuery,
} from '@/lib/chat/slash'
import type {
  SlashApi,
  SlashCommandId,
  SlashCommandInput,
  SlashCommandSpec,
  SlashContext,
  SlashLine,
  SlashModelOption,
  SlashResult,
} from '@/lib/chat/slash'
import {
  createLocalFileRef,
  createPreviewUrl,
  fileFromClipboardPng,
  imageFilesFromList,
  isImageFile,
  revokePreviewUrl,
} from '@/lib/chat/attachments'
import { AttachDropBoundary } from '@/ui/boundary'
import type { AttachDropBoundaryHandle, UploadAttachmentFn } from '@/ui/boundary'

interface Draft {
  ref: AttachmentRef
  previewUrl: string | null
  name: string
  image: boolean
}

export interface ComposerProps {
  projectId: string | null
  sessionId: string | null
  /** Draft body: owned by the space (`chat/drafts.ts`), so it survives a switch. */
  value: string
  onChange: (next: string) => void
  /** Placeholder for this space (solo vs studio wording). */
  placeholderKey: MessageKey
  runActive?: boolean
  onSent: () => void
  onError: (message: string) => void
  onOptimistic?: (text: string) => void
  onStop?: () => void
  /** While a run is active, sending = steering the current round. */
  onSteer?: (text: string) => Promise<void> | void
  /** Local commands changed the snapshot (compact / prune). */
  onSnapshotStale?: () => void
  onNewChat?: () => void
  onManageModels?: () => void
  /** Real error output of a failed command (the space keeps a command log). */
  onLocalLine?: (line: SlashLine) => void
  /** Test seams; production goes through the real HTTP calls. */
  send?: typeof sendTurn
  upload?: (file: File) => Promise<AttachmentRef>
  loadProviders?: typeof fetchProviders
  slashApi?: Partial<SlashApi>
}

/** Commands that wait on the network show 「处理中…」 and lock the send button. */
const SLOW_COMMANDS: ReadonlySet<SlashCommandId> = new Set<SlashCommandId>([
  'usage',
  'models',
  'refresh',
  'export',
  'compact',
  'prune',
])

const TEXTAREA_MAX_PX = 160
const TOAST_OK_MS = 1500
const TOAST_ERROR_MS = 4000

function describe(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
}

export default function Composer({
  projectId,
  sessionId,
  value,
  onChange,
  placeholderKey,
  runActive = false,
  onSent,
  onError,
  onOptimistic,
  onStop,
  onSteer,
  onSnapshotStale,
  onNewChat,
  onLocalLine,
  send = sendTurn,
  upload,
  loadProviders = fetchProviders,
  slashApi,
}: ComposerProps): JSX.Element {
  const { t } = useI18n()

  const [drafts, setDrafts] = useState<Draft[]>([])
  const [uploading, setUploading] = useState(0)
  // Files dropped on the box are uploaded by `AttachDropBoundary`; this is its
  // in-flight count, so send stays locked until they land.
  const [dropBusy, setDropBusy] = useState(0)
  const [sending, setSending] = useState(false)
  const [busyCommand, setBusyCommand] = useState<SlashCommandId | null>(null)
  const [notice, setNotice] = useState<{ text: string; ok: boolean } | null>(null)
  const [menuOpen, setMenuOpen] = useState(false)
  const [modelOptions, setModelOptions] = useState<SlashModelOption[]>([])
  const [modelLabel, setModelLabel] = useState<string | null>(null)
  const [slashIndex, setSlashIndex] = useState(0)

  const textarea = useRef<HTMLTextAreaElement | null>(null)
  const imageInput = useRef<HTMLInputElement | null>(null)
  const anyFileInput = useRef<HTMLInputElement | null>(null)
  const boundary = useRef<AttachDropBoundaryHandle | null>(null)
  const noticeTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const valueRef = useRef(value)
  valueRef.current = value

  const slashToken = slashQuery(value)
  const slashItems = slashToken === null ? [] : filterSlashCommands(slashToken)

  // Grow with the content, then scroll inside (the box sits at the bottom).
  useEffect(() => {
    const element = textarea.current
    if (element === null) {
      return
    }
    element.style.height = 'auto'
    element.style.height = `${Math.min(element.scrollHeight, TEXTAREA_MAX_PX)}px`
  }, [value])

  // A fresh session should accept typing right away.
  useEffect(() => {
    if (sessionId !== null) {
      textarea.current?.focus({ preventScroll: true })
    }
  }, [sessionId])

  useEffect(() => {
    return () => {
      if (noticeTimer.current !== null) {
        clearTimeout(noticeTimer.current)
      }
    }
  }, [])

  // Real catalog: provider list already carries its models, so one read is enough.
  useEffect(() => {
    if (sessionId === null) {
      return
    }
    let alive = true
    void loadProviders()
      .then((providers) => {
        if (!alive) {
          return
        }
        const options: SlashModelOption[] = []
        for (const provider of providers) {
          if (!provider.enabled) {
            continue
          }
          for (const model of provider.models) {
            options.push({ providerId: provider.id, providerName: provider.name, model })
          }
        }
        setModelOptions(options)
        const first = providers.find((provider) => provider.enabled)
        setModelLabel((current) => current ?? (first?.default_model ?? null))
      })
      .catch(() => {
        // Catalog unavailable → the chip stays unknown, `/model` reports the reason.
      })
    return () => {
      alive = false
    }
  }, [sessionId, loadProviders])

  const showNotice = useCallback((text: string, ok: boolean): void => {
    if (noticeTimer.current !== null) {
      clearTimeout(noticeTimer.current)
    }
    setNotice({ text, ok })
    noticeTimer.current = setTimeout(
      () => {
        setNotice(null)
        noticeTimer.current = null
      },
      ok ? TOAST_OK_MS : TOAST_ERROR_MS
    )
  }, [])

  const canSend =
    sessionId !== null &&
    !sending &&
    busyCommand === null &&
    uploading === 0 &&
    dropBusy === 0 &&
    (value.trim().length > 0 || drafts.length > 0)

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
          upload !== undefined ? await upload(file) : await uploadAttachment(file, { projectId, sessionId })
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
    if (event.clipboardData.getData('text').length > 0) {
      return
    }
    // Windows CF_DIB: no file and no text → ask the desktop bridge for bytes.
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

  // Dropped files go through the boundary: it gates extension/size, really
  // uploads (`POST /projects/{id}/attachments`) and keeps the File for retry.
  const uploadForBoundary = useCallback<UploadAttachmentFn>(
    async (file) => {
      if (upload !== undefined) {
        return upload(file)
      }
      if (projectId === null || sessionId === null) {
        throw new Error(t('composer.uploadUnavailable'))
      }
      return uploadAttachment(file, { projectId, sessionId })
    },
    [projectId, sessionId, t, upload]
  )

  const handleDropped = useCallback((ref: AttachmentRef, file: File): void => {
    const image = isImageFile(file)
    setDrafts((current) => [
      ...current,
      { ref, previewUrl: image ? createPreviewUrl(file) : null, name: file.name, image },
    ])
  }, [])

  const handleDropBusy = useCallback((count: number): void => {
    setDropBusy(count)
  }, [])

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
    const target = drafts[index]
    setDrafts((current) => {
      const next = [...current]
      const [removed] = next.splice(index, 1)
      if (removed !== undefined) {
        revokePreviewUrl(removed.previewUrl)
      }
      return next
    })
    if (target !== undefined) {
      // Free the boundary's quota for a dropped file the user just removed.
      boundary.current?.forget(target.ref.id)
    }
  }

  const clearDrafts = (): void => {
    for (const draft of drafts) {
      revokePreviewUrl(draft.previewUrl)
      boundary.current?.forget(draft.ref.id)
    }
    setDrafts([])
  }

  const runSlashCommand = (command: SlashCommandInput): void => {
    const spec = findSlashCommand(command.id)
    if (spec === null) {
      return
    }
    const executed = value
    onChange('')
    const ctx: SlashContext = {
      arg: command.arg,
      sessionId,
      t,
      runActive,
      modelOptions,
      currentProvider: null,
      selectModel: (option) => {
        setModelLabel(option.model)
      },
      newChat: () => {
        if (onNewChat === undefined) {
          return false
        }
        onNewChat()
        return true
      },
      clearComposer: clearDrafts,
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
      // Keep the original line if the command needed an argument and none survived.
      if (!result.ok && spec.needsArg && valueRef.current.trim().length === 0) {
        onChange(executed)
      }
      const delivery = routeSlashResult(spec.id, result, t)
      if (delivery === null) {
        return
      }
      if (delivery.channel === 'usage') {
        showNotice(delivery.text, true)
        return
      }
      if (delivery.channel === 'error') {
        showNotice(delivery.text, false)
        if (onLocalLine !== undefined) {
          onLocalLine({ text: delivery.text, ok: false })
        } else {
          onError(delivery.text)
        }
        return
      }
      showNotice(delivery.text, true)
      if (spec.id === 'compact' || spec.id === 'prune') {
        onSnapshotStale?.()
      }
    }
    if (SLOW_COMMANDS.has(spec.id)) {
      setBusyCommand(spec.id)
    }
    void spec
      .run(ctx)
      .then(deliver)
      .catch((error: unknown) => {
        showNotice(describe(error), false)
        if (onLocalLine !== undefined) {
          onLocalLine({ text: describe(error), ok: false })
        } else {
          onError(describe(error))
        }
      })
      .finally(() => {
        setBusyCommand(null)
      })
  }

  const pickSlash = (command: SlashCommandSpec): void => {
    if (command.needsArg) {
      onChange(`/${command.name} `)
      textarea.current?.focus()
      return
    }
    runSlashCommand({ id: command.id, arg: '' })
  }

  const submit = (): void => {
    if (slashItems.length > 0) {
      pickSlash(slashItems[Math.min(slashIndex, slashItems.length - 1)] ?? slashItems[0])
      return
    }
    const command = parseSlashCommand(value)
    if (command !== null) {
      runSlashCommand(command)
      return
    }
    if (!canSend || sessionId === null) {
      return
    }
    const payload = value.trim()
    const body = buildTurnBody(payload, drafts.map((draft) => draft.ref))
    const pending = drafts
    setSending(true)
    onChange('')
    setDrafts([])
    for (const draft of pending) {
      revokePreviewUrl(draft.previewUrl)
    }
    onOptimistic?.(payload)

    void (async () => {
      try {
        if (runActive && onSteer !== undefined) {
          await onSteer(payload)
        } else {
          await send(sessionId, body)
        }
        onSent()
      } catch (error) {
        // Never swallow the text: put it back and say what happened.
        onChange(value.length > 0 ? value : payload)
        onError(describe(error))
      } finally {
        setSending(false)
      }
    })()
  }

  const handleKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>): void => {
    if (slashItems.length > 0) {
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        event.preventDefault()
        setSlashIndex((current: number) =>
          moveSlashIndex(current, event.key === 'ArrowDown' ? 1 : -1, slashItems.length)
        )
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
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault()
      submit()
    }
  }

  // The chip only reflects the catalog; changing the model is `/model`'s job.
  const chipText = modelLabel === null ? t('composer.model.label') : modelLabel

  return (
    <form
      className="composer"
      data-testid="workspace-composer"
      onSubmit={(event) => {
        event.preventDefault()
        submit()
      }}
    >
      <input
        ref={imageInput}
        type="file"
        accept="image/png,image/jpeg,image/webp,image/gif"
        multiple
        hidden
        onChange={handleImagePicker}
      />
      <input ref={anyFileInput} type="file" multiple hidden onChange={handleAnyFilePicker} />

      <div className="composer-inner">
        <AttachDropBoundary
          ref={boundary}
          inline
          projectId={projectId ?? ''}
          sessionId={sessionId ?? ''}
          upload={uploadForBoundary}
          onUploaded={handleDropped}
          onBusyChange={handleDropBusy}
        >
          <div className="composer-box">
            <textarea
              ref={textarea}
              rows={1}
              value={value}
              placeholder={t(placeholderKey)}
              aria-label={t('composer.inputTitle')}
              disabled={sessionId === null}
              data-testid="workspace-composer-input"
              onChange={(event) => {
                onChange(event.target.value)
                setSlashIndex(0)
              }}
              onPaste={handlePaste}
              onKeyDown={handleKeyDown}
            />

            {drafts.length > 0 ? (
              <div className="drafts" data-testid="workspace-composer-drafts">
                {drafts.map((draft, index) => (
                  <span className="model-chip" key={draft.ref.id}>
                    {draft.previewUrl !== null ? (
                      <img src={draft.previewUrl} alt={t('composer.draftAlt')} />
                    ) : null}
                    <span>{draft.image ? draft.ref.id : draft.name}</span>
                    <button
                      type="button"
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

            <div className="composer-bar">
              <span className="tb-wrap">
                <button
                  type="button"
                  className="ghost"
                  aria-label={t('composer.attachMenu')}
                  title={t('composer.attachMenu')}
                  aria-expanded={menuOpen}
                  disabled={sessionId === null}
                  data-testid="workspace-composer-attach"
                  onClick={() => {
                    setMenuOpen((open) => !open)
                  }}
                >
                  +
                </button>
                <div className={`tb-pop${menuOpen ? ' on' : ''}`} role="menu" aria-label={t('composer.attachMenu')}>
                  <button
                    type="button"
                    role="menuitem"
                    className="tb-row"
                    onClick={() => {
                      setMenuOpen(false)
                      anyFileInput.current?.click()
                    }}
                  >
                    {t('composer.menu.file')}
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    className="tb-row"
                    onClick={() => {
                      setMenuOpen(false)
                      imageInput.current?.click()
                    }}
                  >
                    {t('composer.menu.image')}
                  </button>
                </div>
              </span>

              <button
                type="button"
                className="model-chip"
                data-wired="false"
                title={t('composer.model.pickHint')}
                aria-label={t('composer.model.label')}
                onClick={() => {
                  onChange(value.length === 0 ? '/model ' : value)
                  textarea.current?.focus()
                }}
              >
                <i className="dot" aria-hidden="true" />
                {chipText}
              </button>

              {uploading > 0 ? (
                <span className="hint">{t('composer.uploading', { count: uploading })}</span>
              ) : (
                <span className="hint">{t('composer.hintCompact')}</span>
              )}

              {runActive ? (
                <button
                  type="button"
                  className="send"
                  aria-label={t('composer.stop')}
                  title={t('composer.stopHint')}
                  data-testid="workspace-composer-stop"
                  onClick={() => {
                    onStop?.()
                  }}
                >
                  <svg viewBox="0 0 16 16" aria-hidden="true">
                    <rect x="4" y="4" width="8" height="8" rx="1.5" fill="currentColor" />
                  </svg>
                </button>
              ) : (
                <button
                  type="submit"
                  className={`send${canSend ? '' : ' idle'}`}
                  aria-label={t('composer.send')}
                  disabled={!canSend}
                  data-testid="workspace-composer-send"
                >
                  <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
                    <path d="M8 12.5V3.8M4.2 7.6 8 3.8l3.8 3.8" />
                  </svg>
                </button>
              )}
            </div>

            {slashItems.length > 0 ? (
              <span className="tb-wrap">
                <div className="tb-pop on" role="listbox" aria-label={t('composer.slash.label')} data-testid="workspace-slash-menu">
                  {slashItems.map((command, index) => (
                    <button
                      key={command.id}
                      type="button"
                      role="option"
                      aria-selected={index === slashIndex}
                      className={`tb-row${index === slashIndex ? ' on' : ''}`}
                      onMouseDown={(event) => {
                        // Keep the textarea focused so the list does not close on blur.
                        event.preventDefault()
                      }}
                      onClick={() => {
                        pickSlash(command)
                      }}
                    >
                      {`/${command.name}`}
                      <span className="k">{t(command.summaryKey)}</span>
                    </button>
                  ))}
                </div>
              </span>
            ) : null}
          </div>
        </AttachDropBoundary>

        {notice !== null ? (
          <div className="tb-note" role="status" data-testid="workspace-composer-notice">
            {notice.text}
          </div>
        ) : null}
        {busyCommand !== null ? (
          <div className="tb-note" role="status" data-testid="workspace-composer-busy">
            {t('composer.slash.running')}
          </div>
        ) : null}
      </div>
    </form>
  )
}
