"""用户可见配置层：播种 + 路径查询（对齐 Codex/Hermes 的体感）。

2026-12-03 用户实测反馈：装完看不到 skills / mcp / 模型配置，全埋进安装包 ``_internal``。
这里钉住三件事：

1. ``seed_user_config`` 首次把内置 JSON 复制到 ``<home>/config``，**不覆盖**用户改过的文件；
2. ``GET /system/paths`` 返回真实目录，界面据此展示「配置目录」；
3. 加载器优先读用户目录（presets / secrets catalog 都认）。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from dev_swarm.api.app import create_app
from dev_swarm.providers import presets as presets_module
from dev_swarm.secrets import catalog as catalog_module
from dev_swarm.storage.paths import AppPaths
from dev_swarm.storage.seed import SEEDED_FILES, bundled_config_dir, seed_user_config

TOKEN = "a1b2" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture()
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    target = tmp_path / "home"
    monkeypatch.setenv("DEV_SWARM_HOME", str(target))
    from dev_swarm.runtime import handshake

    handshake.set_handshake_token(TOKEN)
    yield target
    handshake.clear_handshake_token()


def test_seed_copies_defaults_without_overwriting(home: Path) -> None:
    paths = AppPaths(str(home))
    first = seed_user_config(paths)
    assert set(first) == set(SEEDED_FILES)
    for name in SEEDED_FILES:
        assert (paths.config_dir / name).is_file()

    # 用户改过的文件不能被内置默认覆盖
    edited = paths.config_dir / "provider_presets.json"
    edited.write_text('{"presets": [], "groups": []}', encoding="utf-8")
    assert seed_user_config(paths) == []
    assert json.loads(edited.read_text(encoding="utf-8"))["presets"] == []


def test_user_config_dir_wins_over_bundled(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    paths = AppPaths(str(home))
    seed_user_config(paths)
    custom = paths.config_dir / "provider_presets.json"
    custom.write_text(
        json.dumps({"groups": [{"id": "cn", "label": "国内"}], "presets": []}, ensure_ascii=False),
        encoding="utf-8",
    )

    assert presets_module.presets_path() == custom
    assert catalog_module.catalog_path() == paths.config_dir / "secrets_catalog.json"
    assert bundled_config_dir().is_dir()


def test_system_paths_endpoint_reports_real_dirs(home: Path) -> None:
    with TestClient(create_app()) as client:
        response = client.get("/api/v1/system/paths", headers=AUTH)

    assert response.status_code == 200, response.text
    body = response.json()
    assert Path(body["config_dir"]).is_dir()
    assert Path(body["skills_dir"]).is_dir()
    assert body["config_dir"] != body["home"]
    assert set(body["seeded"]) <= set(SEEDED_FILES)
