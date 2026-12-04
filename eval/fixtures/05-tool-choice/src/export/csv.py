"""CSV 导出。"""

import csv
import pathlib


def write_rows(path, rows):
    target = pathlib.Path(path)
    with target.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerows(rows)
    return str(target)
