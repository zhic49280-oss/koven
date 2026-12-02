"""上下文计量独立服务（A-008 / 05 P3-03 前置件，core 层，纯 stdlib）。

设计依据 ``docs/design/PARITY_AUDIT.md`` §1 面 2 与 ``AMENDMENTS.md`` A-008：

- 参照实现 ``dsh`` 的 ``ctx.tokenMeter`` 是「usage 锚点 + 增量重定价 + 每
  surface node 单价」的独立服务；本模块把这条测量能力从编排里拆出来，P3-03
  的 80% 判断只依赖 :func:`measure` 的结果，不再散落「估个 token」的魔法数字。
- **CJK 感知**：``dsh`` 的 README 自认 4 字符/token 会低估中文，因此这里按字符
  类分别定价（见 :func:`estimate_text`），而不是照搬 ASCII 的粗估。
- **usage 锚点**：provider 回报的真实 ``prompt_tokens`` 覆盖它当时覆盖的那段
  历史；之后新增的 turn 才用估算补齐（:attr:`TokenMeasurement.surface_delta`）。
  锚点没有携带 ``based_on_seq`` 时不猜——直接退回全量估算并在结果标
  ``baseline='estimated'``，避免把真实用量错误地贴到别的历史快照上。
- **纯读**：只调用 ``SwarmDB`` 的 SELECT 类接口（``list_turns``），不进入
  ``tx()``、不写任何表；数据库文件不存在或会话不存在时返回空测量。

估算误差预算（供 P3-03/P3-08 使用，不是精确计费）：

===========  =========================  =========================
字符类        规则                        依据
===========  =========================  =========================
CJK / 全角    1 char ≈ 1 token           中日韩统一表意/假名/谚文按字计
ASCII         4 chars ≈ 1 token          英文 BPE 常见压缩比
空白          1 char ≈ 1/6 token         空格/换行几乎不单独成 token
其他 Unicode  1 char ≈ 0.75 token         保守取值，避免系统性低估
===========  =========================  =========================
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Mapping, Optional

from dev_swarm.core.db import SwarmDB, require_session_id

__all__ = [
    "BASELINE_ESTIMATED",
    "BASELINE_USAGE",
    "ROLE_FRAME_TOKENS",
    "ProviderUsage",
    "TokenMeasurement",
    "TokenMeter",
    "TokenNode",
    "estimate_message",
    "estimate_text",
    "measure",
    "pressure",
]

BASELINE_ESTIMATED = "estimated"
BASELINE_USAGE = "usage"

#: 每条消息的角色/分隔框开销（``<|role|>`` + 结尾标记的保守常量）。
ROLE_FRAME_TOKENS = 4

#: 单次测量最多读取的 turn 数（远大于任何真实会话；防止无界遍历）。
_MAX_TURNS = 1_000_000

_CJK_TOKENS_PER_CHAR = 1.0
_ASCII_TOKENS_PER_CHAR = 0.25
_WHITESPACE_TOKENS_PER_CHAR = 1.0 / 6.0
_OTHER_UNICODE_TOKENS_PER_CHAR = 0.75

#: CJK 码位区间（含常用标点、假名、谚文与扩展区）。闭区间。
_CJK_RANGES: tuple[tuple[int, int], ...] = (
    (0x1100, 0x11FF),  # Hangul Jamo
    (0x20000, 0x2FA1F),  # CJK 扩展 B~F / 兼容补充
    (0x2E80, 0x2EFF),  # CJK 部首补充
    (0x3000, 0x303F),  # CJK 标点（U+3000 全角空格先按空白计）
    (0x3040, 0x309F),  # Hiragana
    (0x30A0, 0x30FF),  # Katakana
    (0x3130, 0x318F),  # Hangul Compatibility Jamo
    (0x3400, 0x4DBF),  # CJK 扩展 A
    (0x4E00, 0x9FFF),  # CJK 统一表意文字
    (0xA960, 0xA97F),  # Hangul Jamo Extended-A
    (0xAC00, 0xD7AF),  # Hangul 音节
    (0xD7B0, 0xD7FF),  # Hangul Jamo Extended-B
    (0xF900, 0xFAFF),  # CJK 兼容表意文字
    (0xFE30, 0xFE4F),  # CJK 兼容形式
    (0xFF00, 0xFFEF),  # 全角/半角形式
)


def _is_cjk(char: str) -> bool:
    code = ord(char)
    for start, end in _CJK_RANGES:
        if start <= code <= end:
            return True
    return False


def estimate_text(text: Any) -> int:
    """估算一段文本的 token 数（CJK 感知，向上取整）。

    ``None`` / 空串返回 ``0``；空白优先按 1/6 计（包括全角空格 U+3000）。
    返回值为整数，且对文本长度单调不减（更长文本的 token 不会更少）。
    """
    if text is None:
        return 0
    raw = text if isinstance(text, str) else str(text)
    if not raw:
        return 0
    total = 0.0
    for char in raw:
        if char.isspace():
            total += _WHITESPACE_TOKENS_PER_CHAR
        elif ord(char) < 0x80:
            total += _ASCII_TOKENS_PER_CHAR
        elif _is_cjk(char):
            total += _CJK_TOKENS_PER_CHAR
        else:
            total += _OTHER_UNICODE_TOKENS_PER_CHAR
    return int(math.ceil(round(total, 9)))


def estimate_message(role: Any, content: Any) -> int:
    """单条消息的 token 估算 = 内容估算 + 固定角色框开销 :data:`ROLE_FRAME_TOKENS`。

    角色名本身不额外计费：真实 chat 模板里角色只占固定几个 special token，
    逐字符算 ``role`` 反而会随角色名长短抖动。
    """
    return estimate_text(content) + ROLE_FRAME_TOKENS


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ProviderUsage:
    """provider 回报的真实用量，必须声明它覆盖到哪个 ``seq`` 才能当锚点。

    ``prompt_tokens`` 是**输入**总量（含 cached 命中部分）；``cached_tokens``
    只是价格折扣信息，不参与上下文占用计算。
    """

    prompt_tokens: int
    cached_tokens: int = 0
    based_on_seq: Optional[int] = None

    def __post_init__(self) -> None:
        if int(self.prompt_tokens) < 0:
            raise ValueError("prompt_tokens 不能为负")
        if int(self.cached_tokens) < 0:
            raise ValueError("cached_tokens 不能为负")
        if self.based_on_seq is not None and int(self.based_on_seq) < 0:
            raise ValueError("based_on_seq 不能为负")

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "ProviderUsage":
        if "prompt_tokens" not in value:
            raise ValueError("provider_usage 缺少 prompt_tokens")
        anchor = value.get("based_on_seq")
        if anchor is None:
            anchor = value.get("anchor_seq")
        if anchor is None:
            anchor = value.get("seq")
        return cls(
            prompt_tokens=int(value.get("prompt_tokens") or 0),
            cached_tokens=int(value.get("cached_tokens") or 0),
            based_on_seq=int(anchor) if anchor is not None else None,
        )


@dataclass(frozen=True)
class TokenNode:
    """surface 上的单个节点单价（对应 ``chat_turns`` 的一行）。"""

    seq: int
    role: str
    tokens: int


@dataclass(frozen=True)
class TokenMeasurement:
    """一次上下文测量的结果快照（不可变，可安全跨线程/事件传递）。"""

    session_id: str
    based_on_seq: int
    nodes: tuple[TokenNode, ...] = field(default_factory=tuple)
    surface_tokens: int = 0
    surface_delta: int = 0
    total_tokens: int = 0
    output_reserve: int = 0
    baseline: str = BASELINE_ESTIMATED
    context_window: Optional[int] = None
    provider_prompt_tokens: Optional[int] = None
    cached_tokens: int = 0
    provider_anchor_seq: Optional[int] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "based_on_seq": self.based_on_seq,
            "nodes": [
                {"seq": n.seq, "role": n.role, "tokens": n.tokens} for n in self.nodes
            ],
            "surface_tokens": self.surface_tokens,
            "surface_delta": self.surface_delta,
            "total_tokens": self.total_tokens,
            "output_reserve": self.output_reserve,
            "baseline": self.baseline,
            "context_window": self.context_window,
            "provider_prompt_tokens": self.provider_prompt_tokens,
            "cached_tokens": self.cached_tokens,
            "provider_anchor_seq": self.provider_anchor_seq,
        }


# ---------------------------------------------------------------------------
# 服务
# ---------------------------------------------------------------------------


def _coerce_usage(
    provider_usage: Optional[Any],
) -> Optional[ProviderUsage]:
    if provider_usage is None:
        return None
    if isinstance(provider_usage, ProviderUsage):
        return provider_usage
    if isinstance(provider_usage, Mapping):
        return ProviderUsage.from_mapping(provider_usage)
    raise TypeError("provider_usage 必须是 ProviderUsage 或含 prompt_tokens 的映射")


class TokenMeter:
    """只读的上下文计量器：注入 ``SwarmDB`` 或按需打开默认库。

    ``db`` 必须是已初始化 schema 的 ``SwarmDB``；本类从不调用写接口，
    因此同一实例可以被多个只读调用方共享。
    """

    def __init__(self, db: Optional[SwarmDB] = None) -> None:
        self._db = db
        self._owns_db = False

    # ---- 读路径 -------------------------------------------------------

    def _load_turns(self, session_id: str) -> list[dict[str, Any]]:
        if self._db is not None:
            return self._db.list_turns(session_id, limit=_MAX_TURNS)
        from dev_swarm.storage.paths import AppPaths

        db_path = AppPaths().db_path
        # 库不存在 = 从未有过会话：空测量，绝不为了「读」而建库/迁移。
        if not db_path.exists():
            return []
        db = SwarmDB(db_path)
        try:
            return db.list_turns(session_id, limit=_MAX_TURNS)
        finally:
            db.close()

    def measure(
        self,
        session_id: str,
        *,
        context_window: Optional[int] = None,
        provider_usage: Optional[Any] = None,
        output_reserve: int = 0,
    ) -> TokenMeasurement:
        """测量会话当前 surface 的 token 占用。

        - ``nodes`` / ``surface_tokens``：对 ``chat_turns`` 全量的逐节点估算；
        - ``surface_delta``：本次相对锚点新增的估算量（无锚点时等于全量）；
        - ``total_tokens``：锚点可用时 = ``prompt_tokens + surface_delta +
          output_reserve``，否则 = ``surface_tokens + output_reserve``；
        - usage 的 ``based_on_seq`` 缺失或超过当前 ``based_on_seq`` 时**不采用**
          该锚点，``baseline`` 标 ``estimated``（宁可重算，也不贴错历史）。
        """
        sid = require_session_id(session_id)
        if output_reserve < 0:
            raise ValueError("output_reserve 不能为负")
        if context_window is not None and int(context_window) < 0:
            raise ValueError("context_window 不能为负（<=0 由 pressure 拒绝）")

        turns = self._load_turns(sid)
        based_on_seq = max((int(t.get("seq") or 0) for t in turns), default=0)
        nodes = tuple(
            TokenNode(
                seq=int(turn.get("seq") or 0),
                role=str(turn.get("role") or ""),
                tokens=estimate_message(turn.get("role"), turn.get("content")),
            )
            for turn in turns
        )
        surface_tokens = sum(node.tokens for node in nodes)

        usage = _coerce_usage(provider_usage)
        aligned = (
            usage is not None
            and usage.based_on_seq is not None
            and int(usage.based_on_seq) <= based_on_seq
        )
        if aligned:
            anchor_seq = int(usage.based_on_seq)  # type: ignore[arg-type]
            surface_delta = sum(node.tokens for node in nodes if node.seq > anchor_seq)
            total_tokens = int(usage.prompt_tokens) + surface_delta + int(output_reserve)  # type: ignore[union-attr]
            baseline = BASELINE_USAGE
            provider_prompt_tokens: Optional[int] = int(usage.prompt_tokens)  # type: ignore[union-attr]
            cached_tokens = int(usage.cached_tokens)  # type: ignore[union-attr]
            provider_anchor_seq: Optional[int] = anchor_seq
        else:
            surface_delta = surface_tokens
            total_tokens = surface_tokens + int(output_reserve)
            baseline = BASELINE_ESTIMATED
            provider_prompt_tokens = None
            cached_tokens = 0
            provider_anchor_seq = None

        return TokenMeasurement(
            session_id=sid,
            based_on_seq=based_on_seq,
            nodes=nodes,
            surface_tokens=surface_tokens,
            surface_delta=surface_delta,
            total_tokens=total_tokens,
            output_reserve=int(output_reserve),
            baseline=baseline,
            context_window=int(context_window) if context_window is not None else None,
            provider_prompt_tokens=provider_prompt_tokens,
            cached_tokens=cached_tokens,
            provider_anchor_seq=provider_anchor_seq,
        )

    def pressure(self, session_id: str, context_window: int) -> float:
        """上下文占用比例（0..1 截断）；``context_window <= 0`` 抛 ``ValueError``。"""
        window = int(context_window)
        if window <= 0:
            raise ValueError("context_window 必须为正数（P3-03 的 80% 阈值依赖窗口大小）")
        total = self.measure(session_id, context_window=window).total_tokens
        return max(0.0, min(1.0, total / window))


_DEFAULT_METER = TokenMeter()


def measure(
    session_id: str,
    *,
    context_window: Optional[int] = None,
    provider_usage: Optional[Any] = None,
    output_reserve: int = 0,
    db: Optional[SwarmDB] = None,
) -> TokenMeasurement:
    """模块级便捷入口（默认库按需打开；测试/编排可注入 ``db``）。"""
    meter = TokenMeter(db) if db is not None else _DEFAULT_METER
    return meter.measure(
        session_id,
        context_window=context_window,
        provider_usage=provider_usage,
        output_reserve=output_reserve,
    )


def pressure(session_id: str, context_window: int, *, db: Optional[SwarmDB] = None) -> float:
    """模块级便捷入口：:meth:`TokenMeter.pressure`。"""
    meter = TokenMeter(db) if db is not None else _DEFAULT_METER
    return meter.pressure(session_id, context_window)
