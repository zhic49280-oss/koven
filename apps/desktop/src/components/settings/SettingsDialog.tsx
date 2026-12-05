/**
 * 全屏设置中心（UI 重写 W1「设置」）。
 *
 * 结构照 docs/ui-redesign/koven-settings.html：自带 52px 标题栏（返回 / 标题 /
 * 搜索 / 保存口径 / 当前页）、248px 左导航（7 组 14 入口）、右侧居中内容区
 * （页头 + 面板 + 行）。页签路由与数据仍在各 Tab 内，本组件只做壳、页头与
 * 「模型与路由」一屏两视图的切换。
 *
 * 入口仍由标题栏齿轮与 `settingsStore.open(tab)` 控制，不新开窗口；Esc 关闭并把
 * 焦点还给打开它的按钮（沿用既有行为，补上归还这一步）。
 *
 * `providers` 不再占导航：它是 `models` 屏的第二视图，但 id 保留，外部链接与
 * 已存的状态仍能落到「来源与模型」。
 */

import { useEffect, useRef, useState } from 'react'
import type { JSX } from 'react'
import { ChevronLeft, Search } from 'lucide-react'
import { WINDOW_CONTROLS_RESERVED_PX } from '../../../shared/titlebar'

import { useI18n } from '@/i18n'
import { settingsStore, useSettings } from '@/stores/settingsStore'
import type { SettingsTab } from '@/stores/settingsStore'
import ExtensionsTab from './ExtensionsTab'
import { AboutTab, GeneralTab } from './GeneralTab'
import GatewayTab from './GatewayTab'
import ModelTab from './ModelTab'
import ModelsTab from './ModelsTab'
import SearchTab from './SearchTab'
import { ToolsTab } from './ToolsTab'
import { AccountTab } from './AccountTab'
import RolesTab from './RolesTab'
import ChatTab from './AgentChatTab'
import AgentDelegateTab from './AgentDelegateTab'
import AgentPermissionsTab from './AgentPermissionsTab'
import AgentRuntimeTab from './AgentRuntimeTab'
import MemoryTab from './MemoryTab'
import { fetchSystemPaths } from './settingsApi'
import { readWorkMode } from '../sidebar/workMode'
import SettingsNav from './SettingsNav'
import { groupOf } from './navModel'
import './settings.css'

type ModelPane = 'assign' | 'providers'

/**
 * 「模型与路由」一屏两视图。
 *
 * 两个视图各自持有取数与保存状态，所以第一次访问后**保持挂载**、只切换可见性：
 * 来回切不丢草稿，也不会在打开设置时同时发两路请求。
 */
function ModelsRoute({ initialPane }: { initialPane: ModelPane }): JSX.Element {
  const [pane, setPane] = useState<ModelPane>(initialPane)
  const [mounted, setMounted] = useState<Record<ModelPane, boolean>>({
    assign: true,
    providers: initialPane === 'providers',
  })
  const { t } = useI18n()

  useEffect(() => {
    setPane(initialPane)
    setMounted((prev) => (prev[initialPane] ? prev : { ...prev, [initialPane]: true }))
  }, [initialPane])

  const show = (next: ModelPane): void => {
    setPane(next)
    setMounted((prev) => (prev[next] ? prev : { ...prev, [next]: true }))
  }

  return (
    <>
      <div className="kv-seg kv-models-switch" role="group" aria-label={t('settings.kv.nav.models')}>
        <button
          type="button"
          className="kv-seg__item"
          aria-pressed={pane === 'assign'}
          data-model-pane="assign"
          onClick={() => show('assign')}
        >
          {t('settings.kv.pane.assign')}
        </button>
        <button
          type="button"
          className="kv-seg__item"
          aria-pressed={pane === 'providers'}
          data-model-pane="providers"
          onClick={() => show('providers')}
        >
          {t('settings.kv.pane.providers')}
        </button>
      </div>
      <div className="kv-pane" hidden={pane !== 'assign'} data-model-view="assign">
        {mounted.assign ? <ModelTab /> : null}
      </div>
      <div className="kv-pane" hidden={pane !== 'providers'} data-model-view="providers">
        {mounted.providers ? <ModelsTab /> : null}
      </div>
    </>
  )
}

/** Pane body for a tab id. `providers` renders inside the models screen. */
function paneFor(tab: SettingsTab, modelPane: ModelPane, storagePath: string | null): JSX.Element {
  switch (tab) {
    case 'models':
      return <ModelsRoute initialPane={modelPane} />
    case 'tools':
      return <ToolsTab />
    case 'search':
      return <SearchTab />
    case 'account':
      return <AccountTab />
    case 'roles':
      return <RolesTab />
    case 'chat':
      return <ChatTab />
    case 'permissions':
      return <AgentPermissionsTab />
    case 'delegate':
      return <AgentDelegateTab />
    case 'runtime':
      return <AgentRuntimeTab />
    case 'memory':
      return <MemoryTab />
    case 'extensions':
      return <ExtensionsTab />
    case 'about':
      return <AboutTab storagePath={storagePath} />
    case 'gateway':
      return <GatewayTab />
    case 'general':
    default:
      return <GeneralTab />
  }
}

export default function SettingsDialog(): JSX.Element | null {
  const { open, tab } = useSettings()
  const { t } = useI18n()
  const [query, setQuery] = useState('')
  const [homePath, setHomePath] = useState<string | null>(null)
  const searchRef = useRef<HTMLInputElement>(null)

  // Real data directory for the nav footer. Read once per open; a failure keeps
  // the bundled copy (`settings.storagePath`) instead of an empty footer.
  useEffect(() => {
    if (!open) {
      return undefined
    }
    const controller = new AbortController()
    void fetchSystemPaths(controller.signal)
      .then((paths) => {
        if (!controller.signal.aborted && paths.home.length > 0) {
          setHomePath(paths.home)
        }
      })
      .catch(() => undefined)
    return () => {
      controller.abort()
    }
  }, [open])

  useEffect(() => {
    if (!open) {
      return
    }
    // 焦点归还：记住打开设置前的位置，关闭时还回去。
    const opener = typeof document === 'undefined' ? null : document.activeElement
    const onKey = (event: KeyboardEvent): void => {
      const meta = event.metaKey || event.ctrlKey
      if (meta && event.key.toLowerCase() === 'f') {
        event.preventDefault()
        searchRef.current?.focus()
        return
      }
      if (event.key === 'Escape') {
        settingsStore.close()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => {
      window.removeEventListener('keydown', onKey)
      if (opener instanceof HTMLElement) {
        opener.focus()
      }
    }
  }, [open])

  if (!open) {
    return null
  }

  // 团队页（角色 / 团队预设）只在工作室存在；日常空间落到通用页，
  // 避免出现一套「没用的人格配置」。
  const requested: SettingsTab = tab
  const activeTab: SettingsTab =
    requested === 'roles' && readWorkMode() !== 'dev' ? 'general' : requested
  // providers 是 models 屏的第二视图：导航高亮与页头都按 models 走。
  const navTab: SettingsTab = activeTab === 'providers' ? 'models' : activeTab
  const modelPane: ModelPane = activeTab === 'providers' ? 'providers' : 'assign'

  const group = groupOf(navTab)
  const labelOf = (item: SettingsTab): string => t(`settings.kv.nav.${item}` as never)

  return (
    <div className="kv-settings-scrim">
      <section
        className="kv-settings"
        role="dialog"
        aria-modal="true"
        aria-label={t('settings.title')}
        data-settings-tab={navTab}
      >
        {/* Drag strip: the overlay covers the title bar, so without this the window cannot move.
            It stops before the native buttons so a drag can never eat their clicks. */}
        <div
          className="kv-settings__drag"
          aria-hidden="true"
          style={{ right: WINDOW_CONTROLS_RESERVED_PX }}
        />

        <header className="kv-titlebar" style={{ paddingRight: WINDOW_CONTROLS_RESERVED_PX }}>
          <button
            type="button"
            className="kv-titlebar__back"
            onClick={() => settingsStore.close()}
            data-testid="settings-close"
            aria-label={t('settings.back')}
            title={t('settings.back')}
          >
            <ChevronLeft size={15} strokeWidth={1.6} aria-hidden="true" />
            <span>{t('settings.back')}</span>
          </button>

          <div className="kv-titlebar__title">
            <span className="kv-titlebar__name">{t('settings.title')}</span>
            <span className="kv-titlebar__sep" aria-hidden="true" />
            <span className="kv-titlebar__app">koven-agent</span>
          </div>

          <label className="kv-titlebar__search">
            <Search size={14} strokeWidth={1.5} aria-hidden="true" />
            <input
              ref={searchRef}
              type="search"
              value={query}
              placeholder={t('settings.kv.searchPlaceholder')}
              aria-label={t('settings.kv.searchPlaceholder')}
              onChange={(event) => setQuery(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === 'Escape' && query !== '') {
                  // 清空搜索优先，不顺手关掉设置。
                  event.stopPropagation()
                  setQuery('')
                }
              }}
            />
            <kbd>⌘F</kbd>
          </label>

          <span className="kv-save-state">
            <span className="kv-save-state__dot" aria-hidden="true" />
            {t('settings.localOnly')}
          </span>
          <span className="kv-titlebar__page" data-current-page={navTab}>
            {labelOf(navTab)}
          </span>
        </header>

        <div className="kv-body">
          <SettingsNav
            tab={navTab}
            query={query}
            storagePath={homePath}
            onClearSearch={() => setQuery('')}
            onSelect={(item) => settingsStore.setTab(item)}
          />

          <main
            className="kv-content"
            id="settings-pane"
            role="tabpanel"
            aria-labelledby={`settings-tab-${navTab}`}
          >
            <div className="kv-content__inner">
              <header className="kv-page-head">
                <div className="kv-page-head__text">
                  <span className="kv-page-head__eyebrow">{t(group.labelKey)}</span>
                  <h1>{labelOf(navTab)}</h1>
                  <p>{t(`settings.kv.desc.${navTab}` as never)}</p>
                </div>
              </header>
              {paneFor(navTab, modelPane, homePath)}
            </div>
          </main>
        </div>
      </section>
    </div>
  )
}
