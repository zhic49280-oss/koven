"""打包资产回归：内置只读配置必须跟着 wheel 一起发出去。

背景：2026-12-03 真机装完即复现——设置页三个接口全 500/400，报
``PRESET_CATALOG_INVALID ... provider_presets.json No such file``。

历史：当时桌面壳随包 PyInstaller sidecar，打包脚本 ``scripts/build_runtime.py`` 的
``DATA_FILES`` 只有角色技能与 skill、没有 ``config/``，于是漏件。该脚本已随
「wheel + 桌面 dir/zip」形态删除（2026-12-04）。

现在随包形态是 backend wheel：``backend/pyproject.toml`` 用 hatchling 打包
``dev_swarm`` 整个包，配置走包内副本 ``backend/dev_swarm/config/*.json``；
``dev_swarm/storage/seed.py`` 的 ``bundled_config_dir()`` 在 pip 安装布局下就读它。
仓库根 ``config/*.json`` 是源码态/脚本用的同一份镜像（``fetch_provider_logos.py``、
``verify_mcp_catalog.py``、``check_ui_copy.py`` 都读它）。

所以这里钉两件事，都不依赖真构建 wheel：
1. 包内副本必须在（缺了 pip 装出来的 CLI 就没有预设表/密钥目录）；
2. 两份副本必须逐字节一致（漂移会让「源码跑」和「pip 装跑」行为不同）。
"""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
ROOT_CONFIG = REPO_ROOT / "config"
#: hatchling 默认把包内非 Python 文件打进 wheel，装完就是 dev_swarm/config/。
PACKAGED_CONFIG = REPO_ROOT / "backend" / "dev_swarm" / "config"

CONFIG_FILES = ("provider_presets.json", "secrets_catalog.json", "mcp_catalog.json")


def test_wheel_packaged_config_dir_has_all_files() -> None:
    assert PACKAGED_CONFIG.is_dir(), f"缺少包内配置目录：{PACKAGED_CONFIG}（wheel 会没有配置）"
    for filename in CONFIG_FILES:
        assert (PACKAGED_CONFIG / filename).is_file(), (
            f"包内缺 dev_swarm/config/{filename}：pip 装出来的 CLI 会报配置缺失"
        )


def test_repo_config_mirror_has_all_files() -> None:
    for filename in CONFIG_FILES:
        assert (ROOT_CONFIG / filename).is_file(), f"仓库根缺 config/{filename}"


def test_repo_and_packaged_config_are_identical() -> None:
    for filename in CONFIG_FILES:
        root_raw = (ROOT_CONFIG / filename).read_bytes()
        packaged_raw = (PACKAGED_CONFIG / filename).read_bytes()
        assert root_raw == packaged_raw, (
            f"config/{filename} 与 backend/dev_swarm/config/{filename} 不一致："
            "源码态与 pip 安装态会读到不同的预设/密钥目录，改配置时两份必须同步"
        )
