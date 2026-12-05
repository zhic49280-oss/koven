"""会话导出（``koven sessions export``）：把 <home>/db/swarm.db 的会话写成文件。

为什么是命令而不是配置键：原配置 ``sessions.export_jsonl`` 只是个没人读的布尔值
（Hermes 对照后判定删除）。「导出」是一次**用户主动发起的动作**，天然属于 CLI：
有明确输入（哪个会话 / 全部）、明确输出（目录里的文件与条数），失败会直接看见。

约定：

* 格式只有 ``jsonl`` / ``md``（默认 jsonl；jsonl 第一行是会话头，之后每轮一行
  ``{"type": "turn", ...}``，便于 ``jq``/脚本直接处理）；
* **没有会话就不生成空文件**：调用方（CLI）在拿到空列表时只打印「没有会话」；
* 文件名 = ``<session_id>.<ext>``（会话 id 本身是受校验的 ``sess-*`` 标识，
  不含路径分隔符，仍按文件名清洗一次作为纵深防御）；
* 只读：不修库、不改会话 ``updated_at``。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence

__all__ = [
    "EXPORT_FORMATS",
    "ExportError",
    "ExportResult",
    "SessionExport",
    "collect_sessions",
    "export_sessions",
    "render_jsonl",
    "render_markdown",
]

#: 支持的导出格式。
EXPORT_FORMATS: tuple[str, ...] = ("jsonl", "md")

#: 单次导出的轮次上限（远超正常会话长度；避免异常会话把内存吃光）。
MAX_EXPORT_TURNS = 10_000

_UNSAFE_FILENAME = re.compile(r"[^A-Za-z0-9._-]+")


class ExportError(ValueError):
    """结构化导出错误：``code`` 稳定，供 CLI/调用方分支。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class SessionExport:
    """一个会话的导出结果：源数据 + 落盘路径 + 轮数。"""

    session_id: str
    title: str
    path: Path
    turns: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "title": self.title,
            "path": str(self.path),
            "turns": self.turns,
        }


@dataclass(frozen=True)
class ExportResult:
    """一次 ``export_sessions`` 的汇总（目录 + 每个会话）。"""

    out_dir: Path
    format: str
    sessions: tuple[SessionExport, ...]

    @property
    def count(self) -> int:
        return len(self.sessions)

    @property
    def turns(self) -> int:
        return sum(item.turns for item in self.sessions)

    def to_dict(self) -> dict[str, Any]:
        return {
            "out_dir": str(self.out_dir),
            "format": self.format,
            "count": self.count,
            "turns": self.turns,
            "sessions": [item.to_dict() for item in self.sessions],
        }


def _normalize_format(fmt: str) -> str:
    value = str(fmt or "").strip().lower() or "jsonl"
    aliases = {"markdown": "md", "json": "jsonl", "jsonlines": "jsonl"}
    value = aliases.get(value, value)
    if value not in EXPORT_FORMATS:
        raise ExportError(
            "EXPORT_FORMAT_INVALID",
            f"不支持的导出格式：{fmt!r}（可用：{', '.join(EXPORT_FORMATS)}）",
        )
    return value


def _safe_filename(session_id: str) -> str:
    cleaned = _UNSAFE_FILENAME.sub("_", str(session_id or "")).strip("._")
    if not cleaned:
        raise ExportError("EXPORT_SESSION_INVALID", "会话 id 为空，无法命名导出文件")
    return cleaned


def collect_sessions(
    db: Any,
    *,
    session_id: str = "",
    include_archived: bool = True,
    limit: int = 5000,
) -> list[dict[str, Any]]:
    """取要导出的会话行；``session_id`` 非空时只取那一个（不存在直接报错）。

    返回 ``swarm_sessions`` 的原始行（dict），顺序保持「最近更新在前」。
    """

    target = str(session_id or "").strip()
    if target:
        row = db.get_session(target)
        if row is None:
            raise ExportError("SESSION_NOT_FOUND", f"会话不存在：{target}")
        return [row]
    rows = db.list_all_sessions(include_archived=include_archived, limit=limit)
    return list(rows or [])


def _turns_for(db: Any, session_id: str) -> list[dict[str, Any]]:
    return list(db.list_turns(session_id, limit=MAX_EXPORT_TURNS) or [])


def _session_header(session: dict[str, Any]) -> dict[str, Any]:
    keys = (
        "id",
        "project_id",
        "title",
        "agent_mode",
        "workspace_mode",
        "workspace_path",
        "worktree_path",
        "session_branch",
        "created_at",
        "updated_at",
    )
    header: dict[str, Any] = {"type": "session"}
    for key in keys:
        header[key] = session.get(key)
    return header


def render_jsonl(session: dict[str, Any], turns: Sequence[dict[str, Any]]) -> str:
    """会话头 + 每轮一行；空轮次也写头（会话本身是真实数据）。"""

    lines = [json.dumps(_session_header(session), ensure_ascii=False)]
    for turn in turns:
        record = {
            "type": "turn",
            "id": turn.get("id"),
            "seq": turn.get("seq"),
            "role": turn.get("role"),
            "content": turn.get("content") or "",
            "created_at": turn.get("created_at"),
        }
        tool_calls = turn.get("tool_calls") or []
        if tool_calls:
            record["tool_calls"] = tool_calls
        lines.append(json.dumps(record, ensure_ascii=False))
    return "\n".join(lines) + "\n"


def render_markdown(session: dict[str, Any], turns: Sequence[dict[str, Any]]) -> str:
    """人读版本：会话元信息 + 每轮一个二级标题。"""

    title = str(session.get("title") or "").strip() or str(session.get("id") or "session")
    lines = [f"# {title}", ""]
    meta = {
        "session": session.get("id"),
        "project": session.get("project_id"),
        "agent_mode": session.get("agent_mode"),
        "workspace": session.get("workspace_path") or session.get("worktree_path"),
        "created_at": session.get("created_at"),
        "updated_at": session.get("updated_at"),
        "turns": len(turns),
    }
    for key, value in meta.items():
        if value not in (None, ""):
            lines.append(f"- {key}: `{value}`")
    lines.append("")
    for index, turn in enumerate(turns, 1):
        role = str(turn.get("role") or "unknown")
        lines.append(f"## {index}. {role}")
        lines.append("")
        body = str(turn.get("content") or "").strip()
        lines.append(body if body else "_(empty)_")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _default_out_dir(base: Path) -> Path:
    """未显式指定 ``--out`` 时按时间戳建目录，避免静默覆盖上一次导出。"""

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return base / f"sessions-{stamp}"


def export_sessions(
    db: Any,
    sessions: Sequence[dict[str, Any]],
    *,
    out_dir: str | Path | None = None,
    base_dir: str | Path | None = None,
    format: str = "jsonl",
) -> ExportResult:
    """把会话写到 ``out_dir``（未给则 ``base_dir``/sessions-<时间戳>/）。

    没有任何会话时**不建目录、不写文件**，直接返回空结果，由调用方打印
    「没有会话」。
    """

    fmt = _normalize_format(format)
    rows = list(sessions or [])
    directory = Path(out_dir) if out_dir is not None else _default_out_dir(
        Path(base_dir) if base_dir is not None else Path.cwd()
    )
    if not rows:
        return ExportResult(out_dir=directory, format=fmt, sessions=())

    directory.mkdir(parents=True, exist_ok=True)
    suffix = "jsonl" if fmt == "jsonl" else "md"
    exported: list[SessionExport] = []
    try:
        for session in rows:
            sid = str(session.get("id") or "").strip()
            turns = _turns_for(db, sid)
            body = render_jsonl(session, turns) if fmt == "jsonl" else render_markdown(session, turns)
            path = directory / f"{_safe_filename(sid)}.{suffix}"
            path.write_text(body, encoding="utf-8")
            exported.append(
                SessionExport(
                    session_id=sid,
                    title=str(session.get("title") or ""),
                    path=path,
                    turns=len(turns),
                )
            )
    except OSError as exc:
        raise ExportError("EXPORT_WRITE_FAILED", f"写入导出文件失败：{exc}") from exc
    return ExportResult(out_dir=directory, format=fmt, sessions=tuple(exported))
