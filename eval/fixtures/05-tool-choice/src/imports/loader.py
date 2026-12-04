"""导入器。"""

import csv
import pathlib


def load_rows(path):
    target = pathlib.Path(path)
    with target.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))
