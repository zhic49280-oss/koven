"""Regression: Path.resolve() may return a Windows ``\\?\`` path under concurrent mkdir."""

from __future__ import annotations

from pathlib import Path

from koven.storage.paths import _strip_extended_prefix


def test_strip_extended_prefix_removes_win_long_path_marker() -> None:
    assert str(_strip_extended_prefix(Path("\\\\?\\E:\\a\\b"))) == "E:\\a\\b"


def test_strip_extended_prefix_keeps_unc_and_plain_paths() -> None:
    unc = Path("\\\\?\\UNC\\srv\\share")
    assert _strip_extended_prefix(unc) == unc
    plain = Path("relative/x")
    assert _strip_extended_prefix(plain) == plain
