"""最小 FastAPI 应用（Sidecar 的 HTTP 适配层）。

P1-01 落地 ``GET /api/v1/health``；P1-04 在其上挂载：

- :class:`dev_swarm.api.auth.BearerAuthMiddleware`：``/api/v1/*`` 统一鉴权，
  ``/api/v1/health`` 永远豁免（Electron 主进程用它确认 ``READY`` 端口可用）；
- ``POST /api/v1/auth/ws-ticket``：签发一次性 30s WS ticket；
- ``/ws/events``：ticket 鉴权的实时事件 WebSocket。

分层：``api`` 层（见 docs/ARCHITECTURE.md §2），不得出现 SQL / subprocess /
文件读写；这里只有路由适配。
"""

from __future__ import annotations

import os

from fastapi import FastAPI

from dev_swarm.api.attachments import router as attachments_router
from dev_swarm.api.auth import BearerAuthMiddleware
from dev_swarm.api.auth import router as auth_router
from dev_swarm.api.capabilities import router as capabilities_router
from dev_swarm.api.diagnostics import router as diagnostics_router
from dev_swarm.api.evolution import router as evolution_router
from dev_swarm.api.imports import router as imports_router
from dev_swarm.api.mcp import router as mcp_router
from dev_swarm.api.memory import router as memory_router
from dev_swarm.api.merges import router as merges_router
from dev_swarm import __version__
from dev_swarm.api.nous_auth import router as nous_auth_router
from dev_swarm.api.oauth import router as oauth_router
from dev_swarm.api.plugins import router as plugins_router
from dev_swarm.api.projects import router as projects_router
from dev_swarm.api.providers import router as providers_router
from dev_swarm.api.roles import router as roles_router
from dev_swarm.api.search import router as search_router
from dev_swarm.api.secrets import router as secrets_router
from dev_swarm.api.sessions import router as sessions_router
from dev_swarm.api.skills import router as skills_router
from dev_swarm.api.turns import router as turns_router
from dev_swarm.api.system import router as system_router
from dev_swarm.api.system_config import router as system_config_router
from dev_swarm.api.ws import router as ws_router

#: Sidecar 版本串：与 ``koven --version`` 同源（``dev_swarm.__version__``）。
#: 之前写死 "0.1.0-dev"，导致关于页与健康检查永远显示 0.1.0。
APP_VERSION = __version__


def create_app() -> FastAPI:
    """构造 Sidecar 应用实例（工厂函数，便于测试与后续路由挂载）。"""
    app = FastAPI(
        title="Dev Swarm Desktop Sidecar",
        version=APP_VERSION,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    # 先装中间件再挂路由：所有 /api/v1/*（health 除外）都过 Bearer 校验。
    app.add_middleware(BearerAuthMiddleware)
    app.include_router(auth_router)
    app.include_router(ws_router)
    app.include_router(attachments_router)
    app.include_router(capabilities_router)
    app.include_router(diagnostics_router)
    app.include_router(plugins_router)
    app.include_router(projects_router)
    app.include_router(roles_router)
    app.include_router(search_router)
    app.include_router(sessions_router)
    app.include_router(turns_router)
    app.include_router(merges_router)
    app.include_router(providers_router)
    app.include_router(secrets_router)
    app.include_router(oauth_router)
    app.include_router(nous_auth_router)
    app.include_router(mcp_router)
    app.include_router(memory_router)
    app.include_router(skills_router)
    app.include_router(evolution_router)
    app.include_router(imports_router)
    app.include_router(system_router)
    app.include_router(system_config_router)

    @app.get("/api/v1/health")
    async def health() -> dict[str, object]:
        """存活探针：返回健康状态、真实进程 PID 与 Sidecar 版本。"""
        return {"status": "ok", "pid": os.getpid(), "version": APP_VERSION}

    return app


app = create_app()
