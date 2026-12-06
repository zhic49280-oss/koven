"""生图工具（``image_generate``）：走 Nous 订阅托管 FAL / Krea / Portal 三条通道。

与 :mod:`koven.tools.web_tools` 同一模式：本模块只做「模型侧封装」，真正的
HTTP 提交/轮询/取图在 :class:`koven.integrations.managed_tools.NousManagedTools`，
失败一律返回带稳定 ``error_code`` 的结构化结果，绝不冒泡 ``httpx`` 异常。

硬约束：

1. **不编图片**：网关没给出任何图片 URL → ``MANAGED_IMAGE_EMPTY``，不返回占位图；
2. **未接线要说清楚**：没有 Nous 登录态 → ``MANAGED_NO_TOKEN``（提示登录 Portal），
   目录外/未接线的模型 → ``IMAGE_MODEL_UNSUPPORTED`` / ``MANAGED_BACKEND_UNSUPPORTED``（501）；
3. **参数来自真实目录**：``aspect_ratio`` 只在模型目录声明了尺寸映射时才映射成该后端的
   尺寸字段，模型不支持的尺寸直接 ``IMAGE_BAD_ASPECT_RATIO``。

角色：``roles=("backend", "frontend")``——生图会产生费用，只读/审计角色拿不到。
依赖注入：``ToolContext.extras["managed_tools"]``（别名 ``managed_gateway``）
优先；测试可塞假客户端，因此不触网。
"""

from __future__ import annotations

import logging
from typing import Any, Mapping

from koven.integrations import managed_tools
from koven.integrations.managed_tools import (
    IMAGE_BACKENDS,
    ManagedToolError,
    NousManagedTools,
)
from koven.runtime.interfaces import ToolExecutionResult
from koven.storage.config_store import ConfigStore
from koven.storage.paths import AppPaths
from koven.tools.base import ToolContext, ToolSpec, activity_kind_for

__all__ = ["SPECS", "execute"]

_LOGGER = logging.getLogger("koven.tools.image_tools")

#: 生图配置落点（与 ``api/images.py`` 同一个文件，避免两处真相）。
IMAGE_CONFIG_FILE = "image_gen.json"

SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="image_generate",
        description=(
            "用 Nous 订阅托管的 FAL / Krea / Portal 通道生成图片。需要已登录 Nous Portal；"
            "返回真实图片 URL 列表，网关没给图片时返回结构化错误（不会返回占位图）。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "图片描述（必填）"},
                "model": {
                    "type": "string",
                    "description": "目录里的模型 id（fal-ai/…、krea-…、portal 的 provider/model）；"
                    "不传时取 config/image_gen.json 的 model 或当前后端的默认模型",
                },
                "aspect_ratio": {
                    "type": "string",
                    "enum": ["landscape", "square", "portrait"],
                    "description": "画幅比例（模型支持时才映射尺寸）",
                },
            },
            "required": ["prompt"],
            "additionalProperties": False,
        },
        write=False,
        roles=("backend", "frontend"),
        # chat 模式的工具预算固定 13/14 个（上下文成本），生图只在协作/目标/批处理
        # 下发给模型；聊天里仍可通过 REST ``POST /api/v1/image/generate`` 使用。
        modes=("collab", "goal", "batch"),
    ),
)


def _error(name: str, code: str, message: str, *, hint: str = "", meta: Mapping[str, Any] | None = None) -> ToolExecutionResult:
    text = f"[{code}] {message}" + (f"\n提示：{hint}" if hint else "")
    return ToolExecutionResult(
        tool_name=name,
        ok=False,
        content=text,
        error_code=code,
        activity_kind=activity_kind_for(name),
        meta=dict(meta or {}),
    )


def _config() -> dict[str, Any]:
    try:
        return ConfigStore(AppPaths()).read(IMAGE_CONFIG_FILE)
    except Exception:  # noqa: BLE001 - 配置读不了按「未选择」处理
        _LOGGER.warning("读取 %s 失败，使用默认生图模型", IMAGE_CONFIG_FILE, exc_info=True)
        return {}


async def _refresh_nous_token() -> Any:
    """401 时刷新一次（唯一实现仍在 ``providers.oauth.service``）。"""

    from koven.providers.oauth import service  # noqa: PLC0415 - 避免导入期拉起 OAuth

    return await service.refresh_credentials("nous")


def _build_client() -> NousManagedTools:
    """生产客户端：DPAPI 保险库里的 ``nous:access_token`` + OAuth 刷新钩子。

    注意：工具层（第 3 层）不能 import ``api``（第 4 层），因此这里直接用
    ``integrations.managed_tools`` + ``providers.vault`` 组装。
    """

    from koven.providers.vault import create_default_vault  # noqa: PLC0415

    try:
        vault = create_default_vault(AppPaths())
    except Exception:  # noqa: BLE001 - DPAPI 不可用时按未登录处理
        _LOGGER.warning("创建凭据库失败，生图按未登录处理", exc_info=True)
        vault = None
    return NousManagedTools(vault=vault, refresher=_refresh_nous_token)


def _resolve_client(ctx: ToolContext) -> Any:
    extras = ctx.extras or {}
    for key in ("managed_tools", "managed_gateway"):
        candidate = extras.get(key)
        if candidate is not None:
            return candidate
    return _build_client()


def _model(requested: str, config: dict[str, Any]) -> str:
    """生效模型：入参 > ``config/image_gen.json`` 的 model > 当前后端默认模型。"""

    return (
        str(requested or "").strip()
        or str(config.get("model") or "").strip()
        or managed_tools.image_default_model(str(config.get("backend") or ""))
    )


async def execute(ctx: ToolContext, name: str, args: Mapping[str, Any]) -> ToolExecutionResult:
    """只处理 ``image_generate``；其它工具名返回 ``TOOL_NOT_FOUND``。"""

    if name != "image_generate":
        return ToolExecutionResult(
            tool_name=name,
            ok=False,
            content=f"[TOOL_NOT_FOUND] {name} 不在 image_tools 的 SPECS 中",
            error_code="TOOL_NOT_FOUND",
        )

    prompt = str(args.get("prompt") or "").strip()
    if not prompt:
        return _error(name, "BAD_PROMPT", "生图提示词不能为空", hint="传入非空的 prompt。")
    config = _config()
    model = _model(str(args.get("model") or ""), config)
    ratio = str(args.get("aspect_ratio") or "").strip().lower()
    client = _resolve_client(ctx)

    backend = client.image_model_backend(model) if hasattr(client, "image_model_backend") else ""
    if hasattr(client, "ready") and not client.ready():
        return _error(
            name,
            "MANAGED_NO_TOKEN",
            "生图通道未接线：未登录 Nous Portal（nous:access_token 不存在）",
            hint="先在设置里登录 Nous Portal，或改用已配置的模型服务。",
            meta={"model": model, "provider": "nous"},
        )
    if hasattr(client, "image_model_backend") and not backend:
        # 目录外的模型 id 不瞎猜后端，直接报 501 口径的结构化错误。
        return _error(
            name,
            "IMAGE_MODEL_UNSUPPORTED",
            f"生图模型 {model} 不在真实目录里（不编造 model id）",
            hint="从 GET /api/v1/image/models 的 models 里选一个（backend=fal/krea/portal）。",
            meta={"model": model},
        )
    if backend and not bool(IMAGE_BACKENDS.get(backend, {}).get("supported")):
        return _error(
            name,
            "MANAGED_BACKEND_UNSUPPORTED",
            f"模型 {model} 需要 {backend} 后端，尚未接线",
            hint="换成已接线后端的模型（见 /api/v1/image/models）。",
            meta={"model": model, "backend": backend},
        )

    try:
        result = await client.generate_image(prompt, model=model, aspect_ratio=ratio)
    except ManagedToolError as exc:
        return _error(
            name,
            exc.code,
            exc.message,
            hint=exc.hint,
            meta={"model": model, "upstream_status": exc.http_status},
        )
    except Exception as exc:  # noqa: BLE001 - 兜底：不让 httpx 异常冒到循环层
        _LOGGER.warning("image_generate 未预期异常：%s", exc, exc_info=True)
        return _error(name, "IMAGE_FAILED", f"生图失败：{type(exc).__name__}: {exc}", meta={"model": model})

    images = [str(item) for item in (result.get("images") or []) if str(item).strip()]
    if not images:
        # 网关 200 但没有图：如实报错，绝不回占位图。
        return _error(name, "MANAGED_IMAGE_EMPTY", "网关返回成功但没有图片 URL", meta={"model": model})

    meta = {
        "model": result.get("model") or model,
        "backend": result.get("backend") or backend,
        "provider": result.get("provider") or "nous",
        "request_id": result.get("request_id") or "",
        "images": images,
        "aspect_ratio": ratio,
    }
    lines = [f"已生成 {len(images)} 张图（model={meta['model']}）"]
    for index, url in enumerate(images, start=1):
        lines.append(f"{index}. {url}")
    return ToolExecutionResult(
        tool_name=name,
        ok=True,
        content="\n".join(lines),
        activity_kind=activity_kind_for(name),
        meta=meta,
    )
