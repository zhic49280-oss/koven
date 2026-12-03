#!/usr/bin/env python3
"""为 1440×900 视觉验收截图准备一个**隔离的开发数据目录**（P4-04b）。

为什么需要：`DEVSWARM_SMOKE=3` 启动的是真实应用 + 真实本地库；空库只会截到首次引导。
本脚本用产品自己的存储层（`AppPaths` / `SwarmDB` / `ProviderStore`）往一个
**临时 home** 里写一段可复现的演示数据，绝不碰 `%LOCALAPPDATA%\\DevSwarmDesktop`：

- 2 个项目（仓库根 + 它的 backend 目录，都是真实存在的文件夹）；
- 3 个会话（进行中 / 受阻 / 已完成），带真实 `workspace_mode` 与分支名；
- 1 个 Run + Wave 1 + 4 张卡（3 张 done、1 张被打回 1 次）→ 撑起阶段结算卡；
- 6 条对话 turn，带 `tool_calls_json`（含 `duration_ms`）→ 撑起工具折叠行；
- 1 个 Provider 记录（无 Key）→ 避免误判成首次引导。

用法：
    backend/.venv/Scripts/python.exe scripts/seed_workbench_screenshot.py [--home DIR]
默认 home：``.tmp/p404b-home``（相对仓库根，gitignored）。
"""
from __future__ import annotations

import argparse
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from dev_swarm.core.db import SwarmDB  # noqa: E402
from dev_swarm.providers.store import ProviderStore  # noqa: E402
from dev_swarm.storage.paths import AppPaths  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", default=str(ROOT / ".tmp" / "p404b-home"))
    args = parser.parse_args()

    home = Path(args.home).resolve()
    if home.exists():
        shutil.rmtree(home)
    paths = AppPaths(home)
    db = SwarmDB(paths.db_path)

    now = time.time()
    project = db.create_project(
        name="dev-swarm-desktop",
        root_path=str(ROOT),
        vcs_type="git",
        default_base_branch="feat/ui",
    )
    other = db.create_project(
        name="dev-swarm-backend",
        root_path=str(ROOT / "backend"),
        vcs_type="git",
        default_base_branch="main",
    )

    live = db.create_session(
        project_id=project["id"],
        title="两级 Merge Queue 串行化",
        workspace_mode="isolated_worktree",
        session_branch="swarm/s9f8e",
        base_branch="feat/ui",
    )
    blocked = db.create_session(
        project_id=project["id"],
        title="DPAPI 凭据保险库补全",
        workspace_mode="isolated_worktree",
        session_branch="swarm/cred7",
        base_branch="feat/ui",
    )
    done = db.create_session(
        project_id=project["id"],
        title="ToolSandbox 越权红队审计",
        workspace_mode="readonly_head",
        base_branch="main",
    )
    db.create_session(
        project_id=other["id"],
        title="快照压缩策略评估",
        workspace_mode="readonly_head",
        base_branch="main",
    )
    db.update_session(live["id"], status="live")
    db.update_session(blocked["id"], status="blocked")
    db.update_session(done["id"], status="done")
    db.update_session(other["id"], status="idle")

    # 列表按 updated_at DESC 排序：显式排时间，保证打开就是「主项目 + 进行中会话」。
    with db.tx() as conn:
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now - 20.0, project["id"]))
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now - 900.0, other["id"]))
        conn.execute("UPDATE swarm_sessions SET updated_at = ? WHERE id = ?", (now - 30.0, live["id"]))
        conn.execute("UPDATE swarm_sessions SET updated_at = ? WHERE id = ?", (now - 600.0, blocked["id"]))
        conn.execute("UPDATE swarm_sessions SET updated_at = ? WHERE id = ?", (now - 4200.0, done["id"]))
        conn.execute("UPDATE swarm_sessions SET updated_at = ? WHERE id = ?", (now - 7200.0, other["id"]))

    run = db.create_run(
        session_id=live["id"],
        title="两级 Merge Queue 重构",
        goal="Wave 内并行合并、Wave 之间串行推进",
        mode="collab",
        repo_path=str(ROOT),
        base_branch="feat/ui",
    )
    db.ensure_wave(live["id"], run["id"], 1, status="done")
    cards = [
        ("backend", "合并队列两级串行", "done", 0),
        ("verifier", "冲突分支实测证据", "done", 1),
        ("frontend", "队列面板状态列", "done", 0),
        ("security", "越权写入拦截", "developing", 0),
    ]
    for role, title, status, rejections in cards:
        card = db.create_card(
            session_id=live["id"],
            run_id=run["id"],
            role=role,
            title=title,
            goal=title,
            wave=1,
            status=status,
        )
        if rejections:
            with db.tx() as conn:
                conn.execute(
                    "UPDATE cards SET rejections = ?, attempt = 2 WHERE id = ?",
                    (rejections, card["id"]),
                )
    # 波次耗时：created_at 往前推 6m12s，updated_at 保持现在。
    with db.tx() as conn:
        conn.execute(
            "UPDATE waves SET created_at = ?, updated_at = ? WHERE run_id = ? AND wave = 1",
            (now - 372.0, now - 8.0, run["id"]),
        )
        conn.execute(
            "UPDATE chat_turns SET created_at = created_at - 600 WHERE session_id IN (?, ?, ?)",
            (live["id"], blocked["id"], done["id"]),
        )

    # 中栏对话：写 board_messages（服务端 snapshot.messages 的来源），
    # meta.tool_calls 带真实 duration_ms → 撑起一行「读 n · 写 n · 跑 n · 耗时」。
    db.post_message(
        session_id=live["id"],
        run_id=run["id"],
        author="user",
        kind="note",
        body=(
            "把合并队列改成两级串行：先按 Wave 内卡片合并，再按 Wave 顺序合到 feat/ui。"
            "冲突时不要自动 rebase，停下来通知总控。"
        ),
    )
    db.post_message(
        session_id=live["id"],
        run_id=run["id"],
        author="architect",
        kind="decision",
        body=(
            "收到，拆成 4 张卡：**队列状态机**、**冲突拦截**、**面板状态列**、**越权回放**。\n\n"
            "写入边界锁在 `backend/dev_swarm/core/merge_queue.py`，"
            "验收命令统一为 `pytest -q backend/tests/test_merge_queue.py`。"
        ),
        meta={
            "tool_calls": [
                {"name": "read_file", "status": "completed", "args": {"path": "backend/dev_swarm/core/merge_queue.py"}, "duration_ms": 620},
                {"name": "read_file", "status": "completed", "args": {"path": "backend/dev_swarm/core/guards.py"}, "duration_ms": 410},
                {"name": "write_file", "status": "completed", "args": {"path": "backend/dev_swarm/core/merge_queue.py"}, "duration_ms": 1800},
            ]
        },
    )
    db.post_message(
        session_id=live["id"],
        run_id=run["id"],
        author="verifier",
        kind="review_result",
        body=(
            "Wave 1 白纸验收 3/4 通过。`#C-02` 缺冲突分支实测：只跑了 happy path，"
            "已退回补齐 `conflict` 用例后再交。"
        ),
        meta={
            "tool_calls": [
                {"name": "run_command", "status": "completed", "args": {"cmd": "pytest -q tests/merge"}, "duration_ms": 4800},
                {"name": "search_code", "status": "completed", "args": {"query": "conflict"}, "duration_ms": 260},
                {"name": "run_command", "status": "error", "args": {"cmd": "pytest -q tests/merge -k conflict"}, "duration_ms": 940},
            ]
        },
    )
    db.post_message(
        session_id=live["id"],
        run_id=run["id"],
        author="backend",
        kind="handoff",
        body="冲突用例已补齐，返回 `merge_queue.BranchConflict` 而不是抛裸异常；重交验收。",
        meta={
            "tool_calls": [
                {"name": "edit_file", "status": "completed", "args": {"path": "backend/dev_swarm/core/merge_queue.py"}, "duration_ms": 2100},
                {"name": "run_command", "status": "completed", "args": {"cmd": "pytest -q tests/merge -k conflict"}, "duration_ms": 5200},
            ]
        },
    )
    db.post_message(
        session_id=live["id"],
        run_id=run["id"],
        author="architect",
        kind="progress",
        body="Wave 1 结算：4 张卡里 3 张完成，1 张留到 Wave 2 继续；合并队列停在冲突检查点等人工裁决。",
    )
    db.post_message(
        session_id=blocked["id"],
        author="verifier",
        kind="block",
        body="凭据落盘前需要 DPAPI 绑定校验；等安全角色补测后继续。",
    )

    store = ProviderStore(paths)
    store.create(
        {
            "id": "deepseek",
            "name": "DeepSeek 中转",
            "type": "openai",
            "base_url": "https://api.deepseek.com/v1",
            "default_model": "deepseek-chat",
            "models": ["deepseek-chat", "deepseek-reasoner"],
        },
        # 仅用于证据图的假 Key：界面只显示掩码 + DPAPI 徽章，明文不会出现在截图里。
        "sk-demo-0000000000000000",
    )
    store.create(
        {
            "id": "anthropic",
            "name": "Anthropic 官方",
            "type": "anthropic",
            "base_url": "https://api.anthropic.com",
            "default_model": "claude-sonnet-4-5",
            "models": ["claude-sonnet-4-5", "claude-opus-4-1"],
        },
        "sk-ant-demo-000000000000",
    )
    store.create(
        {
            "id": "google",
            "name": "Gemini",
            "type": "gemini",
            "base_url": "https://generativelanguage.googleapis.com",
            "default_model": "gemini-2.5-pro",
            "models": ["gemini-2.5-pro", "gemini-2.5-flash"],
        }
    )

    print(
        {
            "home": str(home),
            "projects": 2,
            "sessions": 4,
            "turns": 5,
            "run": run["id"],
            "db": str(paths.db_path),
        }
    )
    db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
