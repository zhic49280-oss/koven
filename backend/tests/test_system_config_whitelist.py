"""可写白名单与四个新增键：类型/范围/列表校验。

背景（真机 2026-12-05）：设置页加了 `browser.engine` / `web.extract.char_limit` /
`tools.disabled` / `plugins.enabled` 四行，但后端 `WHITELIST` 没同步 → PUT 直接 400
`KEY_NOT_WRITABLE`。这条测试把「UI 能改的键必须在白名单里」钉死。
"""

from __future__ import annotations

import pytest

from koven.api.system_config import WHITELIST, _validate_value


def _errors(key: str, value: object) -> list[dict[str, str]]:
    return _validate_value(key, WHITELIST[key], value)


@pytest.mark.parametrize(
    "key",
    ("browser.engine", "web.extract.char_limit", "tools.disabled", "plugins.enabled"),
)
def test_ui_keys_are_writable(key: str) -> None:
    assert key in WHITELIST, f"{key} 出现在设置页但不在可写白名单"


@pytest.mark.parametrize("value", ["auto", "chromium", "chrome", "msedge"])
def test_browser_engine_accepts_four_values(value: str) -> None:
    assert _errors("browser.engine", value) == []


def test_browser_engine_rejects_old_framework_name() -> None:
    """`playwright` 是旧值：config 读取端会归为 auto，但 UI 不允许再写它进去。"""

    assert _errors("browser.engine", "playwright")


@pytest.mark.parametrize("value", (2000, 15000, 500000))
def test_char_limit_accepts_range(value: int) -> None:
    assert _errors("web.extract.char_limit", value) == []


@pytest.mark.parametrize("value", (1999, 500001, "15000", True))
def test_char_limit_rejects_out_of_range_or_wrong_type(value: object) -> None:
    assert _errors("web.extract.char_limit", value)


def test_list_keys_accept_string_arrays() -> None:
    assert _errors("tools.disabled", ["web_search", "web_extract"]) == []
    assert _errors("plugins.enabled", []) == []


@pytest.mark.parametrize("value", ("web_search", ["web_search", 1], [""], ["a" * 101], ["x"] * 201))
def test_list_keys_reject_dirty_values(value: object) -> None:
    assert _errors("tools.disabled", value)
