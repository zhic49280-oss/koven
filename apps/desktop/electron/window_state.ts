/**
 * 窗口尺寸/位置/最大化持久化（P1-03）。
 *
 * 落盘位置：``<DEV_SWARM_HOME>/config/window_state.json``；
 * ``DEV_SWARM_HOME`` 未设置时与 P1-05 的 AppPaths 保持一致，默认
 * ``%LOCALAPPDATA%\\DevSwarmDesktop``（非 Windows 用等价目录）。
 *
 * 关键边界：多显示器拔插后旧坐标可能完全落在屏幕外，Windows 会照单全收，
 * 用户重开应用就"窗口消失"。因此恢复时必须用 ``screen.getAllDisplays()`` 的
 * ``workArea`` 计算可见面积占比，**< 30% 即归位主屏中央 1280×800**。
 *
 * 本模块**不 import electron**：display 只作为普通对象传入，
 * 便于 ``node --test`` 纯逻辑测试（不启动 Electron）。
 */

import { existsSync, mkdirSync, readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { dirname, join, resolve } from 'node:path'

/** 可见面积低于该比例即判定"越界"，归位主屏。 */
export const MIN_VISIBLE_RATIO = 0.3
/** 归位后的默认尺寸（主屏中央）。 */
export const DEFAULT_WINDOW_SIZE = { width: 1280, height: 800 } as const
/** 落盘文件名。 */
export const WINDOW_STATE_FILE = 'window_state.json'
/** 当前持久化格式版本；未知版本按损坏处理，回退默认。 */
export const WINDOW_STATE_VERSION = 1

export interface Rect {
  x: number
  y: number
  width: number
  height: number
}

/** Electron ``Display`` 的最小子集：只需要 workArea。 */
export interface DisplayLike {
  workArea: Rect
}

export interface WindowState {
  version: number
  bounds: Rect
  isMaximized: boolean
}

export type WindowStateSource = 'file' | 'default' | 'clamped'

export interface ResolvedWindowState {
  /** 可直接喂给 ``new BrowserWindow({ x, y, width, height })``。 */
  state: WindowState
  /** 是否真的从 window_state.json 读到了合法状态。 */
  restored: boolean
  /** 是否因越界被夹回主屏（多显示器拔插场景）。 */
  clamped: boolean
  /** 归位前旧坐标的可见面积占比，便于日志/冒烟取证。 */
  originalVisibleRatio: number
  source: WindowStateSource
}

const FALLBACK_WORK_AREA: Rect = { x: 0, y: 0, width: 1920, height: 1080 }

function isFiniteNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value)
}

function isRect(value: unknown): value is Rect {
  if (typeof value !== 'object' || value === null) {
    return false
  }
  const rect = value as Record<string, unknown>
  return (
    isFiniteNumber(rect.x) &&
    isFiniteNumber(rect.y) &&
    isFiniteNumber(rect.width) &&
    isFiniteNumber(rect.height) &&
    rect.width > 0 &&
    rect.height > 0
  )
}

function normalizeRect(rect: Rect): Rect {
  return {
    x: Math.round(rect.x),
    y: Math.round(rect.y),
    width: Math.round(rect.width),
    height: Math.round(rect.height)
  }
}

/**
 * ``DEV_SWARM_HOME`` 优先；否则按平台给出与 P1-05 AppPaths 相同的默认根。
 * 纯函数：env / platform 可注入，测试不依赖真实机器。
 */
export function resolveDevSwarmHome(
  env: NodeJS.ProcessEnv = process.env,
  platform: NodeJS.Platform = process.platform
): string {
  const override = env.DEV_SWARM_HOME
  if (typeof override === 'string' && override.trim().length > 0) {
    return resolve(override.trim())
  }
  if (platform === 'win32') {
    const localAppData = env.LOCALAPPDATA
    if (typeof localAppData === 'string' && localAppData.trim().length > 0) {
      return join(localAppData.trim(), 'DevSwarmDesktop')
    }
    return join(homedir(), 'AppData', 'Local', 'DevSwarmDesktop')
  }
  if (platform === 'darwin') {
    return join(homedir(), 'Library', 'Application Support', 'DevSwarmDesktop')
  }
  const xdg = env.XDG_DATA_HOME
  const dataHome =
    typeof xdg === 'string' && xdg.trim().length > 0
      ? xdg.trim()
      : join(homedir(), '.local', 'share')
  return join(dataHome, 'DevSwarmDesktop')
}

/** ``<DEV_SWARM_HOME>/config/window_state.json``。 */
export function windowStatePath(
  env: NodeJS.ProcessEnv = process.env,
  platform: NodeJS.Platform = process.platform
): string {
  return join(resolveDevSwarmHome(env, platform), 'config', WINDOW_STATE_FILE)
}

/** 两个矩形交集面积（不相交为 0）。 */
export function intersectionArea(a: Rect, b: Rect): number {
  const left = Math.max(a.x, b.x)
  const top = Math.max(a.y, b.y)
  const right = Math.min(a.x + a.width, b.x + b.width)
  const bottom = Math.min(a.y + a.height, b.y + b.height)
  if (right <= left || bottom <= top) {
    return 0
  }
  return (right - left) * (bottom - top)
}

/** 可见面积占比：窗口与所有显示器 workArea 的交集 / 窗口面积。 */
export function visibleRatio(bounds: Rect, displays: readonly DisplayLike[]): number {
  const area = bounds.width * bounds.height
  if (!(area > 0)) {
    return 0
  }
  let visible = 0
  for (const display of displays) {
    if (display && isRect(display.workArea)) {
      visible += intersectionArea(bounds, display.workArea)
    }
  }
  // 多显示器重叠理论上不会发生；防御性截断到 1。
  return Math.min(1, visible / area)
}

/** 在给定 workArea 内居中指定尺寸（尺寸不得超过 workArea）。 */
export function centerIn(workArea: Rect, size: { width: number; height: number }): Rect {
  const width = Math.min(Math.max(1, Math.round(size.width)), Math.round(workArea.width))
  const height = Math.min(Math.max(1, Math.round(size.height)), Math.round(workArea.height))
  return {
    x: Math.round(workArea.x + (workArea.width - width) / 2),
    y: Math.round(workArea.y + (workArea.height - height) / 2),
    width,
    height
  }
}

/**
 * 解析磁盘内容；任何不合法（坏 JSON、错字段、非对象、版本未知）一律返回 null。
 * 调用方据此回退默认值，绝不把脏数据塞进 BrowserWindow（会抛异常）。
 */
export function parseWindowState(raw: unknown): WindowState | null {
  if (typeof raw !== 'object' || raw === null) {
    return null
  }
  const record = raw as Record<string, unknown>
  if (record.version !== undefined && record.version !== WINDOW_STATE_VERSION) {
    return null
  }
  if (!isRect(record.bounds)) {
    return null
  }
  const isMaximized = record.isMaximized === true
  return {
    version: WINDOW_STATE_VERSION,
    bounds: normalizeRect(record.bounds),
    isMaximized
  }
}

function parseWindowStateText(text: string): WindowState | null {
  let parsed: unknown
  try {
    parsed = JSON.parse(text)
  } catch {
    return null
  }
  return parseWindowState(parsed)
}

function normalizeDisplays(displays: readonly DisplayLike[] | undefined): DisplayLike[] {
  if (!Array.isArray(displays)) {
    return []
  }
  return displays.filter((display) => display != null && isRect(display.workArea))
}

function primaryAreaOf(
  displays: readonly DisplayLike[],
  primary: DisplayLike | undefined
): Rect {
  if (primary && isRect(primary.workArea)) {
    return primary.workArea
  }
  return displays[0]?.workArea ?? FALLBACK_WORK_AREA
}

/**
 * 核心决策：旧状态 + 当前显示器布局 → 最终窗口状态。
 *
 * - 无状态/损坏 → 主屏居中 1280×800（``restored:false``）；
 * - 可见面积 < 30% → 主屏居中 1280×800 且取消最大化（``clamped:true``）；
 * - 其余情况原样保留（``clamped:false``，坐标不被"顺手修正"）。
 */
export function resolveWindowState(
  raw: unknown,
  displays: readonly DisplayLike[] | undefined,
  primary?: DisplayLike
): ResolvedWindowState {
  const list = normalizeDisplays(displays)
  const primaryArea = primaryAreaOf(list, primary)
  const effectiveDisplays: readonly DisplayLike[] =
    list.length > 0 ? list : [{ workArea: primaryArea }]

  const parsed = typeof raw === 'string' ? parseWindowStateText(raw) : parseWindowState(raw)
  if (parsed === null) {
    return {
      state: {
        version: WINDOW_STATE_VERSION,
        bounds: centerIn(primaryArea, DEFAULT_WINDOW_SIZE),
        isMaximized: false
      },
      restored: false,
      clamped: false,
      originalVisibleRatio: 0,
      source: 'default'
    }
  }

  const ratio = visibleRatio(parsed.bounds, effectiveDisplays)
  if (ratio < MIN_VISIBLE_RATIO) {
    return {
      state: {
        version: WINDOW_STATE_VERSION,
        bounds: centerIn(primaryArea, DEFAULT_WINDOW_SIZE),
        isMaximized: false
      },
      restored: true,
      clamped: true,
      originalVisibleRatio: ratio,
      source: 'clamped'
    }
  }

  return {
    state: parsed,
    restored: true,
    clamped: false,
    originalVisibleRatio: ratio,
    source: 'file'
  }
}

/** 从磁盘读取并决策；文件缺失/不可读/损坏都走默认值（不抛异常）。 */
export function readWindowState(
  filePath: string,
  displays: readonly DisplayLike[] | undefined,
  primary?: DisplayLike
): ResolvedWindowState {
  let text: string | null = null
  try {
    if (existsSync(filePath)) {
      text = readFileSync(filePath, 'utf8')
    }
  } catch {
    text = null
  }
  return resolveWindowState(text === null ? null : parseWindowStateText(text), displays, primary)
}

/**
 * 原子写入：同目录临时文件 + rename，避免断电留下半个 JSON。
 * 目录不存在时自动创建。
 */
export function writeWindowState(filePath: string, state: WindowState): void {
  const payload: WindowState = {
    version: WINDOW_STATE_VERSION,
    bounds: normalizeRect(state.bounds),
    isMaximized: state.isMaximized === true
  }
  const dir = dirname(filePath)
  mkdirSync(dir, { recursive: true })
  const tmpPath = `${filePath}.tmp`
  try {
    writeFileSync(tmpPath, `${JSON.stringify(payload, null, 2)}\n`, 'utf8')
    renameSync(tmpPath, filePath)
  } catch (error) {
    try {
      rmSync(tmpPath, { force: true })
    } catch {
      // 清理失败不掩盖原始错误。
    }
    throw error
  }
}
