import { resolve } from 'node:path'

// 仓库根的 Vitest 入口：只跑 apps/desktop/src 下的渲染层 TS/TSX 单测。
//
// 为什么要单独有这一份：仓库根下并存几十个 `.worktrees/<task>/` git worktree 副本，
// 而从根目录直接 `npx vitest`（无根配置）会用默认 include
// `**/*.{test,spec}.?(c|m)[jt]s?(x)`，把每个副本的测试全收进来（实测上千个文件），
// 且副本里的 `@/...` 别名无处解析，导致成片假红。
//
// 别名与 `apps/desktop/vitest.config.mts`、`apps/desktop/electron.vite.config.ts` 保持一致。
// 注意：这不是 `npm --prefix apps/desktop run test` 用的配置，那份行为不受影响。
// 用法：`npm run test:root`（显式指定本配置，不依赖 npx 自动发现），或从根 `npx vitest run`。
// 这里刻意不写 `import { defineConfig } from 'vitest/config'`：根目录本身没装 vitest
// （依赖在 apps/desktop），从根加载配置时运行时解析 'vitest/config' 会 ERR_MODULE_NOT_FOUND。
// 纯对象即合法配置，类型校验交给 `npx vitest` 自身。
//
// 挡住 `.worktrees/` 的是 `test.include`（只收 apps/desktop/src）；`exclude` 是第二道保险，
// 防止以后有人把 include 放宽后又被副本污染。

const rootDir = import.meta.dirname
const desktopSrc = resolve(rootDir, 'apps/desktop/src')

export default {
  root: rootDir,
  // 构建缓存固定留在仓库内 .tmp/（已 gitignore），不写到上层目录。
  cacheDir: resolve(rootDir, '.tmp/vite'),
  resolve: {
    alias: {
      '@': desktopSrc,
    },
  },
  test: {
    environment: 'node',
    include: ['apps/desktop/src/**/*.test.{ts,tsx}'],
    exclude: [
      '**/node_modules/**',
      '**/.worktrees/**',
      '**/out/**',
      '**/dist/**',
      '**/release/**',
    ],
    restoreMocks: true,
  },
}
