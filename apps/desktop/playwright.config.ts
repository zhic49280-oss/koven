import { defineConfig } from '@playwright/test'

/**
 * P5-02 离线 E2E：真实 Electron + 真实 Python Sidecar + 确定性 mock LLM。
 *
 * - testDir 固定到 apps/desktop/e2e；
 * - 单 worker：整条链路共享一个 DEV_SWARM_HOME 与临时 git 仓库，并发会互踩；
 * - 整条链路（拆卡 → 子成员 → 验证 → 合并）实测 3-6 分钟，超时给到 10 分钟；
 * - 失败保留 trace / screenshot 到 apps/desktop/test-results（已 gitignore）。
 */
export default defineConfig({
  testDir: './e2e',
  globalSetup: './e2e/global-setup.ts',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 600_000,
  expect: { timeout: 60_000 },
  reporter: [['list'], ['html', { open: 'never', outputFolder: 'playwright-report' }]],
  outputDir: 'test-results',
  use: {
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    video: 'off',
  },
})
