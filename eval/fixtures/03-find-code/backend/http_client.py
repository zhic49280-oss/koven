"""极简 HTTP 客户端：失败时按 retry.should_retry 决定是否再试。"""

from retry import MAX_ATTEMPTS, should_retry


def get(url, sender):
    last = None
    for _ in range(MAX_ATTEMPTS):
        last = sender(url)
        if last["status"] != 429 and last["status"] < 500:
            return last
        if not should_retry(last["status"]):
            return last
    return last
