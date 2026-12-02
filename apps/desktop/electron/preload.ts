/**
 * Preload 安全桥（P1-02 收窄 + P1-03 原生能力扩展）。
 *
 * 只通过 ``contextBridge`` 暴露一个**窄接口**给渲染层：
 * - ``getRuntime()``：向主进程取当前 Sidecar 的 ``{baseUrl, token}``（token 仅内存）；
 * - ``pickDirectory(defaultPath?)``：原生目录选择（openDirectory + createDirectory）；
 * - ``openInExplorer(path)``：在资源管理器中打开目录 / 定位文件；
 * - ``openInTerminal(path)``：以该目录为 cwd 打开终端（Windows 默认 cmd）；
 * - ``readClipboardImage()``：主进程读取剪贴板图片并返回 PNG ``Uint8Array``，
 *   网页 ``paste`` 拿不到 Windows ``CF_DIB`` 时的无损兜底（空剪贴板 → null）。
 *
 * 铁律：不暴露 ``require`` / ``process`` / ``ipcRenderer`` 本体或任何 Node 能力；
 * 主窗口必须保持 ``contextIsolation: true``、``nodeIntegration: false``。
 */

import { contextBridge, ipcRenderer } from 'electron'
import { IPC } from '../shared/ipc'

export interface DsRuntime {
  baseUrl: string
  token: string
}

export interface DsBridge {
  getRuntime: () => Promise<DsRuntime | null>
  pickDirectory: (defaultPath?: string) => Promise<string | null>
  openInExplorer: (path: string) => Promise<boolean>
  openInTerminal: (path: string) => Promise<boolean>
  readClipboardImage: () => Promise<Uint8Array | null>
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
  }
}

contextBridge.exposeInMainWorld('ds', bridge)
