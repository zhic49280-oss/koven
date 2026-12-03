import { defineConfig } from '@playwright/test'

/**
 * 仓库根配置：让硬验收命令
 * ``npx playwright test apps/desktop/e2e/swarm_smoke.spec.ts`` 从仓库根直接可用。
 * 具体参数与 apps/desktop/playwright.config.ts 保持一致（单 worker + 10 分钟超时）。
 */
export default defineConfig({
  testDir: './apps/desktop/e2e',
  globalSetup: './apps/desktop/e2e/global-setup.ts',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 600_000,
  expect: { timeout: 60_000 },
  reporter: [['list']],
  outputDir: './apps/desktop/test-results',
  use: {
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    video: 'off',
  },
})
