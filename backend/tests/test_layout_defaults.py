"""家目录默认文件：只写「怎么用」，旧模板升级时不动用户改过的内容。"""

from __future__ import annotations

from pathlib import Path

from dev_swarm.storage import layout


def _home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    return home


def test_seeded_files_are_user_facing(tmp_path: Path) -> None:
    home = _home(tmp_path)
    layout.ensure_layout(home)

    agents = (home / "AGENTS.md").read_text(encoding="utf-8")
    config = (home / "config.yaml").read_text(encoding="utf-8")

    # 面向用户的默认文件不出现仓库路径、内部文件名、开发期决策。
    for banned in ("backend/dev_swarm", "backend/tests", "provider_presets.json", "用户要求"):
        assert banned not in agents, banned
        assert banned not in config, banned
    assert "怎么说话" in agents
    # 2026-12-04：config.yaml 模板只留键值，不许带任何 # 注释。
    assert "#" not in config
    assert "max_turns: 30" in config


def test_legacy_defaults_are_refreshed(tmp_path: Path) -> None:
    home = _home(tmp_path)
    home.mkdir(exist_ok=True)
    (home / "AGENTS.md").write_text(layout._LEGACY_AGENTS_TEMPLATE, encoding="utf-8")
    (home / "config.yaml").write_text(layout._LEGACY_COMMENTED_CONFIG_YAML_TEMPLATE, encoding="utf-8")

    refreshed = layout.refresh_legacy_defaults(home)

    assert sorted(refreshed) == ["AGENTS.md", "config.yaml"]
    assert "backend/dev_swarm" not in (home / "AGENTS.md").read_text(encoding="utf-8")
    assert "用户要求" not in (home / "config.yaml").read_text(encoding="utf-8")


def test_user_edited_files_are_never_touched(tmp_path: Path) -> None:
    home = _home(tmp_path)
    home.mkdir(exist_ok=True)
    edited = layout._LEGACY_COMMENTED_CONFIG_YAML_TEMPLATE.replace("max_turns: 30", "max_turns: 12")
    (home / "config.yaml").write_text(edited, encoding="utf-8")

    refreshed = layout.refresh_legacy_defaults(home)

    assert refreshed == []
    assert "max_turns: 12" in (home / "config.yaml").read_text(encoding="utf-8")
