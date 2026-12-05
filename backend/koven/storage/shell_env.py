"""终端环境解析：agent 的命令到底跑在哪个 shell 里。

为什么需要这层：`subprocess(shell=True)` 在 Windows 上固定走 ``%COMSPEC%``（cmd.exe），
而 agent 生态里主流用法是 PowerShell（``$env:FOO``、``Get-ChildItem``、PS7 的 ``&&``）。
两者语法不通用，选错会让模型写出的命令静默失败。

规则（优先级从高到低）：

1. 工具显式入参（``resolve_shell(preference=...)``，如模型要求用 cmd）；
2. ``KOVEN_SHELL`` ∈ ``pwsh|powershell|cmd|auto``（部署/排障时的环境级覆盖）；
3. ``config.yaml`` 的 ``terminal.shell``（用户设置，经 ``configured=`` 传入）；
4. ``auto`` 顺序：``pwsh`` (PS7) → ``powershell`` (5.1) → ``cmd``。

越界值（``terminal.shell: bash``、装不上 pwsh 等）只 warning 并继续往下一级回退，
绝不抛异常——配置写错不该让命令工具 500。PowerShell 5.1 不支持 ``&&``/``||``，
遇到这类命令**降级到 cmd**并在 meta 里说明，而不是让用户看到一句语法错误。
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
from dataclasses import dataclass

__all__ = ["ShellSpec", "resolve_shell", "build_argv", "shell_hint", "SHELL_CHOICES"]

_LOGGER = logging.getLogger("koven.storage.shell_env")

SHELL_CHOICES = ("auto", "pwsh", "powershell", "cmd")

# PowerShell 里统一加的前后缀：错误可见、退出码真实、UTF-8 输出。
_PS_PREFIX = (
    "$ErrorActionPreference='Continue';"
    "try { [Console]::OutputEncoding=[System.Text.Encoding]::UTF8 } catch {};"
    "try { $OutputEncoding=[System.Text.Encoding]::UTF8 } catch {};"
)
_PS_SUFFIX = (
    "; if ($null -ne $LASTEXITCODE) { exit $LASTEXITCODE } else { exit 0 }"
)


@dataclass(frozen=True)
class ShellSpec:
    kind: str  # pwsh | powershell | cmd
    path: str
    version: str = ""
    #: 实际生效的选择（auto/pwsh/powershell/cmd），启动日志据此展示「改的算没算」。
    preference: str = "auto"
    #: 这个选择从哪来：tool-arg / KOVEN_SHELL / config.terminal.shell / auto-detect / fallback。
    source: str = "auto-detect"

    @property
    def is_powershell(self) -> bool:
        return self.kind in ("pwsh", "powershell")

    @property
    def supports_andand(self) -> bool:
        """PS 7+ 支持 ``&&``；5.1 不支持。"""
        return self.kind == "pwsh"


def _which(name: str) -> str:
    return shutil.which(name) or ""


def _ps_version(exe: str) -> str:
    try:
        proc = subprocess.run(
            [exe, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", "$PSVersionTable.PSVersion.Major"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        return (proc.stdout or "").strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _pick_choice(
    preference: str | None, env_value: str | None, configured: str | None
) -> tuple[str, str]:
    """按优先级挑出有效选择；越界值 warning 后继续往下一级回退。"""

    levels: tuple[tuple[str | None, str], ...] = (
        (preference, "tool-arg"),
        (env_value, "KOVEN_SHELL"),
        (configured, "config.terminal.shell"),
    )
    for raw, label in levels:
        text = str(raw).strip().lower() if raw is not None else ""
        if not text:
            continue
        if text in SHELL_CHOICES:
            return text, label
        _LOGGER.warning(
            "shell → %s=%r is not one of %s, ignored (falling back to the next level)",
            label,
            raw,
            "/".join(SHELL_CHOICES),
        )
    return "auto", "auto-detect"


def resolve_shell(
    preference: str | None = None,
    *,
    configured: str | None = None,
) -> ShellSpec:
    """按「工具入参 > ``KOVEN_SHELL`` > ``config.terminal.shell`` > auto」解析 shell。

    :param preference: 工具/调用方显式指定的 shell（最高优先级）。
    :param configured: ``config.yaml`` 里的 ``terminal.shell``；由调用方从
        :func:`koven.storage.runtime_settings.shell_preference` 取值传入。
    """

    choice, source = _pick_choice(preference, os.environ.get("KOVEN_SHELL"), configured)

    pwsh = _which("pwsh")
    powershell = _which("powershell")
    comspec = os.environ.get("COMSPEC") or _which("cmd") or "cmd.exe"

    if choice == "cmd":
        return ShellSpec("cmd", comspec, "", "cmd", source)
    if choice == "pwsh":
        if pwsh:
            return ShellSpec("pwsh", pwsh, _ps_version(pwsh), "pwsh", source)
        _LOGGER.warning("shell → pwsh requested via %s but not on PATH, falling back", source)
    elif choice == "powershell":
        if powershell:
            return ShellSpec(
                "powershell", powershell, _ps_version(powershell), "powershell", source
            )
        _LOGGER.warning(
            "shell → powershell requested via %s but not on PATH, falling back", source
        )

    # auto（或指定候选不存在的回退）：pwsh → powershell → cmd。
    if choice == "auto":
        how = "auto-detect" if source == "auto-detect" else f"auto-detect (from {source})"
    else:
        how = f"fallback (from {source})"
    if pwsh:
        return ShellSpec("pwsh", pwsh, _ps_version(pwsh), "auto", how)
    if powershell:
        return ShellSpec("powershell", powershell, _ps_version(powershell), "auto", how)
    return ShellSpec("cmd", comspec, "", "cmd", how)


def build_argv(command: str, shell: ShellSpec) -> tuple[list[str], str | None]:
    """把一条命令包成可 ``Popen(shell=False)`` 的 argv。

    返回 ``(argv, note)``；``note`` 非空表示发生了降级（目前只有 PS5.1 + ``&&``）。
    """
    note: str | None = None
    text = command

    if shell.is_powershell and not shell.supports_andand and ("&&" in text or "||" in text):
        comspec = os.environ.get("COMSPEC") or "cmd.exe"
        note = "PowerShell 5.1 不支持 &&/||，已改用 cmd 执行"
        return [comspec, "/d", "/s", "/c", text], note

    if shell.kind in ("pwsh", "powershell"):
        # PowerShell 里以引号开头的可执行路径必须用调用运算符 `&`，
        # 否则 `"C:\...\python.exe" -c "..."` 会被当成字符串表达式而 ParserError。
        # 我们的 DoD 命令大量是这种形态，这条规范化是必需的。
        body = text.lstrip()
        if body.startswith('"'):
            body = "& " + body
        script = f"{_PS_PREFIX} {body}{_PS_SUFFIX}"
        return [shell.path, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script], note

    return [shell.path, "/d", "/s", "/c", text], note


def shell_hint(spec: "ShellSpec | None" = None) -> str:
    """给模型的一行环境说明：让它写命令时知道自己在哪个 shell 里。

    为什么不内置 PowerShell 7：自包含包约 180 MB，只为 ``&&`` 与少数 PS7 语法不值；
    PS 5.1 已能跑绝大多数命令，``&&`` 会被自动降级到 cmd。代价是模型必须知道
    版本差异——所以把这一行注入 system prompt，比让它在运行时撞墙便宜得多。
    """
    spec = spec or resolve_shell()
    if spec.kind == "cmd":
        return "运行环境：Windows cmd.exe。命令请用 cmd 语法（%VAR%、&&、dir /b）。"
    version = spec.version or "?"
    if spec.kind == "pwsh":
        return (
            f"运行环境：Windows / PowerShell {version}。命令请用 PowerShell 语法；"
            "支持 &&、??、三元运算符；引号路径用 & 调用。"
        )
    return (
        f"运行环境：Windows / PowerShell {version}（5.1）。命令请用 PowerShell 语法，"
        "但**不支持** &&、||、??、三元运算符与 -Parallel；需要链式执行请用 `;` 或 `cmd /c`。"
        "引号路径要用 & 调用。"
    )
