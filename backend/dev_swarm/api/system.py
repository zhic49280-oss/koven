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
}


class SystemPathsOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    home: str
    config_dir: str
    skills_dir: str
    logs_dir: str
    db_dir: str
    seeded: list[str]


class OpenDirIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    which: str


def _paths() -> AppPaths:
    return AppPaths()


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
    target = Path(getattr(paths, attribute))
    target.mkdir(parents=True, exist_ok=True)
    try:
        reveal(target)
    except OSError as exc:  # pragma: no cover - 桌面环境缺失
        raise HTTPException(
            status_code=500,
            detail={"code": "OPEN_FAILED", "message": f"打不开目录：{exc}"},
        ) from exc
    return {"ok": True, "path": str(target)}
