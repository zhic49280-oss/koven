"""P4-02 验收：Swarm 专属 Skills 管理器与按角色/阶段路由。

覆盖（全部为真实磁盘行为，不 mock 被测函数、无 skip/xfail）：

1. frontmatter 最小解析器：合法（标量 / 内联列表 / 块列表 / 引号）与非法
   （缺失围栏、未闭合、缺 name、未知角色）都给出结构化错误；
2. 角色过滤、阶段过滤、禁用不注入；
3. 预算截断：``len(content) <= budget``、按章节边界切、``` 代码块整体保留/整体丢弃；
4. 路由优先级：角色 > 阶段 > 全局（实际命中顺序）；
5. 字数统计与预算核算一致（``used_chars == len(content)``，逐条 ``chars`` 求和 + 分隔符）；
6. ``GET /api/v1/skills``、``POST .../enable|disable``、``GET .../route`` 的 HTTP 语义；
7. 空技能目录、``LICENSE_NOTICES.md`` 归属、内置只读技能可见性。

所有落盘只在仓库 ``.tmp/skills-home``（``DEV_SWARM_HOME`` 注入），teardown 全删。
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from dev_swarm.api.app import create_app
from dev_swarm.core.skills_manager import (
    SKILLS_CONFIG_FILENAME,
    TIER_GLOBAL,
    TIER_ROLE,
    TIER_STAGE,
    TRUNCATION_MARKER,
    SkillError,
    SkillsManager,
    parse_frontmatter,
    truncate_to_budget,
)
from dev_swarm.runtime import handshake
from dev_swarm.storage.paths import AppPaths

REPO_ROOT = Path(__file__).resolve().parents[2]
TMP_ROOT = REPO_ROOT / ".tmp"
FIXTURE_HOME = TMP_ROOT / "skills-home"

TOKEN = "p402" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}


# ---------------------------------------------------------------------------
# 夹具与工具
# ---------------------------------------------------------------------------


@pytest.fixture()
def home(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """隔离数据根到仓库 ``.tmp/skills-home``。"""
    shutil.rmtree(FIXTURE_HOME, ignore_errors=True)
    FIXTURE_HOME.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DEV_SWARM_HOME", str(FIXTURE_HOME))
    yield FIXTURE_HOME
    shutil.rmtree(FIXTURE_HOME, ignore_errors=True)


def _manager(home: Path) -> SkillsManager:
    return SkillsManager(AppPaths(home))


def _write_skill(
    home: Path,
    skill_id: str,
    *,
    name: str = "Skill",
    description: str = "desc",
    body: str = "## Body\n\nhello",
    roles: list[str] | None = None,
    stages: list[str] | None = None,
) -> Path:
    skill_dir = home / "skills" / skill_id
    skill_dir.mkdir(parents=True, exist_ok=True)
    lines = ["---", f"name: {name}", f"description: {description}"]
    if roles is not None:
        lines.append("roles:")
        lines.extend(f"  - {role}" for role in roles)
    if stages is not None:
        lines.append("stages:")
        lines.extend(f"  - {stage}" for stage in stages)
    lines.append("---")
    target = skill_dir / "SKILL.md"
    target.write_text("\n".join(lines) + "\n\n" + body + "\n", encoding="utf-8")
    return target


def _by_id(items: list[dict], skill_id: str) -> dict:
    return next(item for item in items if item["id"] == skill_id)


def _fence_state(text: str) -> tuple[bool, list[str]]:
    """返回 (是否仍处于未闭合围栏, 所有围栏行)；用于断言代码块未被切开。"""
    inside = False
    fence_lines: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            fence_lines.append(stripped)
            inside = not inside
    return inside, fence_lines


# ---------------------------------------------------------------------------
# 1. frontmatter 解析
# ---------------------------------------------------------------------------


def test_valid_frontmatter_parsed_with_chars(home: Path) -> None:
    body = "## Overview\n\nDo the thing carefully.\n\n## Steps\n\n1. one\n2. two"
    _write_skill(
        home,
        "frontend-polish",
        name="frontend-polish",
        description="UI polish rules",
        body=body,
        roles=["frontend"],
        stages=["develop"],
    )

    listed = _manager(home).list_skills(include_builtin=False)
    assert len(listed) == 1
    item = listed[0]
    assert item["name"] == "frontend-polish"
    assert item["description"] == "UI polish rules"
    assert item["roles"] == ["frontend"]
    assert item["stages"] == ["develop"]
    assert item["valid"] is True and item["error"] is None
    assert item["chars"] == len(body)
    assert item["enabled"] is True

    loaded = _manager(home).load("frontend-polish")
    assert loaded["body"] == body
    assert loaded["chars"] == len(loaded["body"])


def test_block_list_inline_list_and_quotes(home: Path) -> None:
    (home / "skills" / "a").mkdir(parents=True)
    (home / "skills" / "a" / "SKILL.md").write_text(
        "---\n"
        "name: 'quoted-name'\n"
        'description: "has: colon, and comma"\n'
        "roles: [frontend, verifier]\n"
        "stages:\n"
        "  - debug\n"
        "  - fix\n"
        "---\n\nbody-a\n",
        encoding="utf-8",
    )

    meta = parse_frontmatter(
        "name: 'quoted-name'\n"
        'description: "has: colon, and comma"\n'
        "roles: [frontend, verifier]\n"
        "stages:\n"
        "  - debug\n"
        "  - fix\n"
    )
    assert meta["name"] == "quoted-name"
    assert meta["description"] == "has: colon, and comma"
    assert meta["roles"] == ["frontend", "verifier"]
    assert meta["stages"] == ["debug", "fix"]

    item = _manager(home).list_skills(include_builtin=False)[0]
    assert item["roles"] == ["frontend", "verifier"]
    assert item["stages"] == ["debug", "fix"]


@pytest.mark.parametrize(
    ("content", "expected_code"),
    [
        ("# no frontmatter\n\nbody", "MISSING_FRONTMATTER"),
        ("---\nname: broken\n\nbody", "UNCLOSED_FRONTMATTER"),
        ("---\ndescription: no name\n---\n\nbody", "MISSING_NAME"),
        ("---\nname: x\nroles: [frontend, wizard]\n---\n\nbody", "INVALID_ROLES"),
    ],
)
def test_invalid_frontmatter_is_structured_error(
    home: Path, content: str, expected_code: str
) -> None:
    skill_dir = home / "skills" / "broken"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(content, encoding="utf-8")

    listed = _manager(home).list_skills(include_builtin=False)
    assert len(listed) == 1
    assert listed[0]["valid"] is False
    assert listed[0]["error"]["code"] == expected_code
    assert listed[0]["error"]["message"]
    assert listed[0]["chars"] == 0

    with pytest.raises(SkillError) as excinfo:
        _manager(home).load("broken")
    assert excinfo.value.code == expected_code
    assert excinfo.value.to_detail()["code"] == expected_code


# ---------------------------------------------------------------------------
# 2. 角色 / 阶段过滤
# ---------------------------------------------------------------------------


def test_role_filter_only_returns_role_and_global(home: Path) -> None:
    _write_skill(home, "fe", roles=["frontend"])
    _write_skill(home, "be", roles=["backend"])
    _write_skill(home, "all", roles=None)

    frontend = {item["id"] for item in _manager(home).list_skills(role="frontend", include_builtin=False)}
    backend = {item["id"] for item in _manager(home).list_skills(role="backend", include_builtin=False)}
    assert frontend == {"fe", "all"}
    assert backend == {"be", "all"}
    assert "be" not in frontend


def test_stage_filter_excludes_other_stages(home: Path) -> None:
    _write_skill(home, "debugger", stages=["debug", "rejection"])
    _write_skill(home, "always", stages=None)

    develop = {item["id"] for item in _manager(home).list_skills(stage="develop", include_builtin=False)}
    debug = {item["id"] for item in _manager(home).list_skills(stage="debug", include_builtin=False)}
    assert develop == {"always"}
    assert debug == {"debugger", "always"}


# ---------------------------------------------------------------------------
# 3. 预算截断：不切代码块
# ---------------------------------------------------------------------------

CODE_BODY = "\n\n".join(
    [
        "# Working notes\n\nShort preamble that must be kept first.",
        "## Section A\n\nA paragraph before the first fence.\n\n```python\nprint('KEEP_ME')\nprint('second line')\n```",
        "## Section B\n\nB paragraph.\n\n```python\ndef omitted():\n    return 'OMIT_ME'\n```",
        "## Section C\n\n" + "tail text " * 20,
    ]
)


def test_truncate_respects_budget_and_never_splits_code_block() -> None:
    # 预算故意只够 Section A 结束，Section B 的代码块整块放不下。
    keep = CODE_BODY.split("\n\n## Section B")[0]
    budget = len(keep) + len(TRUNCATION_MARKER) + 5

    clipped, truncated = truncate_to_budget(CODE_BODY, budget)

    assert truncated is True
    assert len(clipped) <= budget
    assert clipped.endswith(TRUNCATION_MARKER)
    assert "KEEP_ME" in clipped
    assert "OMIT_ME" not in clipped
    inside_fence, fences = _fence_state(clipped)
    assert inside_fence is False, f"代码块被切断：{fences}"
    assert len(fences) % 2 == 0
    # 截断内容去掉标记后，是原文按完整行构成的真前缀（没有半行）。
    body = clipped[: -len(TRUNCATION_MARKER)]
    assert CODE_BODY.startswith(body)


def test_truncate_returns_original_when_within_budget() -> None:
    text = CODE_BODY
    clipped, truncated = truncate_to_budget(text, len(text))
    assert clipped == text
    assert truncated is False

    empty, was_truncated = truncate_to_budget(text, 0)
    assert empty == ""
    assert was_truncated is True


def test_route_truncation_keeps_budget_and_code_fence(home: Path) -> None:
    _write_skill(home, "long-skill", body=CODE_BODY, roles=["frontend"])
    manager = _manager(home)
    budget = len(CODE_BODY) // 2

    result = manager.route("frontend", "develop", budget, include_builtin=False)

    assert result["used_chars"] == len(result["content"])
    assert result["used_chars"] <= budget
    assert result["skills"][0]["truncated"] is True
    assert result["skills"][0]["chars"] == len(result["content"])
    inside_fence, fences = _fence_state(result["content"])
    assert inside_fence is False
    assert len(fences) % 2 == 0


# ---------------------------------------------------------------------------
# 4. 路由优先级：角色 > 阶段 > 全局
# ---------------------------------------------------------------------------


def test_route_priority_role_then_stage_then_global(home: Path) -> None:
    body = "## Rule\n\n" + "x" * 60
    _write_skill(home, "role-skill", name="role", body=body, roles=["frontend"])
    _write_skill(home, "stage-skill", name="stage", body=body, stages=["develop"])
    _write_skill(home, "global-skill", name="global", body=body)
    manager = _manager(home)

    # 只够第一个：必须命中角色级。
    one = manager.route("frontend", "develop", 170, include_builtin=False)
    assert [item["id"] for item in one["skills"]] == ["role-skill"]
    assert one["skills"][0]["tier"] == TIER_ROLE
    assert {item["id"] for item in one["skipped"]} >= {"stage-skill", "global-skill"}

    # 三种都能容纳：顺序必须是 role → stage → global。
    order = manager.route("frontend", "develop", 1000, include_builtin=False)
    assert [item["id"] for item in order["skills"]] == [
        "role-skill",
        "stage-skill",
        "global-skill",
    ]
    assert [item["tier"] for item in order["skills"]] == [TIER_ROLE, TIER_STAGE, TIER_GLOBAL]
    assert order["used_chars"] == len(order["content"])
    assert order["used_chars"] <= 1000
    assert order["used_chars"] == sum(item["chars"] for item in order["skills"]) + 2 * 2


def test_route_stage_beats_global_when_no_role_skill(home: Path) -> None:
    body = "## Rule\n\n" + "y" * 40
    _write_skill(home, "stage-only", body=body, stages=["rejection"])
    _write_skill(home, "global", body=body)
    _write_skill(home, "other-role", body=body, roles=["backend"])

    result = _manager(home).route("frontend", "rejection", 400, include_builtin=False)
    assert [item["id"] for item in result["skills"]] == ["stage-only", "global"]
    assert [item["tier"] for item in result["skills"]] == [TIER_STAGE, TIER_GLOBAL]


def test_role_skill_limited_to_other_stage_is_skipped(home: Path) -> None:
    _write_skill(home, "debug-only", body="## D\n\nz", roles=["frontend"], stages=["debug"])
    result = _manager(home).route("frontend", "develop", 2000, include_builtin=False)
    assert result["content"] == ""
    assert result["used_chars"] == 0
    assert {"id": "debug-only", "reason": "stage_mismatch"} in result["skipped"]


# ---------------------------------------------------------------------------
# 5. 启用状态
# ---------------------------------------------------------------------------


def test_disabled_skill_not_injected_and_state_persisted(home: Path) -> None:
    _write_skill(home, "toggle", body="## T\n\nshould not appear when disabled", roles=["frontend"])
    manager = _manager(home)

    assert manager.route("frontend", "develop", 4000, include_builtin=False)["content"] != ""
    info = manager.set_enabled("toggle", False)
    assert info["enabled"] is False

    config_path = home / "config" / SKILLS_CONFIG_FILENAME
    assert json.loads(config_path.read_text(encoding="utf-8"))["disabled"] == ["toggle"]

    listed = _manager(home).list_skills(include_builtin=False)[0]
    assert listed["enabled"] is False
    routed = _manager(home).route("frontend", "develop", 4000, include_builtin=False)
    assert routed["content"] == ""
    assert {"id": "toggle", "reason": "disabled"} in routed["skipped"]

    _manager(home).set_enabled("toggle", True)
    assert json.loads(config_path.read_text(encoding="utf-8"))["disabled"] == []
    assert _manager(home).route("frontend", "develop", 4000, include_builtin=False)["content"] != ""


def test_unknown_skill_enable_raises_structured_404(home: Path) -> None:
    with pytest.raises(SkillError) as excinfo:
        _manager(home).set_enabled("ghost", True)
    assert excinfo.value.code == "SKILL_NOT_FOUND"
    assert excinfo.value.status_code == 404


# ---------------------------------------------------------------------------
# 6. 内置技能 / 许可证 / 空目录
# ---------------------------------------------------------------------------


def test_builtin_skills_listed_with_role_and_license(home: Path) -> None:
    manager = _manager(home)
    builtin = [item for item in manager.list_skills(include_builtin=True) if item["source"] == "builtin"]
    ids = {item["id"] for item in builtin}
    assert "builtin/frontend/frontend-design" in ids
    assert "builtin/backend/tdd" in ids
    assert _by_id(builtin, "builtin/backend/tdd")["roles"] == ["backend"]
    # 内置目录自带 LICENSE_NOTICES.md → 归属信息随条目返回。
    assert builtin[0]["license_notices"]
    assert "MIT License" in builtin[0]["license_notices"]

    loaded = manager.load("builtin/backend/tdd")
    assert loaded["body"].startswith("# Test-Driven Development")
    assert loaded["chars"] == len(loaded["body"])


def test_user_skills_license_notices_returned(home: Path) -> None:
    (home / "skills").mkdir(parents=True, exist_ok=True)
    (home / "skills" / "LICENSE_NOTICES.md").write_text(
        "# Notices\n\nmy-skill: MIT License (c) 2026 Example\n", encoding="utf-8"
    )
    _write_skill(home, "my-skill", roles=["docs"])

    item = _manager(home).list_skills(include_builtin=False)[0]
    assert "my-skill: MIT License" in item["license_notices"]
    assert "MIT License" in _manager(home).load("my-skill")["license_notices"]


def test_empty_skills_dir_does_not_crash(home: Path) -> None:
    manager = SkillsManager(home)
    assert manager.list_skills(include_builtin=False) == []
    result = manager.route("frontend", "develop", 4000, include_builtin=False)
    assert result["content"] == ""
    assert result["used_chars"] == 0
    assert result["skills"] == []


# ---------------------------------------------------------------------------
# 7. HTTP API
# ---------------------------------------------------------------------------


@pytest.fixture()
def client(home: Path) -> Iterator[TestClient]:
    handshake.set_handshake_token(TOKEN)
    with TestClient(create_app()) as test_client:
        yield test_client
    handshake.clear_handshake_token()


def test_api_requires_bearer_token(client: TestClient) -> None:
    assert client.get("/api/v1/skills").status_code == 401


def test_api_list_disable_route_flow(client: TestClient, home: Path) -> None:
    _write_skill(home, "fe-skill", name="fe-skill", roles=["frontend"], body="## F\n\nfrontend only")

    response = client.get("/api/v1/skills", headers=AUTH)
    assert response.status_code == 200, response.text
    items = response.json()
    item = next(entry for entry in items if entry["id"] == "fe-skill")
    assert item["roles"] == ["frontend"]
    assert item["chars"] == len("## F\n\nfrontend only")
    assert item["enabled"] is True

    disabled = client.post("/api/v1/skills/fe-skill/disable", headers=AUTH)
    assert disabled.status_code == 200, disabled.text
    assert disabled.json()["enabled"] is False

    routed = client.get(
        "/api/v1/skills/route",
        params={"role": "frontend", "stage": "develop"},
        headers=AUTH,
    )
    assert routed.status_code == 200, routed.text
    payload = routed.json()
    assert payload["content"] == ""
    assert payload["used_chars"] == 0

    enabled = client.post("/api/v1/skills/fe-skill/enable", headers=AUTH)
    assert enabled.status_code == 200
    assert enabled.json()["enabled"] is True

    routed_again = client.get(
        "/api/v1/skills/route",
        params={"role": "frontend", "stage": "develop", "budget_chars": 2000},
        headers=AUTH,
    ).json()
    assert "frontend only" in routed_again["content"]
    assert routed_again["used_chars"] == len(routed_again["content"])
    assert routed_again["used_chars"] <= 2000


def test_api_route_budget_is_honored(client: TestClient, home: Path) -> None:
    _write_skill(home, "long", body=CODE_BODY, roles=["frontend"])
    payload = client.get(
        "/api/v1/skills/route",
        params={"role": "frontend", "stage": "develop", "budget_chars": 320},
        headers=AUTH,
    ).json()
    assert payload["used_chars"] == len(payload["content"])
    assert payload["used_chars"] <= 320
    assert payload["skills"][0]["truncated"] is True
    inside_fence, fences = _fence_state(payload["content"])
    assert inside_fence is False and len(fences) % 2 == 0


def test_api_unknown_skill_and_invalid_role(client: TestClient) -> None:
    missing = client.post("/api/v1/skills/ghost/disable", headers=AUTH)
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "SKILL_NOT_FOUND"

    bad_role = client.get("/api/v1/skills/route", params={"role": "wizard"}, headers=AUTH)
    assert bad_role.status_code == 422
    assert bad_role.json()["detail"]["code"] == "INVALID_ROLE"


def test_api_invalid_frontmatter_returns_422_code(client: TestClient, home: Path) -> None:
    skill_dir = home / "skills" / "broken"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text("---\nname: x\nroles: [wizard]\n---\n\nbody", encoding="utf-8")

    listed = client.get("/api/v1/skills", headers=AUTH).json()
    broken = next(entry for entry in listed if entry["id"] == "broken")
    assert broken["valid"] is False
    assert broken["error"]["code"] == "INVALID_ROLES"

    # 非法技能不参与路由，但请求本身仍成功（结构化跳过）。
    routed = client.get(
        "/api/v1/skills/route",
        params={"role": "frontend", "stage": "develop"},
        headers=AUTH,
    )
    assert routed.status_code == 200
    assert {"id": "broken", "reason": "invalid_frontmatter"} in routed.json()["skipped"]
