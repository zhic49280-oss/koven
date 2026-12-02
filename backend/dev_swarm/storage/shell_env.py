"""终端环境解析：agent 的命令到底跑在哪个 shell 里。

为什么需要这层：`subprocess(shell=True)` 在 Windows 上固定走 ``%COMSPEC%``（cmd.exe），
而 agent 生态里主流用法是 PowerShell（``$env:FOO``、``Get-ChildItem``、PS7 的 ``&&``）。
两者语法不通用，选错会让模型写出的命令静默失败。

规则：
1. 显式配置优先：``DEVSWARM_SHELL`` ∈ ``pwsh|powershell|cmd|auto``；
2. ``auto`` 顺序：``pwsh`` (PS7) → ``powershell`` (5.1) → ``cmd``；
3. PowerShell 5.1 不支持 ``&&``/``||``，遇到这类命令**降级到 cmd**并在 meta 里说明，
   而不是让用户看到一句语法错误。
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass

__all__ = ["ShellSpec", "resolve_shell", "build_argv", "shell_hint", "SHELL_CHOICES"]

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


def resolve_shell(preference: str | None = None) -> ShellSpec:
    """按配置与环境解析出要用的 shell；结果确定且可测。"""
    choice = (preference or os.environ.get("DEVSWARM_SHELL") or "auto").strip().lower()
    if choice not in SHELL_CHOICES:
        choice = "auto"

    pwsh = _which("pwsh")
    powershell = _which("powershell")
    comspec = os.environ.get("COMSPEC") or _which("cmd") or "cmd.exe"

    if choice == "pwsh" and pwsh:
        return ShellSpec("pwsh", pwsh, _ps_version(pwsh))
    if choice == "powershell" and powershell:
        return ShellSpec("powershell", powershell, _ps_version(powershell))
    if choice == "cmd":
        return ShellSpec("cmd", comspec)

    if choice == "auto":
        if pwsh:
            return ShellSpec("pwsh", pwsh, _ps_version(pwsh))
        if powershell:
            return ShellSpec("powershell", powershell, _ps_version(powershell))
    return ShellSpec("cmd", comspec)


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
