/// <reference types="vite/client" />

/** preload 通过 contextBridge 暴露的窄接口（权威定义见 electron/preload.ts）。 */
import type { DsBridge } from '../electron/preload'

declare global {
  interface Window {
    ds: DsBridge
  }
}

export {}
