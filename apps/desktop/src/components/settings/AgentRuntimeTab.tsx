/**
 * Settings -> Agent -> Terminal & browser.
 *
 * Keys written one per request through `PUT /api/v1/system/config`:
 *   - `terminal.shell`       (auto | pwsh | powershell | cmd)
 *   - `terminal.timeout_s`   (5-3600)
 *   - `browser.headless`
 *   - `browser.timeout_s`    (5-600)
 *
 * The shell select commits on change; numbers commit on blur/Enter; the
 * headless row commits on toggle. A blank shell value shows the real "not set"
 * option instead of pretending `auto` was configured.
 */

import type { JSX } from 'react'

import { ConfigPageView, configDrafts, useConfigForm } from './ConfigPage'
import type { ConfigChoiceOption, ConfigPageViewProps, ConfigRowSpec } from './ConfigPage'
import type { SystemConfigValue } from './settingsApi'

export const RUNTIME_KEYS = {
  shell: 'terminal.shell',
  commandTimeout: 'terminal.timeout_s',
  headless: 'browser.headless',
  browserTimeout: 'browser.timeout_s',
} as const

export type RuntimeKey = (typeof RUNTIME_KEYS)[keyof typeof RUNTIME_KEYS]

export const RUNTIME_KEY_LIST: readonly RuntimeKey[] = [
  RUNTIME_KEYS.shell,
  RUNTIME_KEYS.commandTimeout,
  RUNTIME_KEYS.headless,
  RUNTIME_KEYS.browserTimeout,
]

/** Backend enum order: auto / pwsh / powershell / cmd. */
export const SHELL_OPTIONS: readonly ConfigChoiceOption[] = [
  { value: 'auto', labelKey: 'settings.runtime.shell.auto' },
  { value: 'pwsh', labelKey: 'settings.runtime.shell.pwsh' },
  { value: 'powershell', labelKey: 'settings.runtime.shell.powershell' },
  { value: 'cmd', labelKey: 'settings.runtime.shell.cmd' },
]

export const RUNTIME_ROWS: readonly ConfigRowSpec<RuntimeKey>[] = [
  {
    kind: 'select',
    key: RUNTIME_KEYS.shell,
    inputId: 'runtime-shell',
    labelKey: 'settings.runtime.shell',
    options: SHELL_OPTIONS,
  },
  {
    kind: 'number',
    key: RUNTIME_KEYS.commandTimeout,
    inputId: 'runtime-command-timeout',
    labelKey: 'settings.runtime.timeoutS',
    min: 5,
    max: 3600,
  },
  { kind: 'switch', key: RUNTIME_KEYS.headless, labelKey: 'settings.runtime.headless' },
  {
    kind: 'number',
    key: RUNTIME_KEYS.browserTimeout,
    inputId: 'runtime-browser-timeout',
    labelKey: 'settings.runtime.browserTimeoutS',
    min: 5,
    max: 600,
  },
]

export function runtimeDrafts(
  values: Record<string, SystemConfigValue>
): Record<RuntimeKey, string> {
  return configDrafts(RUNTIME_KEY_LIST, values)
}

export type AgentRuntimeViewProps = Omit<
  ConfigPageViewProps<RuntimeKey>,
  'pane' | 'titleKey' | 'rows'
>

export function AgentRuntimeView(props: AgentRuntimeViewProps): JSX.Element {
  return (
    <ConfigPageView
      {...props}
      pane="runtime"
      titleKey="settings.runtime.title"
      rows={RUNTIME_ROWS}
    />
  )
}

export default function AgentRuntimeTab(): JSX.Element {
  const form = useConfigForm(RUNTIME_KEY_LIST)

  return (
    <AgentRuntimeView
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
