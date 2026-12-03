"""``storage/dotenv.py`` 的真实行为测试：解析规则表、warning、回写保留格式。"""

from __future__ import annotations

import pytest

from dev_swarm.storage import dotenv


def test_parse_spec_table():
    text = """\
# 注释行
KEY=value
SPACED = "a b"
SINGLE='a b'
export EXPORTED=v
EXPORTED2=w
HASH=v # 这是注释
HASH2=v#不是注释
DUP=1
DUP=2
EMPTY=
QUOTED_EMPTY=""
"""
    env, warnings = dotenv.parse_with_warnings(text)

    assert warnings == []
    assert env == {
        "KEY": "value",
        "SPACED": "a b",
        "SINGLE": "a b",
        "EXPORTED": "v",
        "EXPORTED2": "w",
        "HASH": "v",
        "HASH2": "v#不是注释",
        "DUP": "2",  # 后者覆盖
        "EMPTY": "",
        "QUOTED_EMPTY": "",
    }


def test_illegal_lines_are_skipped_with_warnings():
    text = """\
NOT A LINE
1BAD=x
GOOD=1
BAD="unclosed
TRAILING="x" junk
"""
    env, warnings = dotenv.parse_with_warnings(text)

    assert env == {"GOOD": "1"}
    assert len(warnings) == 4
    assert all("第" in warning for warning in warnings)

    # 不带 warning 的入口只返回合法键，不抛异常。
    assert dotenv.parse(text) == {"GOOD": "1"}


def test_parse_empty_and_comment_only():
    assert dotenv.parse("") == {}
    assert dotenv.parse("# a\n\n   # b\n") == {}


def test_dump_roundtrip_for_special_values():
    values = {
        "PLAIN": "plain",
        "WITH_SPACE": "a b",
        "WITH_HASH": "hash#inside",
        "WITH_NEWLINE": "line\nbreak",
        "WITH_QUOTE": '"quoted"',
        "EMPTY": "",
    }
    text = dotenv.dump(values)

    assert "PLAIN=plain\n" in text
    assert "WITH_SPACE=\"a b\"\n" in text
    assert dotenv.parse(text) == values


def test_set_key_preserves_comments_and_order():
    text = "# top\nA=1\n\n# mid\nB=2\n"

    updated = dotenv.set_key(text, "B", "3 4")
    assert updated == "# top\nA=1\n\n# mid\nB=\"3 4\"\n"

    appended = dotenv.set_key(text, "C", "9")
    assert appended == text + "C=9\n"


def test_set_key_keeps_export_prefix_and_duplicates():
    assert dotenv.set_key("export A=1\n", "A", "2") == "export A=2\n"
    assert dotenv.set_key("A = 1\n", "A", "2") == "A=2\n"
    assert dotenv.set_key("A=1\nA=2\n", "A", "x") == "A=x\nA=x\n"


def test_set_key_group_comment():
    text = "# Top\nA=1\n# Search\nB=2\n"
    out = dotenv.set_key(text, "C", "3", group="Search")
    assert out == "# Top\nA=1\n# Search\nC=3\nB=2\n"

    out = dotenv.set_key("A=1\n", "B", "2", group="Search")
    assert out == "A=1\n# Search\nB=2\n"


def test_set_key_preserves_crlf():
    assert dotenv.set_key("A=1\r\n", "A", "2") == "A=2\r\n"
    assert dotenv.set_key("A=1\r\n", "B", "2") == "A=1\r\nB=2\r\n"


def test_set_key_rejects_bad_input():
    for bad in ("", "1BAD", "A B", "A-B"):
        with pytest.raises(dotenv.DotenvError):
            dotenv.set_key("A=1\n", bad, "x")
    with pytest.raises(TypeError):
        dotenv.set_key("A=1\n", "A", 1)  # type: ignore[arg-type]

    with pytest.raises(TypeError):
        dotenv.dump({"A": 1})  # type: ignore[dict-item]


def test_get_value_and_load(tmp_path):
    text = "A=1\nA=2\n"
    assert dotenv.get_value(text, "A") == "2"
    assert dotenv.get_value(text, "MISSING", "d") == "d"
    assert dotenv.load(tmp_path / "does-not-exist.env") == {}

    target = tmp_path / "x.env"
    target.write_text(text, encoding="utf-8")
    assert dotenv.load(target) == {"A": "2"}
