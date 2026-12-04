"""结构化日志。"""

import json
import sys


def log_event(event, **fields):
    payload = {"event": event, **fields}
    print(json.dumps(payload, ensure_ascii=False), file=sys.stderr)
