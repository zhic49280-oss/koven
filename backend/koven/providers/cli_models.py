"""本机 CLI provider 的模型清单：**只列官方文档能核实的 id，查不到就空**。

口径（``docs/design/08_providers_secrets_and_tools.md`` §6.1，CLI 只借模型能力）：

- 登录态来自官方 CLI 自己（``claude`` / ``qwen`` 的登录文件），Koven **不实现**这两家的
  OAuth（没有公开可验证的授权端点，见 :mod:`koven.providers.oauth.registry`）；
- ``models`` 只放**官方文档明确写出的** ``--model`` 取值（别名或完整 API 名），每条都带
  ``source``（文档 URL）与 ``checked_at``（核对日期）。
  文档里没有列表的 CLI（``hermes`` / ``codex`` / ``gemini`` / ``opencode`` / ``aider``）
  **一律空列表**——不猜、不按「看起来像」补；
- 这些 id 只代表「CLI 接受这个名字」，**不发起任何模型调用**去验证可用性；
  真正能不能用由 CLI 在调用时报错（我们照实把错误转出来）；
- 搜索：CLI 自带的搜索工具**不是** Koven 工具。CLI provider 的 ``native_search`` 恒为
  ``False``，搜索走 Koven 自己的搜索路由。

分层：``providers``（第 1 层），只依赖 stdlib。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Final, Mapping

__all__ = [
    "CLI_MODEL_CATALOG",
    "CliModelCatalog",
    "catalog_for",
    "default_model_for",
    "models_for",
]

#: 清单口径版本：官方文档核对日期，来源页更新后应重新核对（不是自动抓取）。
CHECKED_AT: Final[str] = "2026-12-06"


@dataclass(frozen=True, slots=True)
class CliModelCatalog:
    """一个 CLI 的模型清单 + 出处。``models`` 为空表示「官方没有可核实的列表」。"""

    cli_id: str
    models: tuple[str, ...]
    source: str
    #: 未指定模型时用哪个（必须是 ``models`` 里的一项；空清单时为 ``''``）。
    default_model: str = ""
    checked_at: str = CHECKED_AT
    notes: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if self.default_model and self.default_model not in self.models:
            raise ValueError(f"{self.cli_id}: default_model 必须在 models 里")


_CLAUDE = CliModelCatalog(
    cli_id="claude",
    # 别名由 Claude Code 自己解析到当前推荐版本，跨套餐最稳；完整 API 名用于钉版本。
    # 两者都可以直接作为 ``claude --model <x>`` 的取值。
    models=(
        "sonnet",
        "opus",
        "haiku",
        "fable",
        "best",
        "opusplan",
        "sonnet[1m]",
        "opus[1m]",
        "default",
        "claude-sonnet-5-5",
        "claude-opus-5-5",
        "claude-haiku-5-5",
        "claude-fable-5-2",
    ),
    default_model="sonnet",
    source="https://code.claude.com/docs/en/model-config",
    notes=(
        "别名（sonnet/opus/haiku/fable/best/opusplan/…）由 CLI 解析到账户当前的推荐版本；"
        "完整 API 名来自官方 Models overview，用于钉死版本。",
        "旧版本 Claude Code 不支持最新模型时，CLI 会照实报错（如 "
        "\"Claude Code does not support this model\"），我们原样转出。",
    ),
)

_QWEN = CliModelCatalog(
    cli_id="qwen",
    # 官方 Qwen Code 文档里 /auth 自动配置的 Qwen 系模型 id（Coding Plan 一节）。
    models=(
        "qwen3-coder-plus",
        "qwen3-coder-next",
        "qwen3.7-plus",
        "qwen3.6-plus",
        "qwen3.5-plus",
        "qwen3-max-2026-01-23",
    ),
    default_model="qwen3-coder-plus",
    source="https://qwenlm.github.io/qwen-code-docs/en/users/configuration/model-providers/",
    notes=(
        "Qwen 账号订阅登录时，可用模型以 CLI 内 /model 实际列出的为准；"
        "这里只列官方文档明确写出的 id，不做推测。",
        "同一节里的 glm-5 / glm-4.7 / kimi-k2.5 / MiniMax-M2.5 是第三方模型，"
        "不属于 Qwen provider，故不枚举。",
    ),
)

#: 只有官方文档能核实的 CLI 才进这张表；其余 CLI 的 ``models_for`` 返回空元组。
CLI_MODEL_CATALOG: Final[Mapping[str, CliModelCatalog]] = MappingProxyType(
    {catalog.cli_id: catalog for catalog in (_CLAUDE, _QWEN)}
)


def _normalize(cli_id: object) -> str:
    return str(cli_id or "").strip().lower()


def catalog_for(cli_id: object) -> CliModelCatalog | None:
    """按 CLI id 取清单（大小写不敏感）；没有可核实清单返回 ``None``。"""

    return CLI_MODEL_CATALOG.get(_normalize(cli_id))


def models_for(cli_id: object) -> tuple[str, ...]:
    """该 CLI 可核实的模型 id；查不到返回空元组（绝不补默认值）。"""

    catalog = catalog_for(cli_id)
    return catalog.models if catalog is not None else ()


def default_model_for(cli_id: object) -> str:
    """该 CLI 的默认模型 id；没有清单返回空串。"""

    catalog = catalog_for(cli_id)
    return catalog.default_model if catalog is not None else ""
