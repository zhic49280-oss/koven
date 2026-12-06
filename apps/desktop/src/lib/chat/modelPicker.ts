/**
 * S11 模型选择器的**纯逻辑**（`docs/ui-redesign/koven-workspace.html` §模型选择，
 * `docs/ui-redesign/handoff.md` §8.1）。
 *
 * 数据只有一份来源：`GET /providers` 的 `ProviderSummary[]`。
 * 这里不读网络、不碰 React，只回答四个问题：
 *
 * 1. 哪些来源进列表（`enabled=true`，`supported=false` 的来源后端根本不下发）；
 * 2. 按什么分组（`credential_kind`：订阅登录 / 官方 CLI / API Key）；
 * 3. 搜索命中谁（模型名 **或** 来源名，大小写不敏感）；
 * 4. 键盘 ↑↓ / ⏎ 怎么走（在“扁平后的可见行”上循环）。
 *
 * 窗口不在本模块：它要打 `GET /models/meta`，由组件异步取，取不到就写「未知」。
 */

import type { MessageKey } from '@/i18n/types'
import type { ProviderSummary } from '@/api/chat'

/** 三种凭据入口；`other` 只用于后端出现未登记取值时的兜底展示。 */
export type ModelKind = 'subscription' | 'cli' | 'api_key' | 'other'

/** 一条可选项：一个来源下的一个模型。 */
export interface ModelOption {
  providerId: string
  providerName: string
  model: string
  kind: ModelKind
}

/** 一个来源分组（同一个 provider 可以出现两次：订阅 + Key，去重键是 id + kind）。 */
export interface ModelGroup {
  key: string
  providerId: string
  providerName: string
  kind: ModelKind
  /** 分组标题右侧的小标签：订阅登录 / 官方 CLI / API Key。 */
  kindKey: MessageKey
  /** 来源状态：「已授权」「已读取」「HTTP 200」「未测试」……（`stateCode` 只给 HTTP 用）。 */
  stateKey: MessageKey
  stateCode: string
  models: ModelOption[]
}

/** 稳定键：来源 id + 模型名（同一个模型名在不同来源下是两条）。 */
export function modelKey(option: { providerId: string; model: string }): string {
  return `${option.providerId}\u0000${option.model}`
}

/** 后端 `credential_kind` → 三种入口；缺失/空串按 `api_key`（与后端归一化一致）。 */
export function modelKind(credentialKind: string | undefined): ModelKind {
  switch ((credentialKind ?? '').trim().toLowerCase()) {
    case '':
      return 'api_key'
    case 'oauth_device':
      return 'subscription'
    case 'oauth_cli_import':
      return 'cli'
    case 'api_key':
      return 'api_key'
    default:
      return 'other'
  }
}

const KIND_KEYS: Record<ModelKind, MessageKey> = {
  subscription: 'settings.v2.account.kind.sub',
  cli: 'settings.v2.account.kind.cli',
  api_key: 'settings.v2.account.kind.key',
  other: 'settings.v2.account.kind.key',
}

/** 分组顺序：订阅 → 官方 CLI → API Key；同组按 `/providers` 返回顺序。 */
const KIND_RANK: Record<ModelKind, number> = {
  subscription: 0,
  cli: 1,
  api_key: 2,
  other: 3,
}

export function kindLabelKey(kind: ModelKind): MessageKey {
  return KIND_KEYS[kind]
}

/**
 * 来源状态文案。`last_test` 只信真值：没有记录就是「未测试」，不假装成功。
 * 订阅 / CLI 没有 HTTP 状态码，按凭据是否在库里说「已授权 / 已读取」。
 */
export function providerState(provider: ProviderSummary): { key: MessageKey; code: string } {
  const kind = modelKind(provider.credential_kind)
  if (kind === 'subscription') {
    return { key: provider.has_key === true ? 'composer.model.state.sub' : 'composer.model.state.missing', code: '' }
  }
  if (kind === 'cli') {
    return { key: provider.has_key === true ? 'composer.model.state.cli' : 'composer.model.state.missing', code: '' }
  }
  if (provider.last_test?.ok === true) {
    return { key: 'composer.model.state.http', code: provider.last_test.code }
  }
  return { key: 'composer.model.state.untested', code: '' }
}

function matches(provider: ProviderSummary, model: string, query: string): boolean {
  if (query === '') {
    return true
  }
  return (
    model.toLowerCase().includes(query) ||
    provider.name.toLowerCase().includes(query) ||
    provider.id.toLowerCase().includes(query)
  )
}

/**
 * 组内顺序：当前选中 → 最近使用 → 其余保持来源顺序。
 * 不按字母排：用户找的是「我上次用的那个」（handoff §8.1 规则 4）。
 */
function orderModels(models: string[], selected: string | null, recent: readonly string[]): string[] {
  const recentRank = new Map<string, number>()
  recent.forEach((model, index) => {
    if (!recentRank.has(model)) {
      recentRank.set(model, index)
    }
  })
  return models
    .map((model, index) => ({ model, index }))
    .sort((left, right) => {
      if (left.model === selected && right.model !== selected) {
        return -1
      }
      if (right.model === selected && left.model !== selected) {
        return 1
      }
      const leftRecent = recentRank.get(left.model) ?? Number.MAX_SAFE_INTEGER
      const rightRecent = recentRank.get(right.model) ?? Number.MAX_SAFE_INTEGER
      if (leftRecent !== rightRecent) {
        return leftRecent - rightRecent
      }
      return left.index - right.index
    })
    .map((entry) => entry.model)
}

export interface BuildModelGroupsInput {
  providers: readonly ProviderSummary[]
  /** 已输入的关键词；空串 = 全量。 */
  query: string
  /** 当前选中的模型名（同一个名字只在对应来源下排第一）。 */
  selected?: { providerId: string; model: string } | null
  /** 最近使用过的模型名，最近的在前。 */
  recent?: readonly string[]
}

/**
 * 列表内容。**只列 `enabled=true` 的来源**；搜索结果为空时返回空数组，
 * 由组件渲染「没有匹配的模型」。
 */
export function buildModelGroups({
  providers,
  query,
  selected = null,
  recent = [],
}: BuildModelGroupsInput): ModelGroup[] {
  const needle = query.trim().toLowerCase()
  const groups: ModelGroup[] = []
  for (const provider of providers) {
    if (!provider.enabled) {
      continue
    }
    const kind = modelKind(provider.credential_kind)
    const models = orderModels(
      provider.models.filter((model) => matches(provider, model, needle)),
      selected !== null && selected.providerId === provider.id ? selected.model : null,
      recent
    )
    if (models.length === 0) {
      continue
    }
    const state = providerState(provider)
    groups.push({
      key: `${provider.id}\u0000${kind}`,
      providerId: provider.id,
      providerName: provider.name,
      kind,
      kindKey: kindLabelKey(kind),
      stateKey: state.key,
      stateCode: state.code,
      models: models.map((model) => ({
        providerId: provider.id,
        providerName: provider.name,
        model,
        kind,
      })),
    })
  }
  // 稳定排序：同业入口聚合，组内顺序不变。
  return groups
    .map((group, index) => ({ group, index }))
    .sort((left, right) => {
      const byKind = KIND_RANK[left.group.kind] - KIND_RANK[right.group.kind]
      return byKind !== 0 ? byKind : left.index - right.index
    })
    .map((entry) => entry.group)
}

/** 键盘在「可见行」上走：跨分组、跳过标题。 */
export function flattenModels(groups: readonly ModelGroup[]): ModelOption[] {
  return groups.flatMap((group) => group.models)
}

/** ↑↓ 环绕移动；空列表返回 0。 */
export function moveModelIndex(index: number, delta: number, length: number): number {
  if (length <= 0) {
    return 0
  }
  const next = (index + delta) % length
  return next < 0 ? next + length : next
}

/** 首屏高亮行：选中的那条，没有就第一条。 */
export function initialModelIndex(options: readonly ModelOption[], selected: { providerId: string; model: string } | null): number {
  if (selected === null) {
    return 0
  }
  const index = options.findIndex(
    (option) => option.providerId === selected.providerId && option.model === selected.model
  )
  return index < 0 ? 0 : index
}
