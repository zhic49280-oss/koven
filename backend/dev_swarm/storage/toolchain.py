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
import shutil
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
    "managed_uv_paths",
    "managed_uv_env",
    "uv_exe",
    "uv_exe_name",
]

#: 应用自带的运行时放在安装目录 `resources/runtime/{python,node}`。
_RUNTIME_SUBDIR = Path("runtime")

#: 自管 uv 的四个落点（全部在数据根内，一个都不借用户环境）：
#: - ``runtime/uv``：uv 本体（Windows ``uv.exe``，POSIX ``uv``）；
#: - ``runtime/python``：uv 托管解释器（``UV_PYTHON_INSTALL_DIR``）；
#: - ``runtime/uv-tools``：uv tool 建的 venv（``UV_TOOL_DIR``）；
#: - ``bin``：``koven.exe`` 等 console script（``UV_TOOL_BIN_DIR``）。
UV_RUNTIME_REL = Path("runtime") / "uv"
UV_PYTHON_REL = Path("runtime") / "python"
UV_TOOL_REL = Path("runtime") / "uv-tools"
UV_BIN_REL = Path("bin")
UV_CACHE_REL = Path("cache") / "uv"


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


def managed_uv_paths(home: Path | None = None) -> dict[str, Path]:
    """自管 uv 的全部落点（``uv`` / ``python`` / ``tools`` / ``bin`` / ``cache``）。

    **一个都不借用户环境**：不读 ``~/.local/bin``、不读 ``%APPDATA%\\uv\\tools``，
    卸载时删数据根即可干净（与 Node / 浏览器同一套语义）。
    """
    root = Path(home).expanduser() if home is not None else default_home()
    return {
        "uv": root / UV_RUNTIME_REL,
        "python": root / UV_PYTHON_REL,
        "tools": root / UV_TOOL_REL,
        "bin": root / UV_BIN_REL,
        "cache": root / UV_CACHE_REL,
    }


def uv_exe_name() -> str:
    """uv 二进制文件名（Windows 带 ``.exe``）。"""
    return _exe("uv")


def uv_exe(home: Path | None = None) -> Path | None:
    """``<home>/runtime/uv`` 下的 uv 二进制；没装返回 None（**不看 PATH**）。"""
    directory = managed_uv_paths(home)["uv"]
    for name in (uv_exe_name(), "uv"):
        candidate = directory / name
        try:
            if candidate.is_file():
                return candidate
        except OSError:  # pragma: no cover - 权限异常按未安装处理
            continue
    return None


def managed_uv_env(home: Path | None = None) -> dict[str, str]:
    """uv 全套环境变量：解释器 / tool venv / 命令目录 / 缓存全部指向数据根。

    所有 ``uv`` 调用都必须带上这一份——少一个变量就会写回用户级
    ``%APPDATA%\\uv`` 或 ``~/.local/share/uv``，等于又借了用户环境。
    """
    paths = managed_uv_paths(home)
    return {
        "UV_PYTHON_INSTALL_DIR": str(paths["python"]),
        "UV_TOOL_DIR": str(paths["tools"]),
        "UV_TOOL_BIN_DIR": str(paths["bin"]),
        "UV_CACHE_DIR": str(paths["cache"]),
    }


def resolve_uv(home: Path | None = None) -> str:
    """uv 可执行文件：``<home>/runtime/uv`` 优先，其次才退 PATH（空串=都没有）。"""
    local = uv_exe(home)
    if local is not None:
        return str(local)
    found = shutil.which("uv")
    return found or ""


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
    # 自管 uv（``<home>/runtime/uv``）也排在继承 PATH 之前：裸 `uv` 必须命中我们
    # 下载的那一份，而不是用户 `.local/bin` 里的另一份。
    uv_paths = managed_uv_paths()
    if uv_exe() is not None:
        prefix.append(str(uv_paths["uv"]))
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
    # uv 全套变量**强制**指向数据根（不 setdefault）：继承来的 UV_TOOL_DIR 会让
    # `uv tool install` 写回用户级 tools 目录，正是这次要消灭的污染。
    env.update(managed_uv_env(cache_root))

    if extra:
        env.update({str(k): str(v) for k, v in extra.items()})
    return env
