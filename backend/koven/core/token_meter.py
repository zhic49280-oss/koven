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
- **口径（重要）**：provider 的 ``prompt_tokens`` 天然包含 system prompt、
  工具 schema 与工具结果，不是「``chat_turns`` 的总字符数」。所以压缩阈值
  （P3-03 的 80%）与状态栏占比都必须用 ``measure().total_tokens`` 这个口径，
  不要另算一遍字符估算——两套口径必然漂移。
- **锚点绑定内容指纹**：一次真实用量只对它当时**已计价的那段消息**成立。锚点
  落库时记下 ``(based_on_seq, content_fingerprint)``；之后再测量时，只要
  ``seq<=based_on_seq`` 的消息有任何一个被改写、删掉或折叠（prune / fold /
  重生成），指纹就不匹配，锚点**作废**并退回全量估算——否则会拿旧的真实
  用量去覆盖新的、更短的历史，系统性低估上下文。
- **进程内**：锚点表是进程内字典（一个进程只有一个测量阅读者）；跨进程
  （CLI 与 sidecar 各算各的）不共享，各自下一次真实调用就会重新落锚。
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

import hashlib
import math
import threading
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Optional, Sequence

from koven.core.db import SwarmDB, require_session_id
from koven.providers.usage_hooks import register_usage_sink as _register_usage_sink

__all__ = [
    "BASELINE_ESTIMATED",
    "BASELINE_USAGE",
    "ROLE_FRAME_TOKENS",
    "ProviderAnchor",
    "ProviderUsage",
    "TokenMeasurement",
    "TokenMeter",
    "TokenNode",
    "anchor_for",
    "clear_anchors",
    "content_fingerprint",
    "estimate_message",
    "estimate_text",
    "measure",
    "pressure",
    "record_provider_usage",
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
class ProviderAnchor:
    """一次真实用量落下的锚点：``prompt_tokens`` 覆盖 ``seq<=based_on_seq`` 的消息。

    ``fingerprint`` 是那段消息的 :func:`content_fingerprint`；``turn_count`` /
    ``char_count`` 保留下来只为可观测（排查「为什么锚失效了」），判定只看指纹。
    """

    prompt_tokens: int
    cached_tokens: int
    based_on_seq: int
    fingerprint: str
    turn_count: int = 0
    char_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "prompt_tokens": self.prompt_tokens,
            "cached_tokens": self.cached_tokens,
            "based_on_seq": self.based_on_seq,
            "fingerprint": self.fingerprint,
            "turn_count": self.turn_count,
            "char_count": self.char_count,
        }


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
    #: 生效锚点的内容指纹（``baseline='estimated'`` 时为 ``None``）；
    #: 调用方显式传 ``provider_usage`` 时无法核验指纹，也留 ``None``。
    anchor_fingerprint: Optional[str] = None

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
            "anchor_fingerprint": self.anchor_fingerprint,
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


# ---------------------------------------------------------------------------
# 锚点：真实用量 + 内容指纹（只在指纹不变时才对锚点加增量估算）
# ---------------------------------------------------------------------------

#: 已计价消息的指纹。改这里等于换锚点语义，老锚点会自然全部失效。
_FINGERPRINT_VERSION = b"koven-anchor-v1"


def _content_text(content: Any) -> str:
    """把 turn 的 ``content`` 收敛成字符串（与 :func:`estimate_message` 同口径）。"""
    if content is None:
        return ""
    return content if isinstance(content, str) else str(content)


def content_fingerprint(
    turns: Iterable[Mapping[str, Any]], upto_seq: Optional[int] = None
) -> str:
    """``seq<=upto_seq`` 那段消息的内容指纹（sha256 十六进制）。

    参与哈希的字段：``seq`` / ``role`` / ``content`` 正文 / ``is_compacted``
    折叠标记，以及尾部的 ``(条数, 总字符数)``。因此下面几种变化都会换指纹：

    - 正文被改写（prune 占位、重生成、编辑历史）；
    - 某条被删除（条数 / 字符数变化）；
    - 某条被折叠（``is_compacted`` 0→1，真实 prompt 里它已被机械索引取代）；
    - seq 重排（顺序即 surface 顺序，不能被静默重排）。

    只追加 ``seq>upto_seq`` 的新消息**不影响**指纹——那正是「增量估算」的部分。
    """
    limit = None if upto_seq is None else int(upto_seq)
    rows: list[tuple[int, str, str, str]] = []
    for turn in turns:
        seq = int(turn.get("seq") or 0)
        if limit is not None and seq > limit:
            continue
        rows.append(
            (
                seq,
                str(turn.get("role") or ""),
                _content_text(turn.get("content")),
                "1" if int(turn.get("is_compacted") or 0) else "0",
            )
        )
    rows.sort(key=lambda row: row[0])

    digest = hashlib.sha256(_FINGERPRINT_VERSION)
    chars = 0
    for seq, role, text, compacted in rows:
        chars += len(text)
        digest.update(f"{seq}\x1f{role}\x1f{compacted}\x1f{len(text)}\x1f".encode("utf-8"))
        digest.update(text.encode("utf-8", "surrogatepass"))
        digest.update(b"\x1e")
    digest.update(f"{len(rows)}\x1f{chars}".encode("utf-8"))
    return digest.hexdigest()


#: 进程内锚点表：``session_id -> ProviderAnchor``。跨进程不共享（见模块 docstring）。
_ANCHORS: dict[str, ProviderAnchor] = {}
_ANCHOR_LOCK = threading.RLock()
#: 锚点表上限（长跑进程会切很多会话，超了就丢最早的，锚点丢了只是退回估算）。
_MAX_ANCHORS = 4096


def load_turns(
    session_id: str, db: Optional[SwarmDB] = None
) -> list[dict[str, Any]]:
    """只读取一个会话的 ``chat_turns``（库不存在 = 空，不建库/不迁移）。

    注入 ``db`` 时走 DAL；否则打开默认库文件的**裸连接**只做 SELECT——
    这条路径由用量旁路（网关每次成功调用）触发，绝不能因为「量一下」而给
    用户库跑建表/迁移。
    """
    sid = require_session_id(session_id)
    if db is not None:
        return db.list_turns(sid, limit=_MAX_TURNS)
    from koven.storage.paths import AppPaths

    db_path = AppPaths().db_path
    # 库不存在 = 从未有过会话：空测量，绝不为了「读」而建库。
    if not db_path.exists():
        return []
    return _select_turns_raw(db_path, sid)


def _select_turns_raw(db_path: Any, session_id: str) -> list[dict[str, Any]]:
    """裸连接只读 ``chat_turns``（不发 DDL、不跑迁移；任何失败都当空）。"""
    import sqlite3

    conn: Any = None
    try:
        conn = sqlite3.connect(str(db_path), timeout=0.5)
        rows = conn.execute(
            "SELECT seq, role, content, is_compacted FROM chat_turns "
            "WHERE session_id = ? ORDER BY seq ASC LIMIT ?",
            (session_id, _MAX_TURNS),
        ).fetchall()
    except (sqlite3.Error, OSError):
        return []
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass
    return [
        {
            "seq": row[0],
            "role": row[1],
            "content": row[2],
            "is_compacted": row[3] if len(row) > 3 else 0,
        }
        for row in rows
    ]


def record_provider_usage(
    session_id: str,
    usage: Any,
    seq: Optional[int] = None,
    *,
    turns: Optional[Sequence[Mapping[str, Any]]] = None,
    db: Optional[SwarmDB] = None,
) -> Optional[ProviderAnchor]:
    """把一次**真实的** provider 用量落成锚点；落不了锚时返回 ``None``。

    调用点：``providers.gateway`` 在成功调用结束后广播 usage，本模块注册的
    默认 sink 转调这里（见 :func:`_default_usage_sink`）。

    ``seq`` 是这次请求真正发出去的最后一条消息的 ``seq``（``based_on_seq``）；
    不给时取当前快照的最大 ``seq``——gateway 在流式返回、调用方写回本轮回复
    **之前**落锚，所以这两者相等。

    拒绝落锚（返回 ``None``，不写任何状态）的情形：

    - ``prompt_tokens <= 0``：provider 没报真实用量，拿它当锚等于编数；
    - 没有已计价消息（``seq <= 0``）或 ``seq`` 超过快照最大 seq：锚点声称覆盖
      的路由不存在的消息，贴上去只会错；
    - 会话 id 非法。
    """
    try:
        sid = require_session_id(session_id)
    except ValueError:
        return None
    try:
        record = _coerce_usage(usage)
    except (TypeError, ValueError):
        return None
    if record is None or int(record.prompt_tokens) <= 0:
        return None

    snapshot = list(turns) if turns is not None else load_turns(sid, db)
    max_seq = max((int(turn.get("seq") or 0) for turn in snapshot), default=0)
    anchor_seq = int(seq) if seq is not None else max_seq
    if anchor_seq <= 0 or anchor_seq > max_seq:
        return None
    priced = [turn for turn in snapshot if int(turn.get("seq") or 0) <= anchor_seq]
    if not priced:
        return None

    anchor = ProviderAnchor(
        prompt_tokens=int(record.prompt_tokens),
        cached_tokens=int(record.cached_tokens),
        based_on_seq=anchor_seq,
        fingerprint=content_fingerprint(priced, anchor_seq),
        turn_count=len(priced),
        char_count=sum(len(_content_text(turn.get("content"))) for turn in priced),
    )
    with _ANCHOR_LOCK:
        _ANCHORS[sid] = anchor
        while len(_ANCHORS) > _MAX_ANCHORS:
            _ANCHORS.pop(next(iter(_ANCHORS)), None)
    return anchor


def anchor_for(session_id: str) -> Optional[ProviderAnchor]:
    """当前生效（尚未被测量判定失效）的锚点；没有则 ``None``。"""
    with _ANCHOR_LOCK:
        return _ANCHORS.get(str(session_id))


def clear_anchors(session_id: Optional[str] = None) -> int:
    """丢掉锚点（``session_id=None`` 清空全部）；返回被丢掉的数量。"""
    with _ANCHOR_LOCK:
        if session_id is None:
            removed = len(_ANCHORS)
            _ANCHORS.clear()
            return removed
        return 1 if _ANCHORS.pop(str(session_id), None) is not None else 0


def _drop_anchor(session_id: str) -> None:
    with _ANCHOR_LOCK:
        _ANCHORS.pop(session_id, None)


def _usable_anchor(
    session_id: str, turns: Sequence[Mapping[str, Any]], based_on_seq: int
) -> Optional[ProviderAnchor]:
    """取锚点并核验指纹；不可用就地作废（返回 ``None``）。

    失效规则（任一命中就作废，退回全量估算）：

    1. 锚点覆盖到 ``based_on_seq`` 之后（历史被裁到比锚点更短）；
    2. ``seq<=based_on_seq`` 的消息指纹变了（改写 / 删除 / 折叠 / 重排）。
    """
    anchor = anchor_for(session_id)
    if anchor is None:
        return None
    if anchor.based_on_seq > int(based_on_seq):
        _drop_anchor(session_id)
        return None
    if content_fingerprint(turns, anchor.based_on_seq) != anchor.fingerprint:
        _drop_anchor(session_id)
        return None
    return anchor


def _default_usage_sink(**payload: Any) -> None:
    """``core.token_meter`` 注册到 ``providers.usage_hooks`` 的默认落锚点。

    gateway 每次**成功**调用结束时广播一次；这里只做「落锚」，失败静默。
    """
    session_id = str(payload.get("session_id") or "").strip()
    if not session_id:
        return
    try:
        prompt_tokens = int(payload.get("prompt_tokens") or 0)
        cached_tokens = int(payload.get("cached_tokens") or 0)
    except (TypeError, ValueError):
        return
    record_provider_usage(
        session_id,
        ProviderUsage(prompt_tokens=prompt_tokens, cached_tokens=cached_tokens),
    )


#: 导入本模块即在网关用量钩子上挂默认落锚点（幂等：模块只导入一次）。
_USAGE_SINK_UNREGISTER = _register_usage_sink(_default_usage_sink)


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
        return load_turns(session_id, self._db)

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
        - 锚点来源：显式 ``provider_usage`` 优先；不给时用
          :func:`record_provider_usage` 落下的进程内锚点（须通过内容指纹核验）。
          进程内锚点只对真 ``SwarmDB`` 投影生效；注入内存快照（worker_loop 的
          ``_SurfaceTurns``）时必须显式传 ``provider_usage``，否则一律按估算。
        - usage 的 ``based_on_seq`` 缺失、超过当前 ``based_on_seq``，或锚点
          覆盖的消息指纹已变时**不采用**该锚点，``baseline`` 标 ``estimated``
          （宁可重算，也不贴错历史）。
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
        anchor_fingerprint: Optional[str] = None
        # 进程内锚点表只对「同一个 DB 投影」成立：worker_loop 注入的是内存
        # messages 快照（``_SurfaceTurns``，seq/正文都与 chat_turns 不同域），
        # 拿它去核验 DB 锚点必然不匹配——那会把真实锚点误删，所以只对真库启用。
        db_domain = self._db is None or isinstance(self._db, SwarmDB)
        if usage is None and db_domain:
            stored = _usable_anchor(sid, turns, based_on_seq)
            if stored is not None:
                usage = ProviderUsage(
                    prompt_tokens=stored.prompt_tokens,
                    cached_tokens=stored.cached_tokens,
                    based_on_seq=stored.based_on_seq,
                )
                anchor_fingerprint = stored.fingerprint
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
            anchor_fingerprint = None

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
            anchor_fingerprint=anchor_fingerprint,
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
