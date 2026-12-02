"""P3-01 验收：统一 7 角色档案 + 静态写权限红线 + 原子 Team Preset + Roles API。

覆盖卡片要求的硬验收：

1. ``architect`` 是 #1 号档案，与其余 6 个角色同结构；
2. ``architect`` / ``researcher`` / ``security`` 三个红线角色尝试打开写工具
   （store 与 HTTP 两条路径）→ ``WRITE_FORBIDDEN`` / 403；
3. ``architect`` 可正常改 model，重启（新实例）后读回；
4. 应用预设后 7 个档案全部落盘，磁盘 JSON、内存对象、DB 镜像三者一致；
5. 预设里塞一条非法值 → 7 个档案与磁盘文件全部不变（原子回滚）；
6. 默认 ``skill_budget_chars=48000``；
7. 未知字段被 ``extra='forbid'`` 拒绝；
8. 未知角色 404、非法 ``reasoning_effort`` 422。

所有数据只写仓库内 ``.tmp/roles-home``（``DEV_SWARM_HOME`` 注入）。
"""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from dev_swarm.api.app import create_app
from dev_swarm.roles.profiles import (
    CONFIG_FILENAME,
    ROLE_ORDER,
    WRITE_FORBIDDEN_ROLES,
    RolePolicyError,
    RoleProfile,
    RoleProfileStore,
)
from dev_swarm.roles.team_presets import (
    BUILT_IN_TEAM_PRESETS,
    PresetRole,
    TeamPreset,
    apply as apply_preset,
    get_preset,
    list_presets,
)
from dev_swarm.runtime import handshake

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_HOME = REPO_ROOT / ".tmp" / "roles-home"

TOKEN = "p301" * 16
AUTH = {"Authorization": f"Bearer {TOKEN}"}

ROLE_IDS = [role.value for role in ROLE_ORDER]


def _rmtree(path: Path) -> None:
    def _onerror(func, target, _exc):  # noqa: ANN001 - shutil 3.11 回调签名
        try:
            os.chmod(target, 0o700)
            func(target)
        except OSError:
            pass

    shutil.rmtree(path, onerror=_onerror)


@pytest.fixture()
def fixture_home(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """隔离数据根：``<repo>/.tmp/roles-home``，每个用例前后清空。"""
    _rmtree(FIXTURE_HOME)
    FIXTURE_HOME.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DEV_SWARM_HOME", str(FIXTURE_HOME))
    yield FIXTURE_HOME
    _rmtree(FIXTURE_HOME)


@pytest.fixture()
def store(fixture_home: Path) -> Iterator[RoleProfileStore]:
    with RoleProfileStore() as role_store:
        yield role_store


@pytest.fixture()
async def client(fixture_home: Path) -> AsyncIterator[httpx.AsyncClient]:
    handshake.set_handshake_token(TOKEN)
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://sidecar.test",
        headers=AUTH,
        timeout=60.0,
    ) as http_client:
        yield http_client
    handshake.clear_handshake_token()


def _disk(fixture_home: Path) -> dict:
    path = fixture_home / "config" / CONFIG_FILENAME
    return json.loads(path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# 1. 统一档案结构：architect #1，与其余角色同构
# ---------------------------------------------------------------------------


def test_architect_is_first_and_shares_one_profile_shape(store: RoleProfileStore) -> None:
    profiles = store.load_all()
    assert list(profiles) == ROLE_IDS
    assert list(profiles)[0] == "architect"
    assert len(profiles) == 7

    architect_fields = set(profiles["architect"].model_dump())
    for role, profile in profiles.items():
        assert type(profile) is RoleProfile, role
        assert set(profile.model_dump()) == architect_fields, role

    # 默认值全部来自代码，尚未产生用户覆盖文件。
    assert not store.config_path.exists()
    assert all(profile.skill_budget_chars == 48_000 for profile in profiles.values())


# ---------------------------------------------------------------------------
# 2. 静态写权限红线：三个角色 × 三类写/执行工具
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("role", WRITE_FORBIDDEN_ROLES)
def test_write_redline_blocks_store_updates(store: RoleProfileStore, role: str) -> None:
    before = store.get(role).model_dump(mode="json")
    for tool in ("write_file", "apply_patch", "run_command"):
        with pytest.raises(RolePolicyError) as caught:
            store.update(role, {"tool_overrides": {tool: True}})
        assert caught.value.code == "WRITE_FORBIDDEN"
        assert caught.value.status_code == 403
        assert caught.value.role == role

    # 失败更新不产生任何落盘，档案保持原样。
    assert store.get(role).model_dump(mode="json") == before
    assert not store.config_path.exists()


@pytest.mark.parametrize("role", WRITE_FORBIDDEN_ROLES)
async def test_put_write_file_returns_403_for_redline_roles(
    client: httpx.AsyncClient, role: str
) -> None:
    response = await client.put(
        f"/api/v1/roles/{role}", json={"tool_overrides": {"write_file": True}}
    )
    assert response.status_code == 403, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "WRITE_FORBIDDEN"
    assert role in detail["message"]
    assert "write_file" in detail["message"]


def test_config_file_cannot_open_write_permission(
    store: RoleProfileStore, fixture_home: Path
) -> None:
    """手工编辑 ``role_profiles.json`` 也无法给红线角色打开写权限（fail closed）。"""
    security = store.get("security").model_dump(mode="json")
    security["tool_overrides"] = {"write_file": True, "run_command": True}
    patched = {"version": 1, "profiles": {"security": security}}
    (fixture_home / "config" / CONFIG_FILENAME).write_text(
        json.dumps(patched, ensure_ascii=False), encoding="utf-8"
    )

    loaded = store.get("security")
    assert loaded.tool_overrides.get("write_file") is not True
    assert loaded.tool_overrides.get("run_command") is not True


# ---------------------------------------------------------------------------
# 3. architect 平权：可正常改 model 并跨实例读回
# ---------------------------------------------------------------------------


def test_architect_model_update_persists_across_instances(
    store: RoleProfileStore, fixture_home: Path
) -> None:
    updated = store.update(
        "architect", {"model": "claude-opus-4-1", "reasoning_effort": "medium"}
    )
    assert updated.role.value == "architect"
    assert updated.model == "claude-opus-4-1"
    assert updated.reasoning_effort == "medium"

    disk = _disk(fixture_home)["profiles"]["architect"]
    assert disk["model"] == "claude-opus-4-1"

    # 「重启」：新实例只读 JSON，不共享任何内存状态。
    with RoleProfileStore() as fresh:
        reloaded = fresh.get("architect")
        assert reloaded.model == "claude-opus-4-1"
        assert reloaded.reasoning_effort == "medium"
        # 其余 6 个角色仍是默认值。
        assert fresh.get("backend").model == "gpt-5"


async def test_api_architect_update_is_not_special_cased(client: httpx.AsyncClient) -> None:
    response = await client.put(
        "/api/v1/roles/architect", json={"model": "claude-sonnet-4-5", "max_turns": 70}
    )
    assert response.status_code == 200, response.text
    assert response.json()["model"] == "claude-sonnet-4-5"
    assert response.json()["max_turns"] == 70

    fetched = await client.get("/api/v1/roles/architect")
    assert fetched.status_code == 200
    assert fetched.json()["max_turns"] == 70


# ---------------------------------------------------------------------------
# 4. Team Preset：3 套 × 7 角色；apply 后三处一致
# ---------------------------------------------------------------------------


def test_three_builtin_presets_cover_seven_roles_and_differ() -> None:
    presets = list_presets()
    assert [preset.id for preset in presets] == ["balanced", "flagship", "readonly-audit"]
    assert len(presets) == 3
    assert set(BUILT_IN_TEAM_PRESETS) == {"balanced", "flagship", "readonly-audit"}

    signatures = set()
    for preset in presets:
        assert set(preset.roles) == set(ROLE_IDS)
        signatures.add(
            tuple(
                (
                    role,
                    preset.roles[role].provider_id,
                    preset.roles[role].model,
                    preset.roles[role].reasoning_effort,
                    preset.roles[role].max_concurrent,
                )
                for role in ROLE_IDS
            )
        )
    assert len(signatures) == 3, "三套预设必须在 7 个角色上互不相同"

    # 每套都给出全部 7 个角色的四项差异。
    for preset in presets:
        for role in ROLE_IDS:
            assert preset.roles[role].provider_id
            assert preset.roles[role].model
            assert preset.roles[role].reasoning_effort in ("low", "medium", "high")
            assert preset.roles[role].max_concurrent >= 1


def test_apply_preset_writes_all_seven_to_disk_and_db(
    store: RoleProfileStore, fixture_home: Path
) -> None:
    applied = apply_preset("flagship", store)
    assert list(applied) == ROLE_IDS

    disk_profiles = _disk(fixture_home)["profiles"]
    assert set(disk_profiles) == set(ROLE_IDS)
    for role in ROLE_IDS:
        expected = applied[role].model_dump(mode="json")
        assert disk_profiles[role] == expected, role
        assert store.get(role).model_dump(mode="json") == expected, role

    rows = store.list_persisted()
    assert [row["id"] for row in rows] == ROLE_IDS
    for row in rows:
        assert row["builtin"] is True
        assert row["config"] == disk_profiles[row["id"]]

    with RoleProfileStore() as fresh:
        reloaded = fresh.load_all()
        assert [reloaded[role].model for role in ROLE_IDS] == [
            applied[role].model for role in ROLE_IDS
        ]


async def test_api_apply_preset_updates_all_seven(
    client: httpx.AsyncClient, fixture_home: Path
) -> None:
    presets = await client.get("/api/v1/team-presets")
    assert presets.status_code == 200
    assert len(presets.json()) == 3

    response = await client.post("/api/v1/team-presets/readonly-audit/apply")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["preset_id"] == "readonly-audit"
    assert [item["role"] for item in body["applied"]] == ROLE_IDS

    disk_profiles = _disk(fixture_home)["profiles"]
    assert set(disk_profiles) == set(ROLE_IDS)
    assert disk_profiles["security"]["reasoning_effort"] == "high"
    assert disk_profiles["backend"]["max_concurrent"] == 1


def test_apply_preset_is_atomic_when_one_entry_is_invalid(
    store: RoleProfileStore, fixture_home: Path
) -> None:
    apply_preset("balanced", store)
    before_disk = store.config_path.read_bytes()
    before_profiles = {
        role: store.get(role).model_dump(mode="json") for role in ROLE_IDS
    }
    before_db = [row["config"] for row in store.list_persisted()]

    base = get_preset("flagship")
    broken_roles = dict(base.roles)
    # ``model_copy`` 不触发校验，模拟「预设数据里混入一条非法值」。
    broken_roles["backend"] = PresetRole(
        provider_id="openai", model="gpt-5", reasoning_effort="high", max_concurrent=1
    ).model_copy(update={"max_concurrent": 0})
    broken = base.model_copy(update={"roles": broken_roles})
    assert isinstance(broken, TeamPreset)

    with pytest.raises(RolePolicyError) as caught:
        apply_preset("flagship", store, preset=broken)
    assert caught.value.code == "PRESET_INVALID"
    assert caught.value.role == "backend"

    assert store.config_path.read_bytes() == before_disk
    assert {
        role: store.get(role).model_dump(mode="json") for role in ROLE_IDS
    } == before_profiles
    assert [row["config"] for row in store.list_persisted()] == before_db


# ---------------------------------------------------------------------------
# 5. 校验语义：extra=forbid / 422 / 404 / reset
# ---------------------------------------------------------------------------


def test_unknown_field_rejected_by_extra_forbid(store: RoleProfileStore) -> None:
    payload = store.get("backend").model_dump(mode="json")
    payload["unexpected_field"] = "nope"
    with pytest.raises(ValidationError):
        RoleProfile.model_validate(payload)
    with pytest.raises(ValidationError):
        store.update("backend", {"unexpected_field": "nope"})
    assert not store.config_path.exists()


async def test_invalid_reasoning_effort_is_422(client: httpx.AsyncClient) -> None:
    response = await client.put(
        "/api/v1/roles/backend", json={"reasoning_effort": "ultra"}
    )
    assert response.status_code == 422, response.text


async def test_unknown_role_is_404(client: httpx.AsyncClient) -> None:
    get_response = await client.get("/api/v1/roles/nope")
    assert get_response.status_code == 404
    assert get_response.json()["detail"]["code"] == "ROLE_NOT_FOUND"

    put_response = await client.put("/api/v1/roles/nope", json={"model": "x"})
    assert put_response.status_code == 404


async def test_unknown_preset_is_404(client: httpx.AsyncClient) -> None:
    response = await client.post("/api/v1/team-presets/nope/apply")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "PRESET_NOT_FOUND"


def test_reset_restores_default_profile(store: RoleProfileStore) -> None:
    store.update("docs", {"model": "custom-docs-model", "max_concurrent": 3})
    restored = store.reset("docs")
    assert restored.model == "gemini-2.5-flash"
    assert restored.max_concurrent == 1
    with RoleProfileStore() as fresh:
        assert fresh.get("docs").model == "gemini-2.5-flash"


async def test_api_roles_list_returns_seven_in_order(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/roles")
    assert response.status_code == 200
    body = response.json()
    assert [item["role"] for item in body] == ROLE_IDS
    assert all(item["skill_budget_chars"] == 48_000 for item in body)
