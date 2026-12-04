"""演示路由：429 时直接回退，不重试。"""


def handle(request):
    if request["status"] == 429:
        return {"error": "rate_limited"}
    return {"ok": True}
