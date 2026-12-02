/// <reference types="vite/client" />

/** preload 通过 contextBridge 暴露的只读桥（见 electron/preload.ts）。 */
export interface DsBridge {
  baseUrl: string
  token: string
}

declare global {
  interface Window {
    ds: DsBridge
  }
}

export {}
