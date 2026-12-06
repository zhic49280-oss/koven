/**
 * 设置页「引擎」的纯逻辑：草稿状态迁移、远程必填校验、桥调用包装。
 *
 * 组件只负责把这里的状态画出来；单测（vitest）直接覆盖 reducer / 校验 /
 * 桥调用，不依赖真实网络与 jsdom。
 */

import {
  engineConfigProblem,
  normalizeEngineConfig,
  normalizeEngineUrl,
} from '../../../shared/engine'
import type {
  EngineApplyResult,
  EngineConfig,
  EngineConfigProblem,
  EngineMode,
  EngineStatus,
  EngineTestResult,
} from '../../../shared/engine'

/** 渲染层实际用到的最小桥面（`window.ds` 结构兼容）。 */
export interface EngineBridge {
  getEngineConfig: () => Promise<EngineConfig>
  getEngineStatus: () => Promise<EngineStatus>
  saveEngineConfig: (config: EngineConfig) => Promise<EngineApplyResult>
  testEngineConnection: (input: { url: string; token: string }) => Promise<EngineTestResult>
}

export type EngineDraftAction =
  | { type: 'mode'; mode: EngineMode }
  | { type: 'url'; url: string }
  | { type: 'token'; token: string }

/**
 * 切换模式时**保留**已经填写的地址/token：用户切到本地再切回远程，
 * 不该丢掉刚粘贴的令牌。
 */
export function engineDraftReducer(state: EngineConfig, action: EngineDraftAction): EngineConfig {
  switch (action.type) {
    case 'mode':
      return { ...state, mode: action.mode }
    case 'url':
      return { ...state, url: action.url }
    case 'token':
      return { ...state, token: action.token }
    default:
      return state
  }
}

/** 远程模式的必填校验；本地模式永远合法。 */
export function engineDraftProblem(config: EngineConfig): EngineConfigProblem | null {
  return engineConfigProblem(config)
}

/**
 * 测试连接：先做本地校验（非法输入不发请求），地址按服务根地址规整后再交给主进程。
 * 校验失败时返回一个 ok=false 的结果，message 是稳定 code。
 */
export async function testEngineDraft(
  bridge: EngineBridge,
  config: EngineConfig
): Promise<EngineTestResult> {
  const problem = engineDraftProblem(config)
  if (problem !== null) {
    return { ok: false, status: null, latencyMs: 0, message: problem }
  }
  return bridge.testEngineConnection({
    url: normalizeEngineUrl(config.url),
    token: config.token.trim(),
  })
}

/** 保存：本地校验失败直接抛 code；否则交给主进程落盘并立即重连。 */
export async function saveEngineDraft(
  bridge: EngineBridge,
  config: EngineConfig
): Promise<EngineApplyResult> {
  const problem = engineDraftProblem(config)
  if (problem !== null) {
    throw new Error(problem)
  }
  return bridge.saveEngineConfig(normalizeEngineConfig(config))
}
