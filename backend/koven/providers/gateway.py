"""多模型供应商网关（05 P3-02 + A-010）。

- 路由：按 provider_id / 默认首个启用供应商选择适配器；
- 退避：429 / 5xx / 超时按 0.5s、1s、2s 指数退避（±20% jitter），最多 3 次；
- 超窗：``CONTEXT_WINDOW_EXCEEDED`` 可注入 ``on_context_overflow`` 钩子，压缩后
  重试一次；没有钩子时立即失败（重试同一份超长请求只会继续烧配额）；
- 降级：重试耗尽后切 fallback_provider_id + fallback_model，并发 llm.fallback.used；
- 记账：每次 HTTP 调用（含失败）回调 recorder 写一行 llm_requests（token/耗时）；
- 成本：成功调用按单价回调 cost_sink（生产接 SwarmDB.add_cost_entry）。

本层是第 1 层，禁止 import core/runtime/api：落库、事件与压缩都通过注入的
回调完成（``on_context_overflow`` 由 runtime 层绑定到自己的 compactor）。
"""

from __future__ import annotations

import asyncio
import inspect
import os
import random
import time
from typing import Any, AsyncIterator, Awaitable, Callable, Mapping, Protocol, Sequence, runtime_checkable

import httpx

from .adapters.anthropic_adapter import AnthropicAdapter
from .adapters.cli_adapter import CLI_AGENT_TYPES, CliAgentAdapter
from .adapters.codex_responses import CodexResponsesAdapter
from .adapters.gemini_adapter import GeminiAdapter
from .adapters.openai_compat import OpenAICompatAdapter
from .cli_agent import find_spec as find_cli_spec
from .cli_agent import scan_cli
from .cli_models import catalog_for
from .codex import CODEX_PROVIDER_TYPE, CodexAuthError, model_catalog as codex_model_catalog, read_auth
from .errors import RETRYABLE_CODES, LLMError, LLMErrorCode, classify
from .reasoning import normalize_reasoning_effort

from .types import CHUNK_USAGE, NormalizedChunk, ProviderConfig, TokenUsage
from .usage_hooks import emit_provider_usage
from .vault import SecretVault

#: 传输层错误：重试前必须换新连接，否则会一直打在同一条死 keep-alive 上。
_TRANSPORT_CODES = frozenset({LLMErrorCode.NETWORK_TIMEOUT})

__all__ = ["LLMGateway", "LLMRequestSink", "ContextOverflowHook", "DEFAULT_BACKOFF_S", "DEFAULT_JITTER_RATIO"]

DEFAULT_BACKOFF_S = (0.5, 1.0, 2.0)
#: 退避抖动幅度：``delay * (1 ± ratio)``。防止多 worker 同一秒一起重试（thundering herd）。
DEFAULT_JITTER_RATIO = 0.2

#: 超窗压缩钩子签名：``(messages, error) -> 压缩后的 messages``（可为 awaitable）。
ContextOverflowHook = Callable[
    [Sequence[Mapping[str, Any]], "LLMError"],
    Any | Awaitable[Sequence[Mapping[str, Any]]],
]



@runtime_checkable
class LLMRequestSink(Protocol):
    def __call__(self, **row: Any) -> Any:
        """接收 llm_requests 行（关键字参数与 ``SwarmDB.add_llm_request`` 对齐）。"""
        ...


class LLMGateway:
    def __init__(
        self,
        providers: Sequence[ProviderConfig],
        *,
        vault: SecretVault | None = None,
        http_client: httpx.AsyncClient | None = None,
        http_client_factory: Callable[[], httpx.AsyncClient] | None = None,
        recorder: LLMRequestSink | Callable[..., Any] | None = None,
        emit: Callable[[str, dict[str, Any]], Any] | None = None,
        cost_sink: Callable[..., Any] | None = None,
        sleep: Callable[[float], Any] | None = None,
        backoff_s: Sequence[float] = DEFAULT_BACKOFF_S,
        max_attempts: int = 3,
        jitter_ratio: float = DEFAULT_JITTER_RATIO,
        rng: Callable[[], float] | None = None,
        on_context_overflow: ContextOverflowHook | None = None,
        max_context_compactions: int = 1,
        usage_sink: Callable[..., Any] | None = None,
        web_search_backend: str = "",
    ) -> None:
        self._providers = [p for p in providers if p.id]
        self._vault = vault
        self._client = http_client
        self._client_factory = http_client_factory
        #: 外部注入的单连接（测试）无法重建，重置时保持原状。
        self._injected_client = http_client is not None
        self._recorder = recorder
        self._emit = emit
        self._cost_sink = cost_sink
        self._sleep = sleep or asyncio.sleep
        self._backoff = tuple(float(x) for x in backoff_s) or DEFAULT_BACKOFF_S
        self._max_attempts = max(1, int(max_attempts))
        self._jitter_ratio = min(1.0, max(0.0, float(jitter_ratio)))
        self._rng = rng or random.random
        self._on_context_overflow = on_context_overflow
        self._max_context_compactions = max(0, int(max_context_compactions))
        self._usage_sink = usage_sink
        #: ``web.search_backend``：``openai-native`` 时 Codex Responses 用服务端搜索。
        self._web_search_backend = str(web_search_backend or "").strip().lower()
    # ---- 配置与解析 -------------------------------------------------
    def providers(self) -> list[ProviderConfig]:
        return list(self._providers)

    def provider(self, provider_id: str = "") -> ProviderConfig:
        if provider_id:
            for item in self._providers:
                if item.id == provider_id:
                    return item
            raise LLMError(LLMErrorCode.MODEL_NOT_FOUND, f"未知供应商 {provider_id}")
        for item in self._providers:
            if item.enabled:
                return item
        if self._providers:
            return self._providers[0]
        raise LLMError(LLMErrorCode.UNKNOWN, "尚未配置任何模型供应商")

    def _api_key(self, provider: ProviderConfig) -> str:
        if self._vault is not None:
            try:
                key = self._vault.get(provider.vault_ref)
                if key:
                    return key
            except Exception:
                pass
        # 保险库没有就退回环境变量（`<ID>_API_KEY`）：`koven setup` 会把项目 `.env`
        # 里已有的厂商密钥带过来，用户不必在设置里重填一遍。
        return os.environ.get(f"{provider.id.upper().replace('-', '_')}_API_KEY", "").strip()

    def _cfg(
        self,
        provider: ProviderConfig,
        model: str,
        max_tokens,
        temperature,
        reasoning_effort: str | None = None,
    ) -> dict[str, Any]:
        if provider.type == "cli_worker":
            # B-D8b：卡片执行器只能经 CliWorkerRunner 跑卡片，不参与对话流式协议。
            raise LLMError(
                LLMErrorCode.UNKNOWN,
                f"供应商 {provider.id} 是 cli_worker（卡片执行器），不能作为对话/单轮推理后端；"
                "问答请用 type=cli_agent",
            )
        chosen = model or provider.default_model or (provider.models[0] if provider.models else "")
        if not chosen and provider.type not in CLI_AGENT_TYPES:
            raise LLMError(LLMErrorCode.MODEL_NOT_FOUND, f"供应商 {provider.id} 未配置模型")
        api_key = self._api_key(provider)
        codex_account_id = ""
        if provider.type == CODEX_PROVIDER_TYPE:
            # 保险库/环境变量里显式配了令牌就用它；否则只读本机 codex login 的
            # auth.json（订阅令牌，不刷新、不写回）。
            if not api_key:
                try:
                    auth = read_auth()
                except CodexAuthError as exc:
                    raise LLMError(
                        LLMErrorCode.AUTH_FAILED,
                        f"{exc.message}",
                        provider=provider.id,
                        model=chosen,
                    ) from exc
                api_key = auth.access_token
                codex_account_id = auth.account_id
        return {
            "provider": provider.id,
            "type": provider.type,
            "api_key": api_key,
            "base_url": provider.base_url,
            "model": chosen,
            "cli_id": provider.cli_id,
            "timeout_s": provider.timeout_s,
            "extra_headers": dict(provider.extra_headers),
            "input_rate": provider.input_rate,
            "output_rate": provider.output_rate,
            "max_tokens": max_tokens,
            "temperature": temperature,
            # 原样交给适配器；非法/空值由 providers.reasoning 归一化成「不传」，
            # 绝不在这里补 medium 默认档位。
            "reasoning_effort": normalize_reasoning_effort(reasoning_effort),
            # ``web.search_backend`` 原样透传给适配器：只有 Codex Responses 认这个开关。
            "web_search_backend": self._web_search_backend,
            "codex_account_id": codex_account_id,
        }

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            factory = self._client_factory
            self._client = factory() if factory is not None else httpx.AsyncClient()
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def _reset_http(self) -> None:
        """丢弃连接池：传输层错误后重试必须换新连接。

        httpx 的连接池会复用 keep-alive 连接；对端已关闭时，后续请求在
        ``LocalProtocolError``/``RemoteProtocolError`` 上立刻失败，退避重试
        仍打在同一条死连接上（实测 3 次各 ~100ms 全败，卡被标 NETWORK_TIMEOUT）。
        """
        if self._injected_client and self._client_factory is None:
            return
        await self.aclose()

    def _adapter(self, cfg: Mapping[str, Any]) -> Any:
        kind = str(cfg.get("type") or "openai").lower()
        if kind in CLI_AGENT_TYPES:
            # 本机 CLI 单轮后端（B-D8a）：无工具，tools 非空会在适配器里被拒。
            return CliAgentAdapter(cfg)
        if kind in ("openai", "openai_compat", "openai_compatible", "deepseek", "azure_openai"):
            return OpenAICompatAdapter(self._http())
        if kind == CODEX_PROVIDER_TYPE:
            return CodexResponsesAdapter(self._http())
        if kind == "anthropic":
            return AnthropicAdapter(self._http())
        if kind == "gemini":
            return GeminiAdapter(self._http())
        raise LLMError(LLMErrorCode.UNKNOWN, f"不支持的供应商协议 {kind}")

    def _record(self, **row: Any) -> None:
        if self._recorder is None:
            return
        try:
            self._recorder(**row)
        except Exception:  # 记账失败不能打断流式输出，但也不伪造成功
            return

    def _emit_event(self, event_type: str, payload: dict[str, Any]) -> None:
        if self._emit is None:
            return
        try:
            self._emit(event_type, payload)
        except Exception:
            return

    def _report_usage(
        self,
        *,
        cfg: Mapping[str, Any],
        usage: TokenUsage,
        session_id: str,
        run_id: str,
        purpose: str,
    ) -> None:
        """把一次**成功**调用回报的真实 usage 广播给旁路计量（落 usage 锚点）。

        - 只广播 ``prompt_tokens > 0`` 且带会话 id 的调用：没有真实用量 / 不属于
          任何会话（``probe`` 之类）时落锚只会编数；
        - 先调注入的 ``usage_sink``，再广播给 ``providers.usage_hooks`` 注册表
          （``core.token_meter`` 在那里登记了默认落锚点）；
        - 全程 fire-and-forget：任何异常都吞掉，正文流不受影响。
        """
        if int(usage.prompt_tokens) <= 0 or not str(session_id or "").strip():
            return
        payload = {
            "session_id": str(session_id),
            "provider": str(cfg.get("provider") or ""),
            "model": str(cfg.get("model") or ""),
            "purpose": str(purpose or ""),
            "run_id": str(run_id or ""),
            "prompt_tokens": int(usage.prompt_tokens),
            "completion_tokens": int(usage.completion_tokens),
            "cached_tokens": int(usage.cached_tokens),
        }
        if self._usage_sink is not None:
            try:
                self._usage_sink(**payload)
            except Exception:  # noqa: BLE001 - 旁路计量失败必须静默
                pass
        emit_provider_usage(**payload)

    @staticmethod
    def _cost_usd(cfg: Mapping[str, Any], usage: TokenUsage) -> float:
        in_rate = cfg.get("input_rate")
        out_rate = cfg.get("output_rate")
        if in_rate is None or out_rate is None:
            return 0.0
        return (
            usage.prompt_tokens / 1_000_000.0 * float(in_rate)
            + usage.completion_tokens / 1_000_000.0 * float(out_rate)
        )

    def _bill(self, cfg, usage: TokenUsage, *, session_id: str, run_id: str, card_id: str) -> None:
        if self._cost_sink is None or usage.total_tokens <= 0:
            return
        try:
            self._cost_sink(
                session_id=session_id,
                run_id=run_id,
                card_id=card_id,
                model=str(cfg.get("model") or ""),
                input_tokens=usage.prompt_tokens,
                output_tokens=usage.completion_tokens,
                cost_usd=self._cost_usd(cfg, usage),
            )
        except Exception:
            return

    def _retry_delay(self, attempt: int) -> float:
        """第 ``attempt`` 次失败后的退避秒数（指数底 + 有界抖动）。

        抖动只影响等待时长，不影响次数上限：429 打满 3 次仍然失败，不会因为
        jitter 变成第 4 次。
        """
        base = self._backoff[min(attempt - 1, len(self._backoff) - 1)]
        if self._jitter_ratio <= 0:
            return base
        factor = 1.0 + self._jitter_ratio * (2.0 * float(self._rng()) - 1.0)
        return max(0.0, base * factor)

    async def stream_chat(
        self,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]] | None = None,
        *,
        provider_id: str = "",
        model: str = "",
        purpose: str = "chat",
        session_id: str = "",
        run_id: str = "",
        card_id: str = "",
        max_tokens: int | None = None,
        temperature: float | None = None,
        reasoning_effort: str | None = None,
        allow_fallback: bool = True,
        on_context_overflow: ContextOverflowHook | None = None,
    ) -> AsyncIterator[NormalizedChunk]:
        provider = self.provider(provider_id)
        cfg = self._cfg(provider, model, max_tokens, temperature, reasoning_effort)
        last_error: LLMError | None = None
        fallback_used = False
        compactions = 0
        hook = on_context_overflow or self._on_context_overflow
        while True:
            attempt = 1
            while attempt <= self._max_attempts:
                produced = False
                # 每次 attempt 重新取 adapter：传输层错误会丢弃连接池，
                # 旧 adapter 持有的 client 已被关闭，复用会直接报
                # RuntimeError("Cannot send a request, as the client has been closed.")
                adapter = self._adapter(cfg)
                usage = TokenUsage()
                started = time.perf_counter()
                try:
                    async for chunk in adapter.stream_chat(messages, tools, cfg):
                        if chunk.kind == CHUNK_USAGE and chunk.usage is not None:
                            usage = chunk.usage
                        if chunk.kind in ("text", "reasoning", "tool_call_delta"):
                            produced = True
                        yield chunk
                    latency_ms = int((time.perf_counter() - started) * 1000)
                    self._record(
                        session_id=session_id, run_id=run_id, card_id=card_id,
                        provider=str(cfg.get("provider") or ""),
                        model=str(cfg.get("model") or ""),
                        purpose=purpose,
                        prompt_tokens=usage.prompt_tokens,
                        completion_tokens=usage.completion_tokens,
                        cached_tokens=usage.cached_tokens,
                        latency_ms=latency_ms,
                        error_code="",
                        attempt_no=attempt,
                    )
                    self._bill(cfg, usage, session_id=session_id, run_id=run_id, card_id=card_id)
                    self._report_usage(
                        cfg=cfg,
                        usage=usage,
                        session_id=session_id,
                        run_id=run_id,
                        purpose=purpose,
                    )
                    return
                except GeneratorExit:
                    raise
                except LLMError as exc:
                    latency_ms = int((time.perf_counter() - started) * 1000)
                    self._record(
                        session_id=session_id, run_id=run_id, card_id=card_id,
                        provider=str(cfg.get("provider") or ""),
                        model=str(cfg.get("model") or ""),
                        purpose=purpose,
                        prompt_tokens=usage.prompt_tokens,
                        completion_tokens=usage.completion_tokens,
                        cached_tokens=usage.cached_tokens,
                        latency_ms=latency_ms,
                        error_code=exc.code.value,
                        attempt_no=attempt,
                    )
                    last_error = LLMError(
                        exc.code, str(exc), status_code=exc.status_code,
                        provider=str(cfg.get("provider") or ""),
                        model=str(cfg.get("model") or ""),
                        attempt_no=attempt, body_excerpt=exc.body_excerpt,
                    )
                    # 超窗不是「等一等就好」：同一份请求重试只会继续 400。
                    # 压缩一次后重发；压缩后的请求仍超窗才失败（不循环压缩）。
                    if (
                        exc.code is LLMErrorCode.CONTEXT_WINDOW_EXCEEDED
                        and not produced
                        and hook is not None
                        and compactions < self._max_context_compactions
                    ):
                        compactions += 1
                        try:
                            replacement = hook(messages, last_error)
                            if inspect.isawaitable(replacement):
                                replacement = await replacement
                            messages = list(replacement)
                        except asyncio.CancelledError:
                            raise
                        except Exception as hook_exc:  # noqa: BLE001 - 压缩失败必须显式失败
                            raise LLMError(
                                LLMErrorCode.UNKNOWN,
                                f"上下文压缩失败：{type(hook_exc).__name__}: {hook_exc}"[:400],
                                provider=str(cfg.get("provider") or ""),
                                model=str(cfg.get("model") or ""),
                            ) from hook_exc
                        self._emit_event("llm.context.compacted", {
                            "session_id": session_id,
                            "run_id": run_id,
                            "card_id": card_id,
                            "provider": str(cfg.get("provider") or ""),
                            "model": str(cfg.get("model") or ""),
                            "status_code": exc.status_code,
                            "compaction_no": compactions,
                        })
                        attempt = 1
                        continue
                    if produced or exc.code not in RETRYABLE_CODES:
                        raise last_error from exc
                    if attempt < self._max_attempts:
                        if exc.code in _TRANSPORT_CODES:
                            await self._reset_http()
                        await self._sleep(self._retry_delay(attempt))
                    attempt += 1
                    continue
                except Exception as exc:
                    latency_ms = int((time.perf_counter() - started) * 1000)
                    import logging

                    logging.getLogger("koven.providers.gateway").exception("stream_chat failed: %s", exc)
                    code = classify(exc=exc)
                    self._record(
                        session_id=session_id, run_id=run_id, card_id=card_id,
                        provider=str(cfg.get("provider") or ""),
                        model=str(cfg.get("model") or ""),
                        purpose=purpose,
                        prompt_tokens=usage.prompt_tokens,
                        completion_tokens=usage.completion_tokens,
                        cached_tokens=usage.cached_tokens,
                        latency_ms=latency_ms,
                        error_code=code.value,
                        attempt_no=attempt,
                    )
                    raise LLMError(
                        code,
                        f"{cfg.get('provider')} 调用异常：{type(exc).__name__}: {exc}"[:400],
                    ) from exc

            fallback_id = provider.fallback_provider_id
            fallback_model = provider.fallback_model
            if not fallback_used and allow_fallback and fallback_id and fallback_id != str(cfg.get("provider") or ""):
                fallback_used = True
                self._emit_event("llm.fallback.used", {
                    "session_id": session_id,
                    "run_id": run_id,
                    "card_id": card_id,
                    "from_provider": str(cfg.get("provider") or ""),
                    "from_model": str(cfg.get("model") or ""),
                    "to_provider": fallback_id,
                    "to_model": fallback_model,
                    "error_code": last_error.code.value if last_error else "",
                })
                provider = self.provider(fallback_id)
                cfg = self._cfg(provider, fallback_model, max_tokens, temperature, reasoning_effort)
                continue
            raise last_error or LLMError(LLMErrorCode.UNKNOWN, "LLM 调用失败且无可用备用模型")

    # ---- 连接测试与模型列表 -----------------------------------------
    async def probe(self, provider_id: str, model: str = "") -> dict[str, Any]:
        """真实发一次 ``max_tokens=1`` 最小请求，返回真实延迟与 HTTP 错误码。"""
        started = time.perf_counter()
        try:
            usage = TokenUsage()
            preview = ""
            async for chunk in self.stream_chat(
                [{"role": "user", "content": "ping"}],
                None,
                provider_id=provider_id,
                model=model,
                purpose="probe",
                max_tokens=1,
                temperature=0.0,
                allow_fallback=False,
            ):
                if chunk.kind == CHUNK_USAGE and chunk.usage is not None:
                    usage = chunk.usage
                elif chunk.kind == "text":
                    preview += chunk.text
            return {
                "ok": True,
                "provider_id": provider_id,
                "model": model or self.provider(provider_id).default_model,
                "latency_ms": int((time.perf_counter() - started) * 1000),
                "status_code": 200,
                "error_code": "",
                "message": "ok",
                "preview": preview[:200],
                "usage": usage.as_dict(),
            }
        except LLMError as exc:
            return {
                "ok": False,
                "provider_id": provider_id,
                "model": model,
                "latency_ms": int((time.perf_counter() - started) * 1000),
                "status_code": exc.status_code,
                "error_code": exc.code.value,
                "message": str(exc),
                "preview": exc.body_excerpt,
                "usage": {},
            }

    async def _list_cli_models(self, provider: ProviderConfig) -> list[str]:
        """本机 CLI 的模型清单：装机 + 登录态 + 官方文档清单，缺一就明确报错。"""

        cli_id = str(provider.cli_id or "").strip()
        spec = find_cli_spec(cli_id)
        if spec is None:
            raise LLMError(
                LLMErrorCode.MODEL_NOT_FOUND,
                f"供应商 {provider.id} 没有可用的本机 CLI（cli_id={cli_id or '(空)'}）",
                provider=provider.id,
            )
        status = await asyncio.to_thread(scan_cli, spec.id)
        if status is None or not status.installed:
            raise LLMError(
                LLMErrorCode.MODEL_NOT_FOUND,
                f"未在 PATH 找到 {spec.label} 可执行文件"
                f"（{spec.executables[0]}）；请先安装该 CLI",
                provider=provider.id,
            )
        if not status.available:
            raise LLMError(
                LLMErrorCode.AUTH_FAILED,
                f"{spec.label} 已安装但没有登录态；先在终端里用该 CLI 登录一次再取模型清单",
                provider=provider.id,
            )
        catalog = catalog_for(spec.id)
        models = list(catalog.models) if catalog is not None else []
        if not models:
            # 官方文档没有可核实的清单：只认用户自己记录的 models，否则如实报错。
            models = [str(item) for item in provider.models if str(item).strip()]
        if not models:
            raise LLMError(
                LLMErrorCode.MODEL_NOT_FOUND,
                f"{spec.label} 没有官方可核实的模型清单（不猜模型名）；"
                "可在供应商配置里手工填写 models",
                provider=provider.id,
            )
        return models

    async def list_models(self, provider_id: str) -> list[str]:
        """真实请求供应商 /models 端点（失败抛 LLMError，绝不返回硬编码列表）。

        本机 CLI provider（``cli_agent``）没有 HTTP /models 端点：清单来自
        :mod:`koven.providers.cli_models`（官方文档可核实的 id），并且**必须先确认
        该 CLI 真的装了且处于登录态**，否则明确报错，不返回「看起来能用」的列表。
        """

        provider = self.provider(provider_id)
        if str(provider.type or "").lower() in CLI_AGENT_TYPES:
            return await self._list_cli_models(provider)
        cfg = self._cfg(provider, "", None, None)
        key = cfg["api_key"]
        kind = str(cfg.get("type") or "openai").lower()
        if kind == CODEX_PROVIDER_TYPE:
            # 订阅端点没有公开的 /models：清单来自本机 config.toml + 显式 catalog，
            # 不联网探测、也不编造模型。
            return codex_model_catalog()
        client = self._http()
        headers = {"Accept": "application/json"}
        base = str(cfg.get("base_url") or "").rstrip("/")
        try:
            if kind in ("openai", "openai_compat", "openai_compatible"):
                req_headers = dict(headers)
                if key:
                    req_headers["Authorization"] = f"Bearer {key}"
                response = await client.get(base + "/models", headers=req_headers, timeout=provider.timeout_s)
            elif kind == "anthropic":
                response = await client.get(base + "/v1/models", headers={**headers, "x-api-key": key, "anthropic-version": "2023-06-01"}, timeout=provider.timeout_s)
            elif kind == "gemini":
                response = await client.get(base + "/models", headers={**headers, "x-goog-api-key": key}, timeout=provider.timeout_s)
            else:
                raise LLMError(LLMErrorCode.UNKNOWN, f"不支持的供应商协议 {kind}")
        except httpx.HTTPError as exc:
            raise LLMError(classify(exc=exc), f"{provider_id} 模型列表请求失败") from exc
        if response.status_code >= 400:
            raise LLMError(
                classify(response.status_code, response.text),
                f"{provider_id} 模型列表请求失败",
                status_code=response.status_code,
                provider=provider_id,
                body_excerpt=response.text,
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise LLMError(classify(exc=exc), f"{provider_id} 模型列表不是 JSON") from exc
        items = payload.get("data") if isinstance(payload, dict) else None
        if items is None and isinstance(payload, dict):
            items = payload.get("models")
        names: list[str] = []
        for item in items or []:
            if isinstance(item, Mapping):
                name = str(item.get("id") or item.get("name") or "").strip()
                if name.startswith("models/"):
                    name = name.split("/", 1)[1]
                if name:
                    names.append(name)
        return names
