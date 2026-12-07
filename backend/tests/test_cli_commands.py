"""CLI 骨架验收：``koven status/doctor/config/skills/serve``（不联网、不起服务）。

覆盖：

1. ``status`` 在没有 ``gateway/state.json`` 时输出「未运行」且 exit 0（人类可读与 --json 两种）；
2. ``status`` 有 state 但没有 port 时不做网络探活，仍报告运行中；
3. ``doctor`` 能跑完全部检查项并输出 OK/FAIL，不抛 traceback、exit 0；
4. ``config set/get`` 点路径往返，缺失文件自动创建默认骨架；
5. ``config get`` 对 ``.env`` / token / secret 类 key 一律拒绝（exit 2，不打印值）；
6. ``skills list`` 同时列出用户目录与包内置技能；
7. ``serve`` 在「非回环 host 且无 token」时 exit 2（在 import uvicorn / bind 之前拒绝）；
8. ``setup`` 末尾自动装桌面壳：默认最新 Release / ``--no-desktop`` / ``--desktop-from`` 本地包；
   同版本跳过、旧版换新、桌面壳失败只告警（setup 仍 exit 0）。
   Node 运行时由 ``_stub_setup_node`` 打桩（真实下载/解压/校验见 ``test_node_runtime.py``）。
"""

from __future__ import annotations

import json
import os
import sys
import zipfile
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest

from koven import __version__, cli, server_main
from koven.storage.paths import default_home


@pytest.fixture()
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """每个用例一个隔离数据根；既不碰真实 %LOCALAPPDATA%，也不碰仓库 .tmp。"""

    target = tmp_path / "koven-home"
    monkeypatch.setenv("KOVEN_HOME", str(target))
    return target


def test_status_without_state_reports_not_running(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = cli.main(["status"])

    captured = capsys.readouterr()
    assert code == 0
    assert "未运行" in captured.out
    assert "state.json" in captured.out
    assert not home.exists()  # status 只读，不应顺手创建数据目录


def test_status_without_state_json(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = cli.main(["status", "--json"])

    captured = capsys.readouterr()
    assert code == 0
    payload = json.loads(captured.out)
    assert payload["running"] is False
    assert payload["served_projects"] == [] and payload["active_runs"] == []
    assert payload["state_path"].endswith(str(Path("gateway") / "state.json"))


def test_status_reads_state_without_probing_when_no_port(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state_path = home / "gateway" / "state.json"
    state_path.parent.mkdir(parents=True)
    state_path.write_text(
        json.dumps(
            {
                "pid": 4321,
                "host": "127.0.0.1",
                "version": __version__,
                "active_runs": ["run-1"],
                "served_projects": ["E:/repo-a"],
            }
        ),
        encoding="utf-8",
    )

    code = cli.main(["status", "--json"])

    captured = capsys.readouterr()
    assert code == 0
    payload = json.loads(captured.out)
    assert payload["running"] is True
    assert payload["healthy"] is False
    assert payload["health"]["status"] == "skipped"
    assert payload["active_runs"] == ["run-1"]
    assert payload["served_projects"] == ["E:/repo-a"]


def test_status_never_prints_state_token(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    token = "deadbeef" * 8
    state_path = home / "gateway" / "state.json"
    state_path.parent.mkdir(parents=True)
    state_path.write_text(
        json.dumps({"pid": 1, "host": "127.0.0.1", "version": __version__, "token": token}),
        encoding="utf-8",
    )

    assert cli.main(["status", "--json"]) == 0

    captured = capsys.readouterr()
    assert token not in captured.out + captured.err
    assert "token" not in captured.out.lower()


def test_doctor_runs_all_checks_without_traceback(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = cli.main(["doctor"])

    captured = capsys.readouterr()
    assert code == 0
    text = captured.out + captured.err
    for label in ("数据目录可写", "内置配置文件", ".env 密钥文件", "ripgrep", "git", "端口"):
        assert label in text
    assert "[OK]" in text
    assert ("[OK]" in text) or ("[FAIL]" in text)
    assert "Traceback" not in text
    # 播种后应为 OK；若播种失败必须如实列出缺的文件名（两种都算如实，不许静默通过）。
    assert ("3 个内置 JSON 齐全" in text) or ("provider_presets.json" in text)


def test_doctor_json_shape(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = cli.main(["doctor", "--json"])

    captured = capsys.readouterr()
    assert code == 0
    payload = json.loads(captured.out)
    names = [row["name"] for row in payload["checks"]]
    assert names == [
        "数据目录可写",
        "内置配置文件",
        "家目录文件",
        "config.yaml",
        ".env 密钥文件",
        "ripgrep",
        "git",
        "端口",
        "浏览器运行时",
        "uv 运行时",
        "Python 运行时",
        "uv 工具环境",
        "koven 命令目录",
    ]
    assert all(row["status"] in {"OK", "FAIL"} for row in payload["checks"])


def test_doctor_prints_managed_toolchain_paths(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """doctor 必须打印四条自管路径：uv / Python / uv tool venv / koven 命令。"""

    code = cli.main(["doctor"])
    out = capsys.readouterr().out

    assert code == 0
    for path in (
        home / "runtime" / "uv",
        home / "runtime" / "python",
        home / "runtime" / "uv-tools",
        home / "bin",
    ):
        assert str(path) in out, f"doctor 没打印 {path}：{out}"


def test_config_set_get_roundtrip(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["config", "set", "model.default", "test-model-1"]) == 0
    assert cli.main(["config", "get", "model.default"]) == 0

    captured = capsys.readouterr()
    assert "test-model-1" in captured.out
    config_path = home / "config.yaml"
    assert config_path.is_file()
    assert "model:" in config_path.read_text(encoding="utf-8")


def test_config_get_does_not_create_config_on_missing(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """只读命令零副作用：缺文件时如实报「未设置」，不得顺手播种 config.yaml。"""

    code = cli.main(["config", "get", "gateway.port"])

    captured = capsys.readouterr()
    assert code == 1
    assert "未设置" in captured.err
    assert not (home / "config.yaml").exists()


def test_config_set_parses_yaml_scalars(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["config", "set", "gateway.port", "9001"]) == 0
    assert cli.main(["config", "get", "gateway.port"]) == 0
    assert "9001" in capsys.readouterr().out


def test_config_allows_non_secret_token_named_keys(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # ``max_tokens`` 含 token 字样但不是密钥，不能被误杀。
    assert cli.main(["config", "set", "model.max_tokens", "4096"]) == 0
    assert cli.main(["config", "get", "model.max_tokens"]) == 0
    assert "4096" in capsys.readouterr().out


@pytest.mark.parametrize("key", [".env", "env", "secrets.api_key", "model.token", "provider.api-key"])
def test_config_get_rejects_secret_keys(
    home: Path, capsys: pytest.CaptureFixture[str], key: str
) -> None:
    code = cli.main(["config", "get", key])

    captured = capsys.readouterr()
    assert code == 2
    assert "Traceback" not in captured.err
    assert "拒绝" in captured.err or "非法" in captured.err


def test_config_set_rejects_secret_keys(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = cli.main(["config", "set", "api_key", "sk-should-not-be-written"])

    captured = capsys.readouterr()
    assert code == 2
    assert "sk-should-not-be-written" not in captured.out + captured.err
    config_path = home / "config.yaml"
    if config_path.exists():
        assert "sk-should-not-be-written" not in config_path.read_text(encoding="utf-8")


def test_skills_list_includes_user_and_bundled(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    user_skill = home / "skills" / "my-local-skill"
    user_skill.mkdir(parents=True)
    (user_skill / "SKILL.md").write_text("---\nname: my-local-skill\n---\n", encoding="utf-8")

    code = cli.main(["skills", "list", "--json"])

    captured = capsys.readouterr()
    assert code == 0
    payload = json.loads(captured.out)
    rows = {row["name"]: row for row in payload["skills"]}
    assert rows["my-local-skill"]["source"] == "user"
    assert rows["my-local-skill"]["path"].endswith("my-local-skill")
    assert rows["koven"]["source"] == "bundled"


def test_skills_list_human_output(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (home / "skills" / "demo-skill").mkdir(parents=True)
    assert cli.main(["skills", "list"]) == 0
    out = capsys.readouterr().out
    assert "demo-skill" in out and "bundled" in out


def test_serve_rejects_non_loopback_without_token(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = cli.main(["serve", "--host", "0.0.0.0", "--port", "8765"])

    captured = capsys.readouterr()
    assert code == 2
    assert "token" in captured.err.lower() or "回环" in captured.err
    assert "Traceback" not in captured.err
    assert not (home / "gateway" / "state.json").exists()


def test_serve_rejects_bad_token_file(home: Path, capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    token_file = tmp_path / "token.txt"
    token_file.write_text("not-a-hex-token", encoding="utf-8")

    code = cli.main(["serve", "--host", "0.0.0.0", "--token-file", str(token_file)])

    captured = capsys.readouterr()
    assert code == 2
    assert "hex" in captured.err
    assert "not-a-hex-token" not in captured.err


# ---------------------------------------------------------------------------
# serve 参数矩阵：监听地址与 token 文件的安全边界（不起服务，只验解析 + 校验）
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "::1"])
def test_serve_validate_accepts_loopback_without_token(host: str) -> None:
    """回环地址允许不带 token：token 由 CLI 现场生成写进 state（仅本机可读）。"""
    args = cli.build_parser().parse_args(["serve", "--host", host, "--port", "8765"])

    assert cli._validate_serve(args) == (host, 8765, None, None)


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "192.168.1.20", "gateway.internal"])
def test_serve_validate_rejects_every_non_loopback_without_token(host: str) -> None:
    """任何非回环地址（IPv4/IPv6 通配、局域网 IP、主机名）都必须先有 token。"""
    args = cli.build_parser().parse_args(["serve", "--host", host])

    with pytest.raises(cli.CliUsageError) as excinfo:
        cli._validate_serve(args)

    message = str(excinfo.value)
    assert "--token-file" in message
    assert "回环" in message


def test_serve_validate_rejects_blank_host() -> None:
    args = cli.build_parser().parse_args(["serve", "--host", "  "])

    with pytest.raises(cli.CliUsageError) as excinfo:
        cli._validate_serve(args)

    assert "不能为空" in str(excinfo.value)


def test_serve_validate_reads_padded_token_file(tmp_path: Path) -> None:
    """token 文件常带首尾空白/换行；读入后 strip，非回环地址据此放行。"""
    token = "ab" * 32
    token_file = tmp_path / "token"
    token_file.write_text(f"  {token}\n", encoding="utf-8")
    args = cli.build_parser().parse_args(
        ["serve", "--host", "0.0.0.0", "--port", "0", "--token-file", str(token_file)]
    )

    host, port, parsed, path = cli._validate_serve(args)

    assert (host, port, parsed) == ("0.0.0.0", 0, token)
    assert path == token_file


def test_serve_validate_rejects_empty_token_file(tmp_path: Path) -> None:
    """空 token 文件等于没给 token：非回环地址必须拒启。"""
    token_file = tmp_path / "token"
    token_file.write_text("\n", encoding="utf-8")
    args = cli.build_parser().parse_args(
        ["serve", "--host", "0.0.0.0", "--token-file", str(token_file)]
    )

    with pytest.raises(cli.CliUsageError) as excinfo:
        cli._validate_serve(args)

    assert "hex" in str(excinfo.value)


# ---------------------------------------------------------------------------
# setup-browser：浏览器安装不能依赖 pip 一定存在（uv 建的 venv 就没有 pip）
# ---------------------------------------------------------------------------


def _stub_playwright_version(monkeypatch: pytest.MonkeyPatch, versions: list[str]) -> None:
    """按调用顺序返回版本；空串表示「还没装」。最后一项后续调用保持不变。"""

    calls = {"index": 0}

    def fake(python: str, env: dict[str, str]) -> str:
        index = min(calls["index"], len(versions) - 1)
        calls["index"] += 1
        return versions[index]

    monkeypatch.setattr(cli, "_playwright_version", fake)


def _stub_install_step(
    monkeypatch: pytest.MonkeyPatch,
    decide: Callable[[list[str]], tuple[int, str]],
) -> list[list[str]]:
    """替换真实子进程执行器：记录命令；Chromium 步骤在浏览器目录落一个假文件。

    这样测试不会真的联网装包，且仍能验证「命令顺序 / 错误摘要 / 退出码」。
    """

    recorded: list[list[str]] = []

    def fake(command: Sequence[str], env: dict[str, str]) -> tuple[int, str]:
        argv = [str(part) for part in command]
        recorded.append(argv)
        if "chromium" in argv:
            browser_dir = Path(env["PLAYWRIGHT_BROWSERS_PATH"])
            (browser_dir / "chromium-fake.txt").write_text("fake", encoding="utf-8")
            return 0, ""
        return decide(argv)

    monkeypatch.setattr(cli, "_run_install_step", fake)
    return recorded


def test_setup_browser_falls_back_to_ensurepip_when_pip_missing(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """没有 pip 时用 ensurepip 补上 pip，再装 playwright（不再直接失败）。"""

    _stub_playwright_version(monkeypatch, ["", "1.50.0"])
    pip_calls = {"count": 0}

    def decide(argv: list[str]) -> tuple[int, str]:
        if argv[1:3] == ["-m", "ensurepip"]:
            return 0, ""
        if argv[1:3] == ["-m", "pip"]:
            pip_calls["count"] += 1
            if pip_calls["count"] == 1:  # 第一次：venv 里确实没有 pip
                return 1, "No module named pip"
            return 0, ""  # ensurepip 之后 pip 可用
        raise AssertionError(f"未预期的安装命令：{argv}")

    recorded = _stub_install_step(monkeypatch, decide)
    code = cli.main(["setup-browser"])

    captured = capsys.readouterr()
    assert code == 0
    assert pip_calls["count"] == 2
    assert any(argv[1:3] == ["-m", "ensurepip"] for argv in recorded)
    manifest = home / "runtime" / "browser.json"
    assert manifest.is_file()
    assert json.loads(manifest.read_text(encoding="utf-8"))["version"] == "1.50.0"
    assert "No module named pip" in captured.err  # 真实错误摘要要留下，不吞掉


def test_setup_browser_reports_real_errors_and_three_commands_when_all_paths_fail(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """pip / ensurepip / uv 全失败：打印三条路径的真实原因 + 三条可复制命令。"""

    _stub_playwright_version(monkeypatch, [""])

    def decide(argv: list[str]) -> tuple[int, str]:
        if argv[0] == "uv":
            return 1, "FileNotFoundError: uv 不在 PATH"
        if argv[1:3] == ["-m", "ensurepip"]:
            return 1, "No module named ensurepip"
        return 1, "No module named pip"

    recorded = _stub_install_step(monkeypatch, decide)
    code = cli.main(["setup-browser"])

    captured = capsys.readouterr()
    text = captured.out + captured.err
    assert code == 1
    assert len(recorded) == 3  # pip、ensurepip、uv 各试一次，不额外重试
    assert "No module named pip" in text
    assert "No module named ensurepip" in text
    assert "uv 不在 PATH" in text
    # 三条命令必须一次性全部打印，用户可以直接复制。
    assert "-m pip install" in text
    assert "-m ensurepip --upgrade" in text and "&&" in text
    assert "uv pip install --python" in text
    assert not (home / "runtime" / "browser.json").exists()


def test_setup_browser_uses_uv_when_pip_and_ensurepip_unavailable(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """pip/ensurepip 都不可用但 uv 在：用 ``uv pip install --python`` 装成功。"""

    _stub_playwright_version(monkeypatch, ["", "1.51.0"])

    def decide(argv: list[str]) -> tuple[int, str]:
        if argv[0] == "uv":
            return 0, ""
        if argv[1:3] == ["-m", "ensurepip"]:
            return 1, "No module named ensurepip"
        return 1, "No module named pip"

    recorded = _stub_install_step(monkeypatch, decide)
    code = cli.main(["setup-browser"])

    assert code == 0
    uv_calls = [argv for argv in recorded if argv[0] == "uv"]
    assert uv_calls == [
        ["uv", "pip", "install", "--python", sys.executable, cli.PLAYWRIGHT_REQUIREMENT]
    ]
    assert (home / "runtime" / "browser.json").is_file()


def test_setup_browser_skips_install_when_playwright_already_present(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """已装 playwright 时不得再跑任何安装命令，只补 Chromium。"""

    _stub_playwright_version(monkeypatch, ["1.55.0"])

    def decide(argv: list[str]) -> tuple[int, str]:
        raise AssertionError(f"已安装 playwright 却仍在安装：{argv}")

    recorded = _stub_install_step(monkeypatch, decide)
    code = cli.main(["setup-browser"])

    captured = capsys.readouterr()
    assert code == 0
    assert [argv for argv in recorded if "pip" in argv] == []
    assert any("chromium" in argv for argv in recorded)
    assert "skipped" in captured.out


# ---------------------------------------------------------------------------
# setup：桌面壳并进一次安装（复用 desktop install/update，不联网、不建真快捷方式）
# ---------------------------------------------------------------------------


def _make_unpacked(root: Path, version: str, *, marker: str = "v1") -> Path:
    """造一个最小 electron win-unpacked 目录（主程序 + resources + 版本文件）。"""

    root.mkdir(parents=True, exist_ok=True)
    (root / "Koven.exe").write_bytes(b"MZ fake electron main " + marker.encode("utf-8"))
    (root / "resources").mkdir(exist_ok=True)
    (root / "resources" / "app.asar").write_bytes(b"asar-" + marker.encode("utf-8"))
    (root / "version").write_text(version, encoding="utf-8")
    return root


def _make_unpacked_zip(tmp_path: Path, version: str) -> Path:
    """把 win-unpacked 目录打成 ``koven-desktop-<ver>-win-x64-unpacked.zip``（带一层目录）。"""

    root = _make_unpacked(tmp_path / f"src-{version}" / "win-unpacked", version, marker=version)
    archive = tmp_path / f"koven-desktop-{version}-win-x64-unpacked.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        for path in sorted(root.rglob("*")):
            bundle.write(path, path.relative_to(root.parent).as_posix())
    return archive


def _stub_setup_browser(monkeypatch: pytest.MonkeyPatch) -> None:
    """setup 的浏览器段替换成假安装：只落 browser.json / 浏览器目录，绝不联网装包。"""

    def fake(args: object) -> int:
        home = cli._home(args)  # type: ignore[arg-type]
        browser_dir, manifest = cli._browser_paths(home)
        browser_dir.mkdir(parents=True, exist_ok=True)
        (browser_dir / "chromium-fake.txt").write_text("fake", encoding="utf-8")
        manifest.write_text(
            json.dumps({"version": "1.55.0", "path": str(browser_dir)}), encoding="utf-8"
        )
        return 0

    monkeypatch.setattr(cli, "_cmd_setup_browser", fake)


def _stub_setup_node(monkeypatch: pytest.MonkeyPatch) -> None:
    """setup 默认会装 Node 运行时：这里换成不联网的假安装。

    本文件的用例只关心桌面壳那一段；Node 自身的下载/解压/校验在
    ``test_node_runtime.py`` 里用假 zip/tar.gz 覆盖，不能在这里联网下 30MB。
    """

    def fake(args: object) -> int:
        home = cli._home(args)  # type: ignore[arg-type]
        node_dir = home / "runtime" / "node"
        node_dir.mkdir(parents=True, exist_ok=True)
        (node_dir / "node.exe").write_text("fake node", encoding="utf-8")
        (home / "runtime" / "node.json").write_text(
            json.dumps({"version": "22.11.0", "path": str(node_dir)}), encoding="utf-8"
        )
        print("Node 运行时：已安装 22.11.0，跳过（测试桩）")
        return 0

    monkeypatch.setattr(cli, "_cmd_setup_node", fake)


def _stub_shortcut(monkeypatch: pytest.MonkeyPatch) -> None:
    """不真的调 powershell 建 .lnk（测试不得写用户桌面）。"""

    monkeypatch.setattr(
        cli, "_create_desktop_shortcut", lambda exe: Path(exe).parent / "Koven.lnk"
    )


def _desktop_manifest(home: Path) -> dict:
    return json.loads((home / "desktop" / "desktop.json").read_text(encoding="utf-8"))


def test_setup_installs_desktop_from_latest_release_by_default(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """默认路径：Browser 之后从 GitHub Release latest 拉桌面壳，装进同一个 home。"""

    _stub_setup_browser(monkeypatch)
    _stub_setup_node(monkeypatch)
    _stub_shortcut(monkeypatch)
    archive = _make_unpacked_zip(tmp_path, "1.2.3")
    requested: list[str] = []

    def fake_download(requested_version: str, work: Path) -> tuple[Path, str, str]:
        requested.append(requested_version)
        return archive, "1.2.3", "anonymous"

    monkeypatch.setattr(cli, "_download_desktop_archive", fake_download)

    code = cli.main(["setup"])

    out = capsys.readouterr().out
    assert code == 0
    assert requested == [""]  # 空串 = GitHub Release latest，不带版本过滤
    app_dir = home / "desktop" / "app"
    assert (app_dir / "Koven.exe").is_file()
    assert _desktop_manifest(home)["version"] == "1.2.3"
    # 浏览器与桌面都落在同一个 --home 下，不写默认位置。
    assert (home / "runtime" / "browser.json").is_file()
    assert "desktop" in out and "1.2.3" in out
    assert str(app_dir) in out
    assert "Koven setup complete" in out


def test_setup_no_desktop_skips_desktop_install(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--no-desktop``：完全不进桌面安装逻辑，家目录/.env/浏览器照常。"""

    _stub_setup_browser(monkeypatch)
    _stub_setup_node(monkeypatch)

    def must_not_install(*_args: object, **_kwargs: object) -> int:
        raise AssertionError("--no-desktop 不得安装桌面壳")

    monkeypatch.setattr(cli, "_install_or_update_desktop", must_not_install)

    code = cli.main(["setup", "--no-desktop"])

    out = capsys.readouterr().out
    assert code == 0
    assert "skipped (--no-desktop)" in out
    assert not (home / "desktop").exists()
    assert (home / "runtime" / "browser.json").is_file()
    assert "Koven setup complete" in out


def test_setup_skips_when_same_desktop_version_already_installed(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """已装同版本：第二次 setup 只提示跳过，绝不覆盖已有安装。"""

    _stub_setup_browser(monkeypatch)
    _stub_setup_node(monkeypatch)
    _stub_shortcut(monkeypatch)
    first = _make_unpacked(tmp_path / "first" / "win-unpacked", "1.0.0", marker="first")
    assert cli.main(["setup", "--desktop-from", str(first)]) == 0
    capsys.readouterr()

    # 同版本但内容不同：若被覆盖，主程序字节会变。
    second = _make_unpacked(tmp_path / "second" / "win-unpacked", "1.0.0", marker="second")
    code = cli.main(["setup", "--desktop-from", str(second)])

    out = capsys.readouterr().out
    assert code == 0
    assert "already at 1.0.0" in out and "skipped" in out
    assert (home / "desktop" / "app" / "Koven.exe").read_bytes() == (
        b"MZ fake electron main first"
    )


def test_setup_replaces_older_desktop_without_prompt(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """已装旧版：setup 按 update 语义直接换新，不需要用户加 --force/确认。"""

    _stub_setup_browser(monkeypatch)
    _stub_setup_node(monkeypatch)
    _stub_shortcut(monkeypatch)
    old = _make_unpacked(tmp_path / "old" / "win-unpacked", "1.0.0", marker="old")
    new = _make_unpacked(tmp_path / "new" / "win-unpacked", "2.0.0", marker="new")
    assert cli.main(["setup", "--desktop-from", str(old)]) == 0
    capsys.readouterr()

    code = cli.main(["setup", "--desktop-from", str(new)])

    out = capsys.readouterr().out
    assert code == 0
    record = _desktop_manifest(home)
    assert record["version"] == "2.0.0"
    assert record["previous_version"] == "1.0.0"
    assert (home / "desktop" / "app" / "Koven.exe").read_bytes() == (
        b"MZ fake electron main new"
    )
    assert "2.0.0" in out


def test_setup_desktop_failure_warns_but_exits_zero(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """坏来源：桌面壳失败只告警 + 给重试命令，家目录/.env/浏览器不回滚，exit 0。"""

    _stub_setup_browser(monkeypatch)
    _stub_setup_node(monkeypatch)
    broken = tmp_path / "broken" / "win-unpacked"
    broken.mkdir(parents=True)  # 没有 Koven.exe，无法安装

    code = cli.main(["setup", "--desktop-from", str(broken)])

    captured = capsys.readouterr()
    assert code == 0
    assert "desktop install failed" in captured.err
    assert "no rollback" in captured.err
    assert "koven setup --home" in captured.err
    assert "koven desktop install" in captured.err
    assert "Koven setup complete (partial" in captured.out
    assert (home / "runtime" / "browser.json").is_file()
    assert (home / "config.yaml").is_file()
    assert not (home / "desktop" / "app").exists()


def test_setup_survives_desktop_network_failure(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """网络失败（默认 GitHub 下载抛 CliUsageError）不得把 setup 变成失败退出。"""

    _stub_setup_browser(monkeypatch)
    _stub_setup_node(monkeypatch)

    def fail_download(requested_version: str, work: Path) -> tuple[Path, str, str]:
        raise cli.CliUsageError("无法连接 GitHub API（连接超时）")

    monkeypatch.setattr(cli, "_download_desktop_archive", fail_download)

    code = cli.main(["setup"])

    captured = capsys.readouterr()
    assert code == 0
    assert "无法连接 GitHub API" in captured.err
    assert "koven setup --home" in captured.err
    assert (home / "runtime" / "browser.json").is_file()


def test_setup_installs_desktop_from_local_zip(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--desktop-from <zip>``：直接用本地包，绝不触发 GitHub 下载。"""

    _stub_setup_browser(monkeypatch)
    _stub_setup_node(monkeypatch)
    _stub_shortcut(monkeypatch)
    archive = _make_unpacked_zip(tmp_path, "3.4.5")

    def must_not_download(*_args: object, **_kwargs: object) -> tuple[Path, str, str]:
        raise AssertionError("--desktop-from 不得联网下载")

    monkeypatch.setattr(cli, "_download_desktop_archive", must_not_download)

    code = cli.main(["setup", "--desktop-from", str(archive)])

    out = capsys.readouterr().out
    assert code == 0
    record = _desktop_manifest(home)
    assert record["version"] == "3.4.5"
    assert record["source_kind"] == "zip"
    assert (home / "desktop" / "app" / "Koven.exe").is_file()
    assert "3.4.5" in out


def test_default_home_uses_dot_koven_on_posix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When KOVEN_HOME/LOCALAPPDATA/XDG_DATA_HOME are unset on POSIX, default home is ~/.koven."""

    fake_user_home = tmp_path / "ubuntu-home"
    fake_user_home.mkdir()
    monkeypatch.delenv("KOVEN_HOME", raising=False)
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.setenv("HOME", str(fake_user_home))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_user_home))
    monkeypatch.setattr(os, "name", "posix")

    expected = fake_user_home / ".koven"
    assert default_home() == expected
    assert cli.platform_install_home() == expected
    assert server_main._platform_install_home() == expected

