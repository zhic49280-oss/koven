/**
 * 生成文件：scripts/fetch_provider_logos.py 产出，请勿手改。
 *
 * 图标全部是构建期从厂商官网抓取的真实品牌图，已提交进仓库；运行时不联网。
 * 抓不到真图的 id 才落到两字缩写方块（PROVIDER_MONOGRAMS），报告里会列出。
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

export interface ProviderMonogram {
  text: string
  color: string
}

/** 兜底：抓不到真图时的两字缩写与厂商主色。 */
export const PROVIDER_MONOGRAMS: Record<string, ProviderMonogram> = {
  "longcat": { text: "美团", color: "#7a4b00" },
  "emotibot": { text: "竹间", color: "#7c3aed" },
  "llama-api": { text: "ME", color: "#0866ff" },
  "ibm-watsonx": { text: "IB", color: "#0f62fe" },
  "88api": { text: "88", color: "#1d4ed8" },
  "a6api": { text: "A6", color: "#0284c7" },
  "aicodemirror": { text: "AI", color: "#111827" },
  "alltokens": { text: "AL", color: "#6d28d9" },
  "llama-cpp": { text: "LL", color: "#374151" },
  "xinference": { text: "XI", color: "#0f766e" },
  "textgenwebui": { text: "TE", color: "#b45309" },
  "llamafile": { text: "LL", color: "#c2410c" },
  "fastchat": { text: "FA", color: "#2563eb" },
  "openllm": { text: "OP", color: "#7c3aed" },
  "custom": { text: "自定", color: "#475569" },
}

export function providerLogoSrc(id: string): string | undefined {
  return SRC[id]
}

export function providerMonogram(id: string): ProviderMonogram | undefined {
  return PROVIDER_MONOGRAMS[id]
}
