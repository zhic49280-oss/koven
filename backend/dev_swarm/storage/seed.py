"""把内置的只读配置播种到用户可见的配置目录。

为什么要这一步（2026-12-03 真机反馈）：

- 打包版把 ``config/`` 塞在 ``resources/sidecar/_internal/`` 里，用户既看不到也改不了；
- 而 Codex / Hermes 这类工具把 ``config.toml`` / skills / ``.env`` 放在用户目录，可直接编辑。

所以这里做「**首次播种、之后以用户目录为准**」：

1. 内置默认（只读，随包/随仓库）→ ``<home>/config/*.json``；
2. 已存在的用户文件**永不覆盖**（用户改过的就是权威）；
3. 加载器优先读用户目录，读不到才回落到内置默认。
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path
from typing import Final

from dev_swarm.storage.paths import AppPaths

#: 需要播种的只读配置文件名（与仓库 ``config/`` 一致）。
SEEDED_FILES: Final[tuple[str, ...]] = (
    "provider_presets.json",
    "secrets_catalog.json",
    "mcp_catalog.json",
)


def bundled_config_dir() -> Path:
    """内置配置目录：冻结点在 ``_MEIPASS/config``，源码运行在仓库 ``config/``。"""

    # pip 安装（无 _MEIPASS、无仓库布局）时用包内副本
    packaged = Path(__file__).resolve().parents[1] / "config"
    if packaged.is_dir() and any(packaged.glob("*.json")):
        return packaged
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidate = Path(str(meipass)) / "config"
        if candidate.is_dir():
            return candidate
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        for base in (exe_dir, exe_dir.parent):
            candidate = base / "config"
            if candidate.is_dir():
                return candidate
    # 源码：dev_swarm/storage/seed.py → 仓库根/config
    return Path(__file__).resolve().parents[3] / "config"


def seed_user_config(paths: AppPaths | None = None) -> list[str]:
    """把缺失的内置配置复制到用户目录，返回本次实际写入的文件名（不覆盖已有文件）。"""

    resolved = paths or AppPaths()
    source = bundled_config_dir()
    target = resolved.config_dir
    target.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    for name in SEEDED_FILES:
        src = source / name
        dst = target / name
        if not src.is_file() or dst.exists():
            continue
        shutil.copyfile(src, dst)
        written.append(name)
    return written


def user_config_file(name: str) -> Path | None:
    """用户目录里是否存在该配置文件（加载器用它优先读用户版本）。"""

    candidate = AppPaths(create=False).config_dir / name
    return candidate if candidate.is_file() else None
