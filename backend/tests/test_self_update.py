"""Unit tests for gateway self-update runner and REST endpoints."""

from __future__ import annotations

import shutil
import subprocess
import threading
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from koven import __version__
from koven.api import updates as updates_api
from koven.api.app import create_app
from koven.runtime import handshake, self_update
from koven.runtime.self_update import (
    SelfUpdateError,
    detect_install_kind,
    download_wheel,
    get_self_update_status,
    reset_self_update_state,
    resolve_latest_wheel,
    run_self_update,
)
from koven.storage.paths import AppPaths

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_HOME = REPO_ROOT / ".tmp" / "self-update-home"
TOKEN = "5e1f" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture()
def home(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    reset_self_update_state()
    shutil.rmtree(FIXTURE_HOME, ignore_errors=True)
    (FIXTURE_HOME / "config").mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("KOVEN_HOME", str(FIXTURE_HOME))
    yield FIXTURE_HOME
    reset_self_update_state()
    shutil.rmtree(FIXTURE_HOME, ignore_errors=True)


def test_detect_install_kind(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    paths = AppPaths(home)
    monkeypatch.setattr(
        self_update.shutil,
        "which",
        lambda name: f"/usr/bin/{name}" if name in {"uv", "pipx"} else None,
    )

    kind_uv, argv_uv = detect_install_kind("/root/.local/share/uv/tools/koven-agent/bin/python", paths=paths)
    assert kind_uv == "uv"
    assert argv_uv == ["/usr/bin/uv", "tool", "install", "--force", "--from", "{wheel}", "koven-agent"]

    kind_pipx, argv_pipx = detect_install_kind("/root/.local/pipx/venvs/koven-agent/bin/python", paths=paths)
    assert kind_pipx == "pipx"
    assert argv_pipx == ["/usr/bin/pipx", "install", "--force", "{wheel}"]

    kind_src, argv_src = detect_install_kind("/repo/.venv/bin/python", paths=paths)
    assert kind_src == "source"
    assert argv_src is None

    kind_pip, argv_pip = detect_install_kind(
        "/opt/venv/bin/python",
        paths=paths,
        module_file="/opt/venv/lib/python3.11/site-packages/koven/runtime/self_update.py",
    )
    assert kind_pip == "pip"
    assert argv_pip == ["/opt/venv/bin/python", "-m", "pip", "install", "--upgrade", "--force-reinstall", "{wheel}"]


def test_run_self_update_up_to_date_short_circuits(home: Path) -> None:
    res = run_self_update(
        paths=AppPaths(home),
        detect_fn=lambda **_k: ("pip", ["python", "-m", "pip", "install", "{wheel}"]),
        resolve_fn=lambda: (__version__, "https://example.test/koven_agent-0.0.1-py3-none-any.whl"),
        download_fn=lambda *_a: pytest.fail("must not download when up to date"),
        run_cmd_fn=lambda *_a: pytest.fail("must not run installer when up to date"),
    )
    assert res["ok"] is True
    assert res["status"] == "up_to_date"
    assert res["restarting"] is False
    assert get_self_update_status()["status"] == "up_to_date"


def test_run_self_update_upgrades_and_schedules_restart(home: Path) -> None:
    app_paths = AppPaths(home)
    ran: list[list[str]] = []
    restarted: list[bool] = []
    fake_wheel = home / "updates" / "koven_agent-99.0.0-py3-none-any.whl"
    fake_wheel.parent.mkdir(parents=True, exist_ok=True)
    fake_wheel.write_bytes(b"wheel")

    res = run_self_update(
        restart=True,
        posix_restart=True,
        paths=app_paths,
        detect_fn=lambda **_k: ("pip", ["python", "-m", "pip", "install", "{wheel}"]),
        resolve_fn=lambda: ("99.0.0", "https://example.test/koven_agent-99.0.0-py3-none-any.whl"),
        download_fn=lambda _url, _dest: fake_wheel,
        run_cmd_fn=lambda cmd: (
            ran.append(cmd),
            subprocess.CompletedProcess(cmd, 0, stdout="Successfully installed koven-agent-99.0.0", stderr=""),
        )[1],
        restart_fn=lambda: restarted.append(True),
    )

    assert res["ok"] is True
    assert res["status"] == "restarting"
    assert res["restarting"] is True
    assert res["target_version"] == "99.0.0"
    assert ran == [["python", "-m", "pip", "install", str(fake_wheel)]]
    assert restarted == [True]
    assert (app_paths.logs_dir / "self-update.log").is_file()


def test_run_self_update_errors_and_concurrency_lock(home: Path) -> None:
    app_paths = AppPaths(home)

    with pytest.raises(SelfUpdateError) as src_err:
        run_self_update(paths=app_paths, detect_fn=lambda **_k: ("source", None))
    assert src_err.value.status_code == 400
    assert src_err.value.code == "UPDATE_INSTALL_UNSUPPORTED"

    with pytest.raises(SelfUpdateError) as fail_err:
        run_self_update(
            paths=app_paths,
            detect_fn=lambda **_k: ("pip", ["python", "-m", "pip", "install", "{wheel}"]),
            resolve_fn=lambda: ("99.0.0", "https://example.test/koven_agent-99.0.0-py3-none-any.whl"),
            download_fn=lambda _url, dest: dest / "x.whl",
            run_cmd_fn=lambda cmd: subprocess.CompletedProcess(cmd, 2, stdout="", stderr="permission denied"),
        )
    assert fail_err.value.status_code == 500
    assert fail_err.value.code == "UPDATE_INSTALL_FAILED"
    assert get_self_update_status()["status"] == "failed"

    entered = threading.Event()
    release = threading.Event()

    def slow_resolve() -> tuple[str, str]:
        entered.set()
        release.wait(timeout=5)
        return (__version__, "https://example.test/x.whl")

    worker = threading.Thread(
        target=lambda: run_self_update(
            paths=app_paths,
            detect_fn=lambda **_k: ("pip", ["python", "-m", "pip", "install", "{wheel}"]),
            resolve_fn=slow_resolve,
        )
    )
    worker.start()
    try:
        assert entered.wait(timeout=5)
        with pytest.raises(SelfUpdateError) as lock_err:
            run_self_update(paths=app_paths)
        assert lock_err.value.status_code == 409
        assert lock_err.value.code == "UPDATE_IN_PROGRESS"
    finally:
        release.set()
        worker.join(timeout=5)


def test_resolve_and_download_wheel_via_mock_transport(home: Path) -> None:
    wheel_url = "https://objects.example.test/koven_agent-9.9.9-py3-none-any.whl"

    def handler(request: httpx.Request) -> httpx.Response:
        if "api.github.com" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "tag_name": "v9.9.9",
                    "assets": [
                        {"name": "koven-desktop-9.9.9-win-x64-unpacked.zip", "browser_download_url": "https://objects.example.test/d.zip"},
                        {"name": "koven_agent-9.9.9-py3-none-any.whl", "browser_download_url": wheel_url},
                    ],
                },
            )
        if str(request.url) == wheel_url:
            return httpx.Response(200, content=b"PK\x03\x04wheel-payload")
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        ver, url = resolve_latest_wheel(client=client, repo="demo/koven")
        assert ver == "9.9.9"
        assert url == wheel_url
        saved = download_wheel(url, home / "updates", client=client)
        assert saved.is_file()
        assert saved.read_bytes() == b"PK\x03\x04wheel-payload"
        assert list((home / "updates").glob("*.part")) == []


def test_self_update_api_endpoints(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        updates_api,
        "run_self_update",
        lambda *, force=False, restart=True: {
            "ok": True,
            "status": "restarting",
            "current_version": __version__,
            "target_version": "9.9.9",
            "install_kind": "pip",
            "restarting": bool(restart),
            "message": "updated",
        },
    )

    handshake.set_handshake_token(TOKEN)
    try:
        with TestClient(create_app()) as client:
            unauth = client.post("/api/v1/updates/self-update", json={})
            assert unauth.status_code == 401

            st = client.get("/api/v1/updates/self-update/status", headers=AUTH)
            assert st.status_code == 200
            assert st.json()["status"] == "idle"

            res = client.post("/api/v1/updates/self-update", json={"force": True, "restart": True}, headers=AUTH)
            assert res.status_code == 200
            assert res.json()["status"] == "restarting"

            def fail_update(**_k: object) -> dict[str, object]:
                raise SelfUpdateError(409, "UPDATE_IN_PROGRESS", "busy")

            monkeypatch.setattr(updates_api, "run_self_update", fail_update)
            conflict = client.post("/api/v1/updates/self-update", json={}, headers=AUTH)
            assert conflict.status_code == 409
            assert conflict.json()["detail"]["code"] == "UPDATE_IN_PROGRESS"
    finally:
        handshake.clear_handshake_token()
