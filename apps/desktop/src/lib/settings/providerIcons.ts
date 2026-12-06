/**
 * 生成文件：scripts/fetch_provider_logos.py 产出，请勿手改。
 *
 * 图标文件名 = 后端 catalog 的 logo_id（backend/koven/providers/catalog.py）；
 * 同品牌多入口共用一张图，别名表 ALIAS 同样由 catalog 生成，前端不再手写映射。
 * 图片是构建期从厂商官网抓取的真实品牌图，已提交进仓库；运行时不联网。
 * 抓不到真图的 id 才落到两字缩写方块（PROVIDER_MONOGRAMS）。
 */
const FILES = import.meta.glob('../../assets/providers/*.{png,ico,jpg,svg}', {
  eager: true,
  query: '?url',
  import: 'default',
}) as Record<string, string>

const SRC: Record<string, string> = {}
for (const [path, url] of Object.entries(FILES)) {
  const file = path.split('/').pop() ?? ''
  SRC[file.replace(/\.[a-z0-9]+$/i, '')] = url
}

/** catalog id → 共用图标的 logo_id（同品牌多入口）。 */
export const PROVIDER_LOGO_ALIAS: Record<string, string> = {
  "gemini-openai": "gemini",
  "minimax-cn": "minimax",
  "minimax-intl": "minimax",
  "moonshot-intl": "moonshot",
  "codex": "openai",
  "qwen": "dashscope-qwen",
}

export interface ProviderMonogram {
  text: string
  color: string
}

/** 兜底：抓不到真图时的两字缩写与厂商主色。 */
export const PROVIDER_MONOGRAMS: Record<string, ProviderMonogram> = {
  "custom": { text: "CU", color: "#475569" },
  "llama-cpp": { text: "LL", color: "#374151" },
  "xinference": { text: "XI", color: "#0f766e" },
}

/** 该 provider 实际使用的图片 id：同一个品牌只有一个 id。 */
export function providerLogoId(id: string): string {
  return PROVIDER_LOGO_ALIAS[id] ?? id
}

export function providerLogoSrc(id: string): string | undefined {
  return SRC[id] ?? SRC[providerLogoId(id)]
}

export function providerMonogram(id: string): ProviderMonogram | undefined {
  return PROVIDER_MONOGRAMS[id] ?? PROVIDER_MONOGRAMS[providerLogoId(id)]
}
