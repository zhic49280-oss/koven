"""``storage/dotenv.py`` 与 ``storage/migration.py`` 的回归测试（P1 家目录迁移）。

覆盖点（与 ``test_dotenv.py`` / ``test_migration.py`` 互补，不重复逐条断言）：

- dotenv：注释与顺序保留、引号/转义、``export`` 前缀、行内注释边界、重复 KEY
  后者覆盖、非法行带行号 warning、``set_key`` 只改目标行（含无末尾换行、CRLF、
  同组注释、特殊值回写）；
- migration：无 DPAPI / 已有 ``.env`` 时跳过且零副作用、成功时 ``.env`` 内容与
  ``secrets.dpapi`` 改名、``migration.json`` 内容与二次调用幂等、失败路径不留半套状态。

隔离：全部用 ``tmp_path``，显式传数据根，绝不读写真实用户目录（``%LOCALAPPDATA%``）；
不依赖真实 DPAPI（注入 FakeVault），也不改动产品代码。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from dev_swarm.storage import dotenv, migration
from dev_swarm.storage.dotenv import parse
from dev_swarm.storage.paths import AppPaths

# 精简目录：覆盖「普通 API Key」「特殊环境变量名」「订阅类条目」三种映射。
CATALOG = [
    SimpleNamespace(id="firecrawl", ref="cred:search:firecrawl", via="api_key"),
    SimpleNamespace(id="openai", ref="cred:provider:openai", via="api_key"),
    SimpleNamespace(id="github", ref="cred:provider:github", via="api_key"),
    SimpleNamespace(id="nous-image", ref="cred:provider:nous-image", via="subscription"),
]


class FakeVault:
    """最小保险库：模拟 ``DpapiVault.list_refs()/get()``，不触发真实 DPAPI。"""

    def __init__(self, entries: dict[str, str] | None = None, failing: tuple[str, ...] = ()):
        self.entries = dict(entries or {})
        self.failing = set(failing)
        self.reads: list[str] = []

    def list_refs(self) -> list[str]:
        return list(self.entries)

    def get(self, ref: str) -> str:
        self.reads.append(ref)
        if ref in self.failing:
            raise RuntimeError("decrypt failed")
        return self.entries[ref]


def _home(tmp_path) -> AppPaths:
    """在 pytest 提供的临时目录下建数据根，并断言确实没跑到真实家目录。"""

    home = AppPaths(tmp_path / "home")
    assert home.root.is_relative_to(tmp_path.resolve())
    return home


def _write_dpapi(home: AppPaths, payload: bytes = b"cipher-bytes"):
    path = home.config_dir / "secrets.dpapi"
    path.write_bytes(payload)
    return path


# ---------------------------------------------------------------------------
# dotenv：解析
# ---------------------------------------------------------------------------


def test_parse_keeps_first_position_and_last_value_for_duplicates():
    text = "# 注释\nZ=last\nA=1\nA=2\nM=mid\n"

    env, warnings = dotenv.parse_with_warnings(text)

    assert warnings == []
    # 顺序按首次出现的位置保留，值由最后一行决定（后者覆盖）。
    assert list(env) == ["Z", "A", "M"]
    assert env["A"] == "2"
    assert dotenv.get_value(text, "A") == "2"
    assert dotenv.get_value(text, "MISSING", "fallback") == "fallback"


def test_quotes_escapes_and_quoted_trailing_comment():
    text = (
        "SINGLE='a b'\n"
        'DOUBLE="a b"\n'
        'ESC="l1\\nl2\\t\\"q\\""\n'
        "RAW_SINGLE='a\\nb'\n"
        'HASH="v # 不是注释"\n'
        'TRAIL="x" # 行尾注释\n'
    )

    env, warnings = dotenv.parse_with_warnings(text)

    assert warnings == []
    assert env["SINGLE"] == "a b"
    assert env["DOUBLE"] == "a b"
    # 双引号内识别 \n/\t/\" 转义；单引号内保持字面反斜杠。
    assert env["ESC"] == 'l1\nl2\t"q"'
    assert env["RAW_SINGLE"] == "a\\nb"
    # 引号内的 # 属于值本身，引号后带空白 + # 才是注释。
    assert env["HASH"] == "v # 不是注释"
    assert env["TRAIL"] == "x"


def test_export_prefix_variants_do_not_eat_lookalike_keys():
    text = "export A=1\nEXPORT B=2\nexport\tC=3\nEXPORTX=4\n  export D=5\n"

    env, warnings = dotenv.parse_with_warnings(text)

    assert warnings == []
    # export/EXPORT 前缀（含制表符与缩进）被剥掉；EXPORTX 是自己的变量名。
    assert env == {"A": "1", "B": "2", "C": "3", "EXPORTX": "4", "D": "5"}


def test_inline_comment_needs_whitespace_before_hash():
    env, warnings = dotenv.parse_with_warnings("A=v # 注释\nB=v#不是注释\nC=v\t# 制表符\n")

    assert warnings == []
    assert env == {"A": "v", "B": "v#不是注释", "C": "v"}


def test_invalid_lines_are_skipped_with_line_numbers():
    text = "\n".join(
        [
            "# 头部注释",
            "GOOD=1",
            "NO_EQUALS",
            "1BAD=x",
            'BROKEN="unclosed',
            'TAIL="x" junk',
            "AFTER=2",
        ]
    )

    env, warnings = dotenv.parse_with_warnings(text)

    # 4 条坏行各自带行号，且不影响后面的合法行。
    assert env == {"GOOD": "1", "AFTER": "2"}
    assert len(warnings) == 4
    for lineno in (3, 4, 5, 6):
        assert any(w.startswith(f"第 {lineno} 行") for w in warnings), warnings

    # 静默入口只返回合法键，不抛异常。
    assert dotenv.parse(text) == {"GOOD": "1", "AFTER": "2"}


def test_load_missing_and_undecodable_file_returns_empty(tmp_path):
    target = tmp_path / "broken.env"
    assert dotenv.load(tmp_path / "missing.env") == {}

    # 非 UTF-8 字节按「读不出键值」处理：返回空表而不是把引擎打挂。
    target.write_bytes(b"KEY=\xff\xfe\n")
    assert dotenv.load(target) == {}


# ---------------------------------------------------------------------------
# dotenv：回写
# ---------------------------------------------------------------------------


def test_set_key_only_touches_target_line():
    text = (
        "# 顶部\n"
        "A=1\n"
        "\n"
        "# B 组\n"
        'B="x y"  # 行内注释\n'
        "C=v#保持\n"
        "AB=9\n"
        "A_LONG=8\n"
    )

    updated = dotenv.set_key(text, "A", "2")

    # 只替换 A 那一行：注释、空行、顺序、行内注释、前缀相近的 AB/A_LONG 全保留。
    assert updated == (
        "# 顶部\n"
        "A=2\n"
        "\n"
        "# B 组\n"
        'B="x y"  # 行内注释\n'
        "C=v#保持\n"
        "AB=9\n"
        "A_LONG=8\n"
    )


def test_set_key_appends_with_group_and_without_final_newline():
    # 没有末尾换行时先补换行，再追加。
    assert dotenv.set_key("A=1", "B", "2") == "A=1\nB=2\n"
    assert dotenv.set_key("A=1\n", "B", "2") == "A=1\nB=2\n"

    # 组注释不存在 → 先补注释；已存在 → 插在注释正下方。
    assert dotenv.set_key("A=1", "B", "2", group="Search") == "A=1\n# Search\nB=2\n"
    assert (
        dotenv.set_key("# Search\nB=2\n", "C", "3", group="Search")
        == "# Search\nC=3\nB=2\n"
    )


def test_set_key_and_dump_roundtrip_special_values():
    updated = dotenv.set_key("A=1\n", "A", "l1\nl2")
    assert dotenv.parse(updated)["A"] == "l1\nl2"

    # 需要引号的值（前后空格 / 开头 #）回写后能被 parse 原样读回。
    assert dotenv.dump({"A": " x "}) == 'A=" x "\n'
    assert dotenv.dump({"A": "#x"}) == 'A="#x"\n'
    assert dotenv.parse(dotenv.dump({"A": " x ", "B": "#x"})) == {"A": " x ", "B": "#x"}


def test_set_key_updates_duplicates_and_keeps_crlf():
    text = "A=1\r\nA=2\r\nB=3\r\n"

    updated = dotenv.set_key(text, "A", "9")

    assert updated == "A=9\r\nA=9\r\nB=3\r\n"
    assert dotenv.get_value(updated, "A") == "9"


def test_set_key_rejects_bad_key_and_non_string_value():
    for bad in ("", "1BAD", "A B", "A-B"):
        with pytest.raises(dotenv.DotenvError):
            dotenv.set_key("A=1\n", bad, "x")

    with pytest.raises(TypeError):
        dotenv.set_key("A=1\n", "A", 1)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        dotenv.dump({"A": 1})  # type: ignore[dict-item]
    with pytest.raises(dotenv.DotenvError):
        dotenv.dump({"1BAD": "x"})


def test_set_key_updates_upper_export_line():
    # parser 明确接受 EXPORT（同 export），回写也必须认，二者保持一致。
    assert dotenv.set_key("EXPORT A=1\nB=2\n", "A", "3") == "EXPORT A=3\nB=2\n"


# ---------------------------------------------------------------------------
# migration：跳过路径
# ---------------------------------------------------------------------------


def test_migrate_skips_without_dpapi_and_writes_nothing(tmp_path):
    home = _home(tmp_path)
    vault = FakeVault({"cred:search:firecrawl": "fc-secret"})

    result = migration.migrate_dpapi_to_env(home, vault=vault, catalog=CATALOG)

    assert result == {
        "ok": False,
        "skipped": "no_dpapi",
        "env_path": str(home.root / ".env"),
    }
    assert vault.reads == []
    assert not (home.root / ".env").exists()
    assert not (home.root / migration.MIGRATION_FILENAME).exists()
    assert not (home.config_dir / "secrets.dpapi.bak").exists()


def test_migrate_skips_when_env_exists_without_touching_user_file(tmp_path):
    home = _home(tmp_path)
    env_path = home.root / ".env"
    user_text = "# 用户自己的密钥\nKEEP=1\n"
    env_path.write_text(user_text, encoding="utf-8")
    dpapi = _write_dpapi(home)
    vault = FakeVault({"cred:search:firecrawl": "fc-secret"})

    result = migration.migrate_dpapi_to_env(home, vault=vault, catalog=CATALOG)

    assert result["ok"] is False
    assert result["skipped"] == "env_exists"
    # 不覆盖、不读密钥、不改名旧库、不留迁移标记。
    assert env_path.read_text(encoding="utf-8") == user_text
    assert vault.reads == []
    assert dpapi.read_bytes() == b"cipher-bytes"
    assert not (home.config_dir / "secrets.dpapi.bak").exists()
    assert not (home.root / migration.MIGRATION_FILENAME).exists()


# ---------------------------------------------------------------------------
# migration：成功路径
# ---------------------------------------------------------------------------


def test_migrate_success_writes_env_renames_dpapi_and_records(tmp_path):
    home = _home(tmp_path)
    dpapi = _write_dpapi(home)
    vault = FakeVault(
        {
            # 含空格/ # 的值必须被引用，否则下次 parse 会截断。
            "cred:search:firecrawl": "fc secret",
            "cred:provider:github": "gh#x",
            "cred:provider:openai": "sk-1",
        }
    )

    result = migration.migrate_dpapi_to_env(
        home,
        vault=vault,
        catalog=CATALOG,
        now=datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc),
    )

    assert result["ok"] is True
    assert result["skipped"] is None
    assert result["migrated"] == 3
    assert result["migrated_at"] == "2026-01-02T03:04:05+00:00"
    assert result["env_path"] == str(home.root / ".env")

    env_text = (home.root / ".env").read_text(encoding="utf-8")
    # 表头是纯注释；键按字母序写入，特殊值加双引号。
    assert env_text == migration.ENV_HEADER + "\n" + (
        'FIRECRAWL_API_KEY="fc secret"\n'
        'GITHUB_TOKEN="gh#x"\n'
        "OPENAI_API_KEY=sk-1\n"
    )
    assert parse(env_text) == {
        "FIRECRAWL_API_KEY": "fc secret",
        "GITHUB_TOKEN": "gh#x",
        "OPENAI_API_KEY": "sk-1",
    }

    # 旧库改名而非删除，原文件消失、备份内容逐字节一致。
    assert not dpapi.exists()
    backup = home.config_dir / "secrets.dpapi.bak"
    assert backup.read_bytes() == b"cipher-bytes"
    assert result["backup"] == str(backup)

    record = json.loads((home.root / migration.MIGRATION_FILENAME).read_text(encoding="utf-8"))
    assert record == {
        "dpapi_to_env": "2026-01-02T03:04:05+00:00",
        "migrated": 3,
        "backup": "secrets.dpapi.bak",
        "env": ".env",
        "keys": ["FIRECRAWL_API_KEY", "GITHUB_TOKEN", "OPENAI_API_KEY"],
    }


def test_migrate_second_run_is_idempotent_and_migration_json_stable(tmp_path):
    home = _home(tmp_path)
    _write_dpapi(home)
    vault = FakeVault(
        {
            "cred:search:firecrawl": "fc-secret",
            "cred:provider:openai": "sk-1",
        }
    )
    stamp = datetime(2026, 2, 3, 4, 5, 6, tzinfo=timezone.utc)

    first = migration.migrate_dpapi_to_env(home, vault=vault, catalog=CATALOG, now=stamp)
    assert first["ok"] is True

    env_path = home.root / ".env"
    record_path = home.root / migration.MIGRATION_FILENAME
    env_before = env_path.read_bytes()
    record_before = record_path.read_bytes()

    second = migration.migrate_dpapi_to_env(home, vault=vault, catalog=CATALOG, now=stamp)

    # 幂等：已有 .env 就跳过，不覆盖、不重复写 migration.json。
    assert second["ok"] is False
    assert second["skipped"] == "env_exists"
    assert env_path.read_bytes() == env_before
    assert record_path.read_bytes() == record_before
    assert json.loads(record_before)["dpapi_to_env"] == first["migrated_at"]

    # 迁移标记里的字段集合保持稳定（避免后续加字段时悄悄改契约）。
    assert set(json.loads(record_before)) == {
        "dpapi_to_env",
        "migrated",
        "backup",
        "env",
        "keys",
    }


def test_migrate_naive_now_is_recorded_as_utc(tmp_path):
    home = _home(tmp_path)
    _write_dpapi(home)
    vault = FakeVault({"cred:search:firecrawl": "fc-secret"})

    result = migration.migrate_dpapi_to_env(
        home, vault=vault, catalog=CATALOG, now=datetime(2026, 1, 2, 3, 4, 5)
    )

    assert result["migrated_at"] == "2026-01-02T03:04:05+00:00"
    record = json.loads((home.root / migration.MIGRATION_FILENAME).read_text(encoding="utf-8"))
    assert record["dpapi_to_env"] == result["migrated_at"]


# ---------------------------------------------------------------------------
# migration：失败路径与参数
# ---------------------------------------------------------------------------


def test_migrate_incomplete_writes_no_half_state(tmp_path):
    home = _home(tmp_path)
    dpapi = _write_dpapi(home)
    vault = FakeVault(
        {
            "cred:search:firecrawl": "fc-secret",
            # 目录里没有这个 ref → 无法映射，必须整体中止。
            "cred:mcp:unknown:tool": "mcp-secret",
        }
    )

    result = migration.migrate_dpapi_to_env(home, vault=vault, catalog=CATALOG)

    assert result["ok"] is False
    assert result["skipped"] == "migration_incomplete"
    assert result["failures"] == [{"ref": "cred:mcp:unknown:tool", "reason": "no_env_name"}]
    assert not (home.root / ".env").exists()
    assert not (home.root / migration.MIGRATION_FILENAME).exists()
    assert dpapi.read_bytes() == b"cipher-bytes"
    assert not (home.config_dir / "secrets.dpapi.bak").exists()


def test_migrate_empty_vault_skips_without_state(tmp_path):
    home = _home(tmp_path)
    dpapi = _write_dpapi(home)

    result = migration.migrate_dpapi_to_env(home, vault=FakeVault(), catalog=CATALOG)

    assert result["skipped"] == "no_secrets"
    assert not (home.root / ".env").exists()
    assert not (home.root / migration.MIGRATION_FILENAME).exists()
    assert dpapi.exists()


def test_migrate_accepts_plain_path_and_stays_inside_it(tmp_path):
    root = tmp_path / "plain-root"

    result = migration.migrate_dpapi_to_env(
        str(root), vault=FakeVault(), catalog=CATALOG
    )

    assert result["skipped"] == "no_dpapi"
    assert root.is_dir()
    assert result["env_path"] == str(root / ".env")
    # 数据根全部落在 tmp_path 内，没有碰真实用户目录。
    assert root.resolve().is_relative_to(tmp_path.resolve())


def test_catalog_env_map_skips_non_api_key_and_blank_entries():
    entries = [
        SimpleNamespace(id="firecrawl", ref="cred:search:firecrawl", via="api_key"),
        SimpleNamespace(id="github", ref="cred:provider:github", via="api_key"),
        SimpleNamespace(id="nous-image", ref="cred:provider:nous-image", via="subscription"),
        SimpleNamespace(id="", ref="cred:blank", via="api_key"),
        SimpleNamespace(id="noref", ref="", via="api_key"),
    ]

    assert migration.catalog_env_map(entries) == {
        "cred:search:firecrawl": "FIRECRAWL_API_KEY",
        "cred:provider:github": "GITHUB_TOKEN",
    }
