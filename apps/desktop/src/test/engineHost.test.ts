/**
 * EngineHost：本地/远程引擎切换的主进程行为（vitest，不启动真实子进程）。
 *
 * 关键断言：远程模式**绝不**调用 startSidecar；远程不可达时 runtime 为 null；
 * 保存会先落 engine.json 再立即重连。
 */

import { mkdtempSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { EngineHost } from '../../electron/engine_host'
import { engineConfigPath } from '../../electron/engine_config'
import type { SidecarHandle } from '../../electron/sidecar'
import type { EngineConfig, EngineTestResult } from '../../shared/engine'

const REMOTE: EngineConfig = {
  mode: 'remote',
  url: 'http://10.0.0.5:8000',
  token: 'remote-secret-token',
}

const OK_PROBE: EngineTestResult = {
  ok: true,
  outcome: 'ok',
  status: 200,
  latencyMs: 9,
  message: 'status=ok',
}
const FAIL_PROBE: EngineTestResult = {
  ok: false,
  outcome: 'unreachable',
  status: null,
  latencyMs: 4000,
  message: 'timeout after 5000ms',
}
const AUTH_PROBE: EngineTestResult = {
  ok: false,
  outcome: 'unauthorized',
  status: 401,
  latencyMs: 7,
  message: 'unauthorized (HTTP 401)',
}

let tempDirs: string[] = []

function tempConfigPath(): { dir: string; file: string } {
  const root = join(process.cwd(), '.tmp')
  mkdirSync(root, { recursive: true })
  const dir = mkdtempSync(join(root, 'engine-host-'))
  tempDirs.push(dir)
  return { dir, file: engineConfigPath(dir) }
}

function fakeHandle(stop = vi.fn(async () => undefined)): SidecarHandle {
  return {
    token: 'a'.repeat(64),
    baseUrl: 'http://127.0.0.1:51234',
    pid: 4242,
    state: 'ready',
    isAlive: () => true,
    stop,
    diagnostics: () => ({
      state: 'ready',
      mode: 'development',
      restarts: 0,
      crashes: [],
      lastExitCode: null,
      lastSignal: null,
      recentStderr: [],
      crashLogPath: 'unused',
    }),
  }
}

afterEach(() => {
  for (const dir of tempDirs) {
    rmSync(dir, { recursive: true, force: true })
  }
  tempDirs = []
})

describe('EngineHost · 本地模式', () => {
  it('走 startSidecar，runtime 用随机端口与内存 token', async () => {
    const { file } = tempConfigPath()
    const stop = vi.fn(async () => undefined)
    const startSidecar = vi.fn(async () => fakeHandle(stop))
    const host = new EngineHost({ configPath: file, startSidecar })

    const status = await host.start()

    expect(startSidecar).toHaveBeenCalledTimes(1)
    expect(status).toMatchObject({ mode: 'local', connected: true, error: null })
    expect(host.getRuntime()).toEqual({
      baseUrl: 'http://127.0.0.1:51234',
      token: 'a'.repeat(64),
      mode: 'local',
    })
  })

  it('本地启动失败时 runtime 为 null 并保留错误', async () => {
    const { file } = tempConfigPath()
    const host = new EngineHost({
      configPath: file,
      startSidecar: vi.fn(async () => {
        throw new Error('python not found')
      }),
    })

    const status = await host.start()

    expect(status).toMatchObject({
      mode: 'local',
      connected: false,
      error: 'python not found',
      errorCode: 'ENGINE_START_FAILED',
    })
    expect(host.getRuntime()).toBeNull()
  })
})

describe('EngineHost · 远程模式', () => {
  it('启动时读 engine.json，绝不 spawn sidecar', async () => {
    const { file } = tempConfigPath()
    writeFileSync(file, JSON.stringify(REMOTE), 'utf8')
    const startSidecar = vi.fn(async () => fakeHandle())
    const probe = vi.fn(async () => OK_PROBE)
    const host = new EngineHost({ configPath: file, startSidecar, probe })

    const status = await host.start()

    expect(startSidecar).not.toHaveBeenCalled()
    expect(probe).toHaveBeenCalledWith({ url: REMOTE.url, token: REMOTE.token })
    expect(status).toMatchObject({ mode: 'remote', connected: true, baseUrl: REMOTE.url })
    expect(host.getRuntime()).toEqual({ baseUrl: REMOTE.url, token: REMOTE.token, mode: 'remote' })
  })

  it('远程不可达时不假装连上，错误消息不含 token', async () => {
    const { file } = tempConfigPath()
    writeFileSync(file, JSON.stringify(REMOTE), 'utf8')
    const startSidecar = vi.fn(async () => fakeHandle())
    const host = new EngineHost({
      configPath: file,
      startSidecar,
      probe: vi.fn(async () => FAIL_PROBE),
    })

    const status = await host.start()

    expect(startSidecar).not.toHaveBeenCalled()
    expect(status.connected).toBe(false)
    expect(status.errorCode).toBe('ENGINE_UNREACHABLE')
    expect(status.error).toContain('timeout')
    expect(status.error).not.toContain(REMOTE.token)
    expect(host.getRuntime()).toBeNull()
  })

  it('远程 401：归类为 ENGINE_UNAUTHORIZED，提示令牌问题且不含 token', async () => {
    const { file } = tempConfigPath()
    writeFileSync(file, JSON.stringify(REMOTE), 'utf8')
    const startSidecar = vi.fn(async () => fakeHandle())
    const host = new EngineHost({
      configPath: file,
      startSidecar,
      probe: vi.fn(async () => AUTH_PROBE),
    })

    const status = await host.start()

    expect(startSidecar).not.toHaveBeenCalled()
    expect(status.connected).toBe(false)
    expect(status.errorCode).toBe('ENGINE_UNAUTHORIZED')
    expect(status.error).toContain('访问令牌')
    expect(status.error).not.toContain(REMOTE.token)
    expect(host.getRuntime()).toBeNull()
  })

  it('地址缺失/带 userinfo 时直接报配置错误，不发起探测', async () => {
    const probe = vi.fn(async () => OK_PROBE)
    const startSidecar = vi.fn(async () => fakeHandle())
    const { file } = tempConfigPath()
    const host = new EngineHost({ configPath: file, startSidecar, probe })

    const missingUrl = await host.save({ mode: 'remote', url: '', token: 't' })
    expect(missingUrl.status.errorCode).toBe('ENGINE_URL_REQUIRED')

    const withCredentials = await host.save({
      mode: 'remote',
      url: 'http://user:pass@10.0.0.5:8000',
      token: 't',
    })
    expect(withCredentials.status.errorCode).toBe('ENGINE_URL_INVALID')
    expect(probe).not.toHaveBeenCalled()
    expect(startSidecar).not.toHaveBeenCalled()
  })
})

describe('EngineHost · 保存并重连', () => {
  it('先落盘再切换：本地 → 远程会停掉旧 sidecar，且不再 spawn', async () => {
    const { file } = tempConfigPath()
    const stop = vi.fn(async () => undefined)
    const startSidecar = vi.fn(async () => fakeHandle(stop))
    const probe = vi.fn(async () => OK_PROBE)
    const host = new EngineHost({ configPath: file, startSidecar, probe })

    await host.start()
    expect(startSidecar).toHaveBeenCalledTimes(1)

    const result = await host.save(REMOTE)

    expect(stop).toHaveBeenCalledTimes(1)
    expect(startSidecar).toHaveBeenCalledTimes(1)
    expect(result.status).toMatchObject({ mode: 'remote', connected: true })
    expect(JSON.parse(readFileSync(file, 'utf8'))).toEqual(REMOTE)
    expect(host.getRuntime()).toEqual({ baseUrl: REMOTE.url, token: REMOTE.token, mode: 'remote' })
  })

  it('保存本地模式只写三个字段，不把 token 写进日志', async () => {
    const { file } = tempConfigPath()
    const logs: string[] = []
    const host = new EngineHost({
      configPath: file,
      startSidecar: vi.fn(async () => fakeHandle()),
      log: (message) => logs.push(message),
    })

    await host.save({ mode: 'local', url: 'http://10.0.0.5:8000', token: 'saved-token' })

    const stored = JSON.parse(readFileSync(file, 'utf8')) as EngineConfig
    expect(Object.keys(stored).sort()).toEqual(['mode', 'token', 'url'])
    expect(stored.mode).toBe('local')
    expect(logs.join('\n')).not.toContain('saved-token')
  })
})
