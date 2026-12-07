"""Optional same-origin static serving for bundled Web UI (``koven/web_dist``).

Security & routing guarantees:
- Only mounts when a built Web bundle containing ``index.html`` exists on disk.
- Never shadows ``/api/*`` or ``/ws/*`` endpoints (explicitly returns 404 JSON).
- Resolves requested paths with ``is_relative_to(root)`` so traversal cannot
  escape the bundle directory.
"""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

__all__ = ["mount_web_ui", "resolve_web_dist"]

_DEFAULT_WEB_DIST = Path(__file__).resolve().parents[1] / "web_dist"
_RESERVED_PREFIXES = ("api/", "ws/")


def resolve_web_dist(explicit_dir: Path | None = None) -> Path | None:
    """Locate the built Web UI directory if and only if ``index.html`` exists."""
    candidate = explicit_dir
    if candidate is None:
        env_dir = os.environ.get("KOVEN_WEB_DIST", "").strip()
        candidate = Path(env_dir) if env_dir else _DEFAULT_WEB_DIST
    try:
        resolved = candidate.resolve()
    except OSError:
        return None
    if resolved.is_dir() and (resolved / "index.html").is_file():
        return resolved
    return None


def _safe_bundle_file(root: Path, rel_path: str) -> Path | None:
    cleaned = rel_path.lstrip("/")
    if not cleaned:
        return None
    try:
        candidate = (root / cleaned).resolve()
    except (OSError, ValueError):
        return None
    if not candidate.is_relative_to(root):
        return None
    if candidate.is_file():
        return candidate
    return None


def mount_web_ui(app: FastAPI, dist_dir: Path | None = None) -> bool:
    """Attach Web UI static assets & SPA fallback routes when a bundle exists."""
    root = resolve_web_dist(dist_dir)
    if root is None:
        return False

    index_file = root / "index.html"
    assets_dir = root / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="web-ui-assets")

    @app.get("/", include_in_schema=False, response_model=None)
    async def web_ui_index() -> FileResponse:
        return FileResponse(index_file)

    @app.get("/{full_path:path}", include_in_schema=False, response_model=None)
    async def web_ui_fallback(full_path: str) -> FileResponse | JSONResponse:
        normalized = full_path.lstrip("/")
        if (
            normalized == "api"
            or normalized == "ws"
            or normalized.startswith(_RESERVED_PREFIXES)
        ):
            return JSONResponse(status_code=404, content={"detail": "Not found"})
        asset = _safe_bundle_file(root, normalized)
        if asset is not None:
            return FileResponse(asset)
        return FileResponse(index_file)

    return True
