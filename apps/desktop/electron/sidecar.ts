/**
 * Electron 主进程 → 本地引擎托管（P1-02；CLI 拆分后本地引擎优先用 koven CLI）。
 *
 * 本地引擎有两种可执行形态，宿主对上层完全一致（都是 stdio READY 握手）：
 *
 * - **CLI**：`KOVEN_CLI` → PATH 上的 `koven` → `<LOCALAPPDATA>/Koven/cli/Scripts/koven.exe`，
 *   派生时追加 `serve --stdio-handshake`（见 ``CLI_SERVE_ARGS``）；
 * - **bundled sidecar**：过渡期仍支持随包 `<resources>/sidecar/sidecar.exe`。
 *
 * 都找不到时抛 ``SidecarConfigError('ENGINE_CLI_MISSING')``，由 ``main.ts`` 触发
 * ``autoInstallCli()`` 自动安装，绝不伪造「已连接」。
 *
 * 安全边界（05 P1-02 / 01 §4.7）：
 *
 * 1. 每次 ``startSidecar()`` 用 ``crypto.randomBytes(32)`` 生成 32 字节随机 token
 *    （hex 64 字符），只存在内存里；token 只经 **stdin** 传给 Python，
 *    **不写盘、不进日志、不出现在命令行参数或环境变量中**。
 * 2. 派生 Python 时 ``windowsHide: true`` + 三根管道，写入单行握手 JSON 后
 *    **保持 stdin 打开**——Python 侧以 stdin EOF 作为优雅停机信号。
 * 3. 从 stdout 解析首行 ``READY {"port": <n>, "pid": <n>}`` 后返回
 *    ``{ baseUrl, token, pid, stop() }``；其余 stdout 行一律忽略。
 * 4. stderr 进入最近 200 行环形缓冲；非 0 退出写 ``logs/sidecar-crash.log``
 *    （所有行先做 token 脱敏，纵深防御）。
 * 5. 崩溃自动重启：5 分钟窗口内前 3 次按 200ms / 1s / 2s 退避，第 4 次
 *    标记 ``crashed`` 并保留诊断，不再重启。
 * 6. ``stop()``：先关 stdin 让 Python 自行优雅退出，5s 未退则 Windows
 *    ``taskkill /T /F`` 强杀整棵进程树。
 *
 * 本模块不 import electron，保证可以在裸 Node（``node --test``）下跑真实子进程测试。
 */

import { spawn, spawnSync } from 'node:child_process'
import type { ChildProcess, ChildProcessWithoutNullStreams } from 'node:child_process'
import { randomBytes } from 'node:crypto'
import { appendFileSync, existsSync, mkdirSync, readdirSync, writeFileSync } from 'node:fs'
import { delimiter, dirname, join, resolve } from 'node:path'

/** 握手 token 的随机字节数（32B → 64 hex）。 */
export const TOKEN_BYTES = 32
/** stderr 环形缓冲保留的行数。 */
export const STDERR_RING_LIMIT = 200
/** 崩溃计数窗口：5 分钟。 */
export const RESTART_WINDOW_MS = 5 * 60 * 1000
/** 窗口内允许的重启次数；第 4 次崩溃即标记 crashed。 */
export const MAX_RESTARTS_IN_WINDOW = 3
/** 指数退避：200ms / 1s / 2s。 */
export const RESTART_BACKOFF_MS: readonly number[] = [200, 1000, 2000]
/** 关闭 stdin 后等待优雅退出的上限。 */
export const STOP_GRACE_MS = 5000
/** 从派生到 READY 的上限（Python 导入 FastAPI/uvicorn 正常 < 3s）。 */
export const READY_TIMEOUT_MS = 30_000
/** 崩溃诊断文件名（默认落在 <cwd>/logs 下）。 */
export const CRASH_LOG_NAME = 'sidecar-crash.log'

export type SidecarState = 'starting' | 'ready' | 'restarting' | 'crashed' | 'stopped'

export interface SidecarDiagnostics {
  state: SidecarState
  /** 本次进程的启动形态（bundled / development / cli）。 */
  mode: SidecarLaunchMode
  /** 本次生命周期内已完成的重启次数。 */
  restarts: number
  /** 5 分钟窗口内的崩溃时间戳（ms epoch）。 */
  crashes: number[]
  lastExitCode: number | null
  lastSignal: NodeJS.Signals | null
  /** 最近 200 行 stderr（已脱敏）。 */
  recentStderr: string[]
  /** 崩溃日志路径（可能尚未创建）。 */
  crashLogPath: string
}

export interface SidecarHandle {
  /** 本次会话唯一的随机 Bearer token（64 hex）。 */
  readonly token: string
  /** 当前 Sidecar 的 REST 根地址；restart 期间保持最近一次 READY 的值。 */
  readonly baseUrl: string
  /** 当前 Python 进程 pid；未派生成功时为 null。 */
  readonly pid: number | null
  readonly state: SidecarState
  /** 实际命中的本地引擎来源（测试注入的假句柄可不填）。 */
  readonly source?: SidecarEngineSource
  /** 当前子进程是否仍存活。 */
  isAlive(): boolean
  /** 优雅停机 → 超时强杀进程树；幂等。 */
  stop(): Promise<void>
  diagnostics(): SidecarDiagnostics
}

/** 运行形态：过渡期的随包 sidecar（bundled exe）、开发态（源码 + venv Python）或已装 CLI。 */
export type SidecarLaunchMode = 'bundled' | 'development' | 'cli'

/** 解析后的启动计划；`resolveSidecarLaunch()` 可脱离 Electron 单测。 */
export interface SidecarLaunch {
  mode: SidecarLaunchMode
  /** 实际 exec 的路径（开发态是 python.exe，打包态是 koven CLI 或过渡期的 sidecar.exe）。 */
  command: string
  /** 开发态是 `['-m', 'dev_swarm.server_main']`；CLI 是 `serve --stdio-handshake`；bundled 为空。 */
  args: string[]
  cwd: string
  repoRoot: string | null
  resourcesPath: string | null
  /** 可执行文件的解析来源（CLI 是否命中 PATH / 用户目录 / 随包 sidecar）。 */
  source: SidecarEngineSource
}

export interface SidecarOptions {
  /** 仓库根（含 backend/dev_swarm/server_main.py）；默认从 cwd/__dirname 向上发现。 */
  repoRoot?: string
  /** Python 解释器；默认 env DEVSWARM_PYTHON 或 backend/.venv/Scripts/python.exe。 */
  pythonPath?: string
  /** 传给 Python 的参数；默认 ['-m', 'dev_swarm.server_main']（测试注入假脚本时覆盖）。 */
  args?: string[]
  /** 是否运行在安装后的 Electron 包内；main.ts 传 `app.isPackaged`。 */
  packaged?: boolean
  /** Electron resources 根；默认 process.resourcesPath（仅安装态使用）。 */
  resourcesPath?: string
  /** 用户级数据根（CLI venv 在 <localAppData>/Koven/cli）；默认 env.LOCALAPPDATA。 */
  localAppData?: string | null
  /** 显式 bundled sidecar.exe（测试/运维覆盖，等价 DEVSWARM_SIDECAR_EXE）。 */
  bundledExe?: string
  /** 子进程工作目录；默认开发态 <repoRoot>/backend、安装态 <resources>/sidecar。 */
  cwd?: string
  /** 额外环境变量（默认继承 process.env；永不注入 token）。 */
  env?: NodeJS.ProcessEnv
  /** 崩溃日志目录；默认 <cwd>/logs。 */
  logDir?: string
  restartWindowMs?: number
  maxRestartsInWindow?: number
  backoffMs?: readonly number[]
  stopGraceMs?: number
  readyTimeoutMs?: number
}

/** 配置错误（找不到 CLI / Python / 仓库根）：启动前直接失败，不派生任何进程。 */
export class SidecarConfigError extends Error {
  /** 机器可读分类；EngineHost 原样透传给 EngineStatus.errorCode。 */
  readonly errorCode: string

  constructor(message: string, errorCode = 'ENGINE_CONFIG_INVALID') {
    super(message)
    this.name = 'SidecarConfigError'
    this.errorCode = errorCode
  }
}

/** 重启预算耗尽：携带诊断，便于上层弹窗/写日志。 */
export class SidecarCrashError extends Error {
  readonly diagnostics: SidecarDiagnostics

  constructor(message: string, diagnostics: SidecarDiagnostics) {
    super(message)
    this.name = 'SidecarCrashError'
    this.diagnostics = diagnostics
  }
}

interface ResolvedConfig {
  mode: SidecarLaunchMode
  command: string
  args: string[]
  cwd: string
  source: SidecarEngineSource
  env: NodeJS.ProcessEnv
  logDir: string
  crashLogPath: string
  restartWindowMs: number
  maxRestartsInWindow: number
  backoffMs: readonly number[]
  stopGraceMs: number
  readyTimeoutMs: number
}

interface Attempt {
  child: ChildProcessWithoutNullStreams
  settled: boolean
  ready: boolean
  readyTimer: NodeJS.Timeout | null
}

/**
 * 解析 Python 输出的 ``READY {"port": 12345, "pid": 678}`` 行。
 * 格式不合法返回 null，调用方继续等待（绝不猜测端口）。
 */
export function parseReadyLine(line: string): { port: number; pid: number } | null {
  const match = /^READY\s+(\{.*\})\s*$/.exec(line)
  if (!match) {
    return null
  }
  let payload: unknown
  try {
    payload = JSON.parse(match[1])
  } catch {
    return null
  }
  if (typeof payload !== 'object' || payload === null) {
    return null
  }
  const record = payload as Record<string, unknown>
  const port = record.port
  const pid = record.pid
  if (typeof port !== 'number' || !Number.isInteger(port) || port <= 0 || port > 65535) {
    return null
  }
  if (typeof pid !== 'number' || !Number.isInteger(pid) || pid <= 0) {
    return null
  }
  return { port, pid }
}

/** 生成 32 字节随机 token 的 hex 形态（64 字符）。 */
export function generateToken(): string {
  return randomBytes(TOKEN_BYTES).toString('hex')
}

function discoverRepoRoot(start: string): string | null {
  let dir = resolve(start)
  for (let depth = 0; depth < 8; depth += 1) {
    if (existsSync(join(dir, 'backend', 'dev_swarm', 'server_main.py'))) {
      return dir
    }
    const parent = dirname(dir)
    if (parent === dir) {
      break
    }
    dir = parent
  }
  return null
}

function defaultPythonPath(repoRoot: string): string {
  if (process.platform === 'win32') {
    return join(repoRoot, 'backend', '.venv', 'Scripts', 'python.exe')
  }
  return join(repoRoot, 'backend', '.venv', 'bin', 'python')
}

function processResourcesPath(): string | null {
  const value = (process as NodeJS.Process & { resourcesPath?: unknown }).resourcesPath
  return typeof value === 'string' && value.length > 0 ? value : null
}

/** Electron 安装态的 sidecar 固定布局：`<resources>/sidecar/sidecar.exe`。 */
export function bundledSidecarPath(resourcesPath: string, platform: NodeJS.Platform = process.platform): string {
  return join(resourcesPath, 'sidecar', platform === 'win32' ? 'sidecar.exe' : 'sidecar')
}

// ---------------------------------------------------------------------------
// 本地引擎解析：KOVEN_CLI → PATH 上的 koven → 用户目录 CLI → 随包 sidecar
// ---------------------------------------------------------------------------

/** 缺 CLI 时的机器可读错误码（EngineHost 透传，main.ts 据此触发自动安装）。 */
export const ENGINE_CLI_MISSING = 'ENGINE_CLI_MISSING'

/** 标准安装源（GitHub 私有仓库，走用户已有 SSH key；不含任何 token）。 */
export const CLI_GIT_SPEC =
  'git+ssh://git@github.com/zhic49280-oss/koven.git@main#subdirectory=backend'

/** 给用户复制的标准安装命令。 */
export const CLI_PIPX_INSTALL_COMMAND = `pipx install "${CLI_GIT_SPEC}"`

/** 桌面壳派生 CLI 引擎时追加的参数：`koven serve --stdio-handshake`。 */
export const CLI_SERVE_ARGS: readonly string[] = ['serve', '--stdio-handshake']

/** 自动安装全部失败后写出的提示文件名（落在 `<localAppData>/Koven/` 下）。 */
export const CLI_INSTALL_HINT_NAME = 'CLI-INSTALL.txt'

/** 本地引擎可执行文件的解析来源；`missing` 表示全部落空。 */
export type LocalEngineSource = 'env' | 'path' | 'user-cli' | 'bundled' | 'missing'

/** 启动计划的来源：开发态 `backend/.venv` 额外占一个 `development`。 */
export type SidecarEngineSource = LocalEngineSource | 'development'

export interface LocalEngineOptions {
  /** Electron resources 根；默认 process.resourcesPath。 */
  resourcesPath?: string | null
  /** 用户级数据根（Windows `%LOCALAPPDATA%`）；CLI venv 在 `<localAppData>/Koven/cli`。 */
  localAppData?: string | null
  env?: NodeJS.ProcessEnv
  platform?: NodeJS.Platform
}

export interface LocalEngineResolution {
  /** 解析到的可执行文件；`missing` 时为 null（绝不编造路径）。 */
  command: string | null
  source: LocalEngineSource
  /** 可读说明（不含 token），用于错误消息与诊断日志。 */
  detail: string
  /** `missing` 时给用户复制的安装命令；其余情况为 null。 */
  installCommand: string | null
}

/** 用户级 CLI venv 里的 koven 可执行文件（与 autoInstallCli 建 venv 的布局一致）。 */
export function userCliPath(localAppData: string, platform: NodeJS.Platform = process.platform): string {
  if (platform === 'win32') {
    return join(localAppData, 'Koven', 'cli', 'Scripts', 'koven.exe')
  }
  return join(localAppData, 'Koven', 'cli', 'bin', 'koven')
}

/** PATH 上 koven 的可能文件名：Windows 还会出现 `.cmd`/`.bat` shim。 */
function kovenCommandNames(platform: NodeJS.Platform): readonly string[] {
  return platform === 'win32' ? ['koven.exe', 'koven.cmd', 'koven.bat'] : ['koven']
}

function pipxCommandNames(platform: NodeJS.Platform): readonly string[] {
  return platform === 'win32' ? ['pipx.exe', 'pipx.cmd', 'pipx.bat'] : ['pipx']
}

/** 取 PATH（Windows 的键名可能是 `Path`/`PATH`，大小写不敏感）。 */
function envPathValue(env: NodeJS.ProcessEnv): string {
  for (const key of Object.keys(env)) {
    if (key.toLowerCase() !== 'path') {
      continue
    }
    const value = env[key]
    if (typeof value === 'string' && value.length > 0) {
      return value
    }
  }
  return ''
}

/**
 * 在 PATH 上按名字找可执行文件（纯路径探测，不执行任何东西）。
 * 逐段检查 `existsSync`，找到第一个命中即返回。
 */
export function findOnPath(
  names: readonly string[],
  env: NodeJS.ProcessEnv,
  platform: NodeJS.Platform = process.platform
): string | null {
  const raw = envPathValue(env)
  if (raw.length === 0) {
    return null
  }
  const separator = platform === 'win32' ? ';' : ':'
  for (const entry of raw.split(separator)) {
    const dir = entry.trim().replace(/^"(.*)"$/, '$1')
    if (dir.length === 0) {
      continue
    }
    for (const name of names) {
      const candidate = join(dir, name)
      if (existsSync(candidate)) {
        return candidate
      }
    }
  }
  return null
}

function firstNonEmpty(...values: readonly (string | null | undefined)[]): string | null {
  for (const value of values) {
    if (typeof value === 'string' && value.trim().length > 0) {
      return value.trim()
    }
  }
  return null
}

/**
 * 解析本地引擎可执行文件（**不猜**：只有真实存在的文件才会被返回）。
 *
 * 顺序（卡片 §3 规定，不要随意调整）：
 * 1. `KOVEN_CLI` 环境变量（显式覆盖，指向文件不存在时忽略并说明原因）；
 * 2. PATH 上的 `koven`（pipx / uv tool / 手工安装的 console script）；
 * 3. 用户目录 `<localAppData>/Koven/cli/Scripts/koven.exe`（CLI 自动安装建的 venv）；
 * 4. 过渡期：`<resources>/sidecar/sidecar.exe`（旧 bundled sidecar）；
 * 5. 都没有 → `missing`，带可复制的安装命令。
 */
export function resolveLocalEngine(options: LocalEngineOptions = {}): LocalEngineResolution {
  const env = options.env ?? process.env
  const platform = options.platform ?? process.platform
  const localAppData = firstNonEmpty(options.localAppData, env.LOCALAPPDATA)
  const resourcesPath = options.resourcesPath ?? processResourcesPath()
  const notes: string[] = []

  // 1) KOVEN_CLI：显式指定优先；指错了就忽略，但把原因写进 detail。
  const explicit = firstNonEmpty(env.KOVEN_CLI)
  if (explicit !== null) {
    if (existsSync(explicit)) {
      return {
        command: explicit,
        source: 'env',
        detail: `KOVEN_CLI=${explicit}`,
        installCommand: null
      }
    }
    notes.push(`KOVEN_CLI 指向的文件不存在（${explicit}），已忽略`)
  }

  // 2) PATH 上的 koven。
  const onPath = findOnPath(kovenCommandNames(platform), env, platform)
  if (onPath !== null) {
    return {
      command: onPath,
      source: 'path',
      detail: `PATH 上的 koven：${onPath}`,
      installCommand: null
    }
  }

  // 3) CLI 自动安装建的独立 venv（不依赖 PATH 是否已刷新）。
  if (localAppData !== null) {
    const userCli = userCliPath(localAppData, platform)
    if (existsSync(userCli)) {
      return {
        command: userCli,
        source: 'user-cli',
        detail: `用户目录 CLI：${userCli}`,
        installCommand: null
      }
    }
  } else {
    notes.push('未拿到 localAppData，跳过用户目录 CLI 探测')
  }

  // 4) 过渡期：随包 sidecar.exe 仍然可用（不删除旧分支）。
  if (resourcesPath !== null) {
    const bundled = bundledSidecarPath(resourcesPath, platform)
    if (existsSync(bundled)) {
      return {
        command: bundled,
        source: 'bundled',
        detail: `随包 sidecar：${bundled}`,
        installCommand: null
      }
    }
  }

  // 5) 全部落空：如实报告，并给出可复制的安装命令。
  return {
    command: null,
    source: 'missing',
    detail: ['找不到 koven CLI，也没有可用的随包 sidecar', ...notes].join('；'),
    installCommand: CLI_PIPX_INSTALL_COMMAND
  }
}

/** 缺引擎时的错误消息：保留旧文案前缀（日志/测试都按它检索），再附安装命令。 */
function missingEngineMessage(resolution: LocalEngineResolution, resourcesPath: string | null): string {
  const expected = resourcesPath === null ? null : bundledSidecarPath(resourcesPath)
  const head =
    expected === null
      ? 'bundled sidecar not found (process.resourcesPath is unavailable)'
      : `bundled sidecar not found at ${expected}`
  return [
    head,
    resolution.detail,
    `装好 CLI 后重试：${CLI_PIPX_INSTALL_COMMAND}`,
    `自动安装失败时可看 ${CLI_INSTALL_HINT_NAME}`
  ].join('；')
}

/** 组装 bundled 启动计划（旧行为：冻结 exe 自带入口，参数为空）。 */
function bundledLaunch(
  command: string,
  options: SidecarOptions,
  resourcesPath: string | null,
  repoRoot: string | null = null
): SidecarLaunch {
  if (!existsSync(command)) {
    throw new SidecarConfigError(
      `bundled sidecar not found at ${command}; expected <resources>/sidecar/sidecar.exe`
    )
  }
  return {
    mode: 'bundled',
    command,
    args: options.args ?? [],
    cwd: options.cwd ?? dirname(command),
    repoRoot,
    resourcesPath,
    source: 'bundled'
  }
}

/** 组装 CLI 启动计划：追加 `serve --stdio-handshake`，握手仍走 stdin。 */
function cliLaunch(
  resolution: LocalEngineResolution,
  options: SidecarOptions,
  resourcesPath: string | null
): SidecarLaunch {
  const command = resolution.command
  if (command === null) {
    throw new SidecarConfigError(missingEngineMessage(resolution, resourcesPath), ENGINE_CLI_MISSING)
  }
  return {
    mode: 'cli',
    command,
    args: options.args ?? [...CLI_SERVE_ARGS],
    cwd: options.cwd ?? dirname(command),
    repoRoot: null,
    resourcesPath,
    source: resolution.source
  }
}

/**
 * 解析「开发态 vs 安装态」的启动计划（纯函数，除 `existsSync` 外无副作用）。
 *
 * 决策顺序：
 * 1. `options.bundledExe` / `DEVSWARM_SIDECAR_EXE` → 强制 bundled（测试/运维覆盖）；
 * 2. `options.packaged === true` → `resolveLocalEngine()`：CLI 优先，随包 sidecar 兜底，
 *    都没有抛 `ENGINE_CLI_MISSING`；
 * 3. `<resources>/sidecar/sidecar.exe` 存在（开发机上的安装布局，仍按 bundled 跑）；
 * 4. 开发态：`DEVSWARM_PYTHON` → `backend/.venv` → `.tmp/dist-runtime/sidecar/sidecar.exe`；
 * 5. 开发机没源码 venv 时，最后尝试已装的 koven CLI。
 *
 * bundled 形态**必须**传空参数（冻结 exe 自带入口）；CLI 追加 `serve --stdio-handshake`；
 * 开发态默认 `-m dev_swarm.server_main`。
 */
export function resolveSidecarLaunch(options: SidecarOptions = {}): SidecarLaunch {
  const env = options.env ?? process.env
  const resourcesPath = options.resourcesPath ?? processResourcesPath()
  const localAppData = firstNonEmpty(options.localAppData, env.LOCALAPPDATA)
  const explicitBundled = options.bundledExe ?? env.DEVSWARM_SIDECAR_EXE ?? null

  // 1) 显式 bundled 覆盖：测试/运维强制走 sidecar.exe，行为与旧版一致。
  if (explicitBundled !== null) {
    return bundledLaunch(explicitBundled, options, resourcesPath)
  }

  // 2) 安装态：CLI 优先 → 随包 sidecar → ENGINE_CLI_MISSING（不伪造可用）。
  if (options.packaged === true) {
    const resolution = resolveLocalEngine({ resourcesPath, localAppData, env })
    if (resolution.command === null) {
      throw new SidecarConfigError(missingEngineMessage(resolution, resourcesPath), ENGINE_CLI_MISSING)
    }
    if (resolution.source === 'bundled') {
      return bundledLaunch(resolution.command, options, resourcesPath)
    }
    return cliLaunch(resolution, options, resourcesPath)
  }

  // 3) 开发机上的安装布局：resources/sidecar/sidecar.exe 存在就继续按 bundled 跑。
  const resourceBundled = resourcesPath === null ? null : bundledSidecarPath(resourcesPath)
  if (resourceBundled !== null && existsSync(resourceBundled)) {
    return bundledLaunch(resourceBundled, options, resourcesPath)
  }

  const repoRoot =
    options.repoRoot ??
    discoverRepoRoot(process.cwd()) ??
    discoverRepoRoot(__dirname) ?? // 编译产物在 apps/desktop/out/main，向上仍可发现仓库根
    null
  if (repoRoot === null) {
    throw new SidecarConfigError(
      'cannot locate repo root containing backend/dev_swarm/server_main.py'
    )
  }
  const cwd = options.cwd ?? join(repoRoot, 'backend')
  const pythonPath = options.pythonPath ?? env.DEVSWARM_PYTHON ?? defaultPythonPath(repoRoot)
  if (existsSync(pythonPath)) {
    if (!existsSync(join(cwd, 'dev_swarm', 'server_main.py'))) {
      throw new SidecarConfigError(`backend package not found under ${cwd}`)
    }
    return {
      mode: 'development',
      command: pythonPath,
      args: options.args ?? ['-m', 'dev_swarm.server_main'],
      cwd,
      repoRoot,
      resourcesPath,
      source: 'development'
    }
  }

  // 开发机没有 backend/.venv 时，允许直接跑 P5-03 产出的冻结 sidecar。
  const distBundled = join(repoRoot, '.tmp', 'dist-runtime', 'sidecar', 'sidecar.exe')
  if (existsSync(distBundled)) {
    return bundledLaunch(distBundled, options, resourcesPath, repoRoot)
  }

  // 最后尝试机器上已装的 koven CLI（开发机只装了 pipx 时也能起引擎）。
  const cliResolution = resolveLocalEngine({ resourcesPath, localAppData, env })
  if (cliResolution.command !== null) {
    return cliLaunch(cliResolution, options, resourcesPath)
  }

  throw new SidecarConfigError(
    `python interpreter not found at ${pythonPath}；${cliResolution.detail}`,
    ENGINE_CLI_MISSING
  )
}

/** 本地引擎日志默认落在数据根 `logs/`（安装目录可能只读，绝不写 C 盘 Temp）。 */
function defaultLogDir(launch: SidecarLaunch): string {
  if (launch.mode !== 'development') {
    const home = process.env.DEV_SWARM_HOME?.trim()
    if (home) {
      return join(home, 'logs')
    }
    const localAppData = process.env.LOCALAPPDATA?.trim()
    if (localAppData) {
      return join(localAppData, 'Koven', 'logs')
    }
  }
  return join(process.cwd(), 'logs')
}

function resolveConfig(options: SidecarOptions): ResolvedConfig {
  const launch = resolveSidecarLaunch(options)

  const env: NodeJS.ProcessEnv = { ...process.env, ...(options.env ?? {}) }
  if (launch.mode === 'development') {
    // -m 解析依赖 cwd，但显式 PYTHONPATH 让 worktree/打包目录都不会误 import 别的包。
    env.PYTHONPATH = env.PYTHONPATH
      ? `${launch.cwd}${delimiter}${env.PYTHONPATH}`
      : launch.cwd
    env.PYTHONUNBUFFERED = '1'
  } else if (launch.mode === 'cli') {
    // CLI 是独立 venv / pipx 安装：宿主机的 PYTHONPATH/PYTHONHOME 会污染它的导入。
    delete env.PYTHONPATH
    delete env.PYTHONHOME
    env.PYTHONUTF8 = '1'
    // 刻意不设 DEVSWARM_BUNDLED：CLI 必须读写真实的用户配置目录。
  } else {
    // 冻结 exe 使用内嵌解释器：宿主机的 PYTHONPATH/PYTHONHOME 反而会污染导入。
    delete env.PYTHONPATH
    delete env.PYTHONHOME
    env.PYTHONUTF8 = '1'
    env.DEVSWARM_BUNDLED = '1'
  }

  const logDir = options.logDir ?? defaultLogDir(launch)
  return {
    mode: launch.mode,
    command: launch.command,
    args: launch.args,
    cwd: launch.cwd,
    source: launch.source,
    env,
    logDir,
    crashLogPath: join(logDir, CRASH_LOG_NAME),
    restartWindowMs: options.restartWindowMs ?? RESTART_WINDOW_MS,
    maxRestartsInWindow: options.maxRestartsInWindow ?? MAX_RESTARTS_IN_WINDOW,
    backoffMs: options.backoffMs ?? RESTART_BACKOFF_MS,
    stopGraceMs: options.stopGraceMs ?? STOP_GRACE_MS,
    readyTimeoutMs: options.readyTimeoutMs ?? READY_TIMEOUT_MS
  }
}

function killTree(pid: number | null): void {
  if (pid === null || pid <= 0) {
    return
  }
  if (process.platform === 'win32') {
    spawnSync('taskkill', ['/PID', String(pid), '/T', '/F'], {
      windowsHide: true,
      stdio: 'ignore'
    })
    return
  }
  try {
    process.kill(pid, 'SIGKILL')
  } catch {
    // 进程已退出：忽略。
  }
}

function waitForExit(child: ChildProcessWithoutNullStreams): Promise<void> {
  if (child.exitCode !== null || child.signalCode !== null) {
    return Promise.resolve()
  }
  return new Promise((resolveExit) => {
    child.once('exit', () => resolveExit())
    child.once('error', () => resolveExit())
  })
}

function delay(ms: number): Promise<void> {
  return new Promise((resolveDelay) => {
    setTimeout(resolveDelay, ms)
  })
}

/**
 * 派生并托管 Python Sidecar，READY 后 resolve。
 *
 * 初始进程崩溃同样计入 5 分钟窗口：前 3 次自动退避重启，第 4 次以
 * :class:`SidecarCrashError` reject（附诊断），避免无限冷启动打转。
 */
export async function startSidecar(options: SidecarOptions = {}): Promise<SidecarHandle> {
  const cfg = resolveConfig(options)
  const token = generateToken()

  const recentStderr: string[] = []
  const crashes: number[] = []
  let state: SidecarState = 'starting'
  let child: ChildProcessWithoutNullStreams | null = null
  let port: number | null = null
  let pid: number | null = null
  let lastExitCode: number | null = null
  let lastSignal: NodeJS.Signals | null = null
  let restarts = 0
  let stopping = false
  let stopPromise: Promise<void> | null = null
  let restartTimer: NodeJS.Timeout | null = null
  let pending: Attempt | null = null
  let resolveInitial: (() => void) | null = null
  let rejectInitial: ((error: Error) => void) | null = null

  const initial = new Promise<void>((resolveReady, rejectReady) => {
    resolveInitial = resolveReady
    rejectInitial = rejectReady
  })

  const redact = (text: string): string => {
    // 纵深防御：即便 Python 意外把 token 打到 stderr，也不进内存日志/磁盘。
    return token.length > 0 ? text.split(token).join('***') : text
  }

  const diagnostics = (): SidecarDiagnostics => ({
    state,
    mode: cfg.mode,
    restarts,
    crashes: [...crashes],
    lastExitCode,
    lastSignal,
    recentStderr: [...recentStderr],
    crashLogPath: cfg.crashLogPath
  })

  const pushStderr = (line: string): void => {
    recentStderr.push(redact(line))
    while (recentStderr.length > STDERR_RING_LIMIT) {
      recentStderr.shift()
    }
  }

  const writeCrashLog = (reason: string): void => {
    const lines = [
      `[${new Date().toISOString()}] ${reason}`,
      `state=${state} exitCode=${lastExitCode} signal=${lastSignal ?? 'null'} pid=${pid ?? 'null'} restarts=${restarts}`,
      '--- recent stderr (oldest first) ---',
      ...(recentStderr.length > 0 ? recentStderr.map(redact) : ['(empty)'])
    ]
    try {
      mkdirSync(cfg.logDir, { recursive: true })
      appendFileSync(cfg.crashLogPath, `${lines.join('\n')}\n`, 'utf8')
    } catch (error) {
      // 日志写失败不能反过来杀死主进程；只报告路径与错误消息（不含 token）。
      console.error(
        `[sidecar] failed to write crash log ${cfg.crashLogPath}: ${
          error instanceof Error ? error.message : String(error)
        }`
      )
    }
  }

  const failInitial = (error: Error): void => {
    const reject = rejectInitial
    rejectInitial = null
    resolveInitial = null
    reject?.(error)
  }

  const settleReady = (): void => {
    state = 'ready'
    const resolveReady = resolveInitial
    resolveInitial = null
    rejectInitial = null
    resolveReady?.()
  }

  const handleCrash = (reason: string): void => {
    if (stopping || state === 'crashed' || state === 'stopped') {
      return
    }
    const now = Date.now()
    while (crashes.length > 0 && now - crashes[0] > cfg.restartWindowMs) {
      crashes.shift()
    }
    crashes.push(now)

    if (crashes.length > cfg.maxRestartsInWindow) {
      state = 'crashed'
      writeCrashLog(
        `${reason}; restart budget exhausted (${crashes.length} crashes within ${cfg.restartWindowMs}ms)`
      )
      failInitial(
        new SidecarCrashError(
          `sidecar crashed ${crashes.length} times within ${cfg.restartWindowMs}ms: ${reason}`,
          diagnostics()
        )
      )
      return
    }

    state = 'restarting'
    const backoff = cfg.backoffMs[Math.min(crashes.length - 1, cfg.backoffMs.length - 1)] ?? 200
    restartTimer = setTimeout(() => {
      restartTimer = null
      if (stopping) {
        return
      }
      restarts += 1
      launch()
    }, backoff)
  }

  const onExit = (attempt: Attempt, code: number | null, signal: NodeJS.Signals | null): void => {
    if (attempt.settled) {
      return
    }
    attempt.settled = true
    if (attempt.readyTimer !== null) {
      clearTimeout(attempt.readyTimer)
      attempt.readyTimer = null
    }
    lastExitCode = code
    lastSignal = signal

    if (stopping) {
      state = 'stopped'
      return
    }
    const reason = `sidecar exited (code=${code ?? 'null'}, signal=${signal ?? 'null'})`
    if (code !== 0) {
      writeCrashLog(reason)
    }
    handleCrash(reason)
  }

  const onStdoutLine = (attempt: Attempt, line: string): void => {
    const ready = parseReadyLine(line)
    if (ready === null) {
      return
    }
    if (attempt.ready) {
      return
    }
    attempt.ready = true
    if (attempt.readyTimer !== null) {
      clearTimeout(attempt.readyTimer)
      attempt.readyTimer = null
    }
    port = ready.port
    pid = ready.pid > 0 ? ready.pid : (attempt.child.pid ?? null)
    settleReady()
  }

  const launch = (): void => {
    let spawned: ChildProcessWithoutNullStreams
    // .cmd/.bat shim（Windows）需要经 cmd.exe 转一层，否则 CreateProcess 直接 EINVAL。
    const spec = toSpawnSpec(cfg.command, cfg.args)
    try {
      spawned = spawn(spec.command, spec.args, {
        cwd: cfg.cwd,
        env: cfg.env,
        windowsHide: true,
        shell: spec.shell,
        stdio: ['pipe', 'pipe', 'pipe']
      })
    } catch (error) {
      pushStderr(`[spawn] ${error instanceof Error ? error.message : String(error)}`)
      handleCrash('spawn threw')
      return
    }

    child = spawned
    pid = spawned.pid ?? null
    state = state === 'ready' ? 'restarting' : state
    const attempt: Attempt = { child: spawned, settled: false, ready: false, readyTimer: null }
    pending = attempt

    let stdoutBuffer = ''
    let stderrBuffer = ''
    spawned.stdout.setEncoding('utf8')
    spawned.stderr.setEncoding('utf8')

    spawned.stdout.on('data', (chunk: string) => {
      stdoutBuffer += chunk
      let newline = stdoutBuffer.indexOf('\n')
      while (newline >= 0) {
        const line = stdoutBuffer.slice(0, newline).replace(/\r$/, '')
        stdoutBuffer = stdoutBuffer.slice(newline + 1)
        onStdoutLine(attempt, line)
        newline = stdoutBuffer.indexOf('\n')
      }
    })

    spawned.stderr.on('data', (chunk: string) => {
      stderrBuffer += chunk
      let newline = stderrBuffer.indexOf('\n')
      while (newline >= 0) {
        pushStderr(stderrBuffer.slice(0, newline).replace(/\r$/, ''))
        stderrBuffer = stderrBuffer.slice(newline + 1)
        newline = stderrBuffer.indexOf('\n')
      }
    })

    // stdin 可能因对端已退出而 EPIPE：不能让它变成未捕获异常。
    spawned.stdin.on('error', () => {
      /* 子进程已死；退出事件会走重启/崩溃路径。 */
    })

    spawned.on('error', (error) => {
      pushStderr(`[spawn error] ${error.message}`)
      if (!attempt.settled) {
        attempt.settled = true
        lastExitCode = null
        lastSignal = null
        handleCrash(`spawn failed: ${error.message}`)
      }
    })

    spawned.on('exit', (code, signal) => {
      onExit(attempt, code, signal)
    })

    attempt.readyTimer = setTimeout(() => {
      if (attempt.ready || attempt.settled) {
        return
      }
      pushStderr(`[supervisor] READY not received within ${cfg.readyTimeoutMs}ms; killing child tree`)
      killTree(spawned.pid ?? null)
    }, cfg.readyTimeoutMs)

    // 握手：token 只走 stdin；写完后保持流打开（Python 用 EOF 触发优雅停机）。
    try {
      spawned.stdin.write(`${JSON.stringify({ token, parent_pid: process.pid })}\n`)
    } catch {
      // stdin 已关闭：退出事件会立即接管。
    }
  }

  const stop = (): Promise<void> => {
    if (stopPromise !== null) {
      return stopPromise
    }
    stopPromise = (async () => {
      stopping = true
      if (restartTimer !== null) {
        clearTimeout(restartTimer)
        restartTimer = null
      }
      const active = pending
      if (active !== null && active.readyTimer !== null) {
        clearTimeout(active.readyTimer)
        active.readyTimer = null
      }
      const target = child
      if (target === null || target.exitCode !== null || target.signalCode !== null) {
        state = 'stopped'
        failInitial(new Error('sidecar stopped before READY'))
        return
      }

      const exited = waitForExit(target)
      try {
        target.stdin.end()
      } catch {
        // 已关闭：直接进入等待。
      }
      const graceful = await Promise.race([
        exited.then(() => true),
        delay(cfg.stopGraceMs).then(() => false)
      ])
      if (!graceful) {
        pushStderr(`[supervisor] graceful shutdown timed out after ${cfg.stopGraceMs}ms; taskkill /T /F`)
        killTree(target.pid ?? null)
        await Promise.race([exited, delay(3000)])
      }
      state = 'stopped'
      failInitial(new Error('sidecar stopped before READY'))
    })()
    return stopPromise
  }

  const handle: SidecarHandle = {
    token,
    source: cfg.source,
    get baseUrl() {
      return port === null ? '' : `http://127.0.0.1:${port}`
    },
    get pid() {
      return pid
    },
    get state() {
      return state
    },
    isAlive() {
      return child !== null && child.exitCode === null && child.signalCode === null && !stopping
    },
    stop,
    diagnostics
  }

  launch()
  await initial
  return handle
}

// ---------------------------------------------------------------------------
// CLI 自动安装（首次启动兜底）
//
// 失败链：pipx install git+ssh → 随包 wheel 建用户 venv → 写 CLI-INSTALL.txt。
// 设计约束：
// - 任何一步失败都**不让桌面壳起不来**，只记录原因并写提示文件；
// - 绝不修改系统/用户 PATH，也绝不覆盖用户已有的 koven；
// - 只用 spawn 调外部命令，token 不参与这条链路。
// ---------------------------------------------------------------------------

/** 单条外部命令的执行结果（不含 token）。 */
export interface CliRunResult {
  code: number | null
  stdout: string
  stderr: string
  timedOut: boolean
}

export interface CliRunOptions {
  timeoutMs: number
  cwd?: string
  env: NodeJS.ProcessEnv
}

/** 外部命令执行器；测试可注入假实现。 */
export type CliRunner = (
  command: string,
  args: readonly string[],
  options: CliRunOptions
) => Promise<CliRunResult>

/** 自动安装的执行方式（结果回传，便于日志/诊断）。 */
export type CliInstallVia = 'existing' | 'pipx' | 'wheel' | 'skipped' | 'failed'

export interface CliInstallResult {
  ok: boolean
  via: CliInstallVia
  /** 安装成功后解析到的可执行文件；失败为 null。 */
  command: string | null
  source: LocalEngineSource
  /** 失败原因（可读、不含 token）；成功为 null。 */
  error: string | null
  /** 提示文件路径（`CLI-INSTALL.txt`）；拿不到 localAppData 时为 null。 */
  hintPath: string | null
}

export interface CliInstallOptions {
  resourcesPath?: string | null
  localAppData?: string | null
  env?: NodeJS.ProcessEnv
  platform?: NodeJS.Platform
  /** 忽略「已尝试过」标记，强制重装（默认 false，即只在首次启动尝试）。 */
  force?: boolean
  pipxTimeoutMs?: number
  venvTimeoutMs?: number
  pipTimeoutMs?: number
  log?: (message: string) => void
  /** 测试注入点：替换真实 spawn。 */
  run?: CliRunner
}

/** pipx 首次装依赖可能要几分钟；venv 很快但磁盘慢时会拖。 */
const PIPX_TIMEOUT_MS = 15 * 60_000
const VENV_TIMEOUT_MS = 3 * 60_000
const PIP_TIMEOUT_MS = 15 * 60_000

/** backend 的 requires-python；`py -3` 默认可能是 3.10，必须真跑检查（范围同 backend/pyproject.toml）。 */
const PYTHON_VERSION_PROBE =
  'import sys; sys.exit(0 if (3,11) <= sys.version_info < (3,14) else 1)'

/** 首次启动尝试过后落一个标记，避免每次开机都联网重装。 */
const CLI_INSTALL_MARKER_NAME = '.cli-install-attempted'

/** cmd.exe 参数加引号（只用于 .cmd/.bat 包装，正常 exe 直接 spawn）。 */
function quoteForCmd(arg: string): string {
  return /[\s&|<>^"]/.test(arg) ? `"${arg.replace(/"/g, '""')}"` : arg
}

/**
 * 把「可执行文件 + 参数」翻译成真正能 spawn 的形式。
 *
 * Windows 的 `.cmd`/`.bat`（pipx/uv/安装器写的 shim）不能被 CreateProcess 直接执行。
 * 实测（Node 24）：把整行交给 `cmd.exe /d /s /c` 的 args 形式会因为 Node 对引号的
 * 反斜杠转义而失效；正确做法是 `shell: true` + 自己拼好带引号的整行——Node 在
 * shell 模式下使用 `windowsVerbatimArguments`，命令行原样交给 cmd.exe。
 * stdin/stdout 管道仍会透传，stdio 握手不受影响。
 */
interface SpawnSpec {
  command: string
  args: string[]
  shell: boolean
}

function toSpawnSpec(
  command: string,
  args: readonly string[],
  platform: NodeJS.Platform = process.platform
): SpawnSpec {
  if (platform === 'win32' && /\.(cmd|bat)$/i.test(command)) {
    return {
      command: `"${command}" ${args.map(quoteForCmd).join(' ')}`,
      args: [],
      shell: true
    }
  }
  return { command, args: [...args], shell: false }
}

/**
 * 执行一条外部命令并收集输出。
 *
 * Windows 的 `.cmd`/`.bat` 不能被 CreateProcess 直接执行，必须交给 `cmd.exe /d /s /c`；
 * 这里按标准形式给整行再套一层引号（`/s` 会剥掉最外层）。
 */
function spawnCommand(
  command: string,
  args: readonly string[],
  options: CliRunOptions,
  platform: NodeJS.Platform = process.platform
): Promise<CliRunResult> {
  return new Promise((done) => {
    const spec = toSpawnSpec(command, args, platform)

    let child: ChildProcess
    try {
      child = spawn(spec.command, spec.args, {
        cwd: options.cwd,
        env: options.env,
        windowsHide: true,
        shell: spec.shell,
        stdio: ['ignore', 'pipe', 'pipe']
      })
    } catch (error) {
      done({
        code: null,
        stdout: '',
        stderr: error instanceof Error ? error.message : String(error),
        timedOut: false
      })
      return
    }

    let stdout = ''
    let stderr = ''
    let timedOut = false
    const timer = setTimeout(() => {
      timedOut = true
      killTree(child.pid ?? null)
    }, options.timeoutMs)

    child.stdout?.setEncoding('utf8')
    child.stderr?.setEncoding('utf8')
    child.stdout?.on('data', (chunk: string) => {
      stdout += chunk
    })
    child.stderr?.on('data', (chunk: string) => {
      stderr += chunk
    })
    child.on('error', (error) => {
      clearTimeout(timer)
      done({ code: null, stdout, stderr: `${stderr}${error.message}`, timedOut })
    })
    // 'error' 与 'close' 可能都触发：Promise 只认第一次 settle。
    child.on('close', (code) => {
      clearTimeout(timer)
      done({ code, stdout, stderr, timedOut })
    })
  })
}

/** 取输出里最后一个非空行（pip/pipx 的原因通常收尾）；截断避免把整页日志塞进状态。 */
function summarizeRun(result: CliRunResult): string {
  const lines = `${result.stderr}\n${result.stdout}`
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter((line) => line.length > 0)
  if (lines.length === 0) {
    return '无输出'
  }
  return lines[lines.length - 1].slice(0, 300)
}

/** 安装包里的 CLI wheel（`resources/cli/*.whl`，文件名保持 PEP 427 原名）。 */
function findBundledWheel(resourcesPath: string | null): string | null {
  if (resourcesPath === null) {
    return null
  }
  const dir = join(resourcesPath, 'cli')
  try {
    const wheels = readdirSync(dir)
      .filter((name) => name.toLowerCase().endsWith('.whl'))
      .sort()
    return wheels.length === 0 ? null : join(dir, wheels[0])
  } catch {
    return null
  }
}

interface PythonCandidate {
  /** 日志里的可读标签。 */
  label: string
  command: string
  args: string[]
}

/** 候选解释器：随包 python → py 启动器 3.13/3.12/3.11 → PATH python。 */
function pythonCandidates(
  resourcesPath: string | null,
  env: NodeJS.ProcessEnv,
  platform: NodeJS.Platform
): PythonCandidate[] {
  const candidates: PythonCandidate[] = []
  if (resourcesPath !== null) {
    const bundled =
      platform === 'win32'
        ? join(resourcesPath, 'python', 'python.exe')
        : join(resourcesPath, 'python', 'bin', 'python3')
    if (existsSync(bundled)) {
      candidates.push({ label: '随包 python', command: bundled, args: [] })
    }
  }
  if (platform === 'win32') {
    const windir = firstNonEmpty(env.WINDIR, env.SystemRoot, 'C:\\Windows')
    const py = windir === null ? null : join(windir, 'py.exe')
    if (py !== null && existsSync(py)) {
      for (const version of ['-3.13', '-3.12', '-3.11']) {
        candidates.push({ label: `py ${version}`, command: py, args: [version] })
      }
    }
  }
  const onPath = findOnPath(
    platform === 'win32' ? ['python.exe'] : ['python3', 'python'],
    env,
    platform
  )
  if (onPath !== null) {
    candidates.push({ label: 'PATH python', command: onPath, args: [] })
  }
  return candidates
}

/** 逐个真跑版本检查，返回第一个满足 3.11 ≤ Python < 3.14 的候选。 */
async function pickPython(
  candidates: readonly PythonCandidate[],
  run: CliRunner,
  env: NodeJS.ProcessEnv,
  log: (message: string) => void
): Promise<PythonCandidate | null> {
  for (const candidate of candidates) {
    const probe = await run(candidate.command, [...candidate.args, '-c', PYTHON_VERSION_PROBE], {
      timeoutMs: 60_000,
      env
    })
    if (probe.code === 0) {
      log(`可用 Python：${candidate.label}（${candidate.command}）`)
      return candidate
    }
  }
  return null
}

/** 落「已尝试」标记；失败不能反过来影响主流程。 */
function writeInstallMarker(markerPath: string | null): void {
  if (markerPath === null) {
    return
  }
  try {
    mkdirSync(dirname(markerPath), { recursive: true })
    writeFileSync(markerPath, `${new Date().toISOString()}\n`, 'utf8')
  } catch (error) {
    console.error(
      `[cli-install] failed to write marker ${markerPath}: ${
        error instanceof Error ? error.message : String(error)
      }`
    )
  }
}

/** 写人类可读的安装提示（CRLF，Windows 记事本友好）。 */
function writeCliInstallHint(
  hintPath: string | null,
  reasons: readonly string[],
  cliHome: string | null,
  wheel: string | null
): void {
  if (hintPath === null) {
    return
  }
  const lines = [
    'Koven CLI 没有自动安装成功（桌面壳本身仍可运行，但本地引擎起不来）。',
    '',
    '方式一（推荐，需要联网 + GitHub SSH 权限）：',
    `  ${CLI_PIPX_INSTALL_COMMAND}`,
    '',
    '方式二（离线，用安装包里的 wheel）：',
    cliHome === null ? '  （没拿到 LOCALAPPDATA，无法给出 venv 路径）' : `  py -3.11 -m venv "${cliHome}"`,
    cliHome === null
      ? '  （跳过）'
      : `  "${join(cliHome, 'Scripts', 'python.exe')}" -m pip install "${wheel ?? '<安装目录>\\resources\\cli\\*.whl'}"`,
    '',
    '装好后重开桌面 App；也可以设置环境变量 KOVEN_CLI 指向 koven.exe。',
    '',
    '失败原因：',
    ...(reasons.length === 0 ? ['  （无记录）'] : reasons.map((reason) => `  - ${reason}`)),
    '',
    `生成时间：${new Date().toISOString()}`,
    ''
  ]
  try {
    mkdirSync(dirname(hintPath), { recursive: true })
    writeFileSync(hintPath, lines.join('\r\n'), 'utf8')
  } catch (error) {
    console.error(
      `[cli-install] failed to write hint ${hintPath}: ${
        error instanceof Error ? error.message : String(error)
      }`
    )
  }
}

/**
 * 自动安装本地引擎 CLI（只在引擎解析为 missing 时调用；幂等）。
 *
 * 顺序：
 * 1. 已经有可用 CLI（非 bundled）→ `via: 'existing'`，什么都不做；
 * 2. `pipx install <git+ssh 仓库 backend 子目录>`；
 * 3. 回退：`<resources>/cli/*.whl` + Python 3.11–3.13 建 venv 到 `<localAppData>/Koven/cli`；
 * 4. 全失败 → 写 `<localAppData>/Koven/CLI-INSTALL.txt`，返回 `via: 'failed'`。
 *
 * 任何分支都不抛错（调用方在启动路径上），失败信息只用可读文本回传。
 */
export async function autoInstallCli(options: CliInstallOptions = {}): Promise<CliInstallResult> {
  const env = options.env ?? process.env
  const platform = options.platform ?? process.platform
  const log = options.log ?? ((message: string): void => console.error(`[cli-install] ${message}`))
  const run = options.run ?? ((command, args, opts) => spawnCommand(command, args, opts, platform))
  const resourcesPath = options.resourcesPath ?? processResourcesPath()
  const localAppData = firstNonEmpty(options.localAppData, env.LOCALAPPDATA)
  const hintPath = localAppData === null ? null : join(localAppData, 'Koven', CLI_INSTALL_HINT_NAME)
  const markerPath =
    localAppData === null ? null : join(localAppData, 'Koven', CLI_INSTALL_MARKER_NAME)
  const cliHome = localAppData === null ? null : join(localAppData, 'Koven', 'cli')

  const existing = resolveLocalEngine({ resourcesPath, localAppData, env, platform })
  if (existing.command !== null && existing.source !== 'bundled') {
    log(`已有可用 CLI（${existing.source}）：${existing.command}`)
    return {
      ok: true,
      via: 'existing',
      command: existing.command,
      source: existing.source,
      error: null,
      hintPath
    }
  }

  // 首次启动语义：上次已经试过（成功或失败）就不再联网重试，避免每次开机卡几分钟。
  if (options.force !== true && markerPath !== null && existsSync(markerPath)) {
    log(`跳过自动安装：${markerPath} 已存在（上次已尝试，见 ${hintPath ?? CLI_INSTALL_HINT_NAME}）`)
    return {
      ok: false,
      via: 'skipped',
      command: null,
      source: 'missing',
      error: 'auto install already attempted',
      hintPath
    }
  }

  const failures: string[] = []

  // 1) pipx（官方推荐：用户级安装，和桌面壳解耦）
  const pipx = findOnPath(pipxCommandNames(platform), env, platform)
  if (pipx === null) {
    failures.push('PATH 上没有 pipx')
  } else {
    log(`尝试 pipx install：${pipx}`)
    const result = await run(pipx, ['install', CLI_GIT_SPEC], {
      timeoutMs: options.pipxTimeoutMs ?? PIPX_TIMEOUT_MS,
      env
    })
    if (result.code === 0) {
      // pipx 装完 shim 目录可能在当前进程的 PATH 快照之外：按真实文件再解析一次。
      const resolved = resolveLocalEngine({ resourcesPath, localAppData, env, platform })
      if (resolved.command !== null && resolved.source !== 'bundled') {
        writeInstallMarker(markerPath)
        log(`pipx 安装完成：${resolved.command}`)
        return {
          ok: true,
          via: 'pipx',
          command: resolved.command,
          source: resolved.source,
          error: null,
          hintPath
        }
      }
      failures.push('pipx 报告成功，但当前 PATH 还看不到 koven（重开终端/App 后生效）')
    } else {
      failures.push(
        `pipx install 失败（code=${result.code ?? 'null'}${result.timedOut ? '，超时' : ''}）：${summarizeRun(result)}`
      )
    }
  }

  // 2) 回退：随包 wheel + 用户目录独立 venv（离线可用的那条路）
  const wheel = findBundledWheel(resourcesPath)
  if (wheel === null || cliHome === null) {
    failures.push(
      wheel === null ? 'resources/cli 下没有 wheel' : '未拿到 localAppData，无法建用户 venv'
    )
  } else {
    log(`回退：用随包 wheel 建 venv（${cliHome}）`)
    const python = await pickPython(pythonCandidates(resourcesPath, env, platform), run, env, log)
    if (python === null) {
      failures.push('没找到 Python 3.11–3.13，无法建 venv')
    } else {
      const venv = await run(python.command, [...python.args, '-m', 'venv', '--clear', cliHome], {
        timeoutMs: options.venvTimeoutMs ?? VENV_TIMEOUT_MS,
        env
      })
      if (venv.code !== 0) {
        failures.push(
          `建 venv 失败（${python.label}，code=${venv.code ?? 'null'}${venv.timedOut ? '，超时' : ''}）：${summarizeRun(venv)}`
        )
      } else {
        const venvPython =
          platform === 'win32'
            ? join(cliHome, 'Scripts', 'python.exe')
            : join(cliHome, 'bin', 'python')
        if (!existsSync(venvPython)) {
          failures.push(`venv 里没有 python：${venvPython}`)
        } else {
          const install = await run(
            venvPython,
            ['-m', 'pip', 'install', '--disable-pip-version-check', '--no-cache-dir', wheel],
            { timeoutMs: options.pipTimeoutMs ?? PIP_TIMEOUT_MS, env }
          )
          if (install.code !== 0) {
            failures.push(
              `pip install wheel 失败（code=${install.code ?? 'null'}${install.timedOut ? '，超时' : ''}）：${summarizeRun(install)}`
            )
          } else {
            const resolved = resolveLocalEngine({ resourcesPath, localAppData, env, platform })
            if (resolved.command !== null && resolved.source === 'user-cli') {
              writeInstallMarker(markerPath)
              log(`venv 安装完成：${resolved.command}`)
              return {
                ok: true,
                via: 'wheel',
                command: resolved.command,
                source: resolved.source,
                error: null,
                hintPath
              }
            }
            failures.push('pip 报告成功，但用户目录仍找不到 koven.exe')
          }
        }
      }
    }
  }

  // 3) 全失败：写可复制的安装提示，并落标记（下次启动不再联网重试）。
  const error = failures.join('；')
  log(`CLI 自动安装失败：${error}`)
  writeCliInstallHint(hintPath, failures, cliHome, wheel)
  writeInstallMarker(markerPath)
  return { ok: false, via: 'failed', command: null, source: 'missing', error, hintPath }
}
