"""``plugins.enabled`` 加载闸门测试（Hermes 对照判决 #4）。

语义（与卡片判决一致）：

* ``config.yaml`` 的 ``plugins.enabled`` 是**加载清单**：非空时只有清单内且
  ``config/plugins.json`` 也启用的插件才真正加载（skills / MCP 两条加载路径）；
* 空/缺失 → 保持原行为（不读这一项的人无感，内置 backend 技能不受影响）；
* 清单里出现未安装的插件名 → warning 一次并忽略，不静默当成已生效。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from koven.core import plugins as plugins_mod
from koven.core.plugins import PluginManager
from koven.storage.paths import AppPaths


@pytest.fixture(autouse=True)
def _reset_warnings():
    plugins_mod._ALLOWLIST_WARNED.clear()
    yield
    plugins_mod._ALLOWLIST_WARNED.clear()


def _write_config(home: Path, text: str) -> None:
    (home / "config.yaml").write_text(text, encoding="utf-8")


def _install(home: Path, plugin_id: str, *, mcp: bool = False) -> None:
    base = home / "plugins" / plugin_id
    (base / "skills").mkdir(parents=True, exist_ok=True)
    (base / "skills" / "SKILL.md").write_text(f"# {plugin_id}\n", encoding="utf-8")
    manifest: dict[str, object] = {
        "id": plugin_id,
        "name": plugin_id.upper(),
        "version": "1.0.0",
    }
    if mcp:
        manifest["mcp"] = [
            {"id": f"{plugin_id}-server", "command": "node", "args": ["index.js"]}
        ]
    (base / "plugin.json").write_text(json.dumps(manifest), encoding="utf-8")


def _set_enabled(home: Path, ids: list[str]) -> None:
    config_dir = home / "config"
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "plugins.json").write_text(
        json.dumps({"version": 1, "enabled": ids}), encoding="utf-8"
    )


def _manager(home: Path) -> PluginManager:
    return PluginManager(AppPaths(home))


def test_allowlist_is_a_load_gate(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    _install(home, "alpha")
    _install(home, "beta")
    _set_enabled(home, ["alpha", "beta"])
    _write_config(home, "plugins:\n  enabled: [alpha]\n")

    manager = _manager(home)

    assert [plugin_id for plugin_id, _ in manager.skills_roots()] == ["alpha"]
    assert [skill_id for skill_id, _ in manager.skill_entries()] == ["plugin/alpha/skills/SKILL"]


def test_empty_allowlist_keeps_current_behaviour(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    _install(home, "alpha")
    _install(home, "beta")
    _set_enabled(home, ["alpha", "beta"])
    _write_config(home, "plugins:\n  enabled: []\n")

    manager = _manager(home)

    assert [plugin_id for plugin_id, _ in manager.skills_roots()] == ["alpha", "beta"]
    assert len(manager.skill_entries()) == 2


def test_missing_config_file_keeps_current_behaviour(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    _install(home, "alpha")
    _set_enabled(home, ["alpha"])

    manager = _manager(home)  # 没有 config.yaml

    assert [plugin_id for plugin_id, _ in manager.skills_roots()] == ["alpha"]


def test_allowlist_cannot_re_enable_disabled_plugin(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    _install(home, "alpha")
    _install(home, "beta")
    _set_enabled(home, ["alpha"])  # plugins.json 只启用了 alpha
    _write_config(home, "plugins:\n  enabled: [alpha, beta]\n")

    manager = _manager(home)

    assert [plugin_id for plugin_id, _ in manager.skills_roots()] == ["alpha"]


def test_mcp_entries_respect_allowlist(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    _install(home, "alpha", mcp=True)
    _install(home, "beta", mcp=True)
    _set_enabled(home, ["alpha", "beta"])
    _write_config(home, "plugins:\n  enabled: [beta]\n")

    entries = _manager(home).mcp_entries()

    assert [item["id"] for item in entries] == ["beta-server"]
    assert all(item["source"] == "plugin:beta" for item in entries)


def test_unknown_allowlist_name_warns_once(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    _install(home, "alpha")
    _set_enabled(home, ["alpha"])
    _write_config(home, "plugins:\n  enabled: [alpha, missing-one]\n")

    with caplog.at_level(logging.WARNING, logger="koven.core.plugins"):
        first = _manager(home).skills_roots()
        second = _manager(home).skills_roots()

    assert [plugin_id for plugin_id, _ in first] == ["alpha"]
    assert [plugin_id for plugin_id, _ in second] == ["alpha"]
    warnings = [item for item in caplog.records if "unknown plugin" in item.getMessage()]
    assert len(warnings) == 1
    assert "missing-one" in caplog.text
