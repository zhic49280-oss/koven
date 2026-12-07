/**
 * Electron 主进程入口（P1-02 托管 + P1-03 窗口壳）。
 *
 * 职责边界（docs/ARCHITECTURE.md §1）：
 * - 启动时按 ``<userData>/engine.json`` 选择引擎：本地 spawn Python Sidecar，
 *   远程则**不 spawn**、直接连用户填写的 koven serve；READY 后把
 *   ``{baseUrl, token}`` 经 ``ds:runtime`` IPC 暴露给受控 preload；
 * - 窗口/应用退出前先优雅停掉 Sidecar（不留 python 残留）；
 * - P1-03：``titleBarStyle: 'hidden'`` + 36px ``titleBarOverlay``（跟随系统主题），
 *   窗口尺寸/位置/最大化持久化到 ``<KOVEN_HOME>/config/window_state.json``，
 *   多显示器拔插越界自动归位主屏；
 * - 原生能力白名单全部在 ``electron/ipc_handlers.ts``，注册时逐通道校验
 *   ``isTrustedSender()``；
 * - ``KOVEN_SMOKE=1`` 无 GUI 链路冒烟；``=2`` 窗口壳自测（窗口状态归位 +
 *   剪贴板 PNG 兜底 + IPC 注册表）；``=3`` 截 1440×900 标题栏验收图。
 */

import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import {
  app,
  BrowserWindow,
  clipboard,
  ClipboardItem,
  dialog,
  ipcMain,
  nativeImage,
  nativeTheme,
  screen,
  shell
} from 'electron'
import type { BrowserWindowConstructorOptions, IpcMainInvokeEvent } from 'electron'
import { ENGINE_CLI_MISSING, autoInstallCli, startSidecar } from './sidecar'
import { appendRendererCrashLog } from './crash_log'
import { EngineHost } from './engine_host'
import { engineConfigPath } from './engine_config'
import {
  DEFAULT_ENGINE_CONFIG,
  engineConfigProblem,
  normalizeEngineConfig,
  probeEngine,
} from '../shared/engine'
import type { EngineTestResult } from '../shared/engine'
import {
  IPC,
  P1_03_CHANNELS,
  readImageAsPng,
  registerIpcHandlers,
  requireTrusted,
  setTrustedEngineOrigin
} from './ipc_handlers'
import { isSameHttpOrigin, isTrustedUrl, normalizeLoopbackEngineOrigin } from '../shared/trusted_origin'
import {
  MIN_VISIBLE_RATIO,
  centerIn,
  readWindowState,
  resolveWindowState,
  visibleRatio,
  windowStatePath,
  writeWindowState
} from './window_state'
import type { Rect, ResolvedWindowState, WindowState } from './window_state'
import { TITLEBAR_HEIGHT, WINDOW_CONTROLS_RESERVED_PX, themePalette } from '../shared/titlebar'

/** ``KOVEN_SMOKE=1|2|3``（``--smoke`` 等价于 1）。0 表示正常启动。 */
const SMOKE_LEVEL = (() => {
  const raw = process.env.KOVEN_SMOKE
  if (raw === undefined || raw.trim().length === 0) {
    return process.argv.includes('--smoke') ? 1 : 0
  }
  const parsed = Number.parseInt(raw.trim(), 10)
  return Number.isFinite(parsed) && parsed > 0 ? parsed : 0
})()
const SMOKE = SMOKE_LEVEL > 0
/** 可选：无 GUI 冒烟时把结果写成 JSON（安装包验收用；不设则不落盘）。 */
const SMOKE_RESULT_PATH = process.env.KOVEN_SMOKE_RESULT?.trim() || null

function writeSmokeResult(payload: Record<string, unknown>): void {
  if (SMOKE_RESULT_PATH === null) {
    return
  }
  try {
    mkdirSync(dirname(SMOKE_RESULT_PATH), { recursive: true })
    writeFileSync(
      SMOKE_RESULT_PATH,
      `${JSON.stringify(
        {
          ...payload,
          packaged: app.isPackaged,
          // 保持旧语义：本地模式写引擎启动形态（bundled/development/cli）；
          // 远程模式没有子进程，才回退到 engine mode。
          mode: engineHost?.getHandle()?.diagnostics().mode ?? engineHost?.getStatus().mode ?? null
        },
        null,
        2
      )}\n`,
      'utf8'
    )
  } catch (error) {
    console.error(
      `[smoke] failed to write result ${SMOKE_RESULT_PATH}: ${
        error instanceof Error ? error.message : String(error)
      }`
    )
  }
}

let engineHost: EngineHost | null = null
let mainWindow: BrowserWindow | null = null
let registeredChannels: string[] = []
let quitting = false

/**
 * 用户级数据根：
 * - Windows 用 `%LOCALAPPDATA%`（与安装器/CLI 的 `Koven\cli`、`Koven\logs` 一致）；
 * - macOS 用 `~/Library/Application Support`，Linux 用 `~/.local/share`（XDG 默认）。
 */
function localAppDataPath(): string {
  const explicit = process.env.LOCALAPPDATA?.trim()
  if (explicit) {
    return explicit
  }
  if (process.platform === 'darwin') {
    return join(app.getPath('home'), 'Library', 'Application Support')
  }
  return join(app.getPath('home'), '.local', 'share')
}

/** 冒烟截图/临时文件必须留在仓库内；从编译产物目录向上找仓库根。 */
function findRepoRoot(): string {
  let dir = __dirname
  for (let depth = 0; depth < 8; depth += 1) {
    if (existsSync(join(dir, 'docs', 'design', 'od', 'views'))) {
      return dir
    }
    const parent = dirname(dir)
    if (parent === dir) {
      break
    }
    dir = parent
  }
  return process.cwd()
}

// 冒烟会写 window_state.json / SQLite 等运行数据：默认隔离到仓库 .tmp，
// 避免污染真实用户目录；显式设置 KOVEN_HOME 时尊重调用方。
if (SMOKE_LEVEL >= 2 && !process.env.KOVEN_HOME) {
  process.env.KOVEN_HOME = join(findRepoRoot(), '.tmp', 'p1-03-smoke', 'home')
}

function registerIpc(): string[] {
  // P1-02 的运行时握手通道：返回内存中的 { baseUrl, token } + 引擎形态。
  // 远程不可达时 baseUrl 为空、error 带真实原因，渲染层会照实报错而不是假装连上。
  ipcMain.handle(IPC.runtime, (event: IpcMainInvokeEvent) => {
    requireTrusted(event)
    const host = engineHost
    if (host === null) {
      return null
    }
    const runtime = host.getRuntime()
    const status = host.getStatus()
    return {
      baseUrl: runtime?.baseUrl ?? '',
      token: runtime?.token ?? '',
      mode: status.mode,
      error: status.error,
      errorCode: status.errorCode
    }
  })

  ipcMain.handle(IPC.engineConfig, (event: IpcMainInvokeEvent) => {
    requireTrusted(event)
    return engineHost?.getConfig() ?? { ...DEFAULT_ENGINE_CONFIG }
  })

  ipcMain.handle(IPC.engineStatus, (event: IpcMainInvokeEvent) => {
    requireTrusted(event)
    return (
      engineHost?.getStatus() ?? {
        mode: 'local',
        connected: false,
        baseUrl: '',
        error: 'engine not started',
        errorCode: 'ENGINE_NOT_STARTED'
      }
    )
  })

  ipcMain.handle(
    IPC.engineTest,
    async (event: IpcMainInvokeEvent, input?: unknown): Promise<EngineTestResult> => {
      requireTrusted(event)
      return probeRemoteInput(input)
    }
  )

  ipcMain.handle(IPC.engineSave, async (event: IpcMainInvokeEvent, input?: unknown) => {
    requireTrusted(event)
    const host = engineHost
    if (host === null) {
      throw new Error('engine host is not ready')
    }
    const result = await host.save(input)
    syncTrustedEngineAndReloadIfNeeded(host.getRuntime())
    return result
  })

  ipcMain.handle(IPC.engineRestart, async (event: IpcMainInvokeEvent) => {
    requireTrusted(event)
    const host = engineHost
    if (host === null) {
      throw new Error('engine host is not ready')
    }
    const status = await host.reload()
    syncTrustedEngineAndReloadIfNeeded(host.getRuntime())
    return status
  })

  const channels = registerIpcHandlers({ getWindow: () => mainWindow })
  return [
    IPC.runtime,
    IPC.engineConfig,
    IPC.engineStatus,
    IPC.engineTest,
    IPC.engineSave,
    IPC.engineRestart,
    ...channels
  ]
}

function syncTrustedEngineAndReloadIfNeeded(runtime: { mode: string; baseUrl: string } | null): void {
  const nextOrigin = runtime?.mode === 'local' ? normalizeLoopbackEngineOrigin(runtime.baseUrl) : null
  setTrustedEngineOrigin(nextOrigin)
  const win = mainWindow
  if (win === null || win.isDestroyed()) {
    return
  }
  const currentUrl = win.webContents.getURL()
  const devServerUrl = process.env.VITE_DEV_SERVER_URL ?? process.env.ELECTRON_RENDERER_URL
  if (
    /^https?:\/\//i.test(currentUrl) &&
    !isTrustedUrl(currentUrl, { devServerUrl, engineOrigin: nextOrigin })
  ) {
    setImmediate(() => {
      if (!win.isDestroyed()) {
        void loadRenderer(win, false, {})
      }
    })
  }
}

/**
 * 设置页「测试连接」：按远程模式校验后真实探测。
 * 只接受 {url, token} 两个字段，其余一律忽略；URI 里的 userinfo 会被判非法。
 */
function probeRemoteInput(input: unknown): Promise<EngineTestResult> {
  const config = normalizeEngineConfig(input)
  const remote = { ...config, mode: 'remote' as const }
  const problem = engineConfigProblem(remote)
  if (problem !== null) {
    return Promise.resolve({ ok: false, status: null, latencyMs: 0, message: problem })
  }
  return probeEngine({ url: remote.url, token: remote.token })
}

function webPreferences(): Electron.WebPreferences {
  return {
    preload: join(__dirname, '../preload/preload.js'),
    contextIsolation: true,
    nodeIntegration: false,
    sandbox: false
  }
}

function overlayOptions(): Electron.TitleBarOverlay {
  const palette = themePalette(nativeTheme.shouldUseDarkColors)
  return { color: palette.titlebar, symbolColor: palette.symbol, height: TITLEBAR_HEIGHT }
}

async function probeEngineWebUi(baseUrl: string): Promise<boolean> {
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), 1500)
  try {
    const response = await fetch(`${baseUrl.replace(/\/+$/, '')}/api/v1/health`, {
      signal: controller.signal
    })
    if (!response.ok) {
      return false
    }
    const body = (await response.json()) as { web_ui?: unknown }
    return body.web_ui === true
  } catch {
    return false
  } finally {
    clearTimeout(timer)
  }
}

async function loadRenderer(
  win: BrowserWindow,
  blank: boolean,
  query: Record<string, string>
): Promise<void> {
  if (blank) {
    setTrustedEngineOrigin(null)
    await win.loadURL('about:blank')
    return
  }
  const devServerUrl = process.env.VITE_DEV_SERVER_URL ?? process.env.ELECTRON_RENDERER_URL
  const search = new URLSearchParams(query).toString()
  if (devServerUrl) {
    setTrustedEngineOrigin(null)
    await win.loadURL(search.length > 0 ? `${devServerUrl}?${search}` : devServerUrl)
    return
  }

  const runtime = engineHost?.getRuntime() ?? null
  if (
    process.env.KOVEN_DESKTOP_USE_LOCAL_UI !== '1' &&
    runtime?.mode === 'local' &&
    runtime.baseUrl &&
    (await probeEngineWebUi(runtime.baseUrl))
  ) {
    const base = runtime.baseUrl.replace(/\/+$/, '')
    const targetUrl = search.length > 0 ? `${base}/?${search}` : `${base}/`
    setTrustedEngineOrigin(base)
    try {
      await win.loadURL(targetUrl)
      return
    } catch (error) {
      console.error(
        `[renderer] engine web_ui load failed, falling back to local bundle: ${
          error instanceof Error ? error.message : String(error)
        }`
      )
    }
  }

  setTrustedEngineOrigin(null)
  const file = join(__dirname, '../renderer/index.html')
  if (search.length > 0) {
    await win.loadFile(file, { query })
  } else {
    await win.loadFile(file)
  }
}

interface WindowOverrides {
  /** 是否在 ready-to-show 后显示；默认 true。 */
  show?: boolean
  /** 截图窗口用：让 1440×900 指内容区而非外框。 */
  useContentSize?: boolean
  /** 冒烟用白屏窗口（about:blank），不依赖 renderer 构建产物。 */
  blank?: boolean
  query?: Record<string, string>
}

/** 关闭时保存：最大化时 ``getNormalBounds()`` 给出还原后的坐标。 */
function persistWindowState(win: BrowserWindow): void {
  if (win.isDestroyed()) {
    return
  }
  try {
    const state: WindowState = {
      version: 1,
      bounds: win.getNormalBounds(),
      isMaximized: win.isMaximized()
    }
    writeWindowState(windowStatePath(), state)
  } catch (error) {
    // 持久化失败不能阻止窗口关闭；只记录（不含 token/路径隐私以外的内容）。
    console.error(
      `[window-state] failed to save: ${error instanceof Error ? error.message : String(error)}`
    )
  }
}

async function createWindow(
  resolved: ResolvedWindowState,
  overrides: WindowOverrides = {}
): Promise<BrowserWindow> {
  // Renderer 的 `koven-theme` 在首帧前可能来不及通过 IPC 落到 nativeTheme；
  // 启动时先读上次写下的偏好（没有就按设计稿默认深色），避免标题栏白条。
  try {
    const saved = readFileSync(`${app.getPath('userData')}/theme-source.json`, 'utf8').trim()
    nativeTheme.themeSource = saved === 'light' || saved === 'dark' || saved === 'system' ? saved : 'dark'
  } catch {
    nativeTheme.themeSource = 'dark'
  }
  const palette = themePalette(nativeTheme.shouldUseDarkColors)
  const bounds: Rect = resolved.state.bounds
  const options: BrowserWindowConstructorOptions = {
    x: bounds.x,
    y: bounds.y,
    width: bounds.width,
    height: bounds.height,
    minWidth: 1024,
    minHeight: 720,
    show: false,
    title: 'Koven',
    titleBarStyle: 'hidden',
    titleBarOverlay: overlayOptions(),
    backgroundColor: palette.canvas,
    useContentSize: overrides.useContentSize === true,
    webPreferences: webPreferences()
  }

  const win = new BrowserWindow(options)
  // 外链（OAuth 登录页、文档）交给系统默认浏览器：内置窗口没有用户的登录态，
  // 用户也没法在那里用已保存的账号/密码管理器。真机 2026-12-05：点「登录」弹出的是
  // Koven 自己的浏览器窗口，登录页里凭据工作室的账号全都不在。
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:\/\//i.test(url)) {
      void shell.openExternal(url)
    }
    return { action: 'deny' }
  })
  win.webContents.on('will-navigate', (event, url) => {
    // Allow same-origin navigation inside the app; open external http(s) URLs in the system browser.
    const current = win.webContents.getURL()
    if (url !== current && /^https?:\/\//i.test(url) && !isSameHttpOrigin(url, current)) {
      event.preventDefault()
      void shell.openExternal(url)
    }
  })

  win.once('ready-to-show', () => {
    if (resolved.state.isMaximized) {
      win.maximize()
    }
    if (overrides.show !== false) {
      win.show()
    }
  })
  win.on('close', () => {
    persistWindowState(win)
  })
  win.on('closed', () => {
    if (mainWindow === win) {
      mainWindow = null
    }
  })
  // 渲染进程崩溃 / 失去响应：主进程仍活着，先把事实写进本机日志（不联网），
  // 用户随后可在 设置 → 通用 → 导出诊断日志 里一并带出。
  win.webContents.on('render-process-gone', (_event, details) => {
    appendRendererCrashLog({
      kind: 'render-process-gone',
      message: `renderer gone: ${details.reason} (exitCode=${details.exitCode})`,
      source: 'webContents'
    })
  })
  win.on('unresponsive', () => {
    appendRendererCrashLog({
      kind: 'renderer-unresponsive',
      message: 'renderer became unresponsive',
      source: 'BrowserWindow'
    })
  })

  await loadRenderer(win, overrides.blank === true, overrides.query ?? {})
  return win
}

async function stopSidecar(): Promise<void> {
  const host = engineHost
  if (host === null) {
    return
  }
  await host.stop()
}

/** 幂等退出：确保 Sidecar 先停、再真正 quit。 */
async function quitGracefully(code = 0): Promise<void> {
  if (quitting) {
    return
  }
  quitting = true
  try {
    await stopSidecar()
  } finally {
    if (code === 0) {
      app.quit()
    } else {
      app.exit(code)
    }
  }
}

function delay(ms: number): Promise<void> {
  return new Promise((done) => setTimeout(done, ms))
}

// ---------------------------------------------------------------------------
// 冒烟 1：P1-02 链路（sidecar READY → health 200 → 无 token 401）
// ---------------------------------------------------------------------------

async function runSmoke(): Promise<void> {
  let win: BrowserWindow | null = null
  try {
    win = await createWindow(
      resolveWindowState(null, screen.getAllDisplays(), screen.getPrimaryDisplay()),
      { show: false, blank: true }
    )
    const runtime = engineHost?.getRuntime() ?? null
    if (runtime === null) {
      throw new Error('engine runtime missing after EngineHost.start()')
    }
    if (runtime.mode === 'local' && runtime.token.length !== 64) {
      throw new Error(`token length is ${runtime.token.length}, expected 64`)
    }

    const healthResponse = await fetch(`${runtime.baseUrl}/api/v1/health`)
    const healthBody = (await healthResponse.json()) as { status?: unknown }
    if (healthResponse.status !== 200 || healthBody.status !== 'ok') {
      throw new Error(
        `health check failed: status=${healthResponse.status} body=${JSON.stringify(healthBody)}`
      )
    }

    const unauthorizedResponse = await fetch(`${runtime.baseUrl}/api/v1/projects`, {
      method: 'GET'
    })
    if (unauthorizedResponse.status !== 401) {
      throw new Error(
        `unauthenticated /api/v1/projects returned ${unauthorizedResponse.status}, expected 401`
      )
    }

    // 唯一一行 stdout：机器可读，供 CI / 无 GUI 环境断言。
    const smokeResult = {
      ready: true,
      health: healthResponse.status,
      unauthorized: unauthorizedResponse.status,
      tokenLen: runtime.token.length
    }
    console.log(JSON.stringify(smokeResult))
    writeSmokeResult(smokeResult)

    await finishSmoke(win, 0)
  } catch (error) {
    await failSmoke(win, error)
  }
}

// ---------------------------------------------------------------------------
// 冒烟 2：P1-03 窗口壳自测
// ---------------------------------------------------------------------------

/**
 * 剪贴板兜底桥验证：
 * 2×2 BGRA 位图 → ``toPNG()`` → ``nativeImage.createFromBuffer`` 解码 →
 * ``clipboard.write`` 写入 → 自己的 ``readImageAsPng()``，断言 PNG 签名与字节数 > 0。
 *
 * 注：Electron 45 的 clipboard 已改为异步 W3C API（``write/read`` + ``ClipboardItem``），
 * 不再提供 ``writeImage``；写回路径随之使用规范 API。
 */
async function verifyClipboardBridge(): Promise<number> {
  const pixels = [
    [0, 0, 255, 255], // 红 (BGRA)
    [0, 255, 0, 255], // 绿
    [255, 0, 0, 255], // 蓝
    [255, 255, 255, 255] // 白
  ]
  const bitmap = Buffer.alloc(2 * 2 * 4)
  pixels.forEach((pixel, index) => {
    bitmap.set(pixel, index * 4)
  })

  const source = nativeImage.createFromBitmap(bitmap, { width: 2, height: 2, scaleFactor: 1 })
  if (source.isEmpty()) {
    throw new Error('nativeImage.createFromBitmap produced an empty image')
  }
  const png = source.toPNG()
  const decoded = nativeImage.createFromBuffer(png)
  if (decoded.isEmpty()) {
    throw new Error('nativeImage.createFromBuffer rejected the generated 2x2 PNG')
  }

  await clipboard.write([
    new ClipboardItem({ 'image/png': new Blob([new Uint8Array(png)], { type: 'image/png' }) })
  ])
  try {
    const bytes = await readImageAsPng()
    if (bytes === null) {
      throw new Error('readImageAsPng() returned null after clipboard.write()')
    }
    if (bytes.length <= 0) {
      throw new Error('readImageAsPng() returned 0 bytes')
    }
    const signature = [bytes[0], bytes[1], bytes[2], bytes[3]]
    if (signature[0] !== 0x89 || signature[1] !== 0x50 || signature[2] !== 0x4e || signature[3] !== 0x47) {
      throw new Error(`readImageAsPng() did not return a PNG header: ${signature.join(',')}`)
    }
    return bytes.length
  } finally {
    clipboard.clear()
  }
}

function requireChannels(channels: readonly string[], required: readonly string[]): void {
  const missing = required.filter((channel) => !channels.includes(channel))
  if (missing.length > 0) {
    throw new Error(`IPC channels not registered: ${missing.join(', ')}`)
  }
}

async function runSmokeWindowState(): Promise<void> {
  let win: BrowserWindow | null = null
  try {
    const statePath = windowStatePath()
    // 1) 先写一份"显示器外"的旧坐标，模拟拔掉副屏后的残留状态。
    writeWindowState(statePath, {
      version: 1,
      bounds: { x: 99_999, y: -50_000, width: 1440, height: 900 },
      isMaximized: true
    })

    const displays = screen.getAllDisplays()
    const primary = screen.getPrimaryDisplay()
    const resolved = readWindowState(statePath, displays, primary)

    if (!resolved.restored) {
      throw new Error('windowStateRestored=false: window_state.json was not used')
    }
    if (!resolved.clamped) {
      throw new Error('outOfBoundsClamped=false: out-of-bounds bounds were not clamped')
    }
    const restoredRatio = visibleRatio(resolved.state.bounds, displays)
    if (restoredRatio < MIN_VISIBLE_RATIO) {
      throw new Error(
        `clamped bounds still only ${(restoredRatio * 100).toFixed(1)}% visible (< 30%)`
      )
    }

    // 2) 用恢复结果建一个真实（但隐藏）的 BrowserWindow，验证窗口系统也接受该几何。
    win = await createWindow(resolved, { show: false, blank: true })
    const actual = win.getBounds()
    const actualRatio = visibleRatio(actual, displays)
    if (actualRatio < MIN_VISIBLE_RATIO) {
      throw new Error(
        `BrowserWindow bounds are ${(actualRatio * 100).toFixed(1)}% visible after restore`
      )
    }

    // 3) 剪贴板兜底桥。
    const clipboardPngBytes = await verifyClipboardBridge()

    // 4) IPC 注册表。
    requireChannels(registeredChannels, [...P1_03_CHANNELS, IPC.runtime])

    console.log(
      JSON.stringify({
        windowStateRestored: resolved.restored,
        outOfBoundsClamped: resolved.clamped,
        clipboardPngBytes,
        ipcRegistered: registeredChannels,
        titlebarHeight: TITLEBAR_HEIGHT,
        overlayReservedPx: WINDOW_CONTROLS_RESERVED_PX
      })
    )

    // 关闭前落盘：留下"归位后"的真实状态，供人工检查文件内容。
    persistWindowState(win)
    await finishSmoke(win, 0)
  } catch (error) {
    await failSmoke(win, error)
  }
}

// ---------------------------------------------------------------------------
// 冒烟 3：截 1440×900 标题栏验收图
// ---------------------------------------------------------------------------

interface TitlebarMetrics {
  titlebarHeight: number | null
  overlayReservedPx: number | null
  viewport: { width: number; height: number }
}

/** 轮询直到页面出现某个选择器（数据加载/React 挂载都靠它，而不是盲等）。 */
async function waitForSelector(win: BrowserWindow, selector: string, timeoutMs: number): Promise<boolean> {
  const deadline = Date.now() + timeoutMs
  const script = `!!document.querySelector(${JSON.stringify(selector)})`
  while (Date.now() < deadline) {
    const found = (await win.webContents.executeJavaScript(script)) as boolean
    if (found) {
      return true
    }
    await delay(120)
  }
  return false
}

async function runSmokeScreenshot(): Promise<void> {
  let win: BrowserWindow | null = null
  try {
    const primary = screen.getPrimaryDisplay()
    const bounds = centerIn(primary.workArea, { width: 1440, height: 900 })
    const resolved: ResolvedWindowState = {
      state: { version: 1, bounds, isMaximized: false },
      restored: false,
      clamped: false,
      originalVisibleRatio: 1,
      source: 'default'
    }

    win = await createWindow(resolved, {
      show: true,
      useContentSize: true,
      query: { titlebarDebug: '1' }
    })
    // 等 React 挂载 + 字体/阴影稳定；固定等待比轮询更可复现。
    await delay(800)

    const metrics = (await win.webContents.executeJavaScript(`(() => {
      const tb = document.querySelector('[data-ds-titlebar]')
      const reserved = document.querySelector('[data-ds-titlebar-reserved]')
      return {
        titlebarHeight: tb ? Math.round(tb.getBoundingClientRect().height) : null,
        overlayReservedPx: reserved ? Math.round(reserved.getBoundingClientRect().width) : null,
        viewport: { width: window.innerWidth, height: window.innerHeight }
      }
    })()`)) as TitlebarMetrics

    if (metrics.titlebarHeight !== TITLEBAR_HEIGHT) {
      throw new Error(`titlebar measured ${String(metrics.titlebarHeight)}px, expected ${TITLEBAR_HEIGHT}px`)
    }
    if (metrics.overlayReservedPx === null || metrics.overlayReservedPx < WINDOW_CONTROLS_RESERVED_PX) {
      throw new Error(
        `window controls reserved ${String(metrics.overlayReservedPx)}px, expected >= ${WINDOW_CONTROLS_RESERVED_PX}px`
      )
    }

    // 证据图要干净：先量完度量，再把调试用的留白标注与内部测试数据隐藏。
    await win.webContents.executeJavaScript(`(() => {
      const reserved = document.querySelector('[data-ds-titlebar-reserved]')
      if (reserved instanceof HTMLElement) reserved.style.display = 'none'
      const feed = document.querySelector('.ds-feed, .ds-transcript, [data-ds-feed]')
      if (feed instanceof HTMLElement) feed.scrollTop = 0
      return true
    })()`)

    const captured = await win.webContents.capturePage()
    if (captured.isEmpty()) {
      throw new Error('capturePage() returned an empty image')
    }
    const png = captured.resize({ width: 1440, height: 900 }).toPNG()
    const screenshotsDir = join(findRepoRoot(), 'docs', 'design', 'od', 'screenshots')
    mkdirSync(screenshotsDir, { recursive: true })
    // P4-03：三栏骨架 1440×900 证据帧（P1-03 的 titlebar 指标仍在本函数校验）。
    const shellPath = join(screenshotsDir, 'p4-03-shell.png')
    writeFileSync(shellPath, png)

    // P4-04b：等工作台（或首次引导）真正渲染出来再截第二张，
    // 否则截到的是 loading 白屏，密度验收没有意义。
    const ready = await waitForSelector(win, '.ds-workbench, [data-testid="empty-onboarding"]', 12_000)
    if (!ready) {
      throw new Error('workbench never rendered (no .ds-workbench / onboarding) within 12s')
    }
    await delay(1200)
    // 截前再滚一次到顶：React 可能在首帧后把 feed 追到底部，证据图会切掉第一条消息。
    await win.webContents.executeJavaScript(`(() => {
      const feed = document.querySelector('.ds-feed')
      if (feed instanceof HTMLElement) feed.scrollTop = 0
      return true
    })()`)
    await delay(250)
    const workbenchShot = await win.webContents.capturePage()
    if (workbenchShot.isEmpty()) {
      throw new Error('capturePage() returned an empty workbench image')
    }
    const workbenchPath = join(screenshotsDir, 'p4-04b-workbench.png')
    writeFileSync(workbenchPath, workbenchShot.resize({ width: 1440, height: 900 }).toPNG())

    // P4-06：配置中心三页证据图（?settings=1 打开，再逐页点击），每张 1440×900。
    const configShots: string[] = []
    await loadRenderer(win, false, { settings: '1' })
    const settingsReady = await waitForSelector(win, '.kv-settings', 12_000)
    if (!settingsReady) {
      throw new Error('settings center never rendered within 12s')
    }
    await delay(600)
    const targets = [
      { tab: 'models', file: 'p4-06-config-models.png', ready: '.ds-cfg-table__row', index: 1 },
      { tab: 'roles', file: 'p4-06-config-roles.png', ready: '.ds-role-card', index: 2 },
      { tab: 'extensions', file: 'p4-06-config-extensions.png', ready: '.ds-ext-card', index: 3 }
    ] as const
    for (const target of targets) {
      await win.webContents.executeJavaScript(`(() => {
        const tabs = document.querySelectorAll('.kv-nav__scroll [role="tab"]')
        const entry = tabs[${target.index}]
        if (entry instanceof HTMLElement) entry.click()
        return tabs.length
      })()`)
      const switched = await waitForSelector(
        win,
        `.kv-settings[data-settings-tab="${target.tab}"]`,
        5_000
      )
      if (!switched) {
        throw new Error(`settings tab ${target.tab} did not activate`)
      }
      const dataReady = await waitForSelector(win, target.ready, 12_000)
      if (!dataReady) {
        throw new Error(`settings tab ${target.tab} rendered no data`)
      }
      await delay(700)
      const shot = await win.webContents.capturePage()
      if (shot.isEmpty()) {
        throw new Error(`capturePage() returned an empty ${target.tab} image`)
      }
      const targetPath = join(screenshotsDir, target.file)
      writeFileSync(targetPath, shot.resize({ width: 1440, height: 900 }).toPNG())
      configShots.push(`docs/design/od/screenshots/${target.file}`)
    }

    // B-D1b：模型页预设列表证据图（表格 / 展开 / 自定义入口）。
    const presetShots: string[] = []
    const modelsTab = await win.webContents.executeJavaScript(`(() => {
      const tabs = document.querySelectorAll('.kv-nav__scroll [role="tab"]')
      const entry = tabs[1]
      if (entry instanceof HTMLElement) entry.click()
      return true
    })()`)
    if (!modelsTab) {
      throw new Error('models tab could not be selected for B-D1b screenshots')
    }
    const modelsReady = await waitForSelector(
      win,
      '.kv-settings[data-settings-tab="models"] .ds-cfg-table__row',
      12_000
    )
    if (!modelsReady) {
      throw new Error('models table rendered no provider rows within 12s')
    }
    const resetScroll = `(() => {
      const page = document.querySelector('.ds-cfg-page--models')
      if (page instanceof HTMLElement) page.scrollTop = 0
      const list = document.querySelector('.ds-cfg-preset-list')
      if (list instanceof HTMLElement) list.scrollTop = 0
      return true
    })()`
    await win.webContents.executeJavaScript(resetScroll)
    await delay(500)
    const tableShot = await win.webContents.capturePage()
    const tablePath = join(screenshotsDir, 'b-d1b-models-table.png')
    writeFileSync(tablePath, tableShot.resize({ width: 1440, height: 900 }).toPNG())
    presetShots.push('docs/design/od/screenshots/b-d1b-models-table.png')

    await win.webContents.executeJavaScript(`(() => {
      const toggle = document.querySelector('[data-action="toggle-presets"]')
      if (toggle instanceof HTMLElement) toggle.click()
      return true
    })()`)
    const presetReady = await waitForSelector(win, '.ds-cfg-preset-item[data-preset-id="deepseek"]', 8_000)
    if (!presetReady) {
      throw new Error('preset list rendered no deepseek row within 8s')
    }
    await win.webContents.executeJavaScript(`(() => {
      const head = document.querySelector('[data-preset-id="deepseek"] .ds-cfg-preset-row__head')
      if (head instanceof HTMLElement) head.click()
      return true
    })()`)
    const expandedReady = await waitForSelector(win, '[data-preset-id="deepseek"] .ds-cfg-preset-expand', 5_000)
    if (!expandedReady) {
      throw new Error('deepseek preset did not expand within 5s')
    }
    await win.webContents.executeJavaScript(resetScroll)
    await delay(500)
    const expandedShot = await win.webContents.capturePage()
    const expandedPath = join(screenshotsDir, 'b-d1b-preset-expanded.png')
    writeFileSync(expandedPath, expandedShot.resize({ width: 1440, height: 900 }).toPNG())
    presetShots.push('docs/design/od/screenshots/b-d1b-preset-expanded.png')

    await win.webContents.executeJavaScript(`(() => {
      const head = document.querySelector('[data-preset-id="custom"] .ds-cfg-preset-row__head')
      if (head instanceof HTMLElement) head.click()
      return true
    })()`)
    const customReady = await waitForSelector(win, '[data-preset-id="custom"] .ds-cfg-preset-expand', 5_000)
    if (!customReady) {
      throw new Error('custom preset did not expand within 5s')
    }
    await win.webContents.executeJavaScript(resetScroll)
    await delay(400)
    const customShot = await win.webContents.capturePage()
    const customPath = join(screenshotsDir, 'b-d1b-preset-custom.png')
    writeFileSync(customPath, customShot.resize({ width: 1440, height: 900 }).toPNG())
    presetShots.push('docs/design/od/screenshots/b-d1b-preset-custom.png')

    console.log(
      JSON.stringify({
        screenshot: 'docs/design/od/screenshots/p4-03-shell.png',
        workbench: 'docs/design/od/screenshots/p4-04b-workbench.png',
        configScreenshots: configShots,
        presetScreenshots: presetShots,
        workbenchRendered: ready,
        titlebarHeight: metrics.titlebarHeight,
        overlayReservedPx: metrics.overlayReservedPx,
        viewport: metrics.viewport,
        pngBytes: png.length
      })
    )

    await finishSmoke(win, 0)
  } catch (error) {
    await failSmoke(win, error)
  }
}

async function finishSmoke(win: BrowserWindow | null, code: number): Promise<void> {
  try {
    await stopSidecar()
  } catch {
    // 清理路径不掩盖退出码。
  }
  if (win !== null && !win.isDestroyed()) {
    win.destroy()
  }
  quitting = true
  if (code === 0) {
    app.quit()
  } else {
    app.exit(code)
  }
}

async function failSmoke(win: BrowserWindow | null, error: unknown): Promise<void> {
  const message = error instanceof Error ? error.message : String(error)
  console.error(`[smoke] FAILED: ${message}`)
  writeSmokeResult({ ready: false, error: message })
  await finishSmoke(win, 1)
}

// ---------------------------------------------------------------------------
// 生命周期
// ---------------------------------------------------------------------------

void app.whenReady().then(async () => {
  registeredChannels = registerIpc()

  // 本地引擎解析/自动安装都要知道这两个路径：安装目录里的 resources 与用户数据根。
  const resourcesPath = app.isPackaged ? process.resourcesPath : null
  const localAppData = localAppDataPath()

  engineHost = new EngineHost({
    configPath: engineConfigPath(app.getPath('userData')),
    startSidecar: () =>
      startSidecar({
        packaged: app.isPackaged,
        resourcesPath: resourcesPath ?? undefined,
        localAppData
      }),
    log: (message) => console.error(`[engine] ${message}`)
  })
  let engineStatus = await engineHost.start()

  // 首次启动发现机器上既没有 koven CLI 也没有随包 sidecar：自动装一次 CLI
  // （pipx → 随包 wheel 建用户 venv → CLI-INSTALL.txt），装成功就重连。
  // 冒烟/开发态跳过：不能为了装 CLI 把 CI 卡十几分钟，也不能改开发者机器。
  if (!engineStatus.connected && engineStatus.errorCode === ENGINE_CLI_MISSING) {
    if (SMOKE || !app.isPackaged) {
      console.error(`[engine] ${engineStatus.error ?? 'CLI missing'}（跳过自动安装）`)
    } else {
      const install = await autoInstallCli({
        resourcesPath,
        localAppData,
        log: (message) => console.error(`[engine] ${message}`)
      })
      if (install.ok) {
        engineStatus = await engineHost.reload()
      }
    }
  }

  if (!engineStatus.connected) {
    const message = engineStatus.error ?? 'unknown engine error'
    console.error(`[engine] failed to start: ${message}`)
    if (SMOKE) {
      app.exit(1)
      return
    }
    // 远程模式不阻塞启动：窗口照常打开，渲染层的每个 REST 调用都会拿到明确错误；
    // 本地模式沿用原来的阻塞提示（找不到 CLI / sidecar 崩溃属于配置问题）。
    if (engineStatus.mode === 'local') {
      const hint =
        engineStatus.errorCode === ENGINE_CLI_MISSING
          ? `\n\nCLI 自动安装没有成功。可按提示手动安装后重启 App；详见 ${join(localAppData, 'Koven', 'CLI-INSTALL.txt')}`
          : '\n\n诊断日志：logs/sidecar-crash.log'
      dialog.showErrorBox('后端引擎启动失败', `${message}${hint}`)
    }
  }

  if (SMOKE_LEVEL === 1) {
    await runSmoke()
    return
  }
  if (SMOKE_LEVEL === 2) {
    await runSmokeWindowState()
    return
  }
  if (SMOKE_LEVEL >= 3) {
    await runSmokeScreenshot()
    return
  }

  const resolved = readWindowState(windowStatePath(), screen.getAllDisplays(), screen.getPrimaryDisplay())
  mainWindow = await createWindow(resolved)

  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) {
      void createWindow(
        readWindowState(windowStatePath(), screen.getAllDisplays(), screen.getPrimaryDisplay())
      ).then((win) => {
        mainWindow = win
      })
    }
  })
})

// 系统主题切换时同步原生窗口按钮底色/符号色（titleBarOverlay 跟随主题）。
nativeTheme.on('updated', () => {
  const win = mainWindow
  if (win === null || win.isDestroyed()) {
    return
  }
  try {
    win.setTitleBarOverlay(overlayOptions())
    win.setBackgroundColor(themePalette(nativeTheme.shouldUseDarkColors).canvas)
  } catch (error) {
    console.error(
      `[theme] failed to update title bar overlay: ${error instanceof Error ? error.message : String(error)}`
    )
  }
})

app.on('window-all-closed', () => {
  if (SMOKE) {
    return
  }
  if (process.platform !== 'darwin') {
    void quitGracefully(0)
  }
})

// Ctrl+C / 其他路径触发的 app.quit 也先停 Sidecar；quitting 置位后二次触发直接放行。
app.on('before-quit', (event) => {
  if (quitting || engineHost === null || !engineHost.hasSidecar()) {
    return
  }
  event.preventDefault()
  void quitGracefully(0)
})
