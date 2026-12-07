"""最小 FastAPI 应用（Sidecar 的 HTTP 适配层）。

P1-01 落地 ``GET /api/v1/health``；P1-04 在其上挂载：

- :class:`koven.api.auth.BearerAuthMiddleware`：``/api/v1/*`` 统一鉴权，
  ``/api/v1/health`` 永远豁免（Electron 主进程用它确认 ``READY`` 端口可用）；
- ``POST /api/v1/auth/ws-ticket``：签发一次性 30s WS ticket；
- ``/ws/events``：ticket 鉴权的实时事件 WebSocket。

分层：``api`` 层（见 docs/ARCHITECTURE.md §2），不得出现 SQL / subprocess /
文件读写；这里只有路由适配。
"""

from __future__ import annotations

from contextlib import asynccontextmanager
import os
import threading

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from koven.api.attachments import router as attachments_router
from koven.api.approvals import router as approvals_router
from koven.api.auth import BearerAuthMiddleware
from koven.api.auth import router as auth_router
from koven.api.capabilities import router as capabilities_router
from koven.api.cards import router as cards_router
from koven.api.diagnostics import router as diagnostics_router
from koven.api.evolution import router as evolution_router
from koven.api.imports import router as imports_router
from koven.api.mcp import router as mcp_router
from koven.api.memory import router as memory_router
from koven.api.images import router as images_router
from koven.api.merges import router as merges_router
from koven.api.models import router as models_router
from koven import __version__
from koven.api.nous_auth import router as nous_auth_router
from koven.api.notifications import router as notifications_router
from koven.api.oauth import router as oauth_router
from koven.api.plugins import router as plugins_router
from koven.api.projects import router as projects_router
from koven.api.providers import router as providers_router
from koven.api.roles import router as roles_router
from koven.api.search import router as search_router
from koven.api.secrets import router as secrets_router
from koven.api.session_diff import router as session_diff_router
from koven.api.session_export import router as session_export_router
from koven.api.sessions import router as sessions_router
from koven.api.session_bulk import router as session_bulk_router
from koven.api.session_maintenance import router as session_maintenance_router
from koven.api.session_usage import router as session_usage_router
import traceback
from pathlib import Path
from datetime import datetime, timezone

from fastapi import Request
from fastapi.responses import JSONResponse

from koven.storage.paths import default_home

from koven.api.skills import router as skills_router
from koven.api.turns import router as turns_router
from koven.api.system import router as system_router
from koven.api.system_config import router as system_config_router
from koven.api.team import router as team_router
from koven.api.updates import router as updates_router
from koven.api.web_ui import mount_web_ui
from koven.api.ws import router as ws_router

#: Sidecar 版本串：与 ``koven --version`` 同源（``koven.__version__``）。
#: 之前写死 "0.1.0-dev"，导致关于页与健康检查永远显示 0.1.0。
APP_VERSION = __version__

#: 允许跨域的页面 origin（唯一事实源，测试直接引用本常量）。
#: - dev：``http://localhost:5173`` / ``http://127.0.0.1:5173``（electron-vite HMR 端口可变）
#: - 打包态：``file://`` 页面发出的 ``Origin: null``
#: 之外的 origin（含 ``https://evil.example``）一律不回 ACAO。
CORS_ALLOW_ORIGIN_REGEX = r"^(http://(localhost|127\.0\.0\.1)(:\d+)?|null)$"


def _record_engine_error(request: Request, exc: Exception) -> Path:
    """把未处理异常追加到 ``<home>/logs/engine.log``，返回日志路径。

    只记 method / path / query 与 traceback，**不记请求体与头部**（里面可能有密钥）。
    """

    home = default_home()
    log_dir = home / "logs"
    log_path = log_dir / "engine.log"
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        query = request.url.query
        head = f"[{stamp}] {request.method} {request.url.path}"
        if query:
            head += f"?{query}"
        body = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        with log_path.open("a", encoding="utf-8") as handle:
            handle.write(head + "\n" + body + "\n")
    except OSError:
        # 日志写不进去也不能把原始错误吞掉：至少回落到 stderr。
        traceback.print_exception(type(exc), exc, exc.__traceback__)
    return log_path


def _background_refresh_model_catalog() -> None:
    """启动时先探测本机免密钥推理服务，再后台刷新过期的 ``model_catalog.json``；失败静默忽略。"""

    try:
        from koven.providers.local_discovery import discover_local_providers

        discover_local_providers()
    except Exception:  # noqa: BLE001 - 本机服务探测失败绝不影响服务可用性
        pass

    try:
        from koven.providers import model_metadata
        from koven.providers.store import ProviderStore
        from koven.storage import model_catalog

        if not model_catalog.refresh_needed():
            return
        store = ProviderStore()
        targets = model_metadata.targets_from_configs(store.configs(), store.vault)
        if targets:
            model_metadata.refresh(targets, "all")
    except Exception:  # noqa: BLE001 - 后台元数据刷新失败绝不影响服务可用性
        return


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        threading.Thread(
            target=_background_refresh_model_catalog,
            name="koven-model-catalog-refresh",
            daemon=True,
        ).start()
    yield


def create_app() -> FastAPI:
    """构造 Sidecar 应用实例（工厂函数，便于测试与后续路由挂载）。"""
    app = FastAPI(
        title="Koven Desktop Sidecar",
        version=APP_VERSION,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=_lifespan,
    )
    # 先装中间件再挂路由：所有 /api/v1/*（health 除外）都过 Bearer 校验。
    app.add_middleware(BearerAuthMiddleware)
    # CORS 必须**后**加：Starlette 把后加的中间件放在最外层，于是 OPTIONS 预检
    # 在 BearerAuthMiddleware 之前返回 200，不会被 401 拦掉（浏览器因此不会回放
    # 真实请求）。顺序反了 = 预检 401 = 首屏「连接不上本地服务」。
    #
    # 安全边界：CORS 只是**浏览器**策略，不是鉴权。放开 localhost / file:// 的
    # origin 只决定浏览器是否把响应交给页面脚本；真正的门仍是 Bearer token——
    # 它只存在于主进程内存，经 preload IPC（``koven.engine``）交给受信任渲染层，
    # 任意外部网页拿不到，也就无法伪造请求。因此这里**不放宽** token 校验，并
    # ``allow_credentials=False``（不携带 cookie，避免跨源可读同源会话）。
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[],  # 只认正则；空列表确保不会退化成 "*" 通配
        allow_origin_regex=CORS_ALLOW_ORIGIN_REGEX,
        allow_methods=["*"],
        allow_headers=["*"],
        allow_credentials=False,
        max_age=600,
    )
    app.include_router(auth_router)
    app.include_router(ws_router)
    app.include_router(attachments_router)
    app.include_router(capabilities_router)
    app.include_router(diagnostics_router)
    app.include_router(plugins_router)
    app.include_router(projects_router)
    app.include_router(roles_router)
    app.include_router(team_router)
    app.include_router(search_router)
    app.include_router(images_router)
    app.include_router(sessions_router)
    app.include_router(session_bulk_router)
    app.include_router(cards_router)
    app.include_router(session_diff_router)
    app.include_router(session_export_router)
    app.include_router(session_usage_router)
    app.include_router(session_maintenance_router)
    app.include_router(turns_router)
    app.include_router(merges_router)
    app.include_router(models_router)
    app.include_router(providers_router)
    app.include_router(secrets_router)
    app.include_router(oauth_router)
    app.include_router(nous_auth_router)
    app.include_router(mcp_router)
    app.include_router(memory_router)
    app.include_router(skills_router)
    app.include_router(evolution_router)
    app.include_router(imports_router)
    app.include_router(notifications_router)
    app.include_router(approvals_router)
    app.include_router(system_router)
    app.include_router(system_config_router)
    app.include_router(updates_router)

    @app.exception_handler(Exception)
    async def _unhandled_error(request: Request, exc: Exception) -> JSONResponse:
        """未处理异常：写日志 + 返回可读 detail（不要只给一句 Internal Server Error）。

        真机（2026-12-05）：开发模式发一条对话后 UI 只显示 `Internal Server Error`，
        引擎 stderr 只在崩溃时落盘、正常运行时没有日志，**无法定位**。这里把
        method/path/query + traceback 追加到 ``<home>/logs/engine.log``，并把日志路径
        放进 ``detail.hint``，UI 能直接告诉用户去哪儿看。
        """

        log_path = _record_engine_error(request, exc)
        return JSONResponse(
            status_code=500,
            content={
                "detail": {
                    "code": "INTERNAL",
                    "message": "服务内部错误，详情已写入日志",
                    "hint": str(log_path),
                }
            },
        )

    @app.get("/api/v1/health")
    async def health() -> dict[str, object]:
        """存活探针：返回健康状态、真实进程 PID 与 Sidecar 版本。"""
        return {
            "status": "ok",
            "pid": os.getpid(),
            "version": APP_VERSION,
            "web_ui": bool(getattr(app.state, "web_ui_mounted", False)),
        }

    app.state.web_ui_mounted = mount_web_ui(app)

    return app


app = create_app()
