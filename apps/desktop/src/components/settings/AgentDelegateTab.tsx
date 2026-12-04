/**
 * Settings -> Agent -> Subagents (delegation limits and isolation).
 *
 * Keys written one per request through `PUT /api/v1/system/config`:
 *   - `delegation.max_concurrent_children`  (1-30)
 *   - `delegation.max_iterations`           (1-200)
 *   - `delegation.default_readonly`
 *   - `delegation.worktree_isolation`
 *
 * Numbers commit on blur/Enter; switches commit on toggle. Range violations
 * are rejected by the backend (422) and shown inline on the offending row.
 */

import type { JSX } from 'react'

import { ConfigPageView, configDrafts, useConfigForm } from './ConfigPage'
import type { ConfigPageViewProps, ConfigRowSpec } from './ConfigPage'
import type { SystemConfigValue } from './settingsApi'

export const DELEGATE_KEYS = {
  maxChildren: 'delegation.max_concurrent_children',
  maxIterations: 'delegation.max_iterations',
  defaultReadonly: 'delegation.default_readonly',
  worktreeIsolation: 'delegation.worktree_isolation',
} as const

export type DelegateKey = (typeof DELEGATE_KEYS)[keyof typeof DELEGATE_KEYS]

export const DELEGATE_KEY_LIST: readonly DelegateKey[] = [
  DELEGATE_KEYS.maxChildren,
  DELEGATE_KEYS.maxIterations,
  DELEGATE_KEYS.defaultReadonly,
  DELEGATE_KEYS.worktreeIsolation,
]

export const DELEGATE_ROWS: readonly ConfigRowSpec<DelegateKey>[] = [
  {
    kind: 'number',
    key: DELEGATE_KEYS.maxChildren,
    inputId: 'delegate-max-children',
    labelKey: 'settings.delegate.maxChildren',
    min: 1,
    max: 30,
  },
  {
    kind: 'number',
    key: DELEGATE_KEYS.maxIterations,
    inputId: 'delegate-max-iterations',
    labelKey: 'settings.delegate.maxIterations',
    min: 1,
    max: 200,
  },
  {
    kind: 'switch',
    key: DELEGATE_KEYS.defaultReadonly,
    labelKey: 'settings.delegate.defaultReadonly',
  },
  {
    kind: 'switch',
    key: DELEGATE_KEYS.worktreeIsolation,
    labelKey: 'settings.delegate.worktreeIsolation',
  },
]

export function delegateDrafts(
  values: Record<string, SystemConfigValue>
): Record<DelegateKey, string> {
  return configDrafts(DELEGATE_KEY_LIST, values)
}

export type AgentDelegateViewProps = Omit<
  ConfigPageViewProps<DelegateKey>,
  'pane' | 'titleKey' | 'rows'
>

export function AgentDelegateView(props: AgentDelegateViewProps): JSX.Element {
  return (
    <ConfigPageView
      {...props}
      pane="delegate"
      titleKey="settings.delegate.title"
      rows={DELEGATE_ROWS}
    />
  )
}

export default function AgentDelegateTab(): JSX.Element {
  const form = useConfigForm(DELEGATE_KEY_LIST)

  return (
    <AgentDelegateView
      loaded={form.config !== null}
      loadError={form.loadError}
      values={form.values}
      drafts={form.drafts}
      saving={form.saving}
      errors={form.errors}
      onDraft={form.onDraft}
      onCommitNumber={form.onCommitNumber}
      onSelect={form.onSelect}
      onToggle={form.onToggle}
      onRetry={form.onRetry}
      onRetryLoad={form.onReload}
    />
  )
}
