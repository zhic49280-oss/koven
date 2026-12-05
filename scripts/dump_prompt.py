"""打印一条真实 chat 请求的 payload（messages + tools），用于肉眼核对。

用法（在仓库根）：python scripts/dump_prompt.py "查看我当前项目的文件夹结构"

它走的是**真实装配链路**，不是重写一遍：
- system：`api/swarm_service.build_chat_system_prompt`（含家目录 AGENTS.md + 项目 AGENTS.md + 固定约束）
- history：`SwarmService._chat_history` 的同一套读法（只读 chat_turns 文本；工具消息会在
  方案 A 合并后自动出现）
- tools：`harness.tools.tool_definitions("main", "chat")`（含 tools.disabled 过滤）
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from koven.api.swarm_service import build_chat_system_prompt  # noqa: E402
from koven.core.db import SwarmDB  # noqa: E402
from koven.core.token_meter import estimate_text  # noqa: E402
from koven.harness.tools import tool_definitions  # noqa: E402
from koven.storage.paths import AppPaths  # noqa: E402


def main() -> int:
    text = sys.argv[1] if len(sys.argv) > 1 else "查看我当前项目的文件夹结构"
    root = Path(tempfile.mkdtemp(prefix="koven-prompt-"))
    paths = AppPaths(root=root)
    paths.ensure_dirs()
    db = SwarmDB(paths.db_path)
    project = db.create_project(name="demo", root_path=str(Path.cwd()))
    session = db.create_session(project_id=project["id"], title="演示")
    db.add_chat_turn(session_id=session["id"], role="user", content=text)

    system = build_chat_system_prompt(home_root=paths.root, workspace_path=str(Path.cwd()))
    rows = db.list_recent_turns(session["id"], limit=20)
    messages: list[dict[str, str]] = [{"role": "system", "content": system}]
    for row in rows:
        role = str(row.get("role") or "").strip().lower()
        content = str(row.get("content") or "").strip()
        if not content or role == "system":
            continue
        messages.append({"role": "assistant" if role in {"architect", "assistant"} else "user", "content": content})

    tools = tool_definitions("main", "chat")
    tool_chars = sum(len(json.dumps(item, ensure_ascii=False)) for item in tools)

    print("=" * 78)
    print(f"messages = {len(messages)} 条；tools = {len(tools)} 个（{tool_chars} 字符 schema）")
    print("=" * 78)
    for index, message in enumerate(messages):
        body = message["content"]
        head = body[:600].replace("\n", "\n    ")
        print(f"\n[{index}] role={message['role']}  chars={len(body)}  ~tokens={estimate_text(body)}")
        print("    " + head + ("\n    …（截断，完整内容见下方 JSON）" if len(body) > 600 else ""))
    print("\n" + "=" * 78)
    print("工具名：" + ", ".join(item["function"]["name"] for item in tools))
    print("=" * 78)
    payload = {"model": "<由 provider 决定>", "messages": messages, "tools": tools}
    body = json.dumps(payload, ensure_ascii=False, indent=2)
    out = Path(__file__).resolve().parents[1] / ".hermes" / "tmp" / "payload.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(body, encoding="utf-8")
    print(body)
    print(f"\n↑ 完整 payload 已写入 {out}（{len(body)} 字符）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
