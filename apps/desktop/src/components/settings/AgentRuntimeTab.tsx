/**
 * Settings -> Agent -> Terminal & browser.
 *
 * Keys written one per request through `PUT /api/v1/system/config`:
 *   - `terminal.shell`       (auto | pwsh | powershell | cmd)
 *   - `terminal.timeout_s`   (5-3600)
 *   - `browser.engine`       (auto | chromium | chrome | msedge)
 *   - `browser.headless`
 *   - `browser.timeout_s`    (5-600)
 *   - `web.extract.char_limit` (2000-500000)
 *
 * The shell and browser-engine selects commit on change; numbers commit on
 * blur/Enter and are range-checked locally first; the headless row commits on
 * toggle. A blank select value shows the real "not set" option instead of
 * pretending `auto` was configured.
 */

import type { JSX } from 'react'

import { ConfigPageView, configDrafts, useConfigForm } from './ConfigPage'
import type {
  ConfigChoiceOption,
  ConfigNumberBounds,
  ConfigPageViewProps,
  ConfigRowSpec,
} from './ConfigPage'
import type { SystemConfigValue } from './settingsApi'

export const RUNTIME_KEYS = {
  shell: 'terminal.shell',
  commandTimeout: 'terminal.timeout_s',
  engine: 'browser.engine',
  headless: 'browser.headless',
  browserTimeout: 'browser.timeout_s',
  extractCharLimit: 'web.extract.char_limit',
} as const

export type RuntimeKey = (typeof RUNTIME_KEYS)[keyof typeof RUNTIME_KEYS]

export const RUNTIME_KEY_LIST: readonly RuntimeKey[] = [
  RUNTIME_KEYS.shell,
  RUNTIME_KEYS.commandTimeout,
  RUNTIME_KEYS.engine,
  RUNTIME_KEYS.headless,
  RUNTIME_KEYS.browserTimeout,
  RUNTIME_KEYS.extractCharLimit,
]

/** Backend enum order: auto / pwsh / powershell / cmd. */
export const SHELL_OPTIONS: readonly ConfigChoiceOption[] = [
  { value: 'auto', labelKey: 'settings.runtime.shell.auto' },
  { value: 'pwsh', labelKey: 'settings.runtime.shell.pwsh' },
  { value: 'powershell', labelKey: 'settings.runtime.shell.powershell' },
  { value: 'cmd', labelKey: 'settings.runtime.shell.cmd' },
]

/** Backend enum order: auto / chromium / chrome / msedge. */
export const ENGINE_OPTIONS: readonly ConfigChoiceOption[] = [
  { value: 'auto', labelKey: 'settings.runtime.engine.auto' },
  { value: 'chromium', labelKey: 'settings.runtime.engine.chromium' },
  { value: 'chrome', labelKey: 'settings.runtime.engine.chrome' },
  { value: 'msedge', labelKey: 'settings.runtime.engine.msedge' },
]

/** Inclusive bounds, kept next to the rows so the hint and the check agree. */
export const RUNTIME_NUMBER_BOUNDS: Partial<Record<RuntimeKey, ConfigNumberBounds>> = {
  [RUNTIME_KEYS.commandTimeout]: { min: 5, max: 3600 },
  [RUNTIME_KEYS.browserTimeout]: { min: 5, max: 600 },
  [RUNTIME_KEYS.extractCharLimit]: { min: 2000, max: 500000 },
}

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
  {
    kind: 'select',
    key: RUNTIME_KEYS.engine,
    inputId: 'runtime-browser-engine',
    labelKey: 'settings.runtime.engine',
    hintKey: 'settings.runtime.engine.hint',
    options: ENGINE_OPTIONS,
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
  {
    kind: 'number',
    key: RUNTIME_KEYS.extractCharLimit,
    inputId: 'runtime-extract-char-limit',
    labelKey: 'settings.runtime.extractCharLimit',
    hintKey: 'settings.runtime.extractCharLimit.hint',
    min: 2000,
    max: 500000,
    step: 1000,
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
  const form = useConfigForm(RUNTIME_KEY_LIST, RUNTIME_NUMBER_BOUNDS)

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
