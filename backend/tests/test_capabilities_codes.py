"""内置能力降级码（前端 i18n 契约）的定向测试。

为什么单独锁这几个码：它们是后端与渲染层之间的**跨语言契约** —— 前端按
``code`` 查文案，改码等于把英文界面打回中文 ``reason``。这些用例只覆盖
``capabilities.py`` 的探测分支，不启动任何进程、不碰真实浏览器。
"""

from __future__ import annotations

import types
from pathlib import Path

import pytest

from dev_swarm.api import capabilities as caps


def _patch_browser(monkeypatch: pytest.MonkeyPatch, *, playwright: bool, browser: str) -> None:
    monkeypatch.setattr(caps, "_module_available", lambda name: playwright if name == "playwright" else False)
    monkeypatch.setattr(caps, "_find_playwright_browser", lambda: browser)
    monkeypatch.setattr(caps, "_find_system_browser", lambda: "")


def test_browser_reports_both_codes_when_playwright_and_binary_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_browser(monkeypatch, playwright=False, browser="")

    result = caps._probe_browser()

    assert result["available"] is False
    assert result["degraded"] is True
    assert result["code"] == caps.CODE_PLAYWRIGHT_MISSING
    # codes 保留全部命中，前端才能两条都本地化。
    assert result["codes"] == [caps.CODE_PLAYWRIGHT_MISSING, caps.CODE_BROWSER_BINARY_MISSING]
    # reason 原文必须保留（旧前端与未知码的回退来源）。
    assert result["reason"] == "playwright 模块不可导入；未检测到 chromium / chrome / msedge 可执行文件"


def test_browser_reports_binary_missing_only(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_browser(monkeypatch, playwright=True, browser="")

    result = caps._probe_browser()

    assert result["code"] == caps.CODE_BROWSER_BINARY_MISSING
    assert result["codes"] == [caps.CODE_BROWSER_BINARY_MISSING]
    assert result["reason"] == "未检测到 chromium / chrome / msedge 可执行文件"


def test_browser_healthy_has_no_code(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_browser(monkeypatch, playwright=True, browser="C:/browsers/chrome.exe")

    result = caps._probe_browser()

    assert result == {"available": True, "degraded": False, "code": "", "codes": [], "reason": ""}


def _isolate_browser_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """把数据根与 Playwright 默认缓存全指到 tmp，避免读到开发机上的真实浏览器。"""
    home = tmp_path / "home"
    monkeypatch.setenv("DEV_SWARM_HOME", str(home))
    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local-app-data"))
    monkeypatch.setenv("HOME", str(tmp_path / "user"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "user"))
    return home


def test_browser_roots_include_app_managed_runtime(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    home = _isolate_browser_home(monkeypatch, tmp_path)

    assert home / "runtime" / "browser" in caps._playwright_browsers_root()


def test_find_playwright_browser_reads_app_managed_runtime(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    home = _isolate_browser_home(monkeypatch, tmp_path)
    executable = home / "runtime" / "browser" / "chromium-1255" / "chrome-win64" / "chrome.exe"
    executable.parent.mkdir(parents=True)
    executable.write_bytes(b"")

    assert caps._find_playwright_browser() == str(executable)


def test_find_playwright_browser_reads_headless_shell_layout(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    home = _isolate_browser_home(monkeypatch, tmp_path)
    executable = (
        home
        / "runtime"
        / "browser"
        / "chromium_headless_shell-1255"
        / "chrome-headless-shell-win64"
        / "chrome-headless-shell.exe"
    )
    executable.parent.mkdir(parents=True)
    executable.write_bytes(b"")

    assert caps._find_playwright_browser() == str(executable)


def test_probe_browser_available_from_app_managed_runtime(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    home = _isolate_browser_home(monkeypatch, tmp_path)
    executable = home / "runtime" / "browser" / "chromium-1255" / "chrome-win64" / "chrome.exe"
    executable.parent.mkdir(parents=True)
    executable.write_bytes(b"")
    monkeypatch.setattr(caps, "_module_available", lambda name: name == "playwright")
    monkeypatch.setattr(caps, "_find_system_browser", lambda: "")

    result = caps._probe_browser()

    assert result == {"available": True, "degraded": False, "code": "", "codes": [], "reason": ""}


def test_computer_use_platform_unsupported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(caps, "sys", types.SimpleNamespace(platform="linux"))
    monkeypatch.setattr(caps, "_module_available", lambda name: False)
    monkeypatch.setattr(caps.shutil, "which", lambda name: "")

    result = caps._probe_computer_use()

    assert result["code"] == caps.CODE_PLATFORM_UNSUPPORTED
    assert result["codes"] == [caps.CODE_PLATFORM_UNSUPPORTED]
    assert result["reason"] == "电脑操控仅支持 Windows（当前平台无 UI Automation）"


def test_computer_use_backend_missing_on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(caps, "sys", types.SimpleNamespace(platform="win32"))
    monkeypatch.setattr(caps, "_module_available", lambda name: False)
    monkeypatch.setattr(caps.shutil, "which", lambda name: "")

    result = caps._probe_computer_use()

    assert result["code"] == caps.CODE_COMPUTER_USE_BACKEND_MISSING
    assert result["codes"] == [caps.CODE_COMPUTER_USE_BACKEND_MISSING]


def test_probe_exception_degrades_with_probe_failed_code(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom() -> dict[str, object]:
        raise RuntimeError("探测炸了")

    monkeypatch.setitem(caps._BUILTIN_PROBES, "browser", boom)

    items = {item["id"]: item for item in caps._builtin_payload()}

    assert items["browser"]["available"] is False
    assert items["browser"]["code"] == caps.CODE_PROBE_FAILED
    assert items["browser"]["codes"] == [caps.CODE_PROBE_FAILED]
    assert items["browser"]["reason"] == "能力探测失败：探测炸了"


def test_non_probed_capability_has_empty_code() -> None:
    items = {item["id"]: item for item in caps._builtin_payload()}

    assert items["files"]["code"] == ""
    assert items["files"]["codes"] == []
