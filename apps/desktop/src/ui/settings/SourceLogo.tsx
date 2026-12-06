/**
 * 服务商标识：连接行 / 来源表 / 工具密钥行共用的 `.src-logo`。
 *
 * 真图优先（`assets/tools` → `assets/providers` 的品牌图链），只有仓库里确实没有
 * 这张图时才落两字缩写。缩写不写内联品牌色：同一枚深色底在浅色主题里会变成
 * 深字压深底，颜色只能来自设计令牌（见 `settings.css` 的 scoped 规则）。
 */

import type { JSX } from 'react'
import { brandLogoSrc } from '@/lib/settings/toolIcons'
import { providerMonogram } from '@/lib/settings/providerIcons'

export function SourceLogo({
  id,
  name,
  size = 22,
}: {
  id: string
  name: string
  size?: number
}): JSX.Element {
  const src = brandLogoSrc(id)
  if (src !== undefined) {
    return (
      <img
        className="src-logo"
        src={src}
        alt=""
        width={size}
        height={size}
        loading="lazy"
      />
    )
  }
  const mono = providerMonogram(id)
  return (
    <span className="src-logo" data-mono="true" aria-hidden="true">
      {mono?.text ?? name.slice(0, 1).toUpperCase()}
    </span>
  )
}
