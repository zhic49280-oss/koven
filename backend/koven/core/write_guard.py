"""文件锚点与工作区快照（第二/四道防线，core 层，无宿主依赖）。

抽自 ``runtime/tool_sandbox.py`` 的唯一实现，供 sandbox 与 ``harness.executor`` 共用：

- **Write-Before-Fresh-Read**：写已存在文件前必须存在 ``fresh`` 的
  ``context_anchors`` 行；无锚点 → ``WRITE_UNREAD_FILE``，锚点过期 / 磁盘哈希
  偏离 → ``WRITE_STALE_ANCHOR``。
- **后置重扫**：执行 ``run_command`` 前后各拍一次 ``(mtime_ns, size)`` 快照，
  把新增/修改/删除的文件刷新或失效锚点，返回结构化 changeset。

DB 只通过鸭子类型调用既有公共方法（``list_anchors`` / ``upsert_context_anchor``
/ ``get_session``），core 不 import ``core.db``，避免把 storage 细节带进编排层。
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Callable

from koven.core.guard_errors import GuardBlocked

__all__ = [
    "ANCHOR_TYPE",
    "AnchorGuard",
    "diff_snapshots",
    "sha256_file",
    "snapshot_workspace",
]

#: ``context_anchors.anchor_type``（与 ``session_fork`` / 既有测试一致）。
ANCHOR_TYPE = "file"

_HASH_CHUNK = 1 << 20

#: 后置重扫跳过的目录（与 ``builtin_tools.IGNORED_DIRS`` 语义一致，另加构建产物）。
_SNAPSHOT_SKIP_DIRS: frozenset[str] = frozenset(
    {".git", "node_modules", ".venv", "__pycache__", ".tmp", "dist", "build"}
)

#: 单次重扫的文件数上限，避免在巨型工作区里把工具调用拖死。
_SNAPSHOT_MAX_FILES = 5_000


def sha256_file(path: Path) -> str:
    """流式计算文件 sha256（大文件不整块读入内存）。"""

    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(_HASH_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def snapshot_workspace(root: Path) -> dict[str, tuple[int, int]]:
    """工作区 ``(mtime_ns, size)`` 快照；不跟随 junction/symlink 目录。"""

    snapshot: dict[str, tuple[int, int]] = {}
    stack: list[tuple[Path, str]] = [(root, "")]
    while stack:
        directory, prefix = stack.pop()
        try:
            entries = list(os.scandir(directory))
        except OSError:
            continue
        for entry in entries:
            if entry.name in _SNAPSHOT_SKIP_DIRS:
                continue
            rel = f"{prefix}/{entry.name}" if prefix else entry.name
            try:
                if entry.is_dir(follow_symlinks=False):
                    stack.append((Path(entry.path), rel))
                elif entry.is_file(follow_symlinks=False):
                    stat = entry.stat(follow_symlinks=False)
                    snapshot[rel] = (int(stat.st_mtime_ns), int(stat.st_size))
                    if len(snapshot) >= _SNAPSHOT_MAX_FILES:
                        return snapshot
            except OSError:
                continue
    return snapshot


def diff_snapshots(
    before: Mapping[str, tuple[int, int]],
    after: Mapping[str, tuple[int, int]],
) -> tuple[list[str], list[str], list[str]]:
    """返回 ``(added, deleted, modified)``（各自排序）。"""

    added = sorted(set(after) - set(before))
    deleted = sorted(set(before) - set(after))
    modified = sorted(
        path for path in set(after) & set(before) if after[path] != before[path]
    )
    return added, deleted, modified


class AnchorGuard:
    """会话级锚点读写器：检查写前新鲜度、写后刷新、命令后重扫。"""

    def __init__(
        self,
        db: Any,
        *,
        session_id: str,
        workspace_key: str = "session",
        anchor_type: str = ANCHOR_TYPE,
        run_id: str = "",
        project_id: str = "",
    ) -> None:
        self._db = db
        self._session_id = str(session_id or "")
        self._workspace_key = str(workspace_key or "session").strip() or "session"
        self._anchor_type = str(anchor_type or ANCHOR_TYPE)
        self._run_id = str(run_id or "")
        self._project_id_fixed = str(project_id or "")
        self._project_id_cache: str | None = None

    # ------------------------------------------------------------------
    # 锚点读取
    # ------------------------------------------------------------------
    def project_id(self) -> str:
        """惰性解析会话的 ``project_id``（事件/锚点写入需要）。"""

        if self._project_id_fixed:
            return self._project_id_fixed
        if self._project_id_cache is not None:
            return self._project_id_cache
        project_id = ""
        if self._db is not None:
            try:
                row = self._db.get_session(self._session_id)
                if row:
                    project_id = str(row.get("project_id") or "")
            except Exception:  # noqa: BLE001 - 锚点降级
                project_id = ""
        self._project_id_cache = project_id
        return project_id

    def latest_anchor(self, rel: str) -> dict[str, Any] | None:
        """取某相对路径最新的 ``file`` 锚点行；查不到返回 ``None``。"""

        if self._db is None or not rel or rel == ".":
            return None
        try:
            rows = self._db.list_anchors(
                self._session_id,
                workspace_key=self._workspace_key,
                target_path=rel,
                limit=200,
            )
        except Exception:  # noqa: BLE001 - 锚点查询失败不应放行写
            return None
        files = [
            row
            for row in rows
            if str(row.get("anchor_type") or ANCHOR_TYPE) == self._anchor_type
        ]
        if not files:
            return None
        return max(
            files,
            key=lambda row: float(
                row.get("last_verified_at") or row.get("created_at") or 0.0
            ),
        )

    # ------------------------------------------------------------------
    # 防线 3：Write-Before-Fresh-Read
    # ------------------------------------------------------------------
    def check_write(self, rel: str, target: Path) -> None:
        """目标已存在时必须有 fresh 锚点，否则抛 ``GuardBlocked``。"""

        try:
            exists = target.exists()
        except OSError:  # pragma: no cover - 不可读路径按未读处理
            exists = False
        if not exists or target.is_dir():
            return  # 新建文件无需先读；目录交给底层 IS_DIRECTORY
        anchor = self.latest_anchor(rel)
        if anchor is None:
            raise GuardBlocked(
                "WRITE_UNREAD_FILE",
                f"{rel} 尚未读取，禁止盲写",
                "先 read_file 读取该文件建立 fresh 锚点，再执行 write/edit/delete。",
            )
        status = str(anchor.get("status") or "")
        if status != "fresh":
            raise GuardBlocked(
                "WRITE_STALE_ANCHOR",
                f"{rel} 的锚点状态为 {status or 'unknown'}，内容可能已过期",
                "先 read_file 重新锚定（会刷新 sha256），再执行写入。",
            )
        stored = str(anchor.get("content_sha256") or "")
        if stored:
            try:
                current = sha256_file(target)
            except OSError as exc:
                raise GuardBlocked(
                    "WRITE_FAILED", f"无法校验 {rel} 的当前内容：{exc}"
                ) from exc
            if current != stored:
                self.upsert(
                    rel,
                    "",
                    0.0,
                    0,
                    status="stale",
                    stale_reason="文件在锚点之后被外部修改",
                )
                raise GuardBlocked(
                    "WRITE_STALE_ANCHOR",
                    f"{rel} 的磁盘内容已偏离锚点 sha256（外部修改）",
                    "先 read_file 重新锚定，再执行写入。",
                )

    def sync_after_write(self, name: str, rel: str, target: Path) -> None:
        """写成功后刷新锚点；``delete_file`` 或目标消失则标 stale。"""

        if name == "delete_file" or not target.exists():
            if self.latest_anchor(rel) is not None:
                self.upsert(
                    rel,
                    "",
                    0.0,
                    0,
                    status="stale",
                    stale_reason=f"文件已被 {name} 删除",
                )
            return
        try:
            stat = target.stat()
            sha = sha256_file(target)
        except OSError:
            return
        self.upsert(rel, sha, stat.st_mtime, stat.st_size)

    # ------------------------------------------------------------------
    # 锚点写入
    # ------------------------------------------------------------------
    def upsert(
        self,
        rel: str,
        sha256: str,
        mtime: float,
        size: int,
        *,
        status: str = "fresh",
        stale_reason: str = "",
    ) -> dict[str, Any]:
        if self._db is None or not rel or rel == ".":
            return {}
        try:
            return self._db.upsert_context_anchor(
                session_id=self._session_id,
                anchor_type=self._anchor_type,
                target_path=rel,
                workspace_key=self._workspace_key,
                project_id=self.project_id(),
                run_id=self._run_id,
                content_sha256=sha256,
                file_mtime=mtime,
                file_size=int(size),
                status=status,
                stale_reason=stale_reason,
            )
        except Exception:  # noqa: BLE001 - 锚点失败不改变工具本身的成败
            return {}

    def anchor_writer(
        self, rel: str, sha256: str, mtime: float, size: int
    ) -> None:
        """注入 ``ToolContext.extras['anchor_writer']``，供 ``read_file`` 重锚。"""

        self.upsert(str(rel), str(sha256), float(mtime), int(size))

    # ------------------------------------------------------------------
    # 防线 4：后置重扫
    # ------------------------------------------------------------------
    def scan_changes(
        self,
        root: Path,
        before: Mapping[str, tuple[int, int]],
    ) -> dict[str, Any]:
        """对比快照、刷新/失效锚点，返回结构化 changeset。

        调用方负责发事件（sandbox 发 ``context.stale.detected``，harness 把
        changeset 挂进工具结果 meta）。
        """

        after = snapshot_workspace(root)
        added, deleted, modified = diff_snapshots(before, after)
        payload: dict[str, Any] = {
            "files": sorted(set(added) | set(modified) | set(deleted)),
            "added": added,
            "modified": modified,
            "deleted": deleted,
            "anchors_refreshed": 0,
            "anchors_stale": 0,
        }
        if not payload["files"]:
            return payload

        refreshed = 0
        marked = 0
        for rel in added + modified:
            if self.latest_anchor(rel) is None:
                continue  # 没锚点的文件不会被读进上下文，无需刷新/失效
            path = root / rel
            try:
                stat = path.stat()
                sha = sha256_file(path)
            except OSError:
                self.upsert(
                    rel,
                    "",
                    0.0,
                    0,
                    status="stale",
                    stale_reason="run_command 后文件不可读",
                )
                marked += 1
                continue
            self.upsert(rel, sha, stat.st_mtime, stat.st_size)
            refreshed += 1
        for rel in deleted:
            if self.latest_anchor(rel) is None:
                continue
            self.upsert(
                rel,
                "",
                0.0,
                0,
                status="stale",
                stale_reason="文件已被 run_command 删除",
            )
            marked += 1

        payload["anchors_refreshed"] = refreshed
        payload["anchors_stale"] = marked
        return payload


#: 供类型检查/文档引用的可调用签名（不是运行时协议）。
AnchorWriter = Callable[[str, str, float, int], None]
