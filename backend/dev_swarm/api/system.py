"""用户可见目录：告诉界面「配置/技能/日志/数据库」到底在磁盘哪儿，并能一键打开。

对齐 Codex / Hermes 的体感：配置不该藏在安装包的 ``_internal`` 里。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Final

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict

from dev_swarm.storage.paths import AppPaths
from dev_swarm.storage.reveal import reveal
from dev_swarm.storage.seed import seed_user_config

router = APIRouter(prefix="/api/v1/system", tags=["system"])

#: 允许从界面直接打开的目录（白名单，禁止任意路径）。
OPENABLE: Final[dict[str, str]] = {
    "config": "config_dir",
    "skills": "skills_dir",
    "logs": "logs_dir",
    "db": "db_dir",
    "home": "root",
    # 扩展中心（插件）与无项目会话（工作区）需要直接打开这两个目录。
    "plugins": "plugins_dir",
    "workspaces": "workspaces_dir",
    "runtime": "runtime_dir",
}

#: AppPaths 暂未提供 property 的目录：属性名 → 数据根下的子目录名。
#: 这样 paths.py 后续补上同名 property 时无需改动本模块。
_ROOT_SUBDIRS: Final[dict[str, str]] = {
    "plugins_dir": "plugins",
    "workspaces_dir": "workspaces",
    "runtime_dir": "runtime",
}


class SystemPathsOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    home: str
    config_dir: str
    skills_dir: str
    logs_dir: str
    db_dir: str
    seeded: list[str]
    # 新增目录保持可选，避免旧前端读到多余字段时出错。
    plugins_dir: str | None = None
    workspaces_dir: str | None = None
    runtime_dir: str | None = None


class OpenDirIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    which: str


def _paths() -> AppPaths:
    return AppPaths()


def _resolve_openable(paths: AppPaths, attribute: str) -> Path:
    """把 OPENABLE 的属性名解析成真实目录。

    优先读 ``AppPaths`` 上的同名 property；暂未提供时回落到 ``root/<子目录>``
    （例如 plugins/workspaces/runtime），并复用路径逃逸校验。
    """
    value = getattr(paths, attribute, None)
    if value is not None:
        return Path(value)
    return paths.resolve_inside(paths.root / _ROOT_SUBDIRS[attribute])


@router.get("/ping")
async def system_ping() -> dict[str, Any]:
    """带鉴权的存活探测。

    为什么不用 ``/health``：那条路径在中间件里**永久豁免**鉴权，错误 Token 也会
    拿到 200，设置页「测试连接」就永远发现不了 Key 填错。这里走正常 Bearer 校验。
    """

    return {"ok": True, "service": "koven-sidecar"}


@router.get("/paths", response_model=SystemPathsOut)
async def system_paths() -> SystemPathsOut:
    paths = _paths()
    seeded = seed_user_config(paths)
    return SystemPathsOut(
        home=str(paths.root),
        config_dir=str(paths.config_dir),
        skills_dir=str(paths.skills_dir),
        logs_dir=str(paths.logs_dir),
        db_dir=str(paths.db_dir),
        plugins_dir=str(_resolve_openable(paths, "plugins_dir")),
        workspaces_dir=str(_resolve_openable(paths, "workspaces_dir")),
        runtime_dir=str(_resolve_openable(paths, "runtime_dir")),
        seeded=seeded,
    )


@router.post("/open-dir")
async def open_dir(payload: OpenDirIn) -> dict[str, Any]:
    attribute = OPENABLE.get(str(payload.which or "").strip().lower())
    if attribute is None:
        raise HTTPException(
            status_code=400,
            detail={"code": "UNKNOWN_DIR", "message": f"不支持打开：{payload.which}"},
        )
    paths = _paths()
    target = _resolve_openable(paths, attribute)
    try:
        # 首次使用插件/工作区时目录还不存在：先补一个空目录再打开，别让用户看到 500。
        target.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise HTTPException(
            status_code=500,
            detail={"code": "MKDIR_FAILED", "message": f"创建目录失败：{exc}"},
        ) from exc
    try:
        reveal(target)
    except OSError as exc:  # pragma: no cover - 桌面环境缺失
        raise HTTPException(
            status_code=500,
            detail={"code": "OPEN_FAILED", "message": f"打不开目录：{exc}"},
        ) from exc
    return {"ok": True, "path": str(target)}
