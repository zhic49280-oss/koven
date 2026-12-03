"""下载并校验官方 ripgrep（Windows x64 静态版），产出 ``.tmp/vendor/rg/rg.exe``。

为什么不用 ``cargo install`` / ``winget`` / ``npm``：

* 构建机与最终用户机器都不该被要求装 Rust 或 Node；ripgrep 官方发布的是
  **静态链接的单文件 exe**，随 sidecar 一起打进安装包即可；
* 一切网络下载都必须可复现、可审计：URL 固定到版本号，zip 的 sha256 写死在
  脚本常量里（与 GitHub Release 页面自带的 ``.sha256`` 资产一致），校验不过
  直接失败，绝不“先解压再说”；
* 所有中间物只写仓库内 ``.tmp/``，不碰系统临时目录。

用法::

    python scripts/fetch_ripgrep.py             # 下载 + 校验 + 解压（幂等）
    python scripts/fetch_ripgrep.py --force     # 忽略已有产物重下
    python scripts/fetch_ripgrep.py --from-zip .tmp/ripgrep.zip   # 离线/镜像

退出码：``0`` 成功（含“已存在且校验通过”的幂等跳过），``1`` 平台不支持，
``2`` 下载失败，``3`` 校验失败，``4`` 解压失败。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import sys
# Windows 控制台/CI 默认 cp1252，中文日志会直接 UnicodeEncodeError。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    except Exception:  # pragma: no cover - 非常规流（如 pytest 捕获）
        pass

import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Final

RG_VERSION: Final[str] = "14.1.1"
RG_TARGET: Final[str] = "x86_64-pc-windows-msvc"
RG_ARCHIVE: Final[str] = f"ripgrep-{RG_VERSION}-{RG_TARGET}.zip"
RG_URL: Final[str] = (
    f"https://github.com/BurntSushi/ripgrep/releases/download/{RG_VERSION}/{RG_ARCHIVE}"
)
#: 官方 Release 的 ``<archive>.sha256`` 资产值（2026-12 核对；换版本必须同步更新）。
RG_ZIP_SHA256: Final[str] = "d0f534024c42afd6cb4d38907c25cd2b249b79bbe6cc1dbee8e3e37c2b6e25a1"
#: zip 内 exe 的相对路径（官方发布目录名带版本与 target）。
RG_EXE_MEMBER: Final[str] = f"ripgrep-{RG_VERSION}-{RG_TARGET}/rg.exe"
#: 随附的许可证文件（MIT/Unlicense 双许可，随包分发必须保留）。
RG_LICENSE_MEMBER: Final[str] = f"ripgrep-{RG_VERSION}-{RG_TARGET}/COPYING"

REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[1]
TMP_DIR: Final[Path] = REPO_ROOT / ".tmp"
VENDOR_DIR: Final[Path] = TMP_DIR / "vendor" / "rg"
EXE_PATH: Final[Path] = VENDOR_DIR / "rg.exe"
LICENSE_PATH: Final[Path] = VENDOR_DIR / "COPYING"
ZIP_CACHE: Final[Path] = VENDOR_DIR / RG_ARCHIVE
MANIFEST_PATH: Final[Path] = VENDOR_DIR / "rg-manifest.json"
DOWNLOAD_TMP: Final[Path] = TMP_DIR / "tmp"

CHUNK = 1 << 20


class DownloadError(RuntimeError):
    """网络层失败（DNS/超时/HTTP 4xx-5xx）。"""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def log(message: str) -> None:
    print(f"[ripgrep] {message}", file=sys.stderr, flush=True)


def _read_manifest() -> dict[str, object] | None:
    try:
        data = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def already_installed() -> bool:
    """已有 exe 且 sha256 与上次记录（以及 zip 版本）一致才算“装好了”。"""
    manifest = _read_manifest()
    if not (EXE_PATH.is_file() and manifest):
        return False
    if manifest.get("ripgrep_version") != RG_VERSION:
        return False
    recorded = str(manifest.get("rg_exe_sha256") or "")
    if not recorded or recorded != sha256_file(EXE_PATH):
        return False
    recorded_bytes = manifest.get("rg_exe_bytes")
    if not isinstance(recorded_bytes, int):
        return False
    return recorded_bytes == EXE_PATH.stat().st_size


def download(destination: Path) -> None:
    DOWNLOAD_TMP.mkdir(parents=True, exist_ok=True)
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = DOWNLOAD_TMP / (RG_ARCHIVE + ".part")
    log(f"下载 {RG_URL}")
    started = time.monotonic()
    try:
        request = urllib.request.Request(
            RG_URL, headers={"User-Agent": "dev-swarm-build/1.0 ripgrep-fetcher"}
        )
        with urllib.request.urlopen(request, timeout=60) as response, partial.open("wb") as out:
            total = int(response.headers.get("Content-Length") or 0)
            done = 0
            last_logged = 0
            while True:
                chunk = response.read(CHUNK)
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                if total and done - last_logged >= 8 * CHUNK:
                    last_logged = done
                    log(f"  {done / 1e6:.1f}/{total / 1e6:.1f} MB")
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        partial.unlink(missing_ok=True)
        raise DownloadError(str(exc)) from exc
    os.replace(partial, destination)
    log(f"下载完成 {destination.stat().st_size} bytes，用时 {time.monotonic() - started:.1f}s")


def verify_zip(path: Path) -> None:
    actual = sha256_file(path)
    if actual != RG_ZIP_SHA256:
        path.unlink(missing_ok=True)
        raise ValueError(
            f"sha256 不匹配：期望 {RG_ZIP_SHA256}，实际 {actual}（{path} 已删除，疑似下载损坏或被篡改）"
        )
    log(f"sha256 校验通过 {actual}")


def extract(archive: Path) -> tuple[Path, Path]:
    VENDOR_DIR.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(archive) as bundle:
            names = set(bundle.namelist())
            for required in (RG_EXE_MEMBER, RG_LICENSE_MEMBER):
                if required not in names:
                    raise ValueError(f"zip 内缺少 {required}（发布结构变了，请核对 RG_EXE_MEMBER）")
            exe_partial = TMP_DIR / "tmp" / "rg.exe.part"
            exe_partial.parent.mkdir(parents=True, exist_ok=True)
            with bundle.open(RG_EXE_MEMBER) as src, exe_partial.open("wb") as out:
                shutil.copyfileobj(src, out, CHUNK)
            os.replace(exe_partial, EXE_PATH)
            with bundle.open(RG_LICENSE_MEMBER) as src:
                LICENSE_PATH.write_bytes(src.read())
    except (zipfile.BadZipFile, OSError, ValueError) as exc:
        raise ValueError(f"解压失败：{exc}") from exc
    return EXE_PATH, LICENSE_PATH


def write_manifest() -> dict[str, object]:
    manifest = {
        "ripgrep_version": RG_VERSION,
        "target": RG_TARGET,
        "source_url": RG_URL,
        "zip_sha256": RG_ZIP_SHA256,
        "rg_exe_sha256": sha256_file(EXE_PATH),
        "rg_exe_bytes": EXE_PATH.stat().st_size,
        "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    MANIFEST_PATH.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="下载并校验官方 ripgrep（Windows x64 静态版）")
    parser.add_argument("--force", action="store_true", help="忽略已有产物重新下载")
    parser.add_argument("--from-zip", type=Path, help="使用本地 zip（离线/镜像），仍做 sha256 校验")
    args = parser.parse_args(argv)

    machine = (platform.machine() or os.environ.get("PROCESSOR_ARCHITECTURE", "")).lower()
    if sys.platform != "win32" or machine not in ("amd64", "x86_64", ""):
        log(
            f"本脚本只处理官方 Windows x64 静态包（当前 {sys.platform}/{platform.machine()}）；"
            "macOS/Linux 请直接用系统包管理器安装 ripgrep"
        )
        return 1

    if not args.force and already_installed():
        manifest = _read_manifest() or {}
        print(
            f"ripgrep already verified: version={RG_VERSION} "
            f"exe={EXE_PATH.stat().st_size} bytes sha256={manifest.get('rg_exe_sha256')}"
        )
        print(f"path={EXE_PATH}")
        return 0

    archive = args.from_zip.resolve() if args.from_zip else ZIP_CACHE
    if args.from_zip:
        if not archive.is_file():
            log(f"--from-zip 指定的文件不存在：{archive}")
            return 2
    elif not archive.is_file() or args.force:
        try:
            download(archive)
        except DownloadError as exc:
            log(f"下载失败：{exc}")
            return 2

    try:
        verify_zip(archive)
    except ValueError as exc:
        log(str(exc))
        return 3

    try:
        exe, license_path = extract(archive)
    except ValueError as exc:
        log(str(exc))
        return 4

    manifest = write_manifest()
    print(
        f"ripgrep {RG_VERSION} ready: {exe} ({manifest['rg_exe_bytes']} bytes, "
        f"sha256={manifest['rg_exe_sha256']})"
    )
    print(f"license={license_path}")
    print(f"manifest={MANIFEST_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
