import { _electron as electron, expect, test } from '@playwright/test'
import type { ElectronApplication, Page } from '@playwright/test'
import { execFileSync, spawn } from 'node:child_process'
import type { ChildProcess } from 'node:child_process'
import { existsSync, mkdirSync, rmSync, writeFileSync } from 'node:fs'
import { join, resolve } from 'node:path'

/**
 * P5-02 离线 E2E：真实 Electron + 真实 Python Sidecar + 确定性 mock LLM。
 *
 * 整条链路全部走真实进程间通信：
 *   空态加仓库 → 配 Provider（自定义端点指向 mock）→ 新建会话 → 发任务 →
 *   架构师拆卡 → 成员改码 + 证据门禁 → verifier 白纸验收 → Merge Queue 合入
 *   → ToolLogsDrawer → MemoryInspectorDrawer → 从 Wave 检查点 Fork → 关闭无残留。
 *
 * 唯一不在 UI 上的两步是「advance / merges」：渲染层当前没有对应控件（产品缺口，
 * 已在交付说明里记录），测试通过 preload 桥拿到的 baseUrl+token 直接调用同一份
 * Sidecar REST，再让 UI 通过 WS/snapshot 反映真实状态，不写假数据。
 */

const HERE = __dirname
const APPS_DESKTOP = resolve(HERE, '..')
const REPO_ROOT = resolve(APPS_DESKTOP, '..', '..')
const FIXTURE = join(HERE, 'fixtures', 'mock_llm_server.py')
const SHOTS = join(REPO_ROOT, 'docs', 'design', 'od', 'screenshots')
const TMP_REPO = 'E:/ds-tmp/e2e-repo'
const MODEL = 'koven-mock'

const PYTHON =
  process.env.KOVEN_PYTHON?.trim() ||
  join(REPO_ROOT, 'backend', '.venv', 'Scripts', 'python.exe')

/** worktree 路径硬上限 90：数据根尽量留在仓库 .tmp，太深时退到同盘短目录。 */
function pickHome(): string {
  const inRepo = join(REPO_ROOT, '.tmp', 'e2e-home')
  return inRepo.length + '/wt/12345678/12345678'.length < 90 ? inRepo : 'E:/ds-tmp/e2e-home'
}

const HOME = process.env.KOVEN_E2E_HOME?.trim() || pickHome()


/** 临时 git 仓库：greet.py 返回 hello，测试期望 hello world（TDD 红）。 */
function prepareRepo(): void {
  rmSync(TMP_REPO, { recursive: true, force: true })
  mkdirSync(join(TMP_REPO, 'tests'), { recursive: true })
  writeFileSync(join(TMP_REPO, 'pytest.ini'), '[pytest]\n', 'utf8')
  writeFileSync(join(TMP_REPO, 'greet.py'), 'def greet():\n    return "hello"\n', 'utf8')
  writeFileSync(
    join(TMP_REPO, 'tests', 'test_greet.py'),
    'from greet import greet\n\n\ndef test_greet():\n    assert greet() == "hello world"\n',
    'utf8'
  )
  git(['init', '-q', '--initial-branch=main'])
  git(['add', '-A'])
  git(['commit', '-q', '-m', 'init: greet returns hello (test expects hello world)'])
}

function git(args: string[], cwd = TMP_REPO): string {
  return execFileSync(
    'git',
    ['-C', cwd, '-c', 'user.name=Koven E2E', '-c', 'user.email=e2e@koven.local', ...args],
    { encoding: 'utf8', timeout: 120_000 }
  ).trim()
}

interface MockServer {
  proc: ChildProcess
  baseUrl: string
  stop: () => Promise<void>
}

/** 起确定性 mock LLM（stdlib http.server），读 stdout 一行拿到了真实端口。 */
async function startMockLlm(): Promise<MockServer> {
  const proc = spawn(PYTHON, [FIXTURE, '--host', '127.0.0.1', '--port', '0'], {
    cwd: REPO_ROOT,
    env: { ...process.env, PYTHONUTF8: '1' },
    windowsHide: true,
  })
  const port = await new Promise<number>((resolvePort, reject) => {
    let buffer = ''
    const timer = setTimeout(() => reject(new Error('mock LLM 未在 20s 内 READY')), 20_000)
    proc.stdout?.setEncoding('utf8')
    proc.stdout?.on('data', (chunk: string) => {
      buffer += chunk
      const match = /MOCK_LLM_READY (\{.*\})/.exec(buffer)
      if (match) {
        clearTimeout(timer)
        resolvePort(Number(JSON.parse(match[1]).port))
      }
    })
    proc.stderr?.setEncoding('utf8')
    proc.stderr.on('data', (chunk: string) => process.stdout.write(`[mock] ${chunk}`))
    proc.on('exit', (code) => reject(new Error(`mock LLM exited early: ${String(code)}`)))
  })
  return {
    proc,
    baseUrl: `http://127.0.0.1:${port}`,
    stop: async () => {
      if (proc.exitCode === null && proc.pid !== undefined) {
        proc.kill()
        await new Promise((done) => setTimeout(done, 300))
      }
    },
  }
}


interface ApiResult<T> {
  status: number
  body: T
}

/** 从渲染层自己的 preload 桥拿 baseUrl+token，再打同一份 Sidecar REST。 */
async function api<T = any>(page: Page, path: string, init: RequestInit = {}): Promise<ApiResult<T>> {
  return page.evaluate(
    async ({ path: target, init: requestInit }) => {
      const runtime = await (window as any).ds.getRuntime()
      if (!runtime) {
        throw new Error('renderer preload bridge returned no runtime')
      }
      const response = await fetch(`${runtime.baseUrl}/api/v1${target}`, {
        ...requestInit,
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${runtime.token}`,
          ...(requestInit.headers ?? {}),
        },
      })
      const text = await response.text()
      return { status: response.status, body: text.length > 0 ? JSON.parse(text) : null }
    },
    { path, init }
  )
}

async function apiOk<T = any>(page: Page, path: string, init: RequestInit = {}): Promise<T> {
  const result = await api<T>(page, path, init)
  if (result.status < 200 || result.status >= 300) {
    throw new Error(`${init.method ?? 'GET'} ${path} -> ${result.status}: ${JSON.stringify(result.body)}`)
  }
  return result.body
}

async function poll<T>(
  probe: () => Promise<T | null | undefined>,
  label: string,
  timeoutMs = 180_000,
  intervalMs = 1000
): Promise<T> {
  const deadline = Date.now() + timeoutMs
  let last: unknown
  while (Date.now() < deadline) {
    try {
      const value = await probe()
      if (value !== null && value !== undefined) {
        return value
      }
    } catch (error) {
      last = error
    }
    await new Promise((done) => setTimeout(done, intervalMs))
  }
  throw new Error(`等待超时：${label}${last ? ` (last error: ${String(last)})` : ''}`)
}

async function shoot(page: Page, name: string): Promise<void> {
  mkdirSync(SHOTS, { recursive: true })
  await page.screenshot({ path: join(SHOTS, name) })
}

async function launchApp(): Promise<ElectronApplication> {
  const env: Record<string, string | undefined> = {
    ...process.env,
    KOVEN_HOME: HOME,
    KOVEN_PYTHON: PYTHON,
    KOVEN_SHELL: 'cmd',
    PYTHONUTF8: '1',
    PATH: `${PYTHON.replace(/[\\/]python\.exe$/i, '')};${process.env.PATH ?? ''}`,
  }
  delete env.ELECTRON_RUN_AS_NODE
  delete env.KOVEN_SMOKE
  // 从仓库根跑 Playwright 时 cwd 是仓库根，默认 electron 解析会落空；
  // 显式指向 apps/desktop 的 electron 可执行文件，两个入口行为一致。
  const executablePath = join(
    APPS_DESKTOP,
    'node_modules',
    'electron',
    'dist',
    process.platform === 'win32' ? 'electron.exe' : 'electron'
  )
  return electron.launch({ args: ['.'], cwd: APPS_DESKTOP, executablePath, env })
}

const GOAL = [
  '目标：把 greet.py 里 greet() 的返回值从 hello 改成 hello world，并让 tests/test_greet.py 通过。',
  "严格按顺序调用工具（不要写代码、不要跑命令）：1) koven_init_run；2) koven_lock_contract；3) koven_dispatch_wave；",
  '4) 用一句话回复：已派发第 1 轮，等待子成员。',
].join('\n')


function cardsOf(snapshot: any): any[] {
  const out: any[] = []
  for (const run of snapshot?.runs ?? []) {
    for (const wave of run?.waves ?? []) {
      for (const card of wave?.cards ?? []) {
        out.push({ ...card, runId: run.id, wave: wave.wave ?? card.wave })
      }
    }
  }
  return out
}

test('offline swarm smoke: onboarding → swarm run → merge → drawers → fork', async () => {
  test.setTimeout(600_000)
  rmSync(HOME, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 })
  mkdirSync(HOME, { recursive: true })
  prepareRepo()

  const mock = await startMockLlm()
  let app: ElectronApplication | null = null
  const appConsole: string[] = []
  try {
    app = await launchApp()
    const page = await app.firstWindow()
    page.on('console', (message) => appConsole.push(`${message.type()}: ${message.text()}`))
    page.on('pageerror', (error) => appConsole.push(`pageerror: ${error.message}`))
    await page.waitForLoadState('domcontentloaded')

    // 原生选目录对话框无法在 headless 下点：仅替换主进程 dialog 返回值，
    // 之后的 POST /projects 仍由真实 IPC → Sidecar 完成。
    await app.evaluate(({ dialog }, target) => {
      dialog.showOpenDialog = async () => ({ canceled: false, filePaths: [target] })
    }, TMP_REPO)

    // 1. 空态添加本地测试 Git 仓库
    await expect(page.getByTestId('empty-onboarding')).toBeVisible({ timeout: 60_000 })
    await shoot(page, 'e2e-onboarding-empty.png')
    await page.getByTestId('onboarding-add-project').click()
    await expect(page.getByTestId('onboarding-open-settings')).toBeEnabled({ timeout: 60_000 })

    // 2. 配置 Provider：自定义端点指向本机 mock
    await page.getByTestId('onboarding-open-settings').click()
    await expect(page.locator('[data-settings-tab="models"]')).toBeVisible({ timeout: 30_000 })
    // 模型页 config 是异步加载的：先等任一入口出现，再决定走哪条路径
    await expect(
      page
        .locator('[data-model-goto-providers], [data-action="toggle-presets"], [data-provider-add="1"]')
        .first()
    ).toBeVisible({ timeout: 60_000 })
    const gotoProviders = page.locator('[data-model-goto-providers]')
    if ((await gotoProviders.count()) > 0) {
      await gotoProviders.click()
      await expect(page.locator('[data-settings-tab="providers"]')).toBeVisible({ timeout: 30_000 })
    }
    await page.locator('[data-action="toggle-presets"], [data-provider-add="1"]').first().click()
    await page.locator('[data-preset-id="custom"] .ds-cfg-preset-row__head').click()
    await page.locator('[data-preset-base-url="custom"]').fill(`${mock.baseUrl}/v1`)
    await page.locator('[data-preset-model="custom"]').fill(MODEL)
    await page.locator('[data-preset-name="custom"]').fill('Mock LLM')
    await page.locator('[data-preset-key="custom"]').fill('sk-mock')
    await page.locator('[data-preset-save="custom"]').click()
    await expect(page.locator('[data-provider-id^="custom"]')).toBeVisible({ timeout: 60_000 })
    await expect(page.locator('[data-provider-last-test="ok"]').first()).toBeVisible({ timeout: 60_000 })
    await shoot(page, 'e2e-provider-config.png')
    await page.getByTestId('settings-close').click()
    // 只断言 workbench 不够：设置弹窗是覆盖层，workbench 在它后面一直可见。
    await expect(page.locator('.kv-settings-scrim')).toHaveCount(0, { timeout: 30_000 })
    await expect(page.locator('.ds-workbench')).toBeVisible({ timeout: 60_000 })

    // 3. 新建会话（UX-08 之后点击即建，不再弹标题/模式对话框）
    await page.getByTestId('new-session').click()
    await expect(page.getByTestId('session-row').first()).toBeVisible({ timeout: 60_000 })
    const panel = page.locator('[data-team-panel]')
    await expect(panel).toHaveAttribute('data-session-id', /.+/, { timeout: 60_000 })
    const sessionId = (await panel.getAttribute('data-session-id')) as string
    expect(sessionId.length).toBeGreaterThan(0)
    // UX-08 之后新建会话不再选模式（默认 agent_mode=chat）；协作模式改用 PATCH 切过去。
    await apiOk(page, `/sessions/${sessionId}`, {
      method: 'PATCH',
      body: JSON.stringify({ agent_mode: 'collab' }),
      headers: { 'Content-Type': 'application/json' },
    })

    // 4. 发任务 → 架构师真实拆卡
    await expect(page.getByTestId('composer-input')).toBeEnabled({ timeout: 30_000 })
    await page.getByTestId('composer-input').fill(GOAL)
    await page.getByTestId('composer-send').click()


    const run = await poll(
      async () => {
        const snapshot = await apiOk<any>(page, `/sessions/${sessionId}/snapshot`)
        const first = (snapshot.runs ?? [])[0]
        return first?.id ? first : null
      },
      'architect 创建 Run',
      180_000
    )
    expect(run.id.length).toBeGreaterThan(0)

    // 5. 看板出现真实卡片；成员跑完改码 + 证据门禁
    const developerCard = await poll(
      async () => {
        const snapshot = await apiOk<any>(page, `/sessions/${sessionId}/snapshot`)
        const card = cardsOf(snapshot).find((item) => item.role === 'backend' && item.subagent_id)
        return card && ['review', 'blocked', 'interrupted'].includes(card.status)
          ? card
          : null
      },
      'backend 卡片 settle',
      240_000
    )
    expect(developerCard.status).toBe('review')
    expect(String(developerCard.summary ?? '').length).toBeGreaterThan(0)

    await page.locator('[data-team-tab="board"]').click()
    const boardCard = page.locator('[data-card-id]').first()
    await expect(boardCard).toBeVisible({ timeout: 60_000 })
    await boardCard.scrollIntoViewIfNeeded()
    await shoot(page, 'e2e-board.png')

    // 6. advance 启动 verifier → 白纸验收通过 → 再 advance 收口 Run
    const firstAdvance = await apiOk<any>(page, `/sessions/${sessionId}/runs/${run.id}/advance`, {
      method: 'POST',
      body: '{}',
    })
    expect(firstAdvance.launched_verifiers).toBeGreaterThan(0)

    const verifierCard = await poll(
      async () => {
        const snapshot = await apiOk<any>(page, `/sessions/${sessionId}/snapshot`)
        const card = cardsOf(snapshot).find((item) => item.verifier_subagent_id)
        return card && ['done', 'blocked', 'interrupted', 'develop'].includes(card.status)
          ? card
          : null
      },
      'verifier 卡片 settle',
      240_000
    )
    expect(verifierCard.status).toBe('done')

    const secondAdvance = await poll(
      async () => {
        const result = await apiOk<any>(page, `/sessions/${sessionId}/runs/${run.id}/advance`, {
          method: 'POST',
          body: '{}',
        })
        return result.phase === 'completed' ? result : null
      },
      'Run 收口 completed',
      60_000,
      500
    )
    expect(secondAdvance.phase).toBe('completed')

    // 7. 会话 worktree 提交 → 两级 Merge Queue 合入 main
    const session = await apiOk<any>(page, `/sessions/${sessionId}`)
    const worktree = String(session.worktree_path || '')
    expect(worktree.length).toBeGreaterThan(0)
    git(['add', '-A'], worktree)
    git(['commit', '-q', '-m', 'feat: greet returns hello world (e2e)'], worktree)
    const merge = await apiOk<any>(page, `/sessions/${sessionId}/merges`, {
      method: 'POST',
      body: JSON.stringify({ merge_level: 'session_to_base', run_id: run.id }),
    })
    expect(merge.status).toBe('merged')
    expect(git(['show', 'main:greet.py'])).toContain('hello world')


    // 8. UI 证据：Wave 卡 → ToolLogsDrawer → MemoryInspectorDrawer → Fork 新会话
    await expect(page.getByTestId('wave-card').first()).toBeVisible({ timeout: 90_000 })

    await page.getByTestId('open-tool-logs').click()
    await expect(page.getByTestId('tool-logs-drawer')).toBeVisible({ timeout: 30_000 })
    await expect(page.locator('[data-log-id]').first()).toBeVisible({ timeout: 60_000 })
    await shoot(page, 'e2e-tool-logs.png')
    await page.getByTestId('close-tool-logs').click()

    // 健康条详情默认折叠：先展开，再点记忆入口
    await page.getByTestId('context-details-toggle').click()
    await page.getByTestId('health-pill').click()
    await expect(page.getByTestId('memory-drawer')).toBeVisible({ timeout: 30_000 })
    await shoot(page, 'e2e-memory-drawer.png')
    await page.getByTestId('memory-close').click()

    const rowsBefore = await page.getByTestId('session-row').count()
    await page.locator('[data-testid="wave-card"] [data-testid="fork-from-wave"]').first().click()
    await expect(page.getByTestId('session-row')).toHaveCount(rowsBefore + 1, { timeout: 60_000 })
    const forkedSessionId = await page.locator('[data-team-panel]').getAttribute('data-session-id')
    expect(forkedSessionId).not.toBe(sessionId)
    await expect(page.locator('.ds-workbench')).toBeVisible()
    await shoot(page, 'e2e-fork-session.png')

    // 9. 关闭应用 → 无 sidecar / Electron 残留
    await app.close()
    app = null
    // 先等 Electron 主进程真正退出（sidecar 的父进程监控以此为准），再查 sidecar。
    await expect.poll(
      () =>
        residualPids(
          join(APPS_DESKTOP, 'node_modules', 'electron', 'dist', 'electron.exe'),
          '--type='
        ),
      { timeout: 60_000 }
    ).toEqual([])
    await expect.poll(() => residualPids('koven.server_main'), { timeout: 60_000 }).toEqual([])
    await expect.poll(() => residualPids('e2e-home'), { timeout: 60_000 }).toEqual([])
  } catch (error) {
    if (app !== null) {
      await app.close().catch(() => undefined)
    }
    console.error(`[e2e] renderer console (${appConsole.length} lines):`)
    console.error(appConsole.slice(-80).join('\n'))
    throw error
  } finally {
    await mock.stop()
  }
})


/** 用 Win32_Process 命令行走查残留进程；只返回 pid 数组，不杀任何东西。 */
function residualPids(pattern: string, exclude = ''): number[] {
  const safe = pattern.replace(/'/g, "''")
  const notLike = exclude.length > 0 ? ` -and $_.CommandLine -notlike '*${exclude.replace(/'/g, "''")}*'` : ''
  const script =
    `Get-CimInstance Win32_Process | Where-Object { $_.ProcessId -ne $PID -and $_.CommandLine -like '*${safe}*'${notLike} } ` +
    `| ForEach-Object { $_.ProcessId }`
  try {
    const out = execFileSync('powershell', ['-NoProfile', '-NonInteractive', '-Command', script], {
      encoding: 'utf8',
      timeout: 30_000,
    })
    return out
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter((line) => line.length > 0)
      .map((line) => Number(line))
      .filter((pid) => Number.isFinite(pid))
  } catch {
    return []
  }
}
