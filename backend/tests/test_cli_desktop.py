"""``koven desktop`` 验收：CLI 装桌面壳（不联网、不建真实快捷方式）。

覆盖（卡片要求的六项 + 两个安全边界）：

1. ``install --from <已解压目录>``：解到 ``<home>/desktop/app``，写 ``desktop.json``；
2. ``install --from <zip>``：zip 里带 ``win-unpacked/`` 一层也能定位；
3. 重复 ``install`` 同版本幂等：exit 0、``installed_at`` 不变、不产生多余目录；
4. ``update`` 失败保留旧版：新来源没有主程序 → exit 2，旧版本/旧主程序原样；
5. ``status`` 未安装时明确说「未安装」，``path`` 给脚本输出安装路径；
6. 下载探测链：匿名（公开仓库，无 gh/token 也能装）→ gh（本机登录）→
   GITHUB_TOKEN；任一路失败降级下一路，三条都不通时报三条可复制命令；
7. ``install`` 拒绝用不同版本覆盖（提示改用 update）；``update`` 成功后记
   ``previous_version``；
8. zip 内的越界路径（``../evil.exe``）被拒绝，不落到数据根之外。
9. 版本来源：产物 ``koven-version.json`` → zip 文件名 ``koven-desktop-<ver>-...`` →
   「未知」；未知时不假装同版本，update 明确要求 ``--force``。

所有安装都带 ``--no-shortcut``：测试不碰真实桌面，也不起 powershell。
网络路径全部用假的 urlopen / 假 gh，不发起真实请求。
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import pytest

from koven import cli



@pytest.fixture()
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """隔离数据根；``status`` 必须保持只读，所以不预先创建。"""

    target = tmp_path / "koven-home"
    monkeypatch.setenv("KOVEN_HOME", str(target))
    return target


def _make_unpacked(root: Path, version: str, *, exe_name: str = "Koven.exe", marker: str = "v1") -> Path:
    """造一个最小的 electron win-unpacked 目录（主程序 + resources + 版本文件）。"""

    root.mkdir(parents=True, exist_ok=True)
    (root / exe_name).write_bytes(b"MZ fake electron main " + marker.encode("utf-8"))
    (root / "resources").mkdir(exist_ok=True)
    (root / "resources" / "app.asar").write_bytes(b"asar-" + marker.encode("utf-8"))
    (root / "version").write_text(version, encoding="utf-8")
    return root


def _make_zip(archive: Path, version: str, *, wrap: str = "win-unpacked") -> Path:
    """把 unpacked 目录打成 zip；``wrap`` 控制是否多一层目录。"""

    archive.parent.mkdir(parents=True, exist_ok=True)
    prefix = f"{wrap}/" if wrap else ""
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr(f"{prefix}Koven.exe", b"MZ fake electron main zip")
        bundle.writestr(f"{prefix}resources/app.asar", b"asar-zip")
        bundle.writestr(f"{prefix}version", version)
        bundle.writestr(f"{prefix}locales/zh-CN.pak", b"pak")
    return archive


def _manifest(home: Path) -> dict:
    return json.loads((home / "desktop" / "desktop.json").read_text(encoding="utf-8"))


def _write_artifact_zip(archive: Path, *, version_file: dict | None = None) -> Path:
    """造 release 形态的 zip；``version_file`` 非空才写 ``win-unpacked/koven-version.json``。

    与 ``scripts/build_installer.py`` 的产物一致：版本文件在 ``win-unpacked`` 根
    （zip 里多一层目录），不带任何旧版 ``version`` 文本文件。
    """

    archive.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr("win-unpacked/Koven.exe", b"MZ fake electron main artifact")
        bundle.writestr("win-unpacked/resources/app.asar", b"asar-artifact")
        if version_file is not None:
            bundle.writestr(
                "win-unpacked/koven-version.json",
                json.dumps(version_file, ensure_ascii=False),
            )
    return archive


def _artifact_meta(version: str, **extra: object) -> dict:
    meta = {
        "product": "koven-desktop",
        "version": version,
        "build_time": "2026-12-04T10:00:00+0800",
        "git_sha": "0123456789abcdef0123456789abcdef01234567",
        "git_short": "0123456",
    }
    meta.update(extra)
    return meta


def _release_payload(archive: Path, tag: str) -> dict:
    """构造 GitHub Release JSON；size 与真实 zip 一致，走完完整性校验。"""

    data = archive.read_bytes()
    return {
        "tag_name": tag,
        "assets": [
            {
                "name": archive.name,
                "size": len(data),
                "browser_download_url": f"https://github.invalid/{archive.name}",
            }
        ],
    }


class _FakeResponse:
    """urlopen 的最小替身：支持 ``with`` 与 ``read``（json.load / copyfileobj 都要）。"""

    def __init__(self, payload: bytes) -> None:
        self._buffer = io.BytesIO(payload)

    def read(self, size: int = -1) -> bytes:
        return self._buffer.read(size)

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *_exc: object) -> bool:
        return False


def _fake_urlopen(release: dict, archive: Path, calls: list[urllib.request.Request]):
    """API URL 返回 JSON，asset URL 返回 zip 字节；记录每个 Request 供断言。"""

    def fake(request, timeout=None):  # noqa: ANN001, ARG001 - 模拟 urlopen 签名
        url = request.full_url
        calls.append(request)
        if "/releases" in url:
            return _FakeResponse(json.dumps(release).encode("utf-8"))
        return _FakeResponse(archive.read_bytes())

    return fake


def _no_gh(monkeypatch: pytest.MonkeyPatch) -> None:
    real_which = cli.shutil.which
    monkeypatch.setattr(cli.shutil, "which", lambda name: None if name == "gh" else real_which(name))


def _fake_gh(
    monkeypatch: pytest.MonkeyPatch,
    *,
    logged_in: bool,
    archive: Path,
    tag: str,
    download_fails: bool = False,
) -> list[list[str]]:
    """假 gh：auth status / release view / release download 都返回可控输出。"""

    real_which = cli.shutil.which
    monkeypatch.setattr(
        cli.shutil, "which", lambda name: "C:/fake/gh.exe" if name == "gh" else real_which(name)
    )
    calls: list[list[str]] = []

    def fake_run(cmd, **_kwargs):  # noqa: ANN001 - 模拟 subprocess.run 签名
        calls.append(list(cmd))
        args = list(cmd[1:])
        repo = f"{cli.DESKTOP_REPO_OWNER}/{cli.DESKTOP_REPO_NAME}"
        if args[:2] in (["release", "view"], ["release", "list"], ["release", "download"]):
            assert "-R" in args and args[args.index("-R") + 1] == repo, f"gh 未指向发布仓库：{args}"
        if args[:2] == ["auth", "status"]:
            if logged_in:
                return subprocess.CompletedProcess(cmd, 0, "Logged in to github.com", "")
            return subprocess.CompletedProcess(
                cmd, 1, "", "You are not logged into any GitHub hosts. Run gh auth login"
            )
        if args[:2] == ["release", "list"]:
            return subprocess.CompletedProcess(cmd, 0, json.dumps([{"tagName": tag}]), "")
        if args[:2] == ["release", "view"]:
            payload = _release_payload(archive, tag)
            data = json.dumps({"tagName": tag, "assets": payload["assets"]})
            return subprocess.CompletedProcess(cmd, 0, data, "")
        if args[:2] == ["release", "download"]:
            if download_fails:
                return subprocess.CompletedProcess(cmd, 1, "", "HTTP 502: Bad Gateway")
            dest = Path(args[args.index("-D") + 1])
            dest.mkdir(parents=True, exist_ok=True)
            (dest / archive.name).write_bytes(archive.read_bytes())
            return subprocess.CompletedProcess(cmd, 0, "", "")
        raise AssertionError(f"未预期的 gh 调用：{args}")

    monkeypatch.setattr(cli.subprocess, "run", fake_run)
    return calls


def _http_error(url: str, code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(url, code, "error", {}, None)  # type: ignore[arg-type]


def test_install_from_directory(home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    source = _make_unpacked(tmp_path / "build" / "win-unpacked", "1.2.3", marker="dir")

    code = cli.main(["desktop", "install", "--from", str(source), "--no-shortcut"])

    captured = capsys.readouterr()
    assert code == 0, captured.err
    assert "Desktop installed" in captured.out and "1.2.3" in captured.out

    app_dir = home / "desktop" / "app"
    assert (app_dir / "Koven.exe").is_file()
    assert (app_dir / "resources" / "app.asar").read_bytes() == b"asar-dir"
    record = _manifest(home)
    assert record["version"] == "1.2.3"
    assert record["source_kind"] == "dir"
    assert record["download_method"] == "local"
    assert record["source"] == f"dir:{source}"
    assert record["install_dir"] == str(app_dir)
    assert record["previous_version"] is None
    # 临时目录已清理，只剩下 app 与 desktop.json。
    assert sorted(p.name for p in (home / "desktop").iterdir()) == ["app", "desktop.json"]


def test_install_from_zip_with_nested_win_unpacked(home: Path, tmp_path: Path) -> None:
    archive = _make_zip(tmp_path / "dist" / "Koven-2.0.0-x64-unpacked.zip", "2.0.0")

    code = cli.main(["desktop", "install", "--from", str(archive), "--no-shortcut"])

    assert code == 0
    app_dir = home / "desktop" / "app"
    assert (app_dir / "Koven.exe").read_bytes() == b"MZ fake electron main zip"
    assert (app_dir / "locales" / "zh-CN.pak").is_file()
    assert not (app_dir / "win-unpacked").exists()  # 没有把外层目录一起搬进去
    record = _manifest(home)
    assert record["version"] == "2.0.0"
    assert record["source_kind"] == "zip"


def test_repeat_install_same_version_is_idempotent(
    home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = _make_unpacked(tmp_path / "win-unpacked", "3.1.0")
    assert cli.main(["desktop", "install", "--from", str(source), "--no-shortcut"]) == 0
    first = _manifest(home)

    code = cli.main(["desktop", "install", "--from", str(source), "--no-shortcut"])

    captured = capsys.readouterr()
    assert code == 0
    assert "already at" in captured.out and "skipped" in captured.out
    second = _manifest(home)
    assert second["installed_at"] == first["installed_at"]  # 没有重装/重写
    assert sorted(p.name for p in (home / "desktop").iterdir()) == ["app", "desktop.json"]


def test_update_failure_keeps_old_version(home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    old = _make_unpacked(tmp_path / "old" / "win-unpacked", "1.0.0", marker="old")
    assert cli.main(["desktop", "install", "--from", str(old), "--no-shortcut"]) == 0
    before = _manifest(home)
    app_dir = home / "desktop" / "app"

    # 新来源里没有主程序：校验阶段就该失败，旧版本一点没动。
    broken = tmp_path / "broken" / "win-unpacked"
    (broken / "resources").mkdir(parents=True)
    (broken / "version").write_text("9.9.9", encoding="utf-8")

    code = cli.main(["desktop", "update", "--from", str(broken), "--no-shortcut"])

    captured = capsys.readouterr()
    assert code == 2
    assert "missing desktop executable" in captured.err
    assert _manifest(home) == before
    assert (app_dir / "Koven.exe").read_bytes() == b"MZ fake electron main old"
    assert sorted(p.name for p in (home / "desktop").iterdir()) == ["app", "desktop.json"]


def test_status_and_path_when_not_installed(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["desktop", "status"]) == 0
    out = capsys.readouterr().out
    assert "not installed" in out
    assert str(home / "desktop" / "app") in out
    assert not home.exists()  # status 只读

    assert cli.main(["desktop", "status", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["installed"] is False
    assert payload["version"] is None
    assert payload["path"] == str(home / "desktop" / "app")

    assert cli.main(["desktop", "path"]) == 0
    printed = capsys.readouterr().out.strip()
    assert printed == str(home / "desktop" / "app")


def test_status_reports_installed_version_and_source(
    home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = _make_unpacked(tmp_path / "win-unpacked", "4.2.0")
    assert cli.main(["desktop", "install", "--from", str(source), "--no-shortcut"]) == 0
    capsys.readouterr()

    assert cli.main(["desktop", "status"]) == 0
    out = capsys.readouterr().out
    assert "Koven desktop" in out and "4.2.0" in out
    assert str(home / "desktop" / "app") in out

    assert cli.main(["desktop", "status", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["installed"] is True
    assert payload["version"] == "4.2.0"
    assert payload["source_kind"] == "dir"
    assert payload["exe"].endswith("Koven.exe")


def test_anonymous_download_works_for_public_release(
    home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """公开仓库：匿名即可装，不碰 gh、不要求 GITHUB_TOKEN。"""

    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    _no_gh(monkeypatch)
    archive = _make_zip(tmp_path / "dist" / "Koven-2.5.0-win-x64-unpacked.zip", "2.5.0")
    requests: list[urllib.request.Request] = []
    monkeypatch.setattr(
        cli.urllib.request, "urlopen", _fake_urlopen(_release_payload(archive, "v2.5.0"), archive, requests)
    )

    code = cli.main(["desktop", "install", "--no-shortcut"])

    captured = capsys.readouterr()
    assert code == 0, captured.err
    assert "method: anonymous" in captured.out
    assert requests and all(req.get_header("Authorization") is None for req in requests)
    record = _manifest(home)
    assert record["version"] == "2.5.0"
    assert record["download_method"] == "anonymous"
    assert (home / "desktop" / "app" / "Koven.exe").is_file()
    # 没走 gh，也没要 token。
    assert "GITHUB_TOKEN" not in captured.err


def test_anonymous_failure_falls_back_to_gh_login(
    home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """private 仓库：匿名 404 → 复用本机 gh 登录下载。"""

    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    archive = _make_zip(tmp_path / "dist" / "Koven-3.0.0-win-x64-unpacked.zip", "3.0.0")
    gh_calls = _fake_gh(monkeypatch, logged_in=True, archive=archive, tag="v3.0.0")

    anonymous_requests: list[urllib.request.Request] = []

    def fail_anonymous(request, timeout=None):  # noqa: ANN001, ARG001
        anonymous_requests.append(request)
        raise _http_error(request.full_url, 404)

    monkeypatch.setattr(cli.urllib.request, "urlopen", fail_anonymous)

    code = cli.main(["desktop", "install", "--no-shortcut"])

    captured = capsys.readouterr()
    assert code == 0, captured.err
    assert "method: gh" in captured.out
    assert any(call[1:3] == ["release", "download"] for call in gh_calls)
    assert anonymous_requests and all(r.get_header("Authorization") is None for r in anonymous_requests)
    record = _manifest(home)
    assert record["download_method"] == "gh"
    assert record["version"] == "3.0.0"
    assert (home / "desktop" / "app" / "Koven.exe").is_file()


def test_gh_explicit_version_resolves_tag_and_downloads(
    home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--version 6.0.0``：gh 用 release list 匹配出 tag，再按 asset 名下载。"""

    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    archive = _make_zip(tmp_path / "dist" / "Koven-6.0.0-win-x64-unpacked.zip", "6.0.0")
    gh_calls = _fake_gh(monkeypatch, logged_in=True, archive=archive, tag="v6.0.0")

    def fail_anonymous(request, timeout=None):  # noqa: ANN001, ARG001
        raise _http_error(request.full_url, 404)

    monkeypatch.setattr(cli.urllib.request, "urlopen", fail_anonymous)

    code = cli.main(["desktop", "install", "--version", "6.0.0", "--no-shortcut"])

    captured = capsys.readouterr()
    assert code == 0, captured.err
    kinds = [call[1:3] for call in gh_calls]
    assert ["release", "list"] in kinds and ["release", "download"] in kinds
    assert _manifest(home)["version"] == "6.0.0"
    assert "method: gh" in captured.out


def test_gh_not_logged_in_falls_back_to_token(
    home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """gh 存在但未登录 → 用 GITHUB_TOKEN 下载，且 token 不进输出。"""

    monkeypatch.setenv("GITHUB_TOKEN", "test-token-not-real")
    archive = _make_zip(tmp_path / "dist" / "Koven-4.1.0-win-x64-unpacked.zip", "4.1.0")
    _fake_gh(monkeypatch, logged_in=False, archive=archive, tag="v4.1.0")

    requests: list[urllib.request.Request] = []
    release = _release_payload(archive, "v4.1.0")

    def fake(request, timeout=None):  # noqa: ANN001, ARG001
        requests.append(request)
        if request.get_header("Authorization") is None:
            raise _http_error(request.full_url, 403)
        if "/releases" in request.full_url:
            return _FakeResponse(json.dumps(release).encode("utf-8"))
        return _FakeResponse(archive.read_bytes())

    monkeypatch.setattr(cli.urllib.request, "urlopen", fake)

    code = cli.main(["desktop", "install", "--no-shortcut"])

    captured = capsys.readouterr()
    assert code == 0, captured.err
    assert "method: token" in captured.out
    assert "gh 未登录" in captured.err
    assert any(r.get_header("Authorization") == "Bearer test-token-not-real" for r in requests)
    assert "test-token-not-real" not in captured.out
    assert "test-token-not-real" not in captured.err
    assert _manifest(home)["download_method"] == "token"


def test_gh_download_failure_falls_back_to_token(
    home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """gh 已登录但下载失败（如 502）→ 仍是 token 路成功，原因写进 stderr。"""

    monkeypatch.setenv("GITHUB_TOKEN", "test-token-not-real")
    archive = _make_zip(tmp_path / "dist" / "Koven-5.0.0-win-x64-unpacked.zip", "5.0.0")
    _fake_gh(monkeypatch, logged_in=True, archive=archive, tag="v5.0.0", download_fails=True)

    release = _release_payload(archive, "v5.0.0")

    def fake(request, timeout=None):  # noqa: ANN001, ARG001
        if request.get_header("Authorization") is None:
            raise _http_error(request.full_url, 404)
        if "/releases" in request.full_url:
            return _FakeResponse(json.dumps(release).encode("utf-8"))
        return _FakeResponse(archive.read_bytes())

    monkeypatch.setattr(cli.urllib.request, "urlopen", fake)

    code = cli.main(["desktop", "install", "--no-shortcut"])

    captured = capsys.readouterr()
    assert code == 0, captured.err
    assert "method: token" in captured.out
    assert "HTTP 502" in captured.err
    assert _manifest(home)["download_method"] == "token"


def test_all_download_paths_fail_with_three_commands(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """匿名被拒 + 无 gh + 无 token：exit 2，给三条可复制命令和真实原因。"""

    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    _no_gh(monkeypatch)

    requests: list[urllib.request.Request] = []

    def fail_anonymous(request, timeout=None):  # noqa: ANN001, ARG001
        requests.append(request)
        raise _http_error(request.full_url, 403)

    monkeypatch.setattr(cli.urllib.request, "urlopen", fail_anonymous)

    code = cli.main(["desktop", "install", "--no-shortcut"])

    captured = capsys.readouterr()
    assert code == 2, captured.out
    assert "匿名" in captured.err and "HTTP 403" in captured.err
    assert "PATH 上找不到 gh" in captured.err
    assert "GITHUB_TOKEN" in captured.err
    assert "curl -fL" in captured.err  # 命令 1：匿名 curl
    assert "gh release download" in captured.err  # 命令 2：gh
    assert "set GITHUB_TOKEN=" in captured.err  # 命令 3：token
    assert "Traceback" not in captured.err
    assert len(requests) == 1 and requests[0].get_header("Authorization") is None
    assert not (home / "desktop").exists()  # 首次安装失败不留下空目录



def test_install_refuses_to_replace_other_version_then_update(
    home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    first = _make_unpacked(tmp_path / "v1" / "win-unpacked", "1.0.0", marker="one")
    second = _make_unpacked(tmp_path / "v2" / "win-unpacked", "2.0.0", marker="two")
    assert cli.main(["desktop", "install", "--from", str(first), "--no-shortcut"]) == 0

    code = cli.main(["desktop", "install", "--from", str(second), "--no-shortcut"])

    captured = capsys.readouterr()
    assert code == 2
    assert "update" in captured.err
    assert _manifest(home)["version"] == "1.0.0"

    code = cli.main(["desktop", "update", "--from", str(second), "--no-shortcut"])

    captured = capsys.readouterr()
    assert code == 0
    assert "Desktop updated" in captured.out and "2.0.0" in captured.out
    record = _manifest(home)
    assert record["version"] == "2.0.0"
    assert record["previous_version"] == "1.0.0"
    app_dir = home / "desktop" / "app"
    assert (app_dir / "Koven.exe").read_bytes() == b"MZ fake electron main two"
    assert sorted(p.name for p in (home / "desktop").iterdir()) == ["app", "desktop.json"]


def test_swap_failure_rolls_back_to_old_version(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """目录替换本身失败（例如 exe 被占用）也必须把旧版本改回去。"""

    old = _make_unpacked(tmp_path / "old" / "win-unpacked", "1.0.0", marker="old")
    new = _make_unpacked(tmp_path / "new" / "win-unpacked", "2.0.0", marker="new")
    assert cli.main(["desktop", "install", "--from", str(old), "--no-shortcut"]) == 0
    before = _manifest(home)
    app_dir = (home / "desktop" / "app").resolve()

    real_replace = os.replace

    def flaky_replace(src, dst, *args, **kwargs):
        if Path(dst).resolve() == app_dir and Path(src).name == "payload":
            raise OSError("模拟 exe 被占用：新目录无法就位")
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(cli.os, "replace", flaky_replace)

    code = cli.main(["desktop", "update", "--from", str(new), "--no-shortcut"])

    captured = capsys.readouterr()
    assert code == 1
    assert "占用" in captured.err or "desktop" in captured.err
    assert _manifest(home) == before
    assert (app_dir / "Koven.exe").read_bytes() == b"MZ fake electron main old"
    leftovers = sorted(p.name for p in (home / "desktop").iterdir())
    assert leftovers == ["app", "desktop.json"]  # 没有 .app.old-* / .desktop-staging-*


def test_zip_slip_entry_is_rejected(home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    archive = tmp_path / "evil.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("../evil.exe", b"MZ evil")
        bundle.writestr("win-unpacked/Koven.exe", b"MZ fake")

    code = cli.main(["desktop", "install", "--from", str(archive), "--no-shortcut"])

    captured = capsys.readouterr()
    assert code == 2
    assert "越界" in captured.err
    assert not (home / "desktop" / "app").exists()
    assert not (home.parent / "evil.exe").exists()


def test_pick_desktop_asset_prefers_win_x64_unpacked_zip() -> None:
    """发布链路产出的 asset 名必须被打分选中（而不是旧 setup/portable）。

    名字与 scripts/build_installer.py 的 ZIP_ARTIFACT_TEMPLATE 一致：
    koven-desktop-<version>-win-x64-unpacked.zip（win +2 / unpacked +2 / x64 +1）。
    """

    release = {
        "tag_name": "v0.1.0",
        "assets": [
            {"name": "Koven-0.1.0-x64-setup.exe", "browser_download_url": "https://x/a"},
            {"name": "Koven-0.1.0-x64-portable.zip", "browser_download_url": "https://x/b"},
            {"name": "koven_agent-0.1.0-py3-none-any.whl", "browser_download_url": "https://x/c"},
            {"name": "koven-desktop-0.1.0-win-x64-unpacked.zip", "browser_download_url": "https://x/d"},
        ],
    }

    picked = cli._pick_desktop_asset(release)

    assert picked["name"] == "koven-desktop-0.1.0-win-x64-unpacked.zip"
    assert picked["browser_download_url"] == "https://x/d"


def test_install_reads_version_and_build_info_from_artifact_file(
    home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """产物自带 ``koven-version.json``：版本与构建信息都来自它，不靠文件名。"""

    archive = _write_artifact_zip(
        tmp_path / "dist" / "desktop-unsigned.zip", version_file=_artifact_meta("8.3.1")
    )

    code = cli.main(["desktop", "install", "--from", str(archive), "--no-shortcut"])

    captured = capsys.readouterr()
    assert code == 0, captured.err
    assert "8.3.1" in captured.out
    record = _manifest(home)
    assert record["version"] == "8.3.1"
    assert record["build_time"] == "2026-12-04T10:00:00+0800"
    assert record["git_sha"].startswith("0123456")
    # 版本文件随产物落到 app/，status 不读 desktop.json 也能给出真实版本。
    assert (home / "desktop" / "app" / "koven-version.json").is_file()

    assert cli.main(["desktop", "status"]) == 0
    out = capsys.readouterr().out
    assert "8.3.1" in out and "0123456" in out

    assert cli.main(["desktop", "status", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["version"] == "8.3.1"
    assert payload["build_time"] == "2026-12-04T10:00:00+0800"


def test_install_falls_back_to_zip_filename_version(
    home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """没有版本文件时用发布名 ``koven-desktop-<ver>-win-x64-unpacked.zip`` 里的版本。"""

    archive = _write_artifact_zip(
        tmp_path / "dist" / "koven-desktop-5.4.0-win-x64-unpacked.zip"
    )

    code = cli.main(["desktop", "install", "--from", str(archive), "--no-shortcut"])

    captured = capsys.readouterr()
    assert code == 0, captured.err
    assert "5.4.0" in captured.out
    assert "未知" not in captured.out and "未知" not in captured.err
    record = _manifest(home)
    assert record["version"] == "5.4.0"
    assert "build_time" not in record  # 文件名只给版本，不编造构建时间


def test_install_without_any_version_marks_unknown_and_update_requires_force(
    home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """产物和文件名都没有版本：如实记「未知」，update 不假装同版本，必须 --force。"""

    archive = _write_artifact_zip(tmp_path / "dist" / "desktop-latest.zip")

    code = cli.main(["desktop", "install", "--from", str(archive), "--no-shortcut"])

    captured = capsys.readouterr()
    assert code == 0, captured.err
    assert cli.DESKTOP_VERSION_UNKNOWN in captured.err
    assert "--force" in captured.err
    assert _manifest(home)["version"] == cli.DESKTOP_VERSION_UNKNOWN

    assert cli.main(["desktop", "status", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["version"] == cli.DESKTOP_VERSION_UNKNOWN

    # 重复安装同一份「无版本」产物：不可比，不能静默当同版本跳过。
    code = cli.main(["desktop", "install", "--from", str(archive), "--no-shortcut"])
    captured = capsys.readouterr()
    assert code == 2
    assert "--force" in captured.err

    # 换成有版本的产物：当前版本未知，比较不可靠，先要求 --force。
    new = _write_artifact_zip(tmp_path / "dist" / "koven-desktop-6.0.0-win-x64-unpacked.zip")
    code = cli.main(["desktop", "update", "--from", str(new), "--no-shortcut"])

    captured = capsys.readouterr()
    assert code == 2
    assert "--force" in captured.err
    assert _manifest(home)["version"] == cli.DESKTOP_VERSION_UNKNOWN  # 旧版没被换掉

    code = cli.main(["desktop", "update", "--from", str(new), "--no-shortcut", "--force"])

    assert code == 0
    record = _manifest(home)
    assert record["version"] == "6.0.0"
    assert record["previous_version"] == cli.DESKTOP_VERSION_UNKNOWN


def test_status_recovers_unknown_manifest_version_from_installed_artifact(
    home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """旧 CLI 装出的 ``desktop.json`` 是「未知」：status/update 用产物里的真实版本。"""

    archive = _write_artifact_zip(
        tmp_path / "dist" / "desktop.zip", version_file=_artifact_meta("7.0.0")
    )
    assert cli.main(["desktop", "install", "--from", str(archive), "--no-shortcut"]) == 0
    capsys.readouterr()

    # 模拟旧版 CLI 留下的现场：安装内容没错，只是 desktop.json 版本记成了「未知」。
    manifest_path = home / "desktop" / "desktop.json"
    record = _manifest(home)
    record["version"] = cli.DESKTOP_VERSION_UNKNOWN
    manifest_path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")

    assert cli.main(["desktop", "status", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["version"] == "7.0.0"

    # 同版本的 update 被识别为同一版本 → 幂等跳过，不再索要 --force。
    same = _write_artifact_zip(
        tmp_path / "dist" / "desktop-again.zip", version_file=_artifact_meta("7.0.0")
    )
    code = cli.main(["desktop", "update", "--from", str(same), "--no-shortcut"])

    captured = capsys.readouterr()
    assert code == 0
    assert "already at" in captured.out and "skipped" in captured.out
    assert _manifest(home)["version"] == cli.DESKTOP_VERSION_UNKNOWN  # 跳过时不重写记录



# ---------------------------------------------------------------------------
# 快捷方式意图：--no-shortcut 装过之后，update 不许偷偷补建
# ---------------------------------------------------------------------------


def _use_temp_desktop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """把 USERPROFILE 指到临时目录，测试不碰真实桌面。"""

    profile = tmp_path / "user"
    desktop = profile / "Desktop"
    desktop.mkdir(parents=True)
    monkeypatch.setenv("USERPROFILE", str(profile))
    return desktop


def _fake_shortcut_factory(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """替身：不跑 powershell，只写一个假 .lnk 并记录调用。"""

    calls: list[Path] = []

    def fake_create(exe: Path) -> Path:
        calls.append(Path(exe))
        lnk = cli._desktop_shortcut_path()
        lnk.parent.mkdir(parents=True, exist_ok=True)
        lnk.write_bytes(b"fake lnk")
        return lnk

    monkeypatch.setattr(cli, "_create_desktop_shortcut", fake_create)
    return calls


def _forbid_shortcut(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(exe: Path) -> Path:
        raise AssertionError(f"用户要求不建快捷方式，却调用了 _create_desktop_shortcut({exe})")

    monkeypatch.setattr(cli, "_create_desktop_shortcut", forbidden)


def test_no_shortcut_install_then_update_never_creates_lnk(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """回归：``--no-shortcut`` 装完，desktop update 与顶层 koven update 都不建 lnk。"""

    desktop = _use_temp_desktop(tmp_path, monkeypatch)
    _forbid_shortcut(monkeypatch)
    v1 = _make_unpacked(tmp_path / "v1" / "win-unpacked", "1.0.0")
    v2 = _make_unpacked(tmp_path / "v2" / "win-unpacked", "2.0.0")
    v3 = _make_unpacked(tmp_path / "v3" / "win-unpacked", "3.0.0")

    assert cli.main(["desktop", "install", "--from", str(v1), "--no-shortcut"]) == 0
    record = _manifest(home)
    assert record["shortcut"] == {"requested": False, "path": None}
    capsys.readouterr()

    # 关键：update 不带 --no-shortcut，也必须沿用安装时记下的「不要」。
    code = cli.main(["desktop", "update", "--from", str(v2)])

    captured = capsys.readouterr()
    assert code == 0, captured.err
    assert not (desktop / "Koven.lnk").exists()
    record = _manifest(home)
    assert record["version"] == "2.0.0"
    assert record["shortcut"] == {"requested": False, "path": None}
    assert ".lnk" not in captured.out
    # update 只打一行状态，不再复述快捷方式细节；这里只要求没有产出 .lnk。

    # 顶层 koven update（setup 也复用同一段逻辑）同理。
    code = cli.main(["update", "--desktop-only", "--from", str(v3)])

    captured = capsys.readouterr()
    assert code == 0, captured.err
    assert not (desktop / "Koven.lnk").exists()
    assert _manifest(home)["shortcut"] == {"requested": False, "path": None}
    # update 只打一行状态，不再复述快捷方式细节；这里只要求没有产出 .lnk。


def test_requested_shortcut_created_on_install_and_refreshed_on_update(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """没传 --no-shortcut：install 建 lnk，update 也刷新同一个 lnk 并记录真实路径。"""

    desktop = _use_temp_desktop(tmp_path, monkeypatch)
    calls = _fake_shortcut_factory(monkeypatch)
    v1 = _make_unpacked(tmp_path / "v1" / "win-unpacked", "1.0.0")
    v2 = _make_unpacked(tmp_path / "v2" / "win-unpacked", "2.0.0")

    assert cli.main(["desktop", "install", "--from", str(v1)]) == 0

    lnk = desktop / "Koven.lnk"
    assert lnk.is_file()
    assert len(calls) == 1
    record = _manifest(home)
    assert record["shortcut"] == {"requested": True, "path": str(lnk)}
    out = capsys.readouterr().out
    assert f"shortcut: {lnk}" in out

    assert cli.main(["desktop", "update", "--from", str(v2)]) == 0

    assert len(calls) == 2
    assert _manifest(home)["shortcut"] == {"requested": True, "path": str(lnk)}
    assert lnk.is_file()


def test_update_explicit_no_shortcut_turns_intent_off(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """显式 ``update --no-shortcut`` 把意图改成 false，之后不再建。"""

    desktop = _use_temp_desktop(tmp_path, monkeypatch)
    calls = _fake_shortcut_factory(monkeypatch)
    v1 = _make_unpacked(tmp_path / "v1" / "win-unpacked", "1.0.0")
    v2 = _make_unpacked(tmp_path / "v2" / "win-unpacked", "2.0.0")
    assert cli.main(["desktop", "install", "--from", str(v1)]) == 0
    assert (desktop / "Koven.lnk").is_file()
    capsys.readouterr()

    assert cli.main(["desktop", "update", "--from", str(v2), "--no-shortcut"]) == 0

    captured = capsys.readouterr()
    assert len(calls) == 1  # 本次没有再建
    assert _manifest(home)["shortcut"] == {"requested": False, "path": None}
    # update 只打一行状态，不再复述快捷方式细节；这里只要求没有产出 .lnk。


def test_status_reports_shortcut_only_when_file_really_exists(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """manifest 记的路径不算数，只有真实存在的 .lnk 才在 status 里显示。"""

    desktop = _use_temp_desktop(tmp_path, monkeypatch)
    _forbid_shortcut(monkeypatch)
    source = _make_unpacked(tmp_path / "win-unpacked", "4.0.0")
    assert cli.main(["desktop", "install", "--from", str(source), "--no-shortcut"]) == 0
    capsys.readouterr()

    assert cli.main(["desktop", "status"]) == 0
    out = capsys.readouterr().out
    assert "shortcut: none" in out

    assert cli.main(["desktop", "status", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["shortcut"] is None
    assert payload["shortcut_requested"] is False

    # 用户自己放了（或旧版本残留）一个 lnk：status 如实报真实文件。
    lnk = desktop / "Koven.lnk"
    lnk.write_bytes(b"real-ish lnk")
    assert cli.main(["desktop", "status", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["shortcut"] == str(lnk)
    assert payload["shortcut_requested"] is False  # 意图与现状分开记录


def test_desktop_shortcut_remove_and_create(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``desktop shortcut --remove/--create`` 能主动删/补，并同步 manifest 意图。"""

    desktop = _use_temp_desktop(tmp_path, monkeypatch)
    _fake_shortcut_factory(monkeypatch)
    source = _make_unpacked(tmp_path / "win-unpacked", "5.0.0")
    assert cli.main(["desktop", "install", "--from", str(source)]) == 0
    lnk = desktop / "Koven.lnk"
    assert lnk.is_file()
    capsys.readouterr()

    assert cli.main(["desktop", "shortcut", "--remove"]) == 0
    captured = capsys.readouterr()
    assert not lnk.exists()
    assert "已删除" in captured.out
    assert _manifest(home)["shortcut"] == {"requested": False, "path": None}

    # 再删一次：明确说没有，不报错。
    assert cli.main(["desktop", "shortcut", "--remove", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["removed"] == []

    assert cli.main(["desktop", "shortcut", "--create"]) == 0
    assert lnk.is_file()
    assert _manifest(home)["shortcut"] == {"requested": True, "path": str(lnk)}


def test_desktop_install_refuses_non_windows(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Non-Windows hosts must refuse downloading Windows desktop bundles."""

    monkeypatch.setattr(cli.sys, "platform", "linux")
    code = cli.main(["desktop", "install"])

    err = capsys.readouterr().err
    assert code == 2
    assert "Windows-only" in err and "koven serve" in err
    assert not (home / "desktop").exists()


def test_setup_skips_desktop_on_non_windows(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """On Linux/macOS, ``koven setup`` automatically skips the Windows desktop step."""

    monkeypatch.setattr(cli, "_cmd_setup_browser", lambda _args: 0)
    monkeypatch.setattr(cli, "_cmd_setup_node", lambda _args: 0)
    monkeypatch.setattr(cli.sys, "platform", "linux")

    code = cli.main(["setup"])

    out = capsys.readouterr().out
    assert code == 0
    assert "Windows-only" in out
    assert not (home / "desktop").exists()

