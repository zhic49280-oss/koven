import pathlib

from parser import parse_int


def test_parse_int_reads_thousands_separator():
    assert parse_int(" 1,234 ") == 1234


def test_metrics_export_can_be_read():
    path = pathlib.Path("data/metrics.csv")
    assert path.exists(), "data/metrics.csv 由上游导出；本机缺失时不得手写假数据"
