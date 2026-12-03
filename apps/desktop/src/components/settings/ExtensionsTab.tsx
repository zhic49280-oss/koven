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
 */

import { useCallback, useEffect, useMemo, useState } from 'react'
import type { JSX } from 'react'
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
import { ErrorBanner, SectionHead, Switch, toUiError } from './SettingsBits'
import type { UiError } from './SettingsBits'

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

/** 内置能力卡片：核心能力的开关永远置灰，并说明原因。 */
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
  return (
    <article className="ds-ext-card" data-builtin-id={capability.id}>
      <div className="ds-ext-card__head">
        <strong>{capability.name}</strong>
        {capability.risk !== '' ? (
          <span className={`ds-cfg-tag is-risk-${capability.risk}`}>{t(riskLabelKey(capability.risk) as never)}</span>
        ) : null}
        {locked ? <span className="ds-cfg-chip">{t('settings.ext2.coreBadge')}</span> : null}
      </div>
      <div className="ds-ext-card__roles">
        <span className="ds-ext-card__label">{t('settings.ext2.tools')}</span>
        {capability.tools.length === 0 ? (
          <span className="ds-cfg-hint">{t('settings.ext2.noTools')}</span>
        ) : (
          capability.tools.map((tool) => (
            <span key={tool} className="ds-cfg-chip ds-cfg-chip--mono">
              {tool}
            </span>
          ))
        )}
      </div>
      {capability.degraded ? (
        <div className="ds-cfg-notice" role="status" data-degraded="true">
          {isBrowser ? (
            <>
              <strong className="ds-ext-card__degraded-title">
                {t('settings.ext2.builtin.browserUnavailable')}
              </strong>
              <div className="ds-ext-card__degraded-reason">
                {reasonText}
              </div>
              <div className="ds-cfg-hint">{t('settings.ext2.builtin.browserFix')}</div>
            </>
          ) : (
            t('settings.ext2.degraded', {
              reason: reasonText,
            })
          )}
        </div>
      ) : null}
      <div className="ds-ext-card__status">
        <span
          className={`ds-cfg-dot ${capability.enabled ? 'is-live' : 'is-blocked'}`}
          aria-hidden="true"
        />
        {capability.enabled ? t('settings.ext2.enabled') : t('settings.ext2.disabled')}
        {locked ? <span className="ds-cfg-hint">{t('settings.ext2.coreLocked')}</span> : null}
      </div>
      <div className="ds-ext-card__acts">
        <Switch
          checked={capability.enabled}
          disabled={locked}
          label={locked ? t('settings.ext2.coreLocked') : t('settings.ext2.toggleLabel', { name: capability.name })}
          onChange={locked ? undefined : onToggle}
        />
      </div>
    </article>
  )
}

/** MCP 卡片：目录全量展示，运行时缺失与高风险都要写清楚。 */
function McpCard({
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
  const runtimeDot = runtime === true ? 'is-ok' : runtime === false ? 'is-blocked' : ''
  return (
    <article className={`ds-ext-card${entry.installed ? ' is-installed' : ''}`} data-mcp-id={entry.id}>
      <div className="ds-ext-card__head">
        <strong>{entry.name}</strong>
        <span className={`ds-cfg-tag is-risk-${entry.risk_level}`}>{t(riskLabelKey(entry.risk_level) as never)}</span>
        {entry.custom ? <span className="ds-cfg-chip">{t('settings.ext2.mcp.custom')}</span> : null}
        {entry.installed ? <span className="ds-cfg-chip">{t('settings.ext2.mcp.installed')}</span> : null}
      </div>
      <p className="ds-ext-card__desc">{entry.description || t('settings.ext2.mcp.noDescription')}</p>
      <div className="ds-ext-card__meta" title={`${entry.command} ${entry.args.join(' ')}`.trim()}>
        <span>{[entry.command, ...entry.args].filter((part) => part !== '').join(' ') || '—'}</span>
        {entry.requires !== '' ? <span className="ds-ext-card__path">{entry.requires}</span> : null}
      </div>
      <div className="ds-ext-card__status">
        <span className={`ds-cfg-dot ${runtimeDot}`} aria-hidden="true" />
        {runtimeText}
      </div>
      {entry.installed ? (
        <div className="ds-ext-card__status">
          <span className={`ds-cfg-dot ${entry.enabled ? 'is-live' : 'is-blocked'}`} aria-hidden="true" />
          {entry.enabled ? t('settings.ext2.enabled') : t('settings.ext2.disabled')}
        </div>
      ) : null}
      {error !== null ? <ErrorBanner error={error} /> : null}
      <div className="ds-ext-card__acts">
        {entry.requires_confirm && !entry.installed ? (
          <span className="ds-cfg-hint">{t('settings.ext2.highRisk')}</span>
        ) : null}
        {entry.installed ? (
          <>
            <Switch
              checked={entry.enabled}
              disabled={toggling || removing}
              label={t('settings.ext2.toggleLabel', { name: entry.name })}
              onChange={onToggle}
            />
            <button
              type="button"
              className="ds-cfg-btn"
              disabled={removing || toggling}
              onClick={onUninstall}
            >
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
            disabled={installing || runtime === false}
            onClick={onInstall}
          >
            {installing
              ? t('settings.ext2.installing')
              : confirming
                ? t('settings.ext2.confirmInstall')
                : t('settings.ext2.install')}
          </button>
        )}
      </div>
    </article>
  )
}

/** 技能卡片：`readonly` 用于内置角色技能区，不给任何写入口。 */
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
  return (
    <article className="ds-ext-card" data-skill-id={skill.id}>
      <div className="ds-ext-card__head">
        <strong>{skill.name}</strong>
        {readonly ? <span className="ds-cfg-chip">{t('settings.ext2.skills.builtinChip')}</span> : null}
        {fromPlugin ? <span className="ds-cfg-chip">{t('settings.ext2.skills.pluginChip')}</span> : null}
        {!skill.valid ? <span className="ds-cfg-tag is-risk-high">{t('settings.ext2.skills.invalid')}</span> : null}
      </div>
      <p className="ds-ext-card__desc">{skill.description || t('settings.ext2.skills.noDescription')}</p>
      {skill.roles.length > 0 ? (
        <div className="ds-ext-card__roles">
          <span className="ds-ext-card__label">{t('settings.ext2.skills.roles')}</span>
          {skill.roles.map((role) => (
            <span key={role} className="ds-cfg-chip">
              {t(`roles.${role}` as never)}
            </span>
          ))}
        </div>
      ) : null}
      <div className="ds-ext-card__meta">
        <span>{t('settings.ext2.skills.chars', { count: skill.chars })}</span>
      </div>
      <div className="ds-ext-card__status">
        <span
          className={`ds-cfg-dot ${!skill.valid ? 'is-error' : skill.enabled ? 'is-live' : 'is-blocked'}`}
          aria-hidden="true"
        />
        {!skill.valid
          ? t('settings.ext2.skills.broken')
          : skill.enabled
            ? t('settings.ext2.enabled')
            : t('settings.ext2.disabled')}
      </div>
      {skill.error !== null ? (
        <div className="ds-cfg-error" role="alert">
          <span className="ds-cfg-error__text" title={skill.error.hint || skill.error.message}>
            {skill.error.message}
          </span>
        </div>
      ) : null}
      {error !== null ? <ErrorBanner error={error} /> : null}
      {readonly ? null : (
        <div className="ds-ext-card__acts">
          <Switch
            checked={skill.enabled}
            disabled={!skill.valid || toggling || deleting}
            label={t('settings.ext2.toggleLabel', { name: skill.name })}
            onChange={onToggle}
          />
          {fromPlugin ? null : (
            <button
              type="button"
              className="ds-cfg-btn"
              disabled={deleting || toggling}
              onClick={onDelete}
            >
              {deleting
                ? t('settings.ext2.deleting')
                : confirming
                  ? t('settings.ext2.deleteConfirm')
                  : t('settings.ext2.skills.delete')}
            </button>
          )}
        </div>
      )}
    </article>
  )
}

/** 插件卡片：非法清单只展示错误与卸载，避免让人误以为还能启用。 */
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
  return (
    <article className={`ds-ext-card${plugin.enabled ? ' is-installed' : ''}`} data-plugin-id={plugin.id}>
      <div className="ds-ext-card__head">
        <strong>{plugin.name}</strong>
        {plugin.version !== '' ? <span className="ds-cfg-chip ds-cfg-chip--mono">{plugin.version}</span> : null}
        {!plugin.valid ? <span className="ds-cfg-tag is-risk-high">{t('settings.ext2.plugins.invalid')}</span> : null}
      </div>
      <p className="ds-ext-card__desc">{plugin.description || t('settings.ext2.plugins.noDescription')}</p>
      <div className="ds-ext-card__roles">
        <span className="ds-ext-card__label">{t('settings.ext2.plugins.includes')}</span>
        <span className="ds-cfg-chip">{t('settings.ext2.plugins.skillCount', { count: plugin.skills.length })}</span>
        <span className="ds-cfg-chip">{t('settings.ext2.plugins.mcpCount', { count: plugin.mcp_count })}</span>
        {plugin.author !== '' ? <span className="ds-cfg-chip">{plugin.author}</span> : null}
      </div>
      <div className="ds-ext-card__status">
        <span
          className={`ds-cfg-dot ${!plugin.valid ? 'is-error' : plugin.enabled ? 'is-live' : 'is-blocked'}`}
          aria-hidden="true"
        />
        {!plugin.valid
          ? t('settings.ext2.plugins.broken')
          : plugin.enabled
            ? t('settings.ext2.enabled')
            : t('settings.ext2.disabled')}
      </div>
      {plugin.error !== null ? (
        <div className="ds-cfg-error" role="alert">
          <span className="ds-cfg-error__text" title={plugin.error.hint || plugin.error.message}>
            {plugin.error.message}
          </span>
        </div>
      ) : null}
      {error !== null ? <ErrorBanner error={error} /> : null}
      <div className="ds-ext-card__acts">
        <Switch
          checked={plugin.enabled}
          disabled={!plugin.valid || toggling || removing}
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
      </div>
    </article>
  )
}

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
    return (
      <div className="ds-ext-grid">
        {data.builtin.map((capability) => (
          <BuiltinCard
            key={capability.id}
            capability={capability}
            onToggle={() => setNotice(t('settings.ext2.builtin.pending'))}
          />
        ))}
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
    return (
      <div className="ds-ext-grid">
        {data.mcp.map((entry) => (
          <McpCard
            key={entry.id}
            entry={entry}
            busy={busy}
            confirming={confirmKey === `mcp:install:${entry.id}` || confirmKey === `mcp:remove:${entry.id}`}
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
      </div>
    )
  }

  const renderSkills = (): JSX.Element => {
    if (data === null) {
      return <></>
    }
    const createError = errors['skill:create'] ?? null
    return (
      <>
        <div className="ds-cfg-head">
          <div className="ds-cfg-head__titles">
            <span className="ds-cfg-eyebrow">{t('settings.ext2.skills.user')}</span>
            <span className="ds-cfg-count">{t('settings.ext2.count', { count: userSkills.length })}</span>
          </div>
          <button
            type="button"
            className="ds-cfg-btn"
            disabled={busy === 'skills:open'}
            onClick={() => void handleOpenSkillsFolder()}
          >
            {busy === 'skills:open' ? t('settings.ext2.skills.opening') : t('settings.ext2.skills.openFolder')}
          </button>
        </div>
        <p className="ds-cfg-hint">{t('settings.ext2.skills.userHint')}</p>
        <div className="ds-ext-grid">
          <article className="ds-ext-card" data-skill-create="true">
            <div className="ds-ext-card__head">
              <strong>{t('settings.ext2.skills.new')}</strong>
            </div>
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
            <div className="ds-ext-card__acts">
              <button
                type="button"
                className="ds-cfg-btn ds-cfg-btn--primary"
                disabled={busy === 'skill:create'}
                onClick={() => void handleSkillCreate()}
              >
                {busy === 'skill:create' ? t('settings.ext2.skills.creating') : t('settings.ext2.skills.create')}
              </button>
            </div>
          </article>
          {userSkills.map((skill) => (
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
          {userSkills.length === 0 ? <p className="ds-cfg-empty">{t('settings.ext2.empty.skills')}</p> : null}
        </div>

        <p className="ds-ext-card__label">
          {t('settings.ext2.skills.builtin')} · {t('settings.ext2.skills.builtinHint')}
        </p>
        <div className="ds-ext-grid">
          {builtinSkills.map((skill) => (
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
          ))}
          {builtinSkills.length === 0 ? (
            <p className="ds-cfg-empty">{t('settings.ext2.empty.builtinSkills')}</p>
          ) : null}
        </div>
      </>
    )
  }

  const renderPlugins = (): JSX.Element => {
    if (data === null) {
      return <></>
    }
    const installError = errors['plugin:install'] ?? null
    return (
      <>
        <article className="ds-ext-card" data-plugin-install="true">
          <div className="ds-ext-card__head">
            <strong>{t('settings.ext2.plugins.install')}</strong>
          </div>
          <p className="ds-cfg-hint">{t('settings.ext2.plugins.installHint')}</p>
          <div className="ds-ext-card__roles">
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
          <div className="ds-ext-card__acts">
            <button
              type="button"
              className="ds-cfg-btn ds-cfg-btn--primary"
              disabled={busy === 'plugin:install'}
              onClick={() => void handlePluginInstall()}
            >
              {busy === 'plugin:install' ? t('settings.ext2.installing') : t('settings.ext2.plugins.installAction')}
            </button>
          </div>
        </article>

        <p className="ds-ext-card__label">{t('settings.ext2.plugins.installed')}</p>
        <div className="ds-ext-grid">
          {data.plugins.map((plugin) => (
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
          {data.plugins.length === 0 ? (
            <p className="ds-cfg-empty">{t('settings.ext2.empty.plugins')}</p>
          ) : null}
        </div>
      </>
    )
  }

  return (
    <div className="ds-cfg-page ds-cfg-page--extensions">
      <section className="ds-cfg-sec ds-cfg-sec--grow" aria-label={t('settings.ext2.title')}>
        <SectionHead
          eyebrow={t('settings.ext2.eyebrow')}
          title={t('settings.ext2.title')}
          count={data === null ? undefined : t('settings.ext2.count', { count: total })}
          hint={t('settings.ext2.hint')}
          actions={
            <button type="button" className="ds-cfg-btn" disabled={loading} onClick={() => void load(true)}>
              {t('settings.refresh')}
            </button>
          }
        />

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
          <p className="ds-cfg-notice" role="status">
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
              <div className="ds-ext-card__acts">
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
