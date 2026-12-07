"""Tests for same-origin Web UI static hosting (``koven.api.web_ui``)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from koven.api.app import create_app
from koven.runtime import handshake

TOKEN = "c4d2" * 16


@pytest.fixture()
def web_dist(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    bundle = tmp_path / "web_dist"
    (bundle / "assets").mkdir(parents=True, exist_ok=True)
    (bundle / "index.html").write_text("<!doctype html><html><body>Koven Web</body></html>", encoding="utf-8")
    (bundle / "assets" / "app.js").write_text("console.log('koven');", encoding="utf-8")
    (bundle / "favicon.ico").write_bytes(b"\x00\x00\x01\x00")
    monkeypatch.setenv("KOVEN_WEB_DIST", str(bundle))
    handshake.set_handshake_token(TOKEN)
    try:
        yield bundle
    finally:
        handshake.clear_handshake_token()


def test_web_ui_serves_index_assets_and_spa_fallback(web_dist: Path) -> None:
    with TestClient(create_app()) as client:
        root_resp = client.get("/")
        assert root_resp.status_code == 200
        assert "Koven Web" in root_resp.text

        asset_resp = client.get("/assets/app.js")
        assert asset_resp.status_code == 200
        assert "koven" in asset_resp.text

        ico_resp = client.get("/favicon.ico")
        assert ico_resp.status_code == 200

        spa_resp = client.get("/settings/team")
        assert spa_resp.status_code == 200
        assert "Koven Web" in spa_resp.text


def test_web_ui_does_not_shadow_api_or_allow_traversal(web_dist: Path, tmp_path: Path) -> None:
    secret = tmp_path / "secret.txt"
    secret.write_text("top-secret", encoding="utf-8")

    with TestClient(create_app()) as client:
        api_unauth = client.get("/api/v1/projects")
        assert api_unauth.status_code == 401

        api_missing = client.get("/api/v1/nonexistent", headers={"Authorization": f"Bearer {TOKEN}"})
        assert api_missing.status_code == 404

        traversal = client.get("/../secret.txt")
        assert traversal.status_code == 200
        assert "top-secret" not in traversal.text
        assert "Koven Web" in traversal.text
