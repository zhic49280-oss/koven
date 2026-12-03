"""定向测试：旧版数据目录（DevSwarmDesktop）的只读探测与启动提示。

只验证三件事：

1. 旧目录存在且非空 → 提示（有 ``db/swarm.db`` 时措辞加强）；
2. 旧目录不存在 → 完全静默；
3. 新目录已在使用（有 ``db/swarm.db``）→ 不再打扰。

外加两条硬约束：探测绝不移动/删除/新建旧数据，且每进程只提示一次。
本文件不依赖任何真实用户目录：所有路径都在 ``tmp_path`` 下。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from dev_swarm.storage import migration
from dev_swarm.storage.migration import (
    LEGACY_HOME_ENV,
    detect_legacy_home,
    format_legacy_warning,
    reset_legacy_warning_state,
    warn_legacy_home,
)
from dev_swarm.storage.paths import default_home

DB_BYTES = b"SQLite format 3\x00" + b"\x00" * 64


@pytest.fixture(autouse=True)
def _clean_warning_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """每个用例前后清空"每进程一次"标记，并把平台默认目录钉在 tmp_path。

    这台开发机上真的存在 ``%LOCALAPPDATA%\\DevSwarmDesktop``，不隔离的话
    用例会去探测真实用户数据（只读也不该碰）。
    """

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg-not-there"))
    monkeypatch.delenv(LEGACY_HOME_ENV, raising=False)
    reset_legacy_warning_state()
    yield
    reset_legacy_warning_state()


def _make_legacy(base: Path, *, with_db: bool = False, name: str = "DevSwarmDesktop") -> Path:
    """造一个"看起来用过"的旧数据目录。"""

    root = base / name
    (root / "config").mkdir(parents=True)
    (root / "config" / "settings.json").write_text("{}", encoding="utf-8")
    if with_db:
        (root / "db").mkdir()
        (root / "db" / "swarm.db").write_bytes(DB_BYTES)
    return root


def _make_new_root_with_db(base: Path) -> Path:
    root = base / "Koven"
    (root / "db").mkdir(parents=True)
    (root / "db" / "swarm.db").write_bytes(DB_BYTES)
    return root


# ---------------------------------------------------------------------------
# 三种核心场景
# ---------------------------------------------------------------------------


def test_legacy_exists_and_non_empty_warns(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    legacy = _make_legacy(tmp_path)
    new_root = tmp_path / "Koven"

    finding = warn_legacy_home(new_root)

    assert finding is not None
    assert finding.legacy_root == legacy.resolve()
    assert finding.new_root == new_root.resolve()
    assert finding.legacy_has_database is False
    assert finding.missing_legacy_database is False

    err = capsys.readouterr().err
    assert "发现旧版数据目录" in err
    assert str(legacy.resolve()) in err
    assert str(new_root.resolve()) in err
    assert "robocopy" in err
    assert f"{LEGACY_HOME_ENV}=" in err
    # 没有旧库就不该吓唬用户。
    assert "看不到旧的会话" not in err


def test_legacy_missing_is_silent(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert detect_legacy_home(tmp_path / "Koven") is None
    assert warn_legacy_home(tmp_path / "Koven") is None
    assert capsys.readouterr().err == ""


def test_new_root_already_in_use_is_silent(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """新目录已有 db/swarm.db = 用户已经迁移过，旧目录残留不该反复报警。"""

    _make_legacy(tmp_path, with_db=True)
    new_root = _make_new_root_with_db(tmp_path)

    assert detect_legacy_home(new_root) is None
    assert warn_legacy_home(new_root) is None
    assert capsys.readouterr().err == ""


def test_legacy_database_missing_in_new_root_uses_stronger_wording(tmp_path: Path) -> None:
    legacy = _make_legacy(tmp_path, with_db=True)
    new_root = tmp_path / "Koven"

    finding = detect_legacy_home(new_root)
    assert finding is not None and finding.missing_legacy_database is True

    text = format_legacy_warning(finding)
    assert str(legacy.resolve()) in text
    assert "db/swarm.db" in text
    assert "看不到旧的会话" in text
    assert "robocopy" in text


# ---------------------------------------------------------------------------
# KOVEN_LEGACY_HOME：显式指向旧目录（只读引用）
# ---------------------------------------------------------------------------


def test_legacy_home_env_points_to_custom_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 平台默认位置也有一份旧数据，但显式环境变量必须优先且唯一。
    _make_legacy(tmp_path / "localappdata")
    custom = _make_legacy(tmp_path / "custom", with_db=True, name="OldKovenData")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    monkeypatch.setenv(LEGACY_HOME_ENV, str(custom))

    finding = detect_legacy_home(tmp_path / "Koven")

    assert finding is not None
    assert finding.legacy_root == custom.resolve()
    assert str(custom.resolve()) in format_legacy_warning(finding)


def test_legacy_home_env_unset_falls_back_to_platform_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    legacy = _make_legacy(tmp_path / "localappdata")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    monkeypatch.delenv(LEGACY_HOME_ENV, raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg-empty"))

    finding = detect_legacy_home(tmp_path / "Koven")

    assert finding is not None
    assert finding.legacy_root == legacy.resolve()


# ---------------------------------------------------------------------------
# 硬约束：不搬、不删、不写；启动链每进程只提示一次
# ---------------------------------------------------------------------------


def _snapshot(root: Path) -> dict[str, bytes]:
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file()
    }


def test_probe_is_read_only_and_never_touches_legacy(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    legacy = _make_legacy(tmp_path, with_db=True)
    new_root = tmp_path / "Koven"
    before = _snapshot(legacy)

    finding = warn_legacy_home(new_root)
    assert finding is not None

    # 旧目录内容逐字节不变，文件一个不少。
    assert _snapshot(legacy) == before
    # 新目录没有被探测过程创建出来（真正的创建只发生在 AppPaths 里）。
    assert not new_root.exists()
    assert capsys.readouterr().err  # 提示确实打出来了


def test_default_home_warns_once_per_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """启动链（bootstrap）调 warn_legacy_home：每进程只提示一次。

    探测已从 ``paths.default_home`` 移到 ``storage.bootstrap``——``paths`` 只算路径，
    不该反向依赖迁移模块（否则 import 分层会成环）。
    """

    legacy = _make_legacy(tmp_path / "localappdata", with_db=True)
    monkeypatch.delenv("DEV_SWARM_HOME", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    reset_legacy_warning_state()

    home = default_home()
    warn_legacy_home(home)
    warn_legacy_home(home)

    assert home == tmp_path / "localappdata" / "Koven"
    err = capsys.readouterr().err
    assert err.count("发现旧版数据目录") == 1
    assert str(legacy.resolve()) in err
    # 探测本身不创建新根。
    assert not home.exists()


def test_dev_swarm_home_override_suppresses_probe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _make_legacy(tmp_path / "localappdata", with_db=True)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    monkeypatch.setenv("DEV_SWARM_HOME", str(tmp_path / "explicit-home"))

    assert default_home() == tmp_path / "explicit-home"
    assert capsys.readouterr().err == ""


def test_empty_legacy_directory_is_not_reported(tmp_path: Path) -> None:
    """卸载残留的空壳目录不值得提醒。"""

    (tmp_path / "DevSwarmDesktop" / "db").mkdir(parents=True)
    assert detect_legacy_home(tmp_path / "Koven") is None
