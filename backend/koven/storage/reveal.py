"""打开系统文件管理器（api 层不允许直接 import subprocess，这里下沉到 storage 层）。"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def reveal(path: Path) -> None:
    """在系统文件管理器里打开目录；失败抛 OSError，由调用方转成 HTTP 错误。"""

    target = str(path)
    if sys.platform == "win32":
        os.startfile(target)  # type: ignore[attr-defined]  # noqa: S606 - 唯一可用的资源管理器入口
    elif sys.platform == "darwin":
        subprocess.Popen(["open", target])  # noqa: S603,S607
    else:
        subprocess.Popen(["xdg-open", target])  # noqa: S603,S607
