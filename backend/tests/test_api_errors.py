"""未处理异常的落盘与可读 detail（真机 2026-12-05 的 ``Internal Server Error``）。

事故：开发模式发一条对话，UI 只显示 `Internal Server Error`；引擎正常运行时 stderr
不落盘、崩溃日志只覆盖进程退出，导致**没有证据可查**。这里钉住两件事：

1. 未处理异常写 ``<home>/logs/engine.log``（method + path + traceback），且不写请求体；
2. 返回给 UI 的 500 带 ``detail.code=INTERNAL`` 与日志路径，不再是光秃秃一句话。
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from koven.api import app as app_module


class _StubURL:
    path = "/api/v1/turns"
    query = "session=sess-1"


class _StubRequest:
    method = "POST"
    url = _StubURL()


def test_unhandled_error_writes_engine_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KOVEN_HOME", str(tmp_path))
    monkeypatch.delenv("DEV_SWARM_HOME", raising=False)

    try:
        raise RuntimeError("kaboom")
    except RuntimeError as exc:
        log = app_module._record_engine_error(_StubRequest(), exc)

    assert log == tmp_path / "logs" / "engine.log"
    text = log.read_text(encoding="utf-8")
    assert "POST /api/v1/turns" in text
    assert "RuntimeError: kaboom" in text
    assert "Traceback" in text


def test_engine_log_never_starts_with_secret_markers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """只记 method/path/query + traceback，不记请求体与头部。"""

    monkeypatch.setenv("KOVEN_HOME", str(tmp_path))
    app_module._record_engine_error(_StubRequest(), ValueError("bad input"))

    text = (tmp_path / "logs" / "engine.log").read_text(encoding="utf-8")
    assert "Authorization" not in text
    assert "Bearer" not in text


def test_unhandled_handler_returns_detail_with_log_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """异常处理器返回的 500 必须带 detail.code 与日志路径。"""

    monkeypatch.setenv("KOVEN_HOME", str(tmp_path))
    app = app_module.create_app()
    handler = app.exception_handlers[Exception]

    import asyncio

    response = asyncio.run(handler(_StubRequest(), RuntimeError("kaboom")))

    assert response.status_code == 500
    payload = response.body.decode("utf-8")
    assert "INTERNAL" in payload
    assert "engine.log" in payload
