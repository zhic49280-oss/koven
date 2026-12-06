"""B-D8a：把本机已登录的 CLI 当作**单轮推理后端**（无工具、无会话、无文件）。

定位（``docs/design/08_providers_secrets_and_tools.md`` §6.1）：

- 只借「模型能力」，不借「编排」：一次一问一答，用于问答 / 摘要 / 评审打分；
- **明确无工具**：Koven 侧不向 CLI 传任何工具 schema，也不解析 ``tool_calls``；
  :class:`CliAgent` 的 ``tools_allowed`` 恒为 ``False``，adapter 收到 tools 直接拒绝
  （见 :mod:`koven.providers.adapters.cli_adapter`）；
- prompt 走 **stdin**（aider 没有 stdin 单轮入口，用官方 ``--message-file`` 临时文件，
  同样不把 prompt 塞进 argv），输出只取 stdout，stderr 只留尾部做诊断；
- 超时必须**杀掉整棵进程树**：Node/Python 包装器常常再派生一个子进程，只 kill 父进程
  会留下孤儿继续烧配额/锁文件。

7 种 CLI 的 argv 与「关工具」参数写死在 :data:`CLI_SPECS`，来源：

=====================  ===========================================================
CLI                    单轮入口
=====================  ===========================================================
``hermes``              ``hermes chat --query-file - --oneshot -t "" -Q``（-t "" 清空工具集）
``codex``               ``codex exec --sandbox read-only --skip-git-repo-check -``
``claude``              ``claude -p --tools ""``（帮助原文：Use "" to disable all tools）
``qwen``                ``qwen``（非 TTY + stdin = headless，qwen-code 沿用 gemini-cli）
``gemini``              ``gemini``（非 TTY + stdin = headless）
``opencode``            ``opencode run``（无 message 时读 stdin）
``aider``               ``aider --message-file <tmp> --chat-mode ask --no-auto-commits``
=====================  ===========================================================

``verified=True`` 表示 2026-12-04 在本机用真实 CLI 跑通过 stdin 单轮；
``False`` 表示本机没装该 CLI，argv 按官方文档写、**未经实测**，扫描结果里也照实标注。

模型：``claude`` / ``qwen`` 在官方文档里明确有 ``--model`` 入口，选中的模型会写进 argv
（``model_args``）；其余 CLI 没有官方入口，Koven 侧的模型选择只影响展示，实际用什么由
CLI 自己的配置决定——不假装能切。模型清单本身见 :mod:`koven.providers.cli_models`。

分层：``providers``（第 1 层），只依赖 stdlib，不 import ``api`` / ``core``。
"""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Callable, Final, Mapping, Sequence

from .cli_models import catalog_for

__all__ = [
    "CLI_ALIASES",
    "CLI_IDS",
    "CLI_SPECS",
    "AGENT_MODES",
    "CliAgent",
    "CliSpec",
    "CliStatus",
    "CliTurnResult",
    "PROMPT_TRANSPORTS",
    "build_argv",
    "default_home",
    "find_spec",
    "kill_process_tree",
    "render_single_prompt",
    "scan_cli",
    "scan_clis",
    "spec_ids",
]

#: prompt 传输方式：``stdin`` 直接写子进程标准输入；``message_file`` 写临时文件传路径。
PROMPT_TRANSPORTS: Final[tuple[str, ...]] = ("stdin", "message_file")

#: stderr 尾部保留长度：足够定位「未登录 / 模型不可用」，又不把日志整段塞进错误。
ERROR_TAIL: Final[int] = 600
#: 版本探测超时：CLI 的 --version 正常几百毫秒，卡住就是坏了。
VERSION_TIMEOUT_S: Final[float] = 5.0

#: Windows 下不弹控制台窗口；CREATE_NEW_PROCESS_GROUP 让 Ctrl 事件不串到父进程。
_CREATE_NO_WINDOW: Final[int] = 0x08000000
_CREATE_NEW_PROCESS_GROUP: Final[int] = 0x00000200


@dataclass(frozen=True, slots=True)
class CliSpec:
    """一种本机 CLI 的单轮调用约定（不含任何凭据）。"""

    id: str
    label: str
    executables: tuple[str, ...]
    #: prompt-free argv；``message_file`` 模式用 ``{prompt_file}`` 占位。
    args: tuple[str, ...]
    #: 官方 id 之外的别名（``claude-code`` → ``claude``）：只用于查找，不进 ``CLI_IDS``。
    aliases: tuple[str, ...] = ()
    #: B-D8b：**卡片执行器**模式的 argv（允许该 CLI 自带工具写工作区）。
    #: 为空表示该 CLI 没有单独的执行器入口，退回单轮 ``args``（只读问答，不能干活）。
    worker_args: tuple[str, ...] = ()
    #: 选模型用的 argv 片段（含 ``{model}`` 占位），拼在单轮/执行器 argv 之前。
    #: 为空表示该 CLI 没有官方 ``--model`` 入口：此时 Koven 侧选模型只影响展示，
    #: 实际用什么由 CLI 自己的配置决定（不假装能切）。
    model_args: tuple[str, ...] = ()
    version_args: tuple[str, ...] = ("--version",)
    prompt_transport: str = "stdin"
    #: 登录态探测（相对 home，支持 glob）；只做存在性判断，**绝不读取内容**。
    login_paths: tuple[str, ...] = ()
    login_env: tuple[str, ...] = ()
    #: 该 CLI 自己能否关掉工具/副作用；仅作展示，Koven 侧始终不传工具 schema。
    tools_note: str = ""
    docs: str = ""
    #: 本机实测过 stdin 单轮（不是「文档看起来能行」）。
    verified: bool = False
    #: 本机实测过「执行器模式」（允许写工作区）。**当前全部为 False**：
    #: B-D8b 只在本机用假 CLI 验证了编排与证据判定，没有拿真实订阅跑过写盘任务。
    worker_verified: bool = False
    #: 执行器 argv 的来源/限制说明（扫描结果里照实展示，不美化）。
    worker_notes: str = ""
    #: 没有登录态也能用（opencode 的免费 zen 模型）。
    anonymous_ok: bool = False
    #: 退出码为 0 但 stdout 命中这些正则时，按失败处理（CLI 把 API 错误打到 stdout）。
    error_patterns: tuple[str, ...] = ()
    notes: str = ""


CLI_SPECS: Final[tuple[CliSpec, ...]] = (
    CliSpec(
        id="hermes",
        label="Hermes Agent",
        executables=("hermes",),
        args=("chat", "--query-file", "-", "--oneshot", "-t", "", "-Q"),
        # 执行器模式保留默认工具集（-t "" 会关掉写文件工具）；只改单轮参数。
        worker_args=("chat", "--query-file", "-", "--oneshot", "-Q"),
        worker_notes="保留默认工具集以便写工作区；未在本机用真实订阅验证过写盘任务",
        prompt_transport="stdin",
        login_paths=(".hermes/auth.json", ".hermes/.env"),
        login_env=("NOUS_API_KEY", "HERMES_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"),
        tools_note='-t "" 清空工具集（本机实测「工具调用 0 次」）；-Q 只输出正文',
        docs="https://hermes-agent.nousresearch.com/docs",
        verified=True,
    ),
    CliSpec(
        id="codex",
        label="OpenAI Codex CLI",
        executables=("codex",),
        args=("exec", "--sandbox", "read-only", "--skip-git-repo-check", "-"),
        worker_args=("exec", "--sandbox", "workspace-write", "--skip-git-repo-check", "-"),
        worker_notes="workspace-write 只允许写工作区；未在本机真实跑过",
        login_paths=(".codex/auth.json",),
        login_env=("OPENAI_API_KEY",),
        tools_note="--sandbox read-only 只限制写盘/联网，Codex 自带工具仍存在（无法完全关闭）",
        docs="https://learn.chatgpt.com/docs/non-interactive-mode",
    ),
    CliSpec(
        id="claude",
        label="Claude Code",
        executables=("claude",),
        aliases=("claude-code", "claude_code"),
        args=("-p", "--tools", ""),
        model_args=("--model", "{model}"),
        worker_args=("-p", "--permission-mode", "acceptEdits"),
        worker_notes="acceptEdits 允许改文件；未在本机真实跑过写盘任务",
        login_paths=(".claude.json", ".claude/.credentials.json"),
        login_env=("ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN"),
        tools_note='--tools "" 关闭全部内置工具（help 原文：Use "" to disable all tools）',
        docs="https://docs.claude.com/en/docs/claude-code/cli-reference",
        verified=True,
        error_patterns=(r"(?m)^API Error:",),
    ),
    CliSpec(
        id="qwen",
        label="Qwen Code",
        executables=("qwen",),
        aliases=("qwen-code", "qwen_code"),
        args=(),
        model_args=("--model", "{model}"),
        worker_args=(),
        worker_notes="headless 默认带工具；未在本机真实跑过写盘任务",
        login_paths=(".qwen/oauth_creds.json",),
        login_env=("DASHSCOPE_API_KEY", "QWEN_API_KEY"),
        tools_note="qwen-code 继承 gemini-cli 的 headless 行为；无 CLI 级关工具开关",
        docs="https://qwenlm.github.io/qwen-code-docs/",
    ),
    CliSpec(
        id="gemini",
        label="Gemini CLI",
        executables=("gemini",),
        args=(),
        worker_args=(),
        worker_notes="headless 默认带工具；未在本机真实跑过写盘任务",
        login_paths=(".gemini/oauth_creds.json",),
        login_env=("GEMINI_API_KEY", "GOOGLE_API_KEY"),
        tools_note="非 TTY 即 headless；无 CLI 级关工具开关",
        docs="https://github.com/google-gemini/gemini-cli/blob/main/docs/cli/headless.md",
    ),
    CliSpec(
        id="opencode",
        label="opencode",
        executables=("opencode",),
        args=("run",),
        worker_args=("run",),
        worker_notes="默认允许改工作区；未在本机真实跑过写盘任务",
        login_paths=(
            ".local/share/opencode/auth.json",
            ".config/opencode/auth.json",
            "AppData/Roaming/opencode/auth.json",
        ),
        login_env=("OPENCODE_API_KEY",),
        tools_note="无 CLI 级关工具开关；本机实测匿名 zen 模型可直接单轮",
        docs="https://opencode.ai/docs/cli/",
        verified=True,
        anonymous_ok=True,
    ),
    CliSpec(
        id="aider",
        label="Aider",
        executables=("aider",),
        args=(
            "--message-file",
            "{prompt_file}",
            "--chat-mode",
            "ask",
            "--no-auto-commits",
            "--yes-always",
        ),
        worker_args=(
            "--message-file",
            "{prompt_file}",
            "--chat-mode",
            "code",
            "--no-auto-commits",
            "--yes-always",
        ),
        worker_notes="chat-mode code 允许改文件；未在本机真实跑过写盘任务",
        prompt_transport="message_file",
        login_paths=(".aider.conf.yml", ".aider.model.settings.yml"),
        login_env=("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "DEEPSEEK_API_KEY", "GEMINI_API_KEY"),
        tools_note="--chat-mode ask 只读问答；无 stdin 单轮入口，用官方 --message-file 传 prompt",
        docs="https://aider.chat/docs/scripting.html",
    ),
)

CLI_IDS: Final[tuple[str, ...]] = tuple(spec.id for spec in CLI_SPECS)

#: 别名 → 官方 id（``claude-code`` / ``qwen`` 文档与用户口中的常见写法）。
CLI_ALIASES: Final[Mapping[str, str]] = MappingProxyType(
    {alias: spec.id for spec in CLI_SPECS for alias in spec.aliases}
)


# ---------------------------------------------------------------------------
# 注册表
# ---------------------------------------------------------------------------


def spec_ids(specs: Sequence[CliSpec] | None = None) -> tuple[str, ...]:
    """已知 CLI id（顺序稳定，供 API 校验）。"""

    return tuple(spec.id for spec in (specs if specs is not None else CLI_SPECS))


def find_spec(cli_id: str, specs: Sequence[CliSpec] | None = None) -> CliSpec | None:
    """按 id 或官方别名取 spec；未知返回 ``None``（调用方决定 404 还是报错）。"""

    wanted = str(cli_id or "").strip().lower()
    chosen = specs if specs is not None else CLI_SPECS
    for spec in chosen:
        if spec.id == wanted:
            return spec
    for spec in chosen:
        if wanted in spec.aliases:
            return spec
    return None


def resolve_executable(
    spec: CliSpec, which: Callable[[str], str | None] = shutil.which
) -> str:
    """按可执行文件名在 PATH 里找；找不到返回空串。"""

    for name in spec.executables:
        found = which(name)
        if found:
            return str(found)
    return ""


# ---------------------------------------------------------------------------
# 扫描：安装 / 版本 / 登录态 / 可用性
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CliStatus:
    """一次真实扫描的结果。``available`` 只看「装了 + 有登录态（或允许匿名）」。"""

    id: str
    label: str
    installed: bool
    path: str
    version: str
    logged_in: bool
    auth_source: str
    available: bool
    reason: str
    prompt_transport: str
    verified: bool
    docs: str
    tools_note: str
    #: 官方文档可核实的模型 id；未安装/未登录时为空（不给「看起来能用」的清单）。
    models: tuple[str, ...] = ()
    models_source: str = ""
    #: 恒 False：CLI 自带的搜索工具不是 Koven 工具，搜索走 Koven 自己的路由。
    native_search: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "installed": self.installed,
            "path": self.path,
            "version": self.version,
            "logged_in": self.logged_in,
            "auth_source": self.auth_source,
            "available": self.available,
            "reason": self.reason,
            "prompt_transport": self.prompt_transport,
            "verified": self.verified,
            "docs": self.docs,
            "tools_note": self.tools_note,
            "models": list(self.models),
            "models_source": self.models_source,
            "native_search": self.native_search,
        }


def _first_login_source(
    spec: CliSpec, home: Path, env: Mapping[str, str]
) -> str:
    """返回第一个命中的登录态来源（路径或 ``env:NAME``），只做存在性判断。"""

    for relative in spec.login_paths:
        candidate = home / relative
        try:
            if any(ch in relative for ch in "*?["):
                if any(candidate.parent.glob(candidate.name)):
                    return str(candidate)
            elif candidate.exists():
                return str(candidate)
        except OSError:
            continue
    for name in spec.login_env:
        if str(env.get(name) or "").strip():
            return f"env:{name}"
    return ""


def _run_version(argv: Sequence[str], timeout_s: float) -> str:
    """真实执行 ``--version``，取第一行；失败返回空串（扫描仍会报 installed）。"""

    kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": max(0.1, timeout_s),
    }
    if os.name == "nt":
        kwargs["creationflags"] = _CREATE_NO_WINDOW
    try:
        completed = subprocess.run(list(argv), **kwargs)
    except (OSError, subprocess.SubprocessError):
        return ""
    text = (completed.stdout or "").strip()
    if not text:
        return ""
    return text.splitlines()[0].strip()[:200]


def default_home() -> Path:
    """登录态探测用的 home 目录。

    单独成函数是为了让 API/REST 的测试能把这个目录指到 tmp（monkeypatch 本函数），
    而不必 mock ``subprocess`` 或伪造整个 ``Path.home``。
    """

    return Path.home()


def scan_clis(
    *,
    home: str | os.PathLike[str] | None = None,
    specs: Sequence[CliSpec] | None = None,
    which: Callable[[str], str | None] | None = None,
    env: Mapping[str, str] | None = None,
    version_timeout_s: float = VERSION_TIMEOUT_S,
    version_probe: Callable[[Sequence[str], float], str] | None = None,
) -> list[CliStatus]:
    """扫描全部 CLI：是否安装、版本、登录态、可用性与原因。

    ``version_probe`` / ``which`` / ``env`` 是测试注入点；生产走真实
    ``shutil.which`` + 子进程 ``--version``（不会执行任何模型调用）。
    """

    home_path = Path(home).expanduser() if home is not None else default_home()
    environment = env if env is not None else os.environ
    lookup = which or shutil.which
    probe = version_probe or _run_version

    results: list[CliStatus] = []
    for spec in specs if specs is not None else CLI_SPECS:
        executable = resolve_executable(spec, lookup)
        installed = bool(executable)
        version = ""
        if installed:
            version = (probe([executable, *spec.version_args], version_timeout_s) or "").strip()
        auth_source = _first_login_source(spec, home_path, environment)
        logged_in = bool(auth_source)
        available = installed and (logged_in or spec.anonymous_ok)

        if not installed:
            reason = "未在 PATH 找到可执行文件"
            if logged_in:
                reason += f"（登录态仍在：{auth_source}）"
        elif not logged_in and not spec.anonymous_ok:
            reason = "已安装，但未发现登录态（先在该 CLI 里登录一次）"
        elif not logged_in and spec.anonymous_ok:
            reason = "已安装；未发现登录态，仅匿名/免费模型可用"
        else:
            reason = ""
        if installed and not version:
            reason = (reason + "；--version 无输出").lstrip("；")

        catalog = catalog_for(spec.id)
        # 只有真的能用（已安装且已登录/允许匿名）才给模型清单：
        # 未登录时列出「可选项」等于把没验证过的东西当成可用。
        models = catalog.models if (catalog is not None and available) else ()
        models_source = catalog.source if models else ""

        results.append(
            CliStatus(
                id=spec.id,
                label=spec.label,
                installed=installed,
                path=executable,
                version=version,
                logged_in=logged_in,
                auth_source=auth_source,
                available=available,
                reason=reason,
                prompt_transport=spec.prompt_transport,
                verified=spec.verified,
                docs=spec.docs,
                tools_note=spec.tools_note,
                models=models,
                models_source=models_source,
            )
        )
    return results


def scan_cli(
    cli_id: str,
    *,
    specs: Sequence[CliSpec] | None = None,
    **kwargs: Any,
) -> CliStatus | None:
    """只扫一个 CLI（未知 id 返回 ``None``）；参数与 :func:`scan_clis` 相同。"""

    spec = find_spec(cli_id, specs)
    if spec is None:
        return None
    statuses = scan_clis(specs=(spec,), **kwargs)
    return statuses[0] if statuses else None


# ---------------------------------------------------------------------------
# 单轮执行
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CliTurnResult:
    """一次单轮 CLI 调用的真实结果；``ok=False`` 时 ``error`` 说明原因。"""

    ok: bool
    text: str
    exit_code: int
    timed_out: bool
    duration_ms: int
    cli_id: str
    version: str = ""
    stderr_tail: str = ""
    error: str = ""
    command: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "text": self.text,
            "exit_code": self.exit_code,
            "timed_out": self.timed_out,
            "duration_ms": self.duration_ms,
            "cli_id": self.cli_id,
            "version": self.version,
            "stderr_tail": self.stderr_tail,
            "error": self.error,
        }


def kill_process_tree(proc: subprocess.Popen[Any]) -> None:
    """强杀 ``proc`` 及其全部子进程（Windows 用 ``taskkill /T``，POSIX 用进程组）。"""

    if proc.poll() is not None:
        return
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=15,
                creationflags=_CREATE_NO_WINDOW,
            )
            return
        except (OSError, subprocess.SubprocessError):
            pass
    else:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            return
        except (OSError, ProcessLookupError):
            pass
    try:
        proc.kill()
    except OSError:
        pass


def _fill_prompt_file(args: Sequence[str], prompt_file: str) -> list[str]:
    return [str(arg).replace("{prompt_file}", prompt_file) for arg in args]


def _fill_model_args(args: Sequence[str], model: str) -> list[str]:
    """把 ``{model}`` 换成实际模型名；模型为空时整体省略（不传空 ``--model``）。"""

    name = str(model or "").strip()
    if not args or not name:
        return []
    return [str(arg).replace("{model}", name) for arg in args]


def build_argv(
    spec: CliSpec,
    executable: str,
    *,
    prompt_file: str = "",
    args: Sequence[str] | None = None,
    model: str = "",
) -> list[str]:
    """拼 argv（**不含 prompt 本体**；``message_file`` 只放临时文件路径）。

    ``args`` 为空时用单轮 ``spec.args``；执行器模式由调用方显式传
    ``spec.worker_args``（B-D8b）。``model`` 只在 spec 声明了 ``model_args`` 时生效。
    """

    chosen = tuple(args) if args is not None else spec.args
    argv = [executable, *_fill_model_args(spec.model_args, model), *chosen]
    if spec.prompt_transport == "message_file":
        if not prompt_file:
            raise ValueError(f"{spec.id} 需要 prompt 临时文件路径")
        argv = _fill_prompt_file(argv, prompt_file)
    return argv


#: 两种调用模式：``single`` 单轮推理（无工具）；``worker`` 卡片执行器（允许写工作区）。
AGENT_MODES: Final[tuple[str, ...]] = ("single", "worker")


class CliAgent:
    """按 :class:`CliSpec` 跑一次 CLI 调用。

    ``single`` 模式是单轮推理（无工具）；``worker`` 模式是卡片执行器
    （B-D8b），Koven 仍然不向 CLI 传任何工具 schema，但允许 CLI 用**它自己的**
    工具写工作区。两种模式的验收都不看 CLI 自述。
    """

    #: 契约：本类只做一次问答，从不解析 / 转发工具调用。
    tools_allowed: Final[bool] = False

    def __init__(
        self,
        spec: CliSpec,
        *,
        executable: str = "",
        timeout_s: float = 120.0,
        launcher: Sequence[str] | None = None,
        env: Mapping[str, str] | None = None,
        which: Callable[[str], str | None] = shutil.which,
        agent_mode: str = "single",
        model: str = "",
    ) -> None:
        if agent_mode not in AGENT_MODES:
            raise ValueError(f"agent_mode 必须是 {AGENT_MODES}，收到 {agent_mode!r}")
        self.spec = spec
        self.agent_mode = agent_mode
        #: 选中的模型名：只有 spec 声明了 ``model_args`` 时才会写进 argv。
        self.model = str(model or "").strip()
        self._executable = executable or resolve_executable(spec, which)
        self._timeout_s = max(1.0, float(timeout_s or 120.0))
        #: 测试注入：完整 argv 前缀（Windows 上假的 ``.cmd`` 无法直接 exec python 脚本时用）。
        self._launcher = tuple(str(item) for item in (launcher or ()))
        self._env = {str(k): str(v) for k, v in (env or {}).items()}

    def tool_schemas(self) -> tuple[Any, ...]:
        """显式返回空工具表：调用方若误用可立刻断言到。"""

        return ()

    def run(
        self,
        prompt: str,
        *,
        timeout_s: float | None = None,
        cwd: str | os.PathLike[str] | None = None,
    ) -> CliTurnResult:
        """把 ``prompt`` 交给 CLI，返回 stdout 正文；超时杀进程树。"""

        started = time.perf_counter()
        text_prompt = str(prompt or "").strip()
        if not text_prompt:
            return CliTurnResult(
                ok=False, text="", exit_code=-1, timed_out=False, duration_ms=0,
                cli_id=self.spec.id, error="EMPTY_PROMPT",
            )
        if not self._executable and not self._launcher:
            return CliTurnResult(
                ok=False, text="", exit_code=-1, timed_out=False, duration_ms=0,
                cli_id=self.spec.id, error="NOT_INSTALLED",
            )

        timeout = max(1.0, float(self._timeout_s if timeout_s is None else timeout_s))
        prompt_file = ""
        try:
            if self.spec.prompt_transport == "message_file":
                handle = tempfile.NamedTemporaryFile(
                    "w", suffix=".txt", encoding="utf-8", delete=False, newline="\n"
                )
                with handle:
                    handle.write(text_prompt)
                prompt_file = handle.name

            chosen_args = (
                self.spec.worker_args
                if self.agent_mode == "worker" and self.spec.worker_args
                else self.spec.args
            )
            model_args = _fill_model_args(self.spec.model_args, self.model)
            if self._launcher:
                argv = [*self._launcher, *model_args]
                if self.spec.prompt_transport == "message_file":
                    argv = _fill_prompt_file([*argv, *chosen_args], prompt_file)
                else:
                    argv.extend(chosen_args)
            else:
                argv = build_argv(
                    self.spec,
                    self._executable,
                    prompt_file=prompt_file,
                    args=chosen_args,
                    model=self.model,
                )

            env = None
            if self._env:
                env = {**os.environ, **self._env}
            kwargs: dict[str, Any] = {
                "stdin": subprocess.PIPE if self.spec.prompt_transport == "stdin" else subprocess.DEVNULL,
                "stdout": subprocess.PIPE,
                "stderr": subprocess.PIPE,
                "text": True,
                "encoding": "utf-8",
                "errors": "replace",
            }
            if cwd is not None:
                kwargs["cwd"] = str(cwd)
            if env is not None:
                kwargs["env"] = env
            if os.name == "nt":
                kwargs["creationflags"] = _CREATE_NO_WINDOW | _CREATE_NEW_PROCESS_GROUP
            else:
                kwargs["start_new_session"] = True

            try:
                proc = subprocess.Popen(argv, **kwargs)  # noqa: S603 - argv 为常量 + 路径
            except OSError as exc:
                return self._result(
                    started, ok=False, text="", exit_code=-1, timed_out=False,
                    error=f"SPAWN_FAILED: {exc}", command=argv,
                )

            payload = text_prompt if self.spec.prompt_transport == "stdin" else None
            try:
                stdout, stderr = proc.communicate(input=payload, timeout=timeout)
            except subprocess.TimeoutExpired as exc:
                partial = exc.output if isinstance(exc.output, str) else ""
                slow_err = exc.stderr if isinstance(exc.stderr, str) else ""
                kill_process_tree(proc)
                try:
                    tail_out, tail_err = proc.communicate(timeout=10)
                except (subprocess.SubprocessError, OSError, ValueError):
                    tail_out, tail_err = "", ""
                text = (partial or tail_out or "").strip()
                return self._result(
                    started, ok=False, text=text, exit_code=int(proc.returncode or -1),
                    timed_out=True, error="TIMEOUT",
                    stderr_tail=_tail(slow_err or tail_err),
                    command=argv,
                )

            text = (stdout or "").strip()
            stderr_text = _tail(stderr)
            code = int(proc.returncode or 0)
            if code != 0:
                return self._result(
                    started, ok=False, text=text, exit_code=code, timed_out=False,
                    error="EXIT_NONZERO", stderr_tail=stderr_text, command=argv,
                )
            if not text:
                return self._result(
                    started, ok=False, text="", exit_code=0, timed_out=False,
                    error="EMPTY_OUTPUT", stderr_tail=stderr_text, command=argv,
                )
            for pattern in self.spec.error_patterns:
                if re.search(pattern, text):
                    return self._result(
                        started, ok=False, text=text, exit_code=0, timed_out=False,
                        error="CLI_REPORTED_ERROR", stderr_tail=stderr_text, command=argv,
                    )
            return self._result(
                started, ok=True, text=text, exit_code=0, timed_out=False,
                stderr_tail=stderr_text, command=argv,
            )
        finally:
            if prompt_file:
                try:
                    os.unlink(prompt_file)
                except OSError:
                    pass

    def _result(
        self,
        started: float,
        *,
        ok: bool,
        text: str,
        exit_code: int,
        timed_out: bool,
        error: str = "",
        stderr_tail: str = "",
        command: Sequence[str] = (),
    ) -> CliTurnResult:
        return CliTurnResult(
            ok=ok,
            text=text,
            exit_code=int(exit_code),
            timed_out=timed_out,
            duration_ms=int((time.perf_counter() - started) * 1000),
            cli_id=self.spec.id,
            version="",
            stderr_tail=stderr_tail,
            error=error,
            command=tuple(str(item) for item in command),
        )


def _tail(text: str | None) -> str:
    cleaned = (text or "").strip()
    return cleaned[-ERROR_TAIL:] if cleaned else ""


# ---------------------------------------------------------------------------
# prompt 渲染（单轮：system + 对话，全部转成纯文本）
# ---------------------------------------------------------------------------


def render_single_prompt(messages: Sequence[Mapping[str, Any]]) -> str:
    """把 messages 压成一段纯文本 prompt（CLI 没有结构化 role 通道）。"""

    parts: list[str] = []
    for message in messages or ():
        if not isinstance(message, Mapping):
            continue
        role = str(message.get("role") or "user").strip().lower()
        content = message.get("content")
        if isinstance(content, list):
            chunks: list[str] = []
            for item in content:
                if isinstance(item, Mapping):
                    value = item.get("text")
                    if isinstance(value, str):
                        chunks.append(value)
                elif isinstance(item, str):
                    chunks.append(item)
            content = "\n".join(chunks)
        body = str(content or "").strip()
        if not body:
            continue
        label = {
            "system": "system",
            "user": "user",
            "human": "user",
            "assistant": "assistant",
            "ai": "assistant",
        }.get(role, role)
        parts.append(f"[{label}]\n{body}")
    return "\n\n".join(parts).strip()


# ---------------------------------------------------------------------------
# 兼容：老代码从模块拿 sys.platform 判断（测试注入用）
# ---------------------------------------------------------------------------

IS_WINDOWS: Final[bool] = sys.platform == "win32"
