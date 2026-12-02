"""自进化提案的**唯一**可写目标白名单与 SHA256 乐观锁目标解析（P4-07）。

红线（05 P4-07 / A-012 同款分级原则）：

- 只允许四类目标：
  1. ``skills/**/*.md``（``<DEV_SWARM_HOME>/skills/`` 下的用户技能 Markdown）；
  2. ``role_profiles.json``，且 Diff 应用后只允许 ``profiles.*.custom_instructions``
     发生变化；
  3. 项目 ``default_dod_commands``（伪路径 ``project:default_dod_commands``）；
  4. 项目根 ``AGENTS.md``。
- 任何 ``.py`` / ``.ts`` / ``.tsx`` / ``.js`` 等代码路径、绝对路径、``..`` 逃逸、
  未知后缀一律 :class:`EvolutionError` ``EVOLUTION_TARGET_FORBIDDEN``。

本模块只做纯文件/DB 读写与哈希，不调用任何模型；属于 ``evolution`` 层（3），
只依赖 ``core`` / ``storage``，不反向依赖 ``api``。
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Mapping

from dev_swarm.core.db import SwarmDB
from dev_swarm.storage.paths import AppPaths, PathEscapeError

__all__ = [
    "AGENTS_TARGET",
    "DOD_TARGET",
    "EvolutionError",
    "ROLE_PROFILES_TARGET",
    "TargetHandle",
    "TargetResolver",
    "canonical_sha256",
    "is_forbidden_code_path",
    "normalize_target_path",
    "validate_target_path",
]

ROLE_PROFILES_TARGET: Final = "role_profiles.json"
DOD_TARGET: Final = "project:default_dod_commands"
AGENTS_TARGET: Final = "AGENTS.md"

#: 明确禁止的代码/脚本后缀。命中即拒绝，无需先检查白名单。
_FORBIDDEN_SUFFIXES: Final[frozenset[str]] = frozenset(
    {
        ".py",
        ".pyi",
        ".pyx",
        ".ts",
        ".tsx",
        ".js",
        ".jsx",
        ".mjs",
        ".cjs",
        ".vue",
        ".svelte",
        ".go",
        ".rs",
        ".java",
        ".kt",
        ".c",
        ".cc",
        ".cpp",
        ".h",
        ".hpp",
        ".cs",
        ".rb",
        ".php",
        ".swift",
        ".sh",
        ".bash",
        ".ps1",
        ".bat",
        ".cmd",
        ".sql",
    }
)

# 说明：不额外维护“代码目录黑名单”；下文的严格白名单已经保证只有规则文本可写，
# 任何未知目录/扩展名都会落到 ``EVOLUTION_TARGET_FORBIDDEN``。


class EvolutionError(Exception):
    """结构化自进化错误：稳定 ``code`` + HTTP 状态，供 API 原样映射。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        hint: str = "",
        status_code: int = 400,
        extra: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
        self.status_code = int(status_code)
        self.extra = dict(extra or {})

    def to_detail(self) -> dict[str, Any]:
        detail: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
            "hint": self.hint,
        }
        detail.update(self.extra)
        return detail


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical_sha256(value: Any) -> str:
    """稳定哈希：``default_dod_commands`` 等结构化配置使用紧凑 JSON。"""
    return sha256_text(json.dumps(value, ensure_ascii=False, separators=(",", ":")))


def normalize_target_path(target_path: str) -> str:
    """统一 ``/`` 分隔并去掉首尾空白；不做任何路径推断。"""
    return str(target_path or "").strip().replace("\\", "/")


def is_forbidden_code_path(target_path: str) -> bool:
    """是否是任何形式的源代码/脚本路径（白名单的反面判据之一）。"""
    normalized = normalize_target_path(target_path).lower()
    if not normalized:
        return True
    suffix = Path(normalized).suffix
    return suffix in _FORBIDDEN_SUFFIXES


def validate_target_path(target_path: str) -> str:
    """校验并规范化目标路径；任何越界/代码路径 → ``EVOLUTION_TARGET_FORBIDDEN``。

    白名单（大小写敏感的文件名按约定保持原样）：
    ``role_profiles.json``、``AGENTS.md``、``project:default_dod_commands``、
    ``skills/**/*.md``。
    """
    raw = str(target_path or "").strip()
    normalized = normalize_target_path(raw)
    if not normalized:
        raise EvolutionError(
            "EVOLUTION_TARGET_FORBIDDEN",
            "提案缺少 target_path",
            hint="目标只能是 skills/**/*.md、role_profiles.json、AGENTS.md 或项目 default_dod_commands。",
        )
    if "\x00" in normalized or normalized.startswith("/") or (
        len(normalized) >= 2 and normalized[1] == ":"
    ):
        raise EvolutionError(
            "EVOLUTION_TARGET_FORBIDDEN",
            f"禁止绝对路径目标：{raw!r}",
            hint="所有目标必须是受控的相对路径。",
        )
    parts = normalized.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise EvolutionError(
            "EVOLUTION_TARGET_FORBIDDEN",
            f"目标路径含非法路径段：{raw!r}",
            hint="禁止 ..、空路径段或点路径。",
        )

    if is_forbidden_code_path(normalized):
        raise EvolutionError(
            "EVOLUTION_TARGET_FORBIDDEN",
            f"禁止修改代码/脚本路径：{raw!r}",
            hint="自进化只能改规则文本（skills/**/*.md、role_profiles.json 的 custom_instructions、AGENTS.md、default_dod_commands），绝不能改 .py/.ts/.tsx/.js 等源码。",
            extra={"target_path": raw},
        )

    if normalized == ROLE_PROFILES_TARGET or normalized == AGENTS_TARGET or normalized == DOD_TARGET:
        return normalized

    if normalized.startswith("skills/") and normalized.endswith(".md") and len(parts) >= 2:
        return normalized

    raise EvolutionError(
        "EVOLUTION_TARGET_FORBIDDEN",
        f"目标不在允许的白名单内：{raw!r}",
        hint="允许：skills/**/*.md、role_profiles.json、AGENTS.md、project:default_dod_commands。",
        extra={"target_path": raw},
    )


def _read_text_exact(path: Path) -> str:
    """按原样读取 UTF-8 文本（``newline=''``，不做 CRLF 转换）。"""
    if not path.is_file():
        return ""
    with path.open("r", encoding="utf-8", errors="surrogateescape", newline="") as handle:
        return handle.read()


def _write_text_atomic(path: Path, text: str) -> None:
    """同目录临时文件 + fsync + ``os.replace``，保证读者看到完整文件。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", errors="surrogateescape", newline="") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _validate_role_profile_change(old_text: str, new_text: str) -> None:
    """``role_profiles.json`` 只允许 ``profiles.*.custom_instructions`` 变化。"""
    if not old_text.strip():
        raise EvolutionError(
            "EVOLUTION_TARGET_FORBIDDEN",
            "role_profiles.json 尚不存在，拒绝在缺少基线时应用提案",
            hint="请先在配置中心保存一次角色档案，再生成/应用提案。",
        )
    try:
        old = json.loads(old_text)
        new = json.loads(new_text)
    except json.JSONDecodeError as exc:
        raise EvolutionError(
            "INVALID_PROPOSAL_CONTENT",
            f"role_profiles.json 不是合法 JSON：{exc}",
            hint="Diff 必须保持 JSON 结构完整。",
        ) from exc
    if not isinstance(old, dict) or not isinstance(new, dict):
        raise EvolutionError("INVALID_PROPOSAL_CONTENT", "role_profiles.json 根节点必须是对象")

    old_profiles = old.get("profiles")
    new_profiles = new.get("profiles")
    if not isinstance(old_profiles, dict) or not isinstance(new_profiles, dict):
        raise EvolutionError("INVALID_PROPOSAL_CONTENT", "role_profiles.json 缺少 profiles 对象")
    if set(old_profiles) != set(new_profiles):
        raise EvolutionError(
            "EVOLUTION_TARGET_FORBIDDEN",
            "role_profiles.json 的 Diff 增删了角色，超出 custom_instructions 边界",
        )

    changed: list[str] = []
    for role in sorted(old_profiles):
        old_profile = old_profiles[role]
        new_profile = new_profiles[role]
        if not isinstance(old_profile, dict) or not isinstance(new_profile, dict):
            raise EvolutionError("INVALID_PROPOSAL_CONTENT", f"角色 {role} 档案不是对象")
        old_rest = {k: v for k, v in old_profile.items() if k != "custom_instructions"}
        new_rest = {k: v for k, v in new_profile.items() if k != "custom_instructions"}
        if old_rest != new_rest:
            raise EvolutionError(
                "EVOLUTION_TARGET_FORBIDDEN",
                f"role_profiles.json 的 Diff 修改了 {role} 的 custom_instructions 之外的字段",
                hint="自进化只能调整角色 custom_instructions，不能改模型/工具权限等。",
            )
        if old_profile.get("custom_instructions") != new_profile.get("custom_instructions"):
            changed.append(role)

    old_other = {k: v for k, v in old.items() if k != "profiles"}
    new_other = {k: v for k, v in new.items() if k != "profiles"}
    if old_other != new_other:
        raise EvolutionError(
            "EVOLUTION_TARGET_FORBIDDEN",
            "role_profiles.json 的 Diff 修改了 profiles 之外的字段",
        )
    if not changed:
        raise EvolutionError("INVALID_PROPOSAL_CONTENT", "Diff 没有改变任何 custom_instructions")


@dataclass(frozen=True)
class TargetHandle:
    """一个已解析、已过白名单校验的目标。"""

    target_path: str
    kind: str  # 'role_profiles' | 'agents' | 'skill_md' | 'default_dod'
    path: Path | None
    project: Mapping[str, Any]
    db: SwarmDB | None = None

    # ---- 读取 / 哈希 -------------------------------------------------
    def _dod_commands(self) -> list[str]:
        """DOD 是 DB 字段而非文件，必须读当前行（写入后校验哈希依赖这一点）。"""
        if self.db is not None:
            current = self.db.get_project(str(self.project.get("id") or ""))
            if current is not None:
                return [str(item) for item in (current.get("default_dod_commands") or [])]
        return [str(item) for item in (self.project.get("default_dod_commands") or [])]

    def read_text(self) -> str:
        if self.kind == "default_dod":
            return json.dumps(self._dod_commands(), ensure_ascii=False, indent=2) + "\n"
        assert self.path is not None
        return _read_text_exact(self.path)

    def sha256(self) -> str:
        if self.kind == "default_dod":
            return canonical_sha256(self._dod_commands())
        return sha256_text(self.read_text())

    def sha256_of_text(self, text: str) -> str:
        if self.kind == "default_dod":
            try:
                value = json.loads(text)
            except json.JSONDecodeError:
                return ""
            if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
                return ""
            return canonical_sha256(value)
        return sha256_text(text)

    # ---- 边界校验 / 写入 ----------------------------------------------
    def validate_new_text(self, new_text: str) -> None:
        if self.kind == "role_profiles":
            _validate_role_profile_change(self.read_text(), new_text)
        elif self.kind == "default_dod":
            try:
                value = json.loads(new_text)
            except json.JSONDecodeError as exc:
                raise EvolutionError(
                    "INVALID_PROPOSAL_CONTENT",
                    f"default_dod_commands Diff 结果不是合法 JSON：{exc}",
                ) from exc
            if not isinstance(value, list) or not all(isinstance(item, str) and item.strip() for item in value):
                raise EvolutionError(
                    "INVALID_PROPOSAL_CONTENT",
                    "default_dod_commands 必须是非空字符串数组",
                )

    def write_text(self, text: str) -> None:
        if self.kind == "default_dod":
            assert self.db is not None
            value = json.loads(text)
            with self.db.tx() as conn:
                conn.execute(
                    "UPDATE projects SET default_dod_commands_json = ?, updated_at = ? WHERE id = ?",
                    (
                        json.dumps(value, ensure_ascii=False),
                        time.time(),
                        str(self.project["id"]),
                    ),
                )
            return
        assert self.path is not None
        _write_text_atomic(self.path, text)


class TargetResolver:
    """把白名单 ``target_path`` 解析到应用数据根 / 项目根的真实位置。"""

    def __init__(self, db: SwarmDB, paths: AppPaths | str | Path | None = None) -> None:
        self.db = db
        self.paths = paths if isinstance(paths, AppPaths) else AppPaths(paths)

    def for_project(self, project: Mapping[str, Any], target_path: str) -> TargetHandle:
        normalized = validate_target_path(target_path)
        root_text = str(project.get("root_path") or "").strip()
        project_root = Path(root_text).resolve() if root_text else None

        if normalized == ROLE_PROFILES_TARGET:
            # 角色档案是“配置中心”的事实源：<DEV_SWARM_HOME>/config/role_profiles.json。
            return TargetHandle(
                normalized,
                "role_profiles",
                self.paths.resolve_inside(self.paths.config_dir / ROLE_PROFILES_TARGET),
                project,
                self.db,
            )
        if normalized == AGENTS_TARGET:
            if project_root is None:
                raise EvolutionError(
                    "EVOLUTION_TARGET_FORBIDDEN",
                    "项目根路径为空，无法定位 AGENTS.md",
                )
            return TargetHandle(normalized, "agents", project_root / AGENTS_TARGET, project, self.db)
        if normalized == DOD_TARGET:
            return TargetHandle(normalized, "default_dod", None, project, self.db)

        # skills/**/*.md 统一落在 <DEV_SWARM_HOME>/skills/，与 SkillsManager 同源。
        relative = normalized[len("skills/") :]
        try:
            path = self.paths.resolve_inside(self.paths.skills_dir / relative)
        except PathEscapeError as exc:  # pragma: no cover - validate_target_path 已挡住 ..
            raise EvolutionError("EVOLUTION_TARGET_FORBIDDEN", str(exc)) from exc
        return TargetHandle(normalized, "skill_md", path, project, self.db)
