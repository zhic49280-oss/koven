"""启动链接线：``config.yaml`` / ``.env`` 真的进入引擎（Koven 配置生效卡片）。

覆盖：

1. ``load_env`` 只注入白名单键、不覆盖已有环境变量、空值跳过、只返回键名；
2. ``bootstrap`` 按「家目录 → .env → 迁移 → AppConfig」装配，并让
   ``model.provider/model.model`` / ``agent.*`` / ``web.search.primary`` 生效；
3. ``config.yaml`` 语法错抛 :class:`ConfigError`（唯一拒绝启动的情形），
   校验错回退默认值并给出可读原因；
4. ``SwarmService`` 接受注入的 ``AppConfig``（缺省自己 ``load_config``）：
   路由优先配置里的 provider、轮次取 ``agent.max_turns``、写工具被只读过滤器挡掉；
5. ``koven config get`` 零副作用、``set/get`` 走同一份点路径文件；
6. ``koven doctor`` 报告 ``config.yaml`` 能否解析与关键字段；``server_main``
   的启动装配函数在语法错时返回 None（入口据此 exit 5）。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dev_swarm import cli, server_main
from dev_swarm.api.swarm_service import SwarmService, _ReadOnlyToolExecutor
from dev_swarm.core.db import SwarmDB
from dev_swarm.storage.app_config import AppConfig, ConfigError, write_config
from dev_swarm.storage.bootstrap import bootstrap, inspect_config, load_env
from dev_swarm.storage.paths import AppPaths
from dev_swarm.tools import builtin_tools, swarm_tools
from dev_swarm.tools.base import ComposedExecutor

CUSTOM_CONFIG = """\
_config_version: 1
model:
  provider: deepseek
  model: deepseek-v4
agent:
  max_turns: 7
  allow_writes: false
web:
  search:
    primary: tavily
    order: [tavily, firecrawl, builtin]
"""


@pytest.fixture()
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    target = tmp_path / "home"
    monkeypatch.setenv("DEV_SWARM_HOME", str(target))
    # 清掉可能污染白名单行为的真实环境变量（测试机可能真的配了 Key）。
    for key in ("FIRECRAWL_API_KEY", "TAVILY_API_KEY", "NOUS_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    return target


# ---------------------------------------------------------------------------
# .env 注入
# ---------------------------------------------------------------------------


def test_load_env_injects_whitelist_only_and_keeps_existing(home: Path) -> None:
    home.mkdir(parents=True, exist_ok=True)
    (home / ".env").write_text(
        "FIRECRAWL_API_KEY=fc-secret\n"
        "CUSTOM_UNKNOWN=whatever\n"
        "NOUS_API_KEY=\n"
        "TAVILY_API_KEY=from-file\n",
        encoding="utf-8",
    )
    environ = {"TAVILY_API_KEY": "from-real-env"}

    result = load_env(AppPaths(home, create=False), environ=environ)

    assert result["injected"] == ["FIRECRAWL_API_KEY"]
    assert result["kept"] == ["TAVILY_API_KEY"]
    assert result["ignored"] == ["CUSTOM_UNKNOWN"]
    assert result["empty"] == ["NOUS_API_KEY"]
    assert environ["FIRECRAWL_API_KEY"] == "fc-secret"
    # 已有环境变量优先，不被磁盘 .env 覆盖。
    assert environ["TAVILY_API_KEY"] == "from-real-env"
    # 返回值只含键名，绝不带值。
    assert "fc-secret" not in json.dumps(result, ensure_ascii=False)


def test_load_env_missing_file_is_noop_and_creates_nothing(home: Path) -> None:
    environ: dict[str, str] = {}
    result = load_env(AppPaths(home, create=False), environ=environ)
    assert result["injected"] == []
    assert environ == {}
    assert not home.exists()


# ---------------------------------------------------------------------------
# bootstrap：顺序 + 生效字段
# ---------------------------------------------------------------------------


def test_bootstrap_applies_config_and_injects_env(home: Path) -> None:
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yaml").write_text(CUSTOM_CONFIG, encoding="utf-8")
    (home / ".env").write_text("TAVILY_API_KEY=tv-secret\n", encoding="utf-8")

    warnings: list[str] = []
    result = bootstrap(AppPaths(home), warn=warnings.append)

    assert result.config.model.provider == "deepseek"
    assert result.config.model.model == "deepseek-v4"
    assert result.config.agent.max_turns == 7
    assert result.config.agent.allow_writes is False
    assert result.config.web.search.primary == "tavily"
    assert result.env["injected"] == ["TAVILY_API_KEY"]
    # 幂等布局：第二次不再新建任何东西。
    second = bootstrap(AppPaths(home), warn=warnings.append)
    assert second.created == []


def test_bootstrap_syntax_error_raises_but_validation_error_falls_back(home: Path) -> None:
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yaml").write_text("model:\n  provider: [unclosed\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        bootstrap(AppPaths(home), warn=lambda _text: None)

    (home / "config.yaml").write_text(
        "web:\n  search:\n    primary: bing\n",
        encoding="utf-8",
    )
    result = bootstrap(AppPaths(home), warn=lambda _text: None)
    assert result.config_error is not None
    assert "web.search.primary" in result.config_error
    # 回退默认配置，但服务仍能起来（不抛异常）。
    assert result.config.web.search.primary == "firecrawl"


def test_service_applies_web_search_primary_to_default_router(home: Path) -> None:
    """组合根注入 AppConfig 时，``web.search.primary`` 必须排到搜索链第一位。"""

    from dev_swarm.tools import web_tools

    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yaml").write_text(CUSTOM_CONFIG, encoding="utf-8")
    config = bootstrap(AppPaths(home), warn=lambda _text: None).config
    paths = AppPaths(str(home))
    web_tools.set_default_router(None)
    try:
        SwarmService(paths, db=SwarmDB(paths.db_path), gateway=object(), config=config)
        router = web_tools.get_default_router()
        assert router.ordered_sources()[0].id == "tavily"
    finally:
        web_tools.set_default_router(None)


def test_inspect_config_is_read_only(home: Path) -> None:
    assert not home.exists()
    info = inspect_config(AppPaths(home, create=False))
    assert info["ok"] is False and info["exists"] is False
    assert not home.exists()

    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yaml").write_text(CUSTOM_CONFIG, encoding="utf-8")
    info = inspect_config(AppPaths(home, create=False))
    assert info["ok"] is True
    assert info["fields"]["model.provider"] == "deepseek"
    assert info["fields"]["agent.max_turns"] == 7


# ---------------------------------------------------------------------------
# SwarmService：AppConfig 注入点
# ---------------------------------------------------------------------------


def _provider(pid: str, *, enabled: bool = True, model: str = "default-model") -> Any:
    return SimpleNamespace(id=pid, enabled=enabled, default_model=model, models=[model])


class _FakeStore:
    def __init__(self, configs: list[Any]) -> None:
        self._configs = configs

    def configs(self) -> list[Any]:
        return list(self._configs)


def _service(home: Path, config: AppConfig, configs: list[Any]) -> SwarmService:
    paths = AppPaths(str(home))
    return SwarmService(
        paths,
        db=SwarmDB(paths.db_path),
        provider_store=_FakeStore(configs),
        config=config,
    )


def test_service_route_prefers_configured_provider_and_model(home: Path) -> None:
    config = AppConfig.model_validate(
        {"model": {"provider": "deepseek", "model": "deepseek-v4"}}
    )
    service = _service(
        home,
        config,
        [_provider("xiaomi", model="mimo"), _provider("deepseek", model="ds-default")],
    )
    assert service._default_route() == ("deepseek", "deepseek-v4")

    # 配置的 provider 不存在 → 回退第一个启用的，模型不吃错配的 model.model。
    fallback = _service(home, config, [_provider("xiaomi", model="mimo")])
    assert fallback._default_route() == ("xiaomi", "mimo")


def test_service_controller_uses_agent_max_turns(home: Path) -> None:
    config = AppConfig.model_validate({"agent": {"max_turns": 7}})
    paths = AppPaths(str(home))
    service = SwarmService(paths, db=SwarmDB(paths.db_path), gateway=object(), config=config)
    service.orchestrator = lambda: object()  # type: ignore[method-assign]
    service.runtime = lambda: object()  # type: ignore[method-assign]
    service.brain = lambda: object()  # type: ignore[method-assign]

    loop = service.controller()
    assert loop.max_rounds == 7


def test_read_only_executor_hides_and_blocks_write_tools(home: Path) -> None:
    inner = ComposedExecutor([builtin_tools, swarm_tools])
    assert any(getattr(spec, "write", False) for spec in inner.specs)

    readonly = _ReadOnlyToolExecutor(inner)
    assert not any(getattr(spec, "write", False) for spec in readonly.specs)
    assert "write_file" in readonly._write_names

    result = asyncio.run(readonly.execute(SimpleNamespace(extras={}), "write_file", {"path": "a"}))
    assert result.ok is False
    assert result.error_code == "TOOL_FORBIDDEN"


# ---------------------------------------------------------------------------
# CLI：config get/set 与 doctor
# ---------------------------------------------------------------------------


def test_cli_config_get_has_zero_side_effects(home: Path) -> None:
    assert not home.exists()
    code = cli.main(["config", "get", "model.provider", "--home", str(home)])
    assert code == 1
    assert not home.exists()


def test_cli_config_set_get_roundtrip_uses_same_file(home: Path) -> None:
    assert cli.main(["config", "set", "model.model", "demo-model", "--home", str(home)]) == 0
    target = home / "config.yaml"
    assert target.is_file()

    # 用引擎的加载器读同一份文件，确认写进去的真的生效。
    from dev_swarm.storage.app_config import load_config

    assert load_config(AppPaths(home)).model.model == "demo-model"

    assert cli.main(["config", "get", "model.model", "--home", str(home)]) == 0


def test_cli_config_set_rejects_secret_keys(home: Path) -> None:
    assert cli.main(["config", "set", "openai.api_key", "x", "--home", str(home)]) == 2
    assert not (home / "config.yaml").exists()


def test_cli_doctor_reports_config_yaml(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yaml").write_text(CUSTOM_CONFIG, encoding="utf-8")

    assert cli.main(["doctor", "--json", "--home", str(home)]) == 0
    payload = json.loads(capsys.readouterr().out)
    row = next(check for check in payload["checks"] if check["name"] == "config.yaml")
    assert row["status"] == "OK"
    assert "model.provider=deepseek" in row["detail"]
    assert "agent.max_turns=7" in row["detail"]


def test_cli_doctor_reports_broken_config(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yaml").write_text("model: [oops\n", encoding="utf-8")

    assert cli.main(["doctor", "--json", "--home", str(home)]) == 0
    payload = json.loads(capsys.readouterr().out)
    row = next(check for check in payload["checks"] if check["name"] == "config.yaml")
    assert row["status"] == "FAIL"
    assert "解析" in row["detail"] or "缺少" in row["detail"] or "行" in row["detail"]


# ---------------------------------------------------------------------------
# server_main：启动装配
# ---------------------------------------------------------------------------


def test_server_main_bootstrap_returns_none_on_syntax_error(home: Path) -> None:
    home.mkdir(parents=True, exist_ok=True)
    write_config(AppPaths(home), AppConfig())
    (home / "config.yaml").write_text("model:\n\tprovider: x\n", encoding="utf-8")

    assert server_main._bootstrap_runtime() is None
    assert server_main.EXIT_CONFIG_FAILED == 5


def test_server_main_bootstrap_returns_config(home: Path) -> None:
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yaml").write_text(CUSTOM_CONFIG, encoding="utf-8")

    config = server_main._bootstrap_runtime()
    assert config is not None
    assert config.model.provider == "deepseek"
    assert config.agent.max_turns == 7
