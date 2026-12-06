"""首次启动的家目录播种（P1 / v2 §2、§6.1）。

``AppPaths`` 只建固定数据目录；这里补齐「人和模型都看得见」的那一层：

- ``AGENTS.md``（注入 system prompt 的全局规则）；
- ``memories/MEMORY.md`` / ``memories/USER.md``（长期记忆与用户画像）；
- ``skills/examples/``、``workspaces/``、``logs/``、``sessions/``；
- ``config.yaml`` 模板（带注释，唯一用户配置；密钥走 ``.env``，这里不碰）。

原则：**只补缺失，永不覆盖**。用户改过的文件就是权威，重复启动必须幂等。
本模块只依赖标准库与同层 ``paths``。
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Final

from .paths import AppPaths

__all__ = [
    "AGENTS_TEMPLATE",
    "CONFIG_YAML_TEMPLATE",
    "LAYOUT_DIRS",
    "MEMORY_TEMPLATE",
    "USER_TEMPLATE",
    "ensure_layout",
    "seed_files",
]

#: 需要幂等创建的目录（相对数据根）；``logs/`` 已由 ``AppPaths`` 建过，这里保留声明。
LAYOUT_DIRS: Final[tuple[str, ...]] = (
    "memories",
    "skills/examples",
    "workspaces",
    "logs",
    "sessions",
)

#: 旧模板快照：只用于识别「用户没改过」的旧文件并替换成新版本。
_LEGACY_AGENTS_TEMPLATE: Final = """\
# AGENTS.md

> 全局行为规则：每个会话都会注入 system prompt。直接改这个文件，下个会话生效。

## 通用规则

- 先读代码/文档再动手；不确定就查证，不凭印象编造。
- 改文件、跑命令前说明要做什么；完成后给真实结果（命令输出/测试输出）。
- 回答用中文，先给结论，再给依据；不写空话。

## 工程约定

- 后端代码在 `backend/koven/`，测试在 `backend/tests/`（pytest）。
- 密钥只放 `%LOCALAPPDATA%\\Koven\\.env`，绝不写进代码、日志或 `config.yaml`。
- 不擅自 `git push` / 改主分支。
"""

#: 给用户装的默认规矩只写「怎么用」：不出现仓库结构、内部文件名、开发期决策。
AGENTS_TEMPLATE: Final = """\
# AGENTS.md

> 这是给你的 AI 团队的默认规矩，每次会话都会读；改完下一个会话生效。

## 怎么说话

- 用中文，先说结论，再说依据。
- 不确定就去查，不要凭印象编。

## 怎么干活

- 动手前说清要改什么、为什么。
- 做完给真实结果：贴命令和输出；没跑的就直说没跑。
- 删除数据、改系统设置、对外发布这类操作，先问过我。

## 安全

- 密钥只放在本目录的 `.env`，不要写进代码、日志或对话。
"""

MEMORY_TEMPLATE: Final = """\
# Memory

> 长期记忆：跨会话保留。每条一行，尽量带日期；重复内容不重复记。

## Facts

## Decisions
"""

USER_TEMPLATE: Final = """\
# User

> 用户画像：称呼、语言、工作方式与偏好。只写用户明确表达过的信息。

## 基本信息

## 偏好
"""

#: 旧格式（带注释）快照：升级时换成无注释模板，用户自己改过的不动。
_LEGACY_COMMENTED_CONFIG_YAML_TEMPLATE: Final = """\
# Koven 配置：只影响本机，改完重启生效（也可以 `koven config set <键> <值>`）。
# 密钥不要写在这里，放到同目录的 .env。
_config_version: 1

model:
  provider: xiaomi                # 用哪个供应商（设置 → 提供方里改）
  model: mimo-v2.6-flash          # 默认模型
  reasoning_effort: medium        # 思考强度：low / medium / high

agent:
  max_turns: 30                   # 一次任务最多来回多少步
  allow_writes: true              # 允许 AI 直接改文件
  context_window: 0               # 模型上下文窗口（0 = 未配置，压缩不启用）

memory:
  enabled: true                   # 跨会话记住你说过的事
  user_profile_enabled: true      # 记住你的偏好
  memory_char_limit: 8000
  user_char_limit: 4000

delegation:
  max_concurrent_children: 6      # 同时最多派几个子任务
  max_iterations: 30
  default_readonly: true          # 子任务默认只读
  worktree_isolation: false       # 子任务是否各自开分支（关 = 直接改工作区）

terminal:
  shell: auto                     # auto / pwsh / powershell / cmd
  timeout_s: 120                  # 单条命令最长运行秒数

browser:
  engine: auto                    # auto / chromium / chrome / msedge
  headless: true
  timeout_s: 30

web:
  search:
    primary: firecrawl            # 搜索优先用哪个
    order: [firecrawl, tavily, brave, exa, nous, builtin, browser]
  extract:
    char_limit: 15000

tools:
  computer_use: false             # 允许 AI 操作鼠标键盘（默认关闭）
  disabled: []

compression:
  max_context_ratio: 0.75         # 上下文用到多少开始压缩
  keep_recent_turns: 12

streaming:
  enabled: true

approvals:
  destructive_commands: ask       # allow | ask | deny
  enabled: false                  # 命令执行前挂起等审批（需要有人看界面）
  timeout_seconds: 300            # 审批等待上限，超时按拒绝处理
  tools: [run_command, terminal]  # 需要审批的工具

sessions:
  auto_title: true

gateway:
  host: 127.0.0.1
  port: 8765

plugins:
  enabled: []
"""

#: 现行模板：只留键值，任何一行都不许出现 ``#`` 注释。
CONFIG_YAML_TEMPLATE: Final = """\
_config_version: 1

model:
  provider: xiaomi
  model: mimo-v2.6-flash
  reasoning_effort: medium

agent:
  max_turns: 30
  allow_writes: true
  context_window: 0

memory:
  enabled: true
  user_profile_enabled: true
  memory_char_limit: 8000
  user_char_limit: 4000

delegation:
  max_concurrent_children: 6
  max_iterations: 30
  default_readonly: true
  worktree_isolation: false

terminal:
  shell: auto
  timeout_s: 120

browser:
  engine: auto
  headless: true
  timeout_s: 30

web:
  search:
    primary: firecrawl
    order: [firecrawl, tavily, brave, exa, nous, builtin, browser]
  extract:
    char_limit: 15000

tools:
  computer_use: false
  disabled: []

compression:
  max_context_ratio: 0.75
  keep_recent_turns: 12

streaming:
  enabled: true

approvals:
  destructive_commands: ask
  enabled: false
  timeout_seconds: 300
  tools: [run_command, terminal]

sessions:
  auto_title: true

gateway:
  host: 127.0.0.1
  port: 8765

plugins:
  enabled: []

updates:
  manifest_url: ""
"""

#: 相对路径 → 模板内容；只在这些文件不存在时写入。
SEED_FILES: Final[dict[str, str]] = {
    "AGENTS.md": AGENTS_TEMPLATE,
    "memories/MEMORY.md": MEMORY_TEMPLATE,
    "memories/USER.md": USER_TEMPLATE,
    "config.yaml": CONFIG_YAML_TEMPLATE,
}


def _write_if_missing(path: Path, text: str) -> bool:
    """原子写（同目录临时文件 + ``os.replace``）；已存在返回 False，绝不覆盖。"""

    if path.exists():
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return True


def seed_files() -> dict[str, str]:
    """返回播种模板的副本（供 doctor/测试查看，不落盘）。"""

    return dict(SEED_FILES)


def refresh_legacy_defaults(paths: AppPaths | str | os.PathLike[str] | None = None) -> list[str]:
    """把「用户没改过」的旧默认文件换成新模板；用户动过一个字的都不碰。

    判定是逐字节等于旧模板快照（忽略首尾空白）。旧的 ``AGENTS.md`` / ``config.yaml``
    里写着仓库结构和开发期决策，对用户没有意义；升级时自动换成面向用户的版本。
    """

    resolved = paths if isinstance(paths, AppPaths) else AppPaths(paths)
    # 每个文件可以有多份历史快照（同一模板的旧格式）；命中任意一份就升级。
    pairs: dict[str, tuple[tuple[str, ...], str]] = {
        "AGENTS.md": ((_LEGACY_AGENTS_TEMPLATE,), AGENTS_TEMPLATE),
        "config.yaml": ((_LEGACY_COMMENTED_CONFIG_YAML_TEMPLATE,), CONFIG_YAML_TEMPLATE),
    }
    refreshed: list[str] = []
    for relative, (legacy_versions, current) in pairs.items():
        target = resolved.resolve_inside(resolved.root / relative)
        try:
            if not target.is_file():
                continue
            existing = target.read_text(encoding="utf-8")
        except OSError:
            continue
        if existing.strip() == current.strip():
            continue
        if not any(existing.strip() == item.strip() for item in legacy_versions):
            continue
        try:
            target.write_text(current, encoding="utf-8", newline="\n")
        except OSError:
            continue
        refreshed.append(relative)
    return refreshed


def ensure_layout(paths: AppPaths | str | os.PathLike[str] | None = None) -> list[str]:
    """幂等创建家目录结构并补齐缺失文件，返回本次新建的相对路径列表。

    返回值带 ``/`` 后缀表示目录，例如 ``["memories/", "AGENTS.md"]``；
    第二次调用返回空列表（幂等）。已存在的旧默认文件会被升级成面向用户的版本。
    """

    resolved = paths if isinstance(paths, AppPaths) else AppPaths(paths)
    created: list[str] = []

    for relative in LAYOUT_DIRS:
        directory = resolved.resolve_inside(resolved.root / relative)
        if not directory.is_dir():
            directory.mkdir(parents=True, exist_ok=True)
            created.append(f"{relative}/")

    for relative, text in SEED_FILES.items():
        target = resolved.resolve_inside(resolved.root / relative)
        if _write_if_missing(target, text):
            created.append(relative)

    refresh_legacy_defaults(resolved)

    return created
