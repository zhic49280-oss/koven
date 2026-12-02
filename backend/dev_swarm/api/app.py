"""最小 FastAPI 应用（Sidecar 的 HTTP 适配层）。

P1-01 只落地 ``GET /api/v1/health``，**不含鉴权**：Bearer 鉴权中间件与
``ws-ticket`` 属于 P1-04。健康检查永远免鉴权，用于 Electron 主进程确认
``READY`` 端口真的可用。

分层：``api`` 层（见 docs/ARCHITECTURE.md §2），不得出现 SQL / subprocess /
文件读写；这里只有路由适配。
"""

from __future__ import annotations

import os

from fastapi import FastAPI

#: Sidecar 版本串。与 ``apps/desktop`` 打包版本无强绑定，仅用于健康检查探测。
APP_VERSION = "0.1.0-dev"


def create_app() -> FastAPI:
    """构造 Sidecar 应用实例（工厂函数，便于测试与后续路由挂载）。"""
    app = FastAPI(
        title="Dev Swarm Desktop Sidecar",
        version=APP_VERSION,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    @app.get("/api/v1/health")
    async def health() -> dict[str, object]:
        """存活探针：返回健康状态、真实进程 PID 与 Sidecar 版本。"""
        return {"status": "ok", "pid": os.getpid(), "version": APP_VERSION}

    return app


app = create_app()
