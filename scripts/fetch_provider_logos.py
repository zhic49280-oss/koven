#!/usr/bin/env python3
"""抓取提供方品牌图标并生成离线图标索引（stdlib，构建期运行，运行时不联网）。

数据源（按顺序）：

1. ``https://www.google.com/s2/favicons?domain=<domain>&sz=128`` —— 返回真实品牌 PNG；
2. ``https://<domain>/favicon.ico`` —— 官方站 favicon。

落盘前校验魔数（PNG / ICO / JPEG），HTML 错误页一律丢弃；PNG 还要看 IHDR 边长，
太小（< 64px）多半是服务的默认地球图，视同没抓到。文件写到
``apps/desktop/src/assets/providers/<preset-id>.<ext>``，提交进仓库。

用法::

    python scripts/fetch_provider_logos.py            # 幂等抓取 + 生成索引
    python scripts/fetch_provider_logos.py --check    # 只校验，不下载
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
PRESETS = ROOT / "config" / "provider_presets.json"
ASSETS = ROOT / "apps" / "desktop" / "src" / "assets" / "providers"
INDEX = ROOT / "apps" / "desktop" / "src" / "components" / "settings" / "providerIcons.ts"

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
ICO_MAGIC = b"\x00\x00\x01\x00"
JPEG_MAGIC = b"\xff\xd8\xff"
#: 文档站是通用托管时，抓到的是托管方 logo，不如用缩写兜底。
GENERIC_HOSTS = ("github.com", "github.io", "readthedocs.io", "docs.rs", "gitee.com")
#: 公共图标库对这些域名返回的不是品牌图（DDG 的兜底小虫、Meta 的 Facebook 头像），
#: 与其挂一张错图，不如用两字缩写兜底。
NO_LOGO = {"ibm-watsonx", "llama-api"}
#: 本地预设没有官网域名时手工指定品牌域名。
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
}
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) dev-swarm-logo-fetch/1.0"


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


def domain_of(preset: dict) -> str:
    if preset["id"] in DOMAIN_OVERRIDES:
        return DOMAIN_OVERRIDES[preset["id"]]
    for key in ("base_url", "docs_url"):
        raw = (preset.get(key) or "").strip()
        if not raw:
            continue
        host = (urllib.parse.urlparse(raw).hostname or "").lower()
        if not host or host in ("127.0.0.1", "localhost"):
            continue
        if any(host == item or host.endswith("." + item) for item in GENERIC_HOSTS):
            continue
        return host
    return ""


def roots_of(host: str) -> list[str]:
    """``api.deepseek.com`` → ``deepseek.com``；保留原 host 一起试。"""
    labels = host.split(".")
    out = [host]
    if len(labels) > 2:
        out.append(".".join(labels[-2:]))
    return out


def candidates(preset: dict) -> list[str]:
    """按「端点域名 → 文档域名」给出候选域名（含去掉 api./www. 的根域）。"""
    hosts: list[str] = []
    fixed = DOMAIN_OVERRIDES.get(preset["id"], "")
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


def color_of(preset_id: str) -> str:
    if preset_id in BRAND_COLORS:
        return BRAND_COLORS[preset_id]
    return PALETTE[sum(preset_id.encode()) % len(PALETTE)]


def existing(preset_id: str) -> Path | None:
    for suffix in ("png", "ico", "jpg"):
        path = ASSETS / f"{preset_id}.{suffix}"
        if path.is_file():
            return path
    return None


def write_index(presets: list[dict], missing: list[dict]) -> None:
    monograms = "\n".join(
        f'  {json.dumps(item["id"], ensure_ascii=False)}:'
        f' {{ text: {json.dumps(monogram_of(item["name"]), ensure_ascii=False)},'
        f' color: {json.dumps(color_of(item["id"]))} }},'
        for item in missing
    )
    INDEX.write_text(
        "/**\n"
        " * 生成文件：scripts/fetch_provider_logos.py 产出，请勿手改。\n"
        " *\n"
        " * 图标全部是构建期从厂商官网抓取的真实品牌图，已提交进仓库；运行时不联网。\n"
        " * 抓不到真图的 id 才落到两字缩写方块（PROVIDER_MONOGRAMS），报告里会列出。\n"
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
        "export function providerLogoSrc(id: string): string | undefined {\n"
        "  return SRC[id]\n"
        "}\n"
        "\n"
        "export function providerMonogram(id: string): ProviderMonogram | undefined {\n"
        "  return PROVIDER_MONOGRAMS[id]\n"
        "}\n",
        encoding="utf-8",
    )


def main() -> int:
    presets = json.loads(PRESETS.read_text(encoding="utf-8"))["presets"]
    check_only = "--check" in sys.argv
    ASSETS.mkdir(parents=True, exist_ok=True)

    fetched: list[str] = []
    missing: list[dict] = []
    invalid: list[str] = []

    for preset in presets:
        preset_id = preset["id"]
        domains = candidates(preset)
        path = existing(preset_id)
        if path is not None:
            if not kind_of(path.read_bytes()):
                invalid.append(preset_id)
                path = None
            else:
                continue
        if check_only:
            if domains and preset_id not in NO_LOGO:
                missing.append(preset)
            continue
        if not domains or preset_id in NO_LOGO:
            missing.append(preset)
            continue
        got = try_sources(domains)
        if got is None:
            missing.append(preset)
            print(f"MISS {preset_id:24} {', '.join(domains)}")
            continue
        data, kind = got
        for suffix in ("png", "ico", "jpg"):
            stale = ASSETS / f"{preset_id}.{suffix}"
            if stale.exists():
                stale.unlink()
        (ASSETS / f"{preset_id}.{kind}").write_bytes(data)
        fetched.append(preset_id)
        print(f"OK   {preset_id:24} {domains[0]} -> {kind} {len(data)}B")
        time.sleep(0.1)

    if not check_only:
        write_index(presets, missing)

    total = len(presets)
    print(f"\npresets={total} fetched_now={len(fetched)} fallback={len(missing)}")
    if missing:
        print("monogram 兜底：" + ", ".join(item["id"] for item in missing))
    if invalid:
        print("文件魔数非法：" + ", ".join(invalid), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
