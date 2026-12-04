/**
 * P1-02 验收测试（`node --test`，真实子进程，不 mock）。
 *
 * 覆盖：
 * 1. ``READY`` 解析的严格边界（端口/pid 非法一律拒绝）；
 * 2. 真实 Python Sidecar：token 64 hex、``/api/v1/health`` 200、无 token
 *    ``/api/v1/projects`` 401、``stop()`` 后 pid 消失；
 * 3. 崩溃重启预算：立即退出的假 Python 脚本 → 初始 1 次 + 3 次退避重启，
 *    第 4 次崩溃标记 ``crashed`` 并落 ``sidecar-crash.log``，不再派生。
 *
 * 临时文件全部写在仓库 ``.tmp/p1-02`` 下（.gitignore 已覆盖）。
 */

import assert from 'node:assert/strict'
import { existsSync, mkdirSync, mkdtempSync, readFileSync, writeFileSync } from 'node:fs'
import { join, resolve } from 'node:path'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

import {
  SidecarConfigError,
  SidecarCrashError,
  bundledSidecarPath,
  parseReadyLine,
  resolveSidecarLaunch,
  startSidecar
} from '../electron/sidecar.ts'

const TEST_DIR = fileURLToPath(new URL('.', import.meta.url))
const REPO_ROOT = resolve(TEST_DIR, '../../..')
const PYTHON =
  process.env.KOVEN_PYTHON ??
  join(REPO_ROOT, 'backend', '.venv', 'Scripts', 'python.exe')
const TMP_ROOT = join(REPO_ROOT, '.tmp', 'p1-02')
const FAKE_SIDECAR = join(TEST_DIR, 'fixtures', 'fake_sidecar_crash.py')

mkdirSync(TMP_ROOT, { recursive: true })

function pidAlive(pid) {
  try {
    process.kill(pid, 0)
    return true
  } catch (error) {
    // EPERM 说明进程存在但不属于当前用户；只有 ESRCH 才算消失。
    return error?.code === 'EPERM'
  }
}

async function waitPidGone(pid, timeoutMs = 10_000) {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    if (!pidAlive(pid)) {
      return
    }
    await new Promise((done) => setTimeout(done, 100))
  }
  assert.fail(`pid ${pid} is still alive after ${timeoutMs}ms`)
}

test('parseReadyLine 只接受合法端口与 pid', () => {
  assert.deepEqual(parseReadyLine('READY {"port": 51234, "pid": 4242}'), {
    port: 51234,
    pid: 4242
  })
  assert.equal(parseReadyLine('READY {"port": 0, "pid": 4242}'), null)
  assert.equal(parseReadyLine('READY {"port": 70000, "pid": 4242}'), null)
  assert.equal(parseReadyLine('READY {"port": "51234", "pid": 4242}'), null)
  assert.equal(parseReadyLine('READY {"port": 51234, "pid": -1}'), null)
  assert.equal(parseReadyLine('READY {"port": 51234, "pid": 1.5}'), null)
  assert.equal(parseReadyLine('READY not-json'), null)
  assert.equal(parseReadyLine('SIDECAR {"port": 51234, "pid": 4242}'), null)
})

test('resolveSidecarLaunch 安装态：resources/sidecar/sidecar.exe 且参数为空', () => {
  const resources = mkdtempSync(join(TMP_ROOT, 'resources-'))
  const sidecarDir = join(resources, 'sidecar')
  mkdirSync(sidecarDir, { recursive: true })
  const exe = join(sidecarDir, 'sidecar.exe')
  writeFileSync(exe, '')

  assert.equal(bundledSidecarPath(resources, 'win32'), exe)
  const launch = resolveSidecarLaunch({
    packaged: true,
    resourcesPath: resources,
    env: {},
    repoRoot: REPO_ROOT
  })
  assert.equal(launch.mode, 'bundled')
  assert.equal(launch.command, exe)
  assert.deepEqual(launch.args, [], '冻结 sidecar 自带入口，不能再传 -m')
  assert.equal(launch.cwd, sidecarDir)
  assert.equal(launch.repoRoot, null)
})

test('resolveSidecarLaunch 安装态：缺 sidecar.exe 直接报配置错误', () => {
  const resources = mkdtempSync(join(TMP_ROOT, 'resources-empty-'))
  assert.throws(
    () => resolveSidecarLaunch({ packaged: true, resourcesPath: resources, env: {} }),
    (error) =>
      error instanceof SidecarConfigError && /bundled sidecar not found/.test(error.message)
  )
})

test('resolveSidecarLaunch 开发态：venv Python + -m koven.server_main', () => {
  const repo = mkdtempSync(join(TMP_ROOT, 'repo-dev-'))
  const backend = join(repo, 'backend')
  mkdirSync(join(backend, 'koven'), { recursive: true })
  writeFileSync(join(backend, 'koven', 'server_main.py'), '')
  const python = join(repo, 'backend', '.venv', 'Scripts', 'python.exe')
  mkdirSync(join(repo, 'backend', '.venv', 'Scripts'), { recursive: true })
  writeFileSync(python, '')

  const launch = resolveSidecarLaunch({ repoRoot: repo, env: {} })
  assert.equal(launch.mode, 'development')
  assert.equal(launch.command, python)
  assert.deepEqual(launch.args, ['-m', 'koven.server_main'])
  assert.equal(launch.cwd, backend)
  assert.equal(launch.repoRoot, repo)
})

test('resolveSidecarLaunch 开发态：无 .venv 时回退 .tmp/dist-runtime/sidecar.exe', () => {
  const repo = mkdtempSync(join(TMP_ROOT, 'repo-dist-'))
  mkdirSync(join(repo, 'backend', 'koven'), { recursive: true })
  writeFileSync(join(repo, 'backend', 'koven', 'server_main.py'), '')
  const distExe = join(repo, '.tmp', 'dist-runtime', 'sidecar', 'sidecar.exe')
  mkdirSync(join(repo, '.tmp', 'dist-runtime', 'sidecar'), { recursive: true })
  writeFileSync(distExe, '')

  const launch = resolveSidecarLaunch({ repoRoot: repo, env: {} })
  assert.equal(launch.mode, 'bundled')
  assert.equal(launch.command, distExe)
  assert.deepEqual(launch.args, [])
})

test('resolveSidecarLaunch：KOVEN_SIDECAR_EXE 覆盖开发态', () => {
  const repo = mkdtempSync(join(TMP_ROOT, 'repo-override-'))
  mkdirSync(join(repo, 'backend', 'koven'), { recursive: true })
  writeFileSync(join(repo, 'backend', 'koven', 'server_main.py'), '')
  const exe = join(repo, 'override', 'sidecar.exe')
  mkdirSync(join(repo, 'override'), { recursive: true })
  writeFileSync(exe, '')

  const launch = resolveSidecarLaunch({
    repoRoot: repo,
    env: { KOVEN_SIDECAR_EXE: exe }
  })
  assert.equal(launch.mode, 'bundled')
  assert.equal(launch.command, exe)
})

test(
  '真实 Sidecar：token 64 hex / health 200 / 无 token 401 / stop 后 pid 消失',
  { timeout: 120_000 },
  async (t) => {
    assert.ok(existsSync(PYTHON), `python interpreter not found: ${PYTHON}`)
    assert.ok(existsSync(FAKE_SIDECAR), `fixture missing: ${FAKE_SIDECAR}`)

    // 开发态引擎会拒绝与非隔离的安装版共用数据家目录（exit 2），这里显式给临时 KOVEN_HOME。
    const devHome = mkdtempSync(join(TMP_ROOT, 'home-'))
    const handle = await startSidecar({
      repoRoot: REPO_ROOT,
      pythonPath: PYTHON,
      logDir: TMP_ROOT,
      env: { KOVEN_HOME: devHome }
    })
    t.after(async () => {
      await handle.stop()
    })

    assert.equal(handle.state, 'ready')
    assert.equal(handle.token.length, 64)
    assert.match(handle.token, /^[0-9a-f]{64}$/)
    assert.match(handle.baseUrl, /^http:\/\/127\.0\.0\.1:\d+$/)
    assert.ok(typeof handle.pid === 'number' && handle.pid > 0, 'READY pid must be positive')

    const health = await fetch(`${handle.baseUrl}/api/v1/health`)
    assert.equal(health.status, 200)
    const healthBody = await health.json()
    assert.equal(healthBody.status, 'ok')
    assert.equal(healthBody.pid, handle.pid, 'health pid must match READY pid')

    const unauthenticated = await fetch(`${handle.baseUrl}/api/v1/projects`)
    assert.equal(unauthenticated.status, 401)

    // 带正确 token 时不应再被鉴权层拦截（路由可能尚未实现 → 404 也符合预期）。
    const authenticated = await fetch(`${handle.baseUrl}/api/v1/projects`, {
      headers: { Authorization: `Bearer ${handle.token}` }
    })
    assert.notEqual(authenticated.status, 401)

    const pid = handle.pid
    await handle.stop()
    assert.equal(handle.state, 'stopped')
    assert.equal(handle.isAlive(), false)
    await waitPidGone(pid)
    assert.equal(pidAlive(pid), false)

    // stop() 幂等：第二次调用不得抛错或重新拉起进程。
    await handle.stop()
  }
)

test(
  '崩溃重启：5 分钟内 3 次退避重启后标记 crashed 并保留诊断',
  { timeout: 120_000 },
  async () => {
    const workDir = mkdtempSync(join(TMP_ROOT, 'crash-'))
    const spawnCountFile = join(workDir, 'spawns.txt')
    const crashLog = join(workDir, 'sidecar-crash.log')

    let caught = null
    try {
      await startSidecar({
        repoRoot: REPO_ROOT,
        pythonPath: PYTHON,
        args: [FAKE_SIDECAR, spawnCountFile],
        logDir: workDir,
        backoffMs: [20, 20, 20],
        restartWindowMs: 300_000,
        readyTimeoutMs: 10_000
      })
    } catch (error) {
      caught = error
    }

    assert.ok(caught instanceof SidecarCrashError, `expected SidecarCrashError, got ${caught}`)
    assert.equal(caught.diagnostics.state, 'crashed')
    assert.equal(caught.diagnostics.restarts, 3)
    assert.equal(caught.diagnostics.lastExitCode, 1)

    // 初始 1 次 + 3 次重启 = 4 次真实派生，第 5 次不允许发生。
    assert.ok(existsSync(spawnCountFile), 'fake sidecar never spawned')
    const spawns = readFileSync(spawnCountFile, 'utf8').trim().split('\n')
    assert.equal(spawns.length, 4)

    assert.ok(existsSync(crashLog), `crash log missing: ${crashLog}`)
    const log = readFileSync(crashLog, 'utf8')
    assert.match(log, /restart budget exhausted/)
    assert.match(log, /fake sidecar crash/)
  }
)
