#!/usr/bin/env python3
"""P5-02 真实 LLM 闭环冒烟（architect 拆卡 → worker 改码 → 证据门禁 → merge queue）。

用法（Key 只从 .tmp/secrets/xiaomi.env 读，永不落日志）：

    python scripts/e2e_real_llm.py --model mimo-v2.6-flash

流程和额度纪律见下方 __doc__。
"""

from __future__ import annotations

import argparse
import json
import queue
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Mapping, Sequence

import httpx

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND = REPO_ROOT / "backend"
E2E_DOD_PYTHON = "E:/vscode/dev-swarm-desktop/backend/.venv/Scripts/python.exe"
#: DoD 用一次性断言，不跑 pytest：worktree 嵌在项目树内时 pytest 的 rootdir 发现
#: 会把上层仓库一起收集，实测 120s/600s 都跑不完（P5-02 真实闭环踩过）。
E2E_DOD_CMD = (
    f'"{E2E_DOD_PYTHON}" -c "from greet import greet; assert greet() == \'hello world\'; print(\'greet-ok\')"'
)
TMP_ROOT = REPO_ROOT / ".tmp" / "p5-02-real"
#: 临时 git 仓库必须放在项目树外：否则 pytest 的 rootdir 会向上发现
#: dev-swarm-desktop 的配置，把整个仓库收集进去（实测 120s/600s 都跑不完）。
E2E_REPO_ROOT = Path(os.environ.get("P5_02_REPO", "E:/ds-tmp/p5-02-repo"))
#: Sidecar 数据根：worktree 路径有 90 字符上限（WORKTREE_PATH_TOO_LONG），
#: 长的 worktree 检出目录放不下，所以数据根单独放在同盘的短目录（仍是 E 盘，不碰 C:）。
HOME_ROOT = Path(os.environ.get("P5_02_HOME", "E:/ds-tmp/p5-02-home"))
REQUEST_BUDGET = 12


__doc__ = """P5-02 真实 LLM 闭环冒烟。

流程（全部走**真实** Sidecar HTTP 接口，不 import 后端内部）：

1. 临时 git 仓库（``greet.py`` 返回 ``hello`` + ``tests/test_greet.py``）；
2. 起真 Sidecar（stdin 握手 → READY），``POST /providers`` 配 Provider
   （``openai`` 兼容协议 + 小米 MiMo base_url），``POST /projects`` 建项目，
   ``POST /projects/{id}/sessions`` 建 isolated_worktree 会话（真 git worktree）；
3. ``POST /sessions/{id}/turns`` 发极小目标 → Architect 真实拆卡（devswarm_init_run /
   lock_contract / dispatch_wave 全部是真实 tool-calling）；
4. 子成员真实改文件 → Evidence Gate 硬核验 → ``POST .../advance`` 启动 verifier →
   白纸验收重跑 DoD → ``advance`` 收口 Run；
5. 会话 worktree 提交后 ``POST /sessions/{id}/merges`` 走两级 Merge Queue 合入 main。

额度纪律：**总真实请求 ≤ 12**，每次 HTTP 调用都在 ``llm_requests`` 里留痕，
本脚本用只读连接逐步骤计数并打印 ``llm_requests=n/12``；超预算立即 abort，
不重试扩容。Key 只从 ``.tmp/secrets/xiaomi.env`` 读，永不落日志（只打掩码）。

``--mode mock`` 用本机 stdlib mock LLM 先把整条链路跑通（0 真实额度），
``--mode real`` 才打真实端点。
"""


class BudgetExceeded(RuntimeError):
    """超过真实请求预算：立刻停手，不为了跑通而扩容。"""


@dataclass
class Step:
    name: str
    elapsed_s: float
    note: str = ""


class Reporter:
    """控制台输出 + 结构化结果收集（末尾一段 JSON 便于机器校验）。"""

    def __init__(self) -> None:
        self.steps: list[Step] = []
        self.data: dict[str, Any] = {}

    def step(self, name: str, started: float, note: str = "") -> None:
        elapsed = time.perf_counter() - started
        self.steps.append(Step(name, elapsed, note))
        print(f"[step] {name} · {elapsed:.2f}s{(' · ' + note) if note else ''}", flush=True)

    def fail(self, message: str) -> "SystemExit":
        print(f"[FAIL] {message}", flush=True)
        return SystemExit(2)


def mask(secret: str) -> str:
    text = str(secret or "")
    if len(text) <= 10:
        return "***"
    return f"{text[:6]}***{text[-4:]}"


def read_secret_env(explicit: str = "") -> dict[str, str]:
    """从 ``.tmp/secrets/xiaomi.env`` 读 Key；找不到就如实报错（绝不猜）。"""

    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    env_path = os.environ.get("DEV_SWARM_SECRETS", "")
    if env_path:
        candidates.append(Path(env_path))
    candidates.append(REPO_ROOT / ".tmp" / "secrets" / "xiaomi.env")
    # worktree 场景：主仓的 .tmp 里也放了一份（gitignored，不进 worktree）
    try:
        common = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "--git-common-dir"],
            capture_output=True,
            text=True,
            timeout=20,
        ).stdout.strip()
        if common:
            main_root = Path(common).resolve().parent
            candidates.append(main_root / ".tmp" / "secrets" / "xiaomi.env")
    except Exception:  # noqa: BLE001 - 非 git 环境直接跳过
        pass

    for path in candidates:
        if path.is_file():
            values: dict[str, str] = {}
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                values[key.strip()] = value.strip().strip('"').strip("'")
            if values.get("XIAOMI_API_KEY"):
                values["_source"] = str(path)
                return values
    raise SystemExit(
        "FAIL: 找不到 XIAOMI_API_KEY（期望 %s/.tmp/secrets/xiaomi.env）" % REPO_ROOT
    )


class Budget:
    """客户端侧计数器：直接读 ``llm_requests``（网关每次 HTTP 尝试都写一行）。"""

    def __init__(self, db_path: Path, session_id: str, limit: int = REQUEST_BUDGET) -> None:
        self.db_path = Path(db_path)
        self.session_id = session_id
        self.limit = int(limit)

    def _connect(self) -> sqlite3.Connection | None:
        try:
            return sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True, timeout=5)
        except sqlite3.Error:
            return None

    def used(self) -> int:
        conn = self._connect()
        if conn is None:
            return 0
        try:
            row = conn.execute(
                "SELECT COUNT(*) FROM llm_requests WHERE session_id = ?", (self.session_id,)
            ).fetchone()
            return int(row[0]) if row else 0
        except sqlite3.Error:
            return 0
        finally:
            conn.close()

    def guard(self, label: str) -> int:
        used = self.used()
        print(f"[llm_requests] {label}: {used}/{self.limit}", flush=True)
        if used > self.limit:
            raise BudgetExceeded(f"{label} 已用 {used} 次真实请求，超过预算 {self.limit}，停止")
        return used

    def rows(self) -> list[dict[str, Any]]:
        conn = self._connect()
        if conn is None:
            return []
        try:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT provider, model, purpose, prompt_tokens, completion_tokens, latency_ms,"
                " error_code, attempt_no FROM llm_requests WHERE session_id = ? ORDER BY id",
                (self.session_id,),
            ).fetchall()
            return [dict(row) for row in rows]
        except sqlite3.Error:
            return []
        finally:
            conn.close()


class Sidecar:
    """真 Sidecar 子进程：stdin 握手 → READY 行（端口由内核分配）。"""

    def __init__(self, home: Path) -> None:
        self.home = Path(home)
        self.proc: subprocess.Popen[str] | None = None
        self.port = 0
        self.token = ""
        self._queue: "queue.Queue[str]" = queue.Queue()

    def start(self, timeout: float = 40.0) -> None:
        import queue  # noqa: F401 - 供类型注解使用

        self.home.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ)
        env["DEV_SWARM_HOME"] = str(self.home)
        env["PYTHONPATH"] = str(BACKEND) + os.pathsep + env.get("PYTHONPATH", "")
        env["PYTHONUTF8"] = "1"
        log_path = self.home / "sidecar.stderr.log"
        self._log = open(log_path, "w", encoding="utf-8", errors="replace")
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "dev_swarm.server_main"],
            cwd=str(BACKEND),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self._log,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )
        self.token = os.urandom(32).hex()

        def _pump() -> None:
            assert self.proc is not None and self.proc.stdout is not None
            for line in self.proc.stdout:
                self._queue.put(line)

        threading.Thread(target=_pump, name="sidecar-stdout", daemon=True).start()
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps({"token": self.token, "parent_pid": os.getpid()}) + "\n")
        self.proc.stdin.flush()

        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                line = self._queue.get(timeout=max(0.1, deadline - time.time()))
            except Exception:  # noqa: BLE001 - 超时
                break
            text = line.strip()
            if text.startswith("READY "):
                payload = json.loads(text[6:])
                self.port = int(payload["port"])
                return
            if text:
                print(f"[sidecar] {text}", flush=True)
        raise SystemExit(f"FAIL: sidecar 未在 {timeout}s 内 READY（stderr: {log_path}）")

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def stop(self, timeout: float = 15.0) -> int:
        proc = self.proc
        if proc is None:
            return 0
        try:
            if proc.stdin is not None:
                proc.stdin.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            code = proc.wait(timeout=5)
        try:
            self._log.close()
        except Exception:  # noqa: BLE001
            pass
        self.proc = None
        return int(code)


class MockLLM:
    """确定性 OpenAI 兼容 mock：按角色脚本推进，用于 0 额度预演整条链路。"""

    def __init__(self) -> None:
        self.calls = 0

    @staticmethod
    def _tool_calls(messages: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for message in messages:
            if str(message.get("role")) != "assistant":
                continue
            for call in message.get("tool_calls") or []:
                if isinstance(call, Mapping):
                    out.append(dict(call))
        return out

    @staticmethod
    def _tool_text(messages: Sequence[Mapping[str, Any]]) -> str:
        return "\n".join(
            str(message.get("content") or "")
            for message in messages
            if str(message.get("role")) == "tool"
        )

    def decide(self, messages: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        self.calls += 1
        system = " ".join(
            str(m.get("content") or "") for m in messages if str(m.get("role")) == "system"
        )
        names = [str(call.get("name") or "") for call in self._tool_calls(messages)]
        if "架构师" in system:
            return self._architect(messages, names)
        if "(verifier)" in system:
            return self._verifier(messages, names)
        return self._developer(messages, names)

    def _architect(self, messages, names) -> dict[str, Any]:
        if "devswarm_init_run" not in names:
            args = {
                "goal": "把 greet.py 的 greet() 返回值改成 hello world 并让 tests/test_greet.py 通过",
                "title": "greet hello world",
                "mode": "collab",
            }
            return self._call("devswarm_init_run", args)
        text = self._tool_text(messages)
        run_id = ""
        found = re.search(r'"run_id"\s*:\s*"([^"]+)"', text)
        if found:
            run_id = found.group(1)
        if "devswarm_lock_contract" not in names and run_id:
            args = {
                "run_id": run_id,
                "contract_md": f"## Contract - 只改 greet.py 与 tests/test_greet.py；DoD: {E2E_DOD_CMD}（只跑这一条，不要跑全仓库测试）",
                "cards": [
                    {
                        "role": "backend",
                        "title": "greet returns hello world",
                        "goal": "把 greet.py 的 greet() 返回值改成 hello world，并在 tests/test_greet.py 断言",
                        "ownership": ["greet.py", "tests/**"],
                    }
                ],
            }
            return self._call("devswarm_lock_contract", args)
        if "devswarm_dispatch_wave" not in names and run_id:
            return self._call("devswarm_dispatch_wave", {"run_id": run_id})
        return {"content": "已派发第 1 轮，等待子成员。（mock）"}

    def _developer(self, messages, names) -> dict[str, Any]:
        if "read_file" not in names:
            return self._call("read_file", {"path": "greet.py"})
        if "write_file" not in names:
            return {
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_write",
                        "name": "write_file",
                        "arguments": json.dumps(
                            {
                                "path": "greet.py",
                                "content": (
                                    "def greet():\n"
                                    '    """Return the greeting used by the app."""\n'
                                    '    return "hello world"\n'
                                ),
                            }
                        ),
                    },
                    {
                        "id": "call_test",
                        "name": "run_command",
                        "arguments": json.dumps({"command": E2E_DOD_CMD}),
                    },
                ],
            }
        if "devswarm_submit_card_result" not in names:
            evidence = sorted(set(re.findall(r"ev-[0-9a-zA-Z]{4,}", self._tool_text(messages))))
            return self._call(
                "devswarm_submit_card_result",
                {
                    "status": "done",
                    "summary": "greet() 已返回 hello world；DoD 断言通过。",
                    "evidence_ids": evidence[:4],
                },
            )
        return {"content": "开发完成：greet() 返回 hello world，测试通过。（mock）"}

    def _verifier(self, messages, names) -> dict[str, Any]:
        if "run_command" not in names:
            return self._call("run_command", {"command": E2E_DOD_CMD})
        if "devswarm_submit_card_result" not in names:
            evidence = sorted(set(re.findall(r"ev-[0-9a-zA-Z]{4,}", self._tool_text(messages))))
            return self._call(
                "devswarm_submit_card_result",
                {
                    "status": "done",
                    "summary": "白纸重跑 DoD 断言通过。",
                    "evidence_ids": evidence[:4],
                },
            )
        return {"content": "APPROVE"}

    @staticmethod
    def _call(name: str, args: Mapping[str, Any]) -> dict[str, Any]:
        return {
            "content": "",
            "tool_calls": [
                {"id": f"call_{name}", "name": name, "arguments": json.dumps(args, ensure_ascii=False)}
            ],
        }


def git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=Dev Swarm E2E", "-c", "user.email=e2e@dev-swarm.local", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    if done.returncode != 0:
        raise SystemExit(f"FAIL: git {' '.join(args)} -> {done.returncode}\n{done.stderr}")
    return done.stdout.strip()


def prepare_repo(root: Path) -> Path:
    """临时 git 仓库：greet.py 返回 hello + 一个期望 hello world 的测试（TDD 红）。"""

    NL = chr(10)
    if root.exists():
        shutil.rmtree(root, ignore_errors=True)
    (root / "tests").mkdir(parents=True)
    (root / "pytest.ini").write_text(chr(91)+"pytest"+chr(93)+chr(10), encoding="utf-8")
    # 阻断 rootdir 向上发现：临时仓库必须自带 ini
    (root / "greet.py").write_text(
        NL.join(["def greet():", '    return "hello"', ""]), encoding="utf-8"
    )
    (root / "tests" / "test_greet.py").write_text(
        NL.join(
            [
                "from greet import greet",
                "",
                "",
                "def test_greet():",
                '    assert greet() == "hello world"',
                "",
            ]
        ),
        encoding="utf-8",
    )
    git(root, "init", "-q", "--initial-branch=main")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "init: greet returns hello (test expects hello world)")
    return root


def maybe_poll(fn, *, timeout: float, interval: float = 1.5, label: str = "") -> Any:
    deadline = time.time() + timeout
    last: Any = None
    while time.time() < deadline:
        last = fn()
        if last:
            return last
        time.sleep(interval)
    raise SystemExit(f"FAIL: 等待超时（{label}，{timeout}s）")


def snapshot(client: httpx.Client, session_id: str) -> dict[str, Any]:
    response = client.get(f"/api/v1/sessions/{session_id}/snapshot")
    response.raise_for_status()
    return response.json()


def cards_of(snap: Mapping[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for run in snap.get("runs") or []:
        for wave in run.get("waves") or []:
            out.extend(wave.get("cards") or [])
    return out


def find_card(snap: Mapping[str, Any], *, role: str = "", worker_role: str = "") -> dict[str, Any] | None:
    for card in cards_of(snap):
        if role and str(card.get("role")) != role:
            continue
        if worker_role == "verifier" and not str(card.get("verifier_subagent_id") or ""):
            continue
        if worker_role == "developer" and not str(card.get("subagent_id") or ""):
            continue
        return card
    return None


def run_of(snap: Mapping[str, Any]) -> dict[str, Any]:
    runs = snap.get("runs") or []
    if not runs:
        return {}
    return runs[0]


def setup_project(client: httpx.Client, repo: Path, provider: Mapping[str, Any]) -> tuple[str, str]:
    """配 Provider → 建项目 → 建 isolated_worktree 会话（真 worktree + 分支）。"""

    payload = dict(provider)
    response = client.post("/api/v1/providers", json=payload)
    if response.status_code == 409:
        # 幂等：同一 provider id 已存在时复用（复跑常见）。
        pass
    elif response.status_code not in (200, 201):
        raise SystemExit(f"FAIL: providers -> {response.status_code} {response.text}")
    response = client.post("/api/v1/projects", json={"root_path": str(repo)})
    if response.status_code == 409 and "PROJECT_EXISTS" in response.text:
        # 复跑友好：同一路径已注册时直接复用，不把「已有项目」当成失败。
        items = client.get("/api/v1/projects").json()
        wanted = str(repo).lower()
        project = next(
            (item for item in items if str(item.get("root_path", "")).lower() == wanted),
            None,
        )
        if project is None:
            raise SystemExit(f"FAIL: projects 409 但列表里找不到 {repo}")
    elif response.status_code not in (200, 201):
        raise SystemExit(f"FAIL: projects -> {response.status_code} {response.text}")
    else:
        project = response.json()
    response = client.post(
        f"/api/v1/projects/{project['id']}/sessions",
        json={"title": "p5-02 real llm", "workspace_mode": "isolated_worktree", "base_branch": "main"},
    )
    if response.status_code not in (200, 201):
        raise SystemExit(f"FAIL: sessions -> {response.status_code} {response.text}")
    session = response.json()
    return str(project["id"]), str(session["id"])


GOAL = chr(10).join(
    [
        "目标：把 greet.py 里 greet() 的返回值从 hello 改成 hello world，并让 tests/test_greet.py 通过。",
        "严格按顺序调用工具（不要写代码、不要跑命令）：",
        "1) devswarm_init_run(goal=同上, mode='collab')；",
        "2) devswarm_lock_contract(run_id, contract_md='## Contract - 只改 greet.py 与 tests/test_greet.py；"
        f"DoD: {E2E_DOD_CMD}', cards=[{{role:'backend', title:'greet returns hello world', "
        "goal:'把 greet() 返回值改成 hello world 并只跑 contract 里那条 DoD 命令', "
        "ownership:['greet.py','tests/**']}])；",
        "3) devswarm_dispatch_wave(run_id)；",
        "4) 用一句话回复：已派发第 1 轮，等待子成员。",
        "硬约束：contract_md 里的 DoD 必须逐字使用上面给出的那条命令，禁止改写成 pytest 或其它形式。",
    ]
)



def flow(
    client: httpx.Client,
    reporter: Reporter,
    budget: Budget,
    session_id: str,
    repo: Path,
) -> dict[str, Any]:
    worktree = str(client.get(f"/api/v1/sessions/{session_id}").json().get("worktree_path") or "")
    if not worktree or not Path(worktree).is_dir():
        raise SystemExit(f"FAIL: 会话没有可用 worktree（{worktree!r}）")

    budget.guard("start")
    started = time.perf_counter()
    response = client.post(f"/api/v1/sessions/{session_id}/turns", json={"content": GOAL})
    if response.status_code != 200:
        raise SystemExit(f"FAIL: turns -> {response.status_code} {response.text[:1200]}")
    turn = response.json()
    run_id = str(turn.get("run_id") or "")
    reporter.step("1. architect turn", started, f"ok={turn['ok']} rounds={turn['rounds']} run={run_id}")
    print(f"[turn] blocked={turn['blocked']} reason={turn['reason']!r}", flush=True)
    print(f"[turn] final_text={turn['final_text'][:300]!r}", flush=True)
    print(f"[turn] tool_calls={turn['tool_calls']}", flush=True)
    if not turn["ok"] or not run_id:
        raise SystemExit("FAIL: Architect 本轮未成功拆卡（不伪造成功）")
    budget.guard("after architect")

    started = time.perf_counter()

    def developer_settled() -> dict[str, Any] | None:
        snap = snapshot(client, session_id)
        card = find_card(snap, worker_role="developer")
        if card and str(card.get("status")) in {"review", "blocked", "interrupted"}:
            return card
        return None

    card = maybe_poll(developer_settled, timeout=900, label="developer card")
    reporter.step(
        "2. worker 改码 + 证据门禁", started, f"card={card['id']} status={card['status']}"
    )
    print(f"[card] {json.dumps({k: card.get(k) for k in ('title','status','summary','blocked_reason')}, ensure_ascii=False)}", flush=True)
    if str(card.get("status")) != "review" and str(card.get("status")) != "done":
        raise SystemExit(f"FAIL: 开发卡未通过（status={card.get('status')} reason={card.get('blocked_reason')!r}）")
    budget.guard("after developer")

    status_text = git(Path(worktree), "status", "--porcelain")
    diff_stat = git(Path(worktree), "diff", "--stat")
    print(f"[git] worktree({worktree}) status:\n{status_text}", flush=True)
    print(f"[git] diff --stat:\n{diff_stat}", flush=True)
    if not diff_stat.strip():
        raise SystemExit("FAIL: 工作区没有真实改动（git diff 为空）")
    return {"run_id": run_id, "card": card, "worktree": worktree, "diff_stat": diff_stat}


def advance_and_verify(client: httpx.Client, reporter: Reporter, budget: Budget, session_id: str, run_id: str) -> dict[str, Any]:
    started = time.perf_counter()
    response = client.post(f"/api/v1/sessions/{session_id}/runs/{run_id}/advance")
    if response.status_code != 200:
        raise SystemExit(f"FAIL: advance -> {response.status_code} {response.text[:800]}")
    first = response.json()
    reporter.step("3. advance -> verifier", started, f"launched={first['launched_verifiers']}")
    print(f"[advance] {json.dumps(first, ensure_ascii=False)[:800]}", flush=True)
    budget.guard("after advance#1")
    if not first["launched_verifiers"]:
        raise SystemExit(f"FAIL: advance 没有启动 verifier（cards={first['cards']}）")

    started = time.perf_counter()

    def verifier_settled() -> dict[str, Any] | None:
        snap = snapshot(client, session_id)
        card = find_card(snap, worker_role="verifier")
        if card and str(card.get("status")) in {"done", "blocked", "interrupted", "develop"}:
            return card
        return None

    card = maybe_poll(verifier_settled, timeout=900, label="verifier card")
    reporter.step("4. verifier 白纸验收", started, f"card={card['id']} status={card['status']}")
    if str(card.get("status")) != "done":
        raise SystemExit(f"FAIL: verifier 未通过（status={card.get('status')} reason={card.get('blocked_reason')!r}）")
    budget.guard("after verifier")

    started = time.perf_counter()
    response = client.post(f"/api/v1/sessions/{session_id}/runs/{run_id}/advance")
    if response.status_code != 200:
        raise SystemExit(f"FAIL: advance#2 -> {response.status_code} {response.text[:800]}")
    second = response.json()
    deadline = time.time() + 30
    while second.get("phase") != "completed" and time.time() < deadline:
        time.sleep(0.5)
        second = client.post(f"/api/v1/sessions/{session_id}/runs/{run_id}/advance").json()
    reporter.step("5. advance -> 收口 Run", started, f"phase={second['phase']}")
    print(f"[advance#2] {json.dumps(second, ensure_ascii=False)[:800]}", flush=True)
    if second["phase"] != "completed":
        raise SystemExit(f"FAIL: Run 未收口（phase={second['phase']}）")
    return {"cards": second["cards"]}


def merge_to_base(client: httpx.Client, reporter: Reporter, repo: Path, session_id: str, run_id: str) -> dict[str, Any]:
    worktree = Path(client.get(f"/api/v1/sessions/{session_id}").json()["worktree_path"])
    git(worktree, "add", "-A")
    git(worktree, "commit", "-q", "-m", "feat: greet returns hello world (e2e)")
    started = time.perf_counter()
    response = client.post(
        f"/api/v1/sessions/{session_id}/merges",
        json={"merge_level": "session_to_base", "run_id": run_id},
    )
    if response.status_code != 200:
        raise SystemExit(f"FAIL: merges -> {response.status_code} {response.text[:1200]}")
    record = response.json()
    reporter.step("6. merge queue", started, f"status={record.get('status')} id={record.get('id')}")
    print(f"[merge] {json.dumps({k: record.get(k) for k in ('id','status','detail','merged_commit_sha','changed_files')}, ensure_ascii=False)}", flush=True)
    if record.get("status") != "merged":
        raise SystemExit(f"FAIL: 合并未完成（status={record.get('status')} detail={record.get('detail')!r}）")
    head = git(repo, "show", "main:greet.py")
    print(f"[git] main:greet.py ->\n{head}", flush=True)
    if "hello world" not in head:
        raise SystemExit("FAIL: main 分支上没有 hello world（合并未真正落地）")
    return record


def evidence_count(db_path: Path, session_id: str) -> int:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5)
    try:
        row = conn.execute(
            "SELECT COUNT(*) FROM evidence_records WHERE session_id = ?", (session_id,)
        ).fetchone()
        return int(row[0]) if row else 0
    finally:
        conn.close()


def start_mock_llm() -> tuple[subprocess.Popen[str], str]:
    """起 apps/desktop/e2e/fixtures/mock_llm_server.py，返回 (进程, base_url)。"""

    fixture = REPO_ROOT / "apps" / "desktop" / "e2e" / "fixtures" / "mock_llm_server.py"
    if not fixture.is_file():
        raise SystemExit(f"FAIL: mock fixture 不存在：{fixture}")
    proc = subprocess.Popen(
        [sys.executable, str(fixture), "--host", "127.0.0.1", "--port", "0"],
        stdout=subprocess.PIPE,
        stderr=None,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=dict(os.environ, PYTHONUTF8="1"),
    )
    assert proc.stdout is not None
    deadline = time.time() + 20
    while time.time() < deadline:
        line = proc.stdout.readline()
        if not line:
            break
        text = line.strip()
        if text.startswith("MOCK_LLM_READY "):
            payload = json.loads(text[len("MOCK_LLM_READY ") :])
            return proc, f"http://127.0.0.1:{int(payload['port'])}/v1"
    proc.kill()
    raise SystemExit("FAIL: mock LLM 未在 20s 内 READY")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="P5-02 真实 LLM 闭环冒烟")
    parser.add_argument("--model", default="", help="默认取 xiaomi.env 的 XIAOMI_MODEL")
    parser.add_argument(
        "--mode",
        choices=("real", "mock"),
        default="real",
        help="real=真实端点；mock=本机确定性 mock LLM（0 真实额度）",
    )
    parser.add_argument("--budget", type=int, default=REQUEST_BUDGET)
    parser.add_argument("--secrets", default="", help="xiaomi.env 路径（默认 .tmp/secrets/xiaomi.env）")
    parser.add_argument("--keep", action="store_true", help="失败时不关闭 sidecar（排障用）")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="只验证 sidecar/provider/project/session 装配，不发任何 LLM 请求",
    )
    args = parser.parse_args(argv)

    reporter = Reporter()
    if args.mode == "mock":
        # 0 真实额度：不读任何密钥文件，Provider 指向本机 mock。
        key = "sk-mock"
        base_url = ""
        model = args.model or "devswarm-mock"
        print(f"[secret] key={mask(key)} source=mock-local", flush=True)
    else:
        secrets = read_secret_env(args.secrets)
        key = secrets["XIAOMI_API_KEY"]
        base_url = secrets.get("XIAOMI_BASE_URL") or "https://api.xiaomimimo.com/v1"
        model = args.model or secrets.get("XIAOMI_MODEL") or "mimo-v2.6-flash"
        print(f"[secret] key={mask(key)} source={secrets['_source']}", flush=True)
    print(f"[provider] base_url={base_url or '(mock)'} model={model} budget={args.budget}", flush=True)

    home = HOME_ROOT
    repo = E2E_REPO_ROOT
    if home.exists():
        shutil.rmtree(home, ignore_errors=True)
    home.mkdir(parents=True, exist_ok=True)
    prepare_repo(repo)

    sidecar = Sidecar(home)
    mock_proc: subprocess.Popen[str] | None = None
    exit_code = 0
    try:
        if args.mode == "mock":
            # 让 run_command 的 `python` 命中当前 venv（里面的 pytest 才是 DoD 依赖）；
            # cmd.exe 在本机 GUI/无控制台环境下比 Store 版 pwsh 稳定，避免假 timeout。
            os.environ["PATH"] = str(Path(sys.executable).parent) + os.pathsep + os.environ.get("PATH", "")
            os.environ["DEVSWARM_SHELL"] = "cmd"
            mock_proc, base_url = start_mock_llm()
            print(f"[mock] base_url={base_url} pid={mock_proc.pid}", flush=True)
            budget_limit = 10_000
        else:
            budget_limit = args.budget
        started = time.perf_counter()
        sidecar.start()
        reporter.step("0. sidecar READY", started, f"port={sidecar.port} pid={sidecar.proc.pid}")
        client = httpx.Client(
            base_url=sidecar.base_url,
            headers={"Authorization": f"Bearer {sidecar.token}"},
            timeout=600.0,
            # 本机回环绝不走代理：本机 HTTP_PROXY 指向 mihomo，
            # 代理会以 502 Bad Gateway 回应 127.0.0.1 的请求（实测踩过）。
            trust_env=False,
        )
        health = client.get("/api/v1/health")
        if health.status_code != 200:
            raise SystemExit(f"FAIL: health -> {health.status_code} {health.text}")
        provider = {
            "id": "mock" if args.mode == "mock" else "xiaomi",
            "name": "Mock LLM" if args.mode == "mock" else "Xiaomi MiMo",
            "type": "openai",
            "base_url": base_url,
            "default_model": model,
            "models": [model],
            "enabled": True,
            "timeout_s": 120.0,
            "api_key": key,
        }
        started = time.perf_counter()
        project_id, session_id = setup_project(client, repo, provider)
        reporter.step("0b. provider/project/session", started, f"session={session_id}")

        if args.dry_run:
            used = Budget(home / "db" / "swarm.db", session_id, limit=budget_limit).used()
            print(f"[dry-run] setup ok, llm_requests={used}/{budget_limit}", flush=True)
            reporter.data = {"session_id": session_id, "project_id": project_id, "llm_requests": used}
            return 0
        budget = Budget(home / "db" / "swarm.db", session_id, limit=budget_limit)
        report = flow(client, reporter, budget, session_id, repo)
        verified = advance_and_verify(client, reporter, budget, session_id, report["run_id"])
        merged = merge_to_base(client, reporter, repo, session_id, report["run_id"])

        evidence = evidence_count(home / "db" / "swarm.db", session_id)
        cards = verified["cards"]
        used = budget.used()
        rows = budget.rows()
        tokens = {
            "prompt": sum(int(row.get("prompt_tokens") or 0) for row in rows),
            "completion": sum(int(row.get("completion_tokens") or 0) for row in rows),
        }
        print(f"[evidence] evidence_records={evidence}", flush=True)
        print(f"[cards] {json.dumps(cards, ensure_ascii=False)}", flush=True)
        if evidence <= 0:
            raise SystemExit("FAIL: 没有任何 evidence_records（证据门禁不可能通过）")
        if not all(card["status"] == "done" for card in cards):
            raise SystemExit(f"FAIL: 仍有卡片不是 done：{cards}")
        print(f"[llm_requests] FINAL {used}/{budget_limit}", flush=True)
        print(f"[tokens] {json.dumps(tokens)}", flush=True)
        reporter.data = {
            "session_id": session_id,
            "run_id": report["run_id"],
            "cards": cards,
            "llm_requests": used,
            "budget": budget_limit,
            "tokens": tokens,
            "merge_status": merged.get("status"),
            "merged_commit": merged.get("merged_commit_sha"),
            "evidence_records": evidence,
            "diff_stat": report["diff_stat"],
            "steps": [{"name": s.name, "seconds": round(s.elapsed_s, 2)} for s in reporter.steps],
        }
    except BudgetExceeded as exc:
        print(f"[FAIL] {exc}", flush=True)
        exit_code = 3
    except SystemExit as exc:
        print(f"[FAIL] {exc}", flush=True)
        exit_code = 2
    finally:
        if mock_proc is not None:
            mock_proc.kill()
            mock_proc.wait(timeout=10)
        if exit_code == 0 or not args.keep:
            code = sidecar.stop()
            print(f"[sidecar] exit={code}", flush=True)
    print("RESULT_JSON " + json.dumps(reporter.data, ensure_ascii=False), flush=True)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
