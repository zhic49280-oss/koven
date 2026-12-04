"""长期记忆读取（runtime 层，只读）。

每轮聊天前读两个用户可编辑的文件，按 ``config.memory`` 的开关与字符上限整理成
可注入的对象：

- ``<home>/memories/MEMORY.md`` → ``facts``（长期记忆）
- ``<home>/memories/USER.md`` → ``profile``（用户画像）

设计约束：

- **只读**：本模块从不写这两个文件，也不建目录（``AppPaths(create=False)``）；
- **不抛**：文件缺失、目录、权限、坏编码一律降级为空串，聊天不能因为记忆读失败而中断；
- **模板不算记忆**：首次启动播种的模板只有标题/引用/空条目，全部按空处理，
  否则每轮都会把模板文本注入 system prompt；
- 截断在本模块完成并带 ``…（已截断）`` 标记，``harness`` 的二次预算只是兜底。

分层：``runtime``（第 3 层）只向下依赖 ``storage``（第 1 层），不得 import ``api``。
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from dev_swarm.storage.app_config import ConfigError, load_config
from dev_swarm.storage.paths import AppPaths

__all__ = [
    "MEMORY_DIR",
    "MEMORY_FILE",
    "TRUNCATION_MARKER",
    "USER_FILE",
    "MemoryBundle",
    "load_memory",
    "read_memory_file",
]

#: 家目录下长期记忆目录（相对数据根）。
MEMORY_DIR: Final = "memories"
#: 长期记忆文件名。
MEMORY_FILE: Final = "MEMORY.md"
#: 用户画像文件名。
USER_FILE: Final = "USER.md"

#: 截断标记；与 harness 的提示语区分开，便于测试与用户识别。
TRUNCATION_MARKER: Final = "…（已截断）"

#: 单文件读取上限（字节）。记忆注入上限远小于此值，这里只防止误放大文件。
MEMORY_READ_BYTES: Final = 256 * 1024

#: 代码内兜底值，与 ``MemoryConfig`` / ``config.yaml`` 模板保持一致。
_DEFAULT_MEMORY_CHARS: Final = 8_000
_DEFAULT_USER_CHARS: Final = 4_000

#: 纯装饰行：只有空条目 ``-`` / ``*`` / ``+`` 时不算内容。
_EMPTY_BULLET_RE: Final = re.compile(r"^[-*+]\s*$")
#: 纯分隔线（``---`` / ``***``）同样按装饰处理。
_RULE_RE: Final = re.compile(r"^([-*_])\1{2,}\s*$")
#: 模板里可能出现的前置元信息/注释行。
_DECORATION_PREFIXES: Final = ("#", ">", "<!--", "-->")


@dataclass(frozen=True)
class MemoryBundle:
    """一轮聊天要注入的记忆。

    ``enabled`` 是**总开关状态**（不是「是否有内容」）；判断是否注入请用
    :attr:`is_empty`，避免把空标题塞进提示词。
    """

    facts: str = ""
    profile: str = ""
    facts_chars: int = 0
    profile_chars: int = 0
    enabled: bool = False

    @property
    def is_empty(self) -> bool:
        return not self.facts and not self.profile

    def as_prompt_payload(self) -> dict[str, str] | None:
        """转成 ``harness`` 认识的 ``{"facts":..., "profile":...}``；全空返回 ``None``。"""

        if self.is_empty:
            return None
        return {"facts": self.facts, "profile": self.profile}


def _resolve_paths(paths: AppPaths | str | os.PathLike[str] | None) -> AppPaths:
    if isinstance(paths, AppPaths):
        return paths
    # 读取路径不该顺手创建目录。
    return AppPaths(paths, create=False)


def _memory_section(config: Any, paths: AppPaths) -> Any:
    """取 ``config.memory``；``config`` 为 None 时按 ``<home>/config.yaml`` 读。"""

    resolved = config
    if resolved is None:
        try:
            resolved = load_config(paths)
        except (ConfigError, OSError, UnicodeError):
            resolved = None
    return getattr(resolved, "memory", None)


def _pick(explicit: Any, section: Any, attr: str, default: Any) -> Any:
    if explicit is not None:
        return explicit
    value = getattr(section, attr, None)
    return default if value is None else value


def _is_placeholder(text: str) -> bool:
    """只有标题/引用/注释/空条目 → 视为没有记忆。"""

    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith(_DECORATION_PREFIXES):
            continue
        if _EMPTY_BULLET_RE.match(line) or _RULE_RE.match(line):
            continue
        return False
    return True


def _truncate(text: str, limit: int) -> str:
    """按字符上限截断，并保证带 ``…（已截断）`` 标记时总长不超限。"""

    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text
    if limit <= len(TRUNCATION_MARKER):
        return TRUNCATION_MARKER[:limit]
    head = text[: limit - len(TRUNCATION_MARKER)]
    # 尽量在换行处收口，避免留下半行；找不到合适的换行就硬截。
    newline = head.rfind("\n")
    if newline >= len(head) // 2:
        head = head[:newline]
    return head.rstrip() + TRUNCATION_MARKER


def read_memory_file(path: Path, limit: int) -> str:
    """读单个记忆文件并截断；缺失/不可读/坏编码/只有模板 → ``""``。"""

    try:
        if not path.is_file():
            return ""
        with path.open("rb") as handle:
            raw = handle.read(MEMORY_READ_BYTES)
        text = raw.decode("utf-8")
    except (OSError, UnicodeDecodeError):
        # 读不了或根本不是 UTF-8 文本：按「没有记忆」处理，绝不把乱码注进提示词。
        return ""
    text = text.strip()
    if not text or _is_placeholder(text):
        return ""
    return _truncate(text, limit)


def load_memory(
    paths: AppPaths | str | os.PathLike[str] | None = None,
    config: Any = None,
    *,
    enabled: bool | None = None,
    user_profile_enabled: bool | None = None,
    memory_char_limit: int | None = None,
    user_char_limit: int | None = None,
) -> MemoryBundle:
    """按配置读取 ``MEMORY.md`` / ``USER.md``，返回可注入的记忆块。

    参数
    ----
    paths:
        数据根；``None`` 用 :class:`AppPaths` 默认值，字符串按路径处理（不建目录）。
    config:
        ``AppConfig``（生产路径传 ``SwarmService.config``）。``None`` 时按
        ``<home>/config.yaml`` 读一次；读坏/缺失回退内置默认值。
    enabled / user_profile_enabled / memory_char_limit / user_char_limit:
        显式覆盖配置，测试与单独调用用；``None`` 表示跟随配置。

    总开关关闭时返回空 bundle（``enabled=False``）；``user_profile_enabled=False``
    只清空 ``profile``，``facts`` 照常。任何读取失败都不抛。
    """

    resolved_paths = _resolve_paths(paths)
    section = _memory_section(config, resolved_paths)

    master_on = bool(_pick(enabled, section, "enabled", True))
    if not master_on:
        return MemoryBundle(enabled=False)

    profile_on = bool(_pick(user_profile_enabled, section, "user_profile_enabled", True))
    facts_limit = max(0, int(_pick(memory_char_limit, section, "memory_char_limit", _DEFAULT_MEMORY_CHARS)))
    profile_limit = max(0, int(_pick(user_char_limit, section, "user_char_limit", _DEFAULT_USER_CHARS)))

    memories_dir = resolved_paths.root / MEMORY_DIR
    facts = read_memory_file(memories_dir / MEMORY_FILE, facts_limit)
    profile = read_memory_file(memories_dir / USER_FILE, profile_limit) if profile_on else ""
    return MemoryBundle(
        facts=facts,
        profile=profile,
        facts_chars=len(facts),
        profile_chars=len(profile),
        enabled=True,
    )
