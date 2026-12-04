"""HTTP 路由。"""

from src.api.handlers import handle_order


def route(path, payload):
    if path == "/orders":
        return handle_order(payload)
    return {"error": "not_found"}
