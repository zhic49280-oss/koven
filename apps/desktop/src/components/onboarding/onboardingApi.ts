/**
 * 首次启动引导的只读探测（P4-04 / OD-06）：
 * `GET /api/v1/providers` 只取展示所需字段，未配置任何 Provider 时引导步骤 2 点亮。
 *
 * 不触碰 Key：后端只回 `has_key`，本文件也只在 UI 显示「已配置/未配置」。
 */

import { getJson } from '@/api/client'

export interface ProviderSummary {
  id: string
  name: string
  type: string
  default_model: string
  has_key: boolean
}

export type GetJson = <T>(path: string, signal?: AbortSignal) => Promise<T>

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/** 只做字段收窄；后端响应异常时宁可少显示，也不造假 Provider。 */
export function toProviderSummaries(payload: unknown): ProviderSummary[] {
  if (!Array.isArray(payload)) {
    return []
  }
  const summaries: ProviderSummary[] = []
  for (const row of payload) {
    if (!isRecord(row) || typeof row.id !== 'string') {
      continue
    }
    summaries.push({
      id: row.id,
      name: typeof row.name === 'string' ? row.name : row.id,
      type: typeof row.type === 'string' ? row.type : 'openai',
      default_model: typeof row.default_model === 'string' ? row.default_model : '',
      has_key: row.has_key === true,
    })
  }
  return summaries
}

export async function listProviders(
  get: GetJson = getJson,
  signal?: AbortSignal
): Promise<ProviderSummary[]> {
  const payload = await get<unknown>('/providers', signal)
  return toProviderSummaries(payload)
}
