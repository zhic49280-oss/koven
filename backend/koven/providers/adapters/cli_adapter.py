"""``type=cli_agent`` 的网关适配器：本机 CLI 单轮推理（B-D8a）。

契约（**只有这三条，别加**）：

1. **无工具**：``tools`` 非空直接抛 ``TOOLS_UNSUPPORTED``，绝不「静默丢掉 schema」
   —— 主循环（7 角色 + 工具沙箱）不能挂在 CLI 上，这是 ``08`` §6.1 明确不做的；
2. **单轮**：把 messages 压成一段纯文本 → stdin → 只取 stdout；
3. **失败如实**：超时 / 非零退出 / 空输出 / CLI 自带错误文案都变成 ``LLMError``，
   不伪造正文。

适配器是 async 壳：真正的阻塞调用放到 ``asyncio.to_thread``，不卡事件循环。
分层：``providers``（第 1 层）。
"""

from __future__ import annotations

import asyncio
from typing import Any, AsyncIterator, Callable, Mapping, Sequence

from ..cli_agent import CliAgent, CliSpec, find_spec, render_single_prompt
from ..errors import LLMError, LLMErrorCode
from ..reasoning import plan_reasoning
from ..types import CHUNK_DONE, CHUNK_TEXT, CHUNK_USAGE, NormalizedChunk, TokenUsage

__all__ = ["CliAgentAdapter", "CLI_AGENT_TYPES"]

#: ``providers.json`` 里走单轮 CLI 的 type 别名。
CLI_AGENT_TYPES = ("cli_agent", "cli")

AgentFactory = Callable[[CliSpec, Mapping[str, Any]], CliAgent]


class CliAgentAdapter:
    """把一次 CLI 单轮调用伪装成 ``stream_chat``（只产出 text/usage/done）。"""

    def __init__(
        self,
        cfg: Mapping[str, Any],
        *,
        agent_factory: AgentFactory | None = None,
        specs: Sequence[CliSpec] | None = None,
    ) -> None:
        self._cfg = dict(cfg)
        self._factory = agent_factory
        self._specs = specs

    def _spec(self) -> CliSpec:
        cli_id = str(self._cfg.get("cli_id") or self._cfg.get("provider") or "").strip()
        spec = find_spec(cli_id, self._specs)
        if spec is None:
            raise LLMError(
                LLMErrorCode.MODEL_NOT_FOUND,
                f"未知本机 CLI：{cli_id or '(空)'}（可选 {', '.join(s.id for s in (self._specs or ())) or 'hermes/codex/claude/qwen/gemini/opencode/aider'}）",
                provider=cli_id,
            )
        return spec

    def _agent(self, spec: CliSpec) -> CliAgent:
        if self._factory is not None:
            return self._factory(spec, self._cfg)
        timeout_s = self._cfg.get("timeout_s")
        return CliAgent(
            spec,
            timeout_s=float(timeout_s or 120.0),
            # 用户选的模型：只有该 CLI 有官方 --model 入口时才写进 argv。
            model=str(self._cfg.get("model") or ""),
        )

    async def stream_chat(
        self,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]] | None = None,
        cfg: Mapping[str, Any] | None = None,
    ) -> AsyncIterator[NormalizedChunk]:
        if tools:
            raise LLMError(
                LLMErrorCode.TOOLS_UNSUPPORTED,
                "CLI 单轮模式（B-D8a）无工具：本轮带了 "
                f"{len(tools)} 个工具 schema，拒绝执行；请改用 API 供应商，"
                "或把该轮降级为问答/摘要/评审打分",
                provider=str(self._cfg.get("provider") or ""),
            )
        spec = self._spec()
        prompt = render_single_prompt(messages)
        if not prompt:
            raise LLMError(
                LLMErrorCode.UNKNOWN,
                f"{spec.id} 单轮调用没有可发送的 prompt（messages 为空）",
                provider=spec.id,
            )

        agent = self._agent(spec)
        result = await asyncio.to_thread(agent.run, prompt)
        if result.timed_out:
            raise LLMError(
                LLMErrorCode.CLI_TIMEOUT,
                f"{spec.id} 单轮调用超时（{self._cfg.get('timeout_s') or 120}s），已杀进程树",
                provider=spec.id,
            )
        if not result.ok:
            detail = result.stderr_tail or result.text or result.error
            raise LLMError(
                LLMErrorCode.UNKNOWN,
                f"{spec.id} 单轮调用失败（{result.error or 'UNKNOWN'}，exit={result.exit_code}）：{detail[:300]}",
                provider=spec.id,
            )

        yield NormalizedChunk(kind=CHUNK_TEXT, text=result.text)
        yield NormalizedChunk(kind=CHUNK_USAGE, usage=TokenUsage())
        plan = plan_reasoning("cli_agent", (cfg or {}).get("reasoning_effort"))
        yield NormalizedChunk(
            kind=CHUNK_DONE,
            finish_reason="stop",
            meta={"reasoning": plan.as_meta()},
        )
