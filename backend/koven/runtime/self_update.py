"""Layer-3 self-update runner for headless / remote Koven gateways.

Downloads the latest ``koven_agent-*.whl`` release over HTTPS, installs it into
the current Python environment (``uv tool`` / ``pipx`` / ``pip``), writes logs
to ``<home>/logs/self-update.log``, and on POSIX systems schedules a process
restart so systemd / direct CLI ``koven serve`` picks up the new version.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Final
from urllib.parse import unquote, urlsplit

import httpx

from koven import __version__
from koven.storage.app_config import is_https_url
from koven.storage.paths import AppPaths

__all__ = [
    "DEFAULT_GITHUB_REPO",
    "SelfUpdateError",
    "detect_install_kind",
    "download_wheel",
    "get_self_update_status",
    "reset_self_update_state",
    "resolve_latest_wheel",
    "run_self_update",
]

DEFAULT_GITHUB_REPO: Final = "zhic49280-oss/koven"
_DIST_NAME: Final = "koven-agent"
_WHEEL_PREFIX: Final = "koven_agent-"
_SAFE_NAME_RE: Final = re.compile(r"[^A-Za-z0-9._+-]")
_VERSION_RE: Final = re.compile(r"^v?(\d+(?:\.\d+)*)(?:[-+][0-9A-Za-z.+-]*)?$")

_LOCK: Final = threading.Lock()
_STATE: dict[str, Any] = {
    "running": False,
    "status": "idle",
    "current_version": __version__,
    "target_version": None,
    "install_kind": None,
    "restarting": False,
    "message": "",
    "log_tail": "",
    "started_at": None,
    "finished_at": None,
}


class SelfUpdateError(RuntimeError):
    """Structured error mapped to HTTP errors in the API layer."""

    def __init__(self, status_code: int, code: str, message: str, **extra: Any) -> None:
        super().__init__(message)
        self.status_code = int(status_code)
        self.code = str(code)
        self.message = str(message)
        self.extra = dict(extra)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def reset_self_update_state() -> None:
    """Reset in-memory state (for unit tests)."""

    with _LOCK:
        _STATE.clear()
        _STATE.update(
            {
                "running": False,
                "status": "idle",
                "current_version": __version__,
                "target_version": None,
                "install_kind": None,
                "restarting": False,
                "message": "",
                "log_tail": "",
                "started_at": None,
                "finished_at": None,
            }
        )


def get_self_update_status() -> dict[str, Any]:
    """Return a thread-safe snapshot of the current/last self-update status."""

    with _LOCK:
        snap = dict(_STATE)
    snap["current_version"] = __version__
    return snap


def _version_tuple(text: object) -> tuple[int, ...] | None:
    match = _VERSION_RE.match(str(text or "").strip())
    if match is None:
        return None
    return tuple(int(part) for part in match.group(1).split("."))


def _compare_versions(left_text: str, right_text: str) -> int | None:
    left = _version_tuple(left_text)
    right = _version_tuple(right_text)
    if left is None or right is None:
        return None
    width = max(len(left), len(right))
    left_pad = left + (0,) * (width - len(left))
    right_pad = right + (0,) * (width - len(right))
    return (left_pad > right_pad) - (left_pad < right_pad)


def _github_repo_slug() -> str:
    override = os.environ.get("KOVEN_GITHUB_REPO", "").strip()
    if override and "/" in override and not override.startswith("/"):
        return override
    return DEFAULT_GITHUB_REPO


def _find_uv_binary(paths: AppPaths) -> str | None:
    exe_name = "uv.exe" if os.name == "nt" else "uv"
    managed = paths.root / "runtime" / "uv" / exe_name
    if managed.is_file():
        return str(managed)
    return shutil.which("uv")


def detect_install_kind(
    executable: str | None = None,
    *,
    paths: AppPaths | None = None,
    module_file: Path | str | None = None,
) -> tuple[str, list[str] | None]:
    """Detect how Koven CLI/server is installed and return ``(kind, install_argv_template)``."""

    exe = str(executable or sys.executable)
    norm = exe.replace("\\", "/").lower()
    active_paths = paths or AppPaths(create=False)

    if "/uv/tools/" in norm or "/uv-tools/" in norm:
        uv_bin = _find_uv_binary(active_paths)
        if not uv_bin:
            return "uv", None
        return "uv", [uv_bin, "tool", "install", "--force", "--from", "{wheel}", _DIST_NAME]

    if "/pipx/venvs/" in norm:
        pipx_bin = shutil.which("pipx")
        if not pipx_bin:
            return "pipx", None
        return "pipx", [pipx_bin, "install", "--force", "{wheel}"]

    mod_path = Path(module_file if module_file is not None else __file__).resolve()
    mod_norm = mod_path.as_posix().lower()
    if "site-packages" not in mod_norm and "dist-packages" not in mod_norm:
        if len(mod_path.parents) > 3 and (mod_path.parents[3] / "backend" / "pyproject.toml").is_file():
            return "source", None

    return "pip", [exe, "-m", "pip", "install", "--upgrade", "--force-reinstall", "{wheel}"]


def resolve_latest_wheel(
    *,
    client: httpx.Client | None = None,
    repo: str | None = None,
) -> tuple[str, str]:
    """Resolve ``(version, https_wheel_url)`` from the latest GitHub Release."""

    slug = (repo or _github_repo_slug()).strip()
    api_url = f"https://api.github.com/repos/{slug}/releases/latest"
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"koven/{__version__}",
    }
    try:
        if client is None:
            with httpx.Client(timeout=15.0, follow_redirects=True) as http:
                response = http.get(api_url, headers=headers)
        else:
            response = client.get(api_url, headers=headers, timeout=15.0)
    except httpx.TimeoutException as exc:
        raise SelfUpdateError(504, "UPDATE_CHECK_TIMEOUT", "检查最新版本超时") from exc
    except httpx.HTTPError as exc:
        raise SelfUpdateError(
            502,
            "UPDATE_CHECK_UNREACHABLE",
            f"连接 GitHub Release 失败：{type(exc).__name__}",
        ) from exc

    if response.status_code != 200:
        raise SelfUpdateError(
            502,
            "UPDATE_CHECK_HTTP_ERROR",
            f"GitHub Release 返回 HTTP {response.status_code}",
        )

    try:
        payload = response.json()
    except ValueError as exc:
        raise SelfUpdateError(502, "UPDATE_CHECK_INVALID_RESPONSE", "Release 元数据不是 JSON") from exc

    if not isinstance(payload, dict):
        raise SelfUpdateError(502, "UPDATE_CHECK_INVALID_RESPONSE", "Release 元数据格式非法")

    raw_tag = str(payload.get("tag_name") or "").strip()
    version = raw_tag.lstrip("v").strip()
    if not version or _version_tuple(version) is None:
        raise SelfUpdateError(502, "UPDATE_MANIFEST_INVALID", f"Release tag 非法：{raw_tag!r}")

    assets = payload.get("assets")
    if isinstance(assets, list):
        for item in assets:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            dl_url = str(item.get("browser_download_url") or "").strip()
            lower = name.lower()
            if lower.startswith(_WHEEL_PREFIX) and lower.endswith(".whl") and is_https_url(dl_url):
                return version, dl_url

    raise SelfUpdateError(
        502,
        "UPDATE_ASSET_NOT_FOUND",
        f"Release {raw_tag} 中未找到 .whl 安装包资产",
    )


def _safe_wheel_filename(url: str) -> str:
    raw = unquote(Path(urlsplit(url).path).name)
    cleaned = _SAFE_NAME_RE.sub("_", raw).strip(".")
    if not cleaned.lower().endswith(".whl"):
        cleaned = f"{_WHEEL_PREFIX}latest-py3-none-any.whl"
    return cleaned


def download_wheel(
    url: str,
    dest_dir: Path,
    *,
    client: httpx.Client | None = None,
) -> Path:
    """Download ``url`` atomically into ``dest_dir`` over HTTPS."""

    if not is_https_url(url):
        raise SelfUpdateError(400, "UPDATE_URL_INVALID", "安装包地址必须是 https://")

    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / _safe_wheel_filename(url)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".part", dir=str(dest_dir))
    os.close(fd)
    tmp_path = Path(tmp_name)

    try:
        headers = {"User-Agent": f"koven/{__version__}"}
        if client is None:
            with httpx.Client(timeout=120.0, follow_redirects=True) as http:
                with http.stream("GET", url, headers=headers) as response:
                    _write_stream(response, tmp_path)
        else:
            with client.stream("GET", url, headers=headers, timeout=120.0) as response:
                _write_stream(response, tmp_path)
        os.replace(tmp_path, target)
        return target
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def _write_stream(response: httpx.Response, tmp_path: Path) -> None:
    if response.url.scheme != "https":
        raise SelfUpdateError(502, "UPDATE_REDIRECT_INSECURE", "下载链接重定向到非 HTTPS 地址")
    if response.status_code != 200:
        raise SelfUpdateError(
            502,
            "UPDATE_DOWNLOAD_HTTP_ERROR",
            f"下载安装包返回 HTTP {response.status_code}",
        )
    with tmp_path.open("wb") as handle:
        for chunk in response.iter_bytes(65536):
            if chunk:
                handle.write(chunk)


def _schedule_process_restart() -> None:
    def _restart() -> None:
        try:
            sys.stdout.flush()
            sys.stderr.flush()
        except Exception:  # noqa: BLE001
            pass
        try:
            os.execv(sys.executable, [sys.executable, *sys.argv])
        except OSError:
            os._exit(0)

    timer = threading.Timer(1.0, _restart)
    timer.daemon = True
    timer.start()


def _write_update_log(paths: AppPaths, content: str) -> None:
    try:
        paths.logs_dir.mkdir(parents=True, exist_ok=True)
        log_path = paths.logs_dir / "self-update.log"
        stamp = _now_iso()
        with log_path.open("a", encoding="utf-8") as handle:
            handle.write(f"[{stamp}]\n{content.rstrip()}\n\n")
    except OSError:
        pass


def run_self_update(
    *,
    force: bool = False,
    restart: bool = True,
    paths: AppPaths | None = None,
    detect_fn: Callable[..., tuple[str, list[str] | None]] | None = None,
    resolve_fn: Callable[[], tuple[str, str]] | None = None,
    download_fn: Callable[[str, Path], Path] | None = None,
    run_cmd_fn: Callable[[list[str]], subprocess.CompletedProcess[str]] | None = None,
    restart_fn: Callable[[], None] | None = None,
    posix_restart: bool | None = None,
) -> dict[str, Any]:
    """Run wheel self-update in the current Koven environment and optionally restart."""

    with _LOCK:
        if _STATE.get("running"):
            raise SelfUpdateError(409, "UPDATE_IN_PROGRESS", "已有更新任务正在执行，请稍后再试")
        _STATE.update(
            {
                "running": True,
                "status": "checking",
                "current_version": __version__,
                "target_version": None,
                "install_kind": None,
                "restarting": False,
                "message": "正在检查最新版本…",
                "log_tail": "",
                "started_at": _now_iso(),
                "finished_at": None,
            }
        )

    active_paths = paths or AppPaths(create=True)
    try:
        detector = detect_fn or detect_install_kind
        install_kind, argv_template = detector(paths=active_paths)
        with _LOCK:
            _STATE["install_kind"] = install_kind

        if argv_template is None:
            hint = (
                "源码开发环境不支持在线覆盖安装，请在服务端执行 git pull"
                if install_kind == "source"
                else f"未找到 {install_kind} 安装工具，请在服务端运行 `koven update`"
            )
            raise SelfUpdateError(400, "UPDATE_INSTALL_UNSUPPORTED", hint, install_kind=install_kind)

        resolver = resolve_fn or resolve_latest_wheel
        latest_version, wheel_url = resolver()
        with _LOCK:
            _STATE["target_version"] = latest_version

        order = _compare_versions(latest_version, __version__)
        if not force and order is not None and order <= 0:
            msg = f"当前已是最新版本 ({__version__})"
            with _LOCK:
                _STATE.update(
                    {
                        "status": "up_to_date",
                        "message": msg,
                        "restarting": False,
                        "finished_at": _now_iso(),
                    }
                )
            return {
                "ok": True,
                "status": "up_to_date",
                "current_version": __version__,
                "target_version": latest_version,
                "install_kind": install_kind,
                "restarting": False,
                "message": msg,
            }

        with _LOCK:
            _STATE.update({"status": "downloading", "message": f"正在下载 v{latest_version}…"})
        downloader = download_fn or download_wheel
        wheel_path = downloader(wheel_url, active_paths.updates_dir)

        cmd = [part.format(wheel=str(wheel_path)) for part in argv_template]
        with _LOCK:
            _STATE.update({"status": "installing", "message": f"正在安装 v{latest_version}…"})

        if run_cmd_fn is not None:
            completed = run_cmd_fn(cmd)
        else:
            completed = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=300,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )

        output = ((completed.stdout or "") + "\n" + (completed.stderr or "")).strip()
        tail = "\n".join(output.splitlines()[-20:]) if output else ""
        if output:
            _write_update_log(active_paths, f"cmd: {' '.join(cmd)}\nexit: {completed.returncode}\n{output}")

        if completed.returncode != 0:
            with _LOCK:
                _STATE.update(
                    {
                        "status": "failed",
                        "message": f"安装失败（exit {completed.returncode}）",
                        "log_tail": tail,
                        "finished_at": _now_iso(),
                    }
                )
            raise SelfUpdateError(
                500,
                "UPDATE_INSTALL_FAILED",
                f"更新命令退出码 {completed.returncode}",
                install_kind=install_kind,
                log_tail=tail,
            )

        can_restart = (os.name != "nt") if posix_restart is None else bool(posix_restart)
        will_restart = bool(restart and can_restart)
        if will_restart:
            msg = f"已安装 {latest_version}，网关正在重启…"
            status = "restarting"
            with _LOCK:
                _STATE.update(
                    {
                        "status": status,
                        "message": msg,
                        "log_tail": tail,
                        "restarting": True,
                        "finished_at": _now_iso(),
                    }
                )
            restarter = restart_fn or _schedule_process_restart
            restarter()
        else:
            msg = f"已安装 {latest_version}，请重启网关进程生效"
            status = "updated"
            with _LOCK:
                _STATE.update(
                    {
                        "status": status,
                        "message": msg,
                        "log_tail": tail,
                        "restarting": False,
                        "finished_at": _now_iso(),
                    }
                )

        return {
            "ok": True,
            "status": status,
            "current_version": __version__,
            "target_version": latest_version,
            "install_kind": install_kind,
            "restarting": will_restart,
            "message": msg,
        }
    except SelfUpdateError as exc:
        with _LOCK:
            _STATE.update(
                {
                    "status": "failed",
                    "message": exc.message,
                    "finished_at": _now_iso(),
                }
            )
        raise
    except Exception as exc:  # noqa: BLE001
        msg = f"{type(exc).__name__}: {exc}"
        with _LOCK:
            _STATE.update(
                {
                    "status": "failed",
                    "message": msg,
                    "finished_at": _now_iso(),
                }
            )
        raise SelfUpdateError(500, "UPDATE_UNEXPECTED_ERROR", msg) from exc
    finally:
        with _LOCK:
            _STATE["running"] = False
            time.sleep(0)
