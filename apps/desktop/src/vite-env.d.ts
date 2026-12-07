/// <reference types="vite/client" />

/** preload 通过 contextBridge 暴露的窄接口（权威定义见 electron/preload.ts）。 */
import type { DsBridge } from '../electron/preload'

declare global {
  interface Window {
    ds?: DsBridge
  }
  /** 构建期注入的产品版本（唯一来源：apps/desktop/package.json）。 */
  const __APP_VERSION__: string
}

export {}
