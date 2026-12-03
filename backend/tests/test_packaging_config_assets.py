"""打包资产回归：``config/`` 必须随 sidecar 一起打进去。

2026-12-03 真机装完即复现：设置页三个接口全 500/400，报
``PRESET_CATALOG_INVALID ... provider_presets.json No such file``——
因为 ``build_runtime.py`` 的 ``DATA_FILES`` 只有角色技能与 skill，没有 ``config/``。

这条测试直接钉住「打包清单里必须有 config」，不依赖真的跑一次 PyInstaller。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
BUILD_RUNTIME = REPO_ROOT / "scripts" / "build_runtime.py"


def _load_build_runtime():
    spec = importlib.util.spec_from_file_location("build_runtime_under_test", BUILD_RUNTIME)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # dataclass(slots=True) 需要模块先注册进 sys.modules，否则 exec 时找不到 __dict__
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_sidecar_bundle_includes_config_directory() -> None:
    module = _load_build_runtime()
    destinations = {destination for _, destination in module.EXTRA_DATA_DIRS}
    assert "config" in destinations, (
        "打包清单缺少 config/：装完设置页会 500（预设表与密钥目录取不到）"
    )

    sources = {destination: Path(source) for source, destination in module.EXTRA_DATA_DIRS}
    config_dir = sources["config"]
    for filename in ("provider_presets.json", "secrets_catalog.json", "mcp_catalog.json"):
        assert (config_dir / filename).is_file(), f"config/{filename} 不存在，打包会缺件"


def test_artifact_selfcheck_rejects_missing_config() -> None:
    module = _load_build_runtime()
    checked = [relative for relative in module.REQUIRED_BUNDLED_ASSETS]
    assert "config/provider_presets.json" in checked
    assert "config/secrets_catalog.json" in checked
