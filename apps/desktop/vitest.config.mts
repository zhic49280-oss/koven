import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { defineConfig } from 'vitest/config'

// 版本真值来自 package.json；用 fs 读而不是 import JSON，避免 Vite 原生配置加载器的告警。
const pkg = JSON.parse(readFileSync(new URL('./package.json', import.meta.url), 'utf8')) as {
  version: string
}

// Vitest 只跑渲染层 TS/TSX 单测；`test/*.test.mjs` 是 node --test 的真实子进程套件，
// 不能交给 Vitest 执行。别名与 electron.vite.config.ts 的 `@` 保持一致。
export default defineConfig({
  resolve: {
    alias: {
      '@': resolve(import.meta.dirname, 'src'),
    },
  },
  // 与 electron.vite.config.ts 的 renderer.define 对齐，单测里也能读到版本。
  define: {
    __APP_VERSION__: JSON.stringify(pkg.version),
  },
  test: {
    environment: 'node',
    include: ['src/**/*.test.{ts,tsx}'],
    restoreMocks: true,
  },
})
