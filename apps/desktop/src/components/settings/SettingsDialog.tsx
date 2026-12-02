/**
 * 设置面板（W-002：偏好类开关归设置，标题栏只放状态）。
 *
 * 本轮只落地"通用"页（语言 + 外观占位 + 版本），其余页签留给 P4-06 配置中心；
 * 页签先摆出来是为了让用户知道"以后东西在哪"，但未实现的页签显示明确说明，
 * 不做假控件。
 */

import { useEffect } from 'react'
import type { JSX } from 'react'
import { X } from 'lucide-react'
import { LOCALE_LABELS, SUPPORTED_LOCALES, useI18n } from '@/i18n'
import type { Locale } from '@/i18n/types'
import { settingsStore, useSettings } from '@/stores/settingsStore'
import type { SettingsTab } from '@/stores/settingsStore'
import './settings.css'

const TABS: readonly SettingsTab[] = ['general', 'models', 'roles', 'extensions', 'about']

export default function SettingsDialog(): JSX.Element | null {
  const { open, tab } = useSettings()
  const { t, locale, setLocale } = useI18n()

  useEffect(() => {
    if (!open) {
      return
    }
    const onKey = (event: KeyboardEvent): void => {
      if (event.key === 'Escape') {
        settingsStore.close()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open])

  if (!open) {
    return null
  }

  return (
    <div className="ds-settings-scrim" role="presentation" onClick={() => settingsStore.close()}>
      <section
        className="ds-settings"
        role="dialog"
        aria-modal="true"
        aria-label={t('settings.title')}
        onClick={(event) => event.stopPropagation()}
      >
        <header className="ds-settings__head">
          <h2>{t('settings.title')}</h2>
          <button
            type="button"
            className="ds-settings__close"
            aria-label={t('common.close')}
            title={t('common.close')}
            onClick={() => settingsStore.close()}
          >
            <X aria-hidden="true" className="size-4" />
          </button>
        </header>

        <div className="ds-settings__body">
          <nav className="ds-settings__tabs" role="tablist" aria-label={t('settings.title')}>
            {TABS.map((item) => (
              <button
                key={item}
                type="button"
                role="tab"
                aria-selected={tab === item}
                className={`ds-settings__tab${tab === item ? ' is-active' : ''}`}
                onClick={() => settingsStore.setTab(item)}
              >
                {t(`settings.tab.${item}` as const)}
              </button>
            ))}
          </nav>

          <div className="ds-settings__pane">
            {tab === 'general' ? (
              <>
                <div className="ds-settings__row">
                  <div>
                    <p className="ds-settings__label">{t('settings.language')}</p>
                    <p className="ds-settings__hint">{t('settings.languageHint')}</p>
                  </div>
                  <div className="ds-settings__choices" role="radiogroup" aria-label={t('settings.language')}>
                    {SUPPORTED_LOCALES.map((item: Locale) => (
                      <button
                        key={item}
                        type="button"
                        role="radio"
                        aria-checked={locale === item}
                        className={`ds-settings__choice${locale === item ? ' is-active' : ''}`}
                        onClick={() => setLocale(item)}
                      >
                        {LOCALE_LABELS[item]}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="ds-settings__row">
                  <div>
                    <p className="ds-settings__label">{t('settings.appearance')}</p>
                    <p className="ds-settings__hint">{t('settings.appearanceHint')}</p>
                  </div>
                  <span className="ds-settings__soon">{t('settings.soon')}</span>
                </div>
              </>
            ) : (
              <p className="ds-settings__hint">{t('settings.comingSoon')}</p>
            )}
          </div>
        </div>
      </section>
    </div>
  )
}
