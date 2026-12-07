"""自带 Node 运行时（``koven setup-node`` / ``koven setup``）的定向测试。

对应三个真实问题：

1. 干净的 Windows 机器没有 Node，npx 型 MCP 装不上、也没有任何提示；
2. ``koven setup`` 每次重跑都重复下载 30MB（必须幂等）；
3. 下载/校验失败不能把**已经能用**的运行时弄坏（替换必须在真校验之后）。

另外锁住 ``child_env()`` 的 PATH 优先级（自带 Node 在系统 Node 之前）与
``/capabilities`` 的三态（未装 / 已装 / 装了但主程序丢了）。
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import tarfile
import zipfile
from pathlib import Path

import pytest

from koven import cli
from koven.api import capabilities as caps
from koven.integrations import mcp_catalog, mcp_client
from koven.storage import node_runtime, toolchain

VERSION = "22.11.0"


# ---------------------------------------------------------------------------
# 夹具 / 假 tarball、zip
# ---------------------------------------------------------------------------


@pytest.fixture()
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """隔离数据根，既不碰真实 %LOCALAPPDATA% 也不碰仓库 .tmp。"""

    target = tmp_path / "koven-home"
    monkeypatch.setenv("KOVEN_HOME", str(target))
    return target


def _make_node_zip(tmp_path: Path, *, version: str = VERSION, tag: str = "win-x64") -> Path:
    """造一个「官方布局」的假 zip：一层 node-vX-<tag>/ 包着 node.exe 与 npx.cmd。"""

    archive = tmp_path / f"node-v{version}-{tag}.zip"
    root = f"node-v{version}-{tag}"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr(f"{root}/node.exe", f"MZ fake node {version}")
        bundle.writestr(f"{root}/npx.cmd", "@echo off\r\n")
        bundle.writestr(f"{root}/npm.cmd", "@echo off\r\n")
    return archive


def _make_node_tarball(tmp_path: Path, *, version: str = VERSION, tag: str = "linux-x64") -> Path:
    """造官方布局的 tar.gz：bin/<node> + bin/npm（符号链接 → lib/.../npm-cli.js）。

    主程序名跟随当前平台（``node`` / ``node.exe``），这样同一组用例在 Windows 与
    POSIX 上都能跑——被测的是「解压 + 摊平一层目录」，不是平台常量。
    """

    archive = tmp_path / f"node-v{version}-{tag}.tar.gz"
    root = f"node-v{version}-{tag}"

    def add(bundle: tarfile.TarFile, name: str, data: bytes, *, mode: int = 0o644) -> None:
        info = tarfile.TarInfo(name)
        info.size = len(data)
        info.mode = mode
        bundle.addfile(info, io.BytesIO(data))

    with tarfile.open(archive, "w:gz") as bundle:
        add(bundle, f"{root}/bin/{node_runtime.node_exe_name()}", b"#!fake node", mode=0o755)
        add(
            bundle,
            f"{root}/lib/node_modules/npm/bin/npm-cli.js",
            b"// npm cli",
        )
        link = tarfile.TarInfo(f"{root}/bin/npm")
        link.type = tarfile.SYMTYPE
        link.linkname = "../lib/node_modules/npm/bin/npm-cli.js"
        bundle.addfile(link)
    return archive


def _stub_download(monkeypatch: pytest.MonkeyPatch, archive: Path, *, calls: list[str] | None = None) -> None:
    """把下载换成「复制本地假包」，并记录被调用次数（幂等断言用）。"""

    def fake(url: str, dest: Path) -> None:
        if calls is not None:
            calls.append(url)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(archive.read_bytes())

    monkeypatch.setattr(cli, "_download_node_archive", fake)
    monkeypatch.setattr(cli, "_latest_node_lts", lambda tag: VERSION)
    monkeypatch.setattr(cli, "_node_checksums", lambda version: {})
    monkeypatch.setattr(cli, "_node_version_output", lambda exe: f"v{VERSION}")


# ---------------------------------------------------------------------------
# 解压：假 zip / 假 tarball
# ---------------------------------------------------------------------------


def test_node_index_key_matches_official_files_entries() -> None:
    """index.json 的 files 键不是文件名：Windows 带 ``-zip``、macOS 是 ``osx-*-tar``。

    真机第一次跑就在这里翻车（``win-x64`` 永远匹配不到），必须锁住。
    """

    assert cli._node_index_key("win-x64", "zip") == "win-x64-zip"
    assert cli._node_index_key("win-arm64", "zip") == "win-arm64-zip"
    assert cli._node_index_key("linux-x64", "tar.gz") == "linux-x64"
    assert cli._node_index_key("darwin-arm64", "tar.gz") == "osx-arm64-tar"


def test_extract_zip_rejects_path_escape(tmp_path: Path) -> None:
    """zip-slip（``../`` 逃出目标目录）必须拒绝，不能让包写到数据根之外。"""

    archive = tmp_path / "evil.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("../evil.txt", "x")

    with pytest.raises(cli.CliUsageError, match="越界"):
        cli._extract_zip_safely(archive, tmp_path / "out")
    assert not (tmp_path / "evil.txt").exists()


def test_extract_tarball_materializes_symlink_and_keeps_content(tmp_path: Path) -> None:
    """官方 tar.gz 的 bin/npm 是符号链接：解出来必须是可用文件（内容物化）。"""

    archive = _make_node_tarball(tmp_path)
    dest = tmp_path / "out"

    cli._extract_tarball_safely(archive, dest)

    root = dest / f"node-v{VERSION}-linux-x64"
    assert (root / "bin" / node_runtime.node_exe_name()).read_bytes() == b"#!fake node"
    # 符号链接按目标内容物化：Windows 上不需要开发者模式也能用。
    assert (root / "bin" / "npm").read_bytes() == b"// npm cli"


def test_extract_tarball_rejects_path_escape(tmp_path: Path) -> None:
    archive = tmp_path / "evil.tar.gz"
    with tarfile.open(archive, "w:gz") as bundle:
        info = tarfile.TarInfo("../evil.txt")
        info.size = 1
        bundle.addfile(info, io.BytesIO(b"x"))

    with pytest.raises(cli.CliUsageError, match="越界"):
        cli._extract_tarball_safely(archive, tmp_path / "out")


def test_extract_tarball_rejects_symlink_pointing_outside(tmp_path: Path) -> None:
    """符号链接指到解压目录之外等于任意文件读取，必须拒绝。"""

    archive = tmp_path / "link.tar.gz"
    with tarfile.open(archive, "w:gz") as bundle:
        info = tarfile.TarInfo("pkg/bin/link")
        info.type = tarfile.SYMTYPE
        info.linkname = "../../../../etc/passwd"
        bundle.addfile(info)

    with pytest.raises(cli.CliUsageError, match="符号链接"):
        cli._extract_tarball_safely(archive, tmp_path / "out")


# ---------------------------------------------------------------------------
# setup-node：解压 + 真校验 + 清单 + 幂等 + 失败不破坏
# ---------------------------------------------------------------------------


def test_setup_node_installs_and_writes_manifest(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """默认路径：下载 zip → 解压到 <home>/runtime/node → node.json 记版本/来源/sha256。"""

    archive = _make_node_zip(tmp_path)
    calls: list[str] = []
    _stub_download(monkeypatch, archive, calls=calls)
    monkeypatch.setattr(cli, "_node_platform_tag", lambda: ("win-x64", "zip"))

    code = cli.main(["setup-node"])

    out = capsys.readouterr().out
    assert code == 0
    exe = home / "runtime" / "node" / "node.exe"
    assert exe.read_bytes() == f"MZ fake node {VERSION}".encode()  # 摊平了一层目录
    assert (home / "runtime" / "node" / "npx.cmd").is_file()
    record = json.loads((home / "runtime" / "node.json").read_text(encoding="utf-8"))
    assert record["version"] == VERSION
    assert record["raw_version"] == f"v{VERSION}"
    assert record["source"] == f"https://nodejs.org/dist/v{VERSION}/node-v{VERSION}-win-x64.zip"
    assert record["sha256"] == hashlib.sha256(archive.read_bytes()).hexdigest()
    assert record["sha256_verified"] is False  # 官方 SHASUMS 拿不到时如实记 False
    assert len(calls) == 1
    assert VERSION in out


def test_setup_node_is_idempotent_and_skips_download(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """同版本已装：第二次直接跳过，**不联网**（setup 每次重跑都不该再下 30MB）。"""

    archive = _make_node_zip(tmp_path)
    calls: list[str] = []
    _stub_download(monkeypatch, archive, calls=calls)
    monkeypatch.setattr(cli, "_node_platform_tag", lambda: ("win-x64", "zip"))
    assert cli.main(["setup-node"]) == 0
    capsys.readouterr()

    code = cli.main(["setup-node"])

    out = capsys.readouterr().out
    assert code == 0
    assert len(calls) == 1  # 第二次没再下载
    assert "已安装" in out and "跳过" in out


def test_setup_node_version_mismatch_fails_and_installs_nothing(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """解压出的二进制自报版本与下载版本不一致 → 失败，绝不把错的装进去。"""

    archive = _make_node_zip(tmp_path)
    _stub_download(monkeypatch, archive)
    monkeypatch.setattr(cli, "_node_platform_tag", lambda: ("win-x64", "zip"))
    monkeypatch.setattr(cli, "_node_version_output", lambda exe: "v20.0.0")

    code = cli.main(["setup-node"])

    captured = capsys.readouterr()
    assert code == 1
    assert "不一致" in captured.err
    assert not (home / "runtime" / "node").exists()
    assert not (home / "runtime" / "node.json").exists()


def test_setup_node_download_failure_keeps_existing_runtime(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--force`` 重装时下载失败：旧运行时与清单必须原样保留。"""

    archive = _make_node_zip(tmp_path)
    _stub_download(monkeypatch, archive)
    monkeypatch.setattr(cli, "_node_platform_tag", lambda: ("win-x64", "zip"))
    assert cli.main(["setup-node"]) == 0
    capsys.readouterr()
    exe = home / "runtime" / "node" / "node.exe"
    good_bytes = exe.read_bytes()
    manifest_before = (home / "runtime" / "node.json").read_text(encoding="utf-8")

    def boom(url: str, dest: Path) -> None:
        raise cli.CliUsageError("无法连接 nodejs.org（连接超时）")

    monkeypatch.setattr(cli, "_download_node_archive", boom)

    code = cli.main(["setup-node", "--force"])

    captured = capsys.readouterr()
    assert code == 1
    assert "无法连接 nodejs.org" in captured.err
    assert "koven setup-node" in captured.err  # 可复制的重试指引
    assert exe.read_bytes() == good_bytes
    assert (home / "runtime" / "node.json").read_text(encoding="utf-8") == manifest_before


def test_setup_node_tarball_path_is_used_on_posix_layout(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """tar.gz 平台（Linux/macOS）：解压 bin/ 布局后照样装到 runtime/node。"""

    archive = _make_node_tarball(tmp_path)
    _stub_download(monkeypatch, archive)
    monkeypatch.setattr(cli, "_node_platform_tag", lambda: ("linux-x64", "tar.gz"))

    code = cli.main(["setup-node"])

    assert code == 0
    exe = home / "runtime" / "node" / "bin" / node_runtime.node_exe_name()
    assert exe.read_bytes() == b"#!fake node"
    assert node_runtime.node_exe(home) == exe


# ---------------------------------------------------------------------------
# child_env：PATH 优先级 + npm 缓存 / NODE_PATH
# ---------------------------------------------------------------------------


def test_child_env_prepends_managed_node_before_system_path(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """自带 Node 必须排在系统 PATH 之前，且 NODE_PATH 不继承用户旧值。"""

    node_dir = home / "runtime" / "node"
    node_dir.mkdir(parents=True)
    (node_dir / node_runtime.node_exe_name()).write_text("fake")
    monkeypatch.setenv("PATH", "C:/Windows/System32")
    monkeypatch.setenv("NODE_PATH", "C:/users/someone/AppData/Roaming/npm/node_modules")

    env = toolchain.child_env()

    parts = env["PATH"].split(os.pathsep)
    assert str(node_dir) in parts
    assert parts.index(str(node_dir)) < parts.index("C:/Windows/System32")
    # 系统 PATH 整段保留在最后（只是排在后面，没被删除）
    assert parts[-1] == "C:/Windows/System32"
    cache = home / "cache" / "npm"
    assert env["npm_config_cache"] == str(cache)
    assert env["NODE_PATH"] == str(cache / "node_modules")


def test_spawn_argv_resolves_managed_npx_shim(home: Path) -> None:
    """Windows 上裸 ``npx`` 必须解析到自带运行时的 ``npx.cmd`` 并包 cmd.exe。

    否则会出现「child_env 里有 npx、spawn 时 WinError 2」的假可用。
    """

    if os.name != "nt":
        pytest.skip("只有 Windows 需要 .cmd shim 包装")

    node_dir = home / "runtime" / "node"
    node_dir.mkdir(parents=True)
    (node_dir / "npx.cmd").write_text("@echo off\r\n", encoding="utf-8")

    argv = mcp_client.spawn_argv("npx", ["-y", "@playwright/mcp@latest"])

    assert argv[:3] == [os.environ.get("COMSPEC") or "cmd.exe", "/d", "/c"]
    assert argv[3] == str(node_dir / "npx.cmd")
    assert argv[4:] == ["-y", "@playwright/mcp@latest"]


def test_child_env_without_managed_node_does_not_inject_node_path(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """没装自带 Node 时不塞 npm 变量（不留假可用信号）。"""

    monkeypatch.setenv("PATH", "C:/Windows/System32")
    monkeypatch.delenv("NODE_PATH", raising=False)

    env = toolchain.child_env()

    assert "NODE_PATH" not in env
    assert "npm_config_cache" not in env


# ---------------------------------------------------------------------------
# /capabilities 的 node 三态
# ---------------------------------------------------------------------------


def test_capabilities_node_missing_points_to_setup_node(home: Path) -> None:
    """未装：available=False，reason 指向 ``koven setup-node``。"""

    probe = caps._probe_node()

    assert probe["available"] is False
    assert probe["version"] == ""
    assert "koven setup-node" in probe["reason"]


def test_capabilities_node_installed_reports_real_version(home: Path) -> None:
    """已装：available=True + 清单里的真实版本，reason 为空。"""

    node_dir = home / "runtime" / "node"
    node_dir.mkdir(parents=True)
    (node_dir / node_runtime.node_exe_name()).write_text("fake")
    (home / "runtime" / "node.json").write_text(
        json.dumps({"version": VERSION, "raw_version": f"v{VERSION}"}), encoding="utf-8"
    )

    probe = caps._probe_node()

    assert probe == {"available": True, "version": VERSION, "reason": ""}
    # 响应模型必须接受这个形状（对外契约）。
    out = caps.CapabilitiesOut(
        builtin=[], mcp=[], skills=[], plugins=[], node=caps.NodeRuntimeOut(**probe)
    )
    assert out.node.available is True


def test_capabilities_node_dir_without_exe_is_degraded(home: Path) -> None:
    """目录/清单在但主程序被删：仍报不可用，并给出重装指引（不假装能用）。"""

    (home / "runtime" / "node").mkdir(parents=True)
    (home / "runtime" / "node" / "README.txt").write_text("half-extracted", encoding="utf-8")
    (home / "runtime" / "node.json").write_text(json.dumps({"version": VERSION}), encoding="utf-8")

    probe = caps._probe_node()

    assert probe["available"] is False
    assert probe["version"] == VERSION
    assert "koven setup-node" in probe["reason"]


# ---------------------------------------------------------------------------
# MCP 目录：npx 型条目的提示与托管运行时一致
# ---------------------------------------------------------------------------


def test_mcp_catalog_npx_uses_managed_node(home: Path) -> None:
    """`npx` 条目认自带运行时（与 child_env 的 PATH 一致），不必装系统 Node。"""

    node_dir = home / "runtime" / "node"
    node_dir.mkdir(parents=True)
    (node_dir / "npx").write_text("#!/bin/sh\n", encoding="utf-8")
    (node_dir / "npx.cmd").write_text("@echo off\r\n", encoding="utf-8")

    entry = mcp_catalog.get_entry("playwright")
    assert entry is not None
    status = mcp_catalog.runtime_status(entry)

    assert status["available"] is True
    assert status["path"].startswith(str(node_dir))


def test_mcp_catalog_npx_missing_points_to_setup_node(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """没装自带 Node 时 hint 必须指向 ``koven setup-node``（以前什么提示都没有）。"""

    monkeypatch.setattr(mcp_catalog.shutil, "which", lambda name: "")
    monkeypatch.setattr("koven.storage.node_runtime.which_node_tool", lambda name, home=None: "")

    entry = mcp_catalog.get_entry("playwright")
    assert entry is not None
    status = mcp_catalog.runtime_status(entry)

    assert status["available"] is False
    assert "koven setup-node" in status["hint"]


# ---------------------------------------------------------------------------
# koven setup：默认就装 Node（不需要任何正向开关），--no-node 才跳过
# ---------------------------------------------------------------------------


def _stub_setup_other_steps(monkeypatch: pytest.MonkeyPatch) -> None:
    """浏览器/桌面壳换成假实现：本组用例只关心 Node 那一段，不联网、不建快捷方式。"""

    def fake_browser(args: object) -> int:
        browser_dir, manifest = cli._browser_paths(cli._home(args))  # type: ignore[arg-type]
        browser_dir.mkdir(parents=True, exist_ok=True)
        (browser_dir / "chromium-fake.txt").write_text("fake", encoding="utf-8")
        manifest.write_text(
            json.dumps({"version": "1.55.0", "path": str(browser_dir)}), encoding="utf-8"
        )
        return 0

    monkeypatch.setattr(cli, "_cmd_setup_browser", fake_browser)
    monkeypatch.setattr(cli, "_setup_desktop", lambda home, args: True)


def test_setup_installs_node_by_default(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``koven setup`` 不带任何开关就走 Node 安装（用户机器有没有 Node 都一样）。"""

    archive = _make_node_zip(tmp_path)
    calls: list[str] = []
    _stub_download(monkeypatch, archive, calls=calls)
    monkeypatch.setattr(cli, "_node_platform_tag", lambda: ("win-x64", "zip"))
    _stub_setup_other_steps(monkeypatch)

    code = cli.main(["setup"])

    out = capsys.readouterr().out
    assert code == 0
    assert len(calls) == 1  # 默认路径真的触发了下载
    assert (home / "runtime" / "node" / "node.exe").is_file()
    assert (home / "runtime" / "node.json").is_file()
    assert "node LTS ready" in out


def test_setup_no_node_skips_node_install(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--no-node``：完全不进 Node 安装逻辑（像 ``--no-desktop`` 一样反选）。"""

    _stub_setup_other_steps(monkeypatch)

    def must_not_install(*_args: object, **_kwargs: object) -> int:
        raise AssertionError("--no-node 不得下载 Node")

    monkeypatch.setattr(cli, "_cmd_setup_node", must_not_install)

    code = cli.main(["setup", "--no-node"])

    out = capsys.readouterr().out
    assert code == 0
    assert "skipped (--no-node)" in out
    assert not (home / "runtime" / "node").exists()
    assert not (home / "runtime" / "node.json").exists()


def test_setup_node_failure_warns_but_exits_zero(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Node 下载失败：只告警 + 给重试命令，家目录/浏览器/桌面照常完成，exit 0。"""

    _stub_setup_other_steps(monkeypatch)
    monkeypatch.setattr(cli, "_cmd_setup_node", lambda args: 1)

    code = cli.main(["setup"])

    captured = capsys.readouterr()
    assert code == 0
    assert "runtime/node" in captured.err and "failed" in captured.err
    assert "koven setup-node" in captured.err
    assert "Koven setup complete (partial" in captured.out
    assert (home / "runtime" / "browser.json").is_file()
