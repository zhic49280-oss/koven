/**
 * 主进程侧崩溃日志落盘（B-B4）。
 *
 * 路径必须与后端 `AppPaths` 一致，诊断包才能读到渲染层崩溃：
 * `DEV_SWARM_HOME/logs` → `%LOCALAPPDATA%\Koven\logs` → `$XDG_DATA_HOME/Koven/logs`
 * → `~/AppData/Local/Koven/logs`。只追加，不轮转、不联网。
 */

import { appendFileSync, mkdirSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'

import { formatCrashLogLine, RENDERER_CRASH_LOG_NAME } from '../shared/crashLog'

export interface CrashLogDeps {
  /** 测试注入；默认读 `process.env`。 */
  env?: NodeJS.ProcessEnv
  /** 测试注入；默认 `os.homedir()`。 */
  home?: string
  /** 测试注入；默认 `new Date()`。 */
  now?: Date
}

/** 与 `backend/dev_swarm/storage/paths.py::default_home` + `logs/` 对齐。 */
export function resolveLogsDir(deps: CrashLogDeps = {}): string {
  const env = deps.env ?? process.env
  const override = env.DEV_SWARM_HOME?.trim()
  if (override) {
    return join(override, 'logs')
  }
  const localAppData = env.LOCALAPPDATA?.trim()
  if (localAppData) {
    return join(localAppData, 'Koven', 'logs')
  }
  const xdg = env.XDG_DATA_HOME?.trim()
  if (xdg) {
    return join(xdg, 'Koven', 'logs')
  }
  return join(deps.home ?? homedir(), 'AppData', 'Local', 'Koven', 'logs')
}

/** 追加一条 JSONL 崩溃日志；非法条目返回 false，绝不写空行。 */
export function appendRendererCrashLog(raw: unknown, deps: CrashLogDeps = {}): boolean {
  const line = formatCrashLogLine(raw, deps.now ?? new Date())
  if (line === null) {
    return false
  }
  try {
    const dir = resolveLogsDir(deps)
    mkdirSync(dir, { recursive: true })
    appendFileSync(join(dir, RENDERER_CRASH_LOG_NAME), line, 'utf8')
    return true
  } catch {
    // 磁盘只读/被占用时不能让崩溃处理二次抛错；调用方已尽力。
    return false
  }
}
