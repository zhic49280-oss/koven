"""P5-03 验收：``search_code`` 的 ripgrep 优先级（内置 → PATH → Python 回退）。

三条路径都必须**真跑出命中**，不允许用 mock 假装：

1. **内置 rg**：把真实 ``rg.exe`` 放进模拟的 ``--onedir`` 布局 ``<bundle>/bin/rg.exe``，
   并把 ``sys._MEIPASS`` 指过去——``shutil.which`` 一旦被调用即判失败，证明确实走的是
   随包二进码（这是干净 Windows 上没有装 ripgrep 的场景）；
2. **PATH rg**：未冻结且 ``which`` 能解析到 rg 时 ``rg_source == "path"``；
3. **Python 回退**：既无内置也无 PATH（或解析到的 exe 瞬间消失）时降级纯 Python 扫描，
   仍然命中同一行，``engine == "python"``。

真实 ``rg.exe`` 来源优先级：``DEVSWARM_TEST_RG`` → 仓库 ``.tmp/vendor/rg/rg.exe``
（``scripts/fetch_ripgrep.py`` 的产物）→ ``PATH`` 上的 ``rg``；三者都没有则 skip，
不在 CI 里伪造一个假 rg。
"""

from __future__ import annotations

import os
import shutil
import sys
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from dev_swarm.runtime.interfaces import ToolExecutionResult
from dev_swarm.tools import builtin_tools as bt
from dev_swarm.tools.base import ToolContext

REPO_ROOT = Path(__file__).resolve().parents[2]
TMP_ROOT = REPO_ROOT / ".tmp" / "rg-tools"
VENDOR_RG = REPO_ROOT / ".tmp" / "vendor" / "rg" / "rg.exe"


def _real_rg() -> Path | None:
    override = os.environ.get("DEVSWARM_TEST_RG", "").strip()
    if override and Path(override).is_file():
        return Path(override)
    if VENDOR_RG.is_file():
        return VENDOR_RG
    found = shutil.which("rg")
    return Path(found) if found else None


@pytest.fixture()
def worktree() -> Iterator[Path]:
    root = TMP_ROOT / uuid.uuid4().hex[:10]
    root.mkdir(parents=True)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)
        try:
            TMP_ROOT.rmdir()
        except OSError:
            pass


@pytest.fixture()
def ctx(worktree: Path) -> ToolContext:
    return ToolContext(
        session_id="sess-rg-test",
        worktree_path=str(worktree),
        repo_root=str(REPO_ROOT),
        project_id="proj-rg",
        run_id="run-rg",
        card_id="card-rg",
        role="backend",
    )


def _seed(worktree: Path) -> None:
    (worktree / "src").mkdir()
    (worktree / "src" / "app.py").write_text(
        "def main():\n    needle = 1\n    return needle\n", encoding="utf-8"
    )
    (worktree / "src" / "notes.md").write_text("needle in docs\n", encoding="utf-8")
    (worktree / "node_modules").mkdir()
    (worktree / "node_modules" / "vendor.js").write_text("needle vendor\n", encoding="utf-8")


async def call(ctx: ToolContext, name: str, **args: Any) -> ToolExecutionResult:
    return await bt.execute(ctx, name, args)


@pytest.fixture()
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """去掉可能污染解析顺序的外部因素（env 覆盖 / 真实冻结进程的 _MEIPASS）。"""
    monkeypatch.delenv(bt.RG_PATH_ENV, raising=False)
    monkeypatch.delattr(sys, "_MEIPASS", raising=False)


def test_find_ripgrep_honours_explicit_env_override(
    tmp_path: Path, clean_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = tmp_path / "rg.exe"
    fake.write_bytes(b"MZ")
    monkeypatch.setenv(bt.RG_PATH_ENV, str(fake))
    assert bt.find_ripgrep() == (fake, "bundled")


def test_find_ripgrep_ignores_missing_env_override(
    tmp_path: Path, clean_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(bt.RG_PATH_ENV, str(tmp_path / "nope.exe"))
    monkeypatch.setattr(bt.shutil, "which", lambda name: None)
    assert bt.find_ripgrep() == (None, "none")


async def test_search_code_runs_bundled_rg(
    ctx: ToolContext,
    worktree: Path,
    tmp_path: Path,
    clean_env: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rg = _real_rg()
    if rg is None:
        pytest.skip("没有可用的真实 rg.exe（先跑 scripts/fetch_ripgrep.py）")
    assert rg is not None
    _seed(worktree)

    bundle = tmp_path / "sidecar"
    (bundle / "bin").mkdir(parents=True)
    shutil.copy2(rg, bundle / "bin" / "rg.exe")
    monkeypatch.setattr(sys, "_MEIPASS", str(bundle), raising=False)
    monkeypatch.setattr(
        bt.shutil, "which", lambda name: pytest.fail("内置 rg 存在时不应回落到 PATH")
    )

    result = await call(ctx, "search_code", query="needle")
    assert result.ok and result.activity_kind == "searching"
    assert result.meta["engine"] == "rg"
    assert result.meta["rg_source"] == "bundled"
    assert Path(str(result.meta["rg_path"])) == bundle / "bin" / "rg.exe"
    assert "src/app.py:2:     needle = 1" in result.content
    assert "node_modules" not in result.content


async def test_search_code_runs_bundled_rg_next_to_frozen_exe(
    ctx: ToolContext,
    worktree: Path,
    tmp_path: Path,
    clean_env: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """真实冻结布局：``sys.frozen=True`` + ``<exe_dir>/bin/rg.exe``（PyInstaller onedir）。"""
    rg = _real_rg()
    if rg is None:
        pytest.skip("没有可用的真实 rg.exe")
    assert rg is not None
    _seed(worktree)

    install = tmp_path / "sidecar"
    (install / "bin").mkdir(parents=True)
    shutil.copy2(rg, install / "bin" / "rg.exe")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(install / "sidecar.exe"))
    monkeypatch.setattr(bt.shutil, "which", lambda name: None)

    result = await call(ctx, "search_code", query="needle")
    assert result.meta["engine"] == "rg"
    assert result.meta["rg_source"] == "bundled"
    assert "src/app.py:2:     needle = 1" in result.content


async def test_search_code_uses_path_rg_when_not_frozen(
    ctx: ToolContext, worktree: Path, clean_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    rg = _real_rg()
    if rg is None:
        pytest.skip("没有可用的真实 rg.exe")
    assert rg is not None
    _seed(worktree)
    monkeypatch.setattr(bt.shutil, "which", lambda name: str(rg) if name == "rg" else None)

    result = await call(ctx, "search_code", query="needle", glob="*.py")
    assert result.meta["engine"] == "rg"
    assert result.meta["rg_source"] == "path"
    assert "src/app.py:2:     needle = 1" in result.content
    assert "src/notes.md" not in result.content


async def test_search_code_falls_back_to_python(
    ctx: ToolContext, worktree: Path, clean_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed(worktree)
    monkeypatch.setattr(bt.shutil, "which", lambda name: None)

    result = await call(ctx, "search_code", query="needle", glob="*.py")
    assert result.ok
    assert result.meta["engine"] == "python"
    assert result.meta["rg_source"] == "none"
    assert "src/app.py:2:     needle = 1" in result.content
    assert "src/notes.md" not in result.content


async def test_search_code_falls_back_when_resolved_rg_vanished(
    ctx: ToolContext,
    worktree: Path,
    tmp_path: Path,
    clean_env: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``rg.exe`` 解析成功后被杀软隔离：不能 500，必须降级 Python 扫描。"""
    _seed(worktree)
    ghost = tmp_path / "rg.exe"
    ghost.write_bytes(b"MZ")
    monkeypatch.setattr(bt, "find_ripgrep", lambda: (ghost, "bundled"))
    ghost.unlink()

    result = await call(ctx, "search_code", query="needle")
    assert result.ok
    assert result.meta["engine"] == "python"
    assert result.meta["rg_source"] == "missing"
    assert "src/app.py:2:     needle = 1" in result.content
