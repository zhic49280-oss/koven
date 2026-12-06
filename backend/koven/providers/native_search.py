"""``web.search_backend`` 的唯一解析点（原生搜索开关）。

语义：当后端是 :data:`openai-native` 时，**由供应商自己**执行网页搜索
（Responses 端点的 ``{"type": "web_search"}`` 工具），Koven 不再把同名客户端
工具塞进同一份请求——否则同一轮里会同时出现「服务端搜索」和「客户端 web_search
函数」，模型两边都调、结果重复且计费翻倍。

支持的配置写法（三者等价，按顺序取第一个非空值）：

- ``web.search_backend: openai-native``（设置页/``config.yaml`` 的扁平键）；
- ``web.search.backend: openai-native``（历史上按层嵌套的写法）；
- 直接传字符串 ``"openai-native"``（调用方已解析好）。

分层：``providers``（第 1 层），只依赖标准库；不 import storage/api。
"""

from __future__ import annotations

from typing import Any, Final, Mapping

__all__ = [
    "NATIVE_SEARCH_BACKENDS",
    "is_native_backend",
    "native_search_backend",
    "native_web_search_enabled",
    "search_backend",
]

#: 由供应商侧执行搜索的后端名。目前只有 ChatGPT Codex / OpenAI Responses。
NATIVE_SEARCH_BACKENDS: Final[tuple[str, ...]] = ("openai-native",)


def _get(node: Any, key: str) -> Any:
    """同时支持 Mapping 与 pydantic/对象属性（``AppConfig``）。"""

    if node is None:
        return None
    if isinstance(node, Mapping):
        return node.get(key)
    return getattr(node, key, None)


def search_backend(config: Any) -> str:
    """从配置里取出搜索后端名（空串 = 未配置）。"""

    if isinstance(config, str):
        return config.strip().lower()
    web = _get(config, "web")
    if web is None:
        return ""
    flat = str(_get(web, "search_backend") or "").strip().lower()
    if flat:
        return flat
    nested = str(_get(_get(web, "search"), "backend") or "").strip().lower()
    return nested


def is_native_backend(value: Any) -> bool:
    """该后端名是否代表「供应商原生搜索」。"""

    return str(value or "").strip().lower() in NATIVE_SEARCH_BACKENDS


def native_search_backend(config: Any) -> str:
    """配置里的原生搜索后端名；不是原生后端时返回空串（可直接传给网关）。"""

    backend = search_backend(config)
    return backend if is_native_backend(backend) else ""


def native_web_search_enabled(config: Any) -> bool:
    """``web.search_backend=openai-native`` 时为 ``True``。"""

    return is_native_backend(search_backend(config))
