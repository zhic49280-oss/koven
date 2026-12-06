/**
 * 对话与上下文 — design screen `chat`.
 *
 * Wired: `compression.max_context_ratio` (the design's "本轮超过上限 80% 时触发"
 * switch is exactly 0.8 vs 0.95) and `streaming.enabled` (逐字 / 完成再显示; the
 * middle option has no backend and stays disabled). Everything else keeps the
 * design's controls but is marked `data-wired="false"`.
 */

import type { JSX } from 'react'
import { useI18n } from '@/i18n'
import { PageHead, Panel, Row, Seg, Switch } from '../primitives'
import { NumberField, TextArea } from '../fields'
import { configBool, configNumber, useSystemConfig } from '../useConfig'
import { useToast } from '../context'

const RATIO_ON = 0.8
const RATIO_OFF = 0.95

export default function ChatPage(): JSX.Element {
  const { t } = useI18n()
  const toast = useToast()
  const sys = useSystemConfig()

  const streaming = configBool(sys.values, 'streaming.enabled')
  const ratio = configNumber(sys.values, 'compression.max_context_ratio')
  const autoCompress = ratio !== null && ratio <= RATIO_ON

  const save = async (key: string, value: boolean | number): Promise<void> => {
    if (await sys.save(key, value)) {
      toast.show(t('settings.v2.common.saved'))
    }
  }

  return (
    <>
      <PageHead
        eyebrow={t('settings.v2.group.agent')}
        title={t('settings.v2.chat.title')}
        desc={t('settings.v2.chat.desc')}
      />

      <Panel title={t('settings.v2.chat.p1.title')} desc={t('settings.v2.chat.p1.desc')}>
        <div className="row stack">
          <TextArea
            value={t('settings.v2.chat.prompt.value')}
            ariaLabel={t('settings.v2.chat.prompt.aria')}
            disabled
          />
        </div>
      </Panel>

      <Panel title={t('settings.v2.chat.p2.title')} desc={t('settings.v2.chat.p2.desc')}>
        <Row
          rowKey="chat.contextLimit"
          label={t('settings.v2.chat.r.limit.label')}
          hint={t('settings.v2.chat.r.limit.hint')}
          ctl={
            <div className="row-ctl">
              <NumberField
                value={null}
                width={76}
                disabled
                ariaLabel={t('settings.v2.chat.r.limit.label')}
                onCommit={() => undefined}
              />
              <span className="mono dim">{t('settings.v2.chat.r.limit.unit')}</span>
            </div>
          }
        />
        <Row
          rowKey="chat.autoCompress"
          label={t('settings.v2.chat.r.compress.label')}
          hint={t('settings.v2.chat.r.compress.hint')}
          ctl={
            <Switch
              checked={autoCompress}
              label={t('settings.v2.chat.r.compress.label')}
              onChange={(next) => {
                void save('compression.max_context_ratio', next ? RATIO_ON : RATIO_OFF)
              }}
            />
          }
        />
        <Row
          rowKey="chat.injectMemory"
          label={t('settings.v2.chat.r.memory.label')}
          hint={t('settings.v2.chat.r.memory.hint')}
          ctl={
            <Switch
              checked={false}
              wired={false}
              label={t('settings.v2.chat.r.memory.label')}
              onChange={() => undefined}
            />
          }
        />
        <Row
          rowKey="chat.streaming"
          label={t('settings.v2.chat.r.stream.label')}
          ctl={
            <Seg
              ariaLabel={t('settings.v2.chat.r.stream.label')}
              value={streaming === null ? null : streaming ? 'char' : 'done'}
              onChange={(next) => {
                void save('streaming.enabled', next === 'char')
              }}
              options={[
                { value: 'char', label: t('settings.v2.chat.r.stream.char') },
                { value: 'segment', label: t('settings.v2.chat.r.stream.segment'), wired: false },
                { value: 'done', label: t('settings.v2.chat.r.stream.done') },
              ]}
            />
          }
        />
        <Row
          rowKey="chat.temperature"
          label={t('settings.v2.chat.r.temp.label')}
          hint={t('settings.v2.chat.r.temp.hint')}
          ctl={
            <div className="row-ctl">
              <NumberField
                value={null}
                width={64}
                disabled
                ariaLabel={t('settings.v2.chat.r.temp.label')}
                onCommit={() => undefined}
              />
              <span className="mono dim">{t('settings.v2.chat.r.temp.unit')}</span>
            </div>
          }
        />
      </Panel>

      <Panel title={t('settings.v2.chat.p3.title')}>
        <Row
          rowKey="chat.toolTrace"
          label={t('settings.v2.chat.r.trace.label')}
          hint={t('settings.v2.chat.r.trace.hint')}
          ctl={
            <Seg
              ariaLabel={t('settings.v2.chat.r.trace.label')}
              value={null}
              onChange={() => undefined}
              options={[
                { value: 'fold', label: t('settings.v2.chat.r.trace.fold'), wired: false },
                { value: 'open', label: t('settings.v2.chat.r.trace.open'), wired: false },
              ]}
            />
          }
        />
        <Row
          rowKey="chat.collapseReply"
          label={t('settings.v2.chat.r.collapse.label')}
          hint={t('settings.v2.chat.r.collapse.hint')}
          ctl={
            <Switch
              checked={false}
              wired={false}
              label={t('settings.v2.chat.r.collapse.label')}
              onChange={() => undefined}
            />
          }
        />
      </Panel>
    </>
  )
}
