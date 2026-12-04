/**
 * Settings -> Basic -> Gateway.
 *
 * Only two keys live here, one per row, each written with a single
 * `PUT /api/v1/system/config`:
 *   - `gateway.host` (non-empty string; trimmed before writing)
 *   - `gateway.port` (1-65535, commits on blur/Enter)
 *
 * Missing values stay empty ("not set") instead of a fabricated default. The
 * page reuses `ConfigPage`, so it gets the inline error + retry and the
 * first-read skeleton for free.
 */

import type { JSX } from 'react'

import { ConfigPageView, configDrafts, useConfigForm } from './ConfigPage'
import type { ConfigPageViewProps, ConfigRowSpec } from './ConfigPage'
import type { SystemConfigValue } from './settingsApi'

export const GATEWAY_KEYS = {
  host: 'gateway.host',
  port: 'gateway.port',
} as const

export type GatewayKey = (typeof GATEWAY_KEYS)[keyof typeof GATEWAY_KEYS]

export const GATEWAY_KEY_LIST: readonly GatewayKey[] = [GATEWAY_KEYS.host, GATEWAY_KEYS.port]

export const GATEWAY_ROWS: readonly ConfigRowSpec<GatewayKey>[] = [
  {
    kind: 'text',
    key: GATEWAY_KEYS.host,
    inputId: 'gateway-host',
    labelKey: 'settings.gateway.host',
    placeholderKey: 'settings.configFile.unset',
  },
  {
    kind: 'number',
    key: GATEWAY_KEYS.port,
    inputId: 'gateway-port',
    labelKey: 'settings.gateway.port',
    min: 1,
    max: 65535,
  },
]

export function gatewayDrafts(
  values: Record<string, SystemConfigValue>
): Record<GatewayKey, string> {
  return configDrafts(GATEWAY_KEY_LIST, values)
}

export type GatewayViewProps = Omit<
  ConfigPageViewProps<GatewayKey>,
  'pane' | 'titleKey' | 'rows'
>

export function GatewayView(props: GatewayViewProps): JSX.Element {
  return (
    <ConfigPageView
      {...props}
      pane="gateway"
      titleKey="settings.gateway.title"
      hintKey="settings.gateway.hint"
      rows={GATEWAY_ROWS}
    />
  )
}

export default function GatewayTab(): JSX.Element {
  const form = useConfigForm(GATEWAY_KEY_LIST)

  return (
    <GatewayView
      loaded={form.config !== null}
      loadError={form.loadError}
      values={form.values}
      drafts={form.drafts}
      saving={form.saving}
      errors={form.errors}
      onDraft={form.onDraft}
      onCommitNumber={form.onCommitNumber}
      onCommitText={form.onCommitText}
      onSelect={form.onSelect}
      onToggle={form.onToggle}
      onRetry={form.onRetry}
      onRetryLoad={form.onReload}
    />
  )
}
