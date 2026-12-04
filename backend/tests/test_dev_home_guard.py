"""开发/发布隔离守卫（docs/DEV-VS-RELEASE.md §2）。

判定必须**只**拦这一种组合：当前目录在仓库内 + 未设 ``DEV_SWARM_HOME`` +
目标是安装版家目录（``%LOCALAPPDATA%\\Koven``）。任一条件不满足都必须放行；
``DEV_SWARM_ALLOW_SHARED_HOME=1`` 只警告不退出（CI / 打包验证的逃生阀）。

``cli`` 与 ``server_main`` 各有一份实现（两个进程入口不能互相 import：会拖入
对方的整条依赖链），所以同一组用例对两个模块参数化跑，防止两边判定漂移。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from dev_swarm import cli, server_main

MODULES = [pytest.param(cli, id="cli"), pytest.param(server_main, id="server_main")]


@pytest.fixture()
def install_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """把安装家目录指到临时目录，绝不碰真实的 ``%LOCALAPPDATA%\\Koven``。"""

    monkeypatch.delenv("DEV_SWARM_HOME", raising=False)
    monkeypatch.delenv("DEV_SWARM_ALLOW_SHARED_HOME", raising=False)
    local = tmp_path / "LocalAppData"
    local.mkdir()
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    # 平台兜底分支也要钉死：LOCALAPPDATA 已设，但防止别的用例残留 XDG 影响。
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    return local / "Koven"


@pytest.fixture()
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """最小仓库骨架（两个标记目录），并把 cwd 切进去。"""

    root = tmp_path / "repo"
    (root / "backend" / "dev_swarm").mkdir(parents=True)
    (root / "apps" / "desktop").mkdir(parents=True)
    monkeypatch.chdir(root)
    return root


# ---------------------------------------------------------------------------
# 判定：四种组合
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("module", MODULES)
def test_repo_cwd_without_dev_home_is_a_conflict(module, repo: Path, install_home: Path) -> None:
    conflict = module.shared_home_conflict()

    assert conflict == (repo.resolve(), install_home)


@pytest.mark.parametrize("module", MODULES)
def test_repo_subdir_still_counts_as_inside_repo(
    module, repo: Path, install_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 开发态真实 cwd 是 <repo>/backend（桌面壳就是这么派生子进程的）。
    monkeypatch.chdir(repo / "backend")

    conflict = module.shared_home_conflict()

    assert conflict == (repo.resolve(), install_home)


@pytest.mark.parametrize("module", MODULES)
def test_dev_swarm_home_set_is_allowed(
    module, repo: Path, install_home: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    dev_home = tmp_path / "dev-home"
    monkeypatch.setenv("DEV_SWARM_HOME", str(dev_home))

    assert module.shared_home_conflict() is None


@pytest.mark.parametrize("module", MODULES)
def test_cwd_outside_repo_is_allowed(
    module, tmp_path: Path, install_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)

    assert module.shared_home_conflict() is None


@pytest.mark.parametrize("module", MODULES)
def test_repo_without_one_marker_is_not_a_repo(
    module, tmp_path: Path, install_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 只有 backend/dev_swarm、没有 apps/desktop：不算本仓库，放行。
    partial = tmp_path / "partial"
    (partial / "backend" / "dev_swarm").mkdir(parents=True)
    monkeypatch.chdir(partial)

    assert module.shared_home_conflict() is None


# ---------------------------------------------------------------------------
# 执行：拦 / 警告放行
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("module", MODULES)
def test_guard_blocks_with_exit_2_and_actionable_message(
    module, repo: Path, install_home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = module.enforce_shared_home_guard()

    captured = capsys.readouterr()
    assert code == 2
    assert "DEV_SWARM_HOME" in captured.err
    assert "DEV_SWARM_ALLOW_SHARED_HOME" in captured.err
    assert str(install_home) in captured.err
    assert str(repo.resolve()) in captured.err
    assert "dev-home" in captured.err  # 给出可直接复制的 <repo>/.tmp/dev-home
    assert not install_home.exists()  # 拦在写家目录之前


@pytest.mark.parametrize("module", MODULES)
def test_guard_warns_and_allows_when_allow_env_set(
    module,
    repo: Path,
    install_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("DEV_SWARM_ALLOW_SHARED_HOME", "1")

    code = module.enforce_shared_home_guard()

    captured = capsys.readouterr()
    assert code is None  # 放行（只警告）
    assert "警告" in captured.err
    assert "DEV_SWARM_ALLOW_SHARED_HOME" in captured.err
    assert str(install_home) in captured.err


def test_cli_explicit_home_is_not_the_install_home(
    repo: Path, install_home: Path, tmp_path: Path
) -> None:
    # 命令显式带 --home 时目标不是安装家目录，守卫必须放行。
    assert cli.enforce_shared_home_guard(explicit_home=str(tmp_path / "explicit")) is None


# ---------------------------------------------------------------------------
# 真实入口：serve / doctor / setup 与 sidecar 主入口
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("command", ["serve", "doctor", "setup"])
def test_cli_main_blocks_guarded_commands_before_touching_home(
    command: str, repo: Path, install_home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = cli.main([command])

    captured = capsys.readouterr()
    assert code == 2
    assert "DEV_SWARM_HOME" in captured.err
    assert not install_home.exists(), "守卫必须先于播种/建目录执行"
    assert not (repo / ".tmp").exists()


def test_cli_main_serve_stdio_handshake_is_guarded(
    repo: Path, install_home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = cli.main(["serve", "--stdio-handshake"])

    captured = capsys.readouterr()
    assert code == 2
    assert "DEV_SWARM_HOME" in captured.err
    assert not install_home.exists()


def test_server_main_entry_is_guarded(
    repo: Path, install_home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = server_main.main([])

    captured = capsys.readouterr()
    assert code == 2
    assert "DEV_SWARM_HOME" in captured.err
    assert not install_home.exists()


def test_server_main_stdio_entry_is_guarded(
    repo: Path, install_home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = server_main.run_stdio_handshake()

    captured = capsys.readouterr()
    assert code == 2
    assert "DEV_SWARM_HOME" in captured.err
    assert not install_home.exists()
