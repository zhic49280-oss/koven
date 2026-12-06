"""团队成员服务：7 个内建角色 + 自定义成员（v16 ``team_members``）。

事实源与边界
------------

- **内建角色不落库**：``architect``…``verifier`` 的身份/标题来自
  :mod:`koven.roles.registry`，外观（``accent``）与技能来自
  :class:`koven.roles.profiles.RoleProfileStore`。这里只把它们投影成成员形状，
  因此 ``GET /roles`` / ``PUT /roles/{role}`` 改了颜色后，团队列表立即跟着变，
  不会出现两份配置漂移。
- **自定义成员只存展示信息**：``name`` / ``base_role`` / ``portrait`` / ``color``
  / ``skills``。``base_role`` 必须是现有 :class:`koven.schemas.RoleId`，
  但自定义成员**不会**进入 :class:`RoleId` 枚举，运行时也不会按它派活；
  ``custom=True`` + :data:`RUNTIME_NOTE` 是 API 对外的诚实说明。
- **软删除**：``DELETE`` 只把 ``archived`` 置 1。历史 ``cards.role`` /
  ``chat_turns.role`` 存的是内建 ``RoleId`` 字符串，从不引用本表，所以归档
  成员不会改动任何历史卡片或会话。
- **分层**：本模块属 ``roles``（第 2 层），只通过 :class:`koven.core.db.SwarmDB`
  的事务接口读写 SQLite；``api/team.py`` 不做 SQL。

自定义成员 id 用「规范化姓名」的 sha256 前缀生成（``member-<12 hex>``）：
同一姓名永远得到同一个 id，重启/重新读取都不会变；姓名一旦创建就不再改 id
（PATCH 改名保留原 id），因此前端把它当稳定主键使用是安全的。
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
from collections.abc import Iterable, Mapping
from typing import Any, Final

from koven.core.db import SwarmDB
from koven.roles.profiles import ROLE_ORDER, RolePolicyError, RoleProfileStore
from koven.roles.registry import BUILT_IN_ROLES
from koven.schemas import RoleId
from koven.storage.paths import AppPaths

__all__ = [
    "RUNTIME_NOTE",
    "TeamMemberStore",
    "member_id_for",
    "normalize_color",
]

#: 对外响应里的运行时说明：自定义成员只是团队展示，不会被派活。
RUNTIME_NOTE: Final = (
    "runtime 目前只认内建 role（architect/researcher/frontend/backend/security/"
    "docs/verifier）；自定义成员仅用于团队展示与 base_role 选择，不会被派活："
    "cards.role / chat_turns.role 仍必须是 RoleId。"
)

#: ``#RGB`` / ``#RRGGBB``；颜色同时接受大小写，存储时统一小写。
_HEX_COLOR: Final = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")

MAX_NAME_LENGTH: Final = 64
MAX_PORTRAIT_LENGTH: Final = 64
MAX_COLOR_LENGTH: Final = 32
MAX_SKILLS: Final = 32
MAX_SKILL_LENGTH: Final = 64

#: 写入白名单（PATCH 只允许这几个键；API 层的 ``extra='forbid'`` 是第一道门）。
_WRITABLE: Final = frozenset({"name", "base_role", "portrait", "color", "skills"})

_ROLE_VALUES: Final = tuple(role.value for role in ROLE_ORDER)
_ROLE_IDS: Final = frozenset(_ROLE_VALUES)


# ---------------------------------------------------------------------------
# 校验（全部抛 RolePolicyError，API 层原样映射成 400/404/409）
# ---------------------------------------------------------------------------


def _fail(code: str, message: str, *, hint: str = "", status: int = 400) -> RolePolicyError:
    return RolePolicyError(code, message, hint=hint, status_code=status)


def _clean_name(value: Any) -> str:
    name = str(value or "").strip()
    if not name:
        raise _fail("INVALID_MEMBER", "成员名称不能为空", hint="name 是 1..64 个字符的显示名。")
    if len(name) > MAX_NAME_LENGTH:
        raise _fail(
            "INVALID_MEMBER",
            f"成员名称超过 {MAX_NAME_LENGTH} 个字符",
            hint="请缩短名称后重试。",
        )
    if any(ord(char) < 32 for char in name):
        raise _fail("INVALID_MEMBER", "成员名称不能包含控制字符")
    return name


def _clean_portrait(value: Any) -> str:
    portrait = str(value or "").strip()
    if len(portrait) > MAX_PORTRAIT_LENGTH:
        raise _fail(
            "INVALID_MEMBER",
            f"portrait 超过 {MAX_PORTRAIT_LENGTH} 个字符",
            hint="portrait 只存头像 id / emoji 这类短标识。",
        )
    return portrait


def normalize_color(value: Any, *, fallback: str = "") -> str:
    """校验并归一化 ``#RGB`` / ``#RRGGBB``；空值回落到 *fallback*（小写）。

    非法颜色抛 ``INVALID_COLOR``（400）。``fallback`` 由调用方从角色档案取，
    保证「不传颜色」时成员仍有可渲染的品牌色，而不是空串。
    """

    raw = str(value or "").strip()
    if not raw:
        return str(fallback or "").strip().lower()
    if len(raw) > MAX_COLOR_LENGTH or not _HEX_COLOR.match(raw):
        raise _fail(
            "INVALID_COLOR",
            f"非法颜色：{raw!r}",
            hint="颜色必须是 #RGB 或 #RRGGBB 十六进制（例如 #6d28d9）。",
        )
    return raw.lower()


def _clean_role(value: Any) -> str:
    if isinstance(value, RoleId):
        key = value.value
    else:
        key = str(value or "").strip().lower()
    if key not in _ROLE_IDS:
        # 注意：角色档案接口对未知角色用 404；团队成员是「新建请求参数非法」，
        # 按本接口约定统一 400，避免调用方把拼错当成资源不存在。
        raise _fail(
            "INVALID_BASE_ROLE",
            f"未知 base_role：{value!r}",
            hint=f"可用内建角色：{', '.join(_ROLE_VALUES)}；自定义成员也必须挂在一个内建角色上。",
        )
    return key


def _clean_skills(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (str, bytes, Mapping)) or not isinstance(value, Iterable):
        raise _fail("INVALID_MEMBER", "skills 必须是字符串数组")
    out: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise _fail("INVALID_MEMBER", "skills 的每一项都必须是字符串")
        skill = item.strip()
        if not skill:
            continue
        if len(skill) > MAX_SKILL_LENGTH:
            raise _fail(
                "INVALID_MEMBER",
                f"skill 超过 {MAX_SKILL_LENGTH} 个字符：{skill[:32]!r}…",
            )
        if skill not in out:
            out.append(skill)
    if len(out) > MAX_SKILLS:
        raise _fail("INVALID_MEMBER", f"skills 最多 {MAX_SKILLS} 项")
    return out


def member_id_for(name: str) -> str:
    """由规范化姓名生成稳定 id：``member-`` + sha256 前 12 位。

    同名（忽略大小写与首尾空白）⇒ 同 id；id 不随读取/重启变化。调用方仍需先
    做重名校验：这里只负责「稳定」，不负责「唯一」。
    """

    digest = hashlib.sha256(str(name or "").strip().casefold().encode("utf-8")).hexdigest()
    return f"member-{digest[:12]}"


def _load_json_list(raw: Any) -> list[str]:
    if isinstance(raw, list):
        return [str(item) for item in raw]
    if raw is None or raw == "":
        return []
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return []
    if not isinstance(parsed, list):
        return []
    return [str(item) for item in parsed]


class TeamMemberStore:
    """团队成员读写门面（自定义成员落 DB，内建角色只做投影）。"""

    def __init__(
        self,
        paths: AppPaths | str | None = None,
        *,
        db: SwarmDB | None = None,
    ) -> None:
        self.paths = paths if isinstance(paths, AppPaths) else AppPaths(paths)
        self._owns_db = db is None
        self.db = db if db is not None else SwarmDB(self.paths.db_path)

    # ---- 生命周期 -----------------------------------------------------

    def close(self) -> None:
        if self._owns_db:
            self.db.close()

    def __enter__(self) -> "TeamMemberStore":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    # ---- 读 -----------------------------------------------------------

    def _role_profiles(self):
        """复用同一个 DB 连接读取生效角色档案（只读 JSON，不建第二个连接）。"""

        return RoleProfileStore(self.paths, db=self.db).load_all()

    def _builtin_members(self) -> list[dict[str, Any]]:
        profiles = self._role_profiles()
        out: list[dict[str, Any]] = []
        for role in ROLE_ORDER:
            spec = BUILT_IN_ROLES[role.value]
            profile = profiles[role.value]
            out.append(
                {
                    "id": role.value,
                    "name": spec.title,
                    "base_role": role.value,
                    "portrait": "",
                    "color": str(profile.accent or ""),
                    "skills": list(spec.default_skills),
                    # 内建角色没有「创建时间」这回事：返回 None 而不是伪造 0。
                    "created_at": None,
                    "archived": False,
                    "builtin": True,
                    "custom": False,
                }
            )
        return out

    def list_members(self, *, include_archived: bool = False) -> list[dict[str, Any]]:
        """7 个内建角色（固定顺序）+ 自定义成员（按创建时间升序）。"""

        members = self._builtin_members()
        sql = "SELECT * FROM team_members"
        params: list[Any] = []
        if not include_archived:
            sql += " WHERE archived = 0"
        sql += " ORDER BY created_at ASC, id ASC"
        with self._lock_conn() as conn:
            rows = conn.execute(sql, params).fetchall()
        members.extend(self._member(row) for row in rows)
        return members

    def get_member(self, member_id: str) -> dict[str, Any] | None:
        """按 id 取成员（内建或自定义）；不存在返回 ``None``。"""

        mid = str(member_id or "").strip()
        if not mid:
            return None
        if mid in _ROLE_IDS:
            return next((item for item in self._builtin_members() if item["id"] == mid), None)
        with self._lock_conn() as conn:
            row = conn.execute(
                "SELECT * FROM team_members WHERE id = ?", (mid,)
            ).fetchone()
        return self._member(row) if row is not None else None

    # ---- 写 -----------------------------------------------------------

    def create(
        self,
        *,
        name: Any,
        base_role: Any,
        portrait: Any = "",
        color: Any = "",
        skills: Any = None,
    ) -> dict[str, Any]:
        """新增自定义成员；同名（忽略大小写）未归档成员已存在 → 409。

        若同名成员此前被归档，则**复用该行**（稳定 id 不变）并解除归档：这既满足
        「归档不占名字」，也不会产生两条同 id 历史。
        """

        clean_name = _clean_name(name)
        role = _clean_role(base_role)
        clean_portrait = _clean_portrait(portrait)
        clean_skills = _clean_skills(skills)
        fallback = self._role_color(role)
        clean_color = normalize_color(color, fallback=fallback)

        with self.db.tx() as conn:
            active = conn.execute(
                "SELECT id FROM team_members WHERE lower(name) = lower(?) AND archived = 0",
                (clean_name,),
            ).fetchone()
            if active is not None:
                raise _fail(
                    "MEMBER_NAME_TAKEN",
                    f"成员名称已存在：{clean_name!r}",
                    hint="同名成员（忽略大小写）不允许重复；请改名或先归档旧成员。",
                    status=409,
                )

            member_id = member_id_for(clean_name)
            archived = conn.execute(
                "SELECT * FROM team_members WHERE lower(name) = lower(?) AND archived = 1 "
                "ORDER BY created_at DESC LIMIT 1",
                (clean_name,),
            ).fetchone()
            if archived is not None:
                # 复用归档行：id/created_at 保持原值，只刷新展示字段并解除归档。
                conn.execute(
                    """
                    UPDATE team_members
                    SET name = ?, base_role = ?, portrait = ?, color = ?, skills = ?, archived = 0
                    WHERE id = ?
                    """,
                    (
                        clean_name,
                        role,
                        clean_portrait,
                        clean_color,
                        _dumps(clean_skills),
                        str(archived["id"]),
                    ),
                )
                row = conn.execute(
                    "SELECT * FROM team_members WHERE id = ?", (str(archived["id"]),)
                ).fetchone()
                return self._member(row)

            # 确定性 id 理论上只在 sha256 碰撞时冲突；真撞上就换后缀而不是覆盖别人。
            if conn.execute("SELECT 1 FROM team_members WHERE id = ?", (member_id,)).fetchone():
                member_id = f"{member_id}-{int(time.time() * 1000) % 10000:04d}"
            conn.execute(
                """
                INSERT INTO team_members (id, name, base_role, portrait, color, skills, created_at, archived)
                VALUES (?, ?, ?, ?, ?, ?, ?, 0)
                """,
                (
                    member_id,
                    clean_name,
                    role,
                    clean_portrait,
                    clean_color,
                    _dumps(clean_skills),
                    time.time(),
                ),
            )
            row = conn.execute("SELECT * FROM team_members WHERE id = ?", (member_id,)).fetchone()
        return self._member(row)

    def update(self, member_id: str, patch: Mapping[str, Any]) -> dict[str, Any]:
        """局部更新自定义成员；内建角色 / 未知 id / 已归档成员分别报错。"""

        mid = str(member_id or "").strip()
        if mid in _ROLE_IDS:
            raise _fail(
                "BUILTIN_MEMBER_IMMUTABLE",
                f"{mid} 是内建角色，不能通过团队接口修改",
                hint=f"内建角色的展示与配置请走 PUT /api/v1/roles/{mid}。",
            )
        unknown = sorted(set(patch) - _WRITABLE)
        if unknown:
            raise _fail(
                "INVALID_MEMBER_PATCH",
                f"不可修改的成员字段：{', '.join(unknown)}",
            )

        with self.db.tx() as conn:
            row = conn.execute("SELECT * FROM team_members WHERE id = ?", (mid,)).fetchone()
            if row is None:
                raise _fail(
                    "MEMBER_NOT_FOUND",
                    f"成员不存在：{mid!r}",
                    hint="自定义成员被归档后仍可用 include_archived=true 查到。",
                    status=404,
                )
            if bool(row["archived"]):
                raise _fail(
                    "MEMBER_ARCHIVED",
                    f"成员 {mid!r} 已归档，不能修改",
                    hint="重新添加同名成员会解除归档并复用该 id。",
                    status=409,
                )
            if not patch:
                return self._member(row)

            updates: dict[str, Any] = {}
            if "name" in patch:
                new_name = _clean_name(patch["name"])
                clash = conn.execute(
                    "SELECT id FROM team_members "
                    "WHERE lower(name) = lower(?) AND archived = 0 AND id != ?",
                    (new_name, mid),
                ).fetchone()
                if clash is not None:
                    raise _fail(
                        "MEMBER_NAME_TAKEN",
                        f"成员名称已存在：{new_name!r}",
                        hint="同名成员（忽略大小写）不允许重复。",
                        status=409,
                    )
                updates["name"] = new_name

            current_role = str(row["base_role"] or "")
            if "base_role" in patch:
                current_role = _clean_role(patch["base_role"])
                updates["base_role"] = current_role
            if "portrait" in patch:
                updates["portrait"] = _clean_portrait(patch["portrait"])
            if "color" in patch:
                fallback = self._role_color(current_role)
                updates["color"] = normalize_color(patch["color"], fallback=fallback)
            if "skills" in patch:
                updates["skills"] = _dumps(_clean_skills(patch["skills"]))

            if updates:
                cols = ", ".join(f"{key} = ?" for key in updates)
                conn.execute(
                    f"UPDATE team_members SET {cols} WHERE id = ?",
                    list(updates.values()) + [mid],
                )
                row = conn.execute(
                    "SELECT * FROM team_members WHERE id = ?", (mid,)
                ).fetchone()
        return self._member(row)

    def archive(self, member_id: str) -> dict[str, Any]:
        """归档（软删除）自定义成员；重复归档幂等，内建角色不可归档。"""

        mid = str(member_id or "").strip()
        if mid in _ROLE_IDS:
            raise _fail(
                "BUILTIN_MEMBER_IMMUTABLE",
                f"{mid} 是内建角色，不能归档",
                hint="内建角色是运行时固定编制，只能改档案，不能删除。",
            )
        with self.db.tx() as conn:
            row = conn.execute("SELECT * FROM team_members WHERE id = ?", (mid,)).fetchone()
            if row is None:
                raise _fail(
                    "MEMBER_NOT_FOUND",
                    f"成员不存在：{mid!r}",
                    status=404,
                )
            if not bool(row["archived"]):
                conn.execute("UPDATE team_members SET archived = 1 WHERE id = ?", (mid,))
                row = conn.execute(
                    "SELECT * FROM team_members WHERE id = ?", (mid,)
                ).fetchone()
        return self._member(row)

    # ---- 内部 ---------------------------------------------------------

    def _lock_conn(self):
        """读路径：短查询直接复用 DAL 连接（与 SwarmDB 的锁语义一致）。"""

        return self.db.tx()

    def _role_color(self, role: str) -> str:
        try:
            profile = RoleProfileStore(self.paths, db=self.db).get(role)
        except Exception:  # noqa: BLE001 - 读档案失败不得阻断成员创建
            return ""
        return str(profile.accent or "")

    @staticmethod
    def _member(row: sqlite3.Row | Mapping[str, Any]) -> dict[str, Any]:
        data = dict(row)
        data["skills"] = _load_json_list(data.get("skills"))
        data["archived"] = bool(data.get("archived", 0))
        data["builtin"] = False
        data["custom"] = True
        return data


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
