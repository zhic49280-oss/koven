/**
 * 配置中心 · 扩展（Koven）。
 *
 * 四个二级页签共用一条数据源 `GET /capabilities`：
 * - 内置能力：应用本体，核心项不可关闭；
 * - MCP：完整目录 + 运行时状态 + 启停/卸载；
 * - 技能：用户技能（可增删启停）与内置角色技能（只读）；
 * - 插件：本地目录 / zip 安装、启停与卸载。
 *
 * 加载失败时保留页面壳与错误条，绝不白屏；所有写操作成功后重新读取真实状态，
 * 不做「点完就当成功」的假乐观更新。
 *
 * UI language v1: every entry is one compact Row (icon / name / short description
 * / capability chip / status chip / action). Rows are grouped by state, unavailable
 * entries never render an action button and explain themselves via a tooltip.
 */

import { useCallback, useEffect, useMemo, useState } from 'react'
import type { JSX, ReactNode } from 'react'
import { useT } from '@/i18n'
import type { MessageKey } from '@/i18n/types'
import {
  createUserSkill,
  deleteUserSkill,
  fetchCapabilities,
  installCatalogEntry,
  installPlugin,
  openSkillsFolder,
  setMcpServerEnabled,
  setPluginEnabled,
  setSkillEnabled,
  uninstallMcpServer,
  uninstallPlugin,
} from './settingsApi'
import type {
  BuiltinCapabilityRecord,
  CapabilitiesRecord,
  CapabilityMcpRecord,
  CapabilityPluginRecord,
  CapabilitySkillRecord,
  McpCatalogEntry,
} from './settingsApi'
import { ErrorBanner, Switch, toUiError } from './SettingsBits'
import type { UiError } from './SettingsBits'
import { ConfigRowField, useConfigForm } from './ConfigPage'
import type { ConfigRowSpec } from './ConfigPage'
import { builtinIcon, iconSvg, mcpIcon, pluginIcon, skillIcon } from './toolIcons'
import type { ExtensionIcon } from './toolIcons'
import './extensions.css'

// 兼容旧调用方（配置中心既有测试）保留的精选目录导出；新界面直接展示全部条目。
/** 产品最初要求的 4 个精选条目。 */
export const CURATED_EXTENSION_IDS = [
  'playwright',
  'windows-computer-use',
  'python-mcp',
  'web-search',
] as const

const AUTHORIZED_ROLES: Record<string, string[]> = {
  playwright: ['frontend', 'verifier'],
  'windows-computer-use': ['frontend', 'verifier'],
  'python-mcp': ['backend', 'security'],
  'web-search': ['researcher', 'docs'],
}

/** 随包分发的 Python server 不下载外部包，界面标「已内置」。 */
export function isBuiltinExtension(entry: McpCatalogEntry): boolean {
  return entry.category === 'builtin' || entry.requires === 'python'
}

/** 旧版精选逻辑：给仍按 4 条断言的历史测试保留。 */
export function curateExtensions(catalog: readonly McpCatalogEntry[]): McpCatalogEntry[] {
  const picked: McpCatalogEntry[] = []
  for (const id of CURATED_EXTENSION_IDS) {
    const entry = catalog.find((item) => item.id === id)
    if (entry !== undefined) {
      picked.push(entry)
    }
  }
  for (const entry of catalog) {
    if (picked.length >= 4) {
      break
    }
    if (!picked.some((item) => item.id === entry.id)) {
      picked.push(entry)
    }
  }
  return picked
}

export interface ExtensionCardProps {
  entry: McpCatalogEntry
  installed: boolean
  installing: boolean
  confirming: boolean
  error: UiError | null
  onInstall: () => void
}

/** 旧版目录卡片：仅为历史测试保留，扩展页不再使用。 */
export function ExtensionCard({
  entry,
  installed,
  installing,
  confirming,
  error,
  onInstall,
}: ExtensionCardProps): JSX.Element {
  const t = useT()
  const runtimeOk = entry.runtime_available
  return (
    <article className={`ds-ext-card${installed ? ' is-installed' : ''}`} data-extension-id={entry.id}>
      <div className="ds-ext-card__head">
        <strong>{entry.name}</strong>
        <span className={`ds-cfg-tag is-risk-${entry.risk_level}`}>
          {t(`settings.ext.risk.${entry.risk_level}` as never)}
        </span>
        {isBuiltinExtension(entry) ? <span className="ds-cfg-chip">{t('settings.ext.builtin')}</span> : null}
        <span className="ds-cfg-chip ds-cfg-chip--mono">{entry.requires}</span>
      </div>
      <p className="ds-ext-card__desc">{entry.description}</p>
      <div className="ds-ext-card__roles">
        <span className="ds-ext-card__label">{t('settings.ext.authorized')}</span>
        {(AUTHORIZED_ROLES[entry.id] ?? []).map((role) => (
          <span key={role} className="ds-cfg-chip">
            {t(`roles.${role}` as never)}
          </span>
        ))}
      </div>
      <div className="ds-ext-card__meta" title={`${entry.command} ${entry.args.join(' ')}`}>
        <span>
          {entry.command} {entry.args.join(' ')}
        </span>
      </div>
      <div className="ds-ext-card__status">
        <span className={`ds-cfg-dot ${installed ? 'is-ok' : runtimeOk ? 'is-live' : 'is-blocked'}`} aria-hidden="true" />
        {installed
          ? t('settings.ext.installed')
          : runtimeOk
            ? t('settings.ext.ready')
            : `${t('settings.ext.runtimeMissing')} · ${entry.requires}`}
      </div>
      {error !== null ? <ErrorBanner error={error} /> : null}
      <div className="ds-ext-card__acts">
        <button
          type="button"
          className={`ds-cfg-btn ${installed ? '' : 'ds-cfg-btn--primary'}`}
          disabled={installed || installing}
          onClick={onInstall}
        >
          {installed
            ? t('settings.ext.installedShort')
            : installing
              ? t('settings.ext.installing')
              : confirming
                ? t('settings.ext.confirmInstall')
                : t('settings.ext.install')}
        </button>
      </div>
    </article>
  )
}

const SECTION_IDS = ['builtin', 'mcp', 'skills', 'plugins'] as const
type SectionId = (typeof SECTION_IDS)[number]

const SECTION_LABEL: Record<SectionId, string> = {
  builtin: 'settings.ext2.tab.builtin',
  mcp: 'settings.ext2.tab.mcp',
  skills: 'settings.ext2.tab.skills',
  plugins: 'settings.ext2.tab.plugins',
}

const RISK_LABEL: Record<string, string> = {
  low: 'settings.ext.risk.low',
  medium: 'settings.ext.risk.medium',
  high: 'settings.ext.risk.high',
}

/** 风险等级只用于展示；未知值统一按「中风险」翻译，不把枚举名直接露给用户。 */
function riskLabelKey(level: string): string {
  return RISK_LABEL[level] ?? RISK_LABEL.medium
}

/**
 * 后端降级码 → 文案 key（code 是后端对外契约，只做展示映射，不改大小写）。
 *
 * 为什么不直接把后端 `reason` 显示出来：reason 是中文人话，英文界面会露中文。
 * 查不到映射时由 :func:`degradedText` 回退 reason —— 宁可中文，也不要空白或裸码。
 */
export const DEGRADED_CODE_KEYS: Record<string, string> = {
  PLAYWRIGHT_MISSING: 'settings.ext2.code.playwrightMissing',
  BROWSER_BINARY_MISSING: 'settings.ext2.code.browserBinaryMissing',
  PLATFORM_UNSUPPORTED: 'settings.ext2.code.platformUnsupported',
  COMPUTER_USE_BACKEND_MISSING: 'settings.ext2.code.computerUseBackendMissing',
  PROBE_FAILED: 'settings.ext2.code.probeFailed',
}

/** 已知降级码 → 文案 key（保持顺序、去重）；未知码丢弃，交给调用方回退原因。 */
export function degradedMessageKeys(codes: readonly string[]): string[] {
  const keys: string[] = []
  for (const code of codes) {
    const key = DEGRADED_CODE_KEYS[code]
    if (key !== undefined && !keys.includes(key)) {
      keys.push(key)
    }
  }
  return keys
}

/** 界面上的降级文案：优先本地化 code，全部未知时回退后端 reason，最后退通用兜底。 */
export function degradedText(
  capability: Pick<BuiltinCapabilityRecord, 'code' | 'codes' | 'reason'>,
  t: (key: MessageKey) => string
): string {
  const codes = capability.codes.length > 0 ? capability.codes : [capability.code]
  const keys = degradedMessageKeys(codes)
  if (keys.length > 0) {
    return keys.map((key) => t(key as MessageKey)).join(' · ')
  }
  return capability.reason || t('settings.ext2.builtin.reasonUnknown')
}

// ---- compact row primitives ------------------------------------------------

/** Status tone shared by every extension row; CSS owns the colour mapping. */
type RowTone = 'ok' | 'off' | 'blocked' | 'error'

interface RowStatus {
  tone: RowTone
  label: string
  /** Full reason shown via native tooltip; never rendered as body copy. */
  title?: string
}

const WIDE_CHAR = /[\u2e80-\u9fff\uf900-\ufaff\uff00-\uffef\u3000-\u303f]/

/**
 * Keep the row description to one short line: CJK counts as two display units,
 * so 40 units is at most 20 Chinese characters (and a sane length for English).
 */
export function shortDescription(text: string, maxUnits = 40): string {
  const trimmed = text.trim()
  if (trimmed === '') {
    return ''
  }
  let used = 0
  let out = ''
  for (const char of Array.from(trimmed)) {
    const width = WIDE_CHAR.test(char) ? 2 : 1
    if (used + width > maxUnits) {
      return `${out.trimEnd()}…`
    }
    out += char
    used += width
  }
  return out
}

interface ExtensionRowProps {
  attrs?: Record<string, string>
  icon: ExtensionIcon
  name: string
  description: string
  caps?: ReactNode
  status: RowStatus
  actions?: ReactNode
}

/** Brand image when the repo ships one; otherwise an inline 24×24 line glyph. */
function ExtensionIconView({ icon }: { icon: ExtensionIcon }): JSX.Element {
  if (icon.kind === 'logo') {
    return (
      <img
        className="ds-extx-row__logo"
        src={icon.src}
        width={24}
        height={24}
        alt=""
        loading="lazy"
        draggable={false}
      />
    )
  }
  return <span className="ds-extx-row__glyph" dangerouslySetInnerHTML={{ __html: iconSvg(icon.name) }} />
}

/** One 56px row: icon / name + badges / tools or description on the second line. */
function ExtensionRow({ attrs, icon, name, description, caps, status, actions }: ExtensionRowProps): JSX.Element {
  const short = shortDescription(description)
  return (
    <div className="ds-extx-row" role="listitem" data-ext-row="true" data-ext-status={status.tone} {...attrs}>
      <span className={`ds-extx-row__icon${icon.kind === 'logo' ? ' has-logo' : ''}`} aria-hidden="true">
        <ExtensionIconView icon={icon} />
      </span>
      <div className="ds-extx-row__main">
        <div className="ds-extx-row__line">
          <strong className="ds-extx-row__name" title={name}>
            {name}
          </strong>
          {caps !== undefined ? <span className="ds-extx-row__caps">{caps}</span> : null}
        </div>
        <span className="ds-extx-row__desc" title={description}>
          {short === '' ? '—' : short}
        </span>
      </div>
      <div className="ds-extx-row__side">
        <span className={`ds-extx-chip is-${status.tone}`} title={status.title}>
          {status.label}
        </span>
        {actions !== undefined ? <div className="ds-extx-row__actions">{actions}</div> : null}
      </div>
    </div>
  )
}

export interface ExtensionGroupProps {
  id: string
  title: string
  count: number
  children: ReactNode
}

/** Small eyebrow heading (可用 / 已关闭) + the rows that belong to it. */
export function ExtensionGroup({ id, title, count, children }: ExtensionGroupProps): JSX.Element {
  return (
    <section className="ds-extx-group" data-ext-group={id}>
      <h3 className="ds-extx-group__title">
        {title}
        <span className="ds-extx-group__count">{count}</span>
      </h3>
      <div className="ds-extx-list" role="list">
        {children}
      </div>
    </section>
  )
}

// ---- grouping (pure, exported for tests) ----------------------------------

export interface BuiltinGroups {
  available: BuiltinCapabilityRecord[]
  unavailable: BuiltinCapabilityRecord[]
}

/** Runtime-degraded builtins are unavailable; everything else is usable. */
export function groupBuiltinCapabilities(items: readonly BuiltinCapabilityRecord[]): BuiltinGroups {
  return {
    available: items.filter((item) => item.available && !item.degraded),
    unavailable: items.filter((item) => !item.available || item.degraded),
  }
}

export interface McpGroups {
  installed: CapabilityMcpRecord[]
  available: CapabilityMcpRecord[]
  unavailable: CapabilityMcpRecord[]
}

/** Installed first, then installable catalog entries, then runtime-missing ones. */
export function groupMcpEntries(items: readonly CapabilityMcpRecord[]): McpGroups {
  return {
    installed: items.filter((item) => item.installed),
    available: items.filter((item) => !item.installed && item.runtime_available !== false),
    unavailable: items.filter((item) => !item.installed && item.runtime_available === false),
  }
}

export interface SkillGroups {
  installed: CapabilitySkillRecord[]
  unavailable: CapabilitySkillRecord[]
}

export function groupUserSkills(items: readonly CapabilitySkillRecord[]): SkillGroups {
  return {
    installed: items.filter((item) => item.valid),
    unavailable: items.filter((item) => !item.valid),
  }
}

export interface PluginGroups {
  installed: CapabilityPluginRecord[]
  unavailable: CapabilityPluginRecord[]
}

export function groupPlugins(items: readonly CapabilityPluginRecord[]): PluginGroups {
  return {
    installed: items.filter((item) => item.valid),
    unavailable: items.filter((item) => !item.valid),
  }
}

// ---- two-bucket grouping (available / off) + category order ----------------

export interface StateBuckets<T> {
  available: T[]
  closed: T[]
}

/** Split rows into the two visible groups: usable now, or switched off / not usable. */
export function splitByState<T>(items: readonly T[], isActive: (item: T) => boolean): StateBuckets<T> {
  const available: T[] = []
  const closed: T[] = []
  for (const item of items) {
    if (isActive(item)) {
      available.push(item)
    } else {
      closed.push(item)
    }
  }
  return { available, closed }
}

export function builtinIsActive(capability: BuiltinCapabilityRecord): boolean {
  return capability.available && !capability.degraded && capability.enabled
}

/** Installed entries follow their switch; installable catalog rows are usable until runtime is missing. */
export function mcpIsActive(entry: CapabilityMcpRecord): boolean {
  return entry.installed ? entry.enabled : entry.runtime_available !== false
}

export function skillIsActive(skill: CapabilitySkillRecord): boolean {
  return skill.valid && skill.enabled
}

export function pluginIsActive(plugin: CapabilityPluginRecord): boolean {
  return plugin.valid && plugin.enabled
}

const BUILTIN_CATEGORY_RANK: Record<string, number> = {
  files: 0,
  web_extract: 1,
  browser: 1,
  search: 2,
  terminal: 2,
  computer_use: 2,
}

/** Category order inside a group: files → network → execution → other. */
export function builtinCategoryRank(id: string): number {
  return BUILTIN_CATEGORY_RANK[id] ?? 3
}

const MCP_CATEGORY_RANK: Record<string, number> = {
  files: 0,
  filesystem: 0,
  database: 0,
  web: 1,
  fetch: 1,
  browser: 1,
  vcs: 2,
  code: 2,
  terminal: 2,
  'computer-use': 2,
  computer: 2,
  desktop: 2,
}

export function mcpCategoryRank(category: string): number {
  return MCP_CATEGORY_RANK[category] ?? 3
}

/** Stable sort by category rank; unknown categories keep their backend order at the end. */
export function sortByRank<T>(items: readonly T[], rankOf: (item: T) => number): T[] {
  return [...items].sort((left, right) => rankOf(left) - rankOf(right))
}

// ---- capability cards (now compact rows) ----------------------------------

/** 内置能力行：核心能力的开关永远置灰，并说明原因；不可用项只给状态与提示。 */
export function BuiltinCard({
  capability,
  onToggle,
}: {
  capability: BuiltinCapabilityRecord
  onToggle: () => void
}): JSX.Element {
  const t = useT()
  const locked = !capability.disableable
  // 浏览器是唯一带独立修复指引的能力：运行时缺失时给出可执行的一步，而不是只报错。
  const isBrowser = capability.id === 'browser'
  // 文案优先按后端 code 本地化；未知 code 才回退后端 reason（见 degradedText）。
  const reasonText = degradedText(capability, t)
  const unavailable = capability.degraded || !capability.available
  const reasonTitle = unavailable
    ? isBrowser
      ? `${t('settings.ext2.builtin.browserUnavailable')} · ${reasonText} · ${t('settings.ext2.builtin.browserFix')}`
      : t('settings.ext2.degraded', { reason: reasonText })
    : undefined
  const status: RowStatus = unavailable
    ? { tone: 'blocked', label: t('settings.ext2.group.unavailable'), title: reasonTitle }
    : capability.enabled
      ? { tone: 'ok', label: t('settings.ext2.enabled') }
      : { tone: 'off', label: t('settings.ext2.disabled') }
  return (
    <ExtensionRow
      attrs={{ 'data-builtin-id': capability.id }}
      icon={builtinIcon(capability.id)}
      name={capability.name}
      description={capability.tools.length === 0 ? t('settings.ext2.noTools') : capability.tools.join(' · ')}
      caps={
        <>
          {capability.tools.length > 0 ? (
            <span className="ds-extx-chip ds-extx-chip--cap">
              {t('settings.ext2.cap.tools', { count: capability.tools.length })}
            </span>
          ) : null}
          {capability.risk !== '' ? (
            <span className={`ds-extx-chip ds-extx-chip--cap is-risk-${capability.risk}`}>
              {t(riskLabelKey(capability.risk) as never)}
            </span>
          ) : null}
          {locked ? <span className="ds-extx-chip ds-extx-chip--cap">{t('settings.ext2.coreBadge')}</span> : null}
        </>
      }
      status={status}
      actions={
        unavailable ? undefined : (
          <Switch
            checked={capability.enabled}
            disabled={locked}
            label={locked ? t('settings.ext2.coreLocked') : t('settings.ext2.toggleLabel', { name: capability.name })}
            onChange={locked ? undefined : onToggle}
          />
        )
      }
    />
  )
}

/** MCP 行：目录全量展示，运行时缺失与高风险都要写清楚；缺失项不渲染安装按钮。 */
export function McpCard({
  entry,
  busy,
  confirming,
  error,
  onInstall,
  onToggle,
  onUninstall,
}: {
  entry: CapabilityMcpRecord
  busy: string | null
  confirming: boolean
  error: UiError | null
  onInstall: () => void
  onToggle: (next: boolean) => void
  onUninstall: () => void
}): JSX.Element {
  const t = useT()
  const installing = busy === `mcp:install:${entry.id}`
  const toggling = busy === `mcp:toggle:${entry.id}`
  const removing = busy === `mcp:remove:${entry.id}`
  const runtime = entry.runtime_available
  const runtimeText =
    runtime === true
      ? t('settings.ext2.mcp.runtimeOk')
      : runtime === false
        ? t('settings.ext2.mcp.runtimeMissing', { requires: entry.requires || entry.name })
        : t('settings.ext2.mcp.runtimeUnknown')
  const runtimeMissing = !entry.installed && runtime === false
  const status: RowStatus = entry.installed
    ? entry.enabled
      ? { tone: 'ok', label: t('settings.ext2.enabled') }
      : { tone: 'off', label: t('settings.ext2.disabled') }
    : runtimeMissing
      ? { tone: 'blocked', label: t('settings.ext2.group.unavailable'), title: runtimeText }
      : { tone: 'off', label: t('settings.ext2.group.available'), title: runtimeText }
  return (
    <div className="ds-extx-item">
      <ExtensionRow
        attrs={{ 'data-mcp-id': entry.id }}
        icon={mcpIcon(entry.id, entry.category)}
        name={entry.name}
        description={entry.description || t('settings.ext2.mcp.noDescription')}
        caps={
          <>
            {entry.risk_level === 'high' ? (
              <span className="ds-extx-chip ds-extx-chip--cap is-risk-high">
                {t(riskLabelKey(entry.risk_level) as never)}
              </span>
            ) : null}
            {entry.requires !== '' ? (
              <span className="ds-extx-chip ds-extx-chip--cap ds-extx-chip--mono">{entry.requires}</span>
            ) : null}
          </>
        }
        status={status}
        actions={
          runtimeMissing ? undefined : entry.installed ? (
            <>
              <Switch
                checked={entry.enabled}
                disabled={toggling || removing}
                label={t('settings.ext2.toggleLabel', { name: entry.name })}
                onChange={onToggle}
              />
              <button type="button" className="ds-cfg-btn" disabled={removing || toggling} onClick={onUninstall}>
                {removing
                  ? t('settings.ext2.uninstalling')
                  : confirming
                    ? t('settings.ext2.uninstallConfirm')
                    : t('settings.ext2.uninstall')}
              </button>
            </>
          ) : (
            <button
              type="button"
              className="ds-cfg-btn ds-cfg-btn--primary"
              disabled={installing}
              onClick={onInstall}
            >
              {installing
                ? t('settings.ext2.installing')
                : confirming
                  ? t('settings.ext2.confirmInstall')
                  : t('settings.ext2.install')}
            </button>
          )
        }
      />
      {error !== null ? (
        <div className="ds-extx-item__error">
          <ErrorBanner error={error} />
        </div>
      ) : null}
    </div>
  )
}

/** 技能行：`readonly` 用于内置角色技能区，不给任何写入口；非法项也不给按钮。 */
function SkillCard({
  skill,
  readonly,
  busy,
  confirming,
  error,
  onToggle,
  onDelete,
}: {
  skill: CapabilitySkillRecord
  readonly: boolean
  busy: string | null
  confirming: boolean
  error: UiError | null
  onToggle: (next: boolean) => void
  onDelete: () => void
}): JSX.Element {
  const t = useT()
  const toggling = busy === `skill:toggle:${skill.id}`
  const deleting = busy === `skill:delete:${skill.id}`
  const fromPlugin = skill.source === 'plugin' || skill.id.startsWith('plugin/')
  const reason = skill.error?.hint || skill.error?.message || ''
  const status: RowStatus = !skill.valid
    ? { tone: 'error', label: t('settings.ext2.group.unavailable'), title: reason }
    : skill.enabled
      ? { tone: 'ok', label: t('settings.ext2.enabled') }
      : { tone: 'off', label: t('settings.ext2.disabled') }
  return (
    <div className="ds-extx-item">
      <ExtensionRow
        attrs={{ 'data-skill-id': skill.id }}
        icon={skillIcon(skill.source, skill.id)}
        name={skill.name}
        description={skill.description || t('settings.ext2.skills.noDescription')}
        caps={
          <>
            {readonly ? <span className="ds-extx-chip ds-extx-chip--cap">{t('settings.ext2.skills.builtinChip')}</span> : null}
            {fromPlugin ? <span className="ds-extx-chip ds-extx-chip--cap">{t('settings.ext2.skills.pluginChip')}</span> : null}
            {skill.roles.length > 0 ? (
              <span className="ds-extx-chip ds-extx-chip--cap">
                {t('settings.ext2.cap.roles', { count: skill.roles.length })}
              </span>
            ) : null}
            <span className="ds-extx-chip ds-extx-chip--cap ds-extx-chip--mono">
              {t('settings.ext2.skills.chars', { count: skill.chars })}
            </span>
          </>
        }
        status={status}
        actions={
          readonly || !skill.valid ? undefined : (
            <>
              <Switch
                checked={skill.enabled}
                disabled={toggling || deleting}
                label={t('settings.ext2.toggleLabel', { name: skill.name })}
                onChange={onToggle}
              />
              {fromPlugin ? null : (
                <button type="button" className="ds-cfg-btn" disabled={deleting || toggling} onClick={onDelete}>
                  {deleting
                    ? t('settings.ext2.deleting')
                    : confirming
                      ? t('settings.ext2.deleteConfirm')
                      : t('settings.ext2.skills.delete')}
                </button>
              )}
            </>
          )
        }
      />
      {skill.error !== null ? (
        <div className="ds-extx-item__error">
          <div className="ds-cfg-error" role="alert">
            <span className="ds-cfg-error__text" title={skill.error.hint || skill.error.message}>
              {skill.error.message}
            </span>
          </div>
        </div>
      ) : null}
      {error !== null ? (
        <div className="ds-extx-item__error">
          <ErrorBanner error={error} />
        </div>
      ) : null}
    </div>
  )
}

/** 插件行：非法清单只展示错误与状态，不渲染启停/卸载按钮。 */
function PluginCard({
  plugin,
  busy,
  confirming,
  error,
  onToggle,
  onUninstall,
}: {
  plugin: CapabilityPluginRecord
  busy: string | null
  confirming: boolean
  error: UiError | null
  onToggle: (next: boolean) => void
  onUninstall: () => void
}): JSX.Element {
  const t = useT()
  const toggling = busy === `plugin:toggle:${plugin.id}`
  const removing = busy === `plugin:remove:${plugin.id}`
  const reason = plugin.error?.hint || plugin.error?.message || ''
  const status: RowStatus = !plugin.valid
    ? { tone: 'error', label: t('settings.ext2.group.unavailable'), title: reason }
    : plugin.enabled
      ? { tone: 'ok', label: t('settings.ext2.enabled') }
      : { tone: 'off', label: t('settings.ext2.disabled') }
  return (
    <div className="ds-extx-item">
      <ExtensionRow
        attrs={{ 'data-plugin-id': plugin.id }}
        icon={pluginIcon()}
        name={plugin.name}
        description={plugin.description || t('settings.ext2.plugins.noDescription')}
        caps={
          <>
            {plugin.version !== '' ? (
              <span className="ds-extx-chip ds-extx-chip--cap ds-extx-chip--mono">{plugin.version}</span>
            ) : null}
            <span className="ds-extx-chip ds-extx-chip--cap">
              {t('settings.ext2.plugins.skillCount', { count: plugin.skills.length })}
            </span>
            <span className="ds-extx-chip ds-extx-chip--cap">
              {t('settings.ext2.plugins.mcpCount', { count: plugin.mcp_count })}
            </span>
          </>
        }
        status={status}
        actions={
          !plugin.valid ? undefined : (
            <>
              <Switch
                checked={plugin.enabled}
                disabled={toggling || removing}
                label={t('settings.ext2.toggleLabel', { name: plugin.name })}
                onChange={onToggle}
              />
              <button type="button" className="ds-cfg-btn" disabled={removing || toggling} onClick={onUninstall}>
                {removing
                  ? t('settings.ext2.uninstalling')
                  : confirming
                    ? t('settings.ext2.uninstallConfirm')
                    : t('settings.ext2.uninstall')}
              </button>
            </>
          )
        }
      />
      {plugin.error !== null ? (
        <div className="ds-extx-item__error">
          <div className="ds-cfg-error" role="alert">
            <span className="ds-cfg-error__text" title={plugin.error.hint || plugin.error.message}>
              {plugin.error.message}
            </span>
          </div>
        </div>
      ) : null}
      {error !== null ? (
        <div className="ds-extx-item__error">
          <ErrorBanner error={error} />
        </div>
      ) : null}
    </div>
  )
}

// ---- 插件加载白名单（config.yaml: plugins.enabled）-------------------------

const PLUGIN_ALLOWLIST_KEYS = ['plugins.enabled'] as const

type PluginAllowlistKey = (typeof PLUGIN_ALLOWLIST_KEYS)[number]

/**
 * `plugins.enabled`：逗号分隔的插件 id 白名单；留空 = 不限制（加载全部已启用
 * 插件）。用文本输入而不是勾选列表，因为插件集合随安装/卸载变化。
 */
export const PLUGIN_ALLOWLIST_ROWS: readonly ConfigRowSpec<PluginAllowlistKey>[] = [
  {
    kind: 'list',
    key: PLUGIN_ALLOWLIST_KEYS[0],
    inputId: 'plugins-enabled',
    labelKey: 'settings.ext2.plugins.allowlist',
    placeholderKey: 'settings.ext2.plugins.allowlistPlaceholder',
    hintKey: 'settings.ext2.plugins.allowlistHint',
  },
]

/** 单独一行配置：自己读 `/system/config`，失败时只影响本行并给出重试入口。 */
export function PluginAllowlistRow(): JSX.Element {
  const t = useT()
  const form = useConfigForm(PLUGIN_ALLOWLIST_KEYS)
  return (
    <div className="ds-extx-form" data-plugin-allowlist="true">
      <span className="ds-extx-form__title">{t('settings.ext2.plugins.allowlistSection')}</span>
      {form.loadError !== null ? <ErrorBanner error={form.loadError} /> : null}
      {form.config === null ? (
        <p className="ds-extx-note" role="status">
          {form.loadError === null ? t('settings.ext2.loading') : t('settings.ext2.loadFailed')}
        </p>
      ) : (
        <ConfigRowField
          row={PLUGIN_ALLOWLIST_ROWS[0]}
          loaded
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
        />
      )}
    </div>
  )
}

// ---- page -----------------------------------------------------------------

export default function ExtensionsTab(): JSX.Element {
  const t = useT()
  const [section, setSection] = useState<SectionId>('builtin')
  const [data, setData] = useState<CapabilitiesRecord | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<UiError | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [errors, setErrors] = useState<Record<string, UiError | null>>({})
  const [confirmKey, setConfirmKey] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [skillName, setSkillName] = useState('')
  const [skillContent, setSkillContent] = useState('')
  const [skillFormError, setSkillFormError] = useState<string | null>(null)
  const [pluginPath, setPluginPath] = useState('')
  const [pluginFormError, setPluginFormError] = useState<string | null>(null)

  const load = useCallback(async (showLoading: boolean): Promise<void> => {
    if (showLoading) {
      setLoading(true)
    }
    try {
      const next = await fetchCapabilities()
      setData(next)
      setLoadError(null)
    } catch (caught) {
      // 保留上一次成功的数据；首次失败时页面仍渲染错误与重试入口。
      setLoadError(toUiError(caught))
    } finally {
      if (showLoading) {
        setLoading(false)
      }
    }
  }, [])

  useEffect(() => {
    void load(true)
  }, [load])

  const runAction = async <T,>(key: string, action: () => Promise<T>): Promise<T | null> => {
    setBusy(key)
    setErrors((current) => ({ ...current, [key]: null }))
    setNotice(null)
    try {
      return await action()
    } catch (caught) {
      setErrors((current) => ({ ...current, [key]: toUiError(caught) }))
      return null
    } finally {
      setBusy(null)
    }
  }

  const userSkills = useMemo(
    () =>
      data === null
        ? []
        : data.skills.filter((skill) => skill.source !== 'builtin' && !skill.id.startsWith('builtin/')),
    [data]
  )
  const builtinSkills = useMemo(
    () =>
      data === null
        ? []
        : data.skills.filter((skill) => skill.source === 'builtin' || skill.id.startsWith('builtin/')),
    [data]
  )
  const total =
    data === null ? 0 : data.builtin.length + data.mcp.length + data.skills.length + data.plugins.length

  // ---- MCP -------------------------------------------------------------

  const handleMcpInstall = async (entry: CapabilityMcpRecord): Promise<void> => {
    const key = `mcp:install:${entry.id}`
    if (entry.requires_confirm && confirmKey !== key) {
      setConfirmKey(key)
      return
    }
    setConfirmKey(null)
    const result = await runAction(key, async () => {
      await installCatalogEntry(entry.id, entry.requires_confirm)
      await load(false)
      return true
    })
    if (result !== null) {
      setNotice(t('settings.ext2.actionDone'))
    }
  }

  const handleMcpToggle = async (entry: CapabilityMcpRecord, next: boolean): Promise<void> => {
    const key = `mcp:toggle:${entry.id}`
    if (next && entry.risk_level === 'high' && confirmKey !== key) {
      setConfirmKey(key)
      setNotice(t('settings.ext2.highRisk'))
      return
    }
    setConfirmKey(null)
    await runAction(key, async () => {
      const enabled = await setMcpServerEnabled(entry, next)
      setData((current) =>
        current === null
          ? current
          : {
              ...current,
              mcp: current.mcp.map((item) => (item.id === entry.id ? { ...item, enabled } : item)),
            }
      )
    })
  }

  const handleMcpUninstall = async (entry: CapabilityMcpRecord): Promise<void> => {
    const key = `mcp:remove:${entry.id}`
    if (confirmKey !== key) {
      setConfirmKey(key)
      return
    }
    setConfirmKey(null)
    const result = await runAction(key, async () => {
      await uninstallMcpServer(entry.id)
      await load(false)
      return true
    })
    if (result !== null) {
      setNotice(t('settings.ext2.actionDone'))
    }
  }

  // ---- 技能 ------------------------------------------------------------

  const handleSkillCreate = async (): Promise<void> => {
    const name = skillName.trim()
    const content = skillContent.trim()
    if (name === '') {
      setSkillFormError(t('settings.ext2.skills.needName'))
      return
    }
    if (content === '') {
      setSkillFormError(t('settings.ext2.skills.needContent'))
      return
    }
    setSkillFormError(null)
    const result = await runAction('skill:create', async () => {
      await createUserSkill(name, content)
      setSkillName('')
      setSkillContent('')
      await load(false)
      return true
    })
    if (result !== null) {
      setNotice(t('settings.ext2.actionDone'))
    }
  }

  const handleSkillToggle = async (skill: CapabilitySkillRecord, next: boolean): Promise<void> => {
    await runAction(`skill:toggle:${skill.id}`, async () => {
      await setSkillEnabled(skill.id, next)
      await load(false)
    })
  }

  const handleSkillDelete = async (skill: CapabilitySkillRecord): Promise<void> => {
    const key = `skill:delete:${skill.id}`
    if (confirmKey !== key) {
      setConfirmKey(key)
      return
    }
    setConfirmKey(null)
    const result = await runAction(key, async () => {
      await deleteUserSkill(skill.id)
      await load(false)
      return true
    })
    if (result !== null) {
      setNotice(t('settings.ext2.actionDone'))
    }
  }

  const handleOpenSkillsFolder = async (): Promise<void> => {
    await runAction('skills:open', () => openSkillsFolder())
  }

  // ---- 插件 ------------------------------------------------------------

  const handlePickPluginFolder = async (): Promise<void> => {
    const bridge = typeof window === 'undefined' ? undefined : window.ds
    if (bridge === undefined || typeof bridge.pickDirectory !== 'function') {
      setNotice(t('settings.ext2.plugins.pickUnavailable'))
      return
    }
    try {
      const picked = await bridge.pickDirectory()
      if (picked !== null && picked.trim() !== '') {
        setPluginPath(picked.trim())
        setPluginFormError(null)
      }
    } catch {
      setNotice(t('settings.ext2.plugins.pickUnavailable'))
    }
  }

  const handlePluginInstall = async (): Promise<void> => {
    const path = pluginPath.trim()
    if (path === '') {
      setPluginFormError(t('settings.ext2.plugins.needPath'))
      return
    }
    setPluginFormError(null)
    const result = await runAction('plugin:install', async () => {
      await installPlugin(path)
      setPluginPath('')
      await load(false)
      return true
    })
    if (result !== null) {
      setNotice(t('settings.ext2.actionDone'))
    }
  }

  const handlePluginToggle = async (plugin: CapabilityPluginRecord, next: boolean): Promise<void> => {
    await runAction(`plugin:toggle:${plugin.id}`, async () => {
      const enabled = await setPluginEnabled(plugin.id, next)
      setData((current) =>
        current === null
          ? current
          : {
              ...current,
              plugins: current.plugins.map((item) => (item.id === plugin.id ? { ...item, enabled } : item)),
            }
      )
    })
  }

  const handlePluginUninstall = async (plugin: CapabilityPluginRecord): Promise<void> => {
    const key = `plugin:remove:${plugin.id}`
    if (confirmKey !== key) {
      setConfirmKey(key)
      return
    }
    setConfirmKey(null)
    const result = await runAction(key, async () => {
      await uninstallPlugin(plugin.id)
      await load(false)
      return true
    })
    if (result !== null) {
      setNotice(t('settings.ext2.actionDone'))
    }
  }

  // ---- 渲染 ------------------------------------------------------------

  const renderBuiltin = (): JSX.Element => {
    if (data === null) {
      return <></>
    }
    if (data.builtin.length === 0) {
      return <p className="ds-cfg-empty">{t('settings.ext2.empty.builtin')}</p>
    }
    const buckets = splitByState(data.builtin, builtinIsActive)
    const available = sortByRank(buckets.available, (item) => builtinCategoryRank(item.id))
    const closed = sortByRank(buckets.closed, (item) => builtinCategoryRank(item.id))
    return (
      <div className="ds-extx-groups">
        {available.length > 0 ? (
          <ExtensionGroup id="available" title={t('settings.ext2.group.available')} count={available.length}>
            {available.map((capability) => (
              <BuiltinCard
                key={capability.id}
                capability={capability}
                onToggle={() => setNotice(t('settings.ext2.builtin.pending'))}
              />
            ))}
          </ExtensionGroup>
        ) : null}
        {closed.length > 0 ? (
          <ExtensionGroup id="closed" title={t('settings.ext2.group.closed')} count={closed.length}>
            {closed.map((capability) => (
              <BuiltinCard
                key={capability.id}
                capability={capability}
                onToggle={() => setNotice(t('settings.ext2.builtin.pending'))}
              />
            ))}
          </ExtensionGroup>
        ) : null}
      </div>
    )
  }

  const renderMcp = (): JSX.Element => {
    if (data === null) {
      return <></>
    }
    if (data.mcp.length === 0) {
      return <p className="ds-cfg-empty">{t('settings.ext2.empty.mcp')}</p>
    }
    const buckets = splitByState(data.mcp, mcpIsActive)
    const available = sortByRank(buckets.available, (item) => mcpCategoryRank(item.category))
    const closed = sortByRank(buckets.closed, (item) => mcpCategoryRank(item.category))
    return (
      <div className="ds-extx-groups">
        {available.length > 0 ? (
          <ExtensionGroup id="available" title={t('settings.ext2.group.available')} count={available.length}>
            {available.map((entry) => (
              <McpCard
                key={entry.id}
                entry={entry}
                busy={busy}
                confirming={
                  confirmKey === `mcp:install:${entry.id}` || confirmKey === `mcp:remove:${entry.id}`
                }
                error={
                  errors[`mcp:install:${entry.id}`] ??
                  errors[`mcp:toggle:${entry.id}`] ??
                  errors[`mcp:remove:${entry.id}`] ??
                  null
                }
                onInstall={() => void handleMcpInstall(entry)}
                onToggle={(next) => void handleMcpToggle(entry, next)}
                onUninstall={() => void handleMcpUninstall(entry)}
              />
            ))}
          </ExtensionGroup>
        ) : null}
        {closed.length > 0 ? (
          <ExtensionGroup id="closed" title={t('settings.ext2.group.closed')} count={closed.length}>
            {closed.map((entry) => (
              <McpCard
                key={entry.id}
                entry={entry}
                busy={busy}
                confirming={confirmKey === `mcp:remove:${entry.id}`}
                error={
                  errors[`mcp:install:${entry.id}`] ??
                  errors[`mcp:toggle:${entry.id}`] ??
                  errors[`mcp:remove:${entry.id}`] ??
                  null
                }
                onInstall={() => void handleMcpInstall(entry)}
                onToggle={(next) => void handleMcpToggle(entry, next)}
                onUninstall={() => void handleMcpUninstall(entry)}
              />
            ))}
          </ExtensionGroup>
        ) : null}
      </div>
    )
  }

  const renderSkills = (): JSX.Element => {
    if (data === null) {
      return <></>
    }
    const createError = errors['skill:create'] ?? null
    const buckets = splitByState(userSkills, skillIsActive)
    return (
      <>
        <div className="ds-extx-toolbar">
          <h3 className="ds-extx-group__title">
            {t('settings.ext2.skills.user')}
            <span className="ds-extx-group__count">{userSkills.length}</span>
          </h3>
          <button
            type="button"
            className="ds-cfg-btn"
            disabled={busy === 'skills:open'}
            onClick={() => void handleOpenSkillsFolder()}
          >
            {busy === 'skills:open' ? t('settings.ext2.skills.opening') : t('settings.ext2.skills.openFolder')}
          </button>
        </div>
        <p className="ds-extx-note">{t('settings.ext2.skills.userHint')}</p>
        <div className="ds-extx-form" data-skill-create="true">
          <span className="ds-extx-form__title">{t('settings.ext2.skills.new')}</span>
          <input
            className="ds-cfg-input"
            value={skillName}
            placeholder={t('settings.ext2.skills.namePlaceholder')}
            aria-label={t('settings.ext2.skills.name')}
            onChange={(event) => setSkillName(event.target.value)}
          />
          <textarea
            className="ds-cfg-input"
            rows={3}
            value={skillContent}
            placeholder={t('settings.ext2.skills.contentPlaceholder')}
            aria-label={t('settings.ext2.skills.content')}
            onChange={(event) => setSkillContent(event.target.value)}
          />
          {skillFormError !== null ? (
            <p className="ds-cfg-error" role="alert">
              <span className="ds-cfg-error__text">{skillFormError}</span>
            </p>
          ) : null}
          {createError !== null ? <ErrorBanner error={createError} /> : null}
          <div className="ds-extx-form__actions">
            <button
              type="button"
              className="ds-cfg-btn ds-cfg-btn--primary"
              disabled={busy === 'skill:create'}
              onClick={() => void handleSkillCreate()}
            >
              {busy === 'skill:create' ? t('settings.ext2.skills.creating') : t('settings.ext2.skills.create')}
            </button>
          </div>
        </div>

        {buckets.available.length === 0 && buckets.closed.length === 0 ? (
          <p className="ds-cfg-empty">{t('settings.ext2.empty.skills')}</p>
        ) : null}
        {buckets.available.length > 0 ? (
          <ExtensionGroup id="available" title={t('settings.ext2.group.available')} count={buckets.available.length}>
            {buckets.available.map((skill) => (
              <SkillCard
                key={skill.id}
                skill={skill}
                readonly={false}
                busy={busy}
                confirming={confirmKey === `skill:delete:${skill.id}`}
                error={errors[`skill:toggle:${skill.id}`] ?? errors[`skill:delete:${skill.id}`] ?? null}
                onToggle={(next) => void handleSkillToggle(skill, next)}
                onDelete={() => void handleSkillDelete(skill)}
              />
            ))}
          </ExtensionGroup>
        ) : null}
        {buckets.closed.length > 0 ? (
          <ExtensionGroup id="closed" title={t('settings.ext2.group.closed')} count={buckets.closed.length}>
            {buckets.closed.map((skill) => (
              <SkillCard
                key={skill.id}
                skill={skill}
                readonly={false}
                busy={busy}
                confirming={confirmKey === `skill:delete:${skill.id}`}
                error={errors[`skill:toggle:${skill.id}`] ?? errors[`skill:delete:${skill.id}`] ?? null}
                onToggle={(next) => void handleSkillToggle(skill, next)}
                onDelete={() => void handleSkillDelete(skill)}
              />
            ))}
          </ExtensionGroup>
        ) : null}

        <ExtensionGroup id="builtin-skills" title={t('settings.ext2.skills.builtin')} count={builtinSkills.length}>
          {builtinSkills.length > 0 ? (
            builtinSkills.map((skill) => (
              <SkillCard
                key={skill.id}
                skill={skill}
                readonly
                busy={busy}
                confirming={false}
                error={null}
                onToggle={() => undefined}
                onDelete={() => undefined}
              />
            ))
          ) : (
            <p className="ds-cfg-empty">{t('settings.ext2.empty.builtinSkills')}</p>
          )}
        </ExtensionGroup>
        <p className="ds-extx-note">{t('settings.ext2.skills.builtinHint')}</p>
      </>
    )
  }

  const renderPlugins = (): JSX.Element => {
    if (data === null) {
      return <></>
    }
    const installError = errors['plugin:install'] ?? null
    const buckets = splitByState(data.plugins, pluginIsActive)
    return (
      <>
        <PluginAllowlistRow />
        <div className="ds-extx-form" data-plugin-install="true">
          <span className="ds-extx-form__title">{t('settings.ext2.plugins.install')}</span>
          <p className="ds-extx-note">{t('settings.ext2.plugins.installHint')}</p>
          <div className="ds-extx-form__row">
            <input
              className="ds-cfg-input ds-cfg-input--mono"
              value={pluginPath}
              placeholder={t('settings.ext2.plugins.pathPlaceholder')}
              aria-label={t('settings.ext2.plugins.path')}
              onChange={(event) => setPluginPath(event.target.value)}
            />
            <button type="button" className="ds-cfg-btn" onClick={() => void handlePickPluginFolder()}>
              {t('settings.ext2.plugins.pick')}
            </button>
          </div>
          {pluginFormError !== null ? (
            <p className="ds-cfg-error" role="alert">
              <span className="ds-cfg-error__text">{pluginFormError}</span>
            </p>
          ) : null}
          {installError !== null ? <ErrorBanner error={installError} /> : null}
          <div className="ds-extx-form__actions">
            <button
              type="button"
              className="ds-cfg-btn ds-cfg-btn--primary"
              disabled={busy === 'plugin:install'}
              onClick={() => void handlePluginInstall()}
            >
              {busy === 'plugin:install' ? t('settings.ext2.installing') : t('settings.ext2.plugins.installAction')}
            </button>
          </div>
        </div>

        {buckets.available.length === 0 && buckets.closed.length === 0 ? (
          <p className="ds-cfg-empty">{t('settings.ext2.empty.plugins')}</p>
        ) : null}
        {buckets.available.length > 0 ? (
          <ExtensionGroup id="available" title={t('settings.ext2.group.available')} count={buckets.available.length}>
            {buckets.available.map((plugin) => (
              <PluginCard
                key={plugin.id}
                plugin={plugin}
                busy={busy}
                confirming={confirmKey === `plugin:remove:${plugin.id}`}
                error={errors[`plugin:toggle:${plugin.id}`] ?? errors[`plugin:remove:${plugin.id}`] ?? null}
                onToggle={(next) => void handlePluginToggle(plugin, next)}
                onUninstall={() => void handlePluginUninstall(plugin)}
              />
            ))}
          </ExtensionGroup>
        ) : null}
        {buckets.closed.length > 0 ? (
          <ExtensionGroup id="closed" title={t('settings.ext2.group.closed')} count={buckets.closed.length}>
            {buckets.closed.map((plugin) => (
              <PluginCard
                key={plugin.id}
                plugin={plugin}
                busy={busy}
                confirming={confirmKey === `plugin:remove:${plugin.id}`}
                error={errors[`plugin:toggle:${plugin.id}`] ?? errors[`plugin:remove:${plugin.id}`] ?? null}
                onToggle={(next) => void handlePluginToggle(plugin, next)}
                onUninstall={() => void handlePluginUninstall(plugin)}
              />
            ))}
          </ExtensionGroup>
        ) : null}
      </>
    )
  }

  return (
    <div className="ds-cfg-page ds-cfg-page--extensions">
      <section className="ds-cfg-sec ds-cfg-sec--grow" aria-label={t('settings.ext2.eyebrow')}>
        <header className="ds-cfg-head" data-ext-head="true">
          <div className="ds-cfg-head__titles">
            <h2>{data === null ? t('settings.ext2.eyebrow') : t('settings.ext2.titleCount', { count: total })}</h2>
          </div>
          <p className="ds-cfg-hint">{t('settings.ext2.hint')}</p>
          <div className="ds-cfg-head__actions">
            <button type="button" className="ds-cfg-btn" disabled={loading} onClick={() => void load(true)}>
              {t('settings.refresh')}
            </button>
          </div>
        </header>

        <div className="ds-cfg-choices" role="tablist" aria-label={t('settings.ext2.title')}>
          {SECTION_IDS.map((id) => (
            <button
              key={id}
              type="button"
              role="tab"
              id={`ext-tab-${id}`}
              aria-selected={section === id}
              aria-controls="ext-panel"
              className={`ds-cfg-choice${section === id ? ' is-active' : ''}`}
              data-ext-tab={id}
              onClick={() => {
                setSection(id)
                setNotice(null)
                setConfirmKey(null)
              }}
            >
              {t(SECTION_LABEL[id] as never)}
            </button>
          ))}
        </div>

        <ErrorBanner error={loadError} />
        {notice !== null ? (
          <p className="ds-extx-note" role="status">
            {notice}
          </p>
        ) : null}

        <div
          className="ds-cfg-scroll"
          id="ext-panel"
          role="tabpanel"
          aria-labelledby={`ext-tab-${section}`}
          data-ext-panel={section}
        >
          {data === null && loading ? <p className="ds-cfg-empty">{t('settings.ext2.loading')}</p> : null}
          {data === null && !loading ? (
            <div>
              <p className="ds-cfg-empty">{t('settings.ext2.loadFailed')}</p>
              <div className="ds-extx-form__actions">
                <button type="button" className="ds-cfg-btn" onClick={() => void load(true)}>
                  {t('common.retry')}
                </button>
              </div>
            </div>
          ) : null}
          {data !== null && section === 'builtin' ? renderBuiltin() : null}
          {data !== null && section === 'mcp' ? renderMcp() : null}
          {data !== null && section === 'skills' ? renderSkills() : null}
          {data !== null && section === 'plugins' ? renderPlugins() : null}
        </div>

        <p className="ds-cfg-sec__foot">{t('settings.ext2.foot')}</p>
      </section>
    </div>
  )
}
