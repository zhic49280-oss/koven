import { execFileSync } from 'node:child_process'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

/**
 * 跑 E2E 前先构建主进程/预加载/渲染层。
 *
 * 不加这一步时，改完 src 直接跑 Playwright 会加载**上一次**的 out/，
 * 表现为选择器突然找不到（实测：设置弹窗的 data-settings-tab 全丢）。
 */
export default function globalSetup(): void {
  const here = dirname(fileURLToPath(import.meta.url))
  const appDir = join(here, '..')
  execFileSync(process.platform === 'win32' ? 'npm.cmd' : 'npm', ['run', 'build'], {
    cwd: appDir,
    stdio: 'inherit',
    env: { ...process.env, ELECTRON_RUN_AS_NODE: '' },
  })
}
