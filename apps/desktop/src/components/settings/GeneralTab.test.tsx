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
import { AboutTab, GeneralTab } from './GeneralTab'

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

  it('真实状态码与耗时按结果渲染：401 走「未鉴权」提示，不伪装成可用', () => {
    const unauthorized: EngineTestResult = {
      ok: false,
      outcome: 'unauthorized',
      status: 401,
      latencyMs: 12,
      message: 'unauthorized (HTTP 401)',
    }
    const html = renderPanel(REMOTE, { testResult: unauthorized })
    expect(html).toContain('服务可达，但访问令牌无效或缺失。')
    expect(html).toContain('HTTP 401')
    expect(html).toContain('12 ms')
    expect(html).not.toContain('连接正常')
    expect(html).toContain('data-engine-test="unauthorized"')
  })

  it('三种探测结论渲染三种中文提示，且不回显 token', () => {
    const ok = renderPanel(REMOTE, {
      testResult: { ok: true, outcome: 'ok', status: 200, latencyMs: 8, message: 'status=ok' },
    })
    expect(ok).toContain('连接正常')
    expect(ok).toContain('data-engine-test="ok"')

    const unreachable = renderPanel(REMOTE, {
      testResult: {
        ok: false,
        outcome: 'unreachable',
        status: null,
        latencyMs: 4000,
        message: 'connect ECONNREFUSED 10.0.0.5:8000',
      },
    })
    expect(unreachable).toContain('连不上服务，请检查地址、端口与网络。')
    expect(unreachable).toContain('connect ECONNREFUSED')
    expect(unreachable).toContain('data-engine-test="unreachable"')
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

describe('probeEngine · 两段式鉴权探测', () => {
  /** 按顺序返回响应/抛错的 fetch 替身，记录每次调用的 URL 与 headers。 */
  function sequenceFetch(
    steps: Array<Response | Error>
  ): { fetchImpl: typeof fetch; calls: Array<[string, RequestInit]> } {
    const calls: Array<[string, RequestInit]> = []
    const fetchImpl = (async (url: string, init: RequestInit) => {
      calls.push([String(url), init])
      const step = steps.shift()
      if (step === undefined) {
        throw new Error('unexpected extra fetch')
      }
      if (step instanceof Error) {
        throw step
      }
      return step
    }) as unknown as typeof fetch
    return { fetchImpl, calls }
  }

  const healthOk = (): Response =>
    new Response(JSON.stringify({ status: 'ok' }), {
      status: 200,
      headers: { 'content-type': 'application/json' },
    })

  it('鉴权通过：先匿名探 health，再带 Bearer 探 system/ping', async () => {
    const { fetchImpl, calls } = sequenceFetch([
      healthOk(),
      new Response(JSON.stringify({ ok: true, status: 'ok' }), {
        status: 200,
        headers: { 'content-type': 'application/json' },
      }),
    ])
    const times = [1000, 1042]
    const result = await probeEngine(
      { url: 'http://10.0.0.5:8000/', token: 'secret-token' },
      { fetchImpl, now: () => times.shift() ?? 1042 }
    )

    expect(result).toEqual({
      ok: true,
      outcome: 'ok',
      status: 200,
      latencyMs: 42,
      message: 'status=ok',
    })
    expect(calls).toHaveLength(2)
    expect(calls[0][0]).toBe('http://10.0.0.5:8000/api/v1/health')
    expect((calls[0][1].headers as Record<string, string>).Authorization).toBeUndefined()
    expect(calls[1][0]).toBe('http://10.0.0.5:8000/api/v1/system/ping')
    expect((calls[1][1].headers as Record<string, string>).Authorization).toBe(
      'Bearer secret-token'
    )
  })

  it('未鉴权：health 200 但需鉴权端点 401，结论是 unauthorized 而不是连不上', async () => {
    const { fetchImpl, calls } = sequenceFetch([
      healthOk(),
      new Response('unauthorized', { status: 401 }),
    ])
    const result = await probeEngine(
      { url: 'http://10.0.0.5:8000', token: 'wrong-token' },
      { fetchImpl, now: () => 10 }
    )

    expect(calls).toHaveLength(2)
    expect(result).toMatchObject({ ok: false, outcome: 'unauthorized', status: 401, latencyMs: 0 })
    expect(result.message).toContain('401')
    expect(result.message).not.toContain('wrong-token')
  })

  it('连不上：health 阶段网络失败，status 为 null 且消息不含 token', async () => {
    const token = 'super-secret-token'
    const { fetchImpl, calls } = sequenceFetch([
      new Error('connect ECONNREFUSED 10.0.0.5:8000'),
    ])
    const result = await probeEngine(
      { url: 'http://10.0.0.5:8000', token },
      { fetchImpl, now: () => 5 }
    )

    expect(calls).toHaveLength(1)
    expect(result).toMatchObject({ ok: false, outcome: 'unreachable', status: null })
    expect(result.message).toContain('ECONNREFUSED')
    expect(result.message).not.toContain(token)
  })

  it('health 非 2xx（地址上不是 Koven）也算 unreachable，并如实带状态码', async () => {
    const { fetchImpl } = sequenceFetch([new Response('not found', { status: 404 })])
    const result = await probeEngine(
      { url: 'http://10.0.0.5:8000', token: 't' },
      { fetchImpl, now: () => 1 }
    )

    expect(result).toMatchObject({ ok: false, outcome: 'unreachable', status: 404 })
    expect(result.message).toContain('404')
  })

  it('鉴权端点 403 也归为 unauthorized（令牌被拒）', async () => {
    const { fetchImpl } = sequenceFetch([healthOk(), new Response('forbidden', { status: 403 })])
    const result = await probeEngine(
      { url: 'http://10.0.0.5:8000', token: 't' },
      { fetchImpl, now: () => 1 }
    )
    expect(result).toMatchObject({ ok: false, outcome: 'unauthorized', status: 403 })
  })
})


describe('GeneralTab · 关于', () => {
  it('版本显示构建注入的真实版本，而不是写死的旧值', () => {
    const html = render(<AboutTab />)
    expect(__APP_VERSION__).toMatch(/^\d+\.\d+\.\d+/)
    expect(html).toContain(__APP_VERSION__)
    if (__APP_VERSION__ !== '0.1.0') {
      expect(html).not.toContain('>0.1.0<')
    }
  })
})

describe('GeneralTab · 引擎文案', () => {
  const OLD_SENTENCES = [
    '选择本机运行，或直接连接你在服务器上运行的地址。',
    '应用启动时自动在本机运行服务（随机端口 + 每次会话独立令牌）。',
    '不在本机运行服务，直接连接你填写的服务地址。',
    '服务根地址，形如 http://192.168.1.20:8000。',
    '与服务端启动时使用的令牌一致；只保存在本机 engine.json。',
    '设置保存在本机，下次启动继续使用。',
  ]

  it('顶部只剩一句说明（≤18 字），本地与远程渲染都不含旧解释句', () => {
    const local = render(<GeneralTab />)
    const remote = renderPanel(REMOTE)

    expect(local).toContain('远程模式不启动本机服务')
    expect('远程模式不启动本机服务'.length).toBeLessThanOrEqual(18)
    for (const html of [local, remote]) {
      for (const old of OLD_SENTENCES) {
        expect(html).not.toContain(old)
      }
      // 行内不再挂解释段落：地址 / 令牌 / 操作行只剩 label 与控件。
      expect(html).not.toContain('形如 http://')
      expect(html).not.toContain('engine.json')
    }
  })

  it('远程模式仍保留操作按钮与「发生了什么 + 下一步」的错误文案', () => {
    const html = renderPanel({ ...REMOTE, url: 'ftp://nope' })
    expect(html).toContain('测试连接')
    expect(html).toContain('保存并重连')
    expect(html).toContain('地址必须是 http:// 或 https:// 开头的完整 URL。')
  })

  it('英文侧同步收敛：顶部一句、旧解释句不出现', () => {
    const html = render(<GeneralTab />, 'en-US')
    expect(html).toContain('Remote mode starts no local service')
    for (const old of [
      'The local engine starts with the app; the remote engine connects to koven serve on Linux.',
      'The app launches a bundled backend on a random port with a per-session token.',
      'Do not launch a local backend; connect to the address you enter.',
      'Service root, for example http://192.168.1.20:8000.',
      'Must match the server token; stored only in the local engine.json.',
      'The setting is stored on this device and reused on next launch.',
    ]) {
      expect(html).not.toContain(old)
    }
  })
})

describe('GeneralTab · 文案红线', () => {
  it('顶部只留一句说明（≤18 字），行内不再有解释句', () => {
    const html = render(<GeneralTab />)
    expect(html).toContain('>只影响本机界面<')
    expect('只影响本机界面'.length).toBeLessThanOrEqual(18)
    for (const forbidden of [
      '不影响团队的工作方式',
      '切换立即生效并记住',
      '这些偏好只影响这台电脑',
      '打包系统信息',
      '选择你自己的路径',
      '显示 config.yaml 里的真实值',
      '接口',
    ]) {
      expect(html).not.toContain(forbidden)
    }
  })
})
