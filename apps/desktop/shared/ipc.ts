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
  readClipboardImage: 'clipboard:readImageAsPng',
  /** 读取 `<userData>/engine.json`（含 token，只回传受信任渲染层）。 */
  engineConfig: 'engine:getConfig',
  /** 当前生效引擎状态（不含 token，用于设置页展示）。 */
  engineStatus: 'engine:getStatus',
  /** 测试远程地址+token（主进程探测，绕开渲染层 CORS）。 */
  engineTest: 'engine:testConnection',
  /** 保存配置并立即重连。 */
  engineSave: 'engine:saveConfig',
  /** 重启本地引擎（重新读盘并应用当前配置）。 */
  engineRestart: 'engine:restart',
  /** 保存任意二进制到用户选择的位置（诊断 zip）；成功返回真实路径。 */
  saveFile: 'dialog:saveFile',
  /** 渲染层崩溃/未捕获异常：追加到本机 `<data>/logs/renderer-crash.log`，不联网。 */
  writeCrashLog: 'diagnostics:writeCrashLog',
  /** 外观偏好（system / light / dark）同步到 nativeTheme.themeSource。 */
  themeSet: 'theme:setSource'
} as const

/** 外观偏好：与渲染层 `ThemePreference` 同一组值。 */
export type ThemeSource = 'system' | 'light' | 'dark'

/** P1-02 时代的旧通道名，保留为语义一致的别名。 */
export const LEGACY_IPC = {
  pickDirectory: 'ds:pickDirectory',
  openInExplorer: 'ds:openInExplorer'
} as const
