"""B-D8a 验收：CLI 作为单轮推理后端（无工具）。

覆盖的真实边界：

1. 注册表恰好 7 种 CLI（hermes/codex/claude/qwen/gemini/opencode/aider），
   每种都带单轮 argv、登录态探测路径与「关工具」说明；
2. 扫描只跑 ``--version``，如实报告 installed / version / logged_in / available 与原因；
3. prompt **走 stdin**（aider 走官方 ``--message-file``），输出只取 stdout；
4. 超时**杀掉整棵进程树**：父进程被杀后，子进程不能继续跑并写出标记文件；
5. 非零退出 / 空输出 / CLI 自带错误文案都是失败，绝不伪造正文；
6. 该模式**明确无工具**：adapter 收到 tools 直接 ``TOOLS_UNSUPPORTED``，且不启动进程；
7. 供应商选择：``type=cli_agent`` 可落库、可被网关路由，缺 API Key 时也能用。

假 CLI 一律用 ``sys.executable`` 跑临时脚本（Windows 外面套 ``.cmd``），不 mock
``subprocess``——真实进程、真实管道、真实 kill。
"""

from __future__ import annotations

import asyncio
import os
import shutil
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Sequence

import pytest
from fastapi.testclient import TestClient

from dev_swarm.api.app import create_app
from dev_swarm.providers import cli_agent as cli_module
from dev_swarm.providers.adapters.cli_adapter import CliAgentAdapter
from dev_swarm.providers.cli_agent import (
    CLI_IDS,
    CliAgent,
    CliSpec,
    find_spec,
    render_single_prompt,
    scan_clis,
)
from dev_swarm.providers.errors import LLMError, LLMErrorCode
from dev_swarm.providers.gateway import LLMGateway
from dev_swarm.providers.store import PROVIDER_TYPES, ProviderStore, ProviderStoreError
from dev_swarm.providers.types import ProviderConfig
from dev_swarm.runtime import handshake

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_HOME = REPO_ROOT / ".tmp" / "cli-agent-home"
TOKEN = "b8a0" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}
API = "/api/v1"

PYTHON = sys.executable


# ---------------------------------------------------------------------------
# 假 CLI：真实可执行文件（Windows 用 .cmd 包一层，POSIX 用 sh 脚本）
# ---------------------------------------------------------------------------


def make_fake_cli(tmp_path: Path, name: str, body: str) -> Path:
    """把 ``body`` 写成 python 脚本，返回可直接 Popen 的启动器路径。"""

    script = tmp_path / f"{name}_impl.py"
    script.write_text(body, encoding="utf-8")
    if os.name == "nt":
        launcher = tmp_path / f"{name}.cmd"
        launcher.write_text(
            f'@echo off\r\n"{PYTHON}" "{script}" %*\r\n', encoding="utf-8"
        )
    else:
        launcher = tmp_path / name
        launcher.write_text(
            f'#!/bin/sh\nexec "{PYTHON}" "{script}" "$@"\n', encoding="utf-8"
        )
        launcher.chmod(0o755)
    return launcher


def fake_spec(**overrides: Any) -> CliSpec:
    payload: dict[str, Any] = {
        "id": "hermes",
        "label": "Fake CLI",
        "executables": ("fake-cli",),
        "args": (),
        "login_paths": (),
        "login_env": (),
        "verified": True,
    }
    payload.update(overrides)
    return CliSpec(**payload)


def collect(gateway: LLMGateway, messages: Sequence[dict[str, Any]], tools=None) -> list[Any]:
    async def run() -> list[Any]:
        chunks = []
        async for chunk in gateway.stream_chat(messages, tools, session_id="sess-b8a"):
            chunks.append(chunk)
        return chunks

    return asyncio.run(run())


# ---------------------------------------------------------------------------
# 1. 注册表 + 无工具契约
# ---------------------------------------------------------------------------


def test_registry_covers_seven_clis() -> None:
    assert set(CLI_IDS) == {"hermes", "codex", "claude", "qwen", "gemini", "opencode", "aider"}
    assert len(CLI_IDS) == 7
    for cli_id in CLI_IDS:
        spec = find_spec(cli_id)
        assert spec is not None
        assert spec.prompt_transport in ("stdin", "message_file")
        assert spec.docs, cli_id
        # 除 aider（--message-file）外，prompt 都不进 argv
        if spec.prompt_transport == "stdin":
            assert all("{prompt}" not in arg for arg in spec.args)


def test_cli_agent_has_no_tools() -> None:
    agent = CliAgent(find_spec("hermes"))  # type: ignore[arg-type]
    assert agent.tools_allowed is False
    assert agent.tool_schemas() == ()


def test_render_single_prompt_keeps_roles() -> None:
    prompt = render_single_prompt(
        [
            {"role": "system", "content": "你是评审。"},
            {
                "role": "user",
                "content": [{"type": "text", "text": "给这段代码打分"}, {"type": "text", "text": "只回分数"}],
            },
        ]
    )
    assert "[system]\n你是评审。" in prompt
    assert "[user]\n给这段代码打分\n只回分数" in prompt


# ---------------------------------------------------------------------------
# 2. 扫描
# ---------------------------------------------------------------------------


def test_scan_reports_version_login_and_availability(tmp_path: Path) -> None:
    home = tmp_path / "home"
    (home / ".hermes").mkdir(parents=True)
    (home / ".hermes" / ".env").write_text("NOUS_API_KEY=x\n", encoding="utf-8")
    (home / ".codex").mkdir()
    (home / ".codex" / "auth.json").write_text("{}", encoding="utf-8")

    def which(name: str) -> str | None:
        return {"hermes": r"C:\fake\hermes.exe", "codex": r"C:\fake\codex.exe"}.get(name)

    statuses = {
        item.id: item
        for item in scan_clis(
            home=home,
            which=which,
            env={},
            version_probe=lambda argv, timeout: (
                "hermes 9.9.9" if "hermes" in argv[0] else "codex 9.9.9"
            ),
        )
    }
    assert set(statuses) == set(CLI_IDS)
    assert statuses["hermes"].installed and statuses["hermes"].logged_in
    assert statuses["hermes"].available
    assert statuses["hermes"].version == "hermes 9.9.9"
    assert Path(statuses["hermes"].auth_source) == home / ".hermes" / ".env"
    assert Path(statuses["codex"].auth_source) == home / ".codex" / "auth.json"
    assert statuses["claude"].installed is False
    assert statuses["claude"].available is False
    assert "PATH" in statuses["claude"].reason


def test_scan_environment_key_marks_logged_in_but_not_installed(tmp_path: Path) -> None:
    statuses = {
        item.id: item
        for item in scan_clis(
            home=tmp_path / "empty-home",
            which=lambda name: None,
            env={"OPENAI_API_KEY": "sk-test"},
            version_probe=lambda argv, timeout: "",
        )
    }
    assert statuses["aider"].logged_in is True
    assert statuses["aider"].auth_source == "env:OPENAI_API_KEY"
    assert statuses["aider"].available is False
    assert "登录态仍在" in statuses["aider"].reason


def test_scan_uses_real_version_subprocess(tmp_path: Path) -> None:
    spec = fake_spec(
        id="hermes",
        executables=("python",),
        version_args=("-c", "print('gk 1.2.3')"),
        anonymous_ok=True,
    )
    statuses = scan_clis(
        home=tmp_path,
        specs=[spec],
        which=lambda name: PYTHON,
        env={},
    )
    assert len(statuses) == 1
    assert statuses[0].installed is True
    assert statuses[0].version == "gk 1.2.3"
    assert statuses[0].available is True  # verified=True 不影响；此处 anonymous 不需要


# ---------------------------------------------------------------------------
# 3. 单轮执行：stdin / stdout / 失败如实
# ---------------------------------------------------------------------------


def test_prompt_goes_through_stdin_and_stdout_is_the_answer(tmp_path: Path) -> None:
    launcher = make_fake_cli(
        tmp_path,
        "echo-cli",
        "import sys\n"
        "data = sys.stdin.read()\n"
        "sys.stdout.write('ANSWER:' + data.strip())\n",
    )
    agent = CliAgent(fake_spec(), launcher=[str(launcher)])
    result = agent.run("评审这段代码 SECRET-PROMPT")
    assert result.ok is True
    assert result.text == "ANSWER:评审这段代码 SECRET-PROMPT"
    assert result.exit_code == 0
    assert result.timed_out is False
    # prompt 不在 argv 里
    assert all("SECRET-PROMPT" not in part for part in result.command)


def test_message_file_transport_keeps_prompt_out_of_argv(tmp_path: Path) -> None:
    """aider 没有 stdin 单轮入口：走官方 --message-file，prompt 同样不在 argv 里。"""

    launcher = make_fake_cli(
        tmp_path,
        "file-cli",
        "import sys\n"
        "content = open(sys.argv[1], encoding='utf-8').read()\n"
        "sys.stdout.write('GOT:' + content.strip())\n",
    )
    spec = fake_spec(prompt_transport="message_file", args=("{prompt_file}",))
    result = CliAgent(spec, launcher=[str(launcher)]).run("文件名之外的正文 AIDER-SECRET")
    assert result.ok is True
    assert result.text == "GOT:文件名之外的正文 AIDER-SECRET"
    assert all("AIDER-SECRET" not in part for part in result.command)
    prompt_path = Path(result.command[-1])
    assert not prompt_path.exists(), "临时 prompt 文件必须在调用结束后删除"


def test_nonzero_exit_keeps_stdout_but_is_not_success(tmp_path: Path) -> None:
    launcher = make_fake_cli(
        tmp_path,
        "fail-cli",
        "import sys\n"
        "sys.stdout.write('partial answer')\n"
        "sys.stderr.write('boom: not logged in')\n"
        "raise SystemExit(7)\n",
    )
    result = CliAgent(fake_spec(), launcher=[str(launcher)]).run("hi")
    assert result.ok is False
    assert result.exit_code == 7
    assert result.error == "EXIT_NONZERO"
    assert result.text == "partial answer"
    assert "boom: not logged in" in result.stderr_tail


def test_empty_stdout_exit_zero_is_failure(tmp_path: Path) -> None:
    launcher = make_fake_cli(tmp_path, "empty-cli", "import sys\nsys.stdin.read()\n")
    result = CliAgent(fake_spec(), launcher=[str(launcher)]).run("hi")
    assert result.ok is False
    assert result.error == "EMPTY_OUTPUT"
    assert result.text == ""


def test_cli_reported_error_on_stdout_is_failure(tmp_path: Path) -> None:
    launcher = make_fake_cli(
        tmp_path,
        "api-error-cli",
        "import sys\n"
        "sys.stdin.read()\n"
        "sys.stdout.write('API Error: 400 subscription expired')\n",
    )
    spec = fake_spec(error_patterns=(r"(?m)^API Error:",))
    result = CliAgent(spec, launcher=[str(launcher)]).run("hi")
    assert result.ok is False
    assert result.error == "CLI_REPORTED_ERROR"


def test_timeout_kills_the_whole_process_tree(tmp_path: Path) -> None:
    """父进程被杀不够：子进程若活着，3 秒后会把 marker 写出来。"""

    marker = tmp_path / "child-survived.txt"
    launcher = make_fake_cli(
        tmp_path,
        "hang-cli",
        "import os, subprocess, sys, time\n"
        "child = (\n"
        "    'import sys, time\\n'\n"
        "    'time.sleep(3)\\n'\n"
        "    \"open(sys.argv[1], 'w', encoding='utf-8').write('alive')\\n\"\n"
        ")\n"
        "subprocess.Popen([sys.executable, '-c', child, os.environ['MARKER_PATH']])\n"
        "sys.stdin.read()\n"
        "time.sleep(60)\n",
    )
    agent = CliAgent(
        fake_spec(),
        launcher=[str(launcher)],
        env={"MARKER_PATH": str(marker)},
        timeout_s=2.0,
    )
    started = time.perf_counter()
    result = agent.run("please hang")
    elapsed = time.perf_counter() - started
    assert result.ok is False
    assert result.timed_out is True
    assert result.error == "TIMEOUT"
    assert elapsed < 20, f"超时没有被及时处理：{elapsed:.1f}s"
    time.sleep(4)
    assert not marker.exists(), "子进程在父进程被杀后仍然写出了 marker（进程树没杀干净）"


# ---------------------------------------------------------------------------
# 4. adapter / gateway：明确无工具
# ---------------------------------------------------------------------------


def test_adapter_rejects_tools_and_never_spawns(tmp_path: Path) -> None:
    marker = tmp_path / "spawned.txt"
    launcher = make_fake_cli(
        tmp_path,
        "must-not-run",
        "import os\n"
        "open(os.environ['MARKER_PATH'], 'w', encoding='utf-8').write('ran')\n"
        "print('should not happen')\n",
    )

    def factory(spec: CliSpec, cfg: Any) -> CliAgent:
        return CliAgent(spec, launcher=[str(launcher)], env={"MARKER_PATH": str(marker)})

    adapter = CliAgentAdapter(
        {"provider": "cli-hermes", "cli_id": "hermes", "timeout_s": 5},
        agent_factory=factory,
        specs=[fake_spec()],
    )

    async def run() -> None:
        async for _ in adapter.stream_chat(
            [{"role": "user", "content": "hi"}],
            [{"type": "function", "function": {"name": "write_file"}}],
        ):
            pass

    with pytest.raises(LLMError) as excinfo:
        asyncio.run(run())
    assert excinfo.value.code is LLMErrorCode.TOOLS_UNSUPPORTED
    assert not marker.exists()


def test_adapter_streams_plain_text_without_tool_chunks(tmp_path: Path) -> None:
    launcher = make_fake_cli(
        tmp_path,
        "plain-cli",
        "import sys\nsys.stdout.write('分数：8/10')\n",
    )

    def factory(spec: CliSpec, cfg: Any) -> CliAgent:
        return CliAgent(spec, launcher=[str(launcher)])

    adapter = CliAgentAdapter(
        {"provider": "cli-hermes", "cli_id": "hermes", "timeout_s": 5},
        agent_factory=factory,
        specs=[fake_spec()],
    )

    async def run() -> list[Any]:
        return [chunk async for chunk in adapter.stream_chat([{"role": "user", "content": "打分"}])]

    chunks = asyncio.run(run())
    assert [chunk.kind for chunk in chunks] == ["text", "usage", "done"]
    assert chunks[0].text == "分数：8/10"
    assert all(chunk.kind != "tool_call_delta" for chunk in chunks)


def test_gateway_routes_cli_agent_provider(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    launcher = make_fake_cli(tmp_path, "gw-cli", "import sys\nsys.stdout.write('OK from cli')\n")
    spec = fake_spec()
    monkeypatch.setattr(cli_module, "CLI_SPECS", (spec,))
    monkeypatch.setattr(cli_module, "resolve_executable", lambda *args, **kwargs: str(launcher))

    provider = ProviderConfig.from_dict(
        {"id": "cli-hermes", "type": "cli_agent", "cli_id": "hermes", "timeout_s": 10}
    )
    gateway = LLMGateway([provider])
    chunks = collect(gateway, [{"role": "user", "content": "ping"}])
    assert "".join(chunk.text for chunk in chunks if chunk.kind == "text") == "OK from cli"
    assert [chunk.kind for chunk in chunks][-1] == "done"

    with pytest.raises(LLMError) as excinfo:
        collect(
            gateway,
            [{"role": "user", "content": "ping"}],
            tools=[{"type": "function", "function": {"name": "read_file"}}],
        )
    assert excinfo.value.code is LLMErrorCode.TOOLS_UNSUPPORTED


def test_gateway_probe_reports_cli_availability(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    launcher = make_fake_cli(tmp_path, "probe-cli", "import sys\nsys.stdout.write('pong')\n")
    monkeypatch.setattr(cli_module, "CLI_SPECS", (fake_spec(),))
    monkeypatch.setattr(cli_module, "resolve_executable", lambda *args, **kwargs: str(launcher))

    gateway = LLMGateway(
        [ProviderConfig.from_dict({"id": "cli-hermes", "type": "cli_agent", "cli_id": "hermes"})]
    )
    result = asyncio.run(gateway.probe("cli-hermes"))
    assert result["ok"] is True
    assert result["preview"] == "pong"


# ---------------------------------------------------------------------------
# 5. 供应商落库 + REST
# ---------------------------------------------------------------------------


def test_store_accepts_cli_agent_without_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEV_SWARM_HOME", str(tmp_path / "store-home"))
    assert "cli_agent" in PROVIDER_TYPES
    store = ProviderStore()
    record = store.create(
        {"id": "cli-hermes", "type": "cli_agent", "cli_id": "hermes", "enabled": True}
    )
    assert record["type"] == "cli_agent"
    assert record["cli_id"] == "hermes"
    assert record["has_key"] is False
    assert record["base_url"] == ""

    updated = store.update("cli-hermes", {"enabled": False, "cli_id": ""})
    assert updated["cli_id"] == "hermes"
    assert updated["enabled"] is False

    with pytest.raises(ProviderStoreError) as excinfo:
        store.create({"id": "cli-nope", "type": "cli_agent", "cli_id": "nope"})
    assert excinfo.value.code == "INVALID_CLI_ID"

    with pytest.raises(ProviderStoreError) as excinfo:
        store.create(
            {
                "id": "cli-bad-url",
                "type": "cli_agent",
                "cli_id": "hermes",
                "base_url": "http://127.0.0.1:1",
            }
        )
    assert excinfo.value.code == "INVALID_BASE_URL"


@pytest.fixture()
def api_home(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    shutil.rmtree(FIXTURE_HOME, ignore_errors=True)
    (FIXTURE_HOME / "config").mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DEV_SWARM_HOME", str(FIXTURE_HOME))
    yield FIXTURE_HOME
    shutil.rmtree(FIXTURE_HOME, ignore_errors=True)


def test_api_scan_ask_and_enable_cli(
    api_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    launcher = make_fake_cli(tmp_path, "api-cli", "import sys\nsys.stdout.write('答案: 42')\n")
    spec = fake_spec(anonymous_ok=True, docs="https://example.invalid/cli")
    monkeypatch.setattr(cli_module, "CLI_SPECS", (spec,))
    monkeypatch.setattr(cli_module, "resolve_executable", lambda *args, **kwargs: str(launcher))
    monkeypatch.setattr(cli_module, "_run_version", lambda argv, timeout: "fake-cli 1.0.0")
    handshake.set_handshake_token(TOKEN)
    try:
        with TestClient(create_app()) as client:
            scan = client.get(f"{API}/providers/cli", headers=AUTH)
            assert scan.status_code == 200, scan.text
            body = scan.json()
            assert [item["id"] for item in body["clis"]] == ["hermes"]
            entry = body["clis"][0]
            assert entry["installed"] is True
            assert entry["version"] == "fake-cli 1.0.0"
            assert entry["available"] is True
            assert body["api_key_missing"] == 0

            ask = client.post(
                f"{API}/providers/cli/ask",
                json={"cli_id": "hermes", "prompt": "6*7?", "timeout_s": 10},
                headers=AUTH,
            )
            assert ask.status_code == 200, ask.text
            answer = ask.json()
            assert answer["ok"] is True
            assert answer["text"] == "答案: 42"
            assert answer["tools"] is False
            assert answer["timed_out"] is False

            unknown = client.post(
                f"{API}/providers/cli/ask",
                json={"cli_id": "nope", "prompt": "hi"},
                headers=AUTH,
            )
            assert unknown.status_code == 404
            assert unknown.json()["detail"]["code"] == "CLI_UNKNOWN"

            enabled = client.post(f"{API}/providers/cli/hermes", headers=AUTH)
            assert enabled.status_code == 201, enabled.text
            provider = enabled.json()
            assert provider["type"] == "cli_agent"
            assert provider["cli_id"] == "hermes"
            assert provider["has_key"] is False

            listed = client.get(f"{API}/providers", headers=AUTH)
            assert [item["id"] for item in listed.json()] == ["cli-hermes"]
    finally:
        handshake.clear_handshake_token()
