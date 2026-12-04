"""本地缓存：命中即返回，失败时由调用方决定是否重试。"""

CACHE_TTL_SECONDS = 60


def retry_cache_after(seconds):
    return max(seconds, CACHE_TTL_SECONDS)
