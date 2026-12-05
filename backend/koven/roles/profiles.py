"""统一 7 角色档案配置中心（P3-01）。

设计约束（05 P3-01 / 07 §1-§3 / A-005）：

- ``architect`` 是 **#1 号档案**，与 ``researcher``…``verifier`` 共用同一个
  :class:`RoleProfile` 结构、同一份 ``role_profiles.json``、同一套校验器；
  本模块不得为 architect 写任何特权分支（唯一相关逻辑是它同样落在写权限红线里）；
- 默认值写在代码里（:data:`_DEFAULT_PROFILE_DATA`），用户覆盖保存在
  ``<KOVEN_HOME>/config/role_profiles.json``（复用 :class:`ConfigStore` 的
  原子写：临时文件 + fsync + ``os.replace``）；
- 每次落盘同步 upsert 到 ``role_profiles`` 表（``id, builtin, archived,
  config_json, updated_at``），供 UI 查询与重启恢复；
- **静态写权限红线**：:data:`WRITE_FORBIDDEN_ROLES` 中的角色（architect /
  researcher / security）永远不得通过接口或 JSON 打开写/删/执行类工具。
  校验函数 :func:`validate_tool_overrides` 违反时抛
  :class:`RolePolicyError`（``code='WRITE_FORBIDDEN'``），模型构造器同款校验，
  因此手工编辑 JSON 也无法突破。

分层：``roles``（第 2 层）可以依赖 ``storage``（第 1 层）与 ``core``（同层）；
``api``（第 4 层）通过本模块访问配置，不在路由里做 SQL / 文件读写。

与旧契约的关系：``koven.schemas.RoleProfile`` 是 P0-06 冻结的前后端契约
镜像（``role_id`` 字段）；P3-01 起**运行期档案事实源是本模块**，前端配置页
（P4-06）切换后再统一契约。本模块不读取 Hermes ``auxiliary.koven_*`` 映射。
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from collections.abc import Mapping
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from koven.core.db import SwarmDB
from koven.schemas import RoleId
from koven.roles.registry import WRITE_FORBIDDEN_ROLE_IDS as _REGISTRY_WRITE_FORBIDDEN
from koven.storage.config_store import ConfigStore
from koven.storage.paths import AppPaths

__all__ = [
    "CONFIG_FILENAME",
    "ROLE_ORDER",
    "RolePolicyError",
    "RoleProfile",
    "RoleProfileStore",
    "WRITE_FORBIDDEN_ROLES",
    "WRITE_TOOL_NAMES",
    "all_default_profiles",
    "default_profile",
    "normalize_role",
    "profile_reasoning_effort",
    "profile_revision",
    "validate_tool_overrides",
]

#: 档案落盘文件（ConfigStore 白名单内）。
CONFIG_FILENAME: Final = "role_profiles.json"

#: 文件结构版本；只做前向兼容提示，读到更高版本仍按已知字段解析。
_SCHEMA_VERSION: Final = 1

#: 7 个内置角色的稳定顺序：``architect`` 固定 #1（05 §二.2）。
ROLE_ORDER: Final[tuple[RoleId, ...]] = (
    RoleId.architect,
    RoleId.researcher,
    RoleId.frontend,
    RoleId.backend,
    RoleId.security,
    RoleId.docs,
    RoleId.verifier,
)

#: 静态写权限红线（05 P3-01 / 07 §2）：代码常量，任何接口或配置文件都改不动。
#: 与 ``roles/registry.py`` 的 ``WRITE_FORBIDDEN_ROLE_IDS`` 必须保持一致
#: （见模块底部断言），但本表是档案层唯一的判定依据。
WRITE_FORBIDDEN_ROLES: Final[tuple[str, ...]] = ("architect", "researcher", "security")

#: 视为「写/删/执行」的工具名。红线角色只要把这些名字打开（True）即拒绝。
#: 用集合 + 前缀双重判定，避免 ``write`` / ``write_multiple_files`` 等别名漏网。
WRITE_TOOL_NAMES: Final[frozenset[str]] = frozenset(
    {
        "write",
        "write_file",
        "write_files",
        "edit",
        "edit_file",
        "apply_patch",
        "patch_file",
        "create_file",
        "delete",
        "delete_file",
        "remove_file",
        "move_file",
        "rename_file",
        "run_command",
        "run_shell",
        "shell",
        "exec",
        "execute",
        "subprocess",
    }
)

_WRITE_TOOL_PREFIXES: Final[tuple[str, ...]] = (
    "write_",
    "edit_",
    "delete_",
    "remove_",
    "create_file",
    "apply_",
    "run_",
    "exec_",
)

#: 同一进程内串行化「读-校验-写 JSON-写 DB」，避免两个请求交错产生半套档案。
_STORE_LOCK = threading.RLock()


class RolePolicyError(Exception):
    """档案策略/路由错误：带稳定 ``code`` 与 HTTP 状态，供 API 原样映射。

    注意：本类**不继承 ValueError**。Pydantic 的 ``mode='after'`` 校验器会把
    ``ValueError`` 包成 ``ValidationError`` 并丢失 ``code``；这里必须让
    ``WRITE_FORBIDDEN`` 穿透到 API 层做 403。
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        hint: str = "",
        status_code: int = 400,
        role: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
        self.status_code = int(status_code)
        self.role = role

    def to_detail(self) -> dict[str, str]:
        """统一 ``HTTPException.detail``：``{code,message,hint}``（与 Projects 一致）。"""
        return {"code": self.code, "message": self.message, "hint": self.hint}

    def __repr__(self) -> str:  # pragma: no cover - 调试辅助
        return f"RolePolicyError(code={self.code!r}, role={self.role!r})"


def _is_write_tool(name: str) -> bool:
    lowered = name.strip().lower()
    if not lowered:
        return False
    if lowered in WRITE_TOOL_NAMES:
        return True
    return lowered.startswith(_WRITE_TOOL_PREFIXES)


def normalize_role(role: object) -> RoleId:
    """把角色 id 归一化为 :class:`RoleId`；未知角色抛 404 ``ROLE_NOT_FOUND``。"""
    if isinstance(role, RoleId):
        return role
    key = str(role or "").strip().lower()
    try:
        return RoleId(key)
    except ValueError as exc:
        raise RolePolicyError(
            "ROLE_NOT_FOUND",
            f"未知角色：{role!r}",
            hint=f"可用角色：{', '.join(r.value for r in ROLE_ORDER)}",
            status_code=404,
            role=key or None,
        ) from exc


def validate_tool_overrides(role: str | RoleId, tool_overrides: Mapping[str, bool]) -> None:
    """静态写权限红线校验：红线角色不得打开任何写/删/执行工具。

    直接构造 :class:`RoleProfile`、走 ``update()``、走 Team Preset、或手工
    编辑 ``role_profiles.json`` 后加载，全部汇入此函数；违反即
    ``WRITE_FORBIDDEN``（403），不存在旁路。
    """
    role_id = normalize_role(role)
    if role_id.value not in WRITE_FORBIDDEN_ROLES:
        return
    violations = sorted(
        str(name)
        for name, enabled in dict(tool_overrides).items()
        if bool(enabled) and _is_write_tool(str(name))
    )
    if violations:
        raise RolePolicyError(
            "WRITE_FORBIDDEN",
            f"角色 {role_id.value} 是只读角色，禁止打开写/删/执行工具：{', '.join(violations)}",
            hint="写权限红线由代码常量 WRITE_FORBIDDEN_ROLES 强制，接口与配置文件均不可覆盖。",
            status_code=403,
            role=role_id.value,
        )


class RoleProfile(BaseModel):
    """统一角色档案（7 个角色同构；``extra='forbid'`` 拒绝未知字段）。"""

    model_config = ConfigDict(extra="forbid")

    role: RoleId
    provider_id: str = ""
    model: str = ""
    reasoning_effort: Literal["low", "medium", "high"] = "medium"
    max_concurrent: int = Field(default=1, ge=1, le=16)
    timeout_seconds: int = Field(default=600, ge=10, le=86_400)
    max_turns: int = Field(default=40, ge=1, le=500)
    skill_budget_chars: int = Field(default=48_000, ge=1_000, le=1_000_000)
    tool_overrides: dict[str, bool] = Field(default_factory=dict)
    mcp_server_ids: list[str] = Field(default_factory=list)
    custom_instructions: str = Field(default="", max_length=20_000)
    #: 预设精灵 id（07 §4，新增自定义角色选外观用）；内置 7 角色缺省 None。
    spawn_key: str | None = Field(default=None, max_length=64)
    #: 色相（07 §5，可选）；内置角色给出品牌色。
    accent: str | None = Field(default=None, max_length=32)

    @model_validator(mode="after")
    def _enforce_write_redline(self) -> "RoleProfile":
        validate_tool_overrides(self.role, self.tool_overrides)
        return self


# ---------------------------------------------------------------------------
# 代码内默认值（所有角色同构；顺序 = ROLE_ORDER）
# ---------------------------------------------------------------------------

#: 默认档案。architect 的字段集合与其余 6 个完全一致，没有任何额外键。
_DEFAULT_PROFILE_DATA: Final[dict[str, dict[str, Any]]] = {
    "architect": {
        "provider_id": "anthropic",
        "model": "claude-sonnet-4-5",
        "reasoning_effort": "high",
        "max_concurrent": 1,
        "timeout_seconds": 900,
        "max_turns": 60,
        "skill_budget_chars": 48_000,
        "tool_overrides": {"write_file": False, "run_command": False},
        "spawn_key": None,
        "accent": "#d97706",
    },
    "researcher": {
        "provider_id": "openai",
        "model": "gpt-5",
        "reasoning_effort": "medium",
        "max_concurrent": 2,
        "timeout_seconds": 600,
        "max_turns": 40,
        "skill_budget_chars": 48_000,
        "tool_overrides": {"write_file": False},
        "spawn_key": None,
        "accent": "#0284c7",
    },
    "frontend": {
        "provider_id": "anthropic",
        "model": "claude-sonnet-4-5",
        "reasoning_effort": "medium",
        "max_concurrent": 2,
        "timeout_seconds": 600,
        "max_turns": 40,
        "skill_budget_chars": 48_000,
        "tool_overrides": {},
        "spawn_key": None,
        "accent": "#db2777",
    },
    "backend": {
        "provider_id": "openai",
        "model": "gpt-5",
        "reasoning_effort": "medium",
        "max_concurrent": 2,
        "timeout_seconds": 600,
        "max_turns": 40,
        "skill_budget_chars": 48_000,
        "tool_overrides": {},
        "spawn_key": None,
        "accent": "#6d28d9",
    },
    "security": {
        "provider_id": "google",
        "model": "gemini-2.5-pro",
        "reasoning_effort": "high",
        "max_concurrent": 1,
        "timeout_seconds": 900,
        "max_turns": 40,
        "skill_budget_chars": 48_000,
        "tool_overrides": {"write_file": False, "run_command": False},
        "spawn_key": None,
        "accent": "#059669",
    },
    "docs": {
        "provider_id": "google",
        "model": "gemini-2.5-flash",
        "reasoning_effort": "low",
        "max_concurrent": 1,
        "timeout_seconds": 600,
        "max_turns": 30,
        "skill_budget_chars": 48_000,
        "tool_overrides": {},
        "spawn_key": None,
        "accent": "#2563eb",
    },
    "verifier": {
        "provider_id": "anthropic",
        "model": "claude-sonnet-4-5",
        "reasoning_effort": "high",
        "max_concurrent": 1,
        "timeout_seconds": 900,
        "max_turns": 50,
        "skill_budget_chars": 48_000,
        #: 审查员只审不改：写/删类工具默认关闭（仍保留 run_command 跑测试与只读检查）。
        #: 这是产品红线的**默认值**，仍可在角色档案里显式改回；要绝对禁止需进
        #: WRITE_FORBIDDEN_ROLES，但那会连 run_command 一起裁掉，审查就没法跑测试了。
        "tool_overrides": {"write_file": False, "edit_file": False, "delete_file": False},
        "spawn_key": None,
        "accent": "#dc2626",
    },
}


def default_profile(role: str | RoleId) -> RoleProfile:
    """返回某角色的出厂档案（每次深拷贝，调用方修改不污染默认值）。"""
    role_id = normalize_role(role)
    data = dict(_DEFAULT_PROFILE_DATA[role_id.value])
    return RoleProfile.model_validate({**data, "role": role_id})


def all_default_profiles() -> dict[str, RoleProfile]:
    """按 :data:`ROLE_ORDER` 返回 7 个出厂档案。"""
    return {role.value: default_profile(role) for role in ROLE_ORDER}


def profile_reasoning_effort(
    role: str | RoleId, paths: AppPaths | str | None = None
) -> str | None:
    """读**生效**角色档案的 ``reasoning_effort``（用户 JSON 覆盖 > 出厂默认）。

    只读、零副作用：不建目录、不写 DB——派发路径每张卡都会调用一次。
    单条 JSON 损坏 / 非法档位按 ``RoleProfileStore.load_all`` 同样的 fail-closed
    规则回落到该角色出厂默认值，绝不把坏值带进运行时。
    """

    role_id = normalize_role(role)
    base = dict(_DEFAULT_PROFILE_DATA[role_id.value])
    fallback = str(base.get("reasoning_effort") or "") or None
    if paths is None:
        return fallback
    try:
        resolved = paths if isinstance(paths, AppPaths) else AppPaths(paths, create=False)
        raw = ConfigStore(resolved).read(CONFIG_FILENAME)
    except Exception:  # noqa: BLE001 - 读配置失败不得阻断派发
        return fallback
    stored = raw.get("profiles") if isinstance(raw, Mapping) else None
    entry = stored.get(role_id.value) if isinstance(stored, Mapping) else None
    if not isinstance(entry, Mapping):
        return fallback
    # 以出厂值为底座再叠加用户覆盖：用户只改了 model 时，不会把 architect 的
    # high 意外冲成 RoleProfile 的字段默认值 medium。
    data = {**base, **{str(k): v for k, v in entry.items() if k != "role"}}
    try:
        profile = RoleProfile.model_validate({**data, "role": role_id})
    except (ValidationError, RolePolicyError):
        return fallback
    effort = str(profile.reasoning_effort or "").strip().lower()
    return effort if effort in ("low", "medium", "high") else fallback


def profile_revision(profile: RoleProfile) -> str:
    """档案的稳定 sha256（JSON 字段排序 + 紧凑分隔符），用于乐观锁。

    前端保存自定义指令时回传上次读到的 ``base_sha256``；与当前磁盘档案不一致
    即说明别处已改，必须 409 而不是覆盖别人的修改。
    """
    payload = json.dumps(
        profile.model_dump(mode="json"),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# 持久化门面
# ---------------------------------------------------------------------------


def _payload(profiles: Mapping[str, RoleProfile]) -> dict[str, Any]:
    return {
        "version": _SCHEMA_VERSION,
        "profiles": {
            role.value: profiles[role.value].model_dump(mode="json") for role in ROLE_ORDER
        },
    }


class RoleProfileStore:
    """角色档案的读写门面：JSON 为事实源，DB 为查询镜像。

    典型用法::

        with RoleProfileStore() as store:
            store.update("backend", {"model": "gpt-5.1"})
            store.load_all()
    """

    def __init__(
        self,
        paths: AppPaths | str | None = None,
        *,
        store: ConfigStore | None = None,
        db: SwarmDB | None = None,
    ) -> None:
        self.paths = paths if isinstance(paths, AppPaths) else AppPaths(paths)
        self.config = store if store is not None else ConfigStore(self.paths)
        self._owns_db = db is None
        self.db = db if db is not None else SwarmDB(self.paths.db_path)

    # ---- 生命周期 -----------------------------------------------------
    def close(self) -> None:
        if self._owns_db:
            self.db.close()

    def __enter__(self) -> "RoleProfileStore":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    @property
    def config_path(self):
        """``config/role_profiles.json`` 的绝对路径（测试/UI 展示用）。"""
        return self.config.path(CONFIG_FILENAME)

    # ---- 读 -----------------------------------------------------------
    def load_all(self) -> dict[str, RoleProfile]:
        """返回 7 个生效档案（代码默认值 + JSON 覆盖，按 ``ROLE_ORDER`` 排序）。

        单条覆盖损坏（未知字段、非法枚举、越权写工具）时**回退该角色的默认值**，
        绝不把非法配置带进运行时；其余角色不受影响。
        """
        profiles = all_default_profiles()
        raw = self.config.read(CONFIG_FILENAME)
        stored = raw.get("profiles")
        if not isinstance(stored, Mapping):
            return profiles
        for role in ROLE_ORDER:
            entry = stored.get(role.value)
            if not isinstance(entry, Mapping):
                continue
            data = {str(k): v for k, v in entry.items() if k != "role"}
            try:
                profiles[role.value] = RoleProfile.model_validate({**data, "role": role})
            except (ValidationError, RolePolicyError):
                # 文件被手工改坏 / 试图打开写权限：保持只读默认值（fail closed）。
                continue
        return profiles

    def get(self, role: str | RoleId) -> RoleProfile:
        role_id = normalize_role(role)
        return self.load_all()[role_id.value]

    def list_persisted(self) -> list[dict[str, Any]]:
        """读取 ``role_profiles`` 表镜像（按 ``ROLE_ORDER``，供验收/排查）。"""
        with self.db.tx() as conn:
            rows = conn.execute(
                "SELECT id, builtin, archived, config_json, updated_at FROM role_profiles"
            ).fetchall()
        by_id = {str(row["id"]): dict(row) for row in rows}
        out: list[dict[str, Any]] = []
        for role in ROLE_ORDER:
            row = by_id.get(role.value)
            if row is None:
                continue
            out.append(
                {
                    "id": role.value,
                    "builtin": bool(row["builtin"]),
                    "archived": bool(row["archived"]),
                    "config": json.loads(row["config_json"]),
                    "updated_at": float(row["updated_at"]),
                }
            )
        return out

    # ---- 写 -----------------------------------------------------------
    def update(
        self,
        role: str | RoleId,
        patch: Mapping[str, Any],
        *,
        base_sha256: str | None = None,
    ) -> RoleProfile:
        """局部更新单角色档案并原子落盘 + upsert DB。

        - 未知角色 → 404 ``ROLE_NOT_FOUND``；
        - 红线角色打开写工具 → 403 ``WRITE_FORBIDDEN``；
        - ``base_sha256`` 与当前档案不一致 → 409 ``PROFILE_CONFLICT``（乐观锁）；
        - 未知字段 / 非法 ``reasoning_effort`` → Pydantic ``ValidationError``（API 422）。
        """
        role_id = normalize_role(role)
        if not isinstance(patch, Mapping):
            raise TypeError("patch 必须是 Mapping[str, Any]")
        if "role" in patch:
            raise RolePolicyError(
                "ROLE_IMMUTABLE",
                "角色 id 不可通过 patch 修改",
                hint="如需迁移角色请新建自定义角色；内置 7 角色 id 固定。",
                status_code=400,
                role=role_id.value,
            )
        with _STORE_LOCK:
            current = self.load_all()
            base = current[role_id.value].model_dump(mode="json")
            if base_sha256 is not None:
                actual = profile_revision(current[role_id.value])
                if str(base_sha256).strip() != actual:
                    raise RolePolicyError(
                        "PROFILE_CONFLICT",
                        f"角色 {role_id.value} 的档案已被其他窗口修改",
                        hint="别处已改，请刷新后再保存。",
                        status_code=409,
                        role=role_id.value,
                    )
            # 未知字段会触发 extra='forbid'；红线在 model_validator 里抛 403。
            candidate = RoleProfile.model_validate({**base, **dict(patch)})
            current[role_id.value] = candidate
            self._commit(current, role=role_id.value)
        return candidate

    def reset(self, role: str | RoleId) -> RoleProfile:
        """恢复出厂档案（保留其他角色的用户覆盖）。"""
        role_id = normalize_role(role)
        with _STORE_LOCK:
            current = self.load_all()
            restored = default_profile(role_id)
            current[role_id.value] = restored
            self._commit(current, role=role_id.value)
        return restored

    def save_all(self, profiles: Mapping[str, RoleProfile]) -> dict[str, RoleProfile]:
        """全量原子替换 7 个档案；缺角色/多余角色/未通过校验一律不落盘。"""
        normalized: dict[str, RoleProfile] = {}
        for role in ROLE_ORDER:
            profile = profiles.get(role.value)
            if profile is None:
                raise RolePolicyError(
                    "INVALID_PROFILE_SET",
                    f"档案集合缺少角色 {role.value}",
                    hint="Team Preset 必须覆盖全部 7 个角色。",
                    status_code=422,
                    role=role.value,
                )
            if not isinstance(profile, RoleProfile):
                raise TypeError(f"{role.value} 的档案必须是 RoleProfile 实例")
            # 二次校验：即使调用方用 model_construct 绕过构造器，红线仍然生效。
            validate_tool_overrides(profile.role, profile.tool_overrides)
            normalized[role.value] = profile
        extra = sorted(set(profiles) - {role.value for role in ROLE_ORDER})
        if extra:
            raise RolePolicyError(
                "INVALID_PROFILE_SET",
                f"档案集合包含未知角色：{', '.join(extra)}",
                status_code=422,
            )
        with _STORE_LOCK:
            self._commit(normalized)
        return normalized

    # ---- 内部 ---------------------------------------------------------
    def _commit(self, profiles: Mapping[str, RoleProfile], *, role: str | None = None) -> None:
        """一次性落盘 + DB upsert；DB 失败时回滚 JSON 到上一个完整版本。"""
        previous = self.config.read(CONFIG_FILENAME)
        self.config.write(CONFIG_FILENAME, _payload(profiles))
        try:
            self._sync_db(profiles)
        except BaseException:
            self.config.write(CONFIG_FILENAME, previous)
            raise

    def _sync_db(self, profiles: Mapping[str, RoleProfile]) -> None:
        now = time.time()
        with self.db.tx() as conn:
            for role in ROLE_ORDER:
                profile = profiles[role.value]
                conn.execute(
                    """
                    INSERT INTO role_profiles (id, builtin, archived, config_json, updated_at)
                    VALUES (?, 1, 0, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        builtin = excluded.builtin,
                        archived = excluded.archived,
                        config_json = excluded.config_json,
                        updated_at = excluded.updated_at
                    """,
                    (
                        role.value,
                        json.dumps(profile.model_dump(mode="json"), ensure_ascii=False),
                        now,
                    ),
                )


assert tuple(WRITE_FORBIDDEN_ROLES) == tuple(_REGISTRY_WRITE_FORBIDDEN), (
    "WRITE_FORBIDDEN_ROLES 必须与 roles.registry.WRITE_FORBIDDEN_ROLE_IDS 一致"
)
