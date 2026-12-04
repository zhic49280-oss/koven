"""GitHub Release 资产解析与下载（引导器专用，纯标准库、可注入）。

为什么要独立一层：引导器要拿两类资产——

* CLI：``dev_swarm_backend-<ver>-py3-none-any.whl``
* 桌面预构建包：``koven-desktop-<ver>-win-x64-unpacked.zip``

认证顺序与 ``scripts/install.ps1`` 保持一致：``GITHUB_TOKEN`` / ``GH_TOKEN``
环境变量 → 匿名（仓库公开后可用）。本机 ``gh`` 登录的兜底在 ``setup_core``
里（``gh release download``），因为那要起子进程、属于编排层的事。

这里所有函数都允许注入 ``open_url``，单测不联网。
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

#: 发布仓库（与 scripts/install.ps1、docs/INSTALL.md 一致）。
REPO_SLUG = "zhic49280-oss/koven"
#: uv 官方独立版（Windows x64 压缩包）：解到应用目录，不改系统 PATH / 注册表。
UV_STANDALONE_URL = (
    "https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip"
)


def uv_standalone_url(platform: str | None = None, machine: str | None = None) -> str:
    """当前平台的 uv 官方独立包地址（Windows zip / Linux・macOS tar.gz）。

    ``platform`` / ``machine`` 可注入，方便单测覆盖三分支而不依赖真机。
    """

    import platform as _platform
    import sys as _sys

    name = (platform or _sys.platform).lower()
    arch_text = (machine or _platform.machine()).lower()
    arch = "aarch64" if arch_text in ("arm64", "aarch64") else "x86_64"
    base = "https://github.com/astral-sh/uv/releases/latest/download"
    if name.startswith("win"):
        return f"{base}/uv-{arch}-pc-windows-msvc.zip"
    if name == "darwin":
        return f"{base}/uv-{arch}-apple-darwin.tar.gz"
    return f"{base}/uv-{arch}-unknown-linux-gnu.tar.gz"

USER_AGENT = "koven-setup/1.0"
DEFAULT_TIMEOUT = 60
DOWNLOAD_TIMEOUT = 900
CHUNK = 1 << 20

#: 注入点：``open_url(request, timeout=...)`` 必须返回带 ``read()`` 的响应对象。
#: 参数名固定为 ``timeout``，生产实现包一层 ``urlopen``（避免 data/timeout 位置混淆）。
OpenUrl = Callable[..., Any]


def _default_open(request: urllib.request.Request, *, timeout: int) -> Any:
    return urllib.request.urlopen(request, timeout=timeout)


class ReleaseError(RuntimeError):
    """Release 解析/下载失败（给用户看的消息里不要塞 token）。"""


def api_root() -> str:
    return f"https://api.github.com/repos/{REPO_SLUG}"


def token_from_env() -> str:
    """``GITHUB_TOKEN`` 优先，其次 ``GH_TOKEN``；都没有返回空串。"""
    return (os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or "").strip()


def normalize_tag(version: str) -> str:
    """``0.2.4`` → ``v0.2.4``；``v0.2.4`` / 其他 tag 原样。"""
    text = (version or "").strip()
    if not text:
        return ""
    return f"v{text}" if re.match(r"^\d", text) else text


def release_api_url(tag: str = "") -> str:
    """latest 走 ``/releases/latest``，指定 tag 走 ``/releases/tags/<tag>``。"""
    normalized = normalize_tag(tag)
    if normalized:
        return f"{api_root()}/releases/tags/{normalized}"
    return f"{api_root()}/releases/latest"


def api_headers(token: str = "") -> dict[str, str]:
    headers = {"Accept": "application/vnd.github+json", "User-Agent": USER_AGENT}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def pick_asset(names: Iterable[str], patterns: Sequence[str]) -> str:
    """按 patterns 的**优先级顺序**挑资产名；同一 pattern 内取排序最后一个。

    为什么按顺序而不是打分：引导器只认两三种确定文件名，顺序表比赛分好懂，
    也避免把 ``setup``/``portable`` 这类减分词重新引入。
    """
    all_names = [str(name) for name in names]
    for pattern in patterns:
        matches = sorted(name for name in all_names if fnmatch.fnmatch(name, pattern))
        if matches:
            return matches[-1]
    return ""


def _request(url: str, token: str = "", *, accept: str = "") -> urllib.request.Request:
    headers = api_headers(token)
    if accept:
        headers["Accept"] = accept
    return urllib.request.Request(url, headers=headers)


def fetch_release(
    tag: str = "",
    *,
    token: str = "",
    open_url: OpenUrl | None = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> dict[str, Any]:
    """调 GitHub API 拿 Release 元数据（tag_name / assets）。"""
    opener: OpenUrl = open_url if open_url is not None else _default_open
    url = release_api_url(tag)
    request = _request(url, token)
    try:
        # 必须用关键字：urlopen 的第二个位置参数是 body（data），不是 timeout。
        with opener(request, timeout=timeout) as response:
            payload = response.read()
    except urllib.error.HTTPError as exc:
        # 403 多半是没 token 撞了匿名限流；404 是 tag/仓库不可见。
        hint = "（匿名限流或仓库不可见：设置 GITHUB_TOKEN 后重试）" if exc.code in (403, 404) else ""
        raise ReleaseError(f"读取 Release 失败：HTTP {exc.code} {url}{hint}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ReleaseError(f"读取 Release 失败：{exc}（{url}）") from exc
    try:
        data = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ReleaseError(f"Release 响应不是合法 JSON：{url}") from exc
    if not isinstance(data, dict):
        raise ReleaseError(f"Release 响应结构异常：{url}")
    return data


def asset_names(release: dict[str, Any]) -> list[str]:
    assets = release.get("assets") or []
    return [str(item.get("name") or "") for item in assets if isinstance(item, dict)]


def asset_entry(release: dict[str, Any], name: str) -> dict[str, Any]:
    for item in release.get("assets") or []:
        if isinstance(item, dict) and str(item.get("name") or "") == name:
            return item
    return {}


def download(
    url: str,
    dest: Path,
    *,
    token: str = "",
    open_url: OpenUrl | None = None,
    timeout: int = DOWNLOAD_TIMEOUT,
    accept: str = "",
    on_progress: Callable[[int], None] | None = None,
) -> Path:
    """流式下载到 ``dest``（先写 ``.part``，成功再改名，避免半个文件被当成产物）。"""
    opener: OpenUrl = open_url if open_url is not None else _default_open
    dest.parent.mkdir(parents=True, exist_ok=True)
    partial = dest.with_name(dest.name + ".part")
    partial.unlink(missing_ok=True)
    request = _request(url, token, accept=accept)
    written = 0
    try:
        with opener(request, timeout=timeout) as response, partial.open("wb") as handle:
            while True:
                chunk = response.read(CHUNK)
                if not chunk:
                    break
                handle.write(chunk)
                written += len(chunk)
                if on_progress is not None:
                    on_progress(written)
    except urllib.error.HTTPError as exc:
        partial.unlink(missing_ok=True)
        hint = "（需要仓库读权限：设置 GITHUB_TOKEN 或先 gh auth login）" if exc.code in (401, 403, 404) else ""
        raise ReleaseError(f"下载失败：HTTP {exc.code} {url}{hint}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        partial.unlink(missing_ok=True)
        raise ReleaseError(f"下载失败：{exc}（{url}）") from exc
    if written == 0:
        partial.unlink(missing_ok=True)
        raise ReleaseError(f"下载得到的文件为空：{url}")
    partial.replace(dest)
    return dest
