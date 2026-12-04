"""家目录播种（``storage/layout.py``）与 ``config.yaml`` 回归测试。

覆盖三件事：

1. ``ensure_layout`` 幂等：第二次调用必须返回空列表，不重复建目录/写文件；
2. 绝不覆盖：用户改过的 ``AGENTS.md`` / ``config.yaml`` 是权威，播种只补缺失；
3. 模板可用：``config.yaml`` 模板必须能被 ``storage/app_config.py`` 解析成
   ``AppConfig``，且与代码内 ``DEFAULT_CONFIG`` 保持一致（防止两边漂移）。

全部用 ``tmp_path`` 隔离，不接触真实数据根。
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from dev_swarm.storage import app_config
from dev_swarm.storage.layout import (
    AGENTS_TEMPLATE,
    CONFIG_YAML_TEMPLATE,
    LAYOUT_DIRS,
    SEED_FILES,
    _LEGACY_COMMENTED_CONFIG_YAML_TEMPLATE,
    ensure_layout,
    refresh_legacy_defaults,
    seed_files,
)
from dev_swarm.storage.paths import AppPaths


def _paths(root: Path) -> AppPaths:
    """按真实用法构造路径对象（构造时即建好 MANAGED_DIRS）。"""

    return AppPaths(root)


def test_ensure_layout_creates_dirs_and_seed_files(tmp_path: Path) -> None:
    """首次启动：目录补齐 + 四个种子文件落盘，返回值可直接看出新建了什么。"""

    paths = _paths(tmp_path)
    created = ensure_layout(paths)

    # 目录项带 "/" 后缀，文件项就是相对路径。
    assert "memories/" in created
    assert "skills/examples/" in created
    assert "workspaces/" in created
    assert "sessions/" in created
    for relative in ("AGENTS.md", "memories/MEMORY.md", "memories/USER.md", "config.yaml"):
        assert relative in created

    # 返回值必须与实际磁盘一致：写什么就有什么。
    for relative in created:
        target = paths.root / relative.rstrip("/")
        assert target.exists(), f"{relative} 在返回值里但磁盘上不存在"

    for relative in LAYOUT_DIRS:
        assert (paths.root / relative).is_dir()
    for relative, text in SEED_FILES.items():
        assert (paths.root / relative).read_text(encoding="utf-8") == text

    # AppPaths 已建过 logs/，播种不该重复报告。
    assert "logs/" not in created


def test_ensure_layout_is_idempotent(tmp_path: Path) -> None:
    """第二次调用必须返回空列表，且不改变已有文件的字节内容。"""

    paths = _paths(tmp_path)
    first = ensure_layout(paths)
    assert first, "首次调用应该建出东西，否则用例本身失效"

    before = {
        relative: (paths.root / relative).read_text(encoding="utf-8")
        for relative in SEED_FILES
    }
    second = ensure_layout(paths)

    assert second == []
    after = {
        relative: (paths.root / relative).read_text(encoding="utf-8")
        for relative in SEED_FILES
    }
    assert after == before
    assert ensure_layout(paths) == []  # 第三次仍然空


def test_ensure_layout_never_overwrites_user_files(tmp_path: Path) -> None:
    """已存在的文件是用户资产：不覆盖、不报告为新建，缺失的照常补。"""

    paths = _paths(tmp_path)
    agents = paths.root / "AGENTS.md"
    agents.write_text("# 我自己的规则\n\n- 只改这个文件\n", encoding="utf-8")
    config = paths.root / "config.yaml"
    config.write_text("_config_version: 1\nagent:\n  max_turns: 7\n", encoding="utf-8")

    created = ensure_layout(paths)

    assert "AGENTS.md" not in created
    assert "config.yaml" not in created
    assert "memories/MEMORY.md" in created  # 缺失的仍然补上
    assert agents.read_text(encoding="utf-8") == "# 我自己的规则\n\n- 只改这个文件\n"
    assert config.read_text(encoding="utf-8") == "_config_version: 1\nagent:\n  max_turns: 7\n"

    # 用户配置仍然能解析（模板只是模板，不阻断读取）。
    loaded = app_config.load_config(paths, env={})
    assert loaded.agent.max_turns == 7


def test_ensure_layout_accepts_plain_path_and_str(tmp_path: Path) -> None:
    """``ensure_layout`` 的入参兼容 ``AppPaths`` / ``Path`` / ``str``。"""

    created = ensure_layout(str(tmp_path / "home-str"))
    assert "config.yaml" in created
    assert (tmp_path / "home-str" / "config.yaml").is_file()

    created2 = ensure_layout(tmp_path / "home-path")
    assert "config.yaml" in created2
    assert (tmp_path / "home-path" / "AGENTS.md").is_file()


def test_config_template_parses_into_app_config(tmp_path: Path) -> None:
    """播种出来的 ``config.yaml`` 必须能被 app_config 解析成完整 ``AppConfig``。"""

    paths = _paths(tmp_path)
    ensure_layout(paths)

    # ``env={}`` 显式屏蔽外部 DEV_SWARM__* 变量，避免宿主环境影响断言。
    config = app_config.load_config(paths, env={})

    assert isinstance(config, app_config.AppConfig)
    assert config.config_version == 1
    assert config.model.provider == "xiaomi"
    assert config.model.model == "mimo-v2.6-flash"
    assert config.agent.max_turns == 30
    assert config.agent.allow_writes is True
    assert config.memory.memory_char_limit == 8000
    assert config.web.search.primary == "firecrawl"
    assert config.web.search.order == list(app_config.SEARCH_SOURCES)
    assert config.gateway.port == 8765
    assert config.approvals.destructive_commands == "ask"
    assert config.tools.computer_use is False


def test_config_template_matches_code_defaults(tmp_path: Path) -> None:
    """模板与 ``DEFAULT_CONFIG`` 必须逐键一致，防止两边各自漂移。"""

    paths = _paths(tmp_path)
    ensure_layout(paths)

    raw = app_config.load_raw_config(paths)
    assert raw == app_config.DEFAULT_CONFIG

    # 模板里不该出现任何密钥；密钥只走 .env。
    assert "API_KEY" not in CONFIG_YAML_TEMPLATE
    assert "sk-" not in CONFIG_YAML_TEMPLATE


def test_config_template_has_no_comments() -> None:
    """用户机器上的默认 ``config.yaml`` 不许带 ``#`` 注释（含行尾），只留键值。"""

    assert "#" not in CONFIG_YAML_TEMPLATE
    assert not CONFIG_YAML_TEMPLATE.startswith("\n")
    assert CONFIG_YAML_TEMPLATE.startswith("_config_version: 1\n")


def test_legacy_commented_config_is_upgraded(tmp_path: Path) -> None:
    """带注释的旧模板（用户没改过）升级时换成无注释版本，且只换这一份。"""

    paths = _paths(tmp_path)
    (paths.root / "config.yaml").write_text(
        _LEGACY_COMMENTED_CONFIG_YAML_TEMPLATE, encoding="utf-8", newline="\n"
    )
    edited = paths.root / "AGENTS.md"
    edited.write_text("# 我自己写的规矩\n", encoding="utf-8")

    refreshed = refresh_legacy_defaults(paths)

    assert refreshed == ["config.yaml"]
    text = (paths.root / "config.yaml").read_text(encoding="utf-8")
    assert "#" not in text
    assert text == CONFIG_YAML_TEMPLATE
    assert edited.read_text(encoding="utf-8") == "# 我自己写的规矩\n"


def test_config_template_roundtrips_through_dump(tmp_path: Path) -> None:
    """解析 → 重新渲染 → 再解析，语义等价（``koven config set`` 依赖这条）。"""

    paths = _paths(tmp_path)
    ensure_layout(paths)

    raw = app_config.load_raw_config(paths)
    rendered = app_config.dump_config_text(raw)
    reparsed = app_config.parse_config_text(rendered)
    assert reparsed == raw


def test_seed_files_returns_copy() -> None:
    """``seed_files()`` 返回副本：调用方改返回值不能污染模块状态。"""

    snapshot = seed_files()
    assert snapshot["AGENTS.md"] == AGENTS_TEMPLATE
    snapshot["AGENTS.md"] = "tampered"
    snapshot["新增.md"] = "x"
    assert seed_files()["AGENTS.md"] == AGENTS_TEMPLATE
    assert "新增.md" not in seed_files()


@pytest.mark.parametrize("relative", sorted(SEED_FILES))
def test_seed_files_are_non_empty_utf8(relative: str) -> None:
    """模板文件必须是可读 UTF-8 且有正文（空文件等于没播种）。"""

    text = SEED_FILES[relative]
    assert isinstance(text, str)
    assert text.strip()
    assert not text.startswith("\ufeff")  # 不带 BOM，编辑器/解析器都不吃它
    assert os.linesep not in text.replace("\n", "")  # 统一 LF
