"""Swarm 专属 Skills 管理器：frontmatter 解析、角色/阶段路由与预算截断（P4-02）。

数据源（统一管理，用户目录优先）：

- 用户技能：``<DEV_SWARM_HOME>/skills/<skill_id>/SKILL.md``，一级子目录即一个技能；
  目录内的 ``LICENSE_NOTICES.md``（或技能根目录的同名文件）作为归属信息随条目返回。
- 内置只读：``roles/role_skills/<role>/*.md``（随包迁移的精选角色技能），
  ``shared/`` 视为不限角色。

frontmatter 由本模块自带的最小解析器处理，只识别一级 ``key: value``、块列表
``- item`` 与内联列表 ``[a, b]``；**不依赖 pyyaml**。字段语义：

- ``name``（必填）、``description``；
- ``roles``：角色白名单（``architect/researcher/frontend/backend/security/docs/verifier``）；
- ``stage`` / ``stages``：适用卡片阶段（``develop/debug/rejection/...``，不设白名单）。

路由优先级：**角色（roles 命中该角色）> 阶段（未限角色且 stages 命中）> 全局
（既未限角色也未限阶段）**；同为角色级时，显式命中当前 stage 的排在前。

预算不足时按「章节（Markdown 标题）→ 段落 → 代码块整体」的粒度截断：
``` / ~~~ 围栏代码块是原子块，任何情况下都不会被切开；放不下的块整体丢弃。
"""

from __future__ import annotations

import re
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, Iterable, Mapping

from ..roles.registry import BUILT_IN_ROLES
from ..storage.config_store import ConfigStore
from ..storage.paths import AppPaths

__all__ = [
    "SKILL_FILENAME",
    "SKILLS_CONFIG_FILENAME",
    "TRUNCATION_MARKER",
    "TIER_ROLE",
    "TIER_STAGE",
    "TIER_GLOBAL",
    "ROLE_WHITELIST",
    "SKILL_NAME_PATTERN",
    "SkillError",
    "SkillMeta",
    "SkillsManager",
    "parse_frontmatter",
    "split_frontmatter",
    "truncate_to_budget",
]

SKILL_FILENAME: Final = "SKILL.md"
LICENSE_FILENAME: Final = "LICENSE_NOTICES.md"
#: 启用状态配置文件名（ConfigStore 原子写）。
SKILLS_CONFIG_FILENAME: Final = "skills.json"

#: 截断标记；长度固定，预算核算时预先扣除。
TRUNCATION_MARKER: Final = "\n\n[...truncated to fit skill budget...]"

TIER_ROLE: Final = "role"
TIER_STAGE: Final = "stage"
TIER_GLOBAL: Final = "global"
_TIER_RANK: Final[Mapping[str, int]] = {TIER_ROLE: 0, TIER_STAGE: 1, TIER_GLOBAL: 2}

#: 角色白名单唯一事实源：``roles/registry.py`` 的 7 个内置角色。
ROLE_WHITELIST: Final[frozenset[str]] = frozenset(BUILT_IN_ROLES)

#: 新建用户技能的目录名/id 规则：小写字母或数字开头，仅含小写字母、数字、``-``、``_``。
#: 只允许单个路径段，天然排除 ``..``、路径分隔符与隐藏目录。
SKILL_NAME_PATTERN: Final = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")

#: 内置技能 id 的固定前缀（``builtin/<role>/<stem>``）。
_BUILTIN_ID_PREFIX: Final = "builtin/"

_SUPPORTED_KEYS: Final[frozenset[str]] = frozenset(
    {"name", "description", "roles", "stage", "stages"}
)

_FENCE_OPEN: Final = re.compile(r"^\s{0,3}(`{3,}|~{3,})(.*)$")
_FENCE_CLOSE: Final = re.compile(r"^\s{0,3}(`{3,}|~{3,})\s*$")
_HEADING: Final = re.compile(r"^\s{0,3}#{1,6}\s")


class SkillError(Exception):
    """结构化技能错误：稳定 ``code`` + HTTP 状态，供 API 原样映射，绝不裸抛。

    与 :class:`dev_swarm.roles.profiles.RolePolicyError` 同形：``to_detail()`` 直接
    作为 ``HTTPException.detail``，前端按 ``code`` 分支而不是解析中文文案。
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        hint: str = "",
        status_code: int = 400,
        skill_id: str | None = None,
        path: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
        self.status_code = int(status_code)
        self.skill_id = skill_id
        self.path = path

    def to_detail(self) -> dict[str, str]:
        detail = {"code": self.code, "message": self.message, "hint": self.hint}
        if self.skill_id is not None:
            detail["skill_id"] = self.skill_id
        if self.path is not None:
            detail["path"] = self.path
        return detail

    def to_dict(self) -> dict[str, str]:
        """列表/JSON 中的序列化形态（与 ``to_detail`` 同键）。"""
        return self.to_detail()

    def __repr__(self) -> str:  # pragma: no cover - 调试辅助
        return f"SkillError(code={self.code!r}, skill_id={self.skill_id!r})"


@dataclass(frozen=True)
class SkillMeta:
    """一个技能声明的元数据（frontmatter 校验后的规范形态）。"""

    id: str
    name: str
    description: str
    roles: tuple[str, ...]
    stages: tuple[str, ...]
    source: str  # "user" | "builtin"
    path: Path
    extra: Mapping[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# frontmatter：最小 YAML 子集（无 pyyaml）
# ---------------------------------------------------------------------------


def split_frontmatter(text: str) -> tuple[str | None, str]:
    """把 ``---`` 围栏切成 ``(frontmatter 原文, 正文)``；无围栏返回 ``(None, 原文)``。

    - 围栏必须在文件首行（允许 BOM / 前置空行）；没有闭合 ``---`` 视为结构化错误。
    - 正文统一 ``strip()``，保证字数统计与注入内容一致。
    """
    if text is None:
        raise SkillError("INVALID_CONTENT", "技能内容为空", status_code=422)
    raw = text.lstrip("\ufeff")
    lines = raw.splitlines()
    start = 0
    while start < len(lines) and not lines[start].strip():
        start += 1
    if start >= len(lines) or lines[start].strip() != "---":
        return None, raw.strip()

    close = None
    for idx in range(start + 1, len(lines)):
        if lines[idx].strip() in ("---", "..."):
            close = idx
            break
    if close is None:
        raise SkillError(
            "UNCLOSED_FRONTMATTER",
            "frontmatter 缺少闭合的 '---' 行",
            hint="frontmatter 必须以 '---' 开始并以同形行结束。",
            status_code=422,
        )
    frontmatter = "\n".join(lines[start + 1 : close])
    body = "\n".join(lines[close + 1 :]).strip()
    return frontmatter, body


def _split_inline_list(raw: str) -> list[str]:
    """按逗号切分内联列表，尊重单/双引号内的逗号。"""
    items: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    for char in raw:
        if quote is not None:
            buf.append(char)
            if char == quote:
                quote = None
            continue
        if char in "\"'":
            quote = char
            buf.append(char)
            continue
        if char == ",":
            items.append("".join(buf).strip())
            buf = []
            continue
        buf.append(char)
    tail = "".join(buf).strip()
    if tail:
        items.append(tail)
    return [item for item in items if item]


def _parse_scalar(raw: str) -> Any:
    value = raw.strip()
    if not value:
        return ""
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        inner = value[1:-1]
        if value[0] == "'":
            return inner.replace("''", "'")
        return inner.replace('\\"', '"').replace("\\\\", "\\")
    if value.startswith("[") and value.endswith("]"):
        inner = value[1:-1].strip()
        return [] if not inner else [_parse_scalar(part) for part in _split_inline_list(inner)]
    return value


def parse_frontmatter(raw: str) -> dict[str, Any]:
    """解析最小 YAML 子集；语法不支持时抛 :class:`SkillError`（结构化）。"""
    data: dict[str, Any] = {}
    lines = raw.splitlines()
    idx = 0
    while idx < len(lines):
        line = lines[idx]
        if not line.strip() or line.lstrip().startswith("#"):
            idx += 1
            continue
        if line[:1] in (" ", "\t"):
            raise SkillError(
                "FRONTMATTER_SYNTAX",
                f"frontmatter 第 {idx + 1} 行缩进非法：只支持一级键值与列表",
                hint="把嵌套结构拍平为一级键；roles/stages 用 [a, b] 或 '- a' 列表。",
                status_code=422,
            )
        if ":" not in line:
            raise SkillError(
                "FRONTMATTER_SYNTAX",
                f"frontmatter 第 {idx + 1} 行不是 'key: value' 形式",
                status_code=422,
            )
        key, _, rest = line.partition(":")
        key = key.strip()
        rest = rest.strip()
        if not key:
            raise SkillError("FRONTMATTER_SYNTAX", f"frontmatter 第 {idx + 1} 行缺少键名", status_code=422)
        if rest:
            data[key] = _parse_scalar(rest)
            idx += 1
            continue

        items: list[str] = []
        nested = False
        nxt = idx + 1
        while nxt < len(lines):
            candidate = lines[nxt]
            stripped = candidate.strip()
            if not stripped:
                nxt += 1
                continue
            if stripped == "-" or stripped.startswith("- "):
                items.append(_parse_scalar(stripped[1:].strip()) if stripped != "-" else "")
                nxt += 1
                continue
            if candidate[:1] in (" ", "\t"):
                nested = True
                nxt += 1
                continue
            break
        if key in _SUPPORTED_KEYS and nested:
            raise SkillError(
                "FRONTMATTER_SYNTAX",
                f"frontmatter 字段 {key!r} 不支持嵌套映射",
                hint="roles/stages 只接受标量、内联列表或 '- ' 块列表。",
                status_code=422,
            )
        data[key] = items if items and not nested else ""
        idx = nxt
    return data


def _normalize_terms(
    value: Any,
    *,
    field_name: str,
    allow_roles: bool = False,
) -> tuple[str, ...]:
    """把 frontmatter 字段规范为去重小写元组；类型非法抛结构化错误。"""
    if value is None or value == "":
        return ()
    if isinstance(value, str):
        raw_items: Iterable[Any] = [part for part in value.split(",")]
    elif isinstance(value, (list, tuple)):
        raw_items = value
    else:
        raise SkillError(
            "INVALID_FRONTMATTER",
            f"frontmatter 字段 {field_name} 必须是字符串或列表，收到 {type(value).__name__}",
            status_code=422,
        )

    terms: list[str] = []
    for item in raw_items:
        if isinstance(item, (list, tuple, dict)):
            raise SkillError(
                "INVALID_FRONTMATTER",
                f"frontmatter 字段 {field_name} 的列表项必须是字符串",
                status_code=422,
            )
        text = str(item).strip().lower()
        if not text:
            continue
        if allow_roles and text not in ROLE_WHITELIST:
            raise SkillError(
                "INVALID_ROLES",
                f"未知角色 {text!r}；允许：{', '.join(sorted(ROLE_WHITELIST))}",
                hint="roles 只接受 7 个内置角色之一。",
                status_code=422,
            )
        if text not in terms:
            terms.append(text)
    return tuple(terms)


def _build_meta(skill_id: str, frontmatter_text: str | None, *, source: str, path: Path) -> SkillMeta:
    if frontmatter_text is None:
        raise SkillError(
            "MISSING_FRONTMATTER",
            "缺少 YAML frontmatter（文件必须以 '---' 开头）",
            hint="至少提供 name 与 description 两个字段。",
            status_code=422,
            skill_id=skill_id,
            path=str(path),
        )
    data = parse_frontmatter(frontmatter_text)
    name = str(data.get("name") or "").strip()
    if not name:
        raise SkillError(
            "MISSING_NAME",
            "frontmatter 缺少必填字段 name",
            status_code=422,
            skill_id=skill_id,
            path=str(path),
        )
    description = str(data.get("description") or "").strip()
    roles = _normalize_terms(data.get("roles"), field_name="roles", allow_roles=True)
    stage_value = data.get("stages")
    if stage_value in (None, "", [], ()) and "stage" in data:
        stage_value = data.get("stage")
    stages = _normalize_terms(stage_value, field_name="stages")
    extra = {key: val for key, val in data.items() if key not in _SUPPORTED_KEYS}
    meta = SkillMeta(
        id=skill_id,
        name=name,
        description=description,
        roles=roles,
        stages=stages,
        source=source,
        path=path,
        extra=extra,
    )
    return meta


def _validate_new_skill_name(name: str) -> str:
    """校验新建技能的目录名（即用户技能 id），非法返回 422 ``INVALID_SKILL_NAME``。"""
    text = str(name or "").strip()
    if not SKILL_NAME_PATTERN.match(text):
        raise SkillError(
            "INVALID_SKILL_NAME",
            f"技能名不合法：{name!r}",
            hint="只允许小写字母/数字开头，长度 1-64，仅含小写字母、数字、'-'、'_'。",
            status_code=422,
            skill_id=text,
        )
    return text


def _validate_user_skill_id(skill_id: str) -> str:
    """校验「已有用户技能」的路径参数：必须是数据根下的单个普通目录名。

    这里刻意比 ``SKILL_NAME_PATTERN`` 宽松，避免历史手工创建的技能（如大写名）
    无法删除/打开；但仍拒绝 ``..``、路径分隔符、NUL 与隐藏目录，防止路径逃逸。
    """
    text = str(skill_id or "").strip()
    invalid = (
        not text
        or text in (".", "..")
        or any(char in text for char in ("/", "\\", "\x00"))
        or text.startswith((".", "_"))
        or text.endswith((" ", "."))
        or len(text) > 128
    )
    if invalid:
        raise SkillError(
            "INVALID_SKILL_ID",
            f"技能 id 不合法：{skill_id!r}",
            hint="只接受用户技能目录的单个目录名，不能包含路径分隔符或 '..'。",
            status_code=422,
            skill_id=text,
        )
    return text


def _clear_disabled(skill_id: str) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """返回一个 ``ConfigStore.update`` mutator：把技能从 disabled 列表移除。"""

    def _mutate(current: dict[str, Any]) -> dict[str, Any]:
        raw = current.get("disabled", [])
        disabled = {str(item) for item in raw if isinstance(item, str)} if isinstance(raw, list) else set()
        disabled.discard(skill_id)
        current["disabled"] = sorted(disabled)
        return current

    return _mutate


# ---------------------------------------------------------------------------
# 预算截断：章节 → 段落 → 代码块整体
# ---------------------------------------------------------------------------


def _blocks(text: str) -> list[str]:
    """按空行切块；围栏代码块（含其内部空行）保持为一个原子块。"""
    blocks: list[str] = []
    buffer: list[str] = []
    fence: tuple[str, int] | None = None
    for line in text.splitlines():
        if fence is not None:
            buffer.append(line)
            match = _FENCE_CLOSE.match(line)
            if match and match.group(1)[0] == fence[0] and len(match.group(1)) >= fence[1]:
                fence = None
                blocks.append("\n".join(buffer))
                buffer = []
            continue
        opening = _FENCE_OPEN.match(line)
        if opening:
            buffer.append(line)
            fence = (opening.group(1)[0], len(opening.group(1)))
            continue
        if not line.strip():
            if buffer:
                blocks.append("\n".join(buffer))
                buffer = []
            continue
        buffer.append(line)
    if buffer:
        blocks.append("\n".join(buffer))
    return blocks


def _sections(text: str) -> list[str]:
    """按 Markdown 标题切章节；标题前的段落作为独立前导章节。"""
    sections: list[str] = []
    current: list[str] = []
    for block in _blocks(text):
        if _HEADING.match(block.splitlines()[0]):
            if current:
                sections.append("\n\n".join(current))
            current = [block]
        else:
            current.append(block)
    if current:
        sections.append("\n\n".join(current))
    return sections


def truncate_to_budget(
    text: str,
    budget: int,
    *,
    marker: str = TRUNCATION_MARKER,
) -> tuple[str, bool]:
    """把 *text* 裁到 ``len(result) <= max(0, budget)``，返回 ``(结果, 是否截断)``。

    粒度严格为「章节 → 块（段落 / 围栏代码块）」，块内部永不切分；因此
    ``` 围栏代码块要么完整保留、要么整块丢弃。放不下任何内容时返回空串。
    """
    source = text or ""
    if budget <= 0:
        return "", bool(source)
    if len(source) <= budget:
        return source, False
    if budget <= len(marker):
        return "", True

    target = budget - len(marker)
    pieces: list[str] = []
    total = 0

    def fits(piece: str) -> bool:
        separator = 2 if pieces else 0
        return total + separator + len(piece) <= target

    def take(piece: str) -> None:
        nonlocal total
        separator = 2 if pieces else 0
        pieces.append(piece)
        total += separator + len(piece)

    for section in _sections(source):
        if fits(section):
            take(section)
            continue
        blocks = _blocks(section)
        for position, block in enumerate(blocks):
            if fits(block):
                # 不允许留下「有标题、无正文」的悬空章节：标题后面紧跟的块
                # 放不下时，标题也一并丢弃，截断点落在真正的章节边界上。
                is_heading = bool(_HEADING.match(block.splitlines()[0]))
                if is_heading and position + 1 < len(blocks):
                    following = blocks[position + 1]
                    separator = 2 if pieces else 0
                    if total + separator + len(block) + 2 + len(following) > target:
                        break
                take(block)
            else:
                break
        break

    body = "\n\n".join(pieces).strip()
    if not body:
        return "", True
    return body + marker, True


# ---------------------------------------------------------------------------
# 管理器
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Record:
    id: str
    source: str
    path: Path
    body: str
    meta: SkillMeta | None
    error: SkillError | None
    license_notices: str | None

    @property
    def valid(self) -> bool:
        return self.meta is not None and self.error is None

    @property
    def chars(self) -> int:
        return len(self.body)


class SkillsManager:
    """扫描/读取/路由 Swarm 技能，并持久化技能启用状态。

    所有磁盘 IO 集中在本类（``core`` 层允许依赖 ``storage``）；API 层只做映射。
    """

    def __init__(
        self,
        paths: AppPaths | str | Path | None = None,
        *,
        builtin_root: Path | str | None = None,
        store: ConfigStore | None = None,
    ) -> None:
        self.paths = paths if isinstance(paths, AppPaths) else AppPaths(paths)
        self.store = store or ConfigStore(self.paths)
        self.skills_root: Path = self.paths.skills_dir
        self.builtin_root: Path = (
            Path(builtin_root).resolve()
            if builtin_root is not None
            else Path(__file__).resolve().parent.parent / "roles" / "role_skills"
        )
        self._records: dict[str, _Record] | None = None

    # ---- 扫描 ---------------------------------------------------------
    def refresh(self) -> None:
        """丢弃扫描缓存（启用状态变化不需要，用户新增技能后调用）。"""
        self._records = None

    def _root_license(self) -> str | None:
        for root in (self.skills_root, self.builtin_root):
            notices = self._read_notice(root)
            if notices:
                return notices
        return None

    @staticmethod
    def _read_notice(directory: Path) -> str | None:
        target = directory / LICENSE_FILENAME
        if not target.is_file():
            return None
        try:
            text = target.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            return None
        return text or None

    def _scan(self) -> dict[str, _Record]:
        if self._records is not None:
            return self._records
        fallback_license = self._root_license()
        records: dict[str, _Record] = {}

        for record in self._scan_user_skills(fallback_license):
            records[record.id] = record
        for record in self._scan_builtin_skills(fallback_license):
            records.setdefault(record.id, record)

        self._records = records
        return records

    def _scan_user_skills(self, fallback_license: str | None) -> list[_Record]:
        if not self.skills_root.is_dir():
            return []
        out: list[_Record] = []
        for entry in sorted(self.skills_root.iterdir(), key=lambda p: p.name.lower()):
            if not entry.is_dir() or entry.name.startswith((".", "_")):
                continue
            skill_file = entry / SKILL_FILENAME
            if not skill_file.is_file():
                continue
            out.append(self._load_record(entry.name, skill_file, "user", fallback_license))
        return out

    def _scan_builtin_skills(self, fallback_license: str | None) -> list[_Record]:
        if not self.builtin_root.is_dir():
            return []
        out: list[_Record] = []
        for role_dir in sorted(self.builtin_root.iterdir(), key=lambda p: p.name.lower()):
            if not role_dir.is_dir() or role_dir.name.startswith((".", "_")):
                continue
            role_name = role_dir.name.lower()
            default_roles = () if role_name == "shared" else (role_name,)
            if role_name != "shared" and role_name not in ROLE_WHITELIST:
                continue
            for skill_file in sorted(role_dir.glob("*.md"), key=lambda p: p.name.lower()):
                skill_id = f"builtin/{role_name}/{skill_file.stem}"
                record = self._load_record(
                    skill_id,
                    skill_file,
                    "builtin",
                    fallback_license,
                    default_roles=default_roles,
                )
                out.append(record)
        return out

    def _load_record(
        self,
        skill_id: str,
        path: Path,
        source: str,
        fallback_license: str | None,
        *,
        default_roles: tuple[str, ...] = (),
    ) -> _Record:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            error = SkillError(
                "SKILL_UNREADABLE",
                f"技能文件不可读：{exc}",
                status_code=422,
                skill_id=skill_id,
                path=str(path),
            )
            return _Record(skill_id, source, path, "", None, error, fallback_license)

        try:
            frontmatter, body = split_frontmatter(text)
            if frontmatter is None:
                raise SkillError(
                    "MISSING_FRONTMATTER",
                    "缺少 YAML frontmatter（文件必须以 '---' 开头）",
                    hint="至少提供 name 与 description 两个字段。",
                    status_code=422,
                    skill_id=skill_id,
                    path=str(path),
                )
            meta = _build_meta(skill_id, frontmatter, source=source, path=path)
        except SkillError as exc:
            exc.skill_id = exc.skill_id or skill_id
            return _Record(skill_id, source, path, "", None, exc, fallback_license)

        if default_roles and not meta.roles:
            meta = SkillMeta(
                id=meta.id,
                name=meta.name,
                description=meta.description,
                roles=default_roles,
                stages=meta.stages,
                source=meta.source,
                path=meta.path,
                extra=meta.extra,
            )
        license_notices = self._read_notice(path.parent) or fallback_license
        return _Record(skill_id, source, path, body, meta, None, license_notices)

    # ---- 启用状态 -----------------------------------------------------
    def _disabled_ids(self) -> set[str]:
        config = self.store.read(SKILLS_CONFIG_FILENAME)
        raw = config.get("disabled", [])
        if not isinstance(raw, list):
            return set()
        return {str(item) for item in raw if isinstance(item, str) and item}

    def is_enabled(self, skill_id: str, *, disabled: set[str] | None = None) -> bool:
        pool = self._disabled_ids() if disabled is None else disabled
        return skill_id not in pool

    def set_enabled(self, skill_id: str, enabled: bool) -> dict[str, Any]:
        """启用/禁用技能并原子落盘；未知技能 → 404 ``SKILL_NOT_FOUND``。"""
        record = self._scan().get(skill_id)
        if record is None:
            raise SkillError(
                "SKILL_NOT_FOUND",
                f"技能不存在：{skill_id}",
                hint="先调用 GET /api/v1/skills 获取有效技能 id。",
                status_code=404,
                skill_id=skill_id,
            )

        def _mutate(current: dict[str, Any]) -> dict[str, Any]:
            raw = current.get("disabled", [])
            disabled = {str(item) for item in raw if isinstance(item, str)} if isinstance(raw, list) else set()
            if enabled:
                disabled.discard(skill_id)
            else:
                disabled.add(skill_id)
            current["disabled"] = sorted(disabled)
            return current

        self.store.update(SKILLS_CONFIG_FILENAME, _mutate)
        return self._serialize(record, disabled=self._disabled_ids())

    # ---- 用户技能 CRUD / 目录 ----------------------------------------
    def is_builtin(self, skill_id: str) -> bool:
        """判断 id 是否属于内置只读技能。

        ``builtin/`` 前缀快速命中（即使该内置文件已被删除也按内置处理，避免
        将来同名用户技能被误删）；其余 id 以实际扫描到的 ``source`` 为准。
        """
        text = str(skill_id or "").strip()
        if text.startswith(_BUILTIN_ID_PREFIX):
            return True
        record = self._scan().get(text)
        return record is not None and record.source == "builtin"

    def _user_skill_dir(self, skill_id: str) -> Path:
        """解析用户技能目录并做白名单校验（单层目录、必须在 skills 根内）。

        - 内置技能 → 403 ``BUILTIN_SKILL_READONLY``；
        - 路径参数非法/逃逸 → 422 ``INVALID_SKILL_ID``；
        - 目录或 ``SKILL.md`` 不存在 → 404 ``SKILL_NOT_FOUND``。
        """
        if self.is_builtin(skill_id):
            raise SkillError(
                "BUILTIN_SKILL_READONLY",
                f"内置技能只读，不能删除或打开：{skill_id}",
                hint="内置技能随安装包发布，请在用户技能目录中另建一个技能。",
                status_code=403,
                skill_id=str(skill_id or ""),
            )
        name = _validate_user_skill_id(skill_id)
        try:
            target = self.paths.resolve_inside(self.skills_root / name)
        except ValueError as exc:  # PathEscapeError 是 ValueError 子类
            raise SkillError(
                "INVALID_SKILL_ID",
                f"技能路径逃逸出技能目录：{skill_id!r}",
                status_code=422,
                skill_id=name,
            ) from exc
        # 只允许 skills_root 的直接子目录（``_validate_user_skill_id`` 已排除分隔符，
        # 这里再校验一次，防止符号链接等平台差异）。
        if target.parent != self.skills_root or not target.is_dir():
            raise SkillError(
                "SKILL_NOT_FOUND",
                f"用户技能不存在：{skill_id}",
                hint="先调用 GET /api/v1/skills 确认技能 id。",
                status_code=404,
                skill_id=name,
            )
        if not (target / SKILL_FILENAME).is_file():
            raise SkillError(
                "SKILL_NOT_FOUND",
                f"用户技能缺少 {SKILL_FILENAME}：{skill_id}",
                status_code=404,
                skill_id=name,
                path=str(target),
            )
        return target

    def user_skill_dir(self, skill_id: str) -> Path:
        """返回用户技能目录（白名单校验后）；供 API 层交给 ``storage.reveal``。"""
        return self._user_skill_dir(skill_id)

    def create_user_skill(self, name: str, content: str) -> dict[str, Any]:
        """在 ``<skills_dir>/<name>/SKILL.md`` 新建用户技能。

        ``name`` 必须是合法的单段目录名；``content`` 必须是带 YAML frontmatter 的
        Markdown。先完整校验再落盘，非法内容不会留下半成品目录。
        """
        skill_id = _validate_new_skill_name(name)
        if not isinstance(content, str) or not content.strip():
            raise SkillError(
                "INVALID_CONTENT",
                "技能内容不能为空",
                hint="content 必须是带 '---' frontmatter 的 Markdown 文本。",
                status_code=422,
                skill_id=skill_id,
            )

        frontmatter, _body = split_frontmatter(content)
        if frontmatter is None:
            raise SkillError(
                "MISSING_FRONTMATTER",
                "缺少 YAML frontmatter（文件必须以 '---' 开头）",
                hint="至少提供 name 与 description 两个字段。",
                status_code=422,
                skill_id=skill_id,
            )

        try:
            target_dir = self.paths.resolve_inside(self.skills_root / skill_id)
        except ValueError as exc:
            raise SkillError(
                "INVALID_SKILL_NAME",
                f"技能名解析后逃逸出技能目录：{name!r}",
                status_code=422,
                skill_id=skill_id,
            ) from exc

        target = target_dir / SKILL_FILENAME
        # 校验 frontmatter（name 必填、roles 白名单等），失败时目录尚未创建。
        _build_meta(skill_id, frontmatter, source="user", path=target)

        if target_dir.exists():
            raise SkillError(
                "SKILL_EXISTS",
                f"技能已存在：{skill_id}",
                hint="换个 name，或先 DELETE 再新建。",
                status_code=409,
                skill_id=skill_id,
                path=str(target_dir),
            )

        try:
            target_dir.mkdir(parents=True, exist_ok=False)
        except FileExistsError as exc:  # 并发创建时兜底
            raise SkillError(
                "SKILL_EXISTS",
                f"技能已存在：{skill_id}",
                status_code=409,
                skill_id=skill_id,
            ) from exc

        tmp = target_dir / f".{SKILL_FILENAME}.tmp"
        try:
            text = content if content.endswith("\n") else content + "\n"
            tmp.write_text(text, encoding="utf-8")
            tmp.replace(target)
        except OSError as exc:
            shutil.rmtree(target_dir, ignore_errors=True)
            raise SkillError(
                "SKILL_WRITE_FAILED",
                f"写入技能失败：{exc}",
                status_code=500,
                skill_id=skill_id,
                path=str(target),
            ) from exc

        self.refresh()
        # 同名技能曾被删除但 skills.json 里残留 disabled 记录时，新建应默认启用。
        if skill_id in self._disabled_ids():
            self.store.update(SKILLS_CONFIG_FILENAME, _clear_disabled(skill_id))
        record = self._scan().get(skill_id)
        if record is None:  # pragma: no cover - 刚落盘即可扫描到
            raise SkillError("SKILL_NOT_FOUND", f"技能创建后不可见：{skill_id}", status_code=500)
        return self._serialize(record, disabled=self._disabled_ids())

    def delete_user_skill(self, skill_id: str) -> dict[str, Any]:
        """删除用户技能目录；内置技能 403，未知用户技能 404。"""
        target = self._user_skill_dir(skill_id)
        try:
            shutil.rmtree(target)
        except OSError as exc:
            raise SkillError(
                "SKILL_DELETE_FAILED",
                f"删除技能失败：{exc}",
                status_code=500,
                skill_id=str(skill_id or ""),
                path=str(target),
            ) from exc

        self.refresh()
        # 清理启用状态里的残留 id；清理失败不应让「目录已删除」变成 500。
        try:
            self.store.update(SKILLS_CONFIG_FILENAME, _clear_disabled(str(skill_id or "")))
        except OSError:
            pass
        return {"ok": True, "id": str(skill_id or "")}

    # ---- 查询 ---------------------------------------------------------
    def _serialize(self, record: _Record, *, disabled: set[str] | None = None) -> dict[str, Any]:
        meta = record.meta
        return {
            "id": record.id,
            "name": meta.name if meta else record.id,
            "description": meta.description if meta else "",
            "roles": list(meta.roles) if meta else [],
            "stages": list(meta.stages) if meta else [],
            "source": record.source,
            "chars": record.chars,
            "enabled": self.is_enabled(record.id, disabled=disabled),
            "valid": record.valid,
            "error": record.error.to_dict() if record.error else None,
            "path": str(record.path),
            "license_notices": record.license_notices,
        }

    @staticmethod
    def _applicable(record: _Record, role: str | None, stage: str | None) -> bool:
        meta = record.meta
        if meta is None:
            return role is None and stage is None
        if role and meta.roles and role not in meta.roles:
            return False
        if stage and meta.stages and stage not in meta.stages:
            return False
        return True

    def list_skills(
        self,
        role: str | None = None,
        stage: str | None = None,
        *,
        include_builtin: bool = True,
    ) -> list[dict[str, Any]]:
        """列出技能（可按角色/阶段过滤，附带字数与启用状态）。

        未通过 frontmatter 校验的技能也会以 ``valid=false`` + ``error`` 返回，
        便于配置中心直接展示问题；一旦传入 role/stage 过滤，它们不参与匹配
        （非法元数据无法判定归属）。
        """
        role_id = str(role or "").strip().lower() or None
        stage_id = str(stage or "").strip().lower() or None
        disabled = self._disabled_ids()
        out: list[dict[str, Any]] = []
        for record in self._scan().values():
            if not include_builtin and record.source == "builtin":
                continue
            if not self._applicable(record, role_id, stage_id):
                continue
            out.append(self._serialize(record, disabled=disabled))
        return out

    def load(self, skill_id: str, *, include_builtin: bool = True) -> dict[str, Any]:
        """读取单个技能正文与字数；非法 frontmatter → 结构化 :class:`SkillError`。"""
        record = self._scan().get(str(skill_id or "").strip())
        if record is None or (not include_builtin and record.source == "builtin"):
            raise SkillError(
                "SKILL_NOT_FOUND",
                f"技能不存在：{skill_id}",
                hint="先调用 GET /api/v1/skills 获取有效技能 id。",
                status_code=404,
                skill_id=str(skill_id or ""),
            )
        if record.error is not None:
            raise record.error
        payload = self._serialize(record)
        payload["body"] = record.body
        return payload

    # ---- 路由 ---------------------------------------------------------
    def _route_candidates(
        self,
        role: str,
        stage: str,
        *,
        include_builtin: bool,
    ) -> tuple[list[tuple[int, int, _Record]], list[dict[str, str]]]:
        disabled = self._disabled_ids()
        chosen: list[tuple[int, int, _Record]] = []
        skipped: list[dict[str, str]] = []
        for record in self._scan().values():
            if not include_builtin and record.source == "builtin":
                continue
            if record.error is not None or record.meta is None:
                skipped.append({"id": record.id, "reason": "invalid_frontmatter"})
                continue
            if record.id in disabled:
                skipped.append({"id": record.id, "reason": "disabled"})
                continue
            if not record.body.strip():
                skipped.append({"id": record.id, "reason": "empty_body"})
                continue

            meta = record.meta
            stage_rank = 1
            if meta.roles:
                if role not in meta.roles:
                    skipped.append({"id": record.id, "reason": "role_mismatch"})
                    continue
                tier = _TIER_RANK[TIER_ROLE]
                if meta.stages:
                    if stage not in meta.stages:
                        skipped.append({"id": record.id, "reason": "stage_mismatch"})
                        continue
                    stage_rank = 0
            elif meta.stages:
                if stage not in meta.stages:
                    skipped.append({"id": record.id, "reason": "stage_mismatch"})
                    continue
                tier = _TIER_RANK[TIER_STAGE]
            else:
                tier = _TIER_RANK[TIER_GLOBAL]
            chosen.append((tier, stage_rank, record))

        chosen.sort(key=lambda item: (item[0], item[1], item[2].id))
        return chosen, skipped

    def route(
        self,
        role: str,
        stage: str = "develop",
        budget_chars: int = 48_000,
        *,
        include_builtin: bool = False,
    ) -> dict[str, Any]:
        """按「角色 > 阶段 > 全局」挑选技能，并在 ``budget_chars`` 内组装注入文本。

        返回的 ``used_chars`` 恒等于 ``len(content)`` 且 ``<= budget_chars``；
        ``skills`` 里逐条给出实际注入的 tier / 字数 / 是否被截断。
        """
        role_id = str(role or "").strip().lower()
        stage_id = str(stage or "develop").strip().lower() or "develop"
        try:
            budget = int(budget_chars)
        except (TypeError, ValueError):
            raise SkillError("INVALID_BUDGET", f"budget_chars 必须是整数，收到 {budget_chars!r}", status_code=422)
        budget = max(0, budget)

        candidates, skipped = self._route_candidates(role_id, stage_id, include_builtin=include_builtin)
        parts: list[str] = []
        injected: list[dict[str, Any]] = []
        used = 0
        for tier, _stage_rank, record in candidates:
            header = f"### Skill: {record.meta.name if record.meta else record.id} (`{record.id}`)\n\n"
            separator = 2 if parts else 0
            remaining = budget - used - separator
            if remaining <= len(header) + 40:
                skipped.append({"id": record.id, "reason": "no_budget"})
                continue
            body, truncated = truncate_to_budget(record.body, remaining - len(header))
            if not body:
                skipped.append({"id": record.id, "reason": "no_budget"})
                continue
            block = header + body
            parts.append(block)
            used += separator + len(block)
            injected.append(
                {
                    "id": record.id,
                    "name": record.meta.name if record.meta else record.id,
                    "source": record.source,
                    "tier": TIER_ROLE if tier == 0 else TIER_STAGE if tier == 1 else TIER_GLOBAL,
                    "chars": len(block),
                    "truncated": truncated,
                }
            )

        content = "\n\n".join(parts)
        # 防御式收口：极端情况下也不会超出预算。
        while parts and len(content) > budget:
            parts.pop()
            injected.pop()
            content = "\n\n".join(parts)

        return {
            "role": role_id,
            "stage": stage_id,
            "budget_chars": budget,
            "used_chars": len(content),
            "content": content,
            "skills": injected,
            "skipped": skipped,
        }
