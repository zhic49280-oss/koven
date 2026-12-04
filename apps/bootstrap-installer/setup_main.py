"""``koven-setup.exe`` 的入口：参数解析 → 日志 → 进度窗口 / 终端两种跑法。

产品行为（用户拍板，别改）：

* 双击 = 进度窗口（tkinter，朴素即可），六个阶段依次跑；
* 失败 = 窗口里给出**可复制的命令** + 日志路径（``%LOCALAPPDATA%\\Koven\\logs\\setup-<时间>.log``），
  进程以非 0 退出；
* ``--dry-run``（也接受 PowerShell 风格的 ``-DryRun``）= 只打印计划，不联网、不改系统，
  不开窗口（CI 冒烟就靠它）。

退出码：``0`` 成功；``1`` 阶段失败；``2`` 参数错误（argparse 自己 exit 2）。
"""

from __future__ import annotations

import argparse
import sys
import traceback
from datetime import datetime
from pathlib import Path

# 打包成 windowed exe 后 sys.stdout 是 None；先修好流，后面才能放心 print。
import setup_core
from setup_core import (
    EXIT_FAILED,
    EXIT_OK,
    EXIT_USAGE,
    Options,
    SetupLogger,
    UsageError,
    configure_stdio,
    create_context,
    default_home,
    default_logs_dir,
    detect_repo_root,
    run_setup,
)

configure_stdio()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="koven-setup",
        description="Koven 一键安装（uv → Python 3.12 → CLI → koven setup → 桌面壳 → 快捷方式）",
    )
    parser.add_argument("--home", default="", help="数据根（默认 DEV_SWARM_HOME / %%LOCALAPPDATA%%\\Koven）")
    parser.add_argument("--version", default="", help="指定 Release（0.2.4 / v0.2.4；默认最新）")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--prebuilt", action="store_true", help="桌面壳用 Release 的预构建 zip（不装 Node）")
    mode.add_argument("--local", action="store_true", help="强制本地构建桌面壳（npm ci + electron-builder）")
    parser.add_argument("--repo", default="", help="本地构建用的源码树（默认自动探测）")
    parser.add_argument(
        "--dry-run",
        "-DryRun",
        dest="dry_run",
        action="store_true",
        help="只打印计划：不联网、不装东西、不开窗口",
    )
    parser.add_argument("--no-gui", action="store_true", help="不开进度窗口，直接在终端跑")
    # 只给测试 / CI 冒烟用，不进 --help。
    parser.add_argument("--logs-dir", default="", help=argparse.SUPPRESS)
    return parser


def build_options(args: argparse.Namespace) -> Options:
    home = Path(args.home).expanduser() if args.home else default_home()
    logs_dir = Path(args.logs_dir).expanduser() if args.logs_dir else (home / "logs")
    repo_root = Path(args.repo).expanduser().resolve() if args.repo else detect_repo_root()
    log_path = logs_dir / f"setup-{datetime.now():%Y%m%d-%H%M%S}.log"
    return Options(
        home=home,
        log_path=log_path,
        version=(args.version or "").strip(),
        prebuilt=bool(args.prebuilt),
        local=bool(args.local),
        repo_root=repo_root,
        dry_run=bool(args.dry_run),
    )


def echo(message: str) -> None:
    """终端回显；windowed 打包下 stdout 已被换成 devnull，这里自然静音。"""
    try:
        print(message, flush=True)
    except (OSError, ValueError):  # pragma: no cover - 控制台被关掉
        pass


def print_summary(options: Options, code: int, failure) -> None:
    echo("")
    if code == EXIT_OK:
        if options.dry_run:
            echo(f"--dry-run 计划已打印：没有联网、没有改动系统。日志：{options.log_path}")
        else:
            echo(f"Koven 安装完成。日志：{options.log_path}")
        return
    echo("安装未完成。" if not options.dry_run else "计划生成失败。")
    if failure is not None:
        echo(failure.render())  # 已含日志路径与可复制命令
        echo("修好上面的问题后重跑 koven-setup.exe 即可（已完成的部分会跳过）。")
    else:
        echo(f"日志：{options.log_path}")


def _recording_echo(message: str) -> None:
    echo(message)


def run_headless(options: Options) -> int:
    log = SetupLogger(options.log_path, echo=_recording_echo)
    try:
        ctx = create_context(options, log)
        code = run_setup(ctx)
        print_summary(options, code, ctx.failure)
        return code
    finally:
        log.close()


def run_gui(options: Options) -> int:
    # tkinter 缺失（精简版 Python）时退回终端，不能让用户看到「双击没反应」。
    try:
        import setup_ui
    except Exception as exc:  # pragma: no cover - 环境相关
        echo(f"进度窗口不可用（{exc}），改为终端模式。")
        return run_headless(options)
    return setup_ui.launch(options, create_context=create_context, run_setup=run_setup)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    options = build_options(args)

    # 先做「不花钱」的参数互斥校验：--local 但没源码树属于用法错误（exit 2），
    # 不能等到跑了前四个阶段才红。
    try:
        setup_core.resolve_prebuilt(options)
    except UsageError as exc:
        echo(f"参数错误：{exc}")
        return EXIT_USAGE

    if options.dry_run:
        # dry-run 一律 headless：CI 直接看 stdout 与日志，不受窗口阻塞。
        return run_headless(options)
    if args.no_gui:
        return run_headless(options)
    return run_gui(options)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:  # pragma: no cover - 兜底：窗口模式下也要留日志
        fallback = default_logs_dir() / f"setup-{datetime.now():%Y%m%d-%H%M%S}.log"
        try:
            fallback.parent.mkdir(parents=True, exist_ok=True)
            fallback.write_text(traceback.format_exc(), encoding="utf-8")
            echo(f"引导器崩溃，日志：{fallback}")
        finally:
            raise SystemExit(EXIT_FAILED)
