"""``storage/app_config.py`` 的真实行为测试：三层合并、校验、点路径、原子写。"""

from __future__ import annotations

import copy

import pytest

from dev_swarm.storage import app_config as ac
from dev_swarm.storage.layout import CONFIG_YAML_TEMPLATE
from dev_swarm.storage.paths import AppPaths


def _home(tmp_path) -> AppPaths:
    return AppPaths(tmp_path / "home")


def test_default_config_matches_model_defaults(tmp_path):
    assert ac.AppConfig().model_dump(by_alias=True) == ac.DEFAULT_CONFIG

    cfg = ac.load_config(_home(tmp_path), env={})
    assert cfg.config_version == 1
    assert cfg.model.provider == "xiaomi"
    assert cfg.model.model == "mimo-v2.6-flash"
    assert cfg.web.search.order == list(ac.SEARCH_SOURCES)
    assert cfg.gateway.port == 8765


def test_three_layer_merge_file_then_env(tmp_path):
    home = _home(tmp_path)
    (home.root / "config.yaml").write_text(
        """\
# 用户配置
model:
  provider: openrouter
web:
  search:
    primary: tavily   # 行尾注释
gateway:
  port: 9000
""",
        encoding="utf-8",
    )

    cfg = ac.load_config(
        home,
        env={
            "DEV_SWARM__WEB__SEARCH__PRIMARY": "firecrawl",
            "DEV_SWARM__AGENT__MAX_TURNS": "7",
            "DEV_SWARM__STREAMING__ENABLED": "false",
            "DEV_SWARM__GATEWAY__HOST": "0.0.0.0",
            "OTHER__IGNORED": "1",
        },
    )

    assert cfg.model.provider == "openrouter"  # config.yaml 覆盖默认
    assert cfg.model.model == "mimo-v2.6-flash"  # 未覆盖的保持默认
    assert cfg.web.search.primary == "firecrawl"  # 环境变量 > config.yaml
    assert cfg.agent.max_turns == 7  # 字符串按默认 int 转型
    assert cfg.streaming.enabled is False
    assert cfg.gateway.port == 9000
    assert cfg.gateway.host == "0.0.0.0"


def test_env_list_values(tmp_path):
    home = _home(tmp_path)
    cfg = ac.load_config(home, env={"DEV_SWARM__WEB__SEARCH__ORDER": "tavily,builtin"})
    assert cfg.web.search.order == ["tavily", "builtin"]

    cfg = ac.load_config(home, env={"DEV_SWARM__WEB__SEARCH__ORDER": '["exa", "browser"]'})
    assert cfg.web.search.order == ["exa", "browser"]


def test_invalid_value_reports_dot_path_and_422(tmp_path):
    home = _home(tmp_path)
    with pytest.raises(ac.ConfigValidationError) as excinfo:
        ac.load_config(home, env={"DEV_SWARM__WEB__SEARCH__PRIMARY": "bing"})

    error = excinfo.value
    assert error.status_code == 422
    assert error.errors[0] == {"path": "web.search.primary", "message": "unknown source: bing"}
    assert error.as_http() == {"errors": error.errors}


def test_invalid_scalar_type_from_yaml(tmp_path):
    home = _home(tmp_path)
    (home.root / "config.yaml").write_text("agent:\n  max_turns: not-a-number\n", encoding="utf-8")
    with pytest.raises(ac.ConfigValidationError) as excinfo:
        ac.load_config(home, env={})
    assert excinfo.value.errors[0]["path"] == "agent.max_turns"


def test_get_set_path_roundtrip_and_errors():
    data: dict = {}
    ac.set_path(data, "web.search.primary", "exa")
    assert data == {"web": {"search": {"primary": "exa"}}}
    assert ac.get_path(data, "web.search.primary") == "exa"
    assert ac.get_path(data, "web.missing", default="fallback") == "fallback"

    with pytest.raises(ac.ConfigPathError):
        ac.get_path(data, "web.missing")
    with pytest.raises(ac.ConfigPathError):
        ac.set_path({"web": "not-a-map"}, "web.search.primary", "exa")
    with pytest.raises(ac.ConfigPathError):
        ac.get_path(data, "web..primary")
    with pytest.raises(ac.ConfigPathError):
        ac.get_path(data, "")


def test_write_config_backs_up_and_is_atomic(tmp_path):
    home = _home(tmp_path)
    target = home.root / "config.yaml"
    target.write_text("old: true\n", encoding="utf-8")

    payload = copy.deepcopy(ac.DEFAULT_CONFIG)
    payload["gateway"]["port"] = 9100
    written = ac.write_config(home, payload)

    assert written == target
    backup = home.root / "config.yaml.bak"
    assert backup.read_text(encoding="utf-8") == "old: true\n"
    assert "old:" not in target.read_text(encoding="utf-8")
    assert not list(home.root.glob("*.tmp"))
    assert not list(home.root.glob(".*.tmp"))

    cfg = ac.load_config(home, env={})
    assert cfg.gateway.port == 9100


def test_write_config_rejects_invalid_without_touching_disk(tmp_path):
    home = _home(tmp_path)
    target = home.root / "config.yaml"
    target.write_text("gateway:\n  port: 9000\n", encoding="utf-8")

    with pytest.raises(ac.ConfigValidationError):
        ac.write_config(home, {"gateway": {"port": 0}})

    assert target.read_text(encoding="utf-8") == "gateway:\n  port: 9000\n"
    assert not (home.root / "config.yaml.bak").exists()


def test_comment_rich_template_loads(tmp_path):
    home = _home(tmp_path)
    (home.root / "config.yaml").write_text(CONFIG_YAML_TEMPLATE, encoding="utf-8")

    raw = ac.load_raw_config(home)
    assert raw["_config_version"] == 1
    assert raw["web"]["search"]["order"] == list(ac.SEARCH_SOURCES)

    cfg = ac.load_config(home, env={})
    assert cfg.browser.engine == "playwright"
    assert cfg.browser.headless is True
    assert cfg.approvals.destructive_commands == "ask"
    assert cfg.tools.disabled == []
    assert cfg.plugins.enabled == []
    assert cfg.memory.memory_char_limit == 8000


def test_invalid_yaml_raises_config_error(tmp_path):
    home = _home(tmp_path)
    (home.root / "config.yaml").write_text("web:\n  search: [unclosed\n", encoding="utf-8")
    with pytest.raises(ac.ConfigError):
        ac.load_raw_config(home)

    (home.root / "config.yaml").write_text("- just\n- a list\n", encoding="utf-8")
    with pytest.raises(ac.ConfigError):
        ac.load_raw_config(home)


def test_dump_parse_roundtrip():
    text = ac.dump_config_text(ac.DEFAULT_CONFIG)
    assert ac.parse_config_text(text) == ac.DEFAULT_CONFIG
    assert "gateway:" in text
    assert "port: 8765" in text
