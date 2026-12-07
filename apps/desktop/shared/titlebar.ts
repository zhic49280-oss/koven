/**
 * 标题栏 / 窗口控制区共享常量（P1-03）。
 *
 * 主进程（``electron/main.ts`` 的 ``titleBarOverlay``）与渲染层
 * （``src/components/shell/TitleBar.tsx`` 的留白宽度）必须用同一组数字，
 * 否则原生 ``- □ ×`` 按钮会压到网页内容上。本文件**不 import electron**，
 * 可被渲染层直接打包。
 *
 * 颜色值与 ``src/index.css`` 的 ``--ds-*`` 令牌一一对应（light/dark），
 * 两边任一改动必须同步；``npm run typecheck`` 无法覆盖 CSS，故在此注明。
 */

/** 自定义标题栏高度（CSS px）。Windows 原生 overlay 高度必须与之一致。
 * UI v5（Precision Foundry）：38px，与 tokens.css 的 `--h-titlebar` 对齐。 */
export const TITLEBAR_HEIGHT = 38

/** Windows 标题栏按钮在 96dpi 下的默认宽度（- / □ / × 各一颗）。 */
export const WINDOW_CONTROL_BUTTON_WIDTH = 46

/** 右上角原生窗口按钮数量：最小化、最大化、关闭。 */
export const WINDOW_CONTROL_BUTTON_COUNT = 3

/**
 * 右上角必须保持空白的宽度：``3 × 46 = 138px``。
 * 渲染层把它作为 header 末尾的不可交互占位（``data-ds-titlebar-reserved``），
 * 任何抽屉/弹层都必须留在这个区域之外。
 */
export const WINDOW_CONTROLS_RESERVED_PX =
  WINDOW_CONTROL_BUTTON_WIDTH * WINDOW_CONTROL_BUTTON_COUNT

/** 应用主题调色板：主进程画窗口底色/overlay，渲染层用同值 CSS 令牌。 */
export const APP_THEME = {
  light: {
    canvas: '#f3f5f6',
    titlebar: '#f3f5f6',
    symbol: '#3b3f44',
    text: '#101316'
  },
  dark: {
    canvas: '#090a0d',
    titlebar: '#090a0d',
    symbol: '#adb1b6',
    text: '#e7eaec'
  }
} as const

/** 按 ``nativeTheme.shouldUseDarkColors`` 取当前调色板。 */
export function themePalette(dark: boolean): (typeof APP_THEME)['light'] | (typeof APP_THEME)['dark'] {
  return dark ? APP_THEME.dark : APP_THEME.light
}
