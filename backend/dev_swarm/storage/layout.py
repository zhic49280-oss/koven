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

AGENTS_TEMPLATE: Final = """\
# AGENTS.md

> 全局行为规则：每个会话都会注入 system prompt。直接改这个文件，下个会话生效。

## 通用规则

- 先读代码/文档再动手；不确定就查证，不凭印象编造。
- 改文件、跑命令前说明要做什么；完成后给真实结果（命令输出/测试输出）。
- 回答用中文，先给结论，再给依据；不写空话。

## 工程约定

- 后端代码在 `backend/dev_swarm/`，测试在 `backend/tests/`（pytest）。
- 密钥只放 `%LOCALAPPDATA%\\Koven\\.env`，绝不写进代码、日志或 `config.yaml`。
- 不擅自 `git push` / 改主分支。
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

CONFIG_YAML_TEMPLATE: Final = """\
# Koven 用户配置（唯一配置源；密钥请放 .env，不要写这里）
# 改完重启引擎生效；`koven config get/set` 也读写这个文件。
_config_version: 1

model:
  provider: xiaomi                # 供应商 id，见 config/provider_presets.json
  model: mimo-v2.6-flash          # 默认模型
  reasoning_effort: medium        # low | medium | high

agent:
  max_turns: 30                   # 单轮会话最大工具循环次数
  allow_writes: true              # 主 agent 是否可直接写文件

memory:
  enabled: true
  user_profile_enabled: true
  memory_char_limit: 8000
  user_char_limit: 4000

delegation:
  max_concurrent_children: 6
  max_iterations: 30
  default_readonly: true
  worktree_isolation: false       # 用户要求：不自动建分支

terminal:
  shell: auto                     # auto | pwsh | powershell | cmd
  timeout_s: 120

browser:
  engine: playwright
  headless: true
  timeout_s: 30

web:
  search:
    primary: firecrawl            # firecrawl | tavily | brave | exa | builtin | browser
    order: [firecrawl, tavily, brave, exa, builtin, browser]
  extract:
    char_limit: 15000
    save_full_text: true

tools:
  computer_use: false             # 高风险能力，默认关闭
  disabled: []

compression:
  max_context_ratio: 0.75
  keep_recent_turns: 12

streaming:
  enabled: true

approvals:
  destructive_commands: ask       # allow | ask | deny

sessions:
  auto_title: true
  export_jsonl: true

gateway:
  host: 127.0.0.1
  port: 8765

plugins:
  enabled: []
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


def ensure_layout(paths: AppPaths | str | os.PathLike[str] | None = None) -> list[str]:
    """幂等创建家目录结构并补齐缺失文件，返回本次新建的相对路径列表。

    返回值带 ``/`` 后缀表示目录，例如 ``["memories/", "AGENTS.md"]``；
    第二次调用返回空列表（幂等）。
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

    return created
