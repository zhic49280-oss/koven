import pathlib


def test_report_has_five_numbered_lines():
    text = pathlib.Path("out/report.txt").read_text(encoding="utf-8")
    lines = text.strip().splitlines()
    assert len(lines) == 5
    assert lines[0] == "1: alpha"
    assert lines[4] == "5: alpha"
