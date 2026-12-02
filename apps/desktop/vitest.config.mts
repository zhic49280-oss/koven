import { resolve } from 'node:path'
import { defineConfig } from 'vitest/config'

// Vitest 只跑渲染层 TS/TSX 单测；`test/*.test.mjs` 是 node --test 的真实子进程套件，
// 不能交给 Vitest 执行。别名与 electron.vite.config.ts 的 `@` 保持一致。
export default defineConfig({
  resolve: {
    alias: {
      '@': resolve(import.meta.dirname, 'src'),
    },
  },
  test: {
    environment: 'node',
    include: ['src/**/*.test.{ts,tsx}'],
    restoreMocks: true,
  },
})
