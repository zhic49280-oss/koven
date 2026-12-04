"""自带运行时工具链：让子进程只看见我们随包携带的 Python / Node。

对标 Hermes 的做法（`~/AppData/Local/hermes/tools/python-3.14.x/python.exe` 与
`tools/node-26.x/node.exe`）：**从不改用户的 PATH / 注册表 / 全局包**，只给每个
子进程一份干净环境：

1. ``PYTHONHOME`` / ``PYTHONPATH`` 一律删除（否则会串到用户装的其他 Python）；
2. 随包 `runtime/python`、`runtime/node` 目录前插到 PATH（仅子进程）；
3. npm / uv 的缓存与全局前缀改到应用数据目录，避免写用户目录。

Node 有两份来源，顺序固定：``<home>/runtime/node``（``koven setup-node`` 下载的
便携版，**优先**）→ 随包 ``runtime/node`` → 继承的系统 PATH。npx 型 MCP 因此不再
依赖用户自己在系统里装的 Node，也不用改系统 PATH。

冻结（PyInstaller）后 ``sys.executable`` 是 sidecar.exe，不能再当解释器用；
内置 MCP 因此改成 ``sidecar.exe --mcp <id>`` 走同一份代码，无需外部 Python。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from dev_swarm.storage.node_runtime import node_bin_dirs, node_exe
from dev_swarm.storage.paths import default_home

__all__ = [
    "runtime_dirs",
    "resolve_python",
    "resolve_node",
    "child_env",
    "is_frozen",
]

#: 应用自带的运行时放在安装目录 `resources/runtime/{python,node}`。
_RUNTIME_SUBDIR = Path("runtime")


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def _resources_dir() -> Path | None:
    """安装后的 `resources/`；开发环境返回 None。"""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(str(meipass)).parent
    exe = Path(sys.executable)
    if is_frozen():
        return exe.parent
    return None


def runtime_dirs() -> dict[str, Path]:
    """返回随包运行时目录（可能不存在，调用方需自行判断）。"""
    base = _resources_dir()
    if base is None:
        return {}
    out: dict[str, Path] = {}
    for name in ("python", "node"):
        candidate = base / _RUNTIME_SUBDIR / name
        if candidate.is_dir():
            out[name] = candidate
    return out


def _exe(name: str) -> str:
    return f"{name}.exe" if os.name == "nt" else name


def resolve_python() -> str:
    """可用的 Python 解释器绝对路径。

    顺序：随包 runtime → 非冻结时的当前解释器 → 空串（表示不可用）。
    冻结且没带 runtime 时**不会**退化成 ``sidecar.exe``（它无法当解释器）。
    """
    bundled = runtime_dirs().get("python")
    if bundled is not None:
        candidate = bundled / _exe("python")
        if candidate.exists():
            return str(candidate)
    if not is_frozen() and sys.executable:
        return sys.executable
    return ""


def resolve_node() -> str:
    """可用的 Node 主程序绝对路径（``koven setup-node`` 装的优先）。

    顺序：``<home>/runtime/node``（托管便携版）→ 随包 ``runtime/node`` → 空串。
    **不看系统 PATH**：要么用我们管的运行时，要么如实报不可用。
    """
    managed = node_bin_dirs()
    if managed:
        exe = node_exe()
        if exe is not None:
            return str(exe)
    bundled = runtime_dirs().get("node")
    if bundled is not None:
        candidate = bundled / _exe("node")
        if candidate.exists():
            return str(candidate)
    return ""


def child_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """构造子进程环境：干净、自带优先、缓存落在应用目录。"""
    env = dict(os.environ)
    for key in ("PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP"):
        env.pop(key, None)
    env["PYTHONNOUSERSITE"] = "1"
    # Windows 的 PATHEXT / SystemRoot 必须可用，否则 `cmd`、`ping` 这类无扩展名命令
    # 在子 shell 里会"找不到命令"（实测：某些终端会把 PATHEXT 弄成只剩 .CPL）。
    if os.name == "nt":
        ext = env.get("PATHEXT", "")
        if ".EXE" not in ext.upper():
            env["PATHEXT"] = ".COM;.EXE;.BAT;.CMD;.VBS;.JS;.WSF;.PS1"
        if not env.get("SystemRoot"):
            env["SystemRoot"] = os.environ.get("SYSTEMROOT") or r"C:\Windows"
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    # 工作区里不需要 __pycache__：它会作为未跟踪文件进入证据门禁的变更集，
    # 让「只改 ownership 内文件」的卡片凭空违规（E2E / 真实成员都会踩）。
    env["PYTHONDONTWRITEBYTECODE"] = "1"

    dirs = runtime_dirs()
    prefix: list[str] = []
    # 裸 `python` 必须解析到**跑 sidecar 的那个解释器**：开发态是 backend/.venv，
    # 打包态是随包运行时。否则会命中宿主机上任意一个 python（实测 verifier 的
    # 白纸复跑落到 Hermes venv，报 `No module named pytest` 并把卡打回）。
    if "python" in dirs:
        prefix.append(str(dirs["python"]))
        prefix.append(str(dirs["python"] / "Scripts"))
    # 随包运行时优先；没有随包时也要保证裸 `python` 命中跑 sidecar 的解释器，
    # 而不是继承宿主 PATH 上任意一个（实测落到 Hermes venv → No module named pytest）。
    _exe_dir = Path(sys.executable).resolve().parent
    prefix.append(str(_exe_dir))
    if os.name == "nt" and (_exe_dir / "Scripts").is_dir():
        prefix.append(str(_exe_dir / "Scripts"))
    # 托管 Node（``koven setup-node`` 装在 <home>/runtime/node）排在系统 PATH 之前，
    # 这样 `npx -y <pkg>` 一定用我们下载的那个版本；用户系统里的 Node 只在
    # **后面**兜底，不会被优先命中，也不污染用户环境。
    prefix.extend(str(directory) for directory in node_bin_dirs())
    if "node" in dirs:
        prefix.append(str(dirs["node"]))
    if prefix:
        existing = env.get("PATH", "")
        env["PATH"] = os.pathsep.join(prefix + ([existing] if existing else []))

    # npm / uv / pip 的缓存与全局目录：绝不住用户目录里塞东西。
    # 缓存根与 ``<home>/runtime/node`` 用同一个 home（``DEV_SWARM_HOME`` 或平台默认），
    # 不会出现「Node 装在 Koven 下、缓存写到旧 DevSwarmDesktop 下」的两份。
    cache_root = default_home()
    node_cache = cache_root / "cache" / "npm"
    node_platform = bool(node_bin_dirs()) or "node" in dirs
    if node_platform:
        env.setdefault("npm_config_cache", str(node_cache))
        env.setdefault("npm_config_prefix", str(cache_root / "cache" / "npm-global"))
        env.setdefault("npm_config_update_notifier", "false")
        # NODE_PATH **强制**指向托管目录：继承来的旧值指用户全局 node_modules，
        # 会让子进程加载到系统 Node 的包，违背「只用自带运行时」。
        env["NODE_PATH"] = str(node_cache / "node_modules")
    env.setdefault("UV_CACHE_DIR", str(cache_root / "cache" / "uv"))
    env.setdefault("PIP_CACHE_DIR", str(cache_root / "cache" / "pip"))

    if extra:
        env.update({str(k): str(v) for k, v in extra.items()})
    return env
