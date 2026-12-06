/**
 * 关于与更新 — design screen `about`.
 *
 * Real: the running version (`__APP_VERSION__`) and the diagnostics zip
 * (`GET /diagnostics/export`). Update channel / check are not exposed by this build's
 * bridge, so they render disabled with `data-wired="false"`.
 */

import type { JSX } from 'react'
import { useCallback, useState } from 'react'
import { useI18n } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import { Btn, PageHead, Panel, Row } from '../primitives'
import { fetchDiagnosticsArchive } from '@/ui/settingsApi'
import { messageOf } from '../useConfig'
import { useToast } from '../context'

const CHANGES: readonly { textKey: MessageKey; metaKey: MessageKey }[] = [
  { textKey: 'settings.v2.about.change.1', metaKey: 'settings.v2.about.change.1.meta' },
  { textKey: 'settings.v2.about.change.2', metaKey: 'settings.v2.about.change.2.meta' },
  { textKey: 'settings.v2.about.change.3', metaKey: 'settings.v2.about.change.3.meta' },
]

function electronVersion(): string | null {
  const match = /Electron\/([\d.]+)/.exec(navigator.userAgent)
  return match === null ? null : match[1]
}

export default function AboutPage(): JSX.Element {
  const { t } = useI18n()
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const electron = electronVersion()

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
      toast.show(t('settings.v2.common.exported'))
    } catch (caught) {
      toast.show(messageOf(caught))
    } finally {
      setBusy(false)
    }
  }, [t, toast])

  return (
    <>
      <PageHead
        eyebrow={t('settings.v2.group.about')}
        title={t('settings.v2.about.title')}
        desc={t('settings.v2.about.desc')}
      />

      <Panel
        title={`Koven ${__APP_VERSION__}`}
        desc={electron === null ? undefined : `Electron ${electron}`}
      >
        <Row
          rowKey="about.channel"
          tall
          label={t('settings.v2.about.r.channel.label')}
          ctl={
            <select
              className="field"
              disabled
              data-wired="false"
              aria-label={t('settings.v2.about.r.channel.label')}
            >
              <option>{t('settings.v2.about.r.channel.stable')}</option>
              <option>{t('settings.v2.about.r.channel.preview')}</option>
            </select>
          }
        />
        <Row
          rowKey="about.check"
          label={t('settings.v2.about.r.check.label')}
          hint={t('settings.v2.about.r.check.hint')}
          ctl={<Btn wired={false}>{t('settings.v2.about.r.check.action')}</Btn>}
        />
      </Panel>

      <Panel title={t('settings.v2.about.p2.title')}>
        {CHANGES.map((change) => (
          <div className="mem-item" key={change.textKey}>
            <div>
              <p>{t(change.textKey)}</p>
              <time>{t(change.metaKey)}</time>
            </div>
          </div>
        ))}
      </Panel>

      <Panel title={t('settings.v2.about.p3.title')}>
        <Row
          rowKey="about.license"
          label={t('settings.v2.about.r.license.label')}
          ctl={<Btn wired={false}>{t('settings.v2.about.r.license.action')}</Btn>}
        />
        <Row
          rowKey="about.diagnostics"
          label={t('settings.v2.about.r.diagnostics.label')}
          hint={t('settings.v2.about.r.diagnostics.hint')}
          ctl={
            <Btn onClick={exportDiagnostics} wired={!busy}>
              {t('settings.v2.about.r.diagnostics.action')}
            </Btn>
          }
        />
        <Row
          rowKey="about.reset"
          label={t('settings.v2.about.r.reset.label')}
          hint={t('settings.v2.about.r.reset.hint')}
          ctl={
            <Btn variant="danger" wired={false}>
              {t('settings.v2.about.r.reset.action')}
            </Btn>
          }
        />
      </Panel>
    </>
  )
}
