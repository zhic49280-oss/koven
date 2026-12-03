"""CLI 骨架验收：``koven status/doctor/config/skills/serve``（不联网、不起服务）。

覆盖：

1. ``status`` 在没有 ``gateway/state.json`` 时输出「未运行」且 exit 0（人类可读与 --json 两种）；
2. ``status`` 有 state 但没有 port 时不做网络探活，仍报告运行中；
3. ``doctor`` 能跑完全部检查项并输出 OK/FAIL，不抛 traceback、exit 0；
4. ``config set/get`` 点路径往返，缺失文件自动创建默认骨架；
5. ``config get`` 对 ``.env`` / token / secret 类 key 一律拒绝（exit 2，不打印值）；
6. ``skills list`` 同时列出用户目录与包内置技能；
7. ``serve`` 在「非回环 host 且无 token」时 exit 2（在 import uvicorn / bind 之前拒绝）。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dev_swarm import __version__, cli


@pytest.fixture()
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """每个用例一个隔离数据根；既不碰真实 %LOCALAPPDATA%，也不碰仓库 .tmp。"""

    target = tmp_path / "koven-home"
    monkeypatch.setenv("DEV_SWARM_HOME", str(target))
    return target


def test_status_without_state_reports_not_running(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = cli.main(["status"])

    captured = capsys.readouterr()
    assert code == 0
    assert "未运行" in captured.out
    assert "state.json" in captured.out
    assert not home.exists()  # status 只读，不应顺手创建数据目录


def test_status_without_state_json(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = cli.main(["status", "--json"])

    captured = capsys.readouterr()
    assert code == 0
    payload = json.loads(captured.out)
    assert payload["running"] is False
    assert payload["served_projects"] == [] and payload["active_runs"] == []
    assert payload["state_path"].endswith(str(Path("gateway") / "state.json"))


def test_status_reads_state_without_probing_when_no_port(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state_path = home / "gateway" / "state.json"
    state_path.parent.mkdir(parents=True)
    state_path.write_text(
        json.dumps(
            {
                "pid": 4321,
                "host": "127.0.0.1",
                "version": __version__,
                "active_runs": ["run-1"],
                "served_projects": ["E:/repo-a"],
            }
        ),
        encoding="utf-8",
    )

    code = cli.main(["status", "--json"])

    captured = capsys.readouterr()
    assert code == 0
    payload = json.loads(captured.out)
    assert payload["running"] is True
    assert payload["healthy"] is False
    assert payload["health"]["status"] == "skipped"
    assert payload["active_runs"] == ["run-1"]
    assert payload["served_projects"] == ["E:/repo-a"]


def test_status_never_prints_state_token(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    token = "deadbeef" * 8
    state_path = home / "gateway" / "state.json"
    state_path.parent.mkdir(parents=True)
    state_path.write_text(
        json.dumps({"pid": 1, "host": "127.0.0.1", "version": __version__, "token": token}),
        encoding="utf-8",
    )

    assert cli.main(["status", "--json"]) == 0

    captured = capsys.readouterr()
    assert token not in captured.out + captured.err
    assert "token" not in captured.out.lower()


def test_doctor_runs_all_checks_without_traceback(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = cli.main(["doctor"])

    captured = capsys.readouterr()
    assert code == 0
    text = captured.out + captured.err
    for label in ("数据目录可写", "内置配置文件", ".env 密钥文件", "ripgrep", "git", "端口"):
        assert label in text
    assert "[OK]" in text
    assert ("[OK]" in text) or ("[FAIL]" in text)
    assert "Traceback" not in text
    # 播种后应为 OK；若播种失败必须如实列出缺的文件名（两种都算如实，不许静默通过）。
    assert ("3 个内置 JSON 齐全" in text) or ("provider_presets.json" in text)


def test_doctor_json_shape(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = cli.main(["doctor", "--json"])

    captured = capsys.readouterr()
    assert code == 0
    payload = json.loads(captured.out)
    names = [row["name"] for row in payload["checks"]]
    assert names == ["数据目录可写", "内置配置文件", ".env 密钥文件", "ripgrep", "git", "端口"]
    assert all(row["status"] in {"OK", "FAIL"} for row in payload["checks"])


def test_config_set_get_roundtrip(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["config", "set", "model.default", "test-model-1"]) == 0
    assert cli.main(["config", "get", "model.default"]) == 0

    captured = capsys.readouterr()
    assert "test-model-1" in captured.out
    config_path = home / "config.yaml"
    assert config_path.is_file()
    assert "model:" in config_path.read_text(encoding="utf-8")


def test_config_get_creates_skeleton_for_missing_key(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = cli.main(["config", "get", "gateway.port"])

    captured = capsys.readouterr()
    assert code == 0
    assert "8765" in captured.out
    assert (home / "config.yaml").is_file()


def test_config_set_parses_yaml_scalars(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["config", "set", "gateway.port", "9001"]) == 0
    assert cli.main(["config", "get", "gateway.port"]) == 0
    assert "9001" in capsys.readouterr().out


def test_config_allows_non_secret_token_named_keys(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # ``max_tokens`` 含 token 字样但不是密钥，不能被误杀。
    assert cli.main(["config", "set", "model.max_tokens", "4096"]) == 0
    assert cli.main(["config", "get", "model.max_tokens"]) == 0
    assert "4096" in capsys.readouterr().out


@pytest.mark.parametrize("key", [".env", "env", "secrets.api_key", "model.token", "provider.api-key"])
def test_config_get_rejects_secret_keys(
    home: Path, capsys: pytest.CaptureFixture[str], key: str
) -> None:
    code = cli.main(["config", "get", key])

    captured = capsys.readouterr()
    assert code == 2
    assert "Traceback" not in captured.err
    assert "拒绝" in captured.err or "非法" in captured.err


def test_config_set_rejects_secret_keys(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = cli.main(["config", "set", "api_key", "sk-should-not-be-written"])

    captured = capsys.readouterr()
    assert code == 2
    assert "sk-should-not-be-written" not in captured.out + captured.err
    config_path = home / "config.yaml"
    if config_path.exists():
        assert "sk-should-not-be-written" not in config_path.read_text(encoding="utf-8")


def test_skills_list_includes_user_and_bundled(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    user_skill = home / "skills" / "my-local-skill"
    user_skill.mkdir(parents=True)
    (user_skill / "SKILL.md").write_text("---\nname: my-local-skill\n---\n", encoding="utf-8")

    code = cli.main(["skills", "list", "--json"])

    captured = capsys.readouterr()
    assert code == 0
    payload = json.loads(captured.out)
    rows = {row["name"]: row for row in payload["skills"]}
    assert rows["my-local-skill"]["source"] == "user"
    assert rows["my-local-skill"]["path"].endswith("my-local-skill")
    assert rows["dev_swarm"]["source"] == "bundled"


def test_skills_list_human_output(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (home / "skills" / "demo-skill").mkdir(parents=True)
    assert cli.main(["skills", "list"]) == 0
    out = capsys.readouterr().out
    assert "demo-skill" in out and "bundled" in out


def test_serve_rejects_non_loopback_without_token(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = cli.main(["serve", "--host", "0.0.0.0", "--port", "8765"])

    captured = capsys.readouterr()
    assert code == 2
    assert "token" in captured.err.lower() or "回环" in captured.err
    assert "Traceback" not in captured.err
    assert not (home / "gateway" / "state.json").exists()


def test_serve_rejects_bad_token_file(home: Path, capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    token_file = tmp_path / "token.txt"
    token_file.write_text("not-a-hex-token", encoding="utf-8")

    code = cli.main(["serve", "--host", "0.0.0.0", "--token-file", str(token_file)])

    captured = capsys.readouterr()
    assert code == 2
    assert "hex" in captured.err
    assert "not-a-hex-token" not in captured.err
