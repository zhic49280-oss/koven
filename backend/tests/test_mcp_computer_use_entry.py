"""computer-use 精选条目：启动命令必须与 P5-03 实测过的 ``windows-mcp serve`` 一致。

这条目是开箱即用的一键安装项（高风险，安装需 confirm）。测试只校验静态目录与
运行时探测结果，不真的操控桌面。
"""

from __future__ import annotations

import json
from pathlib import Path

from dev_swarm.integrations import mcp_catalog

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_computer_use_entry_is_the_verified_windows_mcp() -> None:
    entry = mcp_catalog.get_entry("windows-computer-use")
    assert entry is not None
    assert entry.command == "uvx"
    assert entry.args == ("windows-mcp", "serve")
    assert entry.category == "computer-use"
    assert entry.risk_level == "high"


def test_catalog_json_and_backend_agree_on_computer_use() -> None:
    document = json.loads((REPO_ROOT / "config" / "mcp_catalog.json").read_text(encoding="utf-8"))
    rows = {row["id"]: row for row in document["entries"]}
    row = rows["windows-computer-use"]
    assert row["command"] == "uvx"
    assert row["args"] == ["windows-mcp", "serve"]
    assert row["verified_tool_count"] == 21


def test_catalog_payload_marks_installed_and_requires_confirm() -> None:
    payload = {
        item["id"]: item
        for item in mcp_catalog.catalog_payload(installed_ids={"windows-computer-use"})
    }
    item = payload["windows-computer-use"]
    assert item["installed"] is True
    assert item["requires_confirm"] is True
    assert item["runtime"]["requires"] == "uvx"
    assert set(item["runtime"]) == {"requires", "available", "path", "hint"}
