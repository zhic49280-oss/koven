/**
 * 引擎宿主：把「本地 sidecar / 远程 koven serve」收敛成一个可重启的运行时。
 *
 * 生命周期：
 * - `start()`    启动时读 `<userData>/engine.json` 并应用；
 * - `save()`     写盘 → 停掉旧引擎 → 应用新配置（设置页「保存并重连」）；
 * - `stop()`     只停本地 sidecar；远程模式没有子进程要管；
 * - `getRuntime()` 供 `ds:runtime` 使用（token 只出现在这里，不写日志）。
 *
 * 远程不可达时**不伪造**运行时：runtime 为 null，status.error 带可读原因，
 * 渲染层的 REST 客户端会直接把该原因抛给调用方。
 *
 * 本模块不 import electron，主进程只在 main.ts 里注入 `startSidecar`。
 */

import { engineConfigProblem, probeEngine, probeOutcome } from '../shared/engine'
import type {
  EngineApplyResult,
  EngineConfig,
  EngineConfigProblem,
  EngineMode,
  EngineStatus,
  EngineTestResult,
} from '../shared/engine'
import { readEngineConfig, writeEngineConfig } from './engine_config'
import { SidecarConfigError } from './sidecar'
import type { SidecarEngineSource, SidecarHandle } from './sidecar'

export interface EngineRuntime {
  baseUrl: string
  token: string
  mode: EngineMode
}

/**
 * EngineStatus 的本地扩展：`source` 记录本地引擎实际用的是哪一种可执行文件。
 *
 * 为什么不改 `shared/engine.ts`：渲染层共用那份 `EngineStatus`，新增可选字段属于
 * 结构兼容的扩展，先由主进程这一侧落地，UI 想展示时再按需读取。
 */
export type EngineStatusWithSource = EngineStatus & {
  /** 本地引擎解析来源（env / path / user-cli / bundled / development）；远程或未启动为 null。 */
  source?: SidecarEngineSource | null
}

export interface EngineHostOptions {
  configPath: string
  /** 本地模式的实际派生函数（main.ts 注入 startSidecar）。 */
  startSidecar: () => Promise<SidecarHandle>
  /** 测试注入点；默认走 shared/engine 的真实 fetch 探测。 */
  probe?: (input: { url: string; token: string }) => Promise<EngineTestResult>
  /** 诊断日志（绝不包含 token）。 */
  log?: (message: string) => void
}

const PROBLEM_MESSAGES: Record<EngineConfigProblem, string> = {
  url_required: 'remote engine url is empty',
  url_invalid: 'remote engine url must be a full http(s) URL without credentials',
  token_required: 'remote engine token is empty',
}

const PROBLEM_CODES: Record<EngineConfigProblem, string> = {
  url_required: 'ENGINE_URL_REQUIRED',
  url_invalid: 'ENGINE_URL_INVALID',
  token_required: 'ENGINE_TOKEN_REQUIRED',
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
}

export class EngineHost {
  private readonly options: EngineHostOptions
  private config: EngineConfig
  private status: EngineStatusWithSource
  private runtime: EngineRuntime | null = null
  private handle: SidecarHandle | null = null

  constructor(options: EngineHostOptions) {
    this.options = options
    this.config = { mode: 'local', url: '', token: '' }
    this.status = {
      mode: 'local',
      connected: false,
      baseUrl: '',
      error: 'engine not started',
      errorCode: 'ENGINE_NOT_STARTED',
      source: null,
    }
  }

  getConfig(): EngineConfig {
    return { ...this.config }
  }

  getStatus(): EngineStatus {
    return { ...this.status }
  }

  /** 当前可用的运行时；远程不可达 / sidecar 启动失败时为 null。 */
  getRuntime(): EngineRuntime | null {
    return this.runtime === null ? null : { ...this.runtime }
  }

  /** 仅本地模式有子进程；退出逻辑据此决定是否需要拦截 before-quit。 */
  hasSidecar(): boolean {
    return this.handle !== null
  }

  /** 冒烟/诊断用：本地 sidecar 句柄（远程模式恒为 null）。 */
  getHandle(): SidecarHandle | null {
    return this.handle
  }

  /** 启动时调用：读盘 + 应用。 */
  async start(): Promise<EngineStatus> {
    this.config = readEngineConfig(this.options.configPath)
    return this.apply(this.config)
  }

  /** 设置页保存：先落盘，再立即重连；返回真实生效状态。 */
  async save(input: unknown): Promise<EngineApplyResult> {
    const config = writeEngineConfig(this.options.configPath, input)
    const status = await this.apply(config)
    return { config: { ...config }, status }
  }

  /** 重新读盘并应用（外部改过 engine.json 时用；当前 UI 保存即重连，暂不单独暴露）。 */
  async reload(): Promise<EngineStatus> {
    this.config = readEngineConfig(this.options.configPath)
    return this.apply(this.config)
  }

  async stop(): Promise<void> {
    const active = this.handle
    this.handle = null
    this.runtime = null
    if (active !== null) {
      await active.stop()
    }
  }

  private fail(mode: EngineMode, errorCode: string, error: string): EngineStatus {
    this.runtime = null
    this.status = { mode, connected: false, baseUrl: '', error, errorCode, source: null }
    return this.status
  }

  private async apply(config: EngineConfig): Promise<EngineStatus> {
    await this.stop()
    this.config = { ...config }
    this.status = {
      mode: config.mode,
      connected: false,
      baseUrl: '',
      error: null,
      errorCode: null,
      source: null,
    }

    if (config.mode === 'remote') {
      const problem = engineConfigProblem(config)
      if (problem !== null) {
        return this.fail('remote', PROBLEM_CODES[problem], PROBLEM_MESSAGES[problem])
      }
      const probe = this.options.probe ?? ((input) => probeEngine(input))
      const result = await probe({ url: config.url, token: config.token })
      const outcome = probeOutcome(result)
      if (outcome === 'unauthorized') {
        // 服务活着、令牌不对：这条要单独归类，别让用户去查网络/端口。
        this.options.log?.(`remote engine unauthorized: HTTP ${result.status ?? 'unknown'}`)
        return this.fail(
          'remote',
          'ENGINE_UNAUTHORIZED',
          '远程服务可达，但访问令牌无效或缺失（HTTP 401/403）。请核对引擎设置里的访问令牌。'
        )
      }
      if (outcome !== 'ok') {
        this.options.log?.(`remote engine unreachable: ${result.message}`)
        return this.fail('remote', 'ENGINE_UNREACHABLE', `连不上远程服务：${result.message}`)
      }
      this.runtime = { baseUrl: config.url, token: config.token, mode: 'remote' }
      this.status = {
        mode: 'remote',
        connected: true,
        baseUrl: config.url,
        error: null,
        errorCode: null,
        source: null,
      }
      this.options.log?.(`remote engine ready at ${config.url}`)
      return this.status
    }

    try {
      const handle = await this.options.startSidecar()
      this.handle = handle
      const source = handle.source ?? null
      this.runtime = { baseUrl: handle.baseUrl, token: handle.token, mode: 'local' }
      this.status = {
        mode: 'local',
        connected: true,
        baseUrl: handle.baseUrl,
        error: null,
        errorCode: null,
        source,
      }
      this.options.log?.(`local engine ready (source=${source ?? 'unknown'})`)
    } catch (error) {
      const message = errorMessage(error)
      this.options.log?.(`local engine failed: ${message}`)
      // 缺 CLI 时把可复制的安装指引透传给渲染层；其余失败仍是 ENGINE_START_FAILED。
      const errorCode =
        error instanceof SidecarConfigError && error.errorCode !== ''
          ? error.errorCode
          : 'ENGINE_START_FAILED'
      return this.fail('local', errorCode, message)
    }
    return this.status
  }
}
