/**
 * 配置中心 · 工具与密钥（od-09）。
 *
 * 语言与模型页一致：顶部工具行 + 每组一张 section 卡片（标题 / 计数 / 一句说明），
 * 卡内是同一套行网格（图标 / 名称 / 协议徽章 · 能力徽章 / Key / 状态 / 操作）。
 * 界面只出现翻译后的枚举文案（Bearer 头、自定义头…），原始 test_kind 只留在 data-* 上。
 *
 * 验证纪律：没有可验证端点的服务不渲染「测试」按钮（也不摆灰按钮）；保存成功后自动
 * 真发一次校验请求，状态列显示真实结果（可用 · 延时 / 密钥无效 / 网络失败）并给出下一步。
 */

import { useCallback, useEffect, useState } from 'react'
import type { JSX } from 'react'
import { useT } from '@/i18n'
import { fetchSecretCatalog, fetchSecrets, saveSecret, testSecret } from './settingsApi'
import type { SecretCatalogItem, SecretStatusItem, SecretTestResult } from './settingsApi'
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

/** 能力 chip 的展示文案；未知值返回 null（界面不打印原始枚举）。 */
export function toolCapabilityLabelKey(capability: string): string | null {
  switch (capability) {
    case 'search':
      return 'settings.tools.capability.search'
    case 'extract':
      return 'settings.tools.capability.extract'
    case 'image':
      return 'settings.tools.capability.image'
    case 'subscription':
      return 'settings.tools.capability.subscription'
    default:
      return null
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

/**
 * 没有自带同名图的 id 复用 assets/providers 里已有的同品牌图标（文件名 = 后端 catalog id）；
 * 仍没有就交给 monogram。这里只写「工具 id → 品牌 id」，同品牌内的入口别名（codex→openai 等）
 * 由 catalog 生成的 PROVIDER_LOGO_ALIAS 处理，前端不再重复一份。
 */
const TOOL_LOGO_ID: Record<string, string> = {
  'openai-image': 'openai',
  'gemini-image': 'gemini',
  'google-image-sub': 'gemini',
  'codex-image': 'openai',
  'hermes-image': 'nous',
}

export function toolLogoId(item: SecretCatalogItem): string {
  return TOOL_LOGO_ID[item.id] ?? item.id
}

/** 状态列的一次真实校验结果（不含密钥，只含结论与延时）。 */
export type ToolProbeState =
  | 'pending'
  | 'ok'
  | 'invalid'
  | 'network'
  | 'busy'
  | 'upstream'
  | 'unsupported'

export interface ToolProbeResult {
  state: ToolProbeState
  latencyMs?: number
  message?: string
}

/** 把后端真实探测结果收敛成界面能直说的四种结论 + 其它兜底。 */
export function classifyTestResult(result: SecretTestResult): ToolProbeResult {
  if (!result.supported || result.error_code === 'UNSUPPORTED') {
    return { state: 'unsupported', message: result.message }
  }
  if (result.ok) {
    return { state: 'ok', latencyMs: result.latency_ms }
  }
  const code = result.error_code ?? ''
  if (code === 'MISSING_KEY' || code === 'AUTH_FAILED' || code === 'FORBIDDEN') {
    return { state: 'invalid', message: result.message }
  }
  if (code === 'TIMEOUT' || code === 'NETWORK_ERROR') {
    return { state: 'network', message: result.message }
  }
  if (code === 'RATE_LIMITED') {
    return { state: 'busy', message: result.message }
  }
  return { state: 'upstream', message: result.message }
}

export interface SaveVerifyIO {
  save?: (id: string, value: string) => Promise<void>
  test?: (id: string) => Promise<SecretTestResult>
  /** 写入成功后、发起校验前的收尾（界面用来刷新已配置状态）。 */
  onSaved?: () => void | Promise<void>
}

/**
 * 保存 → 自动验证。没有可验证端点的服务只保存、不发请求；
 * 保存失败直接抛出，绝不继续“验证”一个没写进去的 Key。
 */
export async function saveAndVerify(
  id: string,
  value: string,
  supported: boolean,
  io: SaveVerifyIO = {}
): Promise<ToolProbeResult | null> {
  const save = io.save ?? saveSecret
  const test = io.test ?? testSecret
  await save(id, value)
  if (io.onSaved) {
    await io.onSaved()
  }
  if (!supported) {
    return null
  }
  return classifyTestResult(await test(id))
}

/** 「全部重新检查」的目标：有可验证端点且已配置的条目（顺序即目录顺序）。 */
export function recheckTargets(
  items: readonly SecretCatalogItem[],
  status: Record<string, SecretStatusItem>
): string[] {
  return items
    .filter((item) => item.supported && Boolean(status[item.id]?.configured))
    .map((item) => item.id)
}

export interface ToolHandlers {
  status: Record<string, SecretStatusItem>
  drafts: Record<string, string>
  busy: string
  saving: string
  probe: Record<string, ToolProbeResult>
  onDraft: (id: string, value: string) => void
  onSave: (id: string) => void
  onTest: (id: string) => void
}

export interface ToolRowProps extends ToolHandlers {
  item: SecretCatalogItem
}

interface ProbeView {
  tone: 'ok' | 'fail' | 'warn' | 'idle'
  label: string
  hint: string
}

function probeView(result: ToolProbeResult, t: ReturnType<typeof useT>): ProbeView {
  switch (result.state) {
    case 'ok':
      return {
        tone: 'ok',
        label: t('settings.tools.verify.ok', { ms: result.latencyMs ?? 0 }),
        hint: '',
      }
    case 'invalid':
      return {
        tone: 'fail',
        label: t('settings.tools.verify.invalid'),
        hint: t('settings.tools.verify.invalid.hint'),
      }
    case 'network':
      return {
        tone: 'fail',
        label: t('settings.tools.verify.network'),
        hint: t('settings.tools.verify.network.hint'),
      }
    case 'busy':
      return {
        tone: 'warn',
        label: t('settings.tools.verify.busy'),
        hint: t('settings.tools.verify.busy.hint'),
      }
    case 'upstream':
      return {
        tone: 'fail',
        label: t('settings.tools.verify.upstream'),
        hint: t('settings.tools.verify.upstream.hint'),
      }
    case 'unsupported':
      return { tone: 'idle', label: t('settings.tools.verify.unsupported'), hint: '' }
    case 'pending':
      return { tone: 'idle', label: t('settings.tools.verify.pending'), hint: '' }
  }
}

/** 一行工具：图标 / 名称 / 协议徽章 · 能力徽章 · Key · 状态 · 操作。 */
export function ToolRow({
  item,
  status,
  drafts,
  busy,
  saving,
  probe,
  onDraft,
  onSave,
  onTest,
}: ToolRowProps): JSX.Element {
  const t = useT()
  const state = status[item.id]
  const takesKey = item.via === 'api_key'
  const configured = takesKey && Boolean(state?.configured)
  const evidence = takesKey ? (configured ? (state?.masked ?? '') : '') : ''
  const kindLabel = t(toolKindLabelKey(item.test_kind) as never)
  const baseLabel = takesKey
    ? configured
      ? t('settings.tools.state.configured')
      : t('settings.tools.state.empty')
    : t('settings.tools.state.subscription')
  const draft = drafts[item.id] ?? ''
  const rowBusy = busy === item.id
  const rowSaving = saving === item.id
  const logoSrc = toolLogoSrc(item.id)
  const verification = probe[item.id]
  const view = verification ? probeView(verification, t) : null

  return (
    <article
      className="ds-cfg-table__row"
      role="row"
      data-tool-row
      data-tool-id={item.id}
      data-tool-via={item.via}
      data-tool-kind={item.test_kind}
      data-tool-state={configured ? 'configured' : 'empty'}
      data-tool-verify={verification?.state}
      data-tool-caps={item.capabilities.join(',')}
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
      </div>

      <div className="ds-cfg-table__id" role="cell" data-tool-cap-cell>
        {item.capabilities.length === 0 ? (
          <span className="ds-cfg-field__v is-muted">—</span>
        ) : (
          item.capabilities.map((capability) => {
            const labelKey = toolCapabilityLabelKey(capability)
            if (labelKey === null) return null
            return (
              <span key={capability} className="ds-cfg-chip" data-tool-capability={capability}>
                {t(labelKey as never)}
              </span>
            )
          })
        )}
      </div>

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
        {view ? (
          <>
            <span className={`ds-cfg-status ds-cfg-status--${view.tone}`}>{view.label}</span>
            {view.hint ? <span className="ds-cfg-field__v is-muted">{view.hint}</span> : null}
          </>
        ) : (
          <span className="ds-cfg-status ds-cfg-status--idle">
            {baseLabel}
            {evidence ? ` · ${evidence}` : ''}
          </span>
        )}
      </div>

      <div className="ds-cfg-table__acts" role="cell">
        {takesKey ? (
          <button
            type="button"
            className="ds-cfg-btn ds-cfg-btn--primary"
            disabled={rowSaving || rowBusy || draft.trim() === ''}
            data-tool-save
            onClick={() => onSave(item.id)}
          >
            {rowSaving ? t('settings.tools.save.verifying') : t('settings.tools.save')}
          </button>
        ) : null}
        {item.supported ? (
          <button
            type="button"
            className="ds-cfg-btn"
            disabled={rowBusy || rowSaving || !configured}
            data-tool-test
            onClick={() => onTest(item.id)}
          >
            {t('settings.tools.test')}
          </button>
        ) : null}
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
          <span role="columnheader">{t('settings.tools.col.capability')}</span>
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
  const [saving, setSaving] = useState('')
  const [rechecking, setRechecking] = useState(false)
  const [probe, setProbe] = useState<Record<string, ToolProbeResult>>({})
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

  function setVerification(id: string, result: ToolProbeResult | null): void {
    setProbe((prev) => {
      const next = { ...prev }
      if (result === null) {
        delete next[id]
      } else {
        next[id] = result
      }
      return next
    })
  }

  async function onSave(id: string): Promise<void> {
    const value = (drafts[id] ?? '').trim()
    if (!value) return
    const item = catalog.find((entry) => entry.id === id)
    setSaving(id)
    setVerification(id, { state: 'pending' })
    try {
      const result = await saveAndVerify(id, value, Boolean(item?.supported), { onSaved: load })
      setDrafts((prev) => ({ ...prev, [id]: '' }))
      setVerification(id, result)
    } catch (exc) {
      setVerification(id, null)
      setError(toUiError(exc))
    } finally {
      setSaving('')
    }
  }

  async function runTest(id: string): Promise<void> {
    setBusy(id)
    setVerification(id, { state: 'pending' })
    try {
      const result = await testSecret(id)
      setVerification(id, classifyTestResult(result))
    } catch (exc) {
      setVerification(id, { state: 'network' })
      setError(toUiError(exc))
    } finally {
      setBusy('')
    }
  }

  async function onRecheckAll(): Promise<void> {
    const targets = recheckTargets(catalog, status)
    if (rechecking || targets.length === 0) return
    setRechecking(true)
    try {
      // 串行执行：一次只打一个服务，避免同时打满网络与限流。
      for (const id of targets) {
        await runTest(id)
      }
    } finally {
      setRechecking(false)
    }
  }

  const handlers: ToolHandlers = {
    status,
    drafts,
    busy,
    saving,
    probe,
    onDraft: (id, value) => setDrafts((prev) => ({ ...prev, [id]: value })),
    onSave: (id) => void onSave(id),
    onTest: (id) => void runTest(id),
  }

  const targetCount = recheckTargets(catalog, status).length

  return (
    <div className="ds-cfg-page ds-cfg-page--tools" data-pane="tools">
      <div className="ds-cfg-toolrow">
        <div className="ds-cfg-toolrow__title">
          <h2>{t('settings.tools.title')}</h2>
          <span className="ds-cfg-count">{catalog.length}</span>
          <span className="ds-cfg-hint">{t('settings.tools.hint')}</span>
        </div>
        <div className="ds-cfg-toolrow__acts">
          <button
            type="button"
            className="ds-cfg-btn"
            disabled={rechecking || targetCount === 0}
            data-tool-recheck-all
            onClick={() => void onRecheckAll()}
          >
            {rechecking
              ? t('settings.tools.recheck.running')
              : t('settings.tools.recheck.all')}
          </button>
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
