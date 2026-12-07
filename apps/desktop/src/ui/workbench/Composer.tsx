import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { ChangeEvent, ClipboardEvent, JSX, KeyboardEvent } from 'react'
import {
  buildTurnBody,
  compactSession,
  deleteAttachment,
  exportSession,
  fetchProviderModels,
  patchSessionModel,
  pruneSession,
  refreshModelCatalog,
  sendTurn,
  uploadAttachment,
  type AttachmentRef,
  type ProviderSummary,
  type SessionUsage,
} from '@/api/chat'
import { commitAgentModeSwitch, type SessionAgentMode } from '@/api/sidebar'
import { buildModelGroups, modelKey } from '@/lib/chat/modelPicker'
import { formatRatioPercent, formatTokenCount } from '@/lib/chat/sessionUsage'
import {
  filterSlashCommands,
  moveSlashIndex,
  parseSlashCommand,
  slashQuery,
  type SlashApi,
  type SlashCommandSpec,
} from '@/lib/chat/slash'
import { getPlatformCapabilities, readClipboardImage } from '@/lib/platform'
import { useT } from '@/i18n'
import type { RoleAvatar as _RoleAvatarType } from '@/ui/assets'
import { KvIcon, RoleAvatar } from '@/ui/assets'
import {
  Badge,
  Button,
  SegmentedControl,
  Select,
  type SelectGroup,
  useToast,
} from '@/ui/primitives'

void (undefined as unknown as typeof _RoleAvatarType)

export interface ComposerProps {
  projectId: string | null
  sessionId: string | null
  agentMode: SessionAgentMode
  providers: readonly ProviderSummary[]
  selectedProviderId: string
  selectedModel: string
  usage: SessionUsage | null
  runActive: boolean
  activeWorkerCount: number
  onSessionModeChanged: (next: SessionAgentMode) => void
  onModelChanged: (providerId: string, model: string) => void
  onOpenSwarm: () => void
  onAfterTurn: () => Promise<void> | void
  onNewChat: () => boolean
  onSteer: (text: string) => Promise<void> | void
  onStopRun: () => Promise<void> | void
  onSystemFeedback?: (message: string, ok: boolean) => void
  pendingFiles?: File[]
  onConsumedPendingFiles?: () => void
}

export function Composer({
  projectId,
  sessionId,
  agentMode,
  providers,
  selectedProviderId,
  selectedModel,
  usage,
  runActive,
  activeWorkerCount,
  onSessionModeChanged,
  onModelChanged,
  onOpenSwarm,
  onAfterTurn,
  onNewChat,
  onSteer,
  onStopRun,
  onSystemFeedback,
  pendingFiles,
  onConsumedPendingFiles,
}: ComposerProps): JSX.Element {
  const t = useT()
  const { toast } = useToast()
  const caps = getPlatformCapabilities()
  const fileInputRef = useRef<HTMLInputElement | null>(null)

  const [draft, setDraft] = useState('')
  const [attachments, setAttachments] = useState<AttachmentRef[]>([])
  const [sending, setSending] = useState(false)
  const [slashIndex, setSlashIndex] = useState(0)

  const slashQ = useMemo(() => slashQuery(draft), [draft])
  const filteredSlash = useMemo<SlashCommandSpec[]>(
    () => (slashQ === null ? [] : filterSlashCommands(slashQ)),
    [slashQ]
  )

  const modelGroups = useMemo(() => {
    const groups = buildModelGroups({
      providers,
      query: '',
      selected:
        selectedProviderId && selectedModel
          ? { providerId: selectedProviderId, model: selectedModel }
          : null,
    })
    return groups.map<SelectGroup>((group) => ({
      label: group.providerName,
      options: group.models.map((m) => ({
        value: modelKey({ providerId: m.providerId, model: m.model }),
        label: m.model,
        meta: t(group.kindKey),
        keywords: `${m.providerName} ${m.providerId} ${m.model}`,
        vendor: m.providerId,
        vendorName: m.providerName,
      })),
    }))
  }, [providers, selectedProviderId, selectedModel, t])

  const selectedModelValue =
    selectedProviderId && selectedModel
      ? modelKey({ providerId: selectedProviderId, model: selectedModel })
      : null

  const flatModelOptions = useMemo(
    () =>
      providers
        .filter((p) => p.enabled)
        .flatMap((p) =>
          p.models.map((m) => ({
            providerId: p.id,
            providerName: p.name,
            model: m,
          }))
        ),
    [providers]
  )

  const currentProvider = useMemo(() => {
    const found = providers.find((p) => p.id === selectedProviderId)
    return found ? { id: found.id, name: found.name } : null
  }, [providers, selectedProviderId])

  const slashApi = useMemo<SlashApi>(
    () => ({
      usage: async () => {
        if (!usage) {
          throw new Error(t('v5.chat.telemetryUnknown'))
        }
        return usage
      },
      providerModels: (pid) => fetchProviderModels(pid),
      refresh: () => refreshModelCatalog(),
      exportSession: (sid, fmt) => exportSession(sid, fmt),
      compact: (sid) => compactSession(sid),
      prune: (sid) => pruneSession(sid),
    }),
    [usage, t]
  )

  const handleUploadFile = useCallback(
    async (file: File): Promise<void> => {
      if (!projectId || !sessionId) {
        return
      }
      try {
        const ref = await uploadAttachment(file, { projectId, sessionId })
        setAttachments((prev) => [...prev, ref])
      } catch (err) {
        toast({
          tone: 'danger',
          title: t('v5.chat.attachFile'),
          description: err instanceof Error ? err.message : String(err),
        })
      }
    },
    [projectId, sessionId, toast, t]
  )

  useEffect(() => {
    if (!pendingFiles || pendingFiles.length === 0) {
      return
    }
    void (async () => {
      for (const file of pendingFiles) {
        await handleUploadFile(file)
      }
      onConsumedPendingFiles?.()
    })()
  }, [pendingFiles, onConsumedPendingFiles, handleUploadFile])

  const handleFileInputChange = async (e: ChangeEvent<HTMLInputElement>): Promise<void> => {
    const list = e.target.files
    if (!list || list.length === 0) {
      return
    }
    for (const file of Array.from(list)) {
      await handleUploadFile(file)
    }
    e.target.value = ''
  }

  const handlePaste = async (e: ClipboardEvent<HTMLTextAreaElement>): Promise<void> => {
    const files = Array.from(e.clipboardData.files ?? [])
    if (files.length > 0 && projectId && sessionId) {
      e.preventDefault()
      for (const file of files) {
        await handleUploadFile(file)
      }
      return
    }
    if (caps.canReadClipboardImage && e.clipboardData.types.includes('image/png')) {
      const imgBytes = await readClipboardImage()
      if (imgBytes) {
        const blobFile = new File([new Uint8Array(imgBytes)], 'clipboard.png', {
          type: 'image/png',
        })
        await handleUploadFile(blobFile)
      }
    }
  }

  const handlePasteClipboardButton = async (): Promise<void> => {
    const imgBytes = await readClipboardImage()
    if (!imgBytes) {
      return
    }
    await handleUploadFile(
      new File([new Uint8Array(imgBytes)], 'clipboard.png', { type: 'image/png' })
    )
  }

  const handleRemoveAttachment = async (id: string): Promise<void> => {
    setAttachments((prev) => prev.filter((item) => item.id !== id))
    try {
      await deleteAttachment(id)
    } catch {
      // Attachment already detached locally
    }
  }

  const handleModelPick = async (compositeVal: string): Promise<void> => {
    const sep = compositeVal.indexOf('\u0000')
    if (sep < 0) {
      return
    }
    const providerId = compositeVal.slice(0, sep)
    const model = compositeVal.slice(sep + 1)
    onModelChanged(providerId, model)
    if (sessionId) {
      try {
        await patchSessionModel(sessionId, providerId, model)
      } catch (err) {
        toast({
          tone: 'danger',
          title: t('v5.chat.selectModel'),
          description: err instanceof Error ? err.message : String(err),
        })
      }
    }
  }

  const handleModeToggle = async (next: SessionAgentMode): Promise<void> => {
    if (!sessionId || next === agentMode) {
      return
    }
    const previous = agentMode
    const result = await commitAgentModeSwitch(sessionId, next, {
      onOptimistic: (m) => onSessionModeChanged(m),
      onRollback: () => onSessionModeChanged(previous),
    })
    if (!result.ok) {
      toast({
        tone: 'danger',
        title: t('v5.ws.modeCollab'),
        description: result.error instanceof Error ? result.error.message : String(result.error),
      })
    } else if (next === 'collab') {
      onOpenSwarm()
    }
  }

  const handleSubmit = async (): Promise<void> => {
    const text = draft.trim()
    if (!sessionId || (!text && attachments.length === 0) || sending) {
      return
    }

    const slashCmd = parseSlashCommand(text)
    if (slashCmd) {
      const spec = filteredSlash.find((c) => c.id === slashCmd.id) ??
        filterSlashCommands('').find((c) => c.id === slashCmd.id)
      if (spec) {
        setSending(true)
        try {
          const result = await spec.run({
            arg: slashCmd.arg,
            sessionId,
            t,
            runActive,
            modelOptions: flatModelOptions,
            currentProvider,
            selectModel: (opt) => {
              onModelChanged(opt.providerId, opt.model)
              void patchSessionModel(sessionId, opt.providerId, opt.model)
            },
            newChat: onNewChat,
            clearComposer: () => {
              setDraft('')
              setAttachments([])
            },
            startSwarm: async (goal) => {
              await handleModeToggle('collab')
              onOpenSwarm()
              if (goal.trim()) {
                await sendTurn(
                  sessionId,
                  buildTurnBody(
                    goal,
                    [],
                    selectedProviderId
                      ? { providerId: selectedProviderId, model: selectedModel }
                      : null
                  )
                )
                await onAfterTurn()
              }
              return true
            },
            api: slashApi,
          })
          setDraft('')
          if (result.message) {
            onSystemFeedback?.(result.message, result.ok)
            toast({ tone: result.ok ? 'ok' : 'warn', title: result.message })
          }
        } finally {
          setSending(false)
        }
        return
      }
    }

    if (runActive) {
      setSending(true)
      try {
        await onSteer(text)
        setDraft('')
      } finally {
        setSending(false)
      }
      return
    }

    setSending(true)
    try {
      const override =
        selectedProviderId.trim().length > 0
          ? { providerId: selectedProviderId, model: selectedModel }
          : null
      const body = buildTurnBody(text, attachments, override)
      await sendTurn(sessionId, body)
      setDraft('')
      setAttachments([])
      await onAfterTurn()
    } catch (err) {
      toast({
        tone: 'danger',
        title: t('v5.chat.send'),
        description: err instanceof Error ? err.message : String(err),
      })
    } finally {
      setSending(false)
    }
  }

  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>): void => {
    if (filteredSlash.length > 0) {
      if (e.key === 'ArrowDown') {
        e.preventDefault()
        setSlashIndex((idx) => moveSlashIndex(idx, 1, filteredSlash.length))
        return
      }
      if (e.key === 'ArrowUp') {
        e.preventDefault()
        setSlashIndex((idx) => moveSlashIndex(idx, -1, filteredSlash.length))
        return
      }
      if (e.key === 'Tab') {
        e.preventDefault()
        const picked = filteredSlash[slashIndex] ?? filteredSlash[0]
        if (picked) {
          setDraft(`/${picked.name}${picked.needsArg ? ' ' : ''}`)
        }
        return
      }
    }

    if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
      e.preventDefault()
      void handleSubmit()
    }
  }

  const unknownText = t('v5.chat.telemetryUnknown')
  const usedTok = usage?.context?.used_tokens ?? null
  const winTok = usage?.context?.window ?? null
  const estPrefix = usage?.context?.baseline === 'estimated' ? '~' : ''
  const contextDisplay =
    usedTok === null
      ? unknownText
      : winTok !== null
        ? `${estPrefix}${formatTokenCount(usedTok)} / ${formatTokenCount(winTok)}`
        : `${estPrefix}${formatTokenCount(usedTok)} / ${unknownText}`

  const cacheHit = usage?.cache?.hit_ratio ?? null
  const cacheDisplay =
    cacheHit !== null && Number.isFinite(cacheHit) ? formatRatioPercent(cacheHit) : unknownText

  const speedVal = usage?.speed?.tokens_per_second ?? null
  const speedDisplay =
    speedVal !== null && Number.isFinite(speedVal) ? `${speedVal.toFixed(1)} t/s` : unknownText

  return (
    <div className="ws-composer-wrap">
      {filteredSlash.length > 0 ? (
        <div className="ws-slash-menu" role="listbox" aria-label={t('v5.chat.slashCommands')}>
          <div className="ws-slash-menu__head">{t('v5.chat.slashCommands')}</div>
          {filteredSlash.map((cmd, idx) => (
            <button
              key={cmd.id}
              type="button"
              role="option"
              aria-selected={idx === slashIndex}
              className={`ws-slash-item${idx === slashIndex ? ' is-active' : ''}`}
              onMouseEnter={() => setSlashIndex(idx)}
              onClick={() => setDraft(`/${cmd.name}${cmd.needsArg ? ' ' : ''}`)}
            >
              <span className="ws-slash-item__cmd">/{cmd.name}</span>
              <span className="ws-slash-item__desc">{t(cmd.summaryKey)}</span>
            </button>
          ))}
        </div>
      ) : null}

      {(agentMode === 'collab' || activeWorkerCount > 0) ? (
        <button type="button" className="ws-swarm-float" onClick={onOpenSwarm}>
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
            <span className="ws-swarm-avatars">
              <RoleAvatar role="architect" size={20} status={runActive ? 'working' : 'idle'} />
              <RoleAvatar role="researcher" size={20} status={runActive ? 'communicating' : 'idle'} />
              <RoleAvatar role="frontend" size={20} status="idle" />
            </span>
            <span style={{ fontSize: 12, fontWeight: 500, color: 'var(--fg)' }}>
              {t('v5.ws.modeCollab')}
            </span>
          </span>
          <Badge tone={activeWorkerCount > 0 ? 'ok' : 'accent'}>
            {activeWorkerCount > 0
              ? `${t('v5.swarm.tabName')} · ${activeWorkerCount}`
              : t('v5.swarm.tabName')}
          </Badge>
        </button>
      ) : null}

      <div className="ws-composer-telemetry">
        <div className="ws-telemetry-pills">
          <span className="ws-telemetry-item">
            <span className="ws-telemetry-item__lbl">{t('v5.chat.telemetryContext')}:</span>
            <span className={`ws-telemetry-item__val${usedTok === null ? ' is-unknown' : ''}`}>
              {contextDisplay}
            </span>
          </span>
          <span className="ws-telemetry-item">
            <span className="ws-telemetry-item__lbl">{t('v5.chat.telemetryCache')}:</span>
            <span className={`ws-telemetry-item__val${cacheHit === null ? ' is-unknown' : ''}`}>
              {cacheDisplay}
            </span>
          </span>
          <span className="ws-telemetry-item">
            <span className="ws-telemetry-item__lbl">{t('v5.chat.telemetrySpeed')}:</span>
            <span className={`ws-telemetry-item__val${speedVal === null ? ' is-unknown' : ''}`}>
              {speedDisplay}
            </span>
          </span>
        </div>
      </div>

      <div className="ws-composer">
        <div className="ws-composer__chips">
          {attachments.map((att) => (
            <span key={att.id} className="ws-attach-chip">
              <KvIcon name={att.mime.startsWith('image/') ? 'image' : 'file-doc'} size={12} />
              <span className="ws-attach-chip__name">{att.id}</span>
              <button
                type="button"
                className="kv-btn kv-btn--ghost kv-btn--icon kv-btn--xs"
                aria-label={t('v5.chat.removeAttachment')}
                onClick={() => void handleRemoveAttachment(att.id)}
              >
                <KvIcon name="x" size={11} />
              </button>
            </span>
          ))}
        </div>

        <textarea
          className="ws-composer__input"
          value={draft}
          onChange={(e) => {
            setDraft(e.target.value)
            setSlashIndex(0)
          }}
          onKeyDown={handleKeyDown}
          onPaste={(e) => void handlePaste(e)}
          placeholder={
            runActive ? t('v5.chat.steerPlaceholder') : t('v5.chat.composerPlaceholder')
          }
          disabled={!sessionId || sending}
        />

        <div className="ws-composer__bar">
          <div className="ws-composer__left">
            <input
              ref={fileInputRef}
              type="file"
              multiple
              style={{ display: 'none' }}
              onChange={(e) => void handleFileInputChange(e)}
            />
            <Button
              size="xs"
              variant="ghost"
              tooltip={t('v5.chat.attachFile')}
              aria-label={t('v5.chat.attachFile')}
              disabled={!sessionId || !projectId}
              onClick={() => fileInputRef.current?.click()}
            >
              <KvIcon name="paperclip" size={13} />
            </Button>
            {caps.canReadClipboardImage ? (
              <Button
                size="xs"
                variant="ghost"
                tooltip={t('v5.chat.pasteImage')}
                aria-label={t('v5.chat.pasteImage')}
                disabled={!sessionId || !projectId}
                onClick={() => void handlePasteClipboardButton()}
              >
                <KvIcon name="image" size={13} />
              </Button>
            ) : null}

            <div className="ws-model-select-host">
              <Select
                size="sm"
                openUpward
                searchable
                searchPlaceholder={t('v5.chat.searchModel')}
                placeholder={t('v5.chat.selectModel')}
                groups={modelGroups}
                value={selectedModelValue}
                onChange={(val) => void handleModelPick(val)}
                disabled={modelGroups.length === 0}
              />
            </div>

            <SegmentedControl
              size="sm"
              value={agentMode}
              onChange={(val) => void handleModeToggle(val as SessionAgentMode)}
              options={[
                { value: 'chat', label: t('v5.ws.modeChat') },
                { value: 'collab', label: t('v5.ws.modeCollab'), icon: 'swarm' },
              ]}
            />
          </div>

          <div className="ws-composer__right">
            {runActive ? (
              <Button size="xs" variant="danger" onClick={() => void onStopRun()}>
                <KvIcon name="stop" size={12} />
                <span>{t('v5.chat.runStop')}</span>
              </Button>
            ) : null}
            <Button
              size="sm"
              variant="primary"
              disabled={!sessionId || sending || (!draft.trim() && attachments.length === 0)}
              onClick={() => void handleSubmit()}
            >
              <KvIcon name={runActive ? 'guide' : 'send'} size={13} />
              <span>{runActive ? t('v5.chat.runSteer') : t('v5.chat.send')}</span>
            </Button>
          </div>
        </div>
      </div>
    </div>
  )
}
