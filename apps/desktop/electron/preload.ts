/**
 * Preload 安全桥（P1-02）。
 *
 * 只通过 ``contextBridge`` 暴露一个**窄接口**给渲染层：
 * - ``getRuntime()``：向主进程取当前 Sidecar 的 ``{baseUrl, token}``（token 仅内存）；
 * - ``pickDirectory()``：原生目录选择；
 * - ``openInExplorer(path)``：在资源管理器中定位。
 *
 * 铁律：不暴露 ``require`` / ``process`` / ``ipcRenderer`` 本体或任何 Node 能力；
 * 主窗口必须保持 ``contextIsolation: true``、``nodeIntegration: false``。
 */

import { contextBridge, ipcRenderer } from 'electron'

export interface DsRuntime {
  baseUrl: string
  token: string
}

export interface DsBridge {
  getRuntime: () => Promise<DsRuntime | null>
  pickDirectory: () => Promise<string | null>
  openInExplorer: (path: string) => Promise<boolean>
}

const bridge: DsBridge = {
  getRuntime: () => ipcRenderer.invoke('ds:runtime') as Promise<DsRuntime | null>,
  pickDirectory: () => ipcRenderer.invoke('ds:pickDirectory') as Promise<string | null>,
  openInExplorer: (path: string) => {
    if (typeof path !== 'string' || path.trim().length === 0) {
      return Promise.resolve(false)
    }
    return ipcRenderer.invoke('ds:openInExplorer', path) as Promise<boolean>
  }
}

contextBridge.exposeInMainWorld('ds', bridge)
