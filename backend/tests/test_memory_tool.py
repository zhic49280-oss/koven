"""``memory`` 工具验收：写 MEMORY.md / USER.md 的真实行为。

覆盖卡片要求：add 带日期、重复 add 不重写、replace/remove 只动第一处匹配、
超限拒绝、密钥脱敏、路径不可控、原子写不留临时文件、导入顺序无关。

所有落盘都指向 pytest 的临时目录（``tmp_path/home``），不碰真实用户家目录。
"""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

from dev_swarm.harness import tools as harness_tools
from dev_swarm.tools import cli_probe, memory_tools
from dev_swarm.tools.base import TOOL_ACTIVITY, ToolContext, ToolError

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = REPO_ROOT / "backend"


def make_ctx(home: Path, *, limits: dict[str, int] | None = None) -> ToolContext:
    extras: dict[str, object] = {"home": str(home)}
    if limits is not None:
        extras["memory_config"] = dict(limits)
    return ToolContext(
        session_id="sess-memory-test",
        worktree_path=str(home),
        repo_root=str(REPO_ROOT),
        role="main",
        extras=extras,
    )


async def call(ctx: ToolContext, **args: object) -> object:
    return await memory_tools.execute(ctx, "memory", args)


def read(home: Path, name: str = "MEMORY.md") -> str:
    return (home / "memories" / name).read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# 0. 声明 / 注册
# ---------------------------------------------------------------------------


def test_spec_and_activity_registered_once() -> None:
    assert [spec.name for spec in memory_tools.SPECS] == ["memory"]
    spec = memory_tools.SPECS[0]
    assert spec.activity_kind == "thinking" == TOOL_ACTIVITY["memory"]
    assert spec.write is True
    props = spec.parameters["properties"]
    assert set(props) == {"action", "target", "content", "old"}
    assert props["action"]["enum"] == ["add", "replace", "remove", "list"]
    assert set(props["target"]["enum"]) == {"memory", "user"}

    # 内置工具注册表（chat 下发面）与 CLI 探针都能看到它。
    binding = harness_tools.require_tool("memory")
    assert binding.module == "memory_tools"
    assert binding.activity == "thinking"
    assert "memory" in cli_probe.available_tools()


# ---------------------------------------------------------------------------
# 1. add
# ---------------------------------------------------------------------------


async def test_add_writes_dated_line(tmp_path: Path) -> None:
    home = tmp_path / "home"
    ctx = make_ctx(home)

    result = await call(ctx, action="add", target="memory", content="项目用 Python 3.14")

    assert result.ok is True
    expected = f"- [{date.today().isoformat()}] 项目用 Python 3.14"
    assert expected in read(home)
    assert read(home).endswith("\n")
    # 原子写不留下临时文件。
    assert [p.name for p in (home / "memories").iterdir() if p.name.endswith(".tmpwrite")] == []
    assert result.meta["path"] == "memories/MEMORY.md"


async def test_add_user_profile_goes_to_user_md(tmp_path: Path) -> None:
    home = tmp_path / "home"
    ctx = make_ctx(home)

    await call(ctx, action="add", target="user", content="称呼：老王")

    assert "称呼：老王" in read(home, "USER.md")
    assert not (home / "memories" / "MEMORY.md").exists()


async def test_duplicate_add_does_not_rewrite(tmp_path: Path) -> None:
    home = tmp_path / "home"
    ctx = make_ctx(home)
    await call(ctx, action="add", content="只在第一次写入")
    before = (home / "memories" / "MEMORY.md").read_bytes()

    second = await call(ctx, action="add", content="只在第一次写入")

    after = (home / "memories" / "MEMORY.md").read_bytes()
    assert second.meta["duplicate"] is True
    assert after == before
    assert read(home).count("只在第一次写入") == 1


# ---------------------------------------------------------------------------
# 2. replace / remove
# ---------------------------------------------------------------------------


async def test_replace_only_first_match_and_keeps_original_date(tmp_path: Path) -> None:
    home = tmp_path / "home"
    (home / "memories").mkdir(parents=True)
    (home / "memories" / "MEMORY.md").write_bytes(
        "# Memory\n\n- [2020-01-01] 旧事实 A\n- [2021-02-02] 旧事实 B\n- [2022-03-03] 旧事实 A\n".encode()
    )
    ctx = make_ctx(home)

    result = await call(ctx, action="replace", old="旧事实 A", content="新事实 A")

    text = read(home)
    assert result.ok is True
    assert "- [2020-01-01] 新事实 A" in text
    assert "- [2022-03-03] 旧事实 A" in text  # 第二处不动
    assert "- [2021-02-02] 旧事实 B" in text


async def test_replace_full_line_match_and_missing_is_no_match(tmp_path: Path) -> None:
    home = tmp_path / "home"
    (home / "memories").mkdir(parents=True)
    (home / "memories" / "MEMORY.md").write_bytes(b"- [2020-01-01] old line\n- keep\n")
    ctx = make_ctx(home)

    replaced = await call(
        ctx, action="replace", old="- [2020-01-01] old line", content="new line"
    )
    assert replaced.ok is True
    assert "- [2020-01-01] new line" in read(home)
    assert "- keep" in read(home)

    before = (home / "memories" / "MEMORY.md").read_bytes()
    with pytest.raises(ToolError) as exc:
        await call(ctx, action="replace", old="不存在", content="x")
    assert exc.value.code == "NO_MATCH"
    assert (home / "memories" / "MEMORY.md").read_bytes() == before


async def test_remove_exact_line_only(tmp_path: Path) -> None:
    home = tmp_path / "home"
    (home / "memories").mkdir(parents=True)
    (home / "memories" / "MEMORY.md").write_bytes(
        "- [2020-01-01] 要删\n- [2020-01-01] 要留\n".encode()
    )
    ctx = make_ctx(home)

    result = await call(ctx, action="remove", old="要删")

    text = read(home)
    assert result.ok is True
    assert "要删" not in text
    assert "要留" in text


async def test_list_returns_entries_without_writing(tmp_path: Path) -> None:
    home = tmp_path / "home"
    ctx = make_ctx(home)
    await call(ctx, action="add", content="条目一")
    before = (home / "memories" / "MEMORY.md").read_bytes()

    result = await call(ctx, action="list")

    assert result.ok is True
    assert "条目一" in result.content
    assert "1 条" in result.content
    assert (home / "memories" / "MEMORY.md").read_bytes() == before


# ---------------------------------------------------------------------------
# 3. 超限拒绝
# ---------------------------------------------------------------------------


async def test_over_limit_is_refused_without_writing(tmp_path: Path) -> None:
    home = tmp_path / "home"
    ctx = make_ctx(home, limits={"memory_char_limit": 30, "user_char_limit": 10})

    with pytest.raises(ToolError) as exc:
        await call(ctx, action="add", content="这条内容会超过三十个字符的上限" * 2)

    assert exc.value.code == "MEMORY_LIMIT_EXCEEDED"
    assert "30" in exc.value.message
    assert "未写入" in exc.value.message
    assert not (home / "memories" / "MEMORY.md").exists()


async def test_limit_comes_from_config_yaml(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.yaml").write_text(
        "memory:\n  memory_char_limit: 25\n  user_char_limit: 12\n", encoding="utf-8"
    )
    ctx = make_ctx(home)  # 不注入 memory_config，走 <home>/config.yaml

    with pytest.raises(ToolError) as exc:
        await call(ctx, action="add", content="超过二十五个字符的一条长期记忆")

    assert exc.value.code == "MEMORY_LIMIT_EXCEEDED"
    assert "25" in exc.value.message


# ---------------------------------------------------------------------------
# 4. 脱敏
# ---------------------------------------------------------------------------


async def test_secrets_are_redacted_before_write(tmp_path: Path) -> None:
    home = tmp_path / "home"
    ctx = make_ctx(home)
    long_token = "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
    standalone_token = "Zx8Qw7Er6Ty5Ui4Op3As2Df1Gh0Jk9Lm"

    await call(
        ctx,
        action="add",
        content=(
            "sk-abcdefgh12345678 Bearer abcdefgh12345678 "
            f"password=hunter2 token:{long_token} {standalone_token} "
            "正常内容 test_tools_context_budget_regression"
        ),
    )

    text = read(home)
    assert "sk-abcdefgh12345678" not in text
    assert "Bearer abcdefgh12345678" not in text
    assert "hunter2" not in text
    assert long_token not in text
    assert standalone_token not in text
    assert text.count("[已隐去]") >= 5
    assert "正常内容" in text
    # 长文件名/蛇形标识符不应被当成 token 误伤。
    assert "test_tools_context_budget_regression" in text


async def test_chinese_password_assignment_is_redacted(tmp_path: Path) -> None:
    home = tmp_path / "home"
    ctx = make_ctx(home)

    await call(ctx, action="add", content="数据库密码：S3cr3t-Pass")

    text = read(home)
    assert "S3cr3t-Pass" not in text
    assert "密码=[已隐去]" in text


# ---------------------------------------------------------------------------
# 5. 路径不可控
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "target",
    ["../MEMORY", "../../evil", "/etc/passwd", "C:\\Windows\\evil.md", "memories/MEMORY.md", ""],
)
async def test_target_cannot_be_a_path(tmp_path: Path, target: str) -> None:
    home = tmp_path / "home"
    ctx = make_ctx(home)

    with pytest.raises(ToolError) as exc:
        await call(ctx, action="add", target=target, content="x")

    assert exc.value.code == "INVALID_ARGUMENT"
    assert not (home / "memories").exists()
    assert not (tmp_path / "evil").exists()
    assert not (tmp_path / "MEMORY").exists()


async def test_unknown_action_and_missing_fields_are_rejected(tmp_path: Path) -> None:
    ctx = make_ctx(tmp_path / "home")
    with pytest.raises(ToolError):
        await call(ctx, action="append", content="x")
    with pytest.raises(ToolError):
        await call(ctx, action="add")
    with pytest.raises(ToolError):
        await call(ctx, action="replace", content="x")
    with pytest.raises(ToolError):
        await call(ctx, action="remove")
    with pytest.raises(ToolError):
        await call(ctx, action="add", content="第一行\n第二行")


# ---------------------------------------------------------------------------
# 6. 导入顺序无关（TOOL_ACTIVITY 只在 base.py 登记）
# ---------------------------------------------------------------------------


def _fresh_import(code: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(BACKEND_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(BACKEND_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


@pytest.mark.parametrize(
    "prelude",
    (
        "",
        "import dev_swarm.tools.memory_tools",
        "from dev_swarm.tools import memory_tools, builtin_tools",
        "import dev_swarm.harness.tools",
    ),
    ids=("base_only", "memory_first", "memory_and_builtin", "harness_registry"),
)
def test_memory_activity_is_independent_of_import_order(prelude: str) -> None:
    code = "\n".join(
        part
        for part in (
            prelude,
            "from dev_swarm.tools.base import TOOL_ACTIVITY",
            "assert TOOL_ACTIVITY['memory'] == 'thinking', TOOL_ACTIVITY",
            "print('ok')",
        )
        if part
    )

    proc = _fresh_import(code)

    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "ok"
