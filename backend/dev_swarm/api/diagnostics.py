"""诊断包下载接口（B-B4）。

``GET /api/v1/diagnostics/export`` 返回一个 **本机生成** 的 zip：

- 系统/版本信息；
- 最近日志尾部（``backend.log`` / ``renderer-crash.log`` / ``sidecar-crash.log``，已脱敏）；
- 数据库迁移版本；
- 内置能力探测结果。

安全边界：只读、白名单、内存组装；不含 ``.env`` / 密钥库 / 会话内容。文件读取与 zip
组装全部在 ``core.diagnostics``（core 层），本层只做 HTTP 映射与线程隔离。
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Response

from dev_swarm.api.capabilities import builtin_probe_snapshot
from dev_swarm.core.diagnostics import build_diagnostics_archive

__all__ = ["router"]

router = APIRouter(prefix="/api/v1/diagnostics", tags=["diagnostics"])


@router.get("/export")
async def export_diagnostics() -> Response:
    """生成并返回诊断 zip；Content-Disposition 给出可直接保存的文件名。"""

    capabilities = await asyncio.to_thread(builtin_probe_snapshot)
    filename, payload = await asyncio.to_thread(
        build_diagnostics_archive,
        capabilities=capabilities,
    )
    return Response(
        content=payload,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
            "X-Koven-Diagnostics": "1",
        },
    )
