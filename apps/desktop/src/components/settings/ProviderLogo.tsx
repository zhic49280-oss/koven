/**
 * 提供方品牌图标：只读仓库内的离线图片（scripts/fetch_provider_logos.py 构建期抓取），
 * 运行时不联网。真图抓不到时退回两字缩写方块，并在图标索引里留痕（不静默降级）。
 */

import type { JSX } from 'react'
import { providerLogoSrc, providerMonogram } from './providerIcons'

export interface ProviderLogoProps {
  /** 预设 id（与 provider.id 一致，自定义供应商走缩写兜底）。 */
  id: string
  /** 显示边长；表格行 20–24px 下都要能认。 */
  size?: number
  className?: string
}

export function ProviderLogo({ id, size = 20, className }: ProviderLogoProps): JSX.Element {
  const src = providerLogoSrc(id)
  const classes = className === undefined ? 'ds-cfg-logo' : `ds-cfg-logo ${className}`
  if (src !== undefined) {
    return (
      <img
        className={classes}
        src={src}
        width={size}
        height={size}
        alt=""
        aria-hidden="true"
        loading="lazy"
        draggable={false}
      />
    )
  }
  const monogram = providerMonogram(id)
  return (
    <span
      className={`${classes} ds-cfg-logo--mono`}
      aria-hidden="true"
      style={{
        width: size,
        height: size,
        background: monogram?.color ?? 'var(--ds-idle)',
        color: 'var(--ds-text-inverse)',
        fontSize: Math.max(9, Math.round(size * 0.42)),
      }}
    >
      {monogram?.text ?? id.slice(0, 2).toUpperCase()}
    </span>
  )
}

export default ProviderLogo
