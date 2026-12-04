"""自带 Node 运行时（供 npx 型 MCP 使用）：目录约定 + 安装状态探测。

第三方 MCP 大量是 ``npx -y <pkg>`` 的 npm 包，干净机器没有 Node 就直接不可用，
而且**不会给出任何提示**。这里把 Node 便携版变成 Koven 自己管的运行时：

- 安装位置 ``<home>/runtime/node``（与 ``runtime/browser`` 同级）；
- 清单 ``<home>/runtime/node.json`` 记 ``version`` / ``source`` / ``sha256``；
- 子进程环境由 :func:`dev_swarm.storage.toolchain.child_env` 把这个目录前插到
  PATH 最前，**绝不依赖用户系统里装的 Node**。

本模块**只做只读探测**（纯 stdlib，不联网、不起子进程）：``/capabilities`` 是高频
聚合接口，探测必须廉价。真正的下载 / 解压 / ``node --version`` 校验在 CLI
（``dev_swarm.cli._cmd_setup_node``）里——``api`` 层不能 import 入口层的 ``cli``，
所以两边只共享这里的路径与状态定义。
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any, Final

from dev_swarm.storage.paths import default_home

__all__ = [
    "NODE_DIRNAME",
    "NODE_MANIFEST_NAME",
    "node_dir",
    "node_manifest_path",
    "node_exe_name",
    "node_exe",
    "node_bin_dirs",
    "read_manifest",
    "node_status",
    "which_node_tool",
]

#: ``<home>/runtime/`` 下的 Node 目录名。
NODE_DIRNAME: Final = "node"
#: ``<home>/runtime/`` 下的清单名。
NODE_MANIFEST_NAME: Final = "node.json"


def node_exe_name() -> str:
    """平台对应的 Node 主程序文件名（Windows 带 ``.exe``）。"""
    return "node.exe" if os.name == "nt" else "node"


def node_dir(home: str | os.PathLike[str] | None = None) -> Path:
    """``<home>/runtime/node``（不保证存在）。"""
    root = Path(home) if home is not None else default_home()
    return root / "runtime" / NODE_DIRNAME


def node_manifest_path(home: str | os.PathLike[str] | None = None) -> Path:
    """``<home>/runtime/node.json``（不保证存在）。"""
    root = Path(home) if home is not None else default_home()
    return root / "runtime" / NODE_MANIFEST_NAME


def node_exe(home: str | os.PathLike[str] | None = None) -> Path | None:
    """自带 Node 主程序的绝对路径；没装（或文件被删）返回 ``None``。

    Windows 的 zip 解压后 ``node.exe`` 直接落在目录根；官方 tar.gz 是
    ``bin/node``，两种布局都认。
    """
    base = node_dir(home)
    for candidate in (base / node_exe_name(), base / "bin" / node_exe_name()):
        try:
            if candidate.is_file():
                return candidate
        except OSError:  # pragma: no cover - 权限异常按不存在处理
            continue
    return None


def node_bin_dirs(home: str | os.PathLike[str] | None = None) -> list[Path]:
    """该插到 PATH 的目录（存在的才返回，顺序即优先级）。

    Windows zip：``runtime/node``（``node.exe`` / ``npm.cmd`` / ``npx.cmd`` 都在根）；
    tar.gz：``runtime/node/bin``（另有 ``lib/node_modules``）。两者都返回有时
    ``bin`` 排前面，裸 ``npm`` / ``npx`` 才能解析到真正的脚本。
    """
    base = node_dir(home)
    out: list[Path] = []
    for candidate in (base / "bin", base):
        try:
            if candidate.is_dir():
                out.append(candidate)
        except OSError:  # pragma: no cover
            continue
    return out


def read_manifest(home: str | os.PathLike[str] | None = None) -> tuple[dict[str, Any] | None, str]:
    """读 ``node.json``，返回 ``(内容, 错误说明)``；缺失时 ``(None, "")``。

    与 ``desktop.json`` 的读法一致：清单坏了不算「已安装」，但要把原因带出去，
    让状态里显示真实错误而不是「未安装」。
    """
    path = node_manifest_path(home)
    if not path.is_file():
        return None, ""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return None, f"{path} 无法解析：{exc}（可重新执行 koven setup-node）"
    if not isinstance(data, dict):
        return None, f"{path} 根节点不是 JSON 对象（可重新执行 koven setup-node）"
    return data, ""


def node_status(home: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    """Node 运行时状态：``available`` / ``version`` / ``reason`` / ``path``。

    三态（前端与 ``/capabilities`` 都按它显示，绝不把「目录在」当成「能用」）：

    1. 主程序存在 → ``available=True``，``version`` 取清单记录（可能为空 = 未知）；
    2. 目录/清单在但主程序没了（被误删、解压中断）→ ``available=False`` + 重装指引；
    3. 完全没装 → ``available=False``，``reason`` 指向 ``koven setup-node``。
    """
    exe = node_exe(home)
    manifest, manifest_error = read_manifest(home)
    version = str((manifest or {}).get("version") or "").strip()
    if exe is not None:
        return {
            "available": True,
            "version": version,
            "reason": manifest_error,
            "path": str(exe),
        }
    base = node_dir(home)
    if manifest_error:
        return {"available": False, "version": "", "reason": manifest_error, "path": str(base)}
    try:
        present = base.is_dir() and any(base.iterdir())
    except OSError:  # pragma: no cover - 权限异常按不可用处理
        present = False
    if present or manifest is not None:
        return {
            "available": False,
            "version": version,
            "reason": (
                f"{base} 里找不到 {node_exe_name()}（解压不完整或被删了）；"
                "执行 koven setup-node 重新安装"
            ),
            "path": str(base),
        }
    return {
        "available": False,
        "version": "",
        "reason": "未安装自带 Node 运行时（npx 型 MCP 不可用）；执行 koven setup-node 安装",
        "path": "",
    }


def which_node_tool(name: str, home: str | os.PathLike[str] | None = None) -> str:
    """查找 ``npx`` / ``npm`` / ``node``：自带运行时优先，其次系统 PATH。

    与 :func:`dev_swarm.storage.toolchain.child_env` 的 PATH 顺序保持一致——
    界面上报「可用」的运行时，子进程里也一定解析得到同一个。

    Windows 的官方 zip 同时带 Unix 版 ``npm``/``npx``（无扩展名脚本）和
    ``npm.cmd``/``npx.cmd``：必须按 ``.exe`` → ``.cmd`` → 无扩展名 的顺序找，
    否则会拿到 CreateProcess 执行不了的 Unix 脚本。
    """
    suffixed = bool(Path(name).suffix)
    suffixes = ("",) if suffixed else ((".exe", ".cmd", ".bat", "") if os.name == "nt" else ("",))
    for directory in node_bin_dirs(home):
        for suffix in suffixes:
            candidate = directory / f"{name}{suffix}"
            try:
                if candidate.is_file():
                    return str(candidate)
            except OSError:  # pragma: no cover
                continue
    return shutil.which(name) or ""
