"""Koven 安装引导器的编排核心：六个阶段 + 可诊断的失败。

设计约束（为什么长这样）：

* **不依赖 tkinter**：``setup_ui`` 只是这个模块的显示层，单测直接驱动
  ``run_setup``，不弹窗、不联网、不起真实子进程（runner / capturer / 下载器都可注入）。
* **每个阶段自带可复制命令**：失败时把「刚才那条命令」和「手动补救命令」放进
  ``Failure.commands``，窗口和终端都原样展示，并给出日志文件路径。
* **默认本地构建桌面**：exe 放在源码树里（或显式 ``--repo``）时走
  ``npm ci → electron-vite build → electron-builder(dir)``；双击来的 exe 找不到
  源码树时退回 Release 的预构建 zip，并在日志里写明原因（绝不静默换路线）。
* **不装第二份 Node**：Node 由 ``koven setup`` 链路负责（自带运行时那张卡），
  引导器只用本机已有的 node/npm 跑本地构建，缺了就报手动命令。

退出码：``0`` 成功；``1`` 某阶段失败；``2`` 参数/用法错误。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Sequence

import koven_release as release

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2

#: 与 backend/pyproject.toml 的 requires-python 对齐（3.11–3.13 都行，引导器钉 3.12）。
PYTHON_VERSION = "3.12"
WHEEL_PATTERN = "dev_swarm_backend-*.whl"
#: 桌面预构建包的命名由 scripts/build_installer.py 决定，这里只认它。
DESKTOP_ZIP_PATTERNS = ("koven-desktop-*-win-x64-unpacked.zip", "koven-desktop-*.zip")
DESKTOP_EXE_NAME = "Koven.exe"

#: Windows 上避免每起一个子进程就闪一下黑窗口。
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

#: 传命令的三种注入点（单测替换它们，生产用本文件的默认实现）。
Runner = Callable[[list[str], "Path | None", "dict[str, str] | None"], int]
Capturer = Callable[[list[str], "Path | None", "dict[str, str] | None"], "tuple[int, str]"]
Downloader = Callable[[str, Path], Path]
Fetcher = Callable[[str, Path], Path]


class UsageError(ValueError):
    """参数/环境自相矛盾（例如 ``--local`` 但找不到源码树）。"""


def format_command(argv: Sequence[str]) -> str:
    """拼成**可直接复制**的命令：含空格/元字符的参数加双引号。"""
    parts: list[str] = []
    for part in argv:
        text = str(part)
        if any(char in text for char in ' \t"&|<>^;'):
            parts.append(f'"{text}"')
        else:
            parts.append(text)
    return " ".join(parts)


def default_home() -> Path:
    """数据根：``DEV_SWARM_HOME`` 优先，其次 ``%LOCALAPPDATA%\\Koven``。"""
    env = (os.environ.get("DEV_SWARM_HOME") or "").strip()
    if env:
        return Path(env)
    local = (os.environ.get("LOCALAPPDATA") or "").strip()
    base = Path(local) if local else Path.home() / "AppData" / "Local"
    return base / "Koven"


def default_logs_dir() -> Path:
    return default_home() / "logs"


def detect_repo_root() -> Path | None:
    """找源码树：从本文件位置（源码运行时）或当前目录往上两层找特征文件。

    PyInstaller 冻结后 ``__file__`` 指向解包目录，不可信，只看 cwd。
    """
    candidates: list[Path] = []
    if not getattr(sys, "frozen", False):
        candidates.append(Path(__file__).resolve().parents[2])
    candidates.append(Path.cwd())
    for candidate in candidates:
        if (candidate / "apps" / "desktop" / "package.json").is_file() and (
            candidate / "backend" / "pyproject.toml"
        ).is_file():
            return candidate.resolve()
    return None


def configure_stdio() -> None:
    """Windows 控制台默认 cp1252；windowed 打包时 stdout 直接是 None。

    两步都要做：``--dry-run`` 在终端里要能读中文，双击来的 exe 不能因为
    ``print`` 撞上 None 直接崩。
    """
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        if stream is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))
            continue
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except Exception:  # pragma: no cover - 非常规流（pytest 捕获 / 重定向）
            pass


class SetupLogger:
    """同一份日志同时写文件与 UI/终端；每行立即 flush（崩了也要留下现场）。"""

    def __init__(self, path: Path, echo: Callable[[str], None] | None = None) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._handle = path.open("a", encoding="utf-8")
        self._echo = echo
        self._closed = False

    def __call__(self, message: str) -> None:
        if self._closed:
            return
        line = f"[{datetime.now():%H:%M:%S}] {message}"
        try:
            self._handle.write(line + "\n")
            self._handle.flush()
        except OSError:
            pass
        if self._echo is not None:
            try:
                self._echo(message)
            except Exception:  # pragma: no cover - UI 已销毁时不能让安装流程挂掉
                pass

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._handle.close()
        except OSError:
            pass


def _make_runner(log: Callable[[str], None]) -> Runner:
    """默认执行器：把子进程输出逐行转进日志（不吞输出，失败才查得动）。"""

    def _run(argv: list[str], cwd: Path | None, env: dict[str, str] | None) -> int:
        if not argv:
            raise UsageError("空命令")
        if os.name == "nt" and argv[0].lower().endswith((".cmd", ".bat")):
            # npm.CMD 这类批处理必须经 cmd.exe；list2cmdline 负责引号。
            completed = subprocess.run(
                subprocess.list2cmdline(argv),
                cwd=str(cwd) if cwd else None,
                env=env,
                shell=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=_NO_WINDOW,
            )
            for line in (completed.stdout or "").splitlines():
                log(f"  | {line}")
            return int(completed.returncode)
        process = subprocess.Popen(
            argv,
            cwd=str(cwd) if cwd else None,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_NO_WINDOW,
        )
        assert process.stdout is not None
        for line in process.stdout:
            log(f"  | {line.rstrip()}")
        return int(process.wait())

    return _run


def _make_capturer() -> Capturer:
    """默认探测执行器：收回输出，命令不存在返回 ``(-1, 错误)``，不抛。"""

    def _capture(argv: list[str], cwd: Path | None, env: dict[str, str] | None) -> tuple[int, str]:
        if not argv:
            return -1, "空命令"
        command = list(argv)
        use_shell = os.name == "nt" and command[0].lower().endswith((".cmd", ".bat"))
        try:
            completed = subprocess.run(
                subprocess.list2cmdline(command) if use_shell else command,
                cwd=str(cwd) if cwd else None,
                env=env,
                shell=use_shell,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=180,
                creationflags=_NO_WINDOW,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return -1, f"{type(exc).__name__}: {exc}"
        output = (completed.stdout or "") + (completed.stderr or "")
        return int(completed.returncode), output

    return _capture


@dataclass
class Failure:
    """一次失败的全部可诊断信息（UI 只需原样展示）。"""

    stage: str
    reason: str
    commands: tuple[str, ...]
    log_path: Path

    def render(self) -> str:
        lines = [f"阶段：{self.stage}", f"原因：{self.reason}"]
        if self.commands:
            lines.append("可以手动执行（复制即用）：")
            lines.extend(f"  {command}" for command in self.commands)
        lines.append(f"日志：{self.log_path}")
        return "\n".join(lines)


class StageFailed(RuntimeError):
    """阶段内可预期的失败：带原因与「接下来该敲什么」。"""

    def __init__(
        self,
        reason: str,
        *,
        commands: Sequence[str] = (),
        command: str = "",
    ) -> None:
        super().__init__(reason)
        self.reason = reason
        self.commands = tuple(
            [command] if command else []
        ) + tuple(str(item) for item in commands if str(item).strip())


@dataclass
class Options:
    """一次安装的全部输入（CLI 参数解析后的纯数据）。"""

    home: Path
    log_path: Path
    version: str = ""
    prebuilt: bool = False
    local: bool = False
    repo_root: Path | None = None
    dry_run: bool = False


@dataclass
class SetupContext:
    """阶段之间共享的可变状态 + 所有外部交互的注入点。"""

    options: Options
    log: Callable[[str], None]
    runner: Runner
    capturer: Capturer
    downloader: Downloader
    fetcher: Fetcher
    which: Callable[[str], str | None]
    uv: str = ""
    koven: str = "koven"
    path_dirs: list[Path] = field(default_factory=list)
    failure: Failure | None = None
    #: 本地构建模式（False = 用 Release 预构建包）。由 ``resolve_prebuilt`` 决定。
    prebuilt: bool = False
    #: 实际执行的命令（失败报告里给最后一条）。
    last_command: str = ""

    @property
    def home(self) -> Path:
        return self.options.home

    @property
    def dry_run(self) -> bool:
        return self.options.dry_run

    def add_path(self, directory: Path | str) -> None:
        path = Path(directory)
        if path not in self.path_dirs:
            self.path_dirs.append(path)

    def child_env(self) -> dict[str, str]:
        """子进程环境：干净、我们装的 uv/koven 前置，缓存落在数据根。"""
        env = os.environ.copy()
        for key in ("PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP"):
            env.pop(key, None)
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env.setdefault("UV_CACHE_DIR", str(self.home / "cache" / "uv"))
        env.setdefault("PIP_CACHE_DIR", str(self.home / "cache" / "pip"))
        # 解释器也放进 Koven 自己的家目录，与 Node/浏览器一致：
        # 不跟本机其它 uv 工具共用一份，卸载时删 <home> 即可干净。
        env["UV_PYTHON_INSTALL_DIR"] = str(self.home / "runtime" / "python")
        if self.path_dirs:
            existing = env.get("PATH", "")
            prefix = [str(item) for item in self.path_dirs]
            env["PATH"] = os.pathsep.join(prefix + ([existing] if existing else []))
        return env

    # -- 外部交互 ---------------------------------------------------------
    def command(self, argv: Sequence[str], *, cwd: Path | None = None, label: str = "") -> int:
        """执行（dry-run 只记账）；非 0 抛 ``StageFailed``，带可复制命令。"""
        command = [str(item) for item in argv]
        rendered = format_command(command)
        self.last_command = rendered
        if self.dry_run:
            self.log(f"[dry-run] $ {rendered}")
            return 0
        self.log(("$ " if not label else f"{label}：$ ") + rendered)
        code = self.runner(command, cwd, self.child_env())
        if code != 0:
            raise StageFailed(f"{label or command[0]} 失败（exit {code}）", command=rendered)
        return code

    def capture(self, argv: Sequence[str], *, cwd: Path | None = None) -> tuple[int, str]:
        command = [str(item) for item in argv]
        if self.dry_run:
            return 0, ""
        return self.capturer(command, cwd, self.child_env())

    def download_url(self, url: str, dest: Path) -> Path:
        if self.dry_run:
            self.log(f"[dry-run] 下载 {url} → {dest}")
            return dest
        self.log(f"下载 {url}")
        return self.downloader(url, dest)

    def fetch_asset(self, patterns: Sequence[str], dest_dir: Path) -> Path:
        """从 Release 解析并按优先级取一个资产（``fetcher`` 可被单测替换）。"""
        if self.dry_run:
            self.log(
                f"[dry-run] 解析 Release {self.options.version or 'latest'} 的 "
                f"{' / '.join(patterns)}"
            )
            return dest_dir / "<asset>"
        return self.fetcher("|".join(patterns), dest_dir)


# ---------------------------------------------------------------------------
# 阶段 1：uv
# ---------------------------------------------------------------------------
def stage_uv(ctx: SetupContext) -> None:
    ctx.log("检查 uv（Python 运行时管理器；不写系统 PATH / 注册表）")
    found = ctx.which("uv")
    if found:
        ctx.uv = found
        if ctx.dry_run:
            ctx.log(f"uv 已就绪：{found}（dry-run 不探测版本）")
            return
        code, output = ctx.capture([found, "--version"])
        version = output.strip().splitlines()[0] if output.strip() else "版本未知"
        if code != 0:
            raise StageFailed(
                f"uv 存在但跑不起来：{version}",
                commands=["uv --version", "winget install -e --id astral-sh.uv"],
            )
        ctx.log(f"uv 已就绪：{version}（{found}）")
        return

    target_dir = ctx.home / "tools" / "uv"
    ctx.log(f"未找到 uv：下载官方独立版到 {target_dir}")
    if ctx.dry_run:
        ctx.log(f"[dry-run] 解压到 {target_dir}")
        ctx.uv = "<uv>"
        return
    archive = ctx.download_url(release.UV_STANDALONE_URL, ctx.home / "cache" / "uv.zip")
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(target_dir)
    except (zipfile.BadZipFile, OSError) as exc:
        raise StageFailed(
            f"uv 压缩包解压失败：{exc}",
            commands=[
                f'powershell -NoProfile -ExecutionPolicy Bypass -Command "irm '
                f'{release.UV_STANDALONE_URL} -OutFile uv.zip"',
            ],
        ) from exc
    finally:
        archive.unlink(missing_ok=True)

    candidates = sorted(target_dir.rglob("uv.exe")) or sorted(target_dir.rglob("uv"))
    if not candidates:
        raise StageFailed(
            f"解压后找不到 uv 可执行文件（目录 {target_dir}）",
            commands=["winget install -e --id astral-sh.uv"],
        )
    ctx.uv = str(candidates[0])
    ctx.add_path(candidates[0].parent)
    ctx.command([ctx.uv, "--version"], label="uv --version")


# ---------------------------------------------------------------------------
# 阶段 2：Python 3.12
# ---------------------------------------------------------------------------
def stage_python(ctx: SetupContext) -> None:
    ctx.log(f"安装 Python {PYTHON_VERSION}（uv 管理的独立解释器）")
    ctx.command([ctx.uv, "python", "install", PYTHON_VERSION], label=f"uv python install {PYTHON_VERSION}")
    code, output = ctx.capture([ctx.uv, "python", "find", PYTHON_VERSION])
    if code == 0 and output.strip():
        ctx.log(f"Python 就绪：{output.strip().splitlines()[0]}")
    elif not ctx.dry_run:
        # ``find`` 在 uv 0.9 之前可能不存在；找到就别硬失败，后续 ``--python`` 会验证。
        ctx.log("未能用 uv python find 确认路径（旧版 uv？），继续；下一步会用 --python 校验")


# ---------------------------------------------------------------------------
# 阶段 3：CLI wheel
# ---------------------------------------------------------------------------
def stage_cli(ctx: SetupContext) -> None:
    ctx.log("安装 Koven CLI（Release 的 wheel，uv tool 装进独立 venv）")
    if ctx.dry_run:
        ctx.log(f"[dry-run] $ uv tool install --force <wheel> --python {PYTHON_VERSION}")
        ctx.koven = "koven"
        return
    wheel = ctx.fetch_asset([WHEEL_PATTERN], ctx.home / "cache" / "wheel")
    if not wheel.is_file() or wheel.suffix != ".whl":
        raise StageFailed(
            f"没拿到 CLI wheel：{wheel}",
            commands=[
                "gh release download --repo zhic49280-oss/koven --pattern "
                f'"{WHEEL_PATTERN}" --dir .',
            ],
        )
    ctx.log(f"CLI wheel：{wheel.name}（{wheel.stat().st_size} bytes）")
    ctx.command(
        [ctx.uv, "tool", "install", "--force", str(wheel), "--python", PYTHON_VERSION],
        label="uv tool install",
    )

    # uv tool 的 bin 目录：新版有 `uv tool dir --bin`，老版退回 PATH 探测。
    code, output = ctx.capture([ctx.uv, "tool", "dir", "--bin"])
    bin_dir = (output.strip().splitlines()[0].strip() if code == 0 and output.strip() else "")
    if bin_dir:
        ctx.add_path(bin_dir)
    koven = ""
    for candidate in (
        Path(bin_dir) / "koven.exe" if bin_dir else None,
        Path(bin_dir) / "koven" if bin_dir else None,
    ):
        if candidate is not None and candidate.is_file():
            koven = str(candidate)
            break
    if not koven:
        koven = ctx.which("koven") or ""
    if not koven:
        raise StageFailed(
            "装完 wheel 但在 PATH / uv tool bin 里找不到 koven",
            commands=[
                "uv tool list",
                "uv tool dir --bin",
                'uv tool install --force <wheel> --python 3.12',
            ],
        )
    ctx.koven = koven
    ctx.add_path(Path(koven).parent)
    ctx.log(f"koven 命令：{koven}")
    ctx.command([ctx.koven, "--version"], label="koven --version")


# ---------------------------------------------------------------------------
# 阶段 4：koven setup
# ---------------------------------------------------------------------------
def stage_setup(ctx: SetupContext) -> None:
    ctx.log(
        "初始化家目录 / .env / 浏览器运行时（koven setup --no-desktop；"
        "自带 Node 运行时的落地由 setup 链路负责，桌面壳交给下一阶段）"
    )
    ctx.command(
        [ctx.koven, "setup", "--home", str(ctx.home), "--no-desktop"],
        label="koven setup",
    )


# ---------------------------------------------------------------------------
# 阶段 5：桌面壳（本地构建 / 预构建）
# ---------------------------------------------------------------------------
def stage_desktop(ctx: SetupContext) -> None:
    if ctx.prebuilt:
        ctx.log("桌面壳：预构建模式（下载 Release 的 win-unpacked zip）")
        if ctx.dry_run:
            ctx.log("[dry-run] $ koven desktop install --from <zip> --no-shortcut")
            return
        archive = ctx.fetch_asset(list(DESKTOP_ZIP_PATTERNS), ctx.home / "cache" / "desktop")
        if not archive.is_file():
            raise StageFailed(
                f"没拿到桌面 zip：{archive}",
                commands=[
                    "gh release download --repo zhic49280-oss/koven --pattern "
                    '"koven-desktop-*-win-x64-unpacked.zip" --dir .',
                ],
            )
        ctx.log(f"桌面预构建包：{archive.name}（{archive.stat().st_size} bytes）")
        ctx.command(
            [
                ctx.koven,
                "desktop",
                "install",
                "--from",
                str(archive),
                "--home",
                str(ctx.home),
                "--no-shortcut",
            ],
            label="koven desktop install（预构建）",
        )
        return

    repo = ctx.options.repo_root
    if repo is None:
        raise StageFailed(
            "本地构建需要源码树，但没有找到（缺 apps/desktop/package.json + backend/pyproject.toml）",
            commands=[
                "koven-setup.exe --prebuilt   # 用 Release 的预构建包",
                "koven-setup.exe --repo D:\\path\\to\\koven   # 指定源码树",
            ],
        )
    desktop = repo / "apps" / "desktop"
    if not (desktop / "package.json").is_file():
        raise StageFailed(
            f"源码树不完整：{desktop / 'package.json'} 不存在",
            commands=["git clone https://github.com/zhic49280-oss/koven.git"],
        )

    npm = ctx.which("npm")
    node = ctx.which("node")
    ctx.log(f"本地构建：{desktop}（node={node or '未找到'}，npm={npm or '未找到'}）")
    if npm is None or node is None:
        if ctx.dry_run:
            # dry-run 只做计划：缺 Node 也照常打印后续命令，让用户先看全貌。
            ctx.log("[dry-run] 警告：没找到 Node.js，真跑时会在这一步停住")
            ctx.command(["npm", "ci", "--no-audit", "--no-fund"], cwd=desktop, label="npm ci（缺 Node）")
            return
        raise StageFailed(
            "本地构建需要 Node.js（含 npm），当前没找到",
            commands=[
                "winget install -e --id OpenJS.NodeJS.LTS",
                "node --version",
                "npm --version",
                "koven-setup.exe --prebuilt   # 不想装 Node 就用预构建包",
            ],
        )

    ctx.command(["npm", "ci", "--no-audit", "--no-fund"], cwd=desktop, label="npm ci")
    ctx.command(["npm", "run", "build"], cwd=desktop, label="electron-vite build")

    builder_cli = desktop / "node_modules" / "electron-builder" / "out" / "cli" / "cli.js"
    config = desktop / "electron-builder.yml"
    if not builder_cli.is_file() and not ctx.dry_run:
        raise StageFailed(
            f"缺 electron-builder：{builder_cli}（npm ci 没装全？）",
            commands=[
                f'cd "{desktop}" && npm ci --no-audit --no-fund',
                f'cd "{desktop}" && npm exec -- electron-builder --win --config electron-builder.yml --publish never',
            ],
        )
    if not builder_cli.is_file():
        ctx.log("[dry-run] 提示：node_modules 还没装，真跑时 npm ci 会补上 electron-builder")
    # 直接用 node 跑 cli.js：绕开 npm.CMD 的 cmd.exe 引号坑（与 build_installer.py 同因）。
    ctx.command(
        [node, str(builder_cli), "--win", "--config", str(config), "--publish", "never"],
        cwd=desktop,
        label="electron-builder（target: dir）",
    )

    unpacked = repo / ".tmp" / "release" / "win-unpacked"
    if not ctx.dry_run and not (unpacked / DESKTOP_EXE_NAME).is_file():
        raise StageFailed(
            f"electron-builder 没产出目录包：{unpacked / DESKTOP_EXE_NAME} 不存在",
            commands=[
                f'cd "{desktop}" && npm run build',
                f'cd "{desktop}" && npm exec -- electron-builder --win --config electron-builder.yml --publish never',
            ],
        )
    ctx.command(
        [
            ctx.koven,
            "desktop",
            "install",
            "--from",
            str(unpacked),
            "--home",
            str(ctx.home),
            "--no-shortcut",
        ],
        label="koven desktop install（本地构建）",
    )


# ---------------------------------------------------------------------------
# 阶段 6：桌面快捷方式
# ---------------------------------------------------------------------------
def stage_shortcut(ctx: SetupContext) -> None:
    ctx.log("创建桌面快捷方式（koven desktop shortcut --create）")
    ctx.command(
        [ctx.koven, "desktop", "shortcut", "--create", "--home", str(ctx.home)],
        label="koven desktop shortcut",
    )


@dataclass(frozen=True)
class Stage:
    key: str
    title: str
    func: Callable[[SetupContext], None]


STAGES: tuple[Stage, ...] = (
    Stage("uv", "准备 uv", stage_uv),
    Stage("python", f"安装 Python {PYTHON_VERSION}", stage_python),
    Stage("cli", "安装 Koven CLI", stage_cli),
    Stage("setup", "初始化家目录与运行时", stage_setup),
    Stage("desktop", "构建或安装桌面壳", stage_desktop),
    Stage("shortcut", "创建桌面快捷方式", stage_shortcut),
)

StageCallback = Callable[[int, Stage, str], None]


def resolve_prebuilt(options: Options) -> bool:
    """决定桌面走预构建还是本地构建（默认本地，找不到源码才退预构建）。"""
    if options.prebuilt:
        return True
    if options.local:
        if options.repo_root is None:
            raise UsageError(
                "--local 需要源码树：把 koven-setup.exe 放在仓库内，或用 --repo <源码目录> 指定"
            )
        return False
    return options.repo_root is None


def run_setup(
    ctx: SetupContext,
    *,
    stages: Sequence[Stage] = STAGES,
    on_stage: StageCallback | None = None,
) -> int:
    """按序执行阶段；第一个失败就停，返回非 0 并留下 ``ctx.failure``。"""
    total = len(stages)
    for index, stage in enumerate(stages, start=1):
        if on_stage is not None:
            on_stage(index, stage, "start")
        ctx.log(f"=== {index}/{total} {stage.title} ===")
        try:
            stage.func(ctx)
        except StageFailed as exc:
            ctx.failure = _record_failure(ctx, stage, exc.reason, exc.commands)
            if on_stage is not None:
                on_stage(index, stage, "failed")
            return EXIT_FAILED
        except Exception as exc:  # noqa: BLE001 - 未预期异常也要给出日志与命令
            reason = f"未预期错误 {type(exc).__name__}: {exc}"
            commands = (ctx.last_command,) if ctx.last_command else ()
            ctx.failure = _record_failure(ctx, stage, reason, commands)
            if on_stage is not None:
                on_stage(index, stage, "failed")
            return EXIT_FAILED
        if on_stage is not None:
            on_stage(index, stage, "done")
    ctx.log(f"全部 {total} 个阶段完成")
    return EXIT_OK


def _record_failure(
    ctx: SetupContext, stage: Stage, reason: str, commands: Sequence[str]
) -> Failure:
    unique: list[str] = []
    for command in commands:
        text = str(command).strip()
        if text and text not in unique:
            unique.append(text)
    failure = Failure(
        stage=stage.title,
        reason=reason,
        commands=tuple(unique),
        log_path=ctx.options.log_path,
    )
    ctx.log(f"[失败] {stage.title}：{reason}")
    if failure.commands:
        ctx.log("可以手动执行（复制即用）：")
        for command in failure.commands:
            ctx.log(f"  {command}")
    ctx.log(f"日志：{ctx.options.log_path}")
    return failure


# ---------------------------------------------------------------------------
# 组装默认 Context
# ---------------------------------------------------------------------------
def _fetch_release_asset(ctx: SetupContext, spec: str, dest_dir: Path) -> Path:
    """按 ``spec``（多个 fnmatch 用 ``|`` 分隔）从 Release 取一个资产。

    顺序：GitHub API（GITHUB_TOKEN / 匿名）→ 本机 ``gh release download``；
    两条都不通就抛 ``StageFailed``，附上可复制的补救命令。
    """
    patterns = [item for item in spec.split("|") if item]
    token = release.token_from_env()
    tag = ctx.options.version
    api_error = ""
    data: dict | None = None
    try:
        data = release.fetch_release(tag, token=token)
    except release.ReleaseError as exc:
        api_error = str(exc)

    if data is not None:
        name = release.pick_asset(release.asset_names(data), patterns)
        if not name:
            raise StageFailed(
                f"Release 里没有匹配 {' / '.join(patterns)} 的资产"
                f"（tag={data.get('tag_name') or tag or 'latest'}）"
            )
        entry = release.asset_entry(data, name)
        url = str(entry.get("url") or entry.get("browser_download_url") or "")
        if not url:
            raise StageFailed(f"Release 资产 {name} 没有下载地址")
        return release.download(
            url,
            dest_dir / name,
            token=token,
            # API 的 asset.url 需要 octet-stream 才会回二进制；browser_download_url 是直链。
            accept="application/octet-stream" if entry.get("url") else "",
        )

    # 本机 gh（私有仓库最省事；未登录会直接失败）。
    gh = shutil.which("gh")
    if gh is None:
        raise StageFailed(
            api_error or "拿不到 Release 资产：既没有 GITHUB_TOKEN，也没有可用的 gh",
            commands=["gh auth login", "set GITHUB_TOKEN=<有仓库读权限的 token>"],
        )
    command = [gh, "release", "download"]
    if release.normalize_tag(tag):
        command.append(release.normalize_tag(tag))
    command += ["--repo", release.REPO_SLUG]
    # 一个 --pattern 只接一个通配符：拼成 "a b" 会被 gh 当成单个模式，直接
    # 报 "no assets match the file pattern"（实测踩过）。
    for pattern in patterns:
        command += ["--pattern", pattern]
    command += [
        "--dir",
        str(dest_dir),
        "--clobber",
    ]
    dest_dir.mkdir(parents=True, exist_ok=True)
    # 这里不用 ctx.command：失败要抛带补救命令的 StageFailed，且要回读目录。
    ctx.log("GitHub API 不可用，改用本机 gh：" + format_command(command))
    code = ctx.runner(command, None, ctx.child_env())
    if code != 0:
        raise StageFailed(
            api_error or "GitHub API 与 gh 都拿不到 Release 资产",
            commands=[format_command(command), "gh auth login"],
        )
    matches: list[Path] = []
    for pattern in patterns:
        matches.extend(sorted(dest_dir.glob(pattern)))
    if not matches:
        raise StageFailed(f"gh 执行成功但 {dest_dir} 里没有匹配的资产")
    return sorted(matches)[-1]


def create_context(options: Options, log: Callable[[str], None]) -> SetupContext:
    """生产环境的 Context：真实子进程 + GitHub 下载（gh 兜底）。"""
    token = release.token_from_env()

    def _download(url: str, dest: Path) -> Path:
        return release.download(url, dest, token=token)

    def _no_fetcher(_spec: str, _dest_dir: Path) -> Path:
        raise StageFailed("引导器内部错误：未绑定 Release 取件器")

    ctx = SetupContext(
        options=options,
        log=log,
        runner=_make_runner(log),
        capturer=_make_capturer(),
        downloader=_download,
        fetcher=_no_fetcher,
        which=shutil.which,
        prebuilt=resolve_prebuilt(options),
    )
    # 取件器需要 ctx（gh 兜底要 runner / child_env），先建对象再绑定。
    ctx.fetcher = lambda spec, dest_dir: _fetch_release_asset(ctx, spec, dest_dir)
    return ctx
