/**
 * P1-03 窗口状态纯逻辑测试（`node --test`，不启动 Electron）。
 *
 * 覆盖：
 * 1. 显示器外旧坐标 → 归位主屏中央 1280×800 且取消最大化；
 * 2. 正常坐标/多屏上的合法坐标 → 原样保留（不被"顺手修正"）；
 * 3. 可见面积 50% 不扰、< 30% 归位；
 * 4. 损坏 JSON / 字段类型错误 / 未知版本 → 默认值，不抛异常；
 * 5. 原子写盘 + 读回 + 损坏文件容错；
 * 6. DEV_SWARM_HOME 覆盖与默认 %LOCALAPPDATA%\DevSwarmDesktop 路径。
 *
 * 临时文件只写仓库 `.tmp/p1-03`（.gitignore 已覆盖）。
 */

import assert from 'node:assert/strict'
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join, resolve } from 'node:path'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

import {
  DEFAULT_WINDOW_SIZE,
  MIN_VISIBLE_RATIO,
  WINDOW_STATE_FILE,
  centerIn,
  parseWindowState,
  readWindowState,
  resolveWindowState,
  visibleRatio,
  windowStatePath,
  writeWindowState
} from '../electron/window_state.ts'

const TEST_DIR = fileURLToPath(new URL('.', import.meta.url))
const REPO_ROOT = resolve(TEST_DIR, '../../..')
const TMP_ROOT = join(REPO_ROOT, '.tmp', 'p1-03')
mkdirSync(TMP_ROOT, { recursive: true })

/** 主屏 1920×1040（1080 扣除任务栏）。 */
const PRIMARY = { workArea: { x: 0, y: 0, width: 1920, height: 1040 } }
/** 右侧副屏。 */
const SECONDARY = { workArea: { x: 1920, y: 0, width: 1920, height: 1040 } }

const stateJson = (bounds, isMaximized = false) =>
  JSON.stringify({ version: 1, bounds, isMaximized })

test('显示器外旧坐标被归位主屏中央 1280×800，且取消最大化', () => {
  const resolved = resolveWindowState(
    stateJson({ x: 99_999, y: -50_000, width: 1440, height: 900 }, true),
    [PRIMARY]
  )

  assert.equal(resolved.restored, true)
  assert.equal(resolved.clamped, true)
  assert.equal(resolved.source, 'clamped')
  assert.equal(resolved.state.isMaximized, false)
  assert.deepEqual(resolved.state.bounds, centerIn(PRIMARY.workArea, DEFAULT_WINDOW_SIZE))
  assert.deepEqual(resolved.state.bounds, { x: 320, y: 120, width: 1280, height: 800 })
  assert.ok(visibleRatio(resolved.state.bounds, [PRIMARY]) >= MIN_VISIBLE_RATIO)
  assert.ok(resolved.originalVisibleRatio < MIN_VISIBLE_RATIO)
})

test('正常坐标原样保留（不扰动 x/y/width/height）', () => {
  const bounds = { x: 100, y: 80, width: 1440, height: 900 }
  const resolved = resolveWindowState(stateJson(bounds), [PRIMARY])

  assert.equal(resolved.restored, true)
  assert.equal(resolved.clamped, false)
  assert.equal(resolved.source, 'file')
  assert.deepEqual(resolved.state.bounds, bounds)
  assert.equal(resolved.originalVisibleRatio, 1)
})

test('多显示器：落在副屏上的坐标视为可见，不归位', () => {
  const bounds = { x: 2000, y: 100, width: 1440, height: 900 }
  const resolved = resolveWindowState(stateJson(bounds), [PRIMARY, SECONDARY])

  assert.equal(resolved.clamped, false)
  assert.deepEqual(resolved.state.bounds, bounds)
})

test('可见面积 50% 保留；< 30% 归位主屏', () => {
  // x=1200, width=1440 → 屏内可见 720px = 50%
  const halfVisible = { x: 1200, y: 100, width: 1440, height: 900 }
  const kept = resolveWindowState(stateJson(halfVisible), [PRIMARY])
  assert.equal(kept.clamped, false)
  assert.deepEqual(kept.state.bounds, halfVisible)
  assert.ok(kept.originalVisibleRatio > MIN_VISIBLE_RATIO)

  // x=1800, width=1440 → 可见 120px ≈ 8.3%
  const mostlyHidden = { x: 1800, y: 100, width: 1440, height: 900 }
  const moved = resolveWindowState(stateJson(mostlyHidden), [PRIMARY])
  assert.equal(moved.clamped, true)
  assert.deepEqual(moved.state.bounds, centerIn(PRIMARY.workArea, DEFAULT_WINDOW_SIZE))
})

test('损坏 JSON / 字段类型错误 / 未知版本 → 默认居中，绝不抛异常', () => {
  const broken = [
    'not json at all',
    '',
    'null',
    '[1,2,3]',
    '{"bounds":{"x":0,"y":0,"width":"1440","height":900}}',
    '{"bounds":{"x":0,"y":0,"width":0,"height":900}}',
    JSON.stringify({ version: 99, bounds: { x: 10, y: 10, width: 1200, height: 800 } })
  ]

  for (const raw of broken) {
    const resolved = resolveWindowState(raw, [PRIMARY])
    assert.equal(resolved.restored, false, `raw=${raw}`)
    assert.equal(resolved.clamped, false, `raw=${raw}`)
    assert.equal(resolved.source, 'default', `raw=${raw}`)
    assert.deepEqual(resolved.state.bounds, centerIn(PRIMARY.workArea, DEFAULT_WINDOW_SIZE))
  }

  assert.equal(parseWindowState(null), null)
  assert.equal(parseWindowState({ bounds: { x: 0, y: 0, width: 1, height: 1 } }).version, 1)
})

test('磁盘往返：原子写入后可读回；损坏文件回退默认值', () => {
  const file = join(TMP_ROOT, 'window_state_roundtrip.json')
  const bounds = { x: 10, y: 20, width: 1300, height: 850 }
  writeWindowState(file, { version: 1, bounds, isMaximized: true })

  const onDisk = JSON.parse(readFileSync(file, 'utf8'))
  assert.deepEqual(onDisk, { version: 1, bounds, isMaximized: true })

  const loaded = readWindowState(file, [PRIMARY])
  assert.equal(loaded.restored, true)
  assert.equal(loaded.clamped, false)
  assert.equal(loaded.state.isMaximized, true)
  assert.deepEqual(loaded.state.bounds, bounds)

  const corruptFile = join(TMP_ROOT, 'window_state_corrupt.json')
  writeFileSync(corruptFile, '{"version":1,"bounds":', 'utf8')
  const fallback = readWindowState(corruptFile, [PRIMARY])
  assert.equal(fallback.restored, false)
  assert.equal(fallback.source, 'default')
  assert.deepEqual(fallback.state.bounds, { x: 320, y: 120, width: 1280, height: 800 })

  const missing = readWindowState(join(TMP_ROOT, 'does-not-exist.json'), [PRIMARY])
  assert.equal(missing.restored, false)
  assert.deepEqual(missing.state.bounds, centerIn(PRIMARY.workArea, DEFAULT_WINDOW_SIZE))
})

test('路径解析：DEV_SWARM_HOME 覆盖优先，默认 %LOCALAPPDATA%\\DevSwarmDesktop', () => {
  const override = windowStatePath({ DEV_SWARM_HOME: 'E:/tmp/ds-home' }, 'win32')
  assert.equal(override, join(resolve('E:/tmp/ds-home'), 'config', WINDOW_STATE_FILE))

  const localAppData = 'C:\\Users\\tester\\AppData\\Local'
  const fallback = windowStatePath({ LOCALAPPDATA: localAppData }, 'win32')
  assert.equal(fallback, join(localAppData, 'DevSwarmDesktop', 'config', WINDOW_STATE_FILE))

  // 空字符串/空白不算覆盖。
  assert.equal(
    windowStatePath({ DEV_SWARM_HOME: '   ', LOCALAPPDATA: localAppData }, 'win32'),
    join(localAppData, 'DevSwarmDesktop', 'config', WINDOW_STATE_FILE)
  )
})
