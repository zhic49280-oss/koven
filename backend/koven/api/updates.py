"""更新通道：检查 / 下载 / （明确拒绝的）安装。

设计取舍（对齐「不编版本号、不假装能装」）：

1. **只有配置了清单地址才联网**：``config.yaml`` 的 ``updates.manifest_url``
   为空时 ``GET /updates/check`` 直接回 ``configured=false``，不猜发布源、
   不请求任何默认域名。地址必须是 ``https://``；允许 3xx 跳转，但落地页仍须
   是 https（否则 ``UPDATE_REDIRECT_INSECURE``）。
2. 清单是 HTTPS 上的 JSON（唯一契约，缺字段就报错，不填默认值）::

       {
         "version": "0.3.0",                       # 必填，点分数字（可带 -beta 后缀）
         "notes": "修了什么",                       # 可选，原样回传（截断 4000 字）
         "url": "https://…/koven_agent-0.3.0-py3-none-any.whl",   # 可选（下载必需）
         "sha256": "…64 位小写十六进制…"            # 可选；有值就强校验
       }

3. 下载**只认清单里的 URL**：请求体不接受任意地址（避免把引擎变成任意文件
   下载器）。先落 ``<home>/updates/.<name>.XXXX.part``，校验 sha256 后再
   ``os.replace``；任何失败都删掉临时文件，**不留半截产物**。
4. 安装**永远不执行**：本版本没有就地替换与代码签名验证，``POST /updates/install``
   固定回 **501** 并列出原因；真正的安装由 ``koven update`` / 安装包完成。
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Final
from urllib.parse import unquote, urlsplit

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict

from koven import __version__
from koven.runtime.self_update import SelfUpdateError, get_self_update_status, run_self_update
from koven.storage.app_config import ConfigError, is_https_url, load_config
from koven.storage.paths import AppPaths, PathEscapeError

__all__ = [
    "DEFAULT_GITHUB_REPO",
    "DEFAULT_TIMEOUT_S",
    "MAX_ARTIFACT_BYTES",
    "MANIFEST_KEYS",
    "clear_latest_cache",
    "router",
    "set_client_factory",
]

DEFAULT_GITHUB_REPO: Final = "zhic49280-oss/koven"
_LATEST_CACHE_TTL_S: Final = 3600.0
_LATEST_CACHE_LOCK: Final = threading.Lock()
_LATEST_CACHE: tuple[float, str, "UpdateCheckOut"] | None = None


def clear_latest_cache() -> None:
    """Clear in-process cached GitHub release metadata (used by tests)."""
    global _LATEST_CACHE
    with _LATEST_CACHE_LOCK:
        _LATEST_CACHE = None

router = APIRouter(prefix="/api/v1/updates", tags=["updates"])

#: 单次请求超时（秒）。清单是小 JSON，产物是大文件——同一个上限够用且可预期。
DEFAULT_TIMEOUT_S: Final = 15.0

#: 单份产物上限：超过即中止并删除临时文件（防止磁盘被填满）。
MAX_ARTIFACT_BYTES: Final = 512 * 1024 * 1024

#: 清单字段白名单（只用来在文档/测试里对齐，不做静默丢弃）。
MANIFEST_KEYS: Final[tuple[str, ...]] = ("version", "notes", "url", "sha256")

_VERSION_RE: Final = re.compile(r"^v?(\d+(?:\.\d+)*)(?:[-+][0-9A-Za-z.+-]*)?$")
_SHA256_RE: Final = re.compile(r"^[0-9a-f]{64}$")
#: 落盘文件名只保留保守字符集（URL 里的中文/空格/控制字符一律替换掉）。
_SAFE_NAME_RE: Final = re.compile(r"[^A-Za-z0-9._+-]")

_FACTORY_LOCK: Final = threading.Lock()
#: 测试注入点：返回**新建** ``httpx.AsyncClient`` 的工厂（生产为 ``None``）。
_CLIENT_FACTORY: Any = None


def set_client_factory(factory: Any) -> None:
    """替换 HTTP 客户端工厂（测试注入 ``MockTransport``）；``None`` 恢复默认。

    工厂每次调用都必须返回一个新客户端——路由用 ``async with`` 关闭它。
    """

    global _CLIENT_FACTORY
    with _FACTORY_LOCK:
        _CLIENT_FACTORY = factory


def _client() -> httpx.AsyncClient:
    factory = _CLIENT_FACTORY
    if factory is not None:
        return factory()
    # 允许重定向（GitHub Releases 会 302 到对象存储），但落地页在下面校验仍须 https。
    return httpx.AsyncClient(timeout=DEFAULT_TIMEOUT_S, follow_redirects=True)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _fail(status: int, code: str, message: str, **extra: Any) -> HTTPException:
    """构造 ``{code, message, ...}`` 的 HTTP 错误；参数名不叫 ``status_code``，
    这样 ``extra`` 里可以安全地再带一个 ``status_code``（上游 HTTP 状态）。"""

    detail: dict[str, Any] = {"code": code, "message": message}
    detail.update(extra)
    return HTTPException(status_code=status, detail=detail)


def _version_tuple(text: str) -> tuple[int, ...] | None:
    """把 ``0.3.0`` / ``v0.3.0-beta.1`` 解析成可比较的数字元组；不合法返回 ``None``。"""

    match = _VERSION_RE.match(str(text or "").strip())
    if match is None:
        return None
    return tuple(int(part) for part in match.group(1).split("."))


def _manifest_url() -> str:
    """读 ``updates.manifest_url`` 的**有效值**（默认值 + config.yaml + ``KOVEN__*``）。"""

    paths = AppPaths(create=False)
    try:
        config = load_config(paths)
    except ConfigError as exc:
        raise _fail(500, "UPDATE_CONFIG_INVALID", f"读取配置失败：{exc}") from exc
    return str(config.updates.manifest_url or "").strip()


def _manifest_url_checked() -> str:
    """读清单地址并**先**校验协议；空串表示未配置。

    校验放在建 HTTP 客户端之前：非法地址不该触发任何网络/客户端构造。
    """

    url = _manifest_url()
    if url and not is_https_url(url):
        raise _fail(
            400,
            "UPDATE_URL_INVALID",
            "更新清单地址必须是不含账号密码的 https:// 绝对地址"
            "（设置 → 更新 → 清单地址，或 config.yaml 的 updates.manifest_url）。",
        )
    return url


def _normalize_manifest(payload: Any) -> dict[str, Any]:
    """校验清单字段；缺/坏一律 502，**不补默认版本号**。"""

    if not isinstance(payload, dict):
        raise _fail(
            502,
            "UPDATE_CHECK_INVALID_RESPONSE",
            "清单根节点必须是 JSON 对象",
        )

    version = payload.get("version")
    if version is None and isinstance(payload.get("latest"), str):
        version = payload.get("latest")
    version_text = "" if version is None else str(version).strip()
    if not version_text:
        raise _fail(502, "UPDATE_MANIFEST_INVALID", "清单缺少 version 字段")
    if _version_tuple(version_text) is None:
        raise _fail(
            502,
            "UPDATE_MANIFEST_INVALID",
            f"清单 version 不是点分数字版本：{version_text!r}",
            version=version_text,
        )

    url = payload.get("url")
    url_text = "" if url is None else str(url).strip()
    if url_text and not is_https_url(url_text):
        raise _fail(
            502,
            "UPDATE_MANIFEST_INVALID",
            f"清单 url 必须是不含账号密码的 https:// 地址：{url_text[:200]!r}",
        )

    sha = payload.get("sha256")
    sha_text = "" if sha is None else str(sha).strip().lower()
    if sha_text and _SHA256_RE.match(sha_text) is None:
        raise _fail(
            502,
            "UPDATE_MANIFEST_INVALID",
            "清单 sha256 必须是 64 位十六进制字符串",
        )

    notes = payload.get("notes")
    return {
        "version": version_text,
        "notes": notes[:4000] if isinstance(notes, str) else "",
        "url": url_text,
        "sha256": sha_text,
    }


async def _fetch_manifest(client: httpx.AsyncClient, manifest_url: str) -> dict[str, Any]:
    """真的请求清单地址并校验；网络/协议问题都映射成明确错误码。"""

    if not is_https_url(manifest_url):
        raise _fail(
            400,
            "UPDATE_URL_INVALID",
            "更新清单地址必须是不含账号密码的 https:// 绝对地址"
            "（设置 → 更新 → 清单地址，或 config.yaml 的 updates.manifest_url）。",
        )

    headers = {"Accept": "application/json", "User-Agent": f"koven/{__version__}"}
    try:
        response = await client.get(manifest_url, headers=headers)
    except httpx.TimeoutException as exc:
        raise _fail(
            504,
            "UPDATE_CHECK_TIMEOUT",
            f"检查更新超时（{DEFAULT_TIMEOUT_S:g}s）：{type(exc).__name__}",
            manifest_url=manifest_url,
        ) from exc
    except httpx.HTTPError as exc:
        raise _fail(
            502,
            "UPDATE_CHECK_UNREACHABLE",
            f"连不上更新清单：{type(exc).__name__}: {exc}".strip(),
            manifest_url=manifest_url,
        ) from exc

    if response.url.scheme != "https":
        raise _fail(
            502,
            "UPDATE_REDIRECT_INSECURE",
            f"清单地址被重定向到非 https：{response.url}",
            manifest_url=manifest_url,
        )
    if response.status_code != 200:
        raise _fail(
            502,
            "UPDATE_CHECK_HTTP_ERROR",
            f"更新清单返回 HTTP {response.status_code}",
            status_code=response.status_code,
            manifest_url=manifest_url,
        )
    try:
        payload = response.json()
    except ValueError as exc:
        raise _fail(
            502,
            "UPDATE_CHECK_INVALID_RESPONSE",
            "更新清单不是合法 JSON",
            manifest_url=manifest_url,
        ) from exc
    return _normalize_manifest(payload)


class UpdateCheckOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    configured: bool
    current_version: str
    latest: str | None = None
    notes: str | None = None
    url: str | None = None
    sha256: str | None = None
    update_available: bool | None = None
    manifest_url: str | None = None
    #: 未配置时**没有**发起请求，因此为 ``None``（不编一个假的检查时间）。
    checked_at: str | None = None


@router.get("/check", response_model=UpdateCheckOut)
async def check_updates() -> UpdateCheckOut:
    """按配置的清单地址检查是否有新版本；未配置就如实说未配置。"""

    manifest_url = _manifest_url_checked()
    if not manifest_url:
        return UpdateCheckOut(configured=False, current_version=__version__)

    async with _client() as client:
        manifest = await _fetch_manifest(client, manifest_url)

    current = _version_tuple(__version__)
    latest_key = _version_tuple(manifest["version"])
    return UpdateCheckOut(
        configured=True,
        current_version=__version__,
        latest=manifest["version"],
        notes=manifest["notes"] or None,
        url=manifest["url"] or None,
        sha256=manifest["sha256"] or None,
        update_available=None if current is None or latest_key is None else latest_key > current,
        manifest_url=manifest_url,
        checked_at=_now(),
    )


class DownloadIn(BaseModel):
    """``POST /updates/download`` 请求体：只允许「固定校验和」，不接受任意 URL。"""

    model_config = ConfigDict(extra="forbid")

    #: 可选：调用方自己记住的 sha256；与清单里的值二选一（清单优先）。
    expected_sha256: str | None = None


def _artifact_name(url: str) -> str:
    """从清单 URL 取文件名（清洗后只留保守字符集），落盘到 ``<home>/updates/``。"""

    raw = Path(unquote(urlsplit(url).path)).name
    name = _SAFE_NAME_RE.sub("_", raw).strip("._")
    if not name:
        raise _fail(502, "UPDATE_MANIFEST_INVALID", "清单 url 里没有可用的文件名")
    return name[:120]


async def _download_to(
    client: httpx.AsyncClient,
    url: str,
    target: Path,
    *,
    expected_sha256: str,
) -> tuple[int, str]:
    """流式下载到 ``target``（先写同目录 ``.part``，校验通过才 ``os.replace``）。

    返回 ``(字节数, sha256)``；任何失败都会删除临时文件，不留半截产物。
    """

    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{target.name}.", suffix=".part", dir=str(target.parent)
        )
    except OSError as exc:
        raise _fail(500, "UPDATE_DOWNLOAD_FAILED", f"创建临时文件失败：{exc}") from exc

    tmp_path = Path(tmp_name)
    digest = hashlib.sha256()
    total = 0
    try:
        with os.fdopen(fd, "wb") as handle:
            try:
                async with client.stream("GET", url) as response:
                    if response.url.scheme != "https":
                        raise _fail(
                            502,
                            "UPDATE_REDIRECT_INSECURE",
                            f"下载地址被重定向到非 https：{response.url}",
                        )
                    if response.status_code != 200:
                        raise _fail(
                            502,
                            "UPDATE_DOWNLOAD_HTTP_ERROR",
                            f"下载地址返回 HTTP {response.status_code}",
                            status_code=response.status_code,
                        )
                    async for chunk in response.aiter_bytes():
                        total += len(chunk)
                        if total > MAX_ARTIFACT_BYTES:
                            raise _fail(
                                413,
                                "UPDATE_ARTIFACT_TOO_LARGE",
                                f"产物超过 {MAX_ARTIFACT_BYTES} 字节上限，已中止",
                                max_bytes=MAX_ARTIFACT_BYTES,
                            )
                        digest.update(chunk)
                        handle.write(chunk)
            except httpx.TimeoutException as exc:
                raise _fail(
                    504,
                    "UPDATE_DOWNLOAD_TIMEOUT",
                    f"下载超时（{DEFAULT_TIMEOUT_S:g}s）：{type(exc).__name__}",
                ) from exc
            except httpx.HTTPError as exc:
                raise _fail(
                    502,
                    "UPDATE_DOWNLOAD_UNREACHABLE",
                    f"下载失败：{type(exc).__name__}: {exc}".strip(),
                ) from exc
            handle.flush()
            os.fsync(handle.fileno())

        if total == 0:
            raise _fail(502, "UPDATE_DOWNLOAD_EMPTY", "下载到 0 字节，拒绝落盘")
        actual = digest.hexdigest()
        if expected_sha256 and actual != expected_sha256:
            raise _fail(
                502,
                "UPDATE_CHECKSUM_MISMATCH",
                "下载产物 sha256 与清单不一致，已丢弃",
                expected=expected_sha256,
                actual=actual,
            )
        try:
            os.replace(tmp_path, target)
        except OSError as exc:
            raise _fail(500, "UPDATE_DOWNLOAD_FAILED", f"落盘失败：{exc}") from exc
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    return total, digest.hexdigest()


@router.post("/download")
async def download_update(payload: DownloadIn | None = None) -> dict[str, Any]:
    """下载清单指定产物到 ``<home>/updates/``；只认清单里的 https URL。"""

    manifest_url = _manifest_url_checked()
    if not manifest_url:
        raise _fail(
            400,
            "UPDATE_NOT_CONFIGURED",
            "未配置更新清单地址：请先设置 updates.manifest_url（https://…）。",
        )
    if payload is not None and payload.expected_sha256 is not None:
        pinned = payload.expected_sha256.strip().lower()
        if _SHA256_RE.match(pinned) is None:
            raise _fail(
                422,
                "UPDATE_CHECKSUM_INVALID",
                "expected_sha256 必须是 64 位十六进制字符串",
            )
    else:
        pinned = ""

    async with _client() as client:
        manifest = await _fetch_manifest(client, manifest_url)
        url = manifest["url"]
        if not url:
            raise _fail(502, "UPDATE_MANIFEST_INVALID", "清单没有 url 字段，无法下载")

        paths = AppPaths()
        try:
            target = paths.resolve_inside(paths.updates_dir / _artifact_name(url))
        except PathEscapeError as exc:
            raise _fail(502, "UPDATE_MANIFEST_INVALID", f"产物名非法：{exc}") from exc

        expected = manifest["sha256"] or pinned
        if manifest["sha256"] and pinned and manifest["sha256"] != pinned:
            # 调用方固定的校验和与清单不一致：不猜谁的更权威，直接拒绝。
            raise _fail(
                409,
                "UPDATE_CHECKSUM_PIN_CONFLICT",
                "清单里的 sha256 与请求里固定的 expected_sha256 不一致，已中止下载",
                manifest_sha256=manifest["sha256"],
                expected_sha256=pinned,
            )
        size, sha = await _download_to(client, url, target, expected_sha256=expected)

    return {
        "ok": True,
        "path": str(target),
        "bytes": size,
        "sha256": sha,
        "verified": bool(expected),
        "version": manifest["version"],
        "url": url,
        "downloaded_at": _now(),
    }


class InstallIn(BaseModel):
    """``POST /updates/install`` 请求体：只用来回报「被定位到但仍不安装」。"""

    model_config = ConfigDict(extra="forbid")

    #: 可选：之前下载到的产物路径（必须在数据根内）；提供时回报真实定位结果。
    path: str | None = None


#: 501 里固定列出的原因（前端可原样展示，用户知道该去跑什么命令）。
INSTALL_BLOCKERS: Final[tuple[str, ...]] = (
    "本版本不做就地安装：引擎只负责下载，安装由 `koven update` 或安装包完成。",
    "未实现安装产物的代码签名验证，无法确认来源，因此不执行。",
)


@router.post("/install")
async def install_update(payload: InstallIn | None = None) -> dict[str, Any]:
    """固定 501：没有签名验证就不装。仅当给了 ``path`` 时回报定位结果。"""

    reasons = list(INSTALL_BLOCKERS)
    located: str | None = None
    if payload is not None and payload.path:
        paths = AppPaths(create=False)
        try:
            candidate = paths.resolve_inside(payload.path)
        except PathEscapeError as exc:
            raise _fail(
                400,
                "INSTALL_PATH_OUTSIDE_HOME",
                "安装产物必须位于 Koven 数据目录内",
                path=payload.path,
            ) from exc
        if not candidate.is_file():
            raise _fail(
                404,
                "INSTALL_ARTIFACT_NOT_FOUND",
                "安装产物不存在：先用 /updates/download 下载",
                path=str(candidate),
            )
        located = str(candidate)
        reasons.append(f"已定位到 {candidate}，但本版本仍不执行安装。")

    raise _fail(
        501,
        "INSTALL_UNSUPPORTED",
        "当前平台不支持由引擎自动安装更新。",
        platform=sys.platform,
        reasons=reasons,
        artifact=located,
        hint="更新请运行 `koven update`（或重新安装官方安装包）。",
    )


def _github_repo_slug() -> str:
    override = os.environ.get("KOVEN_GITHUB_REPO", "").strip()
    if override and "/" in override and not override.startswith("/"):
        return override
    return DEFAULT_GITHUB_REPO


def _pick_release_url(payload: dict[str, Any]) -> str | None:
    assets = payload.get("assets")
    if isinstance(assets, list):
        for item in assets:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").lower()
            dl = str(item.get("browser_download_url") or "").strip()
            if name == "koven-setup.exe" and dl and is_https_url(dl):
                return dl
    html = str(payload.get("html_url") or "").strip()
    return html if html and is_https_url(html) else None


class SelfUpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    force: bool = False
    restart: bool = True


@router.get("/self-update/status")
async def self_update_status() -> dict[str, Any]:
    """Return current or most recent self-update status of this gateway."""

    return get_self_update_status()


@router.post("/self-update")
async def self_update(payload: SelfUpdateIn | None = None) -> dict[str, Any]:
    """Upgrade this gateway to the latest wheel release and restart on POSIX when enabled."""

    body = payload or SelfUpdateIn()
    try:
        return await asyncio.to_thread(
            run_self_update,
            force=body.force,
            restart=body.restart,
        )
    except SelfUpdateError as exc:
        raise _fail(exc.status_code, exc.code, exc.message, **exc.extra) from exc


@router.get("/latest", response_model=UpdateCheckOut)
async def check_latest_updates(refresh: bool = False) -> UpdateCheckOut:
    """Best-effort release check via configured manifest or GitHub Releases (1h cache)."""
    global _LATEST_CACHE
    manifest_url = ""
    try:
        manifest_url = _manifest_url_checked()
    except HTTPException:
        manifest_url = ""

    repo_slug = _github_repo_slug()
    cache_key = manifest_url or f"github:{repo_slug}"
    now_mono = time.monotonic()
    if not refresh:
        with _LATEST_CACHE_LOCK:
            if (
                _LATEST_CACHE is not None
                and _LATEST_CACHE[1] == cache_key
                and (now_mono - _LATEST_CACHE[0]) < _LATEST_CACHE_TTL_S
            ):
                return _LATEST_CACHE[2]

    result: UpdateCheckOut
    if manifest_url:
        try:
            async with _client() as client:
                manifest = await _fetch_manifest(client, manifest_url)
            current = _version_tuple(__version__)
            latest_key = _version_tuple(manifest["version"])
            result = UpdateCheckOut(
                configured=True,
                current_version=__version__,
                latest=manifest["version"],
                notes=manifest["notes"] or None,
                url=manifest["url"] or None,
                sha256=manifest["sha256"] or None,
                update_available=None if current is None or latest_key is None else latest_key > current,
                manifest_url=manifest_url,
                checked_at=_now(),
            )
        except Exception:
            return UpdateCheckOut(
                configured=True,
                current_version=__version__,
                manifest_url=manifest_url,
                checked_at=_now(),
            )
    else:
        api_url = f"https://api.github.com/repos/{repo_slug}/releases/latest"
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": f"koven/{__version__}",
        }
        try:
            async with _client() as client:
                response = await client.get(api_url, headers=headers)
            if response.status_code != 200:
                return UpdateCheckOut(
                    configured=True,
                    current_version=__version__,
                    checked_at=_now(),
                )
            payload = response.json()
            if not isinstance(payload, dict):
                return UpdateCheckOut(
                    configured=True,
                    current_version=__version__,
                    checked_at=_now(),
                )
            raw_tag = str(payload.get("tag_name") or "").strip()
            latest_clean = raw_tag.lstrip("v")
            current = _version_tuple(__version__)
            latest_key = _version_tuple(raw_tag)
            if not latest_clean or latest_key is None:
                return UpdateCheckOut(
                    configured=True,
                    current_version=__version__,
                    checked_at=_now(),
                )
            body = payload.get("body")
            notes = body[:4000] if isinstance(body, str) and body.strip() else None
            result = UpdateCheckOut(
                configured=True,
                current_version=__version__,
                latest=latest_clean,
                notes=notes,
                url=_pick_release_url(payload),
                sha256=None,
                update_available=None if current is None else latest_key > current,
                manifest_url=None,
                checked_at=_now(),
            )
        except Exception:
            return UpdateCheckOut(
                configured=True,
                current_version=__version__,
                checked_at=_now(),
            )

    with _LATEST_CACHE_LOCK:
        _LATEST_CACHE = (now_mono, cache_key, result)
    return result
