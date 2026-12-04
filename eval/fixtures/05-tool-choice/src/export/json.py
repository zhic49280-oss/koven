"""JSON 导出。"""

import json
import pathlib


def dump(path, payload):
    target = pathlib.Path(path)
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return str(target)
