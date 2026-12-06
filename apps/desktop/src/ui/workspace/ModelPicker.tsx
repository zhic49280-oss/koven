/**
 * S11 模型选择器 —— `docs/ui-redesign/koven-workspace.html` 的
 * `[data-model-btn]` / `[data-model-pop]`，四种空态取自
 * `docs/ui-redesign/koven-states.html` §25。
 *
 * 数据与规则：
 * - 来源与模型只来自 `GET /providers`（由宿主传入，本组件不发请求）；
 * - 只列 `enabled=true` 的来源，按 `credential_kind` 分组；
 * - 窗口来自 `GET /models/meta`（`loadMeta`），`null` 就写「未知」，不补 200k；
 * - 搜索匹配模型名 **或** 来源名；
 * - ↑↓ 移动、⏎ 选中、Esc 关闭并把焦点交回 chip；点浮层外也关闭。
 *
 * **没有接通的部分**：`POST /turns` 与 `swarm_sessions` 都没有 provider/model，
 * 选中只写进本地状态。所以 chip / 面板都带 `data-wired="false"`，面板底部用
 * 真实文案说明「换模型还没接通」，而不是摆一个 disabled 的假按钮。
 */

import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react'
import type { JSX, KeyboardEvent } from 'react'
import { useI18n } from '@/i18n'
import type { ProviderSummary } from '@/api/chat'
import { formatTokenCount } from '@/lib/chat/sessionUsage'
import {
  buildModelGroups,
  flattenModels,
  initialModelIndex,
  modelKey,
  moveModelIndex,
} from '@/lib/chat/modelPicker'
import type { ModelGroup, ModelOption } from '@/lib/chat/modelPicker'
import type { ComposerModelChoice } from '@/stores/composerModelStore'
import { useComposerPopover } from './composerPopover'

export type ModelCatalogStatus = 'loading' | 'ready' | 'error'

export interface ModelPickerProps {
  status: ModelCatalogStatus
  providers: readonly ProviderSummary[]
  /** `GET /providers` 的真实失败原因；`status="error"` 时显示。 */
  error: string | null
  onRetry: () => void
  onManage?: () => void
  selected: ComposerModelChoice | null
  recent: readonly string[]
  chipFallback: string
  /** 已启用来源数（面板底部那句「N 个来源」）。 */
  sourceCount: number
  onSelect: (option: ModelOption) => void
  /** `GET /models/meta`；查不到返回 `context_window: null`。 */
  loadMeta: (providerId: string, model: string) => Promise<{ context_window: number | null }>
}

const META_CHUNK = 6

export default function ModelPicker({
  status,
  providers,
  error,
  onRetry,
  onManage,
  selected,
  recent,
  chipFallback,
  sourceCount,
  onSelect,
  loadMeta,
}: ModelPickerProps): JSX.Element {
  const { t } = useI18n()
  const id = useId()
  const popId = `${id}-model`
  const listId = `${id}-model-list`
  const { open, setOpen } = useComposerPopover(popId)

  const [query, setQuery] = useState('')
  const [activeIndex, setActiveIndex] = useState(0)
  const [windows, setWindows] = useState<Record<string, number | null>>({})

  const chip = useRef<HTMLButtonElement | null>(null)
  const search = useRef<HTMLInputElement | null>(null)
  const rows = useRef<Array<HTMLButtonElement | null>>([])
  const inFlight = useRef<Set<string>>(new Set())
  const mounted = useRef(true)
  const windowsRef = useRef(windows)
  windowsRef.current = windows

  const groups = useMemo(
    () => buildModelGroups({ providers, query, selected, recent }),
    [providers, query, selected, recent]
  )
  const options = useMemo(() => flattenModels(groups), [groups])
  const enabledProviders = useMemo(() => providers.filter((provider) => provider.enabled), [providers])
  const chipText = selected?.model ?? chipFallback

  useEffect(() => {
    return () => {
      mounted.current = false
    }
  }, [])

  // 打开：清空搜索、把高亮放到当前选中（设计稿 open()）。
  useEffect(() => {
    if (!open) {
      return
    }
    setQuery('')
    setActiveIndex(initialModelIndex(options, selected))
    const handle = setTimeout(() => {
      search.current?.focus()
    }, 10)
    return () => {
      clearTimeout(handle)
    }
    // 只在打开那一刻做一次；之后的选中/搜索变化由各自的处理函数负责。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open])

  // 窗口：打开面板时按模型批量查，查过的不再查；失败按「未知」显示（不补默认值）。
  useEffect(() => {
    if (!open) {
      return
    }
    const missing = options.filter((option) => {
      const key = modelKey(option)
      return !(key in windowsRef.current) && !inFlight.current.has(key)
    })
    if (missing.length === 0) {
      return
    }
    for (const option of missing) {
      inFlight.current.add(modelKey(option))
    }
    void (async () => {
      for (let start = 0; start < missing.length; start += META_CHUNK) {
        const slice = missing.slice(start, start + META_CHUNK)
        const results = await Promise.allSettled(
          slice.map((option) => loadMeta(option.providerId, option.model))
        )
        if (!mounted.current) {
          return
        }
        const patch: Record<string, number | null> = {}
        slice.forEach((option, index) => {
          const key = modelKey(option)
          const result = results[index]
          patch[key] = result.status === 'fulfilled' ? result.value.context_window : null
          inFlight.current.delete(key)
        })
        setWindows((current) => ({ ...current, ...patch }))
      }
    })()
  }, [open, options, loadMeta])

  // 高亮行滚进可视区（设计稿在 ↑↓ 里手动算 scrollTop）。
  useEffect(() => {
    if (!open) {
      return
    }
    rows.current[activeIndex]?.scrollIntoView?.({ block: 'nearest' })
  }, [open, activeIndex])

  const close = useCallback(
    (refocus: boolean) => {
      setOpen(false)
      if (refocus) {
        chip.current?.focus({ preventScroll: true })
      }
    },
    [setOpen]
  )

  // 点浮层外关闭（设计稿的 document click 规则）。
  useEffect(() => {
    if (!open) {
      return
    }
    const onDocumentClick = (event: MouseEvent): void => {
      const target = event.target instanceof Element ? event.target : null
      if (target !== null && (target.closest('[data-model-pop]') !== null || target.closest('[data-model-btn]') !== null)) {
        return
      }
      close(false)
    }
    document.addEventListener('click', onDocumentClick)
    return () => {
      document.removeEventListener('click', onDocumentClick)
    }
  }, [open, close])

  const pick = (option: ModelOption): void => {
    onSelect(option)
    close(true)
  }

  const handleSearchKey = (event: KeyboardEvent<HTMLInputElement>): void => {
    if (event.key === 'Escape') {
      event.preventDefault()
      close(true)
      return
    }
    if (options.length === 0) {
      if (event.key === 'Enter') {
        event.preventDefault()
      }
      return
    }
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      setActiveIndex((current) =>
        moveModelIndex(current, event.key === 'ArrowDown' ? 1 : -1, options.length)
      )
      return
    }
    if (event.key === 'Enter') {
      event.preventDefault()
      const option = options[Math.min(activeIndex, options.length - 1)]
      if (option !== undefined) {
        pick(option)
      }
    }
  }

  const windowOf = (option: ModelOption): number | null | undefined => windows[modelKey(option)]

  const windowText = (option: ModelOption): string => {
    const value = windowOf(option)
    if (value === undefined || value === null) {
      return t('composer.model.windowUnknown')
    }
    return formatTokenCount(value)
  }

  const stateText = (group: ModelGroup): string => {
    if (group.stateKey === 'composer.model.state.http') {
      return group.stateCode === ''
        ? t('composer.model.state.ok')
        : t('composer.model.state.http', { code: group.stateCode })
    }
    return t(group.stateKey)
  }

  const list = (): JSX.Element => {
    if (status === 'loading') {
      return (
        <div className="mp-skel" data-testid="model-picker-loading">
          <span className="sk" style={{ width: '58%' }} />
          <span className="sk" style={{ width: '82%' }} />
          <span className="sk" style={{ width: '44%' }} />
          <p className="mp-skel-note">{t('composer.model.loadingSkeleton')}</p>
        </div>
      )
    }
    if (status === 'error') {
      return (
        <div className="mp-error" data-testid="model-picker-error">
          <div className="inline-err" role="alert">
            {t('composer.model.failed', { reason: error ?? '' })}
          </div>
          <div className="mp-error-foot">
            <button type="button" className="btn" onClick={onRetry} data-testid="model-picker-retry">
              {t('composer.model.retry')}
            </button>
          </div>
        </div>
      )
    }
    if (enabledProviders.length === 0) {
      return (
        <div className="mp-empty" data-testid="model-picker-no-sources">
          <b>{t(providers.length === 0 ? 'composer.model.noSources.title' : 'composer.model.noneEnabled.title')}</b>
          {t(providers.length === 0 ? 'composer.model.noSources.hint' : 'composer.model.noneEnabled.hint')}
          {onManage !== undefined ? (
            <button type="button" className="btn" onClick={onManage} data-testid="model-picker-manage">
              {t('composer.model.noSources.cta')}
            </button>
          ) : null}
        </div>
      )
    }
    if (options.length === 0) {
      return (
        <div className="mp-empty" data-testid="model-picker-no-match">
          <b>{t('composer.model.noMatch.title')}</b>
          {t('composer.model.noMatch.hint')}
        </div>
      )
    }
    let index = -1
    return (
      <>
        {groups.map((group) => (
          <div className="mp-group" role="group" aria-label={group.providerName} key={group.key}>
            <div className="mp-g">
              <b>{group.providerName}</b>
              <span className="src">{t(group.kindKey)}</span>
              <span className="st">
                <i aria-hidden="true" />
                {stateText(group)}
              </span>
            </div>
            {group.models.map((option) => {
              index += 1
              const position = index
              const isSelected =
                selected !== null &&
                selected.providerId === option.providerId &&
                selected.model === option.model
              return (
                <button
                  key={modelKey(option)}
                  ref={(element) => {
                    rows.current[position] = element
                  }}
                  type="button"
                  role="option"
                  className={`mp-r${position === activeIndex ? ' act' : ''}`}
                  aria-selected={isSelected}
                  data-pick={option.model}
                  data-wired="false"
                  // 选中的那一行才解释「为什么它只是显示」；悬停任何一行都弹一长句太吵。
                  title={isSelected ? t('composer.model.unwired') : undefined}
                  onMouseDown={(event) => {
                    // 保持搜索框焦点，面板不会因为失焦而抖。
                    event.preventDefault()
                  }}
                  onClick={() => {
                    pick(option)
                  }}
                >
                  <span className="nm">{option.model}</span>
                  <span
                    className={`win${windowOf(option) === null || windowOf(option) === undefined ? ' na' : ''}`}
                  >
                    {windowText(option)}
                  </span>
                  <svg
                    className="tick"
                    viewBox="0 0 16 16"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="1.9"
                    aria-hidden="true"
                  >
                    <path d="M3 8.4 6.3 11.6 13 4.6" />
                  </svg>
                </button>
              )
            })}
          </div>
        ))}
      </>
    )
  }

  return (
    <>
      <button
        ref={chip}
        type="button"
        className="model-chip"
        data-model-btn=""
        data-wired="false"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label={t('composer.model.chipAria', { name: chipText })}
        title={t('composer.model.unwired')}
        onClick={() => {
          setOpen(!open)
        }}
      >
        <i className="dot" aria-hidden="true" />
        <span data-model-name="">{chipText}</span>
        <svg
          className="mc-chev"
          viewBox="0 0 16 16"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.7"
          aria-hidden="true"
        >
          <path d="m4.8 6.6 3.2 3.2 3.2-3.2" />
        </svg>
      </button>

      <div
        data-model-pop=""
        className={open ? 'on' : undefined}
        role="dialog"
        aria-label={t('composer.model.dialogAria')}
      >
        <div className="mp-search">
          <svg
            viewBox="0 0 16 16"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.5"
            aria-hidden="true"
          >
            <circle cx="7" cy="7" r="4.2" />
            <path d="m10.2 10.2 3 3" />
          </svg>
          <input
            ref={search}
            type="text"
            role="combobox"
            aria-controls={listId}
            aria-expanded="true"
            placeholder={t('composer.model.search')}
            aria-label={t('composer.model.searchAria')}
            autoComplete="off"
            spellCheck={false}
            value={query}
            onChange={(event) => {
              setQuery(event.target.value)
              setActiveIndex(0)
            }}
            onKeyDown={handleSearchKey}
          />
          <kbd>Esc</kbd>
        </div>

        <div className="mp-list" id={listId} role="listbox" aria-label={t('composer.model.listAria')}>
          {list()}
        </div>

        <div className="mp-ft">
          <span>{t('composer.model.footer', { count: sourceCount })}</span>
          {onManage !== undefined ? (
            <button
              type="button"
              onClick={onManage}
              data-testid="model-picker-manage-footer"
            >
              {t('composer.model.manage')}
            </button>
          ) : null}
        </div>
      </div>
    </>
  )
}
