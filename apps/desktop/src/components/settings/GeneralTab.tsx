/** 配置中心 · 通用与关于。 */

import type { JSX } from 'react'
import { LOCALE_LABELS, SUPPORTED_LOCALES, useI18n } from '@/i18n'
import type { Locale } from '@/i18n/types'
import { EngineSection } from './EnginePanel'
import { SectionHead } from './SettingsBits'

export function GeneralTab(): JSX.Element {
  const { t, locale, setLocale } = useI18n()
  return (
    <div className="ds-cfg-page ds-cfg-page--general">
      <section className="ds-cfg-sec">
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
        <div className="ds-cfg-row">
          <div>
            <p className="ds-cfg-row__label">{t('settings.appearance')}</p>
            <p className="ds-cfg-hint">{t('settings.appearanceHint')}</p>
          </div>
          <span className="ds-cfg-soon">{t('settings.soon')}</span>
        </div>
      </section>
      <EngineSection />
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
            <dd>0.1.0</dd>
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
