/**
 * 通用与外观 — design screen `general` (docs/ui-redesign/koven-settings.html).
 *
 * Wired for real: the three theme cards (theme store), the interface language
 * (i18n store), reduced motion (`koven-motion`), the data directory (`/system/paths`
 * + `/system/open-dir`) and the diagnostics zip (`/diagnostics/export`).
 * Rows without a backend switch render disabled with `data-wired="false"`.
 */

import type { JSX } from 'react'
import { useCallback, useState } from 'react'
import { LOCALE_LABELS, SUPPORTED_LOCALES, useI18n } from '@/i18n'
import type { Locale, MessageKey } from '@/i18n/types'
import { useUiTheme } from '@/ui/theme'
import type { UiThemePref } from '@/ui/theme'
import {
  fetchDiagnosticsArchive,
  fetchSystemPaths,
  openSystemDir,
} from '@/api/settings'
import { Btn, PageHead, Panel, PathBox, Row, Seg, Switch } from '../primitives'
import { useToast } from '../context'
import { messageOf, useResource } from '../useConfig'
import { motionSourceKey, useMotionPreference } from '../motion'

const THEME_ORDER: readonly UiThemePref[] = ['dark', 'light', 'system']
const THEME_KEYS: Record<UiThemePref, MessageKey> = {
  dark: 'settings.v2.general.theme.dark',
  light: 'settings.v2.general.theme.light',
  system: 'settings.v2.general.theme.system',
}

/** Swatch colours are the design's own previews of the *other* themes. */
const THEME_SWATCH: Record<UiThemePref, { left: string; right: string }> = {
  dark: { left: '#0b0f16', right: '#111722' },
  light: { left: '#f4f7fa', right: '#fff' },
  system: { left: '#0b0f16', right: 'linear-gradient(180deg,#111722 50%,#fff 50%)' },
}

export default function GeneralPage(): JSX.Element {
  const { t, locale, setLocale } = useI18n()
  const theme = useUiTheme()
  const motion = useMotionPreference()
  const toast = useToast()
  const [busy, setBusy] = useState(false)

  const paths = useResource('settings-paths', (signal) => fetchSystemPaths(signal))

  const exportDiagnostics = useCallback(async () => {
    setBusy(true)
    try {
      const archive = await fetchDiagnosticsArchive()
      const blob = new Blob([archive.bytes as unknown as BlobPart], { type: 'application/zip' })
      const url = URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = url
      link.download = archive.filename
      link.click()
      URL.revokeObjectURL(url)
      toast.show(t('settings.v2.general.diagnostics.done'))
    } catch (caught) {
      toast.show(messageOf(caught))
    } finally {
      setBusy(false)
    }
  }, [t, toast])

  const openHome = useCallback(async () => {
    try {
      await openSystemDir('home')
    } catch (caught) {
      toast.show(messageOf(caught))
    }
  }, [toast])

  return (
    <>
      <PageHead
        eyebrow={t('settings.v2.group.workspace')}
        title={t('settings.v2.general.title')}
        desc={t('settings.v2.general.desc')}
      />

      <Panel title={t('settings.v2.general.p1.title')} desc={t('settings.v2.general.p1.desc')}>
        <Row
          rowKey="appearance.theme"
          label={t('settings.v2.general.r.theme.label')}
          hint={t('settings.v2.general.r.theme.hint')}
          ctl={
            <div className="theme-cards">
              {THEME_ORDER.map((preference) => {
                const swatch = THEME_SWATCH[preference]
                return (
                  <button
                    key={preference}
                    type="button"
                    className="theme-card"
                    aria-pressed={theme.preference === preference}
                    data-theme={preference}
                    onClick={() => {
                      theme.setPreference(preference)
                      toast.show(
                        t('settings.v2.general.theme.toast', {
                          theme: t(THEME_KEYS[preference]),
                        })
                      )
                    }}
                  >
                    <span className="swatch">
                      <span className="l" style={{ background: swatch.left }} />
                      <span className="r" style={{ background: swatch.right }}>
                        <i />
                        <i />
                        <i />
                      </span>
                    </span>
                    <span className="lbl">
                      {preference === 'dark' ? (
                        <i className="dot" style={{ background: 'var(--accent)' }} />
                      ) : null}
                      {t(THEME_KEYS[preference])}
                    </span>
                  </button>
                )
              })}
            </div>
          }
        />
        <Row
          rowKey="appearance.bodySize"
          tall
          label={t('settings.v2.general.r.size.label')}
          hint={t('settings.v2.general.r.size.hint')}
          ctl={
            <Seg
              value={null}
              ariaLabel={t('settings.v2.general.r.size.label')}
              onChange={() => undefined}
              options={[
                { value: 'compact', label: t('settings.v2.general.r.size.compact'), wired: false },
                { value: 'normal', label: t('settings.v2.general.r.size.normal'), wired: false },
                { value: 'loose', label: t('settings.v2.general.r.size.loose'), wired: false },
              ]}
            />
          }
        />
        <Row
          rowKey="appearance.locale"
          tall
          label={t('settings.v2.general.r.locale.label')}
          hint={t('settings.v2.general.r.locale.hint')}
          ctl={
            <select
              className="field"
              value={locale}
              aria-label={t('settings.v2.general.r.locale.label')}
              onChange={(event) => setLocale(event.target.value as Locale)}
            >
              {SUPPORTED_LOCALES.map((item) => (
                <option key={item} value={item}>
                  {LOCALE_LABELS[item]}
                </option>
              ))}
            </select>
          }
        />
        <Row
          rowKey="appearance.motion"
          label={t('settings.v2.general.r.motion.label')}
          hint={t('settings.v2.general.r.motion.hint')}
          ctl={
            <div className="row-ctl" data-testid="motion-root" data-reduce={motion.reduce ? 'true' : 'false'} style={{ gap: 9 }}>
              <span className="chip" style={{ fontSize: 9.5 }}>
                {t(motionSourceKey(motion.preference))}
              </span>
              <button
                type="button"
                className="switch"
                role="switch"
                aria-checked={motion.reduce}
                aria-label={t('settings.v2.general.r.motion.label')}
                data-testid="motion-switch"
                onClick={() => {
                  const next = motion.reduce ? 'full' : 'reduce'
                  motion.setPreference(next)
                  toast.show(
                    t(
                      next === 'reduce'
                        ? 'settings.v2.general.motion.nowReduced'
                        : 'settings.v2.general.motion.nowFull'
                    )
                  )
                }}
              >
                <i />
              </button>
            </div>
          }
        />
      </Panel>

      <Panel title={t('settings.v2.general.p2.title')} desc={t('settings.v2.general.p2.desc')}>
        <Row
          rowKey="startup.restore"
          label={t('settings.v2.general.r.restore.label')}
          hint={t('settings.v2.general.r.restore.hint')}
          ctl={<Switch checked={false} wired={false} label={t('settings.v2.general.r.restore.label')} onChange={() => undefined} />}
        />
        <Row
          rowKey="startup.daemon"
          label={t('settings.v2.general.r.daemon.label')}
          hint={t('settings.v2.general.r.daemon.hint')}
          ctl={<Switch checked={false} wired={false} label={t('settings.v2.general.r.daemon.label')} onChange={() => undefined} />}
        />
        <Row
          rowKey="startup.channel"
          tall
          label={t('settings.v2.general.r.channel.label')}
          ctl={
            <select className="field" disabled data-wired="false" aria-label={t('settings.v2.general.r.channel.label')}>
              <option>{t('settings.v2.general.r.channel.stable')}</option>
              <option>{t('settings.v2.general.r.channel.preview')}</option>
              <option>{t('settings.v2.general.r.channel.auto')}</option>
            </select>
          }
        />
        <Row
          rowKey="startup.dataDir"
          label={t('settings.v2.general.r.dataDir.label')}
          hint={t('settings.v2.general.r.dataDir.hint')}
          ctl={
            <div className="row-ctl">
              <PathBox>
                {paths.data?.home || t('settings.v2.common.unknown')}
              </PathBox>
              <Btn onClick={openHome} wired={paths.data !== null}>
                {t('settings.v2.general.r.dataDir.open')}
              </Btn>
            </div>
          }
        />
      </Panel>

      <Panel title={t('settings.v2.general.p3.title')} desc={t('settings.v2.general.p3.desc')}>
        <Row
          rowKey="diagnostics.export"
          label={t('settings.v2.general.r.diagnostics.label')}
          ctl={
            <Btn onClick={exportDiagnostics} wired={!busy}>
              {t('settings.v2.general.r.diagnostics.export')}
            </Btn>
          }
        />
      </Panel>
    </>
  )
}
