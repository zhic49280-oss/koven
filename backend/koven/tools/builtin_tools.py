"""05 P3-06a：文件 / 命令类私有原子工具（8 个）。

本模块只做**原子能力**，不承担权限策略：角色白名单、``ownership`` glob、
Write-Before-Fresh-Read 与危险命令拦截由 P3-07 ``ToolSandbox`` 在外层统一执行。
这里保留的是每张卡都必须成立的**硬边界**：

* **路径围禁**：除 ``list_dir``/``search_code`` 的读取外，所有路径先 ``resolve``
  再要求 ``is_relative_to(worktree_path)``，``../``、绝对盘符与 Junction 逃逸
  一律 ``PATH_ESCAPE``（P3-07 防线 2 的底座）。
* **二进制安全**：``read_file``/``edit_file`` 前 8KB 含 ``\\x00`` 或 UTF-8 解码
  失败即 ``BINARY_FILE``，绝不把乱码塞进模型上下文。
* **精确编辑**：``edit_file`` 0 命中 ``NO_MATCH``、多命中 ``MULTIPLE_MATCHES``
  并回传全部行号，且**不改动文件**；单命中也走原子写。
* **原子落盘**：``write_file`` 用同目录 ``tempfile`` + ``os.replace``，父目录
  自动创建，失败清理临时文件（不留半文件）。
* **可控子进程**：``run_command`` 绑定 ``worktree_path``、独立进程组，超时用
  ``taskkill /T /F`` 杀**整棵进程树**并回传 ``child_pids``。
* **只读 Git**：``git_inspect`` 只放行 ``status/diff/log/rev-parse/branch``，
  统一注入 ``-c core.longpaths=true``。

约定（见 ``tools/base.py``）：暴露 ``SPECS`` 与 ``async execute(ctx, name, args)``；
可预期失败只抛 :class:`ToolError`；``activity_kind`` 只从 ``TOOL_ACTIVITY`` 取。
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from koven.runtime.interfaces import ToolExecutionResult
from koven.storage.runtime_settings import (
    DEFAULT_COMMAND_TIMEOUT_SEC,
    load_runtime_config,
    shell_preference,
    terminal_timeout_sec,
)
from koven.storage.shell_env import build_argv, resolve_shell
from koven.tools.base import TOOL_ACTIVITY, ToolContext, ToolError, ToolSpec

__all__ = ["SPECS", "execute"]

#: 遍历/搜索一律跳过的目录（05 P3-06 第 5 项；``.tmp`` 是本仓临时目录约定）。
IGNORED_DIRS: frozenset[str] = frozenset(
    {".git", "node_modules", ".venv", "__pycache__", ".tmp"}
)

#: 二进制探测窗口：只看前 8KB，避免大文件全量读取。
BINARY_PROBE_BYTES = 8192

#: 单次工具结果的输出上限，防止把 40MB 日志塞进上下文。
MAX_COMMAND_OUTPUT_CHARS = 20_000
MAX_SEARCH_MATCHES = 200
MAX_LIST_ENTRIES = 2_000

#: ``rg`` 子进程超时（05 P3-06 第 6 项固定 20s）。
RG_TIMEOUT_SEC = 20.0
#: 随包携带的 ``rg.exe`` 相对位置（PyInstaller ``--onedir`` 产物，P5-03）。
#: ``sidecar/bin/rg.exe`` 是首选；其余为 electron-builder 换布局时的兼容位。
BUNDLED_RG_PATHS: tuple[tuple[str, ...], ...] = (
    ("bin", "rg.exe"),
    ("rg.exe",),
    ("_internal", "bin", "rg.exe"),
)
#: 显式覆盖内置 rg 路径（运维/测试用；不写死任何开发机绝对路径）。
RG_PATH_ENV = "KOVEN_RG_PATH"
#: ``git_inspect`` 只读命令超时。
GIT_TIMEOUT_SEC = 30.0
#: 允许的最大命令超时，防止调用方传入离谱值。
MAX_COMMAND_TIMEOUT_SEC = 1_800

#: ``git_inspect`` 白名单（05 P3-06 第 8 项；``branch`` 为只读列举/查询）。
GIT_ALLOWED_OPS: frozenset[str] = frozenset(
    {"status", "diff", "log", "rev-parse", "branch"}
)

#: 即便 op 在白名单内也拒绝的参数：它们会写文件/执行外部命令，破坏只读语义。
GIT_FORBIDDEN_ARG_PREFIXES: tuple[str, ...] = (
    "--output",
    "--exec=",
    "--upload-pack",
    "--receive-pack",
    "--ext-diff",
    "--open-files-in-pager",
)


# ---------------------------------------------------------------------------
# 工具声明（模型可见 schema）
# ---------------------------------------------------------------------------


def _object_schema(
    properties: Mapping[str, Any], required: Sequence[str] = ()
) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": dict(properties),
        "required": list(required),
        "additionalProperties": False,
    }


_PATH_PROP = {"type": "string", "description": "相对 worktree 根的路径（允许中文与空格）"}

SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="read_file",
        description=(
            "按行读取工作区内一个文本文件（带行号）；前 8KB 出现 NUL 或非 UTF-8 "
            "内容时返回 BINARY_FILE。可只读指定行区间，读取成功后刷新上下文锚点。"
        ),
        parameters=_object_schema(
            {
                "path": _PATH_PROP,
                "start_line": {"type": "integer", "minimum": 1, "description": "起始行（1 基，含）"},
                "end_line": {"type": "integer", "minimum": 1, "description": "结束行（1 基，含）"},
            },
            ["path"],
        ),
    ),
    ToolSpec(
        name="write_file",
        description=(
            "原子写入/覆盖工作区内的文本文件（UTF-8，自动建父目录）。"
            "路径越出工作区会被 PATH_ESCAPE 拒绝。"
        ),
        parameters=_object_schema(
            {
                "path": _PATH_PROP,
                "content": {"type": "string", "description": "完整文件内容（UTF-8）"},
            },
            ["path", "content"],
        ),
        write=True,
    ),
    ToolSpec(
        name="edit_file",
        description=(
            "在工作区内做一次精确字符串替换。target 必须**恰好出现一次**："
            "0 次返回 NO_MATCH，多次返回 MULTIPLE_MATCHES（带行号）且不改文件。"
        ),
        parameters=_object_schema(
            {
                "path": _PATH_PROP,
                "target": {"type": "string", "description": "要替换的原文（精确匹配，含缩进）"},
                "replacement": {"type": "string", "description": "替换后的文本（可为空串）"},
            },
            ["path", "target", "replacement"],
        ),
        write=True,
    ),
    ToolSpec(
        name="delete_file",
        description=(
            "删除工作区内的一个**文件**（严禁删除目录）；仅 frontend/backend 角色可用，"
            "目录返回 IS_DIRECTORY，越界返回 PATH_ESCAPE。"
        ),
        parameters=_object_schema({"path": _PATH_PROP}, ["path"]),
        write=True,
        roles=("frontend", "backend"),
    ),
    ToolSpec(
        name="list_dir",
        description=(
            "列出工作区目录树（默认深度 2），目录以 '/' 结尾；"
            "自动忽略 .git/node_modules/.venv/__pycache__/.tmp。"
        ),
        parameters=_object_schema(
            {
                "path": {"type": "string", "description": "相对路径，默认工作区根 '.'"},
                "max_depth": {"type": "integer", "minimum": 1, "maximum": 10, "description": "最大深度，默认 2"},
            }
        ),
    ),
    ToolSpec(
        name="search_code",
        description=(
            "在工作区内按正则搜索文本，返回 'path:line: text'。优先使用随包内置的"
            "ripgrep（bin/rg.exe，20s 超时），其次 PATH 上的 rg；两者都缺失时自动降级为"
            "Python 逐文件扫描。"
        ),
        parameters=_object_schema(
            {
                "query": {"type": "string", "description": "Python/ripgrep 正则表达式"},
                "path": {"type": "string", "description": "搜索起点（相对路径，默认 '.'）"},
                "glob": {"type": "string", "description": "文件名过滤，如 '*.py'"},
            },
            ["query"],
        ),
    ),
    ToolSpec(
        name="run_command",
        description=(
            "在 worktree 根目录执行一条 shell 命令，返回 exit code 与输出；"
            "超时会强制杀掉整棵进程树。执行结果写入 evidence_records 并返回 ev-* 编号。"
        ),
        parameters=_object_schema(
            {
                "command": {"type": "string", "description": "要执行的命令（经系统 shell）"},
                "timeout_sec": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MAX_COMMAND_TIMEOUT_SEC,
                    "description": (
                        "超时秒数；缺省取 config.terminal.timeout_s"
                        f"（配置缺失时为 {DEFAULT_COMMAND_TIMEOUT_SEC}s）"
                    ),
                },
            },
            ["command"],
        ),
        write=True,
    ),
    ToolSpec(
        name="git_inspect",
        description=(
            "只读查看 Git 状态：只允许 status/diff/log/rev-parse/branch，"
            "自动附加 -c core.longpaths=true。"
        ),
        parameters=_object_schema(
            {
                "op": {
                    "type": "string",
                    "enum": sorted(GIT_ALLOWED_OPS),
                    "description": "只读 Git 子命令",
                },
                "args": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "附加参数（如 ['--stat'] 或 ['HEAD~1']）",
                },
            },
            ["op"],
        ),
    ),
)

_SPEC_BY_NAME: dict[str, ToolSpec] = {spec.name: spec for spec in SPECS}


# ---------------------------------------------------------------------------
# 基础工具函数
# ---------------------------------------------------------------------------


def _result(
    name: str,
    content: str,
    *,
    ok: bool = True,
    error_code: str = "",
    evidence_id: str = "",
    child_pids: Sequence[int] = (),
    meta: Mapping[str, Any] | None = None,
) -> ToolExecutionResult:
    """统一构造结果，``activity_kind`` 只从 ``TOOL_ACTIVITY`` 取。"""
    return ToolExecutionResult(
        tool_name=name,
        ok=ok,
        content=content,
        error_code=error_code,
        evidence_id=evidence_id,
        child_pids=tuple(child_pids),
        activity_kind=TOOL_ACTIVITY[name],
        meta=dict(meta or {}),
    )


def _require_str(args: Mapping[str, Any], key: str) -> str:
    value = args.get(key)
    if not isinstance(value, str):
        raise ToolError("INVALID_ARGUMENT", f"参数 {key!r} 必须是字符串")
    return value


def _optional_int(
    args: Mapping[str, Any], key: str, default: int, *, minimum: int, maximum: int
) -> int:
    raw = args.get(key)
    if raw is None:
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise ToolError("INVALID_ARGUMENT", f"参数 {key!r} 必须是整数：{raw!r}") from exc
    if value < minimum or value > maximum:
        raise ToolError(
            "INVALID_ARGUMENT", f"参数 {key!r} 必须在 [{minimum}, {maximum}]：{value}"
        )
    return value


def _worktree_root(ctx: ToolContext) -> Path:
    if not isinstance(ctx.worktree_path, str) or not ctx.worktree_path.strip():
        raise ToolError("INVALID_CONTEXT", "ToolContext.worktree_path 为空，无法确定工作区")
    root = Path(ctx.worktree_path).resolve(strict=False)
    if not root.is_dir():
        raise ToolError(
            "WORKTREE_MISSING", f"工作区目录不存在：{ctx.worktree_path}"
        )
    return root


def _contained(ctx: ToolContext, raw: str) -> tuple[Path, Path, str]:
    """把调用方路径解析到工作区内，返回 ``(root, resolved, rel_posix)``。

    ``Path.resolve(strict=False)`` 会消掉 ``..``、盘符跳转与 Junction 目标，
    随后必须仍是工作区子路径，否则 ``PATH_ESCAPE``。
    """
    root = _worktree_root(ctx)
    if not raw or not raw.strip():
        raise ToolError("INVALID_ARGUMENT", "path 不能为空")
    try:
        candidate = Path(raw)
    except (OSError, ValueError) as exc:
        raise ToolError("INVALID_ARGUMENT", f"路径非法：{raw!r}（{exc}）") from exc
    if not candidate.is_absolute():
        candidate = root / candidate
    try:
        resolved = candidate.resolve(strict=False)
    except OSError as exc:  # pragma: no cover - 极端路径错误
        raise ToolError("INVALID_ARGUMENT", f"无法解析路径 {raw!r}：{exc}") from exc
    try:
        rel = resolved.relative_to(root)
    except ValueError as exc:
        raise ToolError(
            "PATH_ESCAPE",
            f"路径越出工作区：{raw}",
            "只允许操作本卡 worktree 内的路径；不要使用 ../ 或其它盘符。",
        ) from exc
    rel_posix = rel.as_posix()
    return root, resolved, rel_posix


def _ensure_file(path: Path, *, what: str = "文件") -> None:
    if path.is_dir():
        raise ToolError("IS_DIRECTORY", f"{what}是目录而非文件：{path.name}")
    if not path.exists():
        raise ToolError("FILE_NOT_FOUND", f"{what}不存在：{path.name}")


def _decode_text(data: bytes, *, label: str) -> str:
    """前 8KB 含 NUL 或整体 UTF-8 解码失败 → ``BINARY_FILE``。"""
    head = data[:BINARY_PROBE_BYTES]
    if b"\x00" in head:
        raise ToolError(
            "BINARY_FILE",
            f"{label} 是二进制文件（前 {BINARY_PROBE_BYTES}B 含 NUL 字节）",
            "请用专门的二进制工具处理，不要用 read_file/edit_file。",
        )
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ToolError(
            "BINARY_FILE",
            f"{label} 不是 UTF-8 文本（偏移 {exc.start}）：{exc.reason}",
            "请确认文件编码；read_file 只读 UTF-8 文本。",
        ) from exc


def _atomic_write(path: Path, data: bytes) -> None:
    """同目录临时文件 + ``os.replace``，失败清理临时文件。"""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{path.name}.", suffix=".tmpwrite", dir=str(path.parent)
        )
    except OSError as exc:
        raise ToolError("WRITE_FAILED", f"无法创建临时文件：{exc}") from exc
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except OSError as exc:
        raise ToolError("WRITE_FAILED", f"写入失败：{exc}") from exc
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:  # pragma: no cover - best effort
                pass


def _file_meta(data: bytes) -> dict[str, Any]:
    return {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}


def _truncate(text: str, limit: int) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    return text[:limit], True


def _is_alive_windows(pid: int) -> bool:
    """用 ``tasklist`` 判断 pid 是否仍存在（仅杀树后确认使用）。

    输出按**字节**处理：中文 Windows 的提示信息是 GBK，``text=True`` 会因
    UTF-8 解码直接抛 ``UnicodeDecodeError``。
    """
    try:
        proc = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
            capture_output=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):  # pragma: no cover
        return True
    return str(pid).encode() in (proc.stdout or b"")


def _kill_tree(pid: int) -> None:
    """杀掉 ``pid`` 及其全部子孙；Windows ``taskkill /T /F``。"""
    if os.name == "nt":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(pid)],
                capture_output=True,
                creationflags=flags,
                timeout=20,
            )
        except (OSError, subprocess.SubprocessError):  # pragma: no cover
            pass
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and _is_alive_windows(pid):
            time.sleep(0.05)
        return
    try:  # pragma: no cover - 非 Windows 分支
        os.killpg(os.getpgid(pid), 9)
    except OSError:
        pass


def _evidence_id(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, Mapping):
        for key in ("id", "evidence_id"):
            found = value.get(key)
            if isinstance(found, str) and found:
                return found
    return ""


def _record_evidence(ctx: ToolContext, payload: Mapping[str, Any]) -> tuple[str, str]:
    """把证据交给 ``ctx.evidence_sink``，返回 ``(evidence_id, error)``。

    sink 可以是可调用对象，也可以带 ``record`` / ``write_evidence`` / ``add`` /
    ``append`` 方法；返回值必须是 ``ev-*`` 字符串或含 ``id`` 的映射。sink 抛错时
    **不掩盖命令本身的执行结果**：证据错误写进 meta 由上层告警。
    """
    sink = ctx.evidence_sink
    if sink is None:
        return "", ""
    try:
        if callable(sink):
            outcome = sink(dict(payload))
        else:
            for method_name in ("record", "write_evidence", "add", "append"):
                method = getattr(sink, method_name, None)
                if callable(method):
                    outcome = method(dict(payload))
                    break
            else:
                return "", "evidence_sink 既不可调用也没有 record/write_evidence 方法"
    except Exception as exc:  # noqa: BLE001 - 证据失败不得吞掉命令输出
        return "", f"{type(exc).__name__}: {exc}"
    evidence_id = _evidence_id(outcome)
    if not evidence_id:
        return "", f"evidence_sink 未返回证据编号（got {type(outcome).__name__}）"
    return evidence_id, ""


# ---------------------------------------------------------------------------
# 1. read_file
# ---------------------------------------------------------------------------


def _read_file(ctx: ToolContext, args: Mapping[str, Any]) -> ToolExecutionResult:
    _, path, rel = _contained(ctx, _require_str(args, "path"))
    _ensure_file(path)
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise ToolError("READ_FAILED", f"读取失败：{exc}") from exc

    text = _decode_text(data, label=rel)
    lines = text.splitlines()
    total = len(lines)
    start = _optional_int(args, "start_line", 1, minimum=1, maximum=10**9)
    end = _optional_int(args, "end_line", max(total, 1), minimum=1, maximum=10**9)
    if end < start:
        raise ToolError("INVALID_ARGUMENT", f"end_line({end}) 不能小于 start_line({start})")
    selected = lines[start - 1 : end] if total else []
    body = "\n".join(f"{number:>6}\t{line}" for number, line in enumerate(selected, start=start))

    stat = path.stat()
    meta: dict[str, Any] = {
        "path": rel,
        "total_lines": total,
        "start_line": start,
        "end_line": min(end, total),
        "returned_lines": len(selected),
        "encoded_bytes": len(data),
        "mtime": stat.st_mtime,
        **_file_meta(data),
    }
    if not selected:
        body = f"（空文件或所选行区间为空：共 {total} 行）"

    writer = (ctx.extras or {}).get("anchor_writer") if ctx.extras else None
    if callable(writer):
        try:
            writer(rel, meta["sha256"], stat.st_mtime, stat.st_size)
            meta["anchor_written"] = True
        except Exception as exc:  # noqa: BLE001 - 读文件不应因锚点失败而失败
            meta["anchor_written"] = False
            meta["anchor_error"] = f"{type(exc).__name__}: {exc}"

    return _result("read_file", body, meta=meta)


# ---------------------------------------------------------------------------
# 2. write_file
# ---------------------------------------------------------------------------


def _write_file(ctx: ToolContext, args: Mapping[str, Any]) -> ToolExecutionResult:
    _, path, rel = _contained(ctx, _require_str(args, "path"))
    content = _require_str(args, "content")
    if path.is_dir():
        raise ToolError("IS_DIRECTORY", f"目标是目录，不能 write_file：{rel}")

    data = content.encode("utf-8")
    existed = path.exists()
    _atomic_write(path, data)
    stat = path.stat()
    meta = {
        "path": rel,
        "created": not existed,
        "overwritten": existed,
        "mtime": stat.st_mtime,
        **_file_meta(data),
    }
    return _result("write_file", f"wrote {len(data)} bytes to {rel}", meta=meta)


# ---------------------------------------------------------------------------
# 3. edit_file
# ---------------------------------------------------------------------------


def _occurrence_lines(text: str, needle: str) -> list[int]:
    lines: list[int] = []
    cursor = 0
    while True:
        index = text.find(needle, cursor)
        if index < 0:
            return lines
        lines.append(text.count("\n", 0, index) + 1)
        cursor = index + len(needle)


def _edit_file(ctx: ToolContext, args: Mapping[str, Any]) -> ToolExecutionResult:
    _, path, rel = _contained(ctx, _require_str(args, "path"))
    target = _require_str(args, "target")
    replacement = _require_str(args, "replacement")
    if not target:
        raise ToolError("INVALID_ARGUMENT", "target 不能为空字符串")
    _ensure_file(path)
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise ToolError("READ_FAILED", f"读取失败：{exc}") from exc
    text = _decode_text(data, label=rel)

    occurrences = _occurrence_lines(text, target)
    if not occurrences:
        raise ToolError(
            "NO_MATCH",
            f"{rel} 中找不到 target（{len(target)} 字符）",
            "请先用 read_file 确认原文缩进与换行（含 CRLF）。",
        )
    if len(occurrences) > 1:
        where = ", ".join(str(n) for n in occurrences)
        raise ToolError(
            "MULTIPLE_MATCHES",
            f"{rel} 中 target 出现 {len(occurrences)} 次（行 {where}），拒绝替换",
            "请扩大 target 上下文，使其唯一命中。文件未被修改。",
        )

    updated = text.replace(target, replacement, 1)
    new_data = updated.encode("utf-8")
    _atomic_write(path, new_data)
    stat = path.stat()
    meta = {
        "path": rel,
        "line": occurrences[0],
        "removed_chars": len(target),
        "added_chars": len(replacement),
        "mtime": stat.st_mtime,
        **_file_meta(new_data),
    }
    return _result(
        "edit_file", f"replaced 1 occurrence at {rel}:{occurrences[0]}", meta=meta
    )


# ---------------------------------------------------------------------------
# 4. delete_file
# ---------------------------------------------------------------------------


def _delete_file(ctx: ToolContext, args: Mapping[str, Any]) -> ToolExecutionResult:
    _, path, rel = _contained(ctx, _require_str(args, "path"))
    if path.is_dir():
        raise ToolError(
            "IS_DIRECTORY",
            f"delete_file 只删除文件，目标是目录：{rel}",
            "目录删除不在原子工具权限内；请让用户/总控处理。",
        )
    if not path.exists():
        raise ToolError("FILE_NOT_FOUND", f"文件不存在：{rel}")
    try:
        path.unlink()
    except OSError as exc:
        raise ToolError("DELETE_FAILED", f"删除失败：{exc}") from exc
    return _result("delete_file", f"deleted {rel}", meta={"path": rel, "deleted": True})


# ---------------------------------------------------------------------------
# 5. list_dir
# ---------------------------------------------------------------------------


def _list_dir(ctx: ToolContext, args: Mapping[str, Any]) -> ToolExecutionResult:
    raw = args.get("path") or "."
    if not isinstance(raw, str):
        raise ToolError("INVALID_ARGUMENT", "参数 'path' 必须是字符串")
    root, base, rel = _contained(ctx, raw)
    if not base.exists():
        raise ToolError("PATH_NOT_FOUND", f"目录不存在：{rel}")
    if not base.is_dir():
        raise ToolError("NOT_A_DIRECTORY", f"不是目录：{rel}")
    max_depth = _optional_int(args, "max_depth", 2, minimum=1, maximum=10)

    lines: list[str] = []
    truncated = False

    def walk(directory: Path, depth: int) -> None:
        nonlocal truncated
        if truncated:
            return
        try:
            entries = sorted(
                directory.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())
            )
        except OSError as exc:
            lines.append(f"（无法读取 {directory.name}/：{exc}）")
            return
        for entry in entries:
            if entry.is_dir() and entry.name in IGNORED_DIRS:
                continue
            if len(lines) >= MAX_LIST_ENTRIES:
                truncated = True
                return
            entry_rel = entry.relative_to(root).as_posix()
            if entry.is_dir():
                lines.append(entry_rel + "/")
                if depth < max_depth and not entry.is_symlink():
                    walk(entry, depth + 1)
            else:
                lines.append(entry_rel)

    walk(base, 0)
    content = "\n".join(lines) if lines else "（空目录）"
    if truncated:
        content += f"\n… 已截断（最多 {MAX_LIST_ENTRIES} 项）"
    return _result(
        "list_dir",
        content,
        meta={
            "path": rel,
            "max_depth": max_depth,
            "entries": len(lines),
            "truncated": truncated,
        },
    )


# ---------------------------------------------------------------------------
# 6. search_code
# ---------------------------------------------------------------------------


def _normalise_rel(text: str) -> str:
    value = text.replace("\\", "/")
    return value[2:] if value.startswith("./") else value


def find_ripgrep() -> tuple[Path | None, str]:
    """解析 ``rg`` 可执行文件，返回 ``(path, source)``。

    解析顺序（P5-03「内置优先」）：

    1. ``KOVEN_RG_PATH`` 显式覆盖（运维/测试）；
    2. **随包携带**的 ``rg.exe``：PyInstaller ``--onedir`` 产物里 ``sidecar/bin/rg.exe``；
       Electron 打包后即 ``resources/bin/rg.exe``（01 §打包章节），无需用户装任何东西；
    3. ``PATH`` 上的 ``rg``（开发机装了 ripgrep 时走这条）；
    4. 都没有 → ``(None, "none")``，调用方降级到 Python 扫描。

    ``source`` 只用于 ``search_code`` 的 meta 观测（``bundled`` / ``path`` / ``none``），
    不改变任何搜索结果语义。
    """
    override = os.environ.get(RG_PATH_ENV, "").strip()
    if override:
        candidate = Path(override).expanduser()
        if candidate.is_file():
            return candidate, "bundled"

    roots: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        roots.append(Path(meipass))
    if getattr(sys, "frozen", False):
        roots.append(Path(sys.executable).resolve().parent)
        roots.append(Path(sys.executable).resolve().parent.parent)
    for root in roots:
        for parts in BUNDLED_RG_PATHS:
            candidate = root.joinpath(*parts)
            if candidate.is_file():
                return candidate, "bundled"

    found = shutil.which("rg")
    if found:
        return Path(found), "path"
    return None, "none"


def _python_search(
    root: Path, base: Path, query: str, glob: str | None
) -> list[str]:
    try:
        pattern = re.compile(query)
    except re.error as exc:
        raise ToolError("INVALID_PATTERN", f"正则表达式无法编译：{exc}") from exc

    files: list[Path] = []
    if base.is_file():
        files = [base]
    else:
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = sorted(d for d in dirnames if d not in IGNORED_DIRS)
            for filename in sorted(filenames):
                files.append(Path(dirpath) / filename)

    matches: list[str] = []
    for file_path in files:
        rel = file_path.relative_to(root).as_posix()
        if glob and not (fnmatch.fnmatch(rel, glob) or fnmatch.fnmatch(file_path.name, glob)):
            continue
        if len(matches) >= MAX_SEARCH_MATCHES:
            break
        try:
            data = file_path.read_bytes()
        except OSError:
            continue
        if b"\x00" in data[:BINARY_PROBE_BYTES]:
            continue
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            continue
        for number, line in enumerate(text.splitlines(), start=1):
            if pattern.search(line):
                matches.append(f"{rel}:{number}: {line}")
                if len(matches) >= MAX_SEARCH_MATCHES:
                    break
    return matches


def _rg_search(
    root: Path, rel_path: str, query: str, glob: str | None, rg: Path
) -> list[str]:
    """跑 ``rg --json`` 解析命中行；``rg`` 由 :func:`find_ripgrep` 解析后传入。"""
    command = [str(rg), "--json", "--line-number", "--no-heading", "--color", "never"]
    if glob:
        command += ["--glob", glob]
    command += ["-e", query, "--", rel_path]
    try:
        proc = subprocess.run(
            command,
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=RG_TIMEOUT_SEC,
        )
    except subprocess.TimeoutExpired as exc:
        raise ToolError(
            "SEARCH_TIMEOUT", f"ripgrep 超过 {RG_TIMEOUT_SEC:.0f}s 未完成，已终止"
        ) from exc
    if proc.returncode not in (0, 1):
        stderr = (proc.stderr or "").strip()
        if "regex parse error" in stderr or "error parsing glob" in stderr:
            raise ToolError("INVALID_PATTERN", f"搜索表达式无效：{stderr}")
        raise ToolError("SEARCH_FAILED", f"ripgrep 失败（exit {proc.returncode}）：{stderr}")

    matches: list[str] = []
    for raw_line in (proc.stdout or "").splitlines():
        if not raw_line.strip() or len(matches) >= MAX_SEARCH_MATCHES:
            continue
        try:
            event = json.loads(raw_line)
        except json.JSONDecodeError:
            continue
        if event.get("type") != "match":
            continue
        data = event.get("data") or {}
        path_info = data.get("path") or {}
        shown_path = path_info.get("text")
        if shown_path is None and path_info.get("bytes"):
            try:  # pragma: no cover - 非 UTF-8 文件名
                import base64

                shown_path = base64.b64decode(path_info["bytes"]).decode(
                    "utf-8", "replace"
                )
            except Exception:  # noqa: BLE001
                shown_path = "<binary-path>"
        lines_info = data.get("lines") or {}
        text = lines_info.get("text")
        if text is None and lines_info.get("bytes"):  # pragma: no cover
            text = ""
        text = (text or "").rstrip("\r\n")
        matches.append(f"{_normalise_rel(shown_path or '')}:{data.get('line_number')}: {text}")
    return matches


def _search_code(ctx: ToolContext, args: Mapping[str, Any]) -> ToolExecutionResult:
    query = _require_str(args, "query")
    if not query:
        raise ToolError("INVALID_ARGUMENT", "query 不能为空")
    raw_path = args.get("path") or "."
    if not isinstance(raw_path, str):
        raise ToolError("INVALID_ARGUMENT", "参数 'path' 必须是字符串")
    raw_glob = args.get("glob")
    if raw_glob is not None and not isinstance(raw_glob, str):
        raise ToolError("INVALID_ARGUMENT", "参数 'glob' 必须是字符串")
    glob = raw_glob or None

    root, base, rel = _contained(ctx, raw_path)
    if not base.exists():
        raise ToolError("PATH_NOT_FOUND", f"搜索起点不存在：{rel}")

    engine = "python"
    rg_path, rg_source = find_ripgrep()
    matches: list[str] | None = None
    if rg_path is not None:
        try:
            matches = _rg_search(root, rel, query, glob, rg_path)
        except FileNotFoundError:
            # 解析到的 rg 在调用瞬间被删除（升级/安全软件隔离）：退回 Python 扫描。
            rg_source = "missing"
            matches = None
        else:
            engine = "rg"
    if matches is None:
        matches = _python_search(root, base, query, glob)
    truncated = len(matches) >= MAX_SEARCH_MATCHES
    content = "\n".join(matches) if matches else "（无匹配）"
    return _result(
        "search_code",
        content,
        meta={
            "query": query,
            "path": rel,
            "glob": glob or "",
            "engine": engine,
            "rg_source": rg_source,
            "rg_path": str(rg_path) if rg_path is not None and engine == "rg" else "",
            "matches": len(matches),
            "truncated": truncated,
        },
    )


# ---------------------------------------------------------------------------
# 7. run_command
# ---------------------------------------------------------------------------


def _runtime_config(ctx: ToolContext) -> Any:
    """取运行时配置：``ctx.extras`` 注入优先，其次 ``<home>/config.yaml``。

    与 ``memory_tools._memory_config`` 同一条约定（注入优先、读盘其次、最后默认值），
    保证工具层只认一个 ``AppConfig`` 来源；读盘失败已在 ``load_runtime_config`` 里
    回落默认值并 warning，这里不再兜底，避免掩盖错误。
    """

    extras = getattr(ctx, "extras", None) or {}
    for key in ("app_config", "config"):
        holder = extras.get(key)
        if holder is None:
            continue
        if isinstance(holder, Mapping) or getattr(holder, "terminal", None) is not None:
            return holder
    home = extras.get("home") or extras.get("app_home")
    if not home:
        holder = extras.get("paths") or extras.get("app_paths")
        home = getattr(holder, "root", None)
    return load_runtime_config(home)


def _run_command(ctx: ToolContext, args: Mapping[str, Any]) -> ToolExecutionResult:
    command = _require_str(args, "command")
    if not command.strip():
        raise ToolError("INVALID_ARGUMENT", "command 不能为空")

    # 超时：工具入参 > config.terminal.timeout_s > 常量兜底（120s）。
    config = _runtime_config(ctx)
    timeout_sec = _optional_int(
        args,
        "timeout_sec",
        terminal_timeout_sec(config),
        minimum=1,
        maximum=MAX_COMMAND_TIMEOUT_SEC,
    )
    root = _worktree_root(ctx)

    creationflags = 0
    start_new_session = False
    if os.name == "nt":
        creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        # GUI 宿主（Electron）没有控制台：不显示窗口 + 不继承 sidecar 的 stdin
        # 管道，否则 cmd/powershell 可能阻塞在控制台/标准输入上直到超时。
        creationflags |= getattr(subprocess, "CREATE_NO_WINDOW", 0)
    else:  # pragma: no cover - 非 Windows 分支
        start_new_session = True

    # Windows 上 shell=True 固定走 cmd.exe，与主流 agent 的 PowerShell 语义不符；
    # 统一由 shell_env 解析（工具入参 > KOVEN_SHELL > config.terminal.shell > auto）。
    shell = resolve_shell(configured=shell_preference(config))
    argv, shell_note = build_argv(command, shell)

    started = time.monotonic()
    try:
        from koven.storage.toolchain import child_env

        proc = subprocess.Popen(
            argv,
            shell=False,
            cwd=str(root),
            env=child_env(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            creationflags=creationflags,
            start_new_session=start_new_session,
        )
    except OSError as exc:
        raise ToolError("COMMAND_START_FAILED", f"无法启动命令：{exc}") from exc

    timed_out = False
    try:
        stdout, stderr = proc.communicate(timeout=timeout_sec)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_tree(proc.pid)
        try:
            stdout, stderr = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:  # pragma: no cover - 极端僵死
            proc.kill()
            stdout, stderr = proc.communicate()
    elapsed_ms = int((time.monotonic() - started) * 1000)
    exit_code = proc.returncode

    stdout_text, cut_out = _truncate(stdout or "", MAX_COMMAND_OUTPUT_CHARS)
    stderr_text, cut_err = _truncate(stderr or "", MAX_COMMAND_OUTPUT_CHARS)
    meta: dict[str, Any] = {
        "command": command,
        "cwd": str(root),
        "exit_code": exit_code,
        "timed_out": timed_out,
        "duration_ms": elapsed_ms,
        "stdout_truncated": cut_out,
        "stderr_truncated": cut_err,
        "shell": shell.kind,
        "shell_source": shell.source,
        "timeout_sec": timeout_sec,
    }
    if shell_note:
        meta["shell_note"] = shell_note

    evidence_id, evidence_error = _record_evidence(
        ctx,
        {
            "kind": "command",
            "tool": "run_command",
            "session_id": ctx.session_id,
            "run_id": ctx.run_id,
            "card_id": ctx.card_id,
            "role": ctx.role,
            "command": command,
            "cwd": str(root),
            "exit_code": exit_code,
            "timed_out": timed_out,
            "duration_ms": elapsed_ms,
            "stdout_tail": stdout_text[-4000:],
            "stderr_tail": stderr_text[-4000:],
        },
    )
    if evidence_id:
        meta["evidence_id"] = evidence_id
    if evidence_error:
        meta["evidence_error"] = evidence_error

    body = (
        f"command: {command}\n"
        f"cwd: {root}\n"
        f"exit_code: {exit_code}\n"
        f"duration_ms: {elapsed_ms}\n"
        f"stdout:\n{stdout_text}\n"
        f"stderr:\n{stderr_text}"
    )
    if cut_out or cut_err:
        body += f"\n[输出已截断至 {MAX_COMMAND_OUTPUT_CHARS} 字符]"

    if timed_out:
        return _result(
            "run_command",
            f"[COMMAND_TIMEOUT] 命令超过 {timeout_sec}s 未结束，已终止整棵进程树"
            f"（pid={proc.pid}）\n{body}",
            ok=False,
            error_code="COMMAND_TIMEOUT",
            evidence_id=evidence_id,
            child_pids=(proc.pid,),
            meta=meta,
        )
    return _result(
        "run_command",
        body,
        ok=exit_code == 0,
        error_code="" if exit_code == 0 else "COMMAND_FAILED",
        evidence_id=evidence_id,
        child_pids=(proc.pid,),
        meta=meta,
    )


# ---------------------------------------------------------------------------
# 8. git_inspect
# ---------------------------------------------------------------------------


def _git_args(args: Mapping[str, Any]) -> list[str]:
    raw = args.get("args")
    if raw is None:
        return []
    if isinstance(raw, str):
        return shlex.split(raw, posix=os.name != "nt")
    if not isinstance(raw, (list, tuple)):
        raise ToolError("INVALID_ARGUMENT", "参数 'args' 必须是字符串数组")
    result: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            raise ToolError("INVALID_ARGUMENT", "参数 'args' 的每一项都必须是字符串")
        result.append(item)
    return result


def _git_inspect(ctx: ToolContext, args: Mapping[str, Any]) -> ToolExecutionResult:
    op = _require_str(args, "op").strip()
    if op not in GIT_ALLOWED_OPS:
        raise ToolError(
            "GIT_OP_FORBIDDEN",
            f"git_inspect 只允许只读操作 {sorted(GIT_ALLOWED_OPS)}，收到 {op!r}",
            "写操作（push/commit/checkout 等）不在原子工具能力内。",
        )
    extra = _git_args(args)
    for token in extra:
        lowered = token.lower()
        if any(lowered.startswith(prefix) for prefix in GIT_FORBIDDEN_ARG_PREFIXES):
            raise ToolError(
                "GIT_ARG_FORBIDDEN",
                f"git_inspect 拒绝可能写文件/执行命令的参数：{token}",
            )

    root = _worktree_root(ctx)
    git_exec = shutil.which("git") or "git"
    command = [git_exec, "-c", "core.longpaths=true", op, *extra]
    try:
        proc = subprocess.run(
            command,
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=GIT_TIMEOUT_SEC,
        )
    except subprocess.TimeoutExpired as exc:
        raise ToolError(
            "GIT_TIMEOUT", f"git {op} 超过 {GIT_TIMEOUT_SEC:.0f}s 未完成"
        ) from exc
    except OSError as exc:
        raise ToolError("GIT_FAILED", f"无法执行 git：{exc}") from exc

    stdout = proc.stdout or ""
    stderr = proc.stderr or ""
    content = stdout.rstrip("\n")
    if stderr.strip():
        content = f"{content}\n[stderr]\n{stderr.rstrip()}" if content else stderr.rstrip()
    if not content:
        content = f"（git {op} 无输出，exit {proc.returncode}）"
    meta = {"op": op, "args": extra, "argv": command, "exit_code": proc.returncode}
    return _result(
        "git_inspect",
        content,
        ok=proc.returncode == 0,
        error_code="" if proc.returncode == 0 else "GIT_FAILED",
        meta=meta,
    )


# ---------------------------------------------------------------------------
# 分发
# ---------------------------------------------------------------------------

_HANDLERS = {
    "read_file": _read_file,
    "write_file": _write_file,
    "edit_file": _edit_file,
    "delete_file": _delete_file,
    "list_dir": _list_dir,
    "search_code": _search_code,
    "run_command": _run_command,
    "git_inspect": _git_inspect,
}


async def execute(
    ctx: ToolContext, name: str, args: Mapping[str, Any] | None = None
) -> ToolExecutionResult:
    """执行本模块 ``SPECS`` 中的工具；可预期失败抛 :class:`ToolError`。"""
    spec = _SPEC_BY_NAME.get(name)
    handler = _HANDLERS.get(name)
    if spec is None or handler is None:
        raise ToolError("TOOL_NOT_FOUND", f"builtin_tools 不提供工具 {name!r}")
    if spec.roles and ctx.role and ctx.role not in spec.roles:
        raise ToolError(
            "TOOL_FORBIDDEN",
            f"角色 {ctx.role!r} 无权使用 {name}（仅 {', '.join(spec.roles)}）",
        )
    if args is None:
        args = {}
    if not isinstance(args, Mapping):
        raise ToolError("INVALID_ARGUMENT", "args 必须是对象（Mapping）")
    return handler(ctx, args)
