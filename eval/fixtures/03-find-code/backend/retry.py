"""重试策略：判断一次失败请求是否值得再试。"""

MAX_ATTEMPTS = 3
RETRYABLE_STATUS = (429, 500, 502, 503, 504)


def should_retry(status_code):
    """429 限流与 5xx 服务端错误可以重试。"""
    return status_code in RETRYABLE_STATUS
