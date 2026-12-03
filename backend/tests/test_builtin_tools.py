"""05 P3-06a 验收：文件 / 命令类 8 个原子工具的真实行为。

覆盖范围与红线（全部落在仓库 ``.tmp/tools`` 下，teardown 逐个删除）：

1. Windows 中文 + 空格路径写读**字节一致**，行号前缀与行区间正确；
2. 二进制拒绝（PNG NUL 头 / 非 UTF-8 字节）均为 ``BINARY_FILE``；
3. ``write_file`` / ``delete_file`` / ``edit_file`` 的 ``PATH_ESCAPE`` 围禁；
4. ``delete_file`` 只删文件（目录 → ``IS_DIRECTORY``）且受角色限制；
5. ``edit_file`` 多匹配 → ``MULTIPLE_MATCHES`` **且文件字节未变**；
6. ``list_dir`` 忽略 ``node_modules``/``.git`` 并遵守深度；
7. ``search_code`` 命中行号；``rg`` 缺失（monkeypatch ``shutil.which``）时
   Python 降级仍命中；
8. ``run_command`` 正常退出码/输出；超时杀**整棵进程树**后 pid 在 ``tasklist``
   中查不到；
9. ``run_command`` 证据写入返回 ``ev-*``；
10. ``git_inspect`` 白名单拦 ``push``，并强制 ``-c core.longpaths=true``；
11. 每个 ``SPEC`` 的 ``activity_kind`` 等于 ``TOOL_ACTIVITY[name]``。

测试不 mock 文件系统/进程行为：只有 ``rg`` 缺失场景用 monkeypatch 模拟“未安装”，
其余均真读真写真起子进程。
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from dev_swarm.runtime.interfaces import ToolExecutionResult
from dev_swarm.schemas import ACTIVITY_KIND_BY_TOOL
from dev_swarm.tools import builtin_tools as bt
from dev_swarm.tools.base import TOOL_ACTIVITY, ToolContext, ToolError

REPO_ROOT = Path(__file__).resolve().parents[2]
TMP_ROOT = REPO_ROOT / ".tmp" / "tools"

PNG_HEADER = b"\x89PNG\r\n\x1a\n"


# ---------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def worktree() -> Iterator[Path]:
    root = TMP_ROOT / uuid.uuid4().hex[:10]
    root.mkdir(parents=True)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)
        # 只清空本测试自己创建的父目录，不碰仓库其它 .tmp 产物。
        try:
            TMP_ROOT.rmdir()
        except OSError:
            pass


def make_ctx(worktree: Path, role: str = "backend", **extras: Any) -> ToolContext:
    extras_dict = dict(extras)
    return ToolContext(
        session_id="sess-tool-test",
        worktree_path=str(worktree),
        repo_root=str(REPO_ROOT),
        project_id="proj-test",
        run_id="run-test",
        card_id="card-test",
        role=role,
        evidence_sink=extras_dict.pop("evidence_sink", None),
        extras=extras_dict,
    )


@pytest.fixture()
def ctx(worktree: Path) -> ToolContext:
    return make_ctx(worktree)


async def call(ctx: ToolContext, name: str, **args: Any) -> ToolExecutionResult:
    return await bt.execute(ctx, name, args)


# ---------------------------------------------------------------------------
# 0. 声明与 activity_kind
# ---------------------------------------------------------------------------


def test_specs_expose_eight_tools_with_registered_activity_kind() -> None:
    names = [spec.name for spec in bt.SPECS]
    assert names == [
        "read_file",
        "write_file",
        "edit_file",
        "delete_file",
        "list_dir",
        "search_code",
        "run_command",
        "git_inspect",
    ]
    assert len(set(names)) == 8
    for spec in bt.SPECS:
        assert spec.activity_kind == TOOL_ACTIVITY[spec.name]
        # 与 P0-06 冻结的前后端唯一映射一致（拼错前端动画就不动）。
        assert spec.activity_kind == ACTIVITY_KIND_BY_TOOL[spec.name].value
        assert spec.parameters["type"] == "object"


async def test_unknown_tool_raises_tool_not_found(ctx: ToolContext) -> None:
    with pytest.raises(ToolError) as exc:
        await bt.execute(ctx, "rm_rf", {"path": "."})
    assert exc.value.code == "TOOL_NOT_FOUND"


# ---------------------------------------------------------------------------
# 1. read_file / write_file
# ---------------------------------------------------------------------------


async def test_write_then_read_chinese_space_path_is_byte_identical(
    ctx: ToolContext, worktree: Path
) -> None:
    rel = "中文 目录/文件 名.txt"
    content = "第一行：你好，世界\n第二行 with spaces\ntrailing\n"
    written = await call(ctx, "write_file", path=rel, content=content)
    assert written.ok and written.activity_kind == "writing"
    disk = worktree / "中文 目录" / "文件 名.txt"
    assert disk.read_bytes() == content.encode("utf-8")
    assert written.meta["sha256"] == hashlib.sha256(content.encode("utf-8")).hexdigest()

    read = await call(ctx, "read_file", path=rel)
    assert read.ok and read.activity_kind == "reading"
    lines = read.content.splitlines()
    assert lines[0].endswith("第一行：你好，世界")
    assert lines[0].lstrip().startswith("1\t")
    assert lines[1].lstrip().startswith("2\t")
    assert read.meta["total_lines"] == 3
    assert read.meta["sha256"] == written.meta["sha256"]


async def test_read_file_line_range(ctx: ToolContext, worktree: Path) -> None:
    (worktree / "range.txt").write_text(
        "l1\nl2\nl3\nl4\nl5\n", encoding="utf-8", newline="\n"
    )
    result = await call(ctx, "read_file", path="range.txt", start_line=2, end_line=4)
    assert result.ok
    assert result.meta["returned_lines"] == 3
    assert [line.split("\t", 1)[1] for line in result.content.splitlines()] == [
        "l2",
        "l3",
        "l4",
    ]
    assert result.content.splitlines()[0].lstrip().startswith("2\t")


async def test_read_file_empty_file_is_not_an_error(
    ctx: ToolContext, worktree: Path
) -> None:
    (worktree / "empty.txt").write_bytes(b"")
    result = await call(ctx, "read_file", path="empty.txt")
    assert result.ok
    assert result.meta["total_lines"] == 0
    assert "空文件" in result.content


@pytest.mark.parametrize(
    ("name", "payload"),
    [
        ("image.png", PNG_HEADER + b"\x00\x00\x00\rIHDR" + b"\x00" * 32),
        ("latin1.txt", b"caf\xe9 non-utf8 bytes"),
    ],
)
async def test_read_file_rejects_binary(
    ctx: ToolContext, worktree: Path, name: str, payload: bytes
) -> None:
    (worktree / name).write_bytes(payload)
    with pytest.raises(ToolError) as exc:
        await call(ctx, "read_file", path=name)
    assert exc.value.code == "BINARY_FILE"


async def test_read_file_writes_context_anchor(
    ctx: ToolContext, worktree: Path
) -> None:
    content = "anchor me\n"
    (worktree / "a.txt").write_bytes(content.encode())
    calls: list[tuple[Any, ...]] = []
    ctx.extras["anchor_writer"] = lambda *a: calls.append(a)

    result = await call(ctx, "read_file", path="a.txt")
    assert result.ok
    assert result.meta["anchor_written"] is True
    assert len(calls) == 1
    rel, sha, mtime, size = calls[0]
    assert rel == "a.txt"
    assert sha == hashlib.sha256(content.encode()).hexdigest()
    assert size == len(content.encode())
    assert mtime == pytest.approx((worktree / "a.txt").stat().st_mtime)


async def test_write_file_creates_parents_atomically(
    ctx: ToolContext, worktree: Path
) -> None:
    result = await call(ctx, "write_file", path="deep/nested/dir/x.txt", content="x")
    assert result.ok
    assert result.meta["created"] is True
    assert (worktree / "deep/nested/dir/x.txt").read_text(encoding="utf-8") == "x"
    # 同目录不得残留 tempfile 半成品。
    leftovers = [p.name for p in (worktree / "deep/nested/dir").iterdir() if p.name != "x.txt"]
    assert leftovers == []


async def test_write_file_path_escape_is_rejected(
    ctx: ToolContext, worktree: Path
) -> None:
    outside = worktree.parent / f"outside-{uuid.uuid4().hex[:6]}.txt"
    try:
        with pytest.raises(ToolError) as exc:
            await call(ctx, "write_file", path="../" + outside.name, content="bad")
        assert exc.value.code == "PATH_ESCAPE"
        assert not outside.exists()
    finally:
        outside.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# 3. edit_file
# ---------------------------------------------------------------------------


async def test_edit_file_replaces_single_occurrence(ctx: ToolContext, worktree: Path) -> None:
    path = worktree / "e.py"
    path.write_bytes("def f():\n    return 1  # 旧值\n".encode("utf-8"))
    result = await call(
        ctx, "edit_file", path="e.py", target="return 1  # 旧值", replacement="return 2  # 新值"
    )
    assert result.ok and result.activity_kind == "writing"
    assert result.meta["line"] == 2
    assert path.read_bytes() == "def f():\n    return 2  # 新值\n".encode("utf-8")


async def test_edit_file_multiple_matches_reports_lines_and_keeps_file(
    ctx: ToolContext, worktree: Path
) -> None:
    original = "x = 1\ny = 1\nz = 1\n"
    path = worktree / "multi.py"
    path.write_bytes(original.encode("utf-8"))

    with pytest.raises(ToolError) as exc:
        await call(ctx, "edit_file", path="multi.py", target="= 1", replacement="= 2")
    assert exc.value.code == "MULTIPLE_MATCHES"
    assert "1, 2, 3" in exc.value.message
    assert path.read_bytes() == original.encode("utf-8")


async def test_edit_file_no_match(ctx: ToolContext, worktree: Path) -> None:
    (worktree / "n.py").write_text("print(1)\n", encoding="utf-8")
    with pytest.raises(ToolError) as exc:
        await call(ctx, "edit_file", path="n.py", target="print(2)", replacement="print(3)")
    assert exc.value.code == "NO_MATCH"


async def test_edit_file_path_escape(ctx: ToolContext, worktree: Path) -> None:
    with pytest.raises(ToolError) as exc:
        await call(ctx, "edit_file", path="../x.py", target="a", replacement="b")
    assert exc.value.code == "PATH_ESCAPE"


# ---------------------------------------------------------------------------
# 4. delete_file
# ---------------------------------------------------------------------------


async def test_delete_file_removes_only_files(ctx: ToolContext, worktree: Path) -> None:
    target = worktree / "old.txt"
    target.write_text("bye", encoding="utf-8")
    result = await call(ctx, "delete_file", path="old.txt")
    assert result.ok and result.activity_kind == "writing"
    assert not target.exists()

    (worktree / "sub").mkdir()
    with pytest.raises(ToolError) as exc:
        await call(ctx, "delete_file", path="sub")
    assert exc.value.code == "IS_DIRECTORY"
    assert (worktree / "sub").is_dir()


async def test_delete_file_path_escape(ctx: ToolContext, worktree: Path) -> None:
    outside = worktree.parent / f"keep-{uuid.uuid4().hex[:6]}.txt"
    outside.write_text("keep", encoding="utf-8")
    try:
        with pytest.raises(ToolError) as exc:
            await call(ctx, "delete_file", path="../" + outside.name)
        assert exc.value.code == "PATH_ESCAPE"
        assert outside.read_text(encoding="utf-8") == "keep"
    finally:
        outside.unlink(missing_ok=True)


async def test_delete_file_role_gate(worktree: Path) -> None:
    (worktree / "f.txt").write_text("x", encoding="utf-8")
    with pytest.raises(ToolError) as exc:
        await call(make_ctx(worktree, role="architect"), "delete_file", path="f.txt")
    assert exc.value.code == "TOOL_FORBIDDEN"
    assert (worktree / "f.txt").exists()


# ---------------------------------------------------------------------------
# 5. list_dir
# ---------------------------------------------------------------------------


async def test_list_dir_ignores_heavy_dirs_and_respects_depth(
    ctx: ToolContext, worktree: Path
) -> None:
    (worktree / "node_modules/pkg").mkdir(parents=True)
    (worktree / "node_modules/pkg/index.js").write_text("x", encoding="utf-8")
    (worktree / ".git").mkdir()
    (worktree / ".git/config").write_text("[core]", encoding="utf-8")
    (worktree / "__pycache__").mkdir()
    (worktree / "__pycache__/m.pyc").write_bytes(b"\x00")
    (worktree / "src/sub/deep").mkdir(parents=True)
    (worktree / "src/app.py").write_text("print(1)\n", encoding="utf-8")
    (worktree / "src/sub/lib.py").write_text("x = 1\n", encoding="utf-8")
    (worktree / "src/sub/deep/leaf.txt").write_text("leaf", encoding="utf-8")
    (worktree / "top.txt").write_text("top", encoding="utf-8")

    result = await call(ctx, "list_dir", path=".", max_depth=2)
    assert result.ok and result.activity_kind == "reading"
    assert "node_modules" not in result.content
    assert ".git" not in result.content
    assert "__pycache__" not in result.content
    assert "src/" in result.content
    assert "src/app.py" in result.content
    assert "src/sub/" in result.content
    assert "src/sub/lib.py" in result.content
    # depth=2 只列到 src/sub/ 这一层：目录本身出现，孙目录内容不展开。
    assert "src/sub/deep/" in result.content
    assert "src/sub/deep/leaf.txt" not in result.content
    assert "top.txt" in result.content


async def test_list_dir_path_escape(ctx: ToolContext) -> None:
    with pytest.raises(ToolError) as exc:
        await call(ctx, "list_dir", path="..")
    assert exc.value.code == "PATH_ESCAPE"


# ---------------------------------------------------------------------------
# 6. search_code
# ---------------------------------------------------------------------------


def _seed_search_tree(worktree: Path) -> None:
    (worktree / "src").mkdir()
    (worktree / "src/app.py").write_text(
        "def main():\n    needle = 1\n    return needle\n", encoding="utf-8"
    )
    (worktree / "src/notes.md").write_text("needle in docs\n", encoding="utf-8")
    (worktree / "node_modules").mkdir()
    (worktree / "node_modules/vendor.js").write_text("needle vendor\n", encoding="utf-8")


async def test_search_code_reports_path_line_text(
    ctx: ToolContext, worktree: Path
) -> None:
    _seed_search_tree(worktree)
    result = await call(ctx, "search_code", query="needle")
    assert result.ok and result.activity_kind == "searching"
    assert result.meta["engine"] == "rg"
    assert "src/app.py:2:     needle = 1" in result.content
    assert "node_modules" not in result.content


async def test_search_code_falls_back_to_python_without_rg(
    monkeypatch: pytest.MonkeyPatch, ctx: ToolContext, worktree: Path
) -> None:
    _seed_search_tree(worktree)
    monkeypatch.setattr(bt.shutil, "which", lambda name: None)
    # CI 里会设 DEVSWARM_RG_PATH 指向内置 rg（让另一条用例能测 rg 引擎）；
    # 这条要验的是「没有 rg 时降级」，必须把它也摘掉，否则测的是别人的环境。
    monkeypatch.delenv(bt.RG_PATH_ENV, raising=False)

    result = await call(ctx, "search_code", query="needle", glob="*.py")
    assert result.ok
    assert result.meta["engine"] == "python"
    assert "src/app.py:2:     needle = 1" in result.content
    assert "src/notes.md" not in result.content
    assert "node_modules" not in result.content


async def test_search_code_invalid_regex(ctx: ToolContext, worktree: Path) -> None:
    (worktree / "a.txt").write_text("x", encoding="utf-8")
    with pytest.raises(ToolError) as exc:
        await call(ctx, "search_code", query="([unclosed")
    assert exc.value.code == "INVALID_PATTERN"


# ---------------------------------------------------------------------------
# 7. run_command
# ---------------------------------------------------------------------------


async def test_run_command_returns_exit_code_and_output(
    ctx: ToolContext, worktree: Path
) -> None:
    result = await call(ctx, "run_command", command="echo hello-from-tool")
    assert result.ok and result.activity_kind == "running_cmd"
    assert result.meta["exit_code"] == 0
    assert result.meta["timed_out"] is False
    assert "hello-from-tool" in result.content
    assert len(result.child_pids) == 1 and result.child_pids[0] > 0


async def test_run_command_nonzero_exit_is_reported(
    ctx: ToolContext, worktree: Path
) -> None:
    result = await call(ctx, "run_command", command="exit 3")
    assert result.ok is False
    assert result.error_code == "COMMAND_FAILED"
    assert result.meta["exit_code"] == 3


async def test_run_command_evidence_sink_returns_ev_id(worktree: Path) -> None:
    recorded: list[dict[str, Any]] = []

    class Sink:
        def record(self, payload: dict[str, Any]) -> dict[str, str]:
            recorded.append(payload)
            return {"id": "ev-cmd-test-1"}

    ctx = make_ctx(worktree, evidence_sink=Sink())
    result = await call(ctx, "run_command", command="echo evidence")
    assert result.ok
    assert result.evidence_id == "ev-cmd-test-1"
    assert result.meta["evidence_id"] == "ev-cmd-test-1"
    assert recorded and recorded[0]["command"] == "echo evidence"
    assert recorded[0]["exit_code"] == 0


def _tasklist_has_pid(pid: int) -> bool:
    proc = subprocess.run(
        ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
        capture_output=True,
        timeout=15,
    )
    return f'"{pid}"'.encode() in (proc.stdout or b"")


async def test_run_command_timeout_kills_whole_process_tree(
    ctx: ToolContext,
) -> None:
    # 30 次 ping 约 29 秒，确保测试一定触发 1s 超时。
    result = await call(ctx, "run_command", command="ping -n 30 127.0.0.1", timeout_sec=1)
    assert result.ok is False
    assert result.error_code == "COMMAND_TIMEOUT"
    assert result.meta["timed_out"] is True
    assert len(result.child_pids) == 1
    pid = result.child_pids[0]

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and _tasklist_has_pid(pid):
        time.sleep(0.1)
    assert not _tasklist_has_pid(pid), f"超时后子进程树仍有残留 pid={pid}"
    # 轻量确认同一 pid 不会被 ping 复用为存活进程。
    check = subprocess.run(
        ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
        capture_output=True,
        timeout=15,
    )
    assert str(pid).encode() not in (check.stdout or b"")


# ---------------------------------------------------------------------------
# 8. git_inspect
# ---------------------------------------------------------------------------


async def test_git_inspect_blocks_non_whitelisted_op(ctx: ToolContext) -> None:
    with pytest.raises(ToolError) as exc:
        await call(ctx, "git_inspect", op="push", args=["origin", "main"])
    assert exc.value.code == "GIT_OP_FORBIDDEN"


async def test_git_inspect_forces_longpaths_config(
    monkeypatch: pytest.MonkeyPatch, ctx: ToolContext
) -> None:
    captured: dict[str, Any] = {}

    class FakeCompleted:
        returncode = 0
        stdout = " M src/中文.py\n"
        stderr = ""

    def fake_run(command: list[str], **kwargs: Any) -> FakeCompleted:
        captured["command"] = command
        captured["cwd"] = kwargs.get("cwd")
        return FakeCompleted()

    monkeypatch.setattr(bt.subprocess, "run", fake_run)
    result = await call(ctx, "git_inspect", op="status", args=["--porcelain"])
    assert result.ok and result.activity_kind == "reading"
    command = captured["command"]
    assert command[1:4] == ["-c", "core.longpaths=true", "status"]
    assert command[4:] == ["--porcelain"]
    assert captured["cwd"] == str(Path(ctx.worktree_path).resolve())


async def test_git_inspect_real_status_in_git_worktree(ctx: ToolContext, worktree: Path) -> None:
    subprocess.run(
        ["git", "init", "-q", str(worktree)], check=True, capture_output=True, timeout=30
    )
    result = await call(ctx, "git_inspect", op="status", args=["--porcelain"])
    assert result.ok
    assert result.meta["exit_code"] == 0
    assert result.meta["argv"][1:3] == ["-c", "core.longpaths=true"]


async def test_git_inspect_rejects_output_writing_args(ctx: ToolContext) -> None:
    with pytest.raises(ToolError) as exc:
        await call(ctx, "git_inspect", op="diff", args=["--output=leak.txt"])
    assert exc.value.code == "GIT_ARG_FORBIDDEN"


# ---------------------------------------------------------------------------
# 全模块兜底：结果类型与 activity_kind
# ---------------------------------------------------------------------------


async def test_every_result_carries_tool_name_and_activity_kind(
    ctx: ToolContext, worktree: Path
) -> None:
    (worktree / "t.txt").write_text("hello\n", encoding="utf-8")
    cases = [
        ("read_file", {"path": "t.txt"}),
        ("list_dir", {"path": "."}),
        ("search_code", {"query": "hello"}),
        ("git_inspect", {"op": "rev-parse", "args": ["--is-inside-work-tree"]}),
        ("write_file", {"path": "w.txt", "content": "w"}),
        ("edit_file", {"path": "w.txt", "target": "w", "replacement": "ww"}),
        ("run_command", {"command": "echo ok"}),
        ("delete_file", {"path": "w.txt"}),
    ]
    for name, args in cases:
        result = await bt.execute(ctx, name, args)
        assert isinstance(result, ToolExecutionResult)
        assert result.tool_name == name
        assert result.activity_kind == TOOL_ACTIVITY[name]
    assert not (worktree / "w.txt").exists()
