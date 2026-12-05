#!/usr/bin/env python3
"""抓取提供方品牌图标并生成离线图标索引（stdlib，构建期运行，运行时不联网）。

**唯一事实源是后端 catalog**（``backend/koven/providers/catalog.py`` 的
``build_catalog()``）：抓图循环遍历 catalog 的 ``logo_id``，落盘文件名就是
``logo_id``，所以「文件名 = 一个 catalog id」这条规则由脚本本身保证，不再有一份
手写的 id 清单。``logo_id`` 与 ``id`` 不同的同品牌入口（国内/国际站、兼容端点）
由 catalog 的 ``_LOGO_ALIASES`` 决定，脚本把这张别名表写进 ``providerIcons.ts``。

数据源（按顺序）：

1. ``https://icons.duckduckgo.com/ip3/<domain>.ico`` / ``https://logo.clearbit.com/<domain>``
2. ``https://<domain>/favicon.ico`` / ``https://<domain>/apple-touch-icon.png``
3. 官网首页里的 ``<link rel="icon">``

落盘前校验魔数（PNG / ICO / JPEG），HTML 错误页一律丢弃；文件写到
``apps/desktop/src/assets/providers/<logo-id>.<ext>``，提交进仓库。
**只为缺图的 id 抓图**：已有合法图片的 id 直接跳过，不重复下载。

用法::

    python scripts/fetch_provider_logos.py             # 补缺图 + 重新生成索引
    python scripts/fetch_provider_logos.py --offline    # 不联网，只按现有图重生成索引
    python scripts/fetch_provider_logos.py --check      # 只校验，不下载、不写文件
"""

from __future__ import annotations

import json
import re
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
ASSETS = ROOT / "apps" / "desktop" / "src" / "assets" / "providers"
INDEX = ROOT / "apps" / "desktop" / "src" / "components" / "settings" / "providerIcons.ts"
PRESET_FILE = BACKEND / "koven" / "config" / "provider_presets.json"

sys.path.insert(0, str(BACKEND))
from koven.providers.catalog import ProviderEntry, build_catalog  # noqa: E402

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
ICO_MAGIC = b"\x00\x00\x01\x00"
JPEG_MAGIC = b"\xff\xd8\xff"
#: 文档站是通用托管时，抓到的是托管方 logo，不如用缩写兜底。
GENERIC_HOSTS = ("github.com", "github.io", "readthedocs.io", "docs.rs", "gitee.com")
#: 公共图标库对这些域名返回的不是品牌图（DDG 的兜底小虫、Meta 的 Facebook 头像），
#: 与其挂一张错图，不如用两字缩写兜底。
NO_LOGO = {"ibm-watsonx", "llama-api"}
#: catalog id 没有官网域名、或域名不能直接拿来抓图时手工指定（只影响补图，不影响已有图）。
DOMAIN_OVERRIDES = {
    "ollama": "ollama.com",
    "lmstudio": "lmstudio.ai",
    "vllm": "vllm.ai",
    "jan": "jan.ai",
    "localai": "localai.io",
    "koboldcpp": "koboldai.org",
    "textgenwebui": "oobabooga.github.io",
    "openrouter-gateway": "openrouter.ai",
    "oneapi": "one-api.ai",
    "new-api": "newapi.pro",
    "nous": "nousresearch.com",
    "minimax": "minimax.io",
    "moonshot": "moonshot.cn",
}
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) koven-logo-fetch/1.0"


def kind_of(data: bytes) -> str:
    if data.startswith(PNG_MAGIC):
        return "png"
    if data.startswith(ICO_MAGIC):
        return "ico"
    if data.startswith(JPEG_MAGIC):
        return "jpg"
    return ""


def png_edge(data: bytes) -> int:
    if len(data) < 24 or not data.startswith(PNG_MAGIC):
        return 0
    return struct.unpack(">I", data[16:20])[0]


def roots_of(host: str) -> list[str]:
    """``api.deepseek.com`` → ``deepseek.com``；保留原 host 一起试。"""
    labels = host.split(".")
    out = [host]
    if len(labels) > 2:
        out.append(".".join(labels[-2:]))
    return out


def candidates(logo_id: str, preset: dict) -> list[str]:
    """按「预设端点域名 → 文档域名」给出候选域名（含去掉 api./www. 的根域）。"""
    hosts: list[str] = []
    fixed = DOMAIN_OVERRIDES.get(logo_id, "")
    if fixed:
        hosts.append(fixed)
    for key in ("base_url", "docs_url"):
        raw = (preset.get(key) or "").strip()
        if not raw:
            continue
        host = (urllib.parse.urlparse(raw).hostname or "").lower()
        if not host or host in ("127.0.0.1", "localhost"):
            continue
        if any(host == item or host.endswith("." + item) for item in GENERIC_HOSTS):
            continue
        hosts.extend(roots_of(host))
    seen: list[str] = []
    for host in hosts:
        if host not in seen:
            seen.append(host)
    return seen


def fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "image/*,*/*"})
    with urllib.request.urlopen(request, timeout=15) as response:  # noqa: S310 - 固定 https 源
        return response.read(1_500_000)


def icon_links(domain: str) -> list[str]:
    """官网首页里的 ``<link rel="icon">``；很多站不暴露 /favicon.ico。"""
    try:
        page = fetch(f"https://{domain}/")
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return []
    html = page[:400_000].decode("utf-8", "ignore")
    links: list[str] = []
    for match in re.finditer(r"<link[^>]+>", html, re.I):
        tag = match.group(0)
        if not re.search(r"rel\s*=\s*[\"']?[^\"'>]*(icon)[^\"'>]*", tag, re.I):
            continue
        href = re.search(r"href\s*=\s*[\"']([^\"']+)[\"']", tag, re.I)
        if href is None:
            continue
        url = urllib.parse.urljoin(f"https://{domain}/", href.group(1).strip())
        if url.startswith("data:"):
            continue
        if url not in links:
            links.append(url)
    return links[:4]


def try_sources(domains: list[str]) -> tuple[bytes, str] | None:
    """逐域名试品牌图标；先公共图标库，再官网 favicon / apple-touch-icon。

    落盘只认图片魔数：返回 HTML（404 页、登录页）一律丢弃。
    """
    urls: list[str] = []
    for domain in domains:
        urls.extend(
            (
                f"https://icons.duckduckgo.com/ip3/{domain}.ico",
                f"https://logo.clearbit.com/{domain}",
                f"https://{domain}/favicon.ico",
                f"https://{domain}/apple-touch-icon.png",
            )
        )
    for domain in domains:
        urls.extend(icon_links(domain))
    for url in urls:
        try:
            data = fetch(url)
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            continue
        kind = kind_of(data)
        if not kind:
            continue
        return data, kind
    return None


def monogram_of(name: str) -> str:
    cleaned = re.sub(r"[（(].*?[)）]", "", name).strip()
    head = re.match(r"^[A-Za-z0-9]+", cleaned)
    if head is not None:
        return head.group(0)[:2].upper()
    cjk = re.findall(r"[\u4e00-\u9fa5]", cleaned)
    if cjk:
        return "".join(cjk[:2])
    return "?"


PALETTE = ("#2563eb", "#0f766e", "#b45309", "#7c3aed", "#be123c", "#0369a1",
           "#4d7c0f", "#a21caf", "#c2410c", "#1d4ed8", "#065f46", "#9d174d")
#: 已知厂商主色（只用于抓不到真图的兜底块）。
BRAND_COLORS = {
    "stepfun": "#1b4dd8",
    "iflytek-spark": "#0b5fff",
    "longcat": "#7a4b00",
    "emotibot": "#7c3aed",
    "upstage": "#0b7285",
    "llama-api": "#0866ff",
    "ibm-watsonx": "#0f62fe",
    "88api": "#1d4ed8",
    "a6api": "#0284c7",
    "aicodemirror": "#111827",
    "alltokens": "#6d28d9",
    "llama-cpp": "#374151",
    "xinference": "#0f766e",
    "textgenwebui": "#b45309",
    "llamafile": "#c2410c",
    "fastchat": "#2563eb",
    "openllm": "#7c3aed",
    "custom": "#475569",
}


def color_of(logo_id: str) -> str:
    if logo_id in BRAND_COLORS:
        return BRAND_COLORS[logo_id]
    return PALETTE[sum(logo_id.encode()) % len(PALETTE)]


def existing(logo_id: str) -> Path | None:
    for suffix in ("png", "ico", "jpg", "svg"):
        path = ASSETS / f"{logo_id}.{suffix}"
        if path.is_file():
            return path
    return None


def preset_map() -> dict[str, dict]:
    """预设表只用于给出抓图域名，id 不来自这里。"""
    try:
        payload = json.loads(PRESET_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {
        str(item.get("id") or ""): item
        for item in payload.get("presets") or ()
        if item.get("id")
    }


def logo_targets(entries: tuple[ProviderEntry, ...]) -> list[tuple[str, ProviderEntry]]:
    """按 catalog 顺序去重后的 ``(logo_id, 代表 entry)``。"""
    out: list[tuple[str, ProviderEntry]] = []
    seen: set[str] = set()
    for entry in entries:
        if entry.logo_id in seen:
            continue
        seen.add(entry.logo_id)
        out.append((entry.logo_id, entry))
    return out


def write_index(entries: tuple[ProviderEntry, ...], missing: list[ProviderEntry]) -> None:
    aliases = "\n".join(
        f"  {json.dumps(entry.id)}: {json.dumps(entry.logo_id)},"
        for entry in entries
        if entry.logo_id != entry.id
    )
    monograms = "\n".join(
        f"  {json.dumps(entry.id)}:"
        f' {{ text: {json.dumps(monogram_of(entry.label), ensure_ascii=False)},'
        f" color: {json.dumps(color_of(entry.logo_id))} }},"
        for entry in missing
    )
    INDEX.write_text(
        "/**\n"
        " * 生成文件：scripts/fetch_provider_logos.py 产出，请勿手改。\n"
        " *\n"
        " * 图标文件名 = 后端 catalog 的 logo_id（backend/koven/providers/catalog.py）；\n"
        " * 同品牌多入口共用一张图，别名表 ALIAS 同样由 catalog 生成，前端不再手写映射。\n"
        " * 图片是构建期从厂商官网抓取的真实品牌图，已提交进仓库；运行时不联网。\n"
        " * 抓不到真图的 id 才落到两字缩写方块（PROVIDER_MONOGRAMS）。\n"
        " */\n"
        "const FILES = import.meta.glob('../../assets/providers/*.{png,ico,jpg,svg}', {\n"
        "  eager: true,\n"
        "  query: '?url',\n"
        "  import: 'default',\n"
        "}) as Record<string, string>\n"
        "\n"
        "const SRC: Record<string, string> = {}\n"
        "for (const [path, url] of Object.entries(FILES)) {\n"
        "  const file = path.split('/').pop() ?? ''\n"
        "  SRC[file.replace(/\\.[a-z0-9]+$/i, '')] = url\n"
        "}\n"
        "\n"
        "/** catalog id → 共用图标的 logo_id（同品牌多入口）。 */\n"
        "export const PROVIDER_LOGO_ALIAS: Record<string, string> = {\n"
        f"{aliases}\n"
        "}\n"
        "\n"
        "export interface ProviderMonogram {\n"
        "  text: string\n"
        "  color: string\n"
        "}\n"
        "\n"
        "/** 兜底：抓不到真图时的两字缩写与厂商主色。 */\n"
        "export const PROVIDER_MONOGRAMS: Record<string, ProviderMonogram> = {\n"
        f"{monograms}\n"
        "}\n"
        "\n"
        "/** 该 provider 实际使用的图片 id：同一个品牌只有一个 id。 */\n"
        "export function providerLogoId(id: string): string {\n"
        "  return PROVIDER_LOGO_ALIAS[id] ?? id\n"
        "}\n"
        "\n"
        "export function providerLogoSrc(id: string): string | undefined {\n"
        "  return SRC[id] ?? SRC[providerLogoId(id)]\n"
        "}\n"
        "\n"
        "export function providerMonogram(id: string): ProviderMonogram | undefined {\n"
        "  return PROVIDER_MONOGRAMS[id] ?? PROVIDER_MONOGRAMS[providerLogoId(id)]\n"
        "}\n",
        encoding="utf-8",
    )


def main() -> int:
    check_only = "--check" in sys.argv
    offline = "--offline" in sys.argv or check_only
    entries = build_catalog()
    presets = preset_map()
    ASSETS.mkdir(parents=True, exist_ok=True)

    fetched: list[str] = []
    invalid: list[str] = []
    #: logo_id → 是否已有可用真图
    imaged: dict[str, bool] = {}

    for logo_id, entry in logo_targets(entries):
        path = existing(logo_id)
        if path is not None:
            if kind_of(path.read_bytes()):
                imaged[logo_id] = True
                continue
            invalid.append(logo_id)
        imaged[logo_id] = False
        if offline:
            continue
        preset = presets.get(logo_id) or presets.get(entry.id) or {"id": logo_id}
        domains = candidates(logo_id, preset)
        if not domains or logo_id in NO_LOGO:
            print(f"MISS {logo_id:24} (no domain)")
            continue
        got = try_sources(domains)
        if got is None:
            print(f"MISS {logo_id:24} {', '.join(domains)}")
            continue
        data, kind = got
        for suffix in ("png", "ico", "jpg", "svg"):
            stale = ASSETS / f"{logo_id}.{suffix}"
            if stale.exists():
                stale.unlink()
        (ASSETS / f"{logo_id}.{kind}").write_bytes(data)
        imaged[logo_id] = True
        fetched.append(logo_id)
        print(f"OK   {logo_id:24} {domains[0]} -> {kind} {len(data)}B")
        time.sleep(0.1)

    missing = [entry for entry in entries if not imaged.get(entry.logo_id, False)]

    if not check_only:
        write_index(entries, missing)

    print(
        f"\ncatalog={len(entries)} logos={len(imaged)} "
        f"fetched_now={len(fetched)} fallback={len(missing)}"
    )
    if missing:
        print("monogram 兜底：" + ", ".join(entry.id for entry in missing))
    if invalid:
        print("文件魔数非法：" + ", ".join(invalid), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
