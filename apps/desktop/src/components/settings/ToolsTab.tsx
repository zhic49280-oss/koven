/**
 * 配置中心 · 工具与密钥（od-09）。
 *
 * 语言与模型页一致：顶部工具行 + 每组一张 section 卡片（标题 / 计数 / 一句说明），
 * 卡内是同一套行网格（图标 / 名称 / 类型徽章 / 端点说明 / Key / 状态 / 操作）。
 * 界面只出现翻译后的枚举文案（Bearer 头、自定义头…），原始 test_kind 只留在 data-* 上。
 */

import { useCallback, useEffect, useState } from 'react'
import type { JSX } from 'react'
import { useT } from '@/i18n'
import { fetchSecretCatalog, fetchSecrets, saveSecret, testSecret } from './settingsApi'
import type { SecretCatalogItem, SecretStatusItem } from './settingsApi'
import { ProviderLogo } from './ProviderLogo'
import { ErrorBanner, toUiError } from './SettingsBits'
import type { UiError } from './SettingsBits'

export type ToolGroupId = 'search' | 'code' | 'image' | 'other' | 'subscription'

export interface ToolGroupDef {
  id: ToolGroupId
  titleKey: string
  hintKey: string
}

/** 组顺序固定：搜索 / 代码 / 图像与语音 / 其它 / 订阅提供。 */
export const TOOL_GROUPS: readonly ToolGroupDef[] = [
  { id: 'search', titleKey: 'settings.tools.group.search', hintKey: 'settings.tools.group.search.hint' },
  { id: 'code', titleKey: 'settings.tools.group.code', hintKey: 'settings.tools.group.code.hint' },
  { id: 'image', titleKey: 'settings.tools.group.image', hintKey: 'settings.tools.group.image.hint' },
  { id: 'other', titleKey: 'settings.tools.group.other', hintKey: 'settings.tools.group.other.hint' },
  {
    id: 'subscription',
    titleKey: 'settings.tools.group.subscription',
    hintKey: 'settings.tools.group.subscription.hint',
  },
]

/** 图像与语音都归在 media 分类；带 provider_hint 的是生图条目。 */
export function isImageTool(item: SecretCatalogItem): boolean {
  return item.category === 'media' && item.provider_hint.trim() !== ''
}

/** 订阅提供的条目单独成组：它们没有 Key，靠已登录的订阅额度。 */
export function toolGroupOf(item: SecretCatalogItem): ToolGroupId {
  if (item.via === 'subscription') {
    return 'subscription'
  }
  if (item.category === 'search') {
    return 'search'
  }
  if (item.category === 'code') {
    return 'code'
  }
  if (item.category === 'media') {
    return 'image'
  }
  return 'other'
}

export function groupTools(items: SecretCatalogItem[], groupId: ToolGroupId): SecretCatalogItem[] {
  return items.filter((item) => toolGroupOf(item) === groupId)
}

/** test_kind 的展示文案：界面不出现原始枚举值。 */
export function toolKindLabelKey(kind: string): string {
  switch (kind) {
    case 'http_bearer':
      return 'settings.tools.kind.http_bearer'
    case 'http_header':
      return 'settings.tools.kind.http_header'
    case 'github_user':
      return 'settings.tools.kind.github_user'
    case 'unsupported':
      return 'settings.tools.kind.unsupported'
    default:
      return 'settings.tools.kind.other'
  }
}

/**
 * 工具图标：优先读 assets/tools 下的同名真图（png / ico 混用，构建期打 url），
 * 没有同名图的 id 才回落到 assets/providers 的品牌图，最后才是 monogram。
 */
const TOOL_ICON_FILES = import.meta.glob('../../assets/tools/*.{png,ico}', {
  eager: true,
  query: '?url',
  import: 'default',
}) as Record<string, string>

const TOOL_ICON_SRC: Record<string, string> = {}
for (const [path, url] of Object.entries(TOOL_ICON_FILES)) {
  const file = path.split('/').pop() ?? ''
  TOOL_ICON_SRC[file.replace(/\.[a-z0-9]+$/i, '')] = url
}

/** assets/tools 里该工具 id 的图标地址；没落图返回 undefined（交给下一级兜底）。 */
export function toolLogoSrc(id: string): string | undefined {
  return TOOL_ICON_SRC[id]
}

/** 没有自带同名图的 id 复用 assets/providers 里已有的同品牌图标；仍没有就交给 monogram。 */
const TOOL_LOGO_ID: Record<string, string> = {
  'openai-image': 'openai',
  'gemini-image': 'gemini',
  'google-image-sub': 'gemini',
  'codex-image': 'openai',
}

export function toolLogoId(item: SecretCatalogItem): string {
  return TOOL_LOGO_ID[item.id] ?? item.id
}

export interface ToolHandlers {
  status: Record<string, SecretStatusItem>
  drafts: Record<string, string>
  busy: string
  probe: Record<string, string>
  onDraft: (id: string, value: string) => void
  onSave: (id: string) => void
  onTest: (id: string) => void
}

export interface ToolRowProps extends ToolHandlers {
  item: SecretCatalogItem
}

/** 一行工具：图标 / 名称 / 类型徽章 · 端点说明 · Key · 状态 · 操作。 */
export function ToolRow({
  item,
  status,
  drafts,
  busy,
  probe,
  onDraft,
  onSave,
  onTest,
}: ToolRowProps): JSX.Element {
  const t = useT()
  const state = status[item.id]
  const takesKey = item.via === 'api_key'
  const configured = takesKey && Boolean(state?.configured)
  const evidence = takesKey ? (probe[item.id] ?? (configured ? (state?.masked ?? '') : '')) : ''
  const kindLabel = t(toolKindLabelKey(item.test_kind) as never)
  const meta = item.provider_hint.trim() || item.note.trim()
  const tone = configured ? 'ok' : 'idle'
  const stateLabel = takesKey
    ? configured
      ? t('settings.tools.state.configured')
      : t('settings.tools.state.empty')
    : t('settings.tools.state.subscription')
  const draft = drafts[item.id] ?? ''
  const rowBusy = busy === item.id
  const logoSrc = toolLogoSrc(item.id)

  return (
    <article
      className="ds-cfg-table__row"
      role="row"
      data-tool-row
      data-tool-id={item.id}
      data-tool-via={item.via}
      data-tool-kind={item.test_kind}
      data-tool-state={configured ? 'configured' : 'empty'}
    >
      <div className="ds-cfg-table__id" role="cell">
        {logoSrc !== undefined ? (
          <img
            className="ds-cfg-logo"
            src={logoSrc}
            width={18}
            height={18}
            alt=""
            aria-hidden="true"
            loading="lazy"
            draggable={false}
          />
        ) : (
          <ProviderLogo id={toolLogoId(item)} size={18} />
        )}
        <span className="ds-cfg-table__name" title={item.name}>
          {item.name}
        </span>
        <span className="ds-cfg-chip">{kindLabel}</span>
        {takesKey ? null : (
          <span className="ds-cfg-tag">{t(`settings.tools.via.${item.via}` as never)}</span>
        )}
      </div>

      <span className="ds-cfg-table__url" role="cell" title={meta}>
        {meta || '—'}
      </span>

      <div className="ds-cfg-table__key" role="cell">
        {takesKey ? (
          <input
            className="ds-cfg-input ds-cfg-input--mono"
            type="password"
            autoComplete="off"
            spellCheck={false}
            value={draft}
            placeholder={configured ? '••••••••' : t('settings.tools.key.placeholder')}
            aria-label={item.name}
            data-tool-key={item.id}
            onChange={(event) => onDraft(item.id, event.target.value)}
          />
        ) : (
          <span className="ds-cfg-field__v is-muted">{t('settings.tools.key.notRequired')}</span>
        )}
      </div>

      <div className="ds-cfg-table__status" role="cell">
        <span className={`ds-cfg-status ds-cfg-status--${tone}`}>
          {stateLabel}
          {evidence ? ` · ${evidence}` : ''}
        </span>
      </div>

      <div className="ds-cfg-table__acts" role="cell">
        {takesKey ? (
          <button
            type="button"
            className="ds-cfg-btn ds-cfg-btn--primary"
            disabled={rowBusy || draft.trim() === ''}
            data-tool-save
            onClick={() => onSave(item.id)}
          >
            {t('settings.tools.save')}
          </button>
        ) : null}
        <button
          type="button"
          className="ds-cfg-btn"
          disabled={rowBusy || !configured || !item.supported}
          title={item.supported ? undefined : t('settings.tools.test.unsupported')}
          data-tool-test
          onClick={() => onTest(item.id)}
        >
          {t('settings.tools.test')}
        </button>
      </div>
    </article>
  )
}

export interface ToolGroupSectionProps extends ToolHandlers {
  group: ToolGroupDef
  items: readonly SecretCatalogItem[]
}

/** 一组工具：标题 + 计数 + 说明，卡内是行网格（含列头，密度对齐模型页）。 */
export function ToolGroupSection({
  group,
  items,
  ...handlers
}: ToolGroupSectionProps): JSX.Element | null {
  const t = useT()
  if (items.length === 0) {
    return null
  }
  return (
    <section className="ds-cfg-sec ds-cfg-sec--tools" data-ds="tool-group" data-group={group.id}>
      <header className="ds-cfg-head">
        <div className="ds-cfg-head__titles">
          <h2>{t(group.titleKey as never)}</h2>
          <span className="ds-cfg-count">{items.length}</span>
        </div>
        <p className="ds-cfg-hint">{t(group.hintKey as never)}</p>
      </header>
      <div className="ds-cfg-table ds-cfg-table--tools" role="table" aria-label={t(group.titleKey as never)}>
        <div className="ds-cfg-table__head" role="row">
          <span role="columnheader">{t('settings.tools.col.name')}</span>
          <span role="columnheader">{t('settings.tools.col.meta')}</span>
          <span role="columnheader">{t('settings.tools.col.key')}</span>
          <span role="columnheader">{t('settings.tools.col.status')}</span>
          <span role="columnheader">{t('settings.tools.col.actions')}</span>
        </div>
        {items.map((item) => (
          <ToolRow key={item.id} item={item} {...handlers} />
        ))}
      </div>
    </section>
  )
}

export function ToolsTab(): JSX.Element {
  const t = useT()
  const [catalog, setCatalog] = useState<SecretCatalogItem[]>([])
  const [status, setStatus] = useState<Record<string, SecretStatusItem>>({})
  const [drafts, setDrafts] = useState<Record<string, string>>({})
  const [busy, setBusy] = useState('')
  const [probe, setProbe] = useState<Record<string, string>>({})
  const [error, setError] = useState<UiError | null>(null)

  const load = useCallback(async () => {
    try {
      const [items, states] = await Promise.all([fetchSecretCatalog(), fetchSecrets()])
      setCatalog(items.filter((item) => item.category !== 'model'))
      setStatus(Object.fromEntries(states.map((item) => [item.id, item])))
      setError(null)
    } catch (exc) {
      setError(toUiError(exc))
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  async function onSave(id: string): Promise<void> {
    const value = (drafts[id] ?? '').trim()
    if (!value) return
    setBusy(id)
    try {
      await saveSecret(id, value)
      setDrafts((prev) => ({ ...prev, [id]: '' }))
      setProbe((prev) => {
        const next = { ...prev }
        delete next[id]
        return next
      })
      await load()
    } catch (exc) {
      setError(toUiError(exc))
    } finally {
      setBusy('')
    }
  }

  async function onTest(id: string): Promise<void> {
    setBusy(id)
    try {
      const result = await testSecret(id)
      const label = result.ok
        ? `${result.latency_ms ?? 0}ms`
        : result.message || t('settings.tools.test.failed')
      setProbe((prev) => ({ ...prev, [id]: label }))
    } catch (exc) {
      setError(toUiError(exc))
    } finally {
      setBusy('')
    }
  }

  const handlers: ToolHandlers = {
    status,
    drafts,
    busy,
    probe,
    onDraft: (id, value) => setDrafts((prev) => ({ ...prev, [id]: value })),
    onSave: (id) => void onSave(id),
    onTest: (id) => void onTest(id),
  }

  return (
    <div className="ds-cfg-page ds-cfg-page--tools" data-pane="tools">
      <div className="ds-cfg-toolrow">
        <div className="ds-cfg-toolrow__title">
          <h2>{t('settings.tools.title')}</h2>
          <span className="ds-cfg-count">{catalog.length}</span>
          <span className="ds-cfg-hint">{t('settings.tools.hint')}</span>
        </div>
      </div>

      <ErrorBanner error={error} />

      {catalog.length === 0 ? <p className="ds-cfg-empty">{t('settings.tools.empty')}</p> : null}

      {TOOL_GROUPS.map((group) => (
        <ToolGroupSection key={group.id} group={group} items={groupTools(catalog, group.id)} {...handlers} />
      ))}
    </div>
  )
}
