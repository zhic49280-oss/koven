/** 配置中心 · 通用与关于。 */

import { useCallback, useEffect, useState } from 'react'
import type { JSX } from 'react'
import { LOCALE_LABELS, SUPPORTED_LOCALES, useI18n } from '@/i18n'
import type { Locale, MessageKey } from '@/i18n/types'
import { useTheme } from '@/stores/themeStore'
import type { ThemePreference } from '@/theme/themeMode'
import { EngineSection } from './EnginePanel'
import { ConfigFilesCard } from './ConfigFilesCard'
import { ErrorBanner, SectionHead, toUiError } from './SettingsBits'
import type { UiError } from './SettingsBits'
import { fetchDiagnosticsArchive, fetchSystemPaths, openSystemDir } from './settingsApi'
import type { SystemDirKey, SystemPathsRecord } from './settingsApi'

/** 目录行的固定顺序：家目录在最上面，其余按配置 → 技能 → 日志 → 数据库。 */
export const SYSTEM_DIR_ROWS: readonly {
  key: SystemDirKey
  /** `SystemPathsRecord` 里对应的字段名（不含 seeded）。 */
  field: 'home' | 'config_dir' | 'skills_dir' | 'logs_dir' | 'db_dir'
  labelKey: MessageKey
}[] = [
  { key: 'home', field: 'home', labelKey: 'settings.paths.home' },
  { key: 'config', field: 'config_dir', labelKey: 'settings.paths.config' },
  { key: 'skills', field: 'skills_dir', labelKey: 'settings.paths.skills' },
  { key: 'logs', field: 'logs_dir', labelKey: 'settings.paths.logs' },
  { key: 'db', field: 'db_dir', labelKey: 'settings.paths.db' },
]

/**
 * 路径过长时省略中间、保留头尾。
 *
 * Windows 路径的关键信息在两端（盘符与末级目录），纯 CSS 只能截尾部，所以这里
 * 先按字符数折中；容器仍保留 `ds-cfg-table__url` 的 ellipsis 兜底。
 */
export function middleEllipsis(value: string, max = 46): string {
  if (value.length <= max) {
    return value
  }
  const tail = Math.ceil((max - 1) / 2)
  const head = max - 1 - tail
  return `${value.slice(0, head)}…${value.slice(value.length - tail)}`
}

/**
 * 三个卡片都不参与收缩：窗口高度压到最小值（720）时，让页面整体滚动，
 * 而不是把卡片压扁导致行与行叠在一起。
 */
const CARD_FLEX = { flex: 'none' } as const

/** 外观三态的固定顺序与文案 key（跟随系统 → 浅色 → 深色）。 */
export const APPEARANCE_OPTIONS: readonly { value: ThemePreference; labelKey: MessageKey }[] = [
  { value: 'system', labelKey: 'settings.appearance.system' },
  { value: 'light', labelKey: 'settings.appearance.light' },
  { value: 'dark', labelKey: 'settings.appearance.dark' },
]

/**
 * 外观单选：纯展示组件，状态与持久化由 themeStore 负责。
 * 拆出来是为了在 SSR 测试里逐态验证 aria-checked，不依赖 jsdom。
 */
export function AppearanceSection({
  preference,
  onChange,
}: {
  preference: ThemePreference
  onChange: (next: ThemePreference) => void
}): JSX.Element {
  const { t } = useI18n()
  return (
    <div className="ds-cfg-row" data-settings-appearance>
      <div>
        <p className="ds-cfg-row__label">{t('settings.appearance')}</p>
        <p className="ds-cfg-hint">{t('settings.appearanceHint')}</p>
      </div>
      <div
        className="ds-cfg-choices"
        role="radiogroup"
        aria-label={t('settings.appearance')}
        data-theme-choices
      >
        {APPEARANCE_OPTIONS.map((option) => {
          const selected = preference === option.value
          return (
            <button
              key={option.value}
              type="button"
              role="radio"
              aria-checked={selected}
              data-theme-choice={option.value}
              className={`ds-cfg-choice${selected ? ' is-active' : ''}`}
              onClick={() => onChange(option.value)}
            >
              {t(option.labelKey)}
            </button>
          )
        })}
      </div>
    </div>
  )
}

/** 「数据目录」区块：列出真实路径，并支持交给系统资源管理器打开。 */
function SystemPathsSection(): JSX.Element {
  const { t } = useI18n()
  const [paths, setPaths] = useState<SystemPathsRecord | null>(null)
  const [loadError, setLoadError] = useState<UiError | null>(null)
  const [opening, setOpening] = useState<SystemDirKey | ''>('')
  const [openError, setOpenError] = useState<UiError | null>(null)

  const load = useCallback(async (signal?: AbortSignal): Promise<void> => {
    setLoadError(null)
    try {
      setPaths(await fetchSystemPaths(signal))
    } catch (exc) {
      // 组件已卸载/切页导致的取消不算失败，避免无意义的错误条。
      if (signal?.aborted === true) {
        return
      }
      setPaths(null)
      setLoadError(toUiError(exc))
    }
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    void load(controller.signal)
    return () => controller.abort()
  }, [load])

  async function onOpen(which: SystemDirKey): Promise<void> {
    setOpening(which)
    setOpenError(null)
    try {
      await openSystemDir(which)
    } catch (exc) {
      setOpenError(toUiError(exc))
    } finally {
      setOpening('')
    }
  }

  return (
    <section className="ds-cfg-sec" style={CARD_FLEX} data-settings-paths>
      <SectionHead
        eyebrow={t('settings.paths.eyebrow')}
        title={t('settings.paths.title')}
        hint={t('settings.paths.hint')}
      />
      <ErrorBanner error={loadError} />
      <ErrorBanner error={openError} />
      {loadError !== null ? (
        <button
          type="button"
          className="ds-cfg-btn"
          data-path-retry
          onClick={() => void load()}
        >
          {t('common.retry')}
        </button>
      ) : paths === null ? (
        // 首帧与请求中只占一行提示，区块标题始终在，不会白屏。
        <p className="ds-cfg-empty">{t('settings.paths.loading')}</p>
      ) : (
        SYSTEM_DIR_ROWS.map((row) => {
          const full = paths[row.field]
          const busy = opening === row.key
          return (
            <div className="ds-cfg-row" key={row.key} data-path-row={row.key}>
              <div>
                <p className="ds-cfg-row__label">{t(row.labelKey)}</p>
                <code className="ds-cfg-table__url" title={full === '' ? undefined : full}>
                  {full === '' ? '—' : middleEllipsis(full)}
                </code>
              </div>
              <button
                type="button"
                className="ds-cfg-btn"
                disabled={opening !== ''}
                data-path-open={row.key}
                aria-label={`${t('settings.paths.open')} ${t(row.labelKey)}`}
                onClick={() => void onOpen(row.key)}
              >
                {busy ? t('settings.paths.opening') : t('settings.paths.open')}
              </button>
            </div>
          )
        })
      )}
    </section>
  )
}

/**
 * 「导出诊断日志」：后端只读打包 → 原生保存对话框 → 用户选路径落盘。
 * 不联网上报；取消保存不算错误，也不显示成功路径。
 */
function DiagnosticsSection(): JSX.Element {
  const { t } = useI18n()
  const [busy, setBusy] = useState(false)
  const [savedPath, setSavedPath] = useState('')
  const [error, setError] = useState<UiError | null>(null)

  async function onExport(): Promise<void> {
    setBusy(true)
    setError(null)
    setSavedPath('')
    try {
      const bridge = typeof window === 'undefined' ? undefined : window.ds
      if (bridge === undefined || typeof bridge.saveFile !== 'function') {
        throw new Error(t('settings.diagnostics.unavailable'))
      }
      const archive = await fetchDiagnosticsArchive()
      const result = await bridge.saveFile({
        defaultName: archive.filename,
        data: archive.bytes,
      })
      if (result.saved && result.path !== null) {
        setSavedPath(result.path)
      }
    } catch (exc) {
      setError(toUiError(exc))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="ds-cfg-sec" style={CARD_FLEX} data-settings-diagnostics>
      <SectionHead
        eyebrow={t('settings.diagnostics.eyebrow')}
        title={t('settings.diagnostics.title')}
        hint={t('settings.diagnostics.hint')}
      />
      <ErrorBanner error={error} />
      {savedPath !== '' ? (
        <p className="ds-cfg-hint" data-diagnostics-saved title={savedPath}>
          {t('settings.diagnostics.saved', { path: middleEllipsis(savedPath) })}
        </p>
      ) : null}
      <div className="ds-cfg-row">
        <div>
          <p className="ds-cfg-row__label">{t('settings.diagnostics.action')}</p>
          <p className="ds-cfg-hint">{t('settings.diagnostics.actionHint')}</p>
        </div>
        <button
          type="button"
          className="ds-cfg-btn"
          data-diagnostics-export
          aria-busy={busy}
          disabled={busy}
          onClick={() => void onExport()}
        >
          {busy ? t('settings.diagnostics.exporting') : t('settings.diagnostics.export')}
        </button>
      </div>
    </section>
  )
}

export function GeneralTab(): JSX.Element {
  const { t, locale, setLocale } = useI18n()
  const { preference, setPreference } = useTheme()
  return (
    <div className="ds-cfg-page ds-cfg-page--general ds-cfg-scroll">
      <section className="ds-cfg-sec" style={CARD_FLEX}>
        <SectionHead
          eyebrow={t('settings.general.eyebrow')}
          title={t('settings.title')}
          hint={t('settings.general.hint')}
        />
        <div className="ds-cfg-row">
          <div>
            <p className="ds-cfg-row__label">{t('settings.language')}</p>
            <p className="ds-cfg-hint">{t('settings.languageHint')}</p>
          </div>
          <div className="ds-cfg-choices" role="radiogroup" aria-label={t('settings.language')}>
            {SUPPORTED_LOCALES.map((item: Locale) => (
              <button
                key={item}
                type="button"
                role="radio"
                aria-checked={locale === item}
                className={`ds-cfg-choice${locale === item ? ' is-active' : ''}`}
                onClick={() => setLocale(item)}
              >
                {LOCALE_LABELS[item]}
              </button>
            ))}
          </div>
        </div>
        <AppearanceSection preference={preference} onChange={setPreference} />
      </section>
      <SystemPathsSection />
      <DiagnosticsSection />
      <ConfigFilesCard />
      <div style={CARD_FLEX}>
        <EngineSection />
      </div>
    </div>
  )
}

export function AboutTab(): JSX.Element {
  const { t } = useI18n()
  return (
    <div className="ds-cfg-page ds-cfg-page--about">
      <section className="ds-cfg-sec">
        <SectionHead eyebrow={t('settings.about.eyebrow')} title={t('settings.about.title')} />
        <dl className="ds-cfg-facts">
          <div>
            <dt>{t('settings.about.version')}</dt>
            <dd>{__APP_VERSION__}</dd>
          </div>
          <div>
            <dt>{t('settings.about.storage')}</dt>
            <dd className="ds-cfg-mono">{t('settings.storagePath')}</dd>
          </div>
          <div>
            <dt>{t('settings.about.keys')}</dt>
            <dd>{t('settings.about.keysValue')}</dd>
          </div>
        </dl>
        <p className="ds-cfg-hint">{t('settings.about.note')}</p>
      </section>
    </div>
  )
}
