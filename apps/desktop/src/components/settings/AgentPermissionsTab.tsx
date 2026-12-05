/**
 * Settings -> Agent -> Tools & permissions (file writes, destructive-command
 * approval, computer use).
 *
 * Every row is one real `config.yaml` key written through
 * `PUT /api/v1/system/config` (one key per request):
 *   - `agent.allow_writes`
 *   - `approvals.destructive_commands`  (allow | ask | deny)
 *   - `tools.computer_use`
 *
 * No save button: switches and the segmented approval pick commit on change;
 * the row disables itself while in flight and shows the backend 422 message
 * inline with a retry action. A key missing from the file renders as off /
 * unselected, never as a made-up default.
 */

import type { JSX } from 'react'

import { ConfigPageView, configDrafts, useConfigForm } from './ConfigPage'
import type { ConfigChoiceOption, ConfigPageViewProps, ConfigRowSpec } from './ConfigPage'
import type { SystemConfigValue } from './settingsApi'

export const PERMISSIONS_KEYS = {
  allowWrites: 'agent.allow_writes',
  approvalMode: 'approvals.destructive_commands',
  computerUse: 'tools.computer_use',
  disabledTools: 'tools.disabled',
} as const

export type PermissionsKey = (typeof PERMISSIONS_KEYS)[keyof typeof PERMISSIONS_KEYS]

export const PERMISSIONS_KEY_LIST: readonly PermissionsKey[] = [
  PERMISSIONS_KEYS.allowWrites,
  PERMISSIONS_KEYS.approvalMode,
  PERMISSIONS_KEYS.computerUse,
  PERMISSIONS_KEYS.disabledTools,
]

/** Backend enum order: allow / ask / deny. */
export const APPROVAL_OPTIONS: readonly ConfigChoiceOption[] = [
  { value: 'allow', labelKey: 'settings.permissions.approval.allow' },
  { value: 'ask', labelKey: 'settings.permissions.approval.ask' },
  { value: 'deny', labelKey: 'settings.permissions.approval.deny' },
]

export const PERMISSIONS_ROWS: readonly ConfigRowSpec<PermissionsKey>[] = [
  { kind: 'switch', key: PERMISSIONS_KEYS.allowWrites, labelKey: 'settings.permissions.allowWrites' },
  {
    kind: 'choice',
    key: PERMISSIONS_KEYS.approvalMode,
    labelKey: 'settings.permissions.approvalMode',
    options: APPROVAL_OPTIONS,
  },
  { kind: 'switch', key: PERMISSIONS_KEYS.computerUse, labelKey: 'settings.permissions.computerUse' },
  {
    // 逗号分隔文本而不是多选框：工具清单会随版本变化，写死选项迟早与真实工具对不上。
    kind: 'list',
    key: PERMISSIONS_KEYS.disabledTools,
    inputId: 'permissions-disabled-tools',
    labelKey: 'settings.permissions.disabledTools',
    placeholderKey: 'settings.permissions.disabledTools.placeholder',
    hintKey: 'settings.permissions.disabledTools.hint',
  },
]

export function permissionsDrafts(
  values: Record<string, SystemConfigValue>
): Record<PermissionsKey, string> {
  return configDrafts(PERMISSIONS_KEY_LIST, values)
}

export type AgentPermissionsViewProps = Omit<
  ConfigPageViewProps<PermissionsKey>,
  'pane' | 'titleKey' | 'rows'
>

export function AgentPermissionsView(props: AgentPermissionsViewProps): JSX.Element {
  return (
    <ConfigPageView
      {...props}
      pane="permissions"
      titleKey="settings.permissions.title"
      rows={PERMISSIONS_ROWS}
    />
  )
}

export default function AgentPermissionsTab(): JSX.Element {
  const form = useConfigForm(PERMISSIONS_KEY_LIST)

  return (
    <AgentPermissionsView
      loaded={form.config !== null}
      loadError={form.loadError}
      values={form.values}
      drafts={form.drafts}
      saving={form.saving}
      errors={form.errors}
      onDraft={form.onDraft}
      onCommitNumber={form.onCommitNumber}
      onCommitList={form.onCommitList}
      onSelect={form.onSelect}
      onToggle={form.onToggle}
      onRetry={form.onRetry}
      onRetryLoad={form.onReload}
    />
  )
}
