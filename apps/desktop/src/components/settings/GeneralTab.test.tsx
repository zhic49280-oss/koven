/**
 * 设置 → 通用 → 引擎：渲染 / 模式切换 / 远程校验 / 健康探测（vitest）。
 *
 * 全部离线：组件用 SSR 渲染；健康探测通过注入的 fetchImpl，不访问真实网络。
 */

import { describe, expect, it, vi } from 'vitest'
import type { ReactNode } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'

import { I18nProvider } from '@/i18n'
import type { EngineConfig, EngineStatus, EngineTestResult } from '../../../shared/engine'
import { probeEngine } from '../../../shared/engine'
import { EnginePanel } from './EnginePanel'
import type { EngineBridge } from './engineSettings'
import {
  engineDraftProblem,
  engineDraftReducer,
  saveEngineDraft,
  testEngineDraft,
} from './engineSettings'
import { GeneralTab } from './GeneralTab'

const REMOTE: EngineConfig = {
  mode: 'remote',
  url: 'http://10.0.0.5:8000',
  token: 'token-abc',
}

const LOCAL_STATUS: EngineStatus = {
  mode: 'local',
  connected: true,
  baseUrl: 'http://127.0.0.1:51234',
  error: null,
  errorCode: null,
}

function render(node: ReactNode, locale: 'zh-CN' | 'en-US' = 'zh-CN'): string {
  return renderToStaticMarkup(<I18nProvider initialLocale={locale}>{node}</I18nProvider>)
}

function renderPanel(config: EngineConfig, overrides: Partial<Parameters<typeof EnginePanel>[0]> = {}): string {
  return render(
    <EnginePanel
      config={config}
      status={LOCAL_STATUS}
      testing={false}
      saving={false}
      testResult={null}
      notice={null}
      error={null}
      onChange={() => undefined}
      onTest={() => undefined}
      onSave={() => undefined}
      {...overrides}
    />
  )
}

describe('GeneralTab · 引擎区块', () => {
  it('默认渲染本地模式：有服务标题、单选本地，且不显示远程输入框', () => {
    const html = render(<GeneralTab />)
    expect(html).toContain('本机或远程服务')
    expect(html).toContain('data-engine-mode="local"')
    expect(html).toContain('本地')
    expect(html).not.toContain('id="engine-url"')
    expect(html).not.toContain('id="engine-token"')
  })

  it('远程模式渲染地址与密码输入框，并把当前值带出来', () => {
    const html = renderPanel(REMOTE)
    expect(html).toContain('data-engine-mode="remote"')
    expect(html).toContain('id="engine-url"')
    expect(html).toContain('value="http://10.0.0.5:8000"')
    expect(html).toContain('id="engine-token"')
    expect(html).toContain('type="password"')
    expect(html).toContain('value="token-abc"')
    expect(html).toContain('测试连接')
  })

  it('远程地址非法时提示错误并禁用测试/保存', () => {
    const html = renderPanel({ ...REMOTE, url: 'ftp://nope' })
    expect(html).toContain('data-engine-problem="url_invalid"')
    expect(html).toContain('地址必须是 http:// 或 https:// 开头的完整 URL')
    expect(html.match(/disabled=""/g)?.length ?? 0).toBeGreaterThanOrEqual(2)
  })

  it('真实状态码与耗时按结果渲染，失败不伪装成可用', () => {
    const failed: EngineTestResult = {
      ok: false,
      status: 401,
      latencyMs: 12,
      message: 'HTTP 401',
    }
    const html = renderPanel(REMOTE, { testResult: failed })
    expect(html).toContain('连接失败')
    expect(html).toContain('HTTP 401')
    expect(html).toContain('12 ms')
    expect(html).not.toContain('连接正常')
  })
})

describe('engineDraftReducer · 模式切换', () => {
  it('切到远程再切回本地，已填写的地址与 token 保留', () => {
    const filled = engineDraftReducer(
      engineDraftReducer({ mode: 'local', url: '', token: '' }, { type: 'url', url: REMOTE.url }),
      { type: 'token', token: REMOTE.token }
    )
    const remote = engineDraftReducer(filled, { type: 'mode', mode: 'remote' })
    expect(remote).toEqual(REMOTE)

    const backToLocal = engineDraftReducer(remote, { type: 'mode', mode: 'local' })
    expect(backToLocal.mode).toBe('local')
    expect(backToLocal.url).toBe(REMOTE.url)
    expect(backToLocal.token).toBe(REMOTE.token)
  })
})

describe('远程必填校验', () => {
  it('本地模式永远合法；远程缺地址/缺 token/协议错误分别给出稳定 code', () => {
    expect(engineDraftProblem({ mode: 'local', url: '', token: '' })).toBeNull()
    expect(engineDraftProblem({ mode: 'remote', url: '', token: 't' })).toBe('url_required')
    expect(engineDraftProblem({ ...REMOTE, token: '' })).toBe('token_required')
    expect(engineDraftProblem({ ...REMOTE, url: 'http://user:pass@host:1' })).toBe('url_invalid')
    expect(engineDraftProblem({ ...REMOTE, url: '192.168.1.2:8000' })).toBe('url_invalid')
    expect(engineDraftProblem(REMOTE)).toBeNull()
  })
})

function fakeBridge(overrides: Partial<EngineBridge> = {}): EngineBridge {
  return {
    getEngineConfig: vi.fn(async () => REMOTE),
    getEngineStatus: vi.fn(async () => LOCAL_STATUS),
    saveEngineConfig: vi.fn(async (config: EngineConfig) => ({
      config,
      status: { ...LOCAL_STATUS, mode: config.mode },
    })),
    testEngineConnection: vi.fn(async () => ({ ok: true, status: 200, latencyMs: 8, message: 'status=ok' })),
    ...overrides,
  }
}

describe('设置页桥调用', () => {
  it('测试连接前先规整地址（去尾部斜杠）并 trim token', async () => {
    const bridge = fakeBridge()
    const result = await testEngineDraft(bridge, {
      mode: 'remote',
      url: 'http://10.0.0.5:8000/',
      token: '  token-abc  ',
    })
    expect(bridge.testEngineConnection).toHaveBeenCalledWith({
      url: 'http://10.0.0.5:8000',
      token: 'token-abc',
    })
    expect(result.ok).toBe(true)
  })

  it('非法输入不发请求', async () => {
    const bridge = fakeBridge()
    const result = await testEngineDraft(bridge, { ...REMOTE, url: '' })
    expect(bridge.testEngineConnection).not.toHaveBeenCalled()
    expect(result).toMatchObject({ ok: false, status: null, message: 'url_required' })
  })

  it('保存走主进程的 saveEngineConfig；非法输入直接抛 code', async () => {
    const bridge = fakeBridge()
    await saveEngineDraft(bridge, REMOTE)
    expect(bridge.saveEngineConfig).toHaveBeenCalledWith(REMOTE)

    await expect(saveEngineDraft(bridge, { ...REMOTE, token: '' })).rejects.toThrow('token_required')
    expect(bridge.saveEngineConfig).toHaveBeenCalledTimes(1)
  })
})

describe('probeEngine · 真实状态码与耗时', () => {
  it('200 返回 ok + 真实耗时，请求带 Bearer 与 health 路径', async () => {
    const fetchImpl = vi.fn(async () =>
      new Response(JSON.stringify({ status: 'ok' }), {
        status: 200,
        headers: { 'content-type': 'application/json' },
      })
    ) as unknown as typeof fetch
    const times = [1000, 1042]
    const result = await probeEngine(
      { url: 'http://10.0.0.5:8000/', token: 'secret-token' },
      { fetchImpl, now: () => times.shift() ?? 1042 }
    )

    expect(result).toEqual({ ok: true, status: 200, latencyMs: 42, message: 'status=ok' })
    const [url, init] = (fetchImpl as unknown as { mock: { calls: [string, RequestInit][] } }).mock.calls[0]
    expect(url).toBe('http://10.0.0.5:8000/api/v1/system/ping')
    expect((init.headers as Record<string, string>).Authorization).toBe('Bearer secret-token')
  })

  it('401 如实返回失败状态码，不当成已连接', async () => {
    const fetchImpl = vi.fn(async () => new Response('unauthorized', { status: 401 })) as unknown as typeof fetch
    const result = await probeEngine(
      { url: 'http://10.0.0.5:8000', token: 'secret-token' },
      { fetchImpl, now: () => 10 }
    )
    expect(result.ok).toBe(false)
    expect(result.status).toBe(401)
    expect(result.latencyMs).toBe(0)
  })

  it('网络失败 status 为 null，错误消息不含 token', async () => {
    const token = 'super-secret-token'
    const fetchImpl = vi.fn(async () => {
      throw new Error('connect ECONNREFUSED 10.0.0.5:8000')
    }) as unknown as typeof fetch
    const result = await probeEngine(
      { url: 'http://10.0.0.5:8000', token },
      { fetchImpl, now: () => 5 }
    )
    expect(result.status).toBeNull()
    expect(result.ok).toBe(false)
    expect(result.message).toContain('ECONNREFUSED')
    expect(result.message).not.toContain(token)
  })
})
