/**
 * Electron 主进程 → Python Sidecar 托管（P1-02）。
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
import type { ChildProcessWithoutNullStreams } from 'node:child_process'
import { randomBytes } from 'node:crypto'
import { appendFileSync, existsSync, mkdirSync } from 'node:fs'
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
  /** 本次进程的启动形态（bundled / development）。 */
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
  /** 当前子进程是否仍存活。 */
  isAlive(): boolean
  /** 优雅停机 → 超时强杀进程树；幂等。 */
  stop(): Promise<void>
  diagnostics(): SidecarDiagnostics
}

/** 运行形态：安装包内（bundled exe）或开发态（源码 + venv Python）。 */
export type SidecarLaunchMode = 'bundled' | 'development'

/** 解析后的启动计划；`resolveSidecarLaunch()` 可脱离 Electron 单测。 */
export interface SidecarLaunch {
  mode: SidecarLaunchMode
  /** 实际 exec 的路径（开发态是 python.exe，安装态是 sidecar.exe）。 */
  command: string
  /** 开发态是 `['-m', 'dev_swarm.server_main']`；安装态为空（冻结 exe 自带入口）。 */
  args: string[]
  cwd: string
  repoRoot: string | null
  resourcesPath: string | null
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

/** 配置错误（找不到 Python / 仓库根）：启动前直接失败，不派生任何进程。 */
export class SidecarConfigError extends Error {
  constructor(message: string) {
    super(message)
    this.name = 'SidecarConfigError'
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

/**
 * 解析「开发态 vs 安装态」的启动计划（纯函数，除 `existsSync` 外无副作用）。
 *
 * 决策顺序：
 * 1. `options.bundledExe` / `DEVSWARM_SIDECAR_EXE` → 强制 bundled（测试/运维覆盖）；
 * 2. `options.packaged === true` → bundled，必须存在 `<resources>/sidecar/sidecar.exe`；
 * 3. `<resources>/sidecar/sidecar.exe` 存在（自动识别安装态）；
 * 4. 开发态：`DEVSWARM_PYTHON` → `backend/.venv` → `.tmp/dist-runtime/sidecar/sidecar.exe`。
 *
 * 安装态**必须**传空参数（冻结 exe 自带入口）；开发态默认 `-m dev_swarm.server_main`。
 */
export function resolveSidecarLaunch(options: SidecarOptions = {}): SidecarLaunch {
  const env = options.env ?? process.env
  const resourcesPath = options.resourcesPath ?? processResourcesPath()
  const explicitBundled = options.bundledExe ?? env.DEVSWARM_SIDECAR_EXE ?? null
  const resourceBundled =
    resourcesPath === null ? null : bundledSidecarPath(resourcesPath)
  const autoBundled =
    resourceBundled !== null && existsSync(resourceBundled) ? resourceBundled : null

  if (explicitBundled !== null || options.packaged === true || autoBundled !== null) {
    const command = explicitBundled ?? autoBundled ?? resourceBundled
    if (command === null) {
      throw new SidecarConfigError(
        'packaged sidecar requested but process.resourcesPath is unavailable; pass resourcesPath'
      )
    }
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
      repoRoot: null,
      resourcesPath
    }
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
      resourcesPath
    }
  }

  // 开发机没有 backend/.venv 时，允许直接跑 P5-03 产出的冻结 sidecar。
  const distBundled = join(repoRoot, '.tmp', 'dist-runtime', 'sidecar', 'sidecar.exe')
  if (existsSync(distBundled)) {
    return {
      mode: 'bundled',
      command: distBundled,
      args: options.args ?? [],
      cwd: options.cwd ?? dirname(distBundled),
      repoRoot,
      resourcesPath
    }
  }

  throw new SidecarConfigError(
    `python interpreter not found at ${pythonPath}; set DEVSWARM_PYTHON to override`
  )
}

/** 安装态日志默认落在数据根 `logs/`（安装目录可能只读，绝不写 C 盘 Temp）。 */
function defaultLogDir(launch: SidecarLaunch): string {
  if (launch.mode === 'bundled') {
    const home = process.env.DEV_SWARM_HOME?.trim()
    if (home) {
      return join(home, 'logs')
    }
    const localAppData = process.env.LOCALAPPDATA?.trim()
    if (localAppData) {
      return join(localAppData, 'DevSwarmDesktop', 'logs')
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
    try {
      spawned = spawn(cfg.command, cfg.args, {
        cwd: cfg.cwd,
        env: cfg.env,
        windowsHide: true,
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
