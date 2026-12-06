/**
 * 设计稿里的角色半身像：`pt-frame` + `svg.pt`，符号内容原样来自
 * `docs/ui-redesign/assets/koven-portraits.js`（见 `portraits.ts`）。
 *
 * 色相由 `data-role` 在 `ui/design/workspace.css` 里注入 `--pt-accent`，
 * 这里不写任何颜色。
 */

import type { JSX } from 'react'
import type { CSSProperties } from 'react'
import { PORTRAIT_SYMBOLS } from './portraits'

export type PortraitRole =
  | 'architect'
  | 'researcher'
  | 'frontend'
  | 'backend'
  | 'security'
  | 'docs'
  | 'verifier'
  | 'neutral'

export interface PortraitProps {
  role: string
  /** 设计稿的尺寸类：s24 / s28 / s32 / s48 / s64；不传则用外层样式。 */
  size?: 's24' | 's28' | 's32' | 's48' | 's64'
  className?: string
  /** 设计稿里写在 `pt-frame` 上的内联尺寸（preset-strip 的 24/40/64）。 */
  style?: CSSProperties
  /** 右下角状态点：busy / blocked / idle。 */
  presence?: 'busy' | 'blocked' | 'idle'
}

export default function Portrait({ role, size, className, style, presence }: PortraitProps): JSX.Element {
  const key = (role in PORTRAIT_SYMBOLS ? role : 'neutral') as PortraitRole
  const classes = ['pt-frame', size ?? '', className ?? ''].filter((item) => item.length > 0).join(' ')
  return (
    <span className={classes} data-role={key} style={style}>
      <svg
        className="pt"
        viewBox="0 0 96 96"
        aria-hidden="true"
        focusable="false"
        dangerouslySetInnerHTML={{ __html: PORTRAIT_SYMBOLS[key] ?? '' }}
      />
      {presence !== undefined ? <i className={`presence ${presence}`} /> : null}
    </span>
  )
}
