/**
 * Electron 主进程入口（P1-02）。
 *
 * 职责边界（docs/ARCHITECTURE.md §1）：
 * - 应用启动时派生并托管 Python Sidecar，READY 后把 ``{baseUrl, token}`` 经
 *   ``ds:runtime`` IPC 暴露给受控 preload；
 * - 窗口/应用退出前先优雅停掉 Sidecar（不留 python 残留）；
 * - 原生能力白名单：``ds:pickDirectory`` / ``ds:openInExplorer``；
 * - ``DEVSWARM_SMOKE=1`` 时执行无 GUI 冒烟：握手 → health 200 → 无 token 401 →
 *   打印一行 JSON → 退出码 0，失败 ``app.exit(1)``。
 */

import { join } from 'node:path'
import { app, BrowserWindow, dialog, ipcMain, shell } from 'electron'
import type { IpcMainInvokeEvent } from 'electron'
import { startSidecar } from './sidecar'
import type { SidecarHandle } from './sidecar'

const SMOKE = process.env.DEVSWARM_SMOKE === '1' || process.argv.includes('--smoke')

let sidecar: SidecarHandle | null = null
let mainWindow: BrowserWindow | null = null
let quitting = false

/** 只允许本地 file:// 页面或 electron-vite dev server 调用 IPC。 */
function isTrustedSender(event: IpcMainInvokeEvent): boolean {
  const url = event.senderFrame?.url ?? ''
  if (url.startsWith('file://')) {
    return true
  }
  const devServerUrl = process.env.VITE_DEV_SERVER_URL ?? process.env.ELECTRON_RENDERER_URL
  return Boolean(devServerUrl && url.startsWith(devServerUrl))
}

function requireTrusted(event: IpcMainInvokeEvent): void {
  if (!isTrustedSender(event)) {
    throw new Error('IPC sender is not a trusted local renderer')
  }
}

function registerIpc(): void {
  ipcMain.handle('ds:runtime', (event) => {
    requireTrusted(event)
    if (sidecar === null) {
      return null
    }
    return { baseUrl: sidecar.baseUrl, token: sidecar.token }
  })

  ipcMain.handle('ds:pickDirectory', async (event) => {
    requireTrusted(event)
    const options: Electron.OpenDialogOptions = {
      title: '选择本地项目目录',
      properties: ['openDirectory', 'createDirectory']
    }
    const result = mainWindow
      ? await dialog.showOpenDialog(mainWindow, options)
      : await dialog.showOpenDialog(options)
    if (result.canceled || result.filePaths.length === 0) {
      return null
    }
    return result.filePaths[0]
  })

  ipcMain.handle('ds:openInExplorer', (event, target: unknown) => {
    requireTrusted(event)
    if (typeof target !== 'string' || target.trim().length === 0) {
      return false
    }
    shell.showItemInFolder(target)
    return true
  })
}

function webPreferences(): Electron.WebPreferences {
  return {
    preload: join(__dirname, '../preload/preload.js'),
    contextIsolation: true,
    nodeIntegration: false,
    sandbox: false
  }
}

function loadRenderer(win: BrowserWindow): void {
  const devServerUrl = process.env.VITE_DEV_SERVER_URL ?? process.env.ELECTRON_RENDERER_URL
  if (devServerUrl) {
    void win.loadURL(devServerUrl)
  } else {
    void win.loadFile(join(__dirname, '../renderer/index.html'))
  }
}

function createWindow(): BrowserWindow {
  const win = new BrowserWindow({
    width: 1440,
    height: 900,
    minWidth: 1024,
    minHeight: 720,
    show: false,
    title: 'Dev Swarm Desktop',
    webPreferences: webPreferences()
  })

  win.once('ready-to-show', () => {
    win.show()
  })
  win.on('closed', () => {
    if (mainWindow === win) {
      mainWindow = null
    }
  })

  loadRenderer(win)
  return win
}

/** 冒烟用的隐藏窗口：只验证 Electron 与 Sidecar 链路，不依赖 renderer 构建产物。 */
function createHiddenWindow(): BrowserWindow {
  const win = new BrowserWindow({
    width: 640,
    height: 480,
    show: false,
    webPreferences: webPreferences()
  })
  void win.loadURL('about:blank')
  return win
}

async function stopSidecar(): Promise<void> {
  const active = sidecar
  sidecar = null
  if (active !== null) {
    await active.stop()
  }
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

async function runSmoke(): Promise<void> {
  const win = createHiddenWindow()
  try {
    const runtime = sidecar
    if (runtime === null) {
      throw new Error('sidecar handle missing after startSidecar()')
    }
    if (runtime.token.length !== 64) {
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
    console.log(
      JSON.stringify({
        ready: true,
        health: healthResponse.status,
        unauthorized: unauthorizedResponse.status,
        tokenLen: runtime.token.length
      })
    )

    await stopSidecar()
    if (!win.isDestroyed()) {
      win.destroy()
    }
    quitting = true
    app.quit()
  } catch (error) {
    console.error(`[smoke] FAILED: ${error instanceof Error ? error.message : String(error)}`)
    try {
      await stopSidecar()
    } catch {
      // 失败路径尽力清理，不掩盖原始错误。
    }
    if (!win.isDestroyed()) {
      win.destroy()
    }
    quitting = true
    app.exit(1)
  }
}

void app.whenReady().then(async () => {
  registerIpc()

  try {
    sidecar = await startSidecar()
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error)
    console.error(`[sidecar] failed to start: ${message}`)
    if (SMOKE) {
      app.exit(1)
      return
    }
    dialog.showErrorBox('后端引擎启动失败', `${message}\n\n诊断日志：logs/sidecar-crash.log`)
  }

  if (SMOKE) {
    await runSmoke()
    return
  }

  mainWindow = createWindow()
  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) {
      mainWindow = createWindow()
    }
  })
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
  if (quitting || sidecar === null) {
    return
  }
  event.preventDefault()
  void quitGracefully(0)
})
