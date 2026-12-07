/**
 * 原生能力 IPC 白名单（P1-03）。
 *
 * 通道：
 * - ``dialog:pickDirectory``   openDirectory + createDirectory，返回真实绝对路径；
 * - ``shell:openInExplorer``   目录用 ``shell.openPath``，文件用 ``showItemInFolder``；
 * - ``shell:openInTerminal``   Windows 默认 ``cmd.exe /k``，cwd 指向目标目录；
 * - ``clipboard:readImageAsPng`` 网页 ``paste`` 拿不到 ``CF_DIB`` 时的主进程兜底，
 *   ``clipboard.readImage().toPNG()`` 返回无损 PNG ``Uint8Array``（空剪贴板 → null）。
 *
 * 安全边界：
 * - **每个通道**都先过 ``isTrustedSender()``：只认 ``file://`` 或 electron-vite dev
 *   server 的 frame，任意 WebContents / iframe 一律拒绝；
 * - 路径参数必须是非空**绝对路径**且真实存在，否则直接返回 false，绝不做相对路径
 *   解析（防止渲染层用 ``../../`` 探测进程 cwd 之外的位置）。
 *
 * 旧通道 ``ds:pickDirectory`` / ``ds:openInExplorer``（P1-02 preload 原名）保留为别名，
 * 语义完全一致，只有通道名不同。
 */

import { spawn } from 'node:child_process'
import { statSync, writeFileSync } from 'node:fs'
import { isAbsolute, join, resolve } from 'node:path'
import { app, BrowserWindow, clipboard, dialog, ipcMain, nativeTheme, shell } from 'electron'
import type { IpcMainInvokeEvent, OpenDialogOptions, SaveDialogOptions } from 'electron'
import { appendRendererCrashLog } from './crash_log'
import { IPC, LEGACY_IPC } from '../shared/ipc'
import type { ThemeSource } from '../shared/ipc'
import { TITLEBAR_HEIGHT, themePalette } from '../shared/titlebar'
import { isTrustedUrl, normalizeLoopbackEngineOrigin } from '../shared/trusted_origin'

export { IPC, LEGACY_IPC, isTrustedUrl }

/** 冒烟自检用：模块实际注册的通道全集。 */
export const P1_03_CHANNELS: readonly string[] = [
  IPC.pickDirectory,
  IPC.openInExplorer,
  IPC.openInTerminal,
  IPC.readClipboardImage,
  LEGACY_IPC.pickDirectory,
  LEGACY_IPC.openInExplorer
]

let trustedEngineOrigin: string | null = null

/** Record or clear the active loopback engine HTTP origin allowed to invoke native IPC. */
export function setTrustedEngineOrigin(baseUrl: string | null): void {
  trustedEngineOrigin = normalizeLoopbackEngineOrigin(baseUrl)
}

/**
 * Only allow local `file://` pages, Electron-Vite dev server, or the active local engine HTTP origin.
 */
export function isTrustedSender(event: IpcMainInvokeEvent): boolean {
  const devServerUrl = process.env.VITE_DEV_SERVER_URL ?? process.env.ELECTRON_RENDERER_URL
  return isTrustedUrl(event.senderFrame?.url ?? '', {
    devServerUrl,
    engineOrigin: trustedEngineOrigin
  })
}

/** 不受信任的 frame 直接抛错（渲染层 Promise reject），不静默忽略。 */
export function requireTrusted(event: IpcMainInvokeEvent): void {
  if (!isTrustedSender(event)) {
    throw new Error('IPC sender is not a trusted local renderer')
  }
}

interface InspectedPath {
  path: string
  isDirectory: boolean
}

/** 非空绝对路径 + 真实存在；其余一律 null。 */
function inspectPath(input: unknown): InspectedPath | null {
  if (typeof input !== 'string') {
    return null
  }
  const trimmed = input.trim()
  if (trimmed.length === 0 || trimmed.includes('\0') || !isAbsolute(trimmed)) {
    return null
  }
  const absolute = resolve(trimmed)
  try {
    const info = statSync(absolute)
    return { path: absolute, isDirectory: info.isDirectory() }
  } catch {
    return null
  }
}

/** 诊断包上限：防止渲染层误传巨大二进制把主进程写爆。 */
const MAX_SAVE_BYTES = 64 * 1024 * 1024

/** 默认文件名只取 basename 并去掉 Windows 非法字符；始终以 .zip 结尾。 */
function safeZipName(input: unknown): string {
  const raw = typeof input === 'string' ? input : ''
  const base = raw.split(/[\\/]/).pop() ?? ''
  const cleaned = base.replace(/[<>:"/\\|?*\u0000-\u001f]/g, '_').trim()
  if (cleaned.length === 0) {
    return 'koven-diagnostics.zip'
  }
  return cleaned.toLowerCase().endsWith('.zip') ? cleaned : `${cleaned}.zip`
}

/** 保存二进制到用户通过原生对话框选择的位置；取消时 saved=false。 */
async function saveBinaryFile(
  event: IpcMainInvokeEvent,
  input: unknown,
  parentWindow: () => BrowserWindow | null
): Promise<{ saved: boolean; path: string | null }> {
  requireTrusted(event)
  if (typeof input !== 'object' || input === null) {
    throw new Error('invalid saveFile payload')
  }
  const record = input as Record<string, unknown>
  const data = record.data
  if (!(data instanceof Uint8Array) || data.byteLength === 0 || data.byteLength > MAX_SAVE_BYTES) {
    throw new Error('invalid saveFile data')
  }
  const options: SaveDialogOptions = {
    title: '保存诊断日志',
    defaultPath: join(app.getPath('downloads'), safeZipName(record.defaultName)),
    filters: [{ name: 'Zip', extensions: ['zip'] }],
    properties: ['createDirectory', 'showOverwriteConfirmation']
  }
  const win = parentWindow()
  const result = win
    ? await dialog.showSaveDialog(win, options)
    : await dialog.showSaveDialog(options)
  if (result.canceled || !result.filePath) {
    return { saved: false, path: null }
  }
  writeFileSync(result.filePath, Buffer.from(data))
  return { saved: true, path: result.filePath }
}

/**
 * 读取系统剪贴板图片并编码为 PNG。
 *
 * Electron 45 已移除同步的 ``clipboard.readImage()/toPNG()``，改为 W3C 风格的
 * ``clipboard.read()`` + ``ClipboardItem.getType('image/png')``。这里先探测旧 API
 * （存在则走卡片要求的 ``readImage().toPNG()`` 无损路径），否则走新 API：
 * 平台剪贴板的 ``CF_DIB`` 会被 Chromium 规范化为 ``image/png``。
 *
 * 空剪贴板（或只有文本/文件列表）返回 null；绝不返回零字节数组。
 */
export async function readImageAsPng(): Promise<Uint8Array | null> {
  const legacyRead = (clipboard as unknown as { readImage?: () => Electron.NativeImage }).readImage
  if (typeof legacyRead === 'function') {
    const image = legacyRead.call(clipboard)
    if (image.isEmpty()) {
      return null
    }
    const png = image.toPNG()
    // 拷贝到独立 Uint8Array：Buffer 可能是共享 pool 的切片，跨 IPC 前先解耦。
    return png.length > 0 ? new Uint8Array(png) : null
  }

  const items = await clipboard.read()
  for (const item of items) {
    if (!item.types.includes('image/png')) {
      continue
    }
    const blob = (await item.getType('image/png')) as Blob
    const buffer = Buffer.from(await blob.arrayBuffer())
    return buffer.length > 0 ? new Uint8Array(buffer) : null
  }
  return null
}

export interface IpcHandlerDeps {
  /** 当前主窗口（对话框父窗口）；没有窗口时退回无父窗口的对话框。 */
  getWindow?: () => BrowserWindow | null
}

/**
 * 注册 P1-03 的全部原生通道，返回实际注册的通道名（供冒烟取证）。
 * 每个 handler 内部都做 ``requireTrusted``，不依赖调用方自觉。
 */
export function registerIpcHandlers(deps: IpcHandlerDeps = {}): string[] {
  const parentWindow = (): BrowserWindow | null => {
    const win = deps.getWindow?.() ?? null
    return win !== null && !win.isDestroyed() ? win : null
  }

  const handle = (channel: string, listener: (event: IpcMainInvokeEvent, arg?: unknown) => unknown): void => {
    // 幂等：重复注册时先摘掉旧 handler，避免 development 热重启抛错。
    ipcMain.removeHandler(channel)
    ipcMain.handle(channel, listener)
  }

  const pickDirectory = async (event: IpcMainInvokeEvent, defaultPath?: unknown): Promise<string | null> => {
    requireTrusted(event)
    const options: OpenDialogOptions = {
      title: '选择本地项目目录',
      properties: ['openDirectory', 'createDirectory']
    }
    if (typeof defaultPath === 'string' && defaultPath.trim().length > 0 && isAbsolute(defaultPath.trim())) {
      options.defaultPath = resolve(defaultPath.trim())
    }
    const win = parentWindow()
    const result = win
      ? await dialog.showOpenDialog(win, options)
      : await dialog.showOpenDialog(options)
    if (result.canceled || result.filePaths.length === 0) {
      return null
    }
    return result.filePaths[0]
  }

  const openInExplorer = async (event: IpcMainInvokeEvent, target?: unknown): Promise<boolean> => {
    requireTrusted(event)
    const inspected = inspectPath(target)
    if (inspected === null) {
      return false
    }
    if (inspected.isDirectory) {
      const error = await shell.openPath(inspected.path)
      return error === ''
    }
    shell.showItemInFolder(inspected.path)
    return true
  }

  const openInTerminal = (event: IpcMainInvokeEvent, target?: unknown): boolean => {
    requireTrusted(event)
    const inspected = inspectPath(target)
    if (inspected === null || !inspected.isDirectory) {
      return false
    }
    const cwd = inspected.path
    const command =
      process.platform === 'win32'
        ? { file: 'cmd.exe', args: ['/k'] }
        : process.platform === 'darwin'
          ? { file: 'open', args: ['-a', 'Terminal', cwd] }
          : { file: 'x-terminal-emulator', args: [] }
    try {
      const child = spawn(command.file, command.args, {
        cwd,
        detached: true,
        stdio: 'ignore',
        windowsHide: false
      })
      child.on('error', () => {
        // 终端启动失败不应拖垮主进程；返回值已表达"已发起"。
      })
      child.unref()
      return true
    } catch {
      return false
    }
  }

  handle(IPC.pickDirectory, pickDirectory)
  handle(LEGACY_IPC.pickDirectory, pickDirectory)
  handle(IPC.openInExplorer, openInExplorer)
  handle(LEGACY_IPC.openInExplorer, openInExplorer)
  handle(IPC.openInTerminal, openInTerminal)
  handle(IPC.readClipboardImage, async (event) => {
    requireTrusted(event)
    return readImageAsPng()
  })
  handle(IPC.saveFile, (event, arg) => saveBinaryFile(event, arg, parentWindow))
  handle(IPC.writeCrashLog, (event, arg) => {
    requireTrusted(event)
    // 只追加本机 JSONL；返回 false 表示参数非法/写盘失败，渲染层无需重试。
    return appendRendererCrashLog(arg)
  })

  // Appearance: mirror the renderer preference into nativeTheme so the native
  // window buttons and `prefers-color-scheme` follow an explicit choice.
  handle(IPC.themeSet, (event, arg?: unknown): ThemeSource => {
    requireTrusted(event)
    if (arg !== 'system' && arg !== 'light' && arg !== 'dark') {
      throw new Error('invalid theme source')
    }
    nativeTheme.themeSource = arg
    try {
      writeFileSync(`${app.getPath('userData')}/theme-source.json`, arg, 'utf8')
    } catch {
      // 偏好写不进去只影响下次启动的原生按钮配色，界面照常。
    }
    const win = parentWindow()
    if (win !== null) {
      const palette = themePalette(nativeTheme.shouldUseDarkColors)
      win.setTitleBarOverlay({
        color: palette.titlebar,
        symbolColor: palette.symbol,
        height: TITLEBAR_HEIGHT
      })
      win.setBackgroundColor(palette.canvas)
    }
    return arg
  })

  return [...P1_03_CHANNELS, IPC.themeSet, IPC.saveFile, IPC.writeCrashLog]
}
