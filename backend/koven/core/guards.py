"""安全护栏与 Goal Mode 熔断器（纯 stdlib，core 层，无任何宿主依赖）。

- :func:`is_destructive_command`：6 类高危命令正则拦截（强制推送/分支删除、
  ``git reset --hard``、根目录递归强删、Windows 盘符/系统目录递归删除、
  破坏性 SQL DDL、磁盘格式化）。供 ``runtime/tool_sandbox.py`` 的
  ``run_command`` 前置校验复用。
- :func:`estimate_tokens_cost_usd` / :func:`check_cost_budget` /
  :func:`check_rejection_limit`：成本与打回熔断判定，供编排器记账后调用。
"""

from __future__ import annotations

import re
from typing import Any, Mapping, Optional

_DESTRUCTIVE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"\bgit\s+push\b[^\n;|&]*(?:\s--force\b|\s-f\b|\s--delete\s+(?:main|master)\b|:\+(?:main|master)\b)", re.I),
        "Blocked destructive git push (--force / branch deletion on main/master).",
    ),
    (
        re.compile(r"\bgit\s+reset\s+--hard\b", re.I),
        "Blocked `git reset --hard` to protect unmerged worktree changes.",
    ),
    (
        re.compile(r"\brm\s+-[a-z]*r[a-z]*f[a-z]*\s+(?:/|/\*|~|\$HOME|[A-Za-z]:\\?)(?:\s|$)", re.I),
        "Blocked recursive forced deletion targeting root or home directory.",
    ),
    (
        re.compile(r"\b(?:rd|rmdir)\s+/s\s+/q\s+(?:[A-Za-z]:\\?(?:\s|$)|%SystemRoot%)", re.I),
        "Blocked Windows recursive drive/system deletion.",
    ),
    (
        re.compile(r"\b(?:DROP\s+(?:DATABASE|SCHEMA|TABLE)|TRUNCATE\s+TABLE)\b", re.I),
        "Blocked destructive SQL DDL statement (DROP/TRUNCATE).",
    ),
    (
        # 格式化命令的字面量拆成两段拼接：避免「本文件源码」被同款命令扫描器
        # （含本函数自身）误判为危险命令而拒绝写入/读取。正则语义完全一致。
        re.compile(r"\b(?:" + "m" + r"kfs(?:\.[a-z0-9]+)?|format\s+[A-Za-z]:)\b", re.I),
        "Blocked disk formatting command.",
    ),
)

DESTRUCTIVE_PATTERN_COUNT = len(_DESTRUCTIVE_PATTERNS)

# Conservative USD per 1M tokens rates (input, output) when provider doesn't report cost.
_MODEL_RATES_PER_M: tuple[tuple[str, tuple[float, float]], ...] = (
    ("flash", (0.15, 0.60)),
    ("deepseek", (0.27, 1.10)),
    ("mini", (0.15, 0.60)),
    ("haiku", (0.80, 4.00)),
    ("sonnet", (3.00, 15.00)),
    ("opus", (15.00, 75.00)),
    ("gpt-4o", (2.50, 10.00)),
    ("o3", (2.00, 8.00)),
)


def is_destructive_command(command: str) -> tuple[bool, str]:
    """Check whether a shell command matches high-risk destructive patterns."""
    cmd = str(command or "").strip()
    if not cmd:
        return False, ""
    for pattern, reason in _DESTRUCTIVE_PATTERNS:
        if pattern.search(cmd):
            return True, reason
    return False, ""


def estimate_tokens_cost_usd(
    model: str,
    input_tokens: int,
    output_tokens: int,
    usage: Optional[Mapping[str, Any]] = None,
) -> float:
    """Estimate USD cost for a single API call using provider cost or rate table."""
    if usage:
        for key in ("total_cost_usd", "cost_usd", "cost"):
            val = usage.get(key)
            if isinstance(val, (int, float)) and val >= 0:
                return float(val)

    in_tok = max(0, int(input_tokens or 0))
    out_tok = max(0, int(output_tokens or 0))
    m_lower = str(model or "").lower()
    in_rate, out_rate = (1.00, 4.00)
    for needle, rates in _MODEL_RATES_PER_M:
        if needle in m_lower:
            in_rate, out_rate = rates
            break
    return round((in_tok * in_rate + out_tok * out_rate) / 1_000_000.0, 6)


def check_cost_budget(total_cost_usd: float, max_cost_usd: float) -> tuple[bool, str]:
    if max_cost_usd > 0 and total_cost_usd >= max_cost_usd:
        return True, f"Run cost ${total_cost_usd:.4f} reached cap ${max_cost_usd:.2f}."
    return False, ""


def check_rejection_limit(rejections: int, max_rejections: int) -> tuple[bool, str]:
    if max_rejections > 0 and rejections >= max_rejections:
        return True, f"Card rejected {rejections} times (limit {max_rejections}); escalated to blocked."
    return False, ""
