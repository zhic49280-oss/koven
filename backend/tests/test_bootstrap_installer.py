"""``apps/bootstrap-installer``（koven-setup.exe）的阶段编排与失败路径验收。

覆盖卡片要求的六项：

1. 六个阶段的**顺序**（uv → Python → CLI → koven setup → 桌面壳 → 快捷方式）；
2. 本地构建桌面：直接 ``desktop install --build``（CLI 下载源码包 + 托管 Node，
   引导器不碰 npm / 系统 Node）；
3. ``--prebuilt``：只下载 Release zip 并 ``desktop install --from <zip>``，不碰 npm；
4. ``--dry-run``：只打印计划，runner / fetcher 一次都不许被调用；
5. 失败路径：非 0 退出、失败阶段正确、给出**可复制命令**、日志文件落盘；
6. 用法错误（``--local`` 但没源码树）退出码 2。

所有子进程、下载都由假实现注入，测试不联网、不装东西、不碰真实家目录。
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = REPO_ROOT / "apps" / "bootstrap-installer"
if str(SRC_DIR) not in sys.path:  # 目录名带连字符，不能当包导入，只能加 sys.path
    sys.path.insert(0, str(SRC_DIR))

import koven_release  # noqa: E402
import setup_core  # noqa: E402
import setup_main  # noqa: E402

WHEEL_NAME = "koven_agent-0.2.4-py3-none-any.whl"
DESKTOP_ZIP_NAME = "koven-desktop-0.2.4-win-x64-unpacked.zip"


class Recorder:
    """假子进程：记录 argv，可按谓词注入失败。"""

    def __init__(self, fail_when=None) -> None:
        self.calls: list[list[str]] = []
        self.captures: list[list[str]] = []
        self.fail_when = fail_when

    def runner(self, argv, cwd, env):  # noqa: ANN001 - 与 Runner 签名一致
        self.calls.append(list(argv))
        if self.fail_when is not None and self.fail_when(list(argv)):
            return 1
        return 0

    def capturer(self, argv, cwd, env):  # noqa: ANN001
        self.captures.append(list(argv))
        return 0, "1.2.3\n"

    def argv_text(self) -> str:
        return "\n".join(" ".join(item) for item in self.calls)


@pytest.fixture()
def fake_repo(tmp_path: Path) -> Path:
    """假源码树：只为 ``--local`` 的源码树解析；本地桌面构建已交给 ``--build``。"""
    repo = tmp_path / "repo"
    desktop = repo / "apps" / "desktop"
    desktop.mkdir(parents=True)
    (desktop / "package.json").write_text('{"name":"koven-desktop"}', encoding="utf-8")
    (repo / "backend").mkdir()
    (repo / "backend" / "pyproject.toml").write_text("[project]\nversion='0.2.4'\n", encoding="utf-8")
    return repo


def _which(name: str) -> str | None:
    return {
        "uv": r"C:\fake\uv.exe",
        "npm": r"C:\fake\npm.cmd",
        "node": r"C:\fake\node.exe",
        "koven": r"C:\fake\koven.exe",
    }.get(name)


def make_ctx(
    tmp_path: Path,
    *,
    fake_repo: Path | None,
    prebuilt: bool,
    dry_run: bool = False,
    fail_when=None,
    local: bool = False,
) -> tuple[setup_core.SetupContext, Recorder, setup_core.SetupLogger]:
    options = setup_core.Options(
        home=tmp_path / "home",
        log_path=tmp_path / "logs" / "setup-test.log",
        prebuilt=prebuilt,
        local=local,
        repo_root=fake_repo,
        dry_run=dry_run,
    )
    log = setup_core.SetupLogger(options.log_path)
    recorder = Recorder(fail_when)

    def runner(argv, cwd, env):  # noqa: ANN001 - 与 Runner 签名一致
        code = recorder.runner(argv, cwd, env)
        # 真 uv 会把 CPython 落到 <home>/runtime/python；假 runner 补上这一步，
        # 让 stage_python 能按「只扫家目录」的规则找到解释器。
        if code == 0 and "python" in argv and "install" in argv and "--no-bin" in argv:
            root = options.home / "runtime" / "python" / "cpython-3.12.13-test"
            target = root / ("python.exe" if os.name == "nt" else "bin/python3.12")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"fake python")
        return code

    def fetcher(spec: str, dest_dir: Path) -> Path:
        dest_dir.mkdir(parents=True, exist_ok=True)
        if "whl" in spec:
            target = dest_dir / WHEEL_NAME
        else:
            target = dest_dir / DESKTOP_ZIP_NAME
        target.write_bytes(b"fake-asset")
        return target

    ctx = setup_core.SetupContext(
        options=options,
        log=log,
        runner=runner,
        capturer=recorder.capturer,
        downloader=lambda url, dest: dest,
        fetcher=fetcher,
        which=_which,
        prebuilt=prebuilt,
    )
    if not dry_run:
        # 自管 uv 已在 <home>\runtime\uv：非 dry-run 用例不联网、不下载。
        uv_dir = options.home / "runtime" / "uv"
        uv_dir.mkdir(parents=True, exist_ok=True)
        (uv_dir / setup_core.uv_exe_name()).write_bytes(b"fake uv")
    # 单测绝不写真实 HKCU PATH（幂等逻辑另有专门用例）。
    ctx.user_path = lambda _directory: None  # type: ignore[assignment]
    return ctx, recorder, log


def test_child_env_points_all_uv_dirs_into_home(tmp_path: Path, fake_repo: Path) -> None:
    """uv 四条路径必须在 <home> 下，且不继承用户级 UV_TOOL_DIR。"""

    ctx, _recorder, log = make_ctx(tmp_path, fake_repo=fake_repo, prebuilt=True)
    env = ctx.child_env()
    home = ctx.home
    assert env["UV_PYTHON_INSTALL_DIR"] == str(home / "runtime" / "python")
    assert env["UV_TOOL_DIR"] == str(home / "runtime" / "uv-tools")
    assert env["UV_TOOL_BIN_DIR"] == str(home / "bin")
    assert env["UV_CACHE_DIR"] == str(home / "cache" / "uv")
    log.close()


def test_stage_uv_downloads_official_zip_into_home(tmp_path: Path) -> None:
    """<home> 里没有 uv → 下载官方 zip 解到 runtime/uv（不调 winget）。"""

    import zipfile

    options = setup_core.Options(
        home=tmp_path / "home",
        log_path=tmp_path / "logs" / "uv.log",
        prebuilt=True,
        repo_root=None,
    )
    log = setup_core.SetupLogger(options.log_path)
    recorder = Recorder()
    downloads: list[tuple[str, Path]] = []

    def downloader(url: str, dest: Path) -> Path:
        downloads.append((url, dest))
        dest.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(dest, "w") as bundle:
            bundle.writestr("uv.exe", b"MZ fake uv")
        return dest

    ctx = setup_core.SetupContext(
        options=options,
        log=log,
        runner=recorder.runner,
        capturer=recorder.capturer,
        downloader=downloader,
        fetcher=lambda spec, dest: dest,
        which=lambda name: None,
    )
    setup_core.stage_uv(ctx)
    log.close()

    assert downloads and downloads[0][0] == setup_core.release.uv_standalone_url()
    target = options.home / "runtime" / "uv" / setup_core.uv_exe_name()
    assert target.is_file()
    assert ctx.uv == str(target)
    # 只用自管 uv 校验版本，绝不调用 winget / astral 安装脚本。
    assert recorder.calls == [[str(target), "--version"]]
    assert "winget" not in recorder.argv_text()


def test_stage_uv_adopts_legacy_tools_dir(tmp_path: Path) -> None:
    """旧引导器装在 <home>/tools/uv：搬进 runtime/uv，不重新下载。"""

    home = tmp_path / "home"
    legacy = home / "tools" / "uv"
    legacy.mkdir(parents=True)
    (legacy / setup_core.uv_exe_name()).write_bytes(b"legacy uv")

    options = setup_core.Options(home=home, log_path=tmp_path / "logs" / "uv.log", prebuilt=True)
    log = setup_core.SetupLogger(options.log_path)

    def forbidden(*_args, **_kwargs):
        raise AssertionError("迁移旧版 uv 时不该联网下载")

    ctx = setup_core.SetupContext(
        options=options,
        log=log,
        runner=Recorder().runner,
        capturer=Recorder().capturer,
        downloader=forbidden,
        fetcher=lambda spec, dest: dest,
        which=lambda name: None,
    )
    setup_core.stage_uv(ctx)
    log.close()

    target = home / "runtime" / "uv" / setup_core.uv_exe_name()
    assert target.is_file()
    assert not legacy.exists()
    assert ctx.uv == str(target)


def test_ensure_user_path_is_idempotent(tmp_path: Path, monkeypatch) -> None:
    """已在用户 PATH 里的目录不重复写（幂等；这里不碰真实注册表）。"""

    if os.name != "nt":
        pytest.skip("HKCU 用户 PATH 只在 Windows 上有")
    target = tmp_path / "bin"
    monkeypatch.setattr(setup_core, "_user_path_entries", lambda: [str(target)])
    lines: list[str] = []
    changed = setup_core.ensure_user_path(target, log=lines.append)
    assert changed is False
    assert any("幂等" in line for line in lines)


def test_koven_release_uv_url_per_platform() -> None:
    """uv 独立包地址按平台选：Windows zip / Linux・macOS tar.gz。"""

    assert koven_release.uv_standalone_url("win32", "AMD64").endswith(
        "uv-x86_64-pc-windows-msvc.zip"
    )
    assert koven_release.uv_standalone_url("linux", "aarch64").endswith(
        "uv-aarch64-unknown-linux-gnu.tar.gz"
    )
    assert koven_release.uv_standalone_url("darwin", "arm64").endswith(
        "uv-aarch64-apple-darwin.tar.gz"
    )


def test_stage_order_local_build(tmp_path: Path, fake_repo: Path) -> None:
    ctx, recorder, log = make_ctx(tmp_path, fake_repo=fake_repo, prebuilt=False)
    states: list[tuple[str, str]] = []

    code = setup_core.run_setup(
        ctx, on_stage=lambda _i, stage, state: states.append((stage.key, state))
    )
    log.close()

    assert code == setup_core.EXIT_OK
    assert [key for key, state in states if state == "start"] == [
        "uv",
        "python",
        "cli",
        "setup",
        "desktop",
        "shortcut",
    ]
    text = recorder.argv_text()
    assert "python install --no-bin 3.12" in text
    assert "tool install --force" in text
    assert " setup --home" in text and "--no-desktop" in text
    # 本地构建交给 CLI：它自己下源码包、准备托管 Node，再构建安装。
    # argv 里 --force 插在 install 与 --build 之间，按“同一次调用含这两个 token”断言，
    # 不绑定参数顺序（顺序由 CLI 定义，测试不该钉死）。
    assert "desktop install" in text and "--build" in text
    assert str(ctx.home) in text
    assert "--no-shortcut" in text
    assert "desktop shortcut --create" in text
    # 引导器不再执行 npm / electron-builder（Node 不再是安装前提）。
    assert "npm" not in text
    assert "electron-builder" not in text


def test_prebuilt_skips_npm(tmp_path: Path) -> None:
    ctx, recorder, log = make_ctx(tmp_path, fake_repo=None, prebuilt=True)
    code = setup_core.run_setup(ctx)
    log.close()

    assert code == setup_core.EXIT_OK
    text = recorder.argv_text()
    # 预构建模式不该调用 npm（不能只看子串：临时目录名里可能含 "npm"）。
    assert not any(
        Path(argv[0]).name.lower() in {"npm", "npm.cmd"} for argv in recorder.calls
    )
    assert DESKTOP_ZIP_NAME in text
    assert "desktop install" in text and "--no-shortcut" in text
    assert "desktop shortcut --create" in text


def test_dry_run_touches_nothing(tmp_path: Path, fake_repo: Path) -> None:
    def forbidden(*_args, **_kwargs):
        raise AssertionError("dry-run 不允许执行子进程 / 下载")

    ctx, _, log = make_ctx(tmp_path, fake_repo=fake_repo, prebuilt=False, dry_run=True)
    ctx.runner = forbidden  # type: ignore[assignment]
    ctx.downloader = forbidden  # type: ignore[assignment]
    ctx.fetcher = forbidden  # type: ignore[assignment]
    ctx.capturer = forbidden  # type: ignore[assignment]

    code = setup_core.run_setup(ctx)
    log.close()

    assert code == setup_core.EXIT_OK
    body = ctx.options.log_path.read_text(encoding="utf-8")
    assert "[dry-run] $ koven setup" in body
    assert "[dry-run] $ " in body and "desktop install" in body and "--build" in body
    assert "desktop shortcut --create" in body
    # dry-run 也不该计划 npm（Node 由 CLI 的托管运行时负责）。
    assert "npm" not in body
    # dry-run 不该建家目录 / 缓存目录。
    assert not (tmp_path / "home").exists()


def test_failure_stops_chain_and_reports_commands(tmp_path: Path, fake_repo: Path) -> None:
    def fail_on_desktop_install(argv: list[str]) -> bool:
        return "desktop" in argv and "install" in argv and "--build" in argv

    ctx, recorder, log = make_ctx(
        tmp_path, fake_repo=fake_repo, prebuilt=False, fail_when=fail_on_desktop_install
    )
    code = setup_core.run_setup(ctx)
    log.close()

    assert code == setup_core.EXIT_FAILED
    assert ctx.failure is not None
    assert ctx.failure.stage == "构建或安装桌面壳"
    assert "desktop install" in ctx.failure.reason
    joined = "\n".join(ctx.failure.commands)
    assert "desktop install" in joined and "--build" in joined
    # 失败即停：快捷方式阶段不该被执行（argv 里不能出现 shortcut 子命令，
    # 注意 --no-shortcut 是参数、不是子命令）。
    assert not any("shortcut" in argv for argv in recorder.calls)
    # 日志文件必须有现场（用户要能复制路径发给我们）。
    body = ctx.options.log_path.read_text(encoding="utf-8")
    assert "[失败] 构建或安装桌面壳" in body
    assert str(ctx.options.log_path) in ctx.failure.render()


def test_local_build_does_not_require_system_node(tmp_path: Path, fake_repo: Path) -> None:
    """桌面构建由 CLI 的 ``--build`` + 托管 Node 负责：系统里没有 node/npm 也应成功。"""

    ctx, recorder, log = make_ctx(tmp_path, fake_repo=fake_repo, prebuilt=False)
    ctx.which = lambda name: None if name in {"npm", "node"} else _which(name)

    code = setup_core.run_setup(ctx)
    log.close()

    assert code == setup_core.EXIT_OK
    assert ctx.failure is None
    text = recorder.argv_text()
    assert "desktop install" in text and "--build" in text
    # 缺系统 node/npm 不该阻断，也不该在子进程里找它们。
    assert not any(
        Path(argv[0]).name.lower() in {"npm", "npm.cmd", "node", "node.exe"}
        for argv in recorder.calls
    )


def test_local_without_repo_is_usage_error() -> None:
    options = setup_core.Options(
        home=Path("C:/nowhere"),
        log_path=Path("C:/nowhere/logs/x.log"),
        local=True,
        repo_root=None,
    )
    with pytest.raises(setup_core.UsageError):
        setup_core.resolve_prebuilt(options)


def test_main_local_without_repo_exits_2(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(setup_main, "detect_repo_root", lambda: None)
    code = setup_main.main(
        [
            "--local",
            "--dry-run",
            "--home",
            str(tmp_path / "home"),
            "--logs-dir",
            str(tmp_path / "logs"),
        ]
    )
    assert code == setup_core.EXIT_USAGE


def test_main_dry_run_writes_log_and_exits_0(tmp_path: Path) -> None:
    code = setup_main.main(
        [
            "--dry-run",
            "--prebuilt",
            "--home",
            str(tmp_path / "home"),
            "--logs-dir",
            str(tmp_path / "logs"),
        ]
    )
    assert code == setup_core.EXIT_OK
    logs = list((tmp_path / "logs").glob("setup-*.log"))
    assert len(logs) == 1
    body = logs[0].read_text(encoding="utf-8")
    assert "=== 1/6" in body and "=== 6/6" in body
    # dry-run 不该真的建家目录。
    assert not (tmp_path / "home").exists()


def test_format_command_quotes_spaces() -> None:
    rendered = setup_core.format_command(["koven", "setup", "--home", r"C:\my data"])
    assert rendered == 'koven setup --home "C:\\my data"'


# ---------------------------------------------------------------------------
# koven_release：资产选择 / 下载
# ---------------------------------------------------------------------------
def test_pick_asset_prefers_first_pattern() -> None:
    names = [
        "koven_agent-0.2.4-py3-none-any.whl",
        "koven-desktop-0.2.4-win-x64-unpacked.zip",
        "koven-desktop-0.2.4-win-x64-portable.zip",
    ]
    assert (
        koven_release.pick_asset(names, ["koven_agent-*.whl"])
        == "koven_agent-0.2.4-py3-none-any.whl"
    )
    assert koven_release.pick_asset(
        names, list(setup_core.DESKTOP_ZIP_PATTERNS)
    ) == "koven-desktop-0.2.4-win-x64-unpacked.zip"
    assert koven_release.pick_asset(names, ["nope-*.whl"]) == ""


def test_normalize_tag_and_api_url() -> None:
    assert koven_release.normalize_tag("0.2.4") == "v0.2.4"
    assert koven_release.normalize_tag("v0.2.4") == "v0.2.4"
    assert koven_release.normalize_tag("") == ""
    assert koven_release.release_api_url("") == "https://api.github.com/repos/zhic49280-oss/koven/releases/latest"
    assert koven_release.release_api_url("0.2.4").endswith("/releases/tags/v0.2.4")


class _FakeResponse:
    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = list(chunks)

    def read(self, _size: int = -1) -> bytes:
        return self._chunks.pop(0) if self._chunks else b""

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *_exc) -> bool:
        return False


def test_download_writes_file_and_drops_part(tmp_path: Path) -> None:
    dest = tmp_path / "assets" / "x.zip"
    result = koven_release.download(
        "https://example.invalid/x.zip",
        dest,
        open_url=lambda request, timeout: _FakeResponse([b"abc", b"def"]),  # noqa: ARG005
    )
    assert result == dest
    assert dest.read_bytes() == b"abcdef"
    assert not dest.with_name("x.zip.part").exists()


def test_download_rejects_empty_body(tmp_path: Path) -> None:
    with pytest.raises(koven_release.ReleaseError):
        koven_release.download(
            "https://example.invalid/x.zip",
            tmp_path / "x.zip",
            open_url=lambda request, timeout: _FakeResponse([]),  # noqa: ARG005
        )
    assert not (tmp_path / "x.zip").exists()
    assert not (tmp_path / "x.zip.part").exists()


def test_fetch_asset_falls_back_to_gh(tmp_path: Path, monkeypatch) -> None:
    """API 不通 + 本机 gh 可用：必须落到 gh 并把文件取回来。"""
    ctx, _recorder, log = make_ctx(tmp_path, fake_repo=None, prebuilt=True)

    def boom(*_args, **_kwargs):
        raise koven_release.ReleaseError("HTTP 403（匿名限流）")

    monkeypatch.setattr(setup_core.release, "fetch_release", boom)
    monkeypatch.setattr(setup_core.shutil, "which", lambda name: "C:/fake/gh.exe" if name == "gh" else None)

    downloaded: list[Path] = []

    def gh_runner(argv, cwd, env):  # noqa: ANN001
        assert argv[0] == "C:/fake/gh.exe"
        dest_dir = Path(argv[argv.index("--dir") + 1])
        target = dest_dir / WHEEL_NAME
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"wheel-from-gh")
        downloaded.append(target)
        return 0

    ctx.runner = gh_runner  # type: ignore[assignment]
    result = setup_core._fetch_release_asset(ctx, setup_core.WHEEL_PATTERN, tmp_path / "dl")
    log.close()

    assert result.name == WHEEL_NAME
    assert result.read_bytes() == b"wheel-from-gh"
    assert downloaded == [result]


def test_fetch_asset_gh_uses_one_pattern_per_flag(tmp_path: Path, monkeypatch) -> None:
    """多 pattern 必须拆成多个 `--pattern`：拼成 "a b" 会被 gh 当成单个模式，实测报 no assets match。"""
    ctx, _recorder, log = make_ctx(tmp_path, fake_repo=None, prebuilt=True)

    def boom(*_args, **_kwargs):
        raise koven_release.ReleaseError("HTTP 403（匿名限流）")

    monkeypatch.setattr(setup_core.release, "fetch_release", boom)
    monkeypatch.setattr(setup_core.shutil, "which", lambda name: "C:/fake/gh.exe" if name == "gh" else None)

    seen: list[list[str]] = []

    def gh_runner(argv, cwd, env):  # noqa: ANN001
        seen.append(list(argv))
        dest_dir = Path(argv[argv.index("--dir") + 1])
        target = dest_dir / WHEEL_NAME
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"x")
        return 0

    ctx.runner = gh_runner  # type: ignore[assignment]
    setup_core._fetch_release_asset(
        ctx, setup_core.WHEEL_PATTERN + "|koven-desktop-*.zip", tmp_path / "dl"
    )
    log.close()

    argv = seen[0]
    values = [argv[i + 1] for i, item in enumerate(argv) if item == "--pattern"]
    assert values == [setup_core.WHEEL_PATTERN, "koven-desktop-*.zip"]
    assert all(" " not in value for value in values)


# ---------------------------------------------------------------------------
# scripts/build_setup_exe.py：只验计划与版本来源（不真跑 PyInstaller）
# ---------------------------------------------------------------------------
BUILD_SCRIPT = REPO_ROOT / "scripts" / "build_setup_exe.py"


def _load_script(module_name: str, path: Path):
    spec = importlib.util.spec_from_file_location(module_name, path)
    assert spec is not None and spec.loader is not None, f"加载不到 {path}"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_build_script_dry_run_prints_onefile_plan(capsys) -> None:
    module = _load_script("build_setup_exe_under_test", BUILD_SCRIPT)

    code = module.main(["--dry-run"])

    out = capsys.readouterr().out
    assert code == 0
    # 钉死关键选择：onefile（单文件 exe，用户拍板「双击一个裸 exe」）+ windowed。
    assert "--onefile" in out and "--onedir" not in out
    assert "--windowed" in out
    assert "koven-setup.exe" in out
    assert str(module.RELEASE_DIR) in out


def test_build_script_version_matches_backend_pyproject() -> None:
    module = _load_script("build_setup_exe_version_under_test", BUILD_SCRIPT)

    version = module.backend_version()
    pyproject = (REPO_ROOT / "backend" / "pyproject.toml").read_text(encoding="utf-8")

    assert version
    assert f'version = "{version}"' in pyproject
