"""P0-03 脚手架冒烟测试：保证后端包可导入、版本串格式正确。"""

from __future__ import annotations

import re

from dev_swarm import __version__


def test_package_version_is_semver() -> None:
    assert re.fullmatch(r"\d+\.\d+\.\d+", __version__), __version__
