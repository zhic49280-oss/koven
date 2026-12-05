import { execSync } from 'node:child_process'
import type { ExecSyncOptions } from 'node:child_process'
import { join } from 'node:path'

/**
 * 跑 E2E 前先构建主进程/预加载/渲染层。
 *
 * 不加这一步时，改完 src 直接跑 Playwright 会加载**上一次**的 out/，
 * 表现为选择器突然找不到（实测：设置弹窗的 data-settings-tab 全丢）。
 *
 * 注意：不要用 `import.meta.url`——仓库根 package.json 是 CommonJS，
 * 根级 playwright.config.ts 加载本文件会报 "Cannot use 'import.meta' outside a module"。
 */
export default function globalSetup(): void {
  const appDir = join(process.cwd(), 'apps', 'desktop')
  // Windows 上直接 spawn `npm.cmd` 在 Node 20+ 会 EINVAL（CVE-2024-27980 后的限制），
  // 必须走 shell 解析；E2E 只在本机/CI 跑，这点开销无所谓。
  const options: ExecSyncOptions = {
    cwd: appDir,
    stdio: 'inherit',
    shell: process.platform === 'win32' ? (process.env.ComSpec ?? 'C:\\Windows\\System32\\cmd.exe') : '/bin/bash',
    encoding: 'utf8',
    env: { ...process.env, ELECTRON_RUN_AS_NODE: '' },
  }
  execSync('npm run build', options)
}
