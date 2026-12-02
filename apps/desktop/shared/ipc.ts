/**
 * IPC 通道名的唯一事实源（P1-03）。
 *
 * main / preload 都必须用同一组字符串：preload 直接 import 本文件（纯常量，
 * 不拖入 electron 主进程依赖），主进程在 ``electron/ipc_handlers.ts`` 注册。
 * 改动通道名只需改这里，避免 preload 与 handler 漂移。
 */

export const IPC = {
  /** P1-02：返回内存中的 { baseUrl, token }。 */
  runtime: 'ds:runtime',
  /** 原生目录选择（openDirectory + createDirectory）。 */
  pickDirectory: 'dialog:pickDirectory',
  /** 在资源管理器中打开目录/定位文件。 */
  openInExplorer: 'shell:openInExplorer',
  /** 在终端中以目标目录为 cwd 打开。 */
  openInTerminal: 'shell:openInTerminal',
  /** 剪贴板图片 → PNG 字节（网页 paste 拿不到 CF_DIB 时的兜底）。 */
  readClipboardImage: 'clipboard:readImageAsPng'
} as const

/** P1-02 时代的旧通道名，保留为语义一致的别名。 */
export const LEGACY_IPC = {
  pickDirectory: 'ds:pickDirectory',
  openInExplorer: 'ds:openInExplorer'
} as const
