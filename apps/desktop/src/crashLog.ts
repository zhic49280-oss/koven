/**
 * 渲染层崩溃 / 未捕获异常 → 本机 crash 日志（B-B4）。
 *
 * 覆盖三类最常见白屏原因：
 * 1. `window.onerror`：未捕获同步异常与资源加载错误；
 * 2. `unhandledrejection`：未处理的 Promise 拒绝；
 * 3. React 19 的 `onUncaughtError` 内部走 `reportError`，同样会派发到 (1)。
 *
 * **不联网上报**：只经 preload 的 `window.ds.writeCrashLog` 交给主进程追加到
 * `<data>/logs/renderer-crash.log`。桥不可用（纯浏览器冒烟）时退回 console.error，
 * 绝不把异常再抛出去。
 */

import type { CrashLogEntry } from '../shared/crashLog'
import { sanitizeCrashEntry } from '../shared/crashLog'

interface CrashLogBridge {
  writeCrashLog?: (entry: CrashLogEntry) => Promise<boolean>
}

function bridgeOf(): CrashLogBridge | undefined {
  if (typeof window === 'undefined') {
    return undefined
  }
  return window.ds as unknown as CrashLogBridge | undefined
}

/** 供测试/其他边界复用：收窄 → 交给桥；任何失败都吞掉，避免崩溃处理二次崩溃。 */
export function reportCrash(raw: unknown): void {
  const entry = sanitizeCrashEntry(raw)
  if (entry === null) {
    return
  }
  const bridge = bridgeOf()
  if (bridge !== undefined && typeof bridge.writeCrashLog === 'function') {
    void bridge.writeCrashLog(entry).catch(() => undefined)
    return
  }
  // 没有 Electron 壳时只留在本机控制台；不改变原有错误传播。
  console.error('[renderer-crash]', entry.kind, entry.message)
}

function errorEntry(event: ErrorEvent): Record<string, unknown> {
  const error = event.error as { stack?: unknown } | null | undefined
  return {
    kind: 'uncaught-error',
    message: event.message || (typeof error?.stack === 'string' ? error.stack : 'unknown error'),
    stack: typeof error?.stack === 'string' ? error.stack : '',
    source: event.filename,
    line: event.lineno,
    column: event.colno
  }
}

function rejectionEntry(event: PromiseRejectionEvent): Record<string, unknown> {
  const reason = event.reason as unknown
  if (reason instanceof Error) {
    return { kind: 'unhandled-rejection', message: reason.message, stack: reason.stack ?? '' }
  }
  return { kind: 'unhandled-rejection', message: safeReason(reason) }
}

/** 拒绝原因可能是循环对象/BigInt；序列化失败也要留下可读信息。 */
function safeReason(reason: unknown): string {
  if (typeof reason === 'string') {
    return reason
  }
  try {
    const encoded = JSON.stringify(reason)
    return typeof encoded === 'string' ? encoded : String(reason)
  } catch {
    return String(reason)
  }
}

/** 安装全局处理器，返回卸载函数（HMR/测试用）。 */
export function installCrashLogging(): () => void {
  if (typeof window === 'undefined') {
    return () => undefined
  }
  const onError = (event: ErrorEvent): void => {
    reportCrash(errorEntry(event))
  }
  const onUnhandledRejection = (event: PromiseRejectionEvent): void => {
    reportCrash(rejectionEntry(event))
  }
  window.addEventListener('error', onError)
  window.addEventListener('unhandledrejection', onUnhandledRejection)
  return () => {
    window.removeEventListener('error', onError)
    window.removeEventListener('unhandledrejection', onUnhandledRejection)
  }
}
