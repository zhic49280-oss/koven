/**
 * Preload 安全桥（P1-02 收窄 + P1-03 原生能力扩展）。
 *
 * 只通过 ``contextBridge`` 暴露一个**窄接口**给渲染层：
 * - ``getRuntime()``：向主进程取当前引擎的 ``{baseUrl, token, mode, error}``
 *   （本地 token 仅主进程内存；远程 token 来自本机 ``engine.json``）；
 * - ``getEngineConfig()`` / ``getEngineStatus()``：读取引擎引导配置与当前生效状态；
 * - ``saveEngineConfig(config)``：保存 ``{mode,url,token}`` 并立即重连；
 * - ``testEngineConnection({url,token})``：主进程真实探测 ``/api/v1/health``；
 * - ``pickDirectory(defaultPath?)``：原生目录选择（openDirectory + createDirectory）；
 * - ``openInExplorer(path)``：在资源管理器中打开目录 / 定位文件；
 * - ``openInTerminal(path)``：以该目录为 cwd 打开终端（Windows 默认 cmd）；
 * - ``readClipboardImage()``：主进程读取剪贴板图片并返回 PNG ``Uint8Array``，
 *   网页 ``paste`` 拿不到 Windows ``CF_DIB`` 时的无损兜底（空剪贴板 → null）；
 * - ``saveFile({defaultName,data})``：原生保存对话框 + 写入用户选的路径（诊断 zip）；
 * - ``writeCrashLog(entry)``：把渲染层未捕获异常追加到本机 crash 日志（不联网）。
 *
 * 铁律：不暴露 ``require`` / ``process`` / ``ipcRenderer`` 本体或任何 Node 能力；
 * 主窗口必须保持 ``contextIsolation: true``、``nodeIntegration: false``。
 */

import { contextBridge, ipcRenderer } from 'electron'
import type {
  EngineApplyResult,
  EngineConfig,
  EngineMode,
  EngineStatus,
  EngineTestResult,
} from '../shared/engine'
import type { CrashLogEntry } from '../shared/crashLog'
import { IPC } from '../shared/ipc'
import type { ThemeSource } from '../shared/ipc'

export interface DsRuntime {
  baseUrl: string
  token: string
  /** 当前引擎形态；远程不可达时 baseUrl 为空、error 有原因。 */
  mode: EngineMode
  /** 主进程给出的不可用原因（已脱敏）；可用时为 null。 */
  error: string | null
  errorCode: string | null
}

export interface DsBridge {
  getRuntime: () => Promise<DsRuntime | null>
  getEngineConfig: () => Promise<EngineConfig>
  getEngineStatus: () => Promise<EngineStatus>
  saveEngineConfig: (config: EngineConfig) => Promise<EngineApplyResult>
  restartEngine: () => Promise<EngineStatus>
  testEngineConnection: (input: { url: string; token: string }) => Promise<EngineTestResult>
  /** Sync the appearance preference to nativeTheme (native window chrome). */
  setThemeSource: (preference: ThemeSource) => Promise<ThemeSource>
  pickDirectory: (defaultPath?: string) => Promise<string | null>
  openInExplorer: (path: string) => Promise<boolean>
  openInTerminal: (path: string) => Promise<boolean>
  readClipboardImage: () => Promise<Uint8Array | null>
  /** 保存二进制到用户选的位置；用户取消时 `saved=false`。 */
  saveFile: (input: { defaultName: string; data: Uint8Array }) => Promise<SaveFileResult>
  /** 本机 crash 日志追加；参数非法或写盘失败返回 false，不联网。 */
  writeCrashLog: (entry: CrashLogEntry) => Promise<boolean>
}

export interface SaveFileResult {
  saved: boolean
  path: string | null
}

function nonEmptyPath(value: unknown): string | null {
  if (typeof value !== 'string') {
    return null
  }
  const trimmed = value.trim()
  return trimmed.length > 0 ? trimmed : null
}

const bridge: DsBridge = {
  getRuntime: () => ipcRenderer.invoke(IPC.runtime) as Promise<DsRuntime | null>,
  getEngineConfig: () => ipcRenderer.invoke(IPC.engineConfig) as Promise<EngineConfig>,
  getEngineStatus: () => ipcRenderer.invoke(IPC.engineStatus) as Promise<EngineStatus>,
  saveEngineConfig: (config: EngineConfig) =>
    ipcRenderer.invoke(IPC.engineSave, config) as Promise<EngineApplyResult>,
  restartEngine: () => ipcRenderer.invoke(IPC.engineRestart) as Promise<EngineStatus>,
  testEngineConnection: (input: { url: string; token: string }) =>
    ipcRenderer.invoke(IPC.engineTest, input) as Promise<EngineTestResult>,
  setThemeSource: (preference: ThemeSource) =>
    ipcRenderer.invoke(IPC.themeSet, preference) as Promise<ThemeSource>,
  pickDirectory: (defaultPath?: string) => {
    const hint = nonEmptyPath(defaultPath)
    return ipcRenderer.invoke(IPC.pickDirectory, hint) as Promise<string | null>
  },
  openInExplorer: (path: string) => {
    const target = nonEmptyPath(path)
    if (target === null) {
      return Promise.resolve(false)
    }
    return ipcRenderer.invoke(IPC.openInExplorer, target) as Promise<boolean>
  },
  openInTerminal: (path: string) => {
    const target = nonEmptyPath(path)
    if (target === null) {
      return Promise.resolve(false)
    }
    return ipcRenderer.invoke(IPC.openInTerminal, target) as Promise<boolean>
  },
  readClipboardImage: async () => {
    const value: unknown = await ipcRenderer.invoke(IPC.readClipboardImage)
    // Buffer 是 Uint8Array 的子类，instanceof 已覆盖结构化克隆两端。
    return value instanceof Uint8Array ? value : null
  },
  saveFile: (input: { defaultName: string; data: Uint8Array }) =>
    ipcRenderer.invoke(IPC.saveFile, input) as Promise<SaveFileResult>,
  writeCrashLog: (entry: CrashLogEntry) =>
    ipcRenderer.invoke(IPC.writeCrashLog, entry) as Promise<boolean>
}

contextBridge.exposeInMainWorld('ds', bridge)
