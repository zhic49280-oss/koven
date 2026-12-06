"""供应商配置与真实连接测试 REST（05 P3-02 第 6 项）。

- GET/POST/PUT/DELETE ``/api/v1/providers``：元数据进 ``providers.json``，Key 进 DPAPI；
- POST ``/providers/{id}/test``：真发 ``max_tokens=1`` 探针，返回真实延迟与 HTTP 错误码；
- GET ``/providers/{id}/models``：真实请求供应商模型列表端点。

本层只做 HTTP 映射：配置读写在 :mod:`koven.providers.store`（同步，走线程），
网络调用在 :mod:`koven.providers.gateway`（async）。
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Mapping
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from koven.providers.cli_agent import CliAgent, CliSpec, find_spec, scan_cli, scan_clis
from koven.providers.cli_models import catalog_for, default_model_for
from koven.providers.codex import (
    CODEX_BASE_URL,
    CODEX_PROVIDER_TYPE,
    CodexAuthError,
    auth_path as codex_auth_path,
    model_catalog as codex_model_catalog,
    read_auth as codex_read_auth,
)
from koven.providers.errors import LLMError
from koven.providers.gateway import LLMGateway
from koven.core.db import SwarmDB
from koven.core.worktree import WorktreeManager
from koven.runtime.cli_worker import CliWorkerRunner
from koven.storage.paths import AppPaths
from koven.providers.presets import (
    PRESET_PROTOCOLS,
    PresetError,
    get_preset,
    load_presets,
)
from koven.providers.store import ProviderStore, ProviderStoreError

__all__ = ["router"]

router = APIRouter(prefix="/api/v1", tags=["providers"])


class ProviderIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str | None = Field(default=None, max_length=64)
    name: str | None = None
    type: str = Field(default="openai")
    base_url: str = ""
    default_model: str = ""
    models: list[str] = Field(default_factory=list)
    enabled: bool = True
    fallback_provider_id: str = ""
    fallback_model: str = ""
    timeout_s: float = 120.0
    input_rate: float | None = None
    output_rate: float | None = None
    #: 08 §2.1：凭据种类（api_key / oauth_device / oauth_cli_import）与自定义保险库引用。
    credential_kind: str = "api_key"
    credential_ref: str = ""
    #: ``type="cli_agent"`` 时指向本机 CLI（B-D8a）。
    cli_id: str = ""
    #: 模型清单出处（官方文档 URL）；仅本机 CLI 有值。
    models_source: str = ""
    #: 恒为 False：CLI 自带搜索不是 Koven 工具（请求里写 True 也会被存成 False）。
    native_search: bool = False
    api_key: str | None = Field(default=None, repr=False)


class ProviderOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    name: str
    type: str
    base_url: str
    default_model: str
    models: list[str]
    enabled: bool
    fallback_provider_id: str
    fallback_model: str
    timeout_s: float
    extra_headers: dict[str, str] = Field(default_factory=dict)
    credential_kind: str = "api_key"
    credential_ref: str = ""
    cli_id: str = ""
    #: 模型清单出处（官方文档 URL）；API 供应商为空。
    models_source: str = ""
    #: 是否使用供应商自带搜索：本机 CLI provider 恒为 False。
    native_search: bool = False
    #: 上一次真实连接测试的持久化结论；从未测试/老配置为 None。
    last_test: dict[str, Any] | None = None
    has_key: bool
    #: 密钥来源：``vault``（保险库）/ ``env``（环境变量或 .env）/ ``''``（没有）。
    key_source: str = ""
    #: ``.env`` 里有该键名但不在注入白名单内：需要重启且键名在允许名单内才生效。
    key_pending_allowlist: bool = False


class PresetVariantOut(BaseModel):
    """一种计费形态（按量付费 / 订阅）；两 variant 的 base_url 不同。"""

    model_config = ConfigDict(extra="forbid")
    id: str
    label: str
    billing: str
    base_url: str
    models: list[str] = Field(default_factory=list)
    docs_url: str = ""
    requires_url: bool = False


class ProviderPresetOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    name: str
    group: str
    protocol: str
    base_url: str
    models: list[str]
    api_key_prefix: str = ""
    docs_url: str = ""
    key_label: str = ""
    local: bool = False
    notes: str = ""
    requires_url: bool = False
    key_header: str = ""
    variants: list[PresetVariantOut] = Field(default_factory=list)


class PresetGroupOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    label: str


class ProviderPresetsOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    groups: list[PresetGroupOut]
    presets: list[ProviderPresetOut]


class ProviderFromPresetIn(BaseModel):
    """只贴 Key 即可建供应商；高级区可覆盖 base_url / 模型 / 名称 / 协议。"""

    model_config = ConfigDict(extra="forbid")
    preset_id: str = Field(min_length=1, max_length=64)
    api_key: str | None = Field(default=None, max_length=8_192, repr=False)
    base_url: str | None = None
    model: str | None = None
    name: str | None = Field(default=None, max_length=80)
    protocol: str | None = None


class ProviderTestOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ok: bool
    provider_id: str
    model: str
    latency_ms: int
    status_code: int | None = None
    error_code: str = ""
    message: str = ""
    preview: str = ""
    usage: dict[str, int] = Field(default_factory=dict)


class ProviderFromPresetOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: ProviderOut
    test: ProviderTestOut


class ProviderModelsOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider_id: str
    models: list[str]


class CliStatusOut(BaseModel):
    """一台本机 CLI 的真实扫描结果（B-D8a）。"""

    model_config = ConfigDict(extra="forbid")
    id: str
    label: str
    installed: bool
    path: str
    version: str
    logged_in: bool
    auth_source: str
    available: bool
    reason: str
    prompt_transport: str
    verified: bool
    docs: str
    tools_note: str
    #: 官方文档可核实的模型 id；未安装/未登录时为空列表（不给「看起来能用」的清单）。
    models: list[str] = Field(default_factory=list)
    models_source: str = ""
    #: 恒 False：CLI 自带搜索不是 Koven 工具。
    native_search: bool = False


class CliScanOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    clis: list[CliStatusOut]
    #: 已配置但**没有 API Key** 的供应商数量：此时可改选本机 CLI 做单轮问答。
    api_key_missing: int = 0
    hint: str = ""


class CliAskIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cli_id: str = Field(min_length=1, max_length=32)
    prompt: str = Field(min_length=1, max_length=200_000)
    timeout_s: float | None = Field(default=None, gt=0, le=1800)


class CliAskOut(BaseModel):
    """单轮 CLI 结果：``ok=false`` 时 ``error`` 说明原因，绝不伪造正文。"""

    model_config = ConfigDict(extra="forbid")
    ok: bool
    cli_id: str
    text: str = ""
    exit_code: int = 0
    timed_out: bool = False
    duration_ms: int = 0
    error: str = ""
    message: str = ""
    stderr_tail: str = ""
    #: 写死 False：该模式明确无工具（不挂任何工具 schema）。
    tools: bool = False


class CliWorkerRunIn(BaseModel):
    """B-D8b：把一张卡片交给本机 CLI 执行；验收由 Koven 重跑 DoD 决定。"""

    model_config = ConfigDict(extra="forbid")
    session_id: str = Field(min_length=1, max_length=64)
    card_id: str = Field(min_length=1, max_length=64)
    cli_id: str = Field(default="", max_length=32)
    timeout_s: float = Field(default=900.0, gt=0, le=3600)
    #: 显式覆盖 DoD；None 时依次取 Run / 项目默认值。
    dod_commands: list[str] | None = None


class CliWorkerRunOut(BaseModel):
    """报告：``ok`` 只由我们跑出的 DoD + 证据门禁决定，CLI 自述在 ``cli_text_tail``。"""

    model_config = ConfigDict(extra="forbid")
    ok: bool
    verdict: str
    card_id: str
    session_id: str
    run_id: str
    cli_id: str = ""
    worktree: str = ""
    branch: str = ""
    evidence_ids: list[str] = Field(default_factory=list)
    dod_runs: list[dict[str, Any]] = Field(default_factory=list)
    failures: list[str] = Field(default_factory=list)
    failure_codes: list[str] = Field(default_factory=list)
    gate: dict[str, Any] | None = None
    cli: dict[str, Any] | None = None
    cli_text_tail: str = ""
    duration_ms: int = 0


class ApiErrorDetail(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str
    message: str
    hint: str = ""


def _store() -> ProviderStore:
    return ProviderStore()


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient()


def _recorder():
    """探针也落一行 llm_requests（purpose=probe），失败同样留痕。"""
    from koven.core.db import SwarmDB

    def record(**row: Any) -> Any:
        with SwarmDB() as database:
            return database.add_llm_request(**row)

    return record


def _gateway(store: ProviderStore, client: httpx.AsyncClient) -> LLMGateway:
    return LLMGateway(store.configs(), vault=store.vault, http_client=client, recorder=_recorder())


def _fail(exc: ProviderStoreError) -> HTTPException:
    return HTTPException(
        status_code=exc.status_code,
        detail={"code": exc.code, "message": exc.message},
    )


async def _with_store(action):
    def work():
        return action(_store())
    return await asyncio.to_thread(work)


async def _persist_test_result(store: ProviderStore, result: Mapping[str, Any]) -> None:
    """把一次探测结论落盘（成功/失败都写）；任何写盘异常都吞掉，不影响响应。"""

    def work() -> None:
        try:
            store.record_test(
                str(result.get("provider_id") or ""),
                ok=bool(result.get("ok")),
                latency_ms=int(result.get("latency_ms") or 0),
                code=str(result.get("error_code") or ""),
                model=str(result.get("model") or ""),
            )
        except Exception:  # noqa: BLE001 - 历史记录只是附属信息，写失败必须不报错
            pass

    await asyncio.to_thread(work)


@router.get("/providers", response_model=list[ProviderOut])
async def list_providers() -> list[ProviderOut]:
    records = await _with_store(lambda store: store.list())
    return [ProviderOut(**_with_cli_models(record)) for record in records]


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


def _cli_login_hint(spec: CliSpec) -> str:
    """登录态从哪来：文件路径 + 环境变量名（只说名字，不含值）。"""

    parts = [f"登录文件 {item}" for item in spec.login_paths]
    parts.extend(f"环境变量 {name}" for name in spec.login_env)
    return "、".join(parts) or "该 CLI 没有已知登录入口"


def _with_cli_models(record: dict[str, Any]) -> dict[str, Any]:
    """本机 CLI provider 没记录模型时用官方文档清单补上（只补响应，不改盘）。

    老版本 ``POST /providers/cli/{id}`` 建出来的记录 ``models`` 是空的；这里让
    ``GET /providers`` 也能拿到清单。清单出处仍写在 ``models_source`` 里。
    """

    if str(record.get("type") or "") != "cli_agent":
        return record
    if record.get("models"):
        return record
    catalog = catalog_for(str(record.get("cli_id") or ""))
    if catalog is None:
        return record
    data = dict(record)
    data["models"] = list(catalog.models)
    data["models_source"] = data.get("models_source") or catalog.source
    if not data.get("default_model"):
        data["default_model"] = catalog.default_model
    return data


# ---------------------------------------------------------------------------
# B-D8a：本机 CLI 单轮推理（无工具）
# ---------------------------------------------------------------------------


@router.get("/providers/cli", response_model=CliScanOut)
async def list_cli_backends() -> CliScanOut:
    """真实扫描 7 种 CLI 的安装/版本/登录态；并提示「多少供应商缺 API Key」。

    扫描只跑 ``<cli> --version``，不发起任何模型调用，也不读取登录文件内容。
    """

    statuses = await asyncio.to_thread(scan_clis)
    records = await _with_store(lambda store: store.list())
    missing = [
        record
        for record in records
        if not record.get("has_key") and str(record.get("type") or "") != "cli_agent"
    ]
    if not records:
        hint = "还没有任何模型供应商；可先选一台已登录的本机 CLI 做单轮问答（无工具）。"
    elif missing:
        hint = (
            f"{len(missing)} 个供应商还没有 API Key；"
            "可改用本机 CLI 做单轮问答（无工具、无会话）。"
        )
    else:
        hint = ""
    return CliScanOut(
        clis=[CliStatusOut(**status.as_dict()) for status in statuses],
        api_key_missing=len(missing),
        hint=hint,
    )


@router.post("/providers/cli/ask", response_model=CliAskOut)
async def ask_with_cli(payload: CliAskIn) -> CliAskOut:
    """一次一问一答：prompt 走 stdin，超时杀进程树，只取 stdout。**无工具**。"""

    spec = find_spec(payload.cli_id)
    if spec is None:
        raise _error(404, "CLI_UNKNOWN", f"未知本机 CLI：{payload.cli_id}")
    agent = CliAgent(spec, timeout_s=payload.timeout_s or 120.0)
    result = await asyncio.to_thread(agent.run, payload.prompt)
    message = ""
    if result.error == "NOT_INSTALLED":
        message = f"未在 PATH 找到 {spec.label} 可执行文件，请先安装并登录该 CLI"
    elif result.error == "TIMEOUT":
        message = f"{spec.label} 超过 {payload.timeout_s or 120:.0f}s 未返回，已杀掉进程树"
    elif result.error == "EXIT_NONZERO":
        message = f"{spec.label} 退出码 {result.exit_code}（stderr 见 stderr_tail）"
    elif result.error == "EMPTY_OUTPUT":
        message = f"{spec.label} 退出码 0 但 stdout 为空"
    return CliAskOut(
        ok=result.ok,
        cli_id=spec.id,
        text=result.text,
        exit_code=result.exit_code,
        timed_out=result.timed_out,
        duration_ms=result.duration_ms,
        error=result.error,
        message=message,
        stderr_tail=result.stderr_tail,
        tools=False,
    )


@router.post("/providers/cli/{cli_id}", response_model=ProviderOut, status_code=201)
async def create_cli_provider(cli_id: str) -> ProviderOut:
    """把一台本机**已装机且已登录**的 CLI 注册成可选供应商（``type=cli_agent``，不需要 Key）。

    判断只看真实证据：``<cli> --version`` 能跑（装了）+ 登录文件/环境变量存在（登录过）。
    模型清单来自 :mod:`koven.providers.cli_models`（官方文档可核实的 id，查不到就空）。
    搜索不走 CLI：记录里 ``native_search`` 恒为 False，搜索仍走 Koven 自己的路由。
    """

    spec = find_spec(cli_id)
    if spec is None:
        raise _error(404, "CLI_UNKNOWN", f"未知本机 CLI：{cli_id}")
    status = await asyncio.to_thread(scan_cli, spec.id)
    if status is None:
        raise _error(404, "CLI_UNKNOWN", f"未知本机 CLI：{cli_id}")
    if not status.installed:
        raise _error(
            400,
            "CLI_NOT_INSTALLED",
            f"未在 PATH 找到 {spec.label} 可执行文件（{spec.executables[0]}）；"
            "先安装并在终端里登录一次，再添加为供应商",
        )
    if not status.available:
        raise _error(
            400,
            "CLI_NOT_LOGGED_IN",
            f"{spec.label} 已安装，但没有发现登录态（{_cli_login_hint(spec)}）；"
            "先在终端里用该 CLI 登录一次，再添加为供应商",
        )

    catalog = catalog_for(spec.id)
    data: dict[str, Any] = {
        "id": f"cli-{spec.id}",
        "name": f"{spec.label}（本机 CLI）",
        "type": "cli_agent",
        "cli_id": spec.id,
        # 官方文档可核实的模型 id；文档没写就是空列表，不编。
        "models": list(catalog.models) if catalog is not None else [],
        "default_model": default_model_for(spec.id),
        "models_source": catalog.source if catalog is not None else "",
        # 复用 CLI 自己的登录态，Koven 不保存任何 token。
        "credential_kind": "oauth_cli_import",
        "enabled": True,
        "timeout_s": 180.0,
    }
    try:
        record = await _with_store(lambda store: store.create(data, None))
    except ProviderStoreError as exc:
        raise _fail(exc) from exc
    return ProviderOut(**record)


class CodexStatusOut(BaseModel):
    """本机 Codex 登录态（只读）：令牌本体永不出现在响应里。"""

    model_config = ConfigDict(extra="forbid")
    logged_in: bool
    auth_mode: str = ""
    account_id: str = ""
    last_refresh: str = ""
    auth_path: str = ""
    models: list[str] = Field(default_factory=list)
    default_model: str = ""
    message: str = ""


@router.get("/providers/codex", response_model=CodexStatusOut)
async def codex_status() -> CodexStatusOut:
    """``codex_responses`` 是否可用：读 ``$CODEX_HOME``/``~/.codex/auth.json``（只读）。"""

    def work() -> CodexStatusOut:
        path = str(codex_auth_path())
        models = codex_model_catalog()
        try:
            auth = codex_read_auth()
        except CodexAuthError as exc:
            return CodexStatusOut(
                logged_in=False,
                auth_path=path,
                models=models,
                default_model=models[0] if models else "",
                message=exc.message,
            )
        return CodexStatusOut(
            logged_in=True,
            auth_mode=auth.auth_mode,
            account_id=auth.account_id,
            last_refresh=auth.last_refresh,
            auth_path=auth.path or path,
            models=models,
            default_model=models[0] if models else "",
        )

    return await asyncio.to_thread(work)


@router.post("/providers/codex", response_model=ProviderOut, status_code=201)
async def create_codex_provider() -> ProviderOut:
    """把本机 Codex 登录态注册成供应商（``type=codex_responses``，不需要 API Key）。

    没有 ``auth.json`` 时返回 400 ``CODEX_NOT_LOGGED_IN``：先运行 ``codex login``，
    绝不伪造一个「已登录」的供应商。模型清单只来自本机 ``config.toml`` 与显式 catalog。
    """

    def prepare() -> list[str]:
        codex_read_auth()  # 未登录在这里抛 CodexAuthError（带稳定 code）
        return codex_model_catalog()

    try:
        models = await asyncio.to_thread(prepare)
    except CodexAuthError as exc:
        raise _error(exc.status_code, exc.code, exc.message) from exc
    if not models:
        raise _error(
            400,
            "CODEX_MODEL_UNKNOWN",
            "Codex 登录态里没有可验证的模型；请在 config.toml 里设置 model 后重试",
        )
    data: dict[str, Any] = {
        "id": "codex",
        "name": "OpenAI Codex（ChatGPT 订阅）",
        "type": CODEX_PROVIDER_TYPE,
        "base_url": CODEX_BASE_URL,
        "default_model": models[0],
        "models": models,
        "enabled": True,
        # 凭据=复用官方 CLI 登录态（只读 auth.json），不是 API Key。
        "credential_kind": "oauth_cli_import",
        "timeout_s": 300.0,
    }
    try:
        record = await _with_store(lambda store: store.create(data, None))
    except ProviderStoreError as exc:
        raise _fail(exc) from exc
    return ProviderOut(**record)


@router.post("/providers/cli/{cli_id}/worker", response_model=ProviderOut, status_code=201)
async def create_cli_worker_provider(cli_id: str) -> ProviderOut:
    """把一台本机 CLI 注册成**卡片执行器**供应商（``type=cli_worker``，不需要 Key）。"""

    spec = find_spec(cli_id)
    if spec is None:
        raise _error(404, "CLI_UNKNOWN", f"未知本机 CLI：{cli_id}")
    data: dict[str, Any] = {
        "id": f"cli-worker-{spec.id}",
        "name": f"{spec.label}（卡片执行器）",
        "type": "cli_worker",
        "cli_id": spec.id,
        "enabled": True,
        "timeout_s": 1800.0,
    }
    try:
        record = await _with_store(lambda store: store.create(data, None))
    except ProviderStoreError as exc:
        raise _fail(exc) from exc
    return ProviderOut(**record)


@router.post("/providers/cli-worker/run", response_model=CliWorkerRunOut)
async def run_card_with_cli_worker(payload: CliWorkerRunIn) -> CliWorkerRunOut:
    """卡片 → 独立 worktree → CLI 执行 → **我们重跑 DoD + 证据门禁**。

    CLI 的 stdout 不参与判定；``ok=false`` 时 ``failure_codes`` 给出真实原因码。
    """

    spec = find_spec(payload.cli_id) if payload.cli_id else None
    if payload.cli_id and spec is None:
        raise _error(404, "CLI_UNKNOWN", f"未知本机 CLI：{payload.cli_id}")

    def work() -> dict[str, Any]:
        with SwarmDB() as database:
            runner = CliWorkerRunner(database, worktree_manager=WorktreeManager(AppPaths()))
            report = runner.run(
                payload.card_id,
                session_id=payload.session_id,
                spec=spec,
                cli_id=payload.cli_id,
                timeout_s=payload.timeout_s,
                dod_commands=payload.dod_commands,
            )
            return report.to_dict()

    result = await asyncio.to_thread(work)
    return CliWorkerRunOut(**result)


def _slug(text: str) -> str:
    """把自定义名称压成合法 id 片段；纯中文名称落到 ``custom``。"""

    cleaned = re.sub(r"[^a-z0-9]+", "-", text.strip().lower()).strip("-")
    return cleaned[:40].strip("-") or "custom"


def _unique_provider_id(existing: set[str], base: str) -> str:
    if base not in existing:
        return base
    index = 2
    while f"{base}-{index}" in existing:
        index += 1
    return f"{base}-{index}"


@router.get("/providers/presets", response_model=ProviderPresetsOut)
async def list_provider_presets() -> ProviderPresetsOut:
    """静态预设目录（100+ 条，含 ``custom`` 自定义入口）；不含任何密钥。"""

    try:
        catalog = await asyncio.to_thread(load_presets)
    except PresetError as exc:
        raise _error(500, "PRESET_CATALOG_INVALID", str(exc)) from exc
    return ProviderPresetsOut(
        groups=[PresetGroupOut(**group) for group in catalog.groups],
        presets=[ProviderPresetOut(**preset.to_dict()) for preset in catalog.presets],
    )


@router.post("/providers/from-preset", response_model=ProviderFromPresetOut, status_code=201)
async def create_provider_from_preset(payload: ProviderFromPresetIn) -> ProviderFromPresetOut:
    """按预设建供应商：写元数据 + 存 Key，然后用真实最小请求探一次。

    保存本身不做「乐观可用」：返回的 ``test`` 是真实探测结果，失败照样 201（供应商
    已落盘），界面必须按 ``test.ok`` 决定状态灯。
    """

    try:
        preset = get_preset(payload.preset_id)
    except PresetError as exc:
        raise _error(404, "PRESET_NOT_FOUND", str(exc)) from exc

    base_url = (payload.base_url or preset.base_url or "").strip().rstrip("/")
    if not base_url:
        raise _error(
            400,
            "BASE_URL_REQUIRED",
            f"「{preset.name}」的服务地址随账户而定，请先填写 base_url",
        )
    if not base_url.startswith(("http://", "https://")):
        raise _error(400, "INVALID_BASE_URL", "base_url 必须是 http(s) 地址")

    model = (payload.model or preset.default_model or "").strip()
    if not model:
        raise _error(400, "MODEL_REQUIRED", f"「{preset.name}」必须指定一个模型")

    api_key = (payload.api_key or "").strip()
    if not preset.local and not api_key:
        raise _error(400, "API_KEY_REQUIRED", f"「{preset.name}」需要填写密钥")

    protocol = (payload.protocol or preset.protocol).strip()
    if protocol not in PRESET_PROTOCOLS:
        raise _error(400, "PROTOCOL_INVALID", f"协议必须是 {PRESET_PROTOCOLS}")

    name = (payload.name or preset.name).strip() or preset.name
    store = await _with_store(lambda item: item)
    existing = {str(record.get("id")) for record in await asyncio.to_thread(store.list)}
    provider_id = preset.id
    if preset.id == "custom":
        provider_id = _unique_provider_id(existing, f"custom-{_slug(name)}")
    elif provider_id in existing:
        raise _error(409, "PROVIDER_EXISTS", f"「{name}」已经添加过了")

    models = [model, *(item for item in preset.models if item != model)]
    data: dict[str, Any] = {
        "id": provider_id,
        "name": name,
        "type": protocol,
        "base_url": base_url,
        "default_model": model,
        "models": models,
        "enabled": True,
        "extra_headers": {preset.key_header: "{api_key}"} if preset.key_header else {},
    }
    try:
        record = await asyncio.to_thread(store.create, data, api_key or None)
    except ProviderStoreError as exc:
        raise _fail(exc) from exc

    client = _client()
    gateway = _gateway(store, client)
    try:
        result = await gateway.probe(provider_id, model)
    finally:
        await gateway.aclose()
    return ProviderFromPresetOut(
        provider=ProviderOut(**record),
        test=ProviderTestOut(**result),
    )


@router.post("/providers", response_model=ProviderOut, status_code=201)
async def create_provider(payload: ProviderIn) -> ProviderOut:
    data = payload.model_dump(exclude={"api_key"})
    try:
        record = await _with_store(lambda store: store.create(data, payload.api_key))
    except ProviderStoreError as exc:
        raise _fail(exc) from exc
    return ProviderOut(**record)


@router.put("/providers/{provider_id}", response_model=ProviderOut)
async def update_provider(provider_id: str, payload: ProviderIn) -> ProviderOut:
    data = payload.model_dump(exclude={"api_key", "id"})
    try:
        record = await _with_store(lambda store: store.update(provider_id, data, payload.api_key))
    except ProviderStoreError as exc:
        raise _fail(exc) from exc
    return ProviderOut(**record)


@router.delete("/providers/{provider_id}")
async def delete_provider(provider_id: str) -> dict[str, Any]:
    try:
        deleted = await _with_store(lambda store: store.delete(provider_id))
    except ProviderStoreError as exc:
        raise _fail(exc) from exc
    return {"id": provider_id, "deleted": deleted}


@router.delete("/providers/{provider_id}/key")
async def clear_provider_key(provider_id: str) -> dict[str, Any]:
    """清掉该供应商的密钥（保险库 + `.env` 里的 `<ID>_API_KEY`），保留供应商本身。"""

    store = await _with_store(lambda item: item)
    try:
        store.get(provider_id)
    except ProviderStoreError as exc:
        raise _fail(exc) from exc
    result = await asyncio.to_thread(store.clear_key, provider_id)
    return {"provider_id": provider_id, **result}


@router.post("/providers/{provider_id}/test", response_model=ProviderTestOut)
async def test_provider(provider_id: str, model: str = "") -> ProviderTestOut:
    store = await _with_store(lambda item: item)
    try:
        store.get(provider_id)
    except ProviderStoreError as exc:
        raise _fail(exc) from exc
    client = _client()
    gateway = _gateway(store, client)
    try:
        result = await gateway.probe(provider_id, model)
    finally:
        await gateway.aclose()
    await _persist_test_result(store, result)
    return ProviderTestOut(**result)


@router.get("/providers/presets", response_model=ProviderPresetsOut)
async def list_provider_presets() -> ProviderPresetsOut:
    """返回预设目录（含分组），供「添加提供方」列表直接渲染。"""

    catalog = await asyncio.to_thread(load_presets)
    return ProviderPresetsOut(
        presets=[ProviderPresetOut(**preset.to_dict()) for preset in catalog.presets],
        groups=[dict(group) if isinstance(group, dict) else {"id": str(group), "label": str(group)} for group in catalog.groups],
    )


class FromPresetIn(BaseModel):
    """按预设创建提供方：用户只需给 preset_id + key（本地端点可不给）。"""

    preset_id: str
    api_key: str | None = None
    base_url: str | None = None
    model: str | None = None
    name: str | None = None


@router.post("/providers/from-preset", response_model=ProviderOut, status_code=201)
async def create_provider_from_preset(payload: FromPresetIn) -> ProviderOut:
    try:
        preset = await asyncio.to_thread(get_preset, payload.preset_id)
    except PresetError as exc:
        raise HTTPException(status_code=404, detail={"code": "PRESET_NOT_FOUND", "message": str(exc)}) from exc

    base_url = (payload.base_url or preset.base_url or "").strip()
    if not base_url:
        raise HTTPException(
            status_code=400,
            detail={"code": "BASE_URL_REQUIRED", "message": "该预设需要填写 base_url"},
        )
    model = (payload.model or preset.default_model or "").strip()
    if not model:
        raise HTTPException(
            status_code=400,
            detail={"code": "MODEL_REQUIRED", "message": "该预设需要填写模型名"},
        )

    data: dict[str, Any] = {
        "id": payload.preset_id,
        "name": (payload.name or preset.name).strip(),
        "type": preset.protocol,
        "base_url": base_url.rstrip("/"),
        "models": [model],
        "enabled": True,
    }
    try:
        record = await _with_store(lambda store: store.create(data, payload.api_key or None))
    except ProviderStoreError as exc:
        raise _fail(exc) from exc
    return ProviderOut(**record)


@router.get("/providers/{provider_id}/models", response_model=ProviderModelsOut)
async def provider_models(provider_id: str) -> ProviderModelsOut:
    store = await _with_store(lambda item: item)
    try:
        store.get(provider_id)
    except ProviderStoreError as exc:
        raise _fail(exc) from exc
    gateway = _gateway(store, _client())
    try:
        models = await gateway.list_models(provider_id)
    except LLMError as exc:
        # CLI provider 的登录态问题按 401 报，别混进 400「参数错」。
        status_code = {
            "UPSTREAM_5XX": 502,
            "AUTH_FAILED": 401,
        }.get(exc.code.value, 400)
        raise HTTPException(
            status_code=status_code,
            detail={"code": exc.code.value, "message": str(exc), "provider_id": provider_id},
        ) from exc
    finally:
        await gateway.aclose()
    return ProviderModelsOut(provider_id=provider_id, models=models)
