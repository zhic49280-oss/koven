/**
 * 引擎配置落盘：`<userData>/engine.json`（P-? 本地/远程引擎）。
 *
 * 为什么单独存 `<userData>` 而不是复用后端 settings 数据库：
 * - 远程模式下本机 sidecar 根本不启动，此时不能依赖后端来告诉我们「该连哪里」；
 * - engine.json 是启动期的引导配置，只含 `{mode,url,token}` 三个字段。
 *
 * 安全边界：
 * - 文件只落在 Electron userData（`%APPDATA%\\<app>`）下，绝不写仓库目录；
 * - 写盘时 `mode: 0o600`，非 Windows 再 chmod 一次；Windows 不做 ACL 折腾；
 * - 读取失败/JSON 损坏一律回退默认本地模式，不让坏配置把应用卡死；
 * - 本模块的错误消息只包含路径与异常文本，绝不拼接 token。
 */

import { chmodSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'

import { DEFAULT_ENGINE_CONFIG, normalizeEngineConfig, parseEngineConfig, serializeEngineConfig } from '../shared/engine'
import type { EngineConfig } from '../shared/engine'

export const ENGINE_CONFIG_FILENAME = 'engine.json'

/** `<userData>/engine.json`。 */
export function engineConfigPath(userDataDir: string): string {
  return join(userDataDir, ENGINE_CONFIG_FILENAME)
}

/** 读取配置；文件不存在/损坏时回退默认本地模式（不抛错）。 */
export function readEngineConfig(filePath: string): EngineConfig {
  let text: string
  try {
    text = readFileSync(filePath, 'utf8')
  } catch {
    return { ...DEFAULT_ENGINE_CONFIG }
  }
  return parseEngineConfig(text) ?? { ...DEFAULT_ENGINE_CONFIG }
}

/** 写入配置并返回实际落盘的规整结果；权限尽可能收紧。 */
export function writeEngineConfig(filePath: string, input: unknown): EngineConfig {
  const config = normalizeEngineConfig(input)
  mkdirSync(dirname(filePath), { recursive: true })
  writeFileSync(filePath, serializeEngineConfig(config), { encoding: 'utf8', mode: 0o600 })
  if (process.platform !== 'win32') {
    try {
      chmodSync(filePath, 0o600)
    } catch {
      // 权限收紧失败不影响配置可用性；不打印文件内容（可能含 token）。
    }
  }
  return config
}
