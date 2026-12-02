"""后端日志落盘与强制密钥脱敏（``logs/backend.log``）。

安全红线（05 P1-05 / 01 §4.8）：任何日志行在写入磁盘前都必须经过
:class:`SecretRedactionFilter`，``sk-*``、``Bearer *``、``AIza*``、``ghp_*`` 只保留
可识别前缀与末 4 位（如 ``sk-****7890``），严禁完整密钥进入日志文件。

脱敏在 **Filter + Formatter** 两处执行：Filter 处理 ``msg % args``，Formatter 再处理
最终格式化结果（含异常堆栈），任意一条路径都不会漏掉明文。
"""

from __future__ import annotations

import logging
import os
import re
from typing import Final, Pattern

from .paths import AppPaths

__all__ = [
    "SecretRedactionFilter",
    "RedactingFormatter",
    "redact_secrets",
    "setup_logging",
    "LOGGER_NAME",
    "LOG_FORMAT",
]

LOGGER_NAME: Final = "dev_swarm"
LOG_FORMAT: Final = "%(asctime)s %(levelname)s %(name)s %(message)s"
_MANAGED_ATTR: Final = "_dev_swarm_managed_handler"
#: 只保留末 4 位；不足 4 位时全部打码（理论上正则已保证足够长度）。
_TAIL_KEEP: Final = 4


def _tail(token: str, keep: int = _TAIL_KEEP) -> str:
    return token[-keep:] if len(token) > keep else "****"


def _mask_sk(match: re.Match[str]) -> str:
    return f"sk-****{_tail(match.group(0)[3:])}"


def _mask_bearer(match: re.Match[str]) -> str:
    header, token = match.group(1), match.group(2)
    return f"{header}****{_tail(token)}"


def _mask_aiza(match: re.Match[str]) -> str:
    return f"AIza****{_tail(match.group(0)[4:])}"


def _mask_ghp(match: re.Match[str]) -> str:
    return f"ghp_****{_tail(match.group(0)[4:])}"


# 顺序：先 Bearer（可能包住 sk-/AIza 形态），再各供应商前缀。
_SECRET_RULES: Final[tuple[tuple[Pattern[str], object], ...]] = (
    (re.compile(r"(Bearer\s+)(\S+)"), _mask_bearer),
    (re.compile(r"sk-[A-Za-z0-9]{8,}"), _mask_sk),
    (re.compile(r"AIza[0-9A-Za-z_\-]{8,}"), _mask_aiza),
    (re.compile(r"ghp_\S+"), _mask_ghp),
)


def redact_secrets(text: object) -> str:
    """把文本中所有命中的密钥替换为 ``<prefix>****<末4位>``（幂等）。"""
    result = text if isinstance(text, str) else str(text)
    for pattern, repl in _SECRET_RULES:
        result = pattern.sub(repl, result)  # type: ignore[arg-type]
    return result


class SecretRedactionFilter(logging.Filter):
    """在日志记录进入 Handler 前重写消息，抹掉明文密钥。"""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # noqa: BLE001 - 格式化失败也必须继续写日志
            message = str(record.msg)
            record.args = ()
        redacted = redact_secrets(message)
        record.msg = redacted
        record.args = ()
        return True


class RedactingFormatter(logging.Formatter):
    """对最终输出（含异常堆栈）再做一次脱敏的 Formatter。"""

    def format(self, record: logging.LogRecord) -> str:
        return redact_secrets(super().format(record))


def setup_logging(
    paths: AppPaths | str | os.PathLike[str] | None = None,
    level: int = logging.INFO,
    *,
    logger_name: str = LOGGER_NAME,
) -> logging.Logger:
    """配置 ``dev_swarm`` 日志器写入 ``<root>/logs/backend.log``（幂等）。

    - 不向 root logger 传播，避免污染宿主进程/控制台；
    - 重复调用会先关闭本模块自己安装的 FileHandler，不会重复写同一行；
    - 文件以 UTF-8 追加写入，脱敏 Filter/Formatter 强制生效。
    """
    if isinstance(paths, AppPaths):
        app_paths = paths
    elif paths is None:
        app_paths = AppPaths()
    else:
        app_paths = AppPaths(paths)

    logger = logging.getLogger(logger_name)
    logger.setLevel(level)
    logger.propagate = False

    for handler in list(logger.handlers):
        if getattr(handler, _MANAGED_ATTR, False):
            logger.removeHandler(handler)
            handler.close()

    log_path = app_paths.log_path
    log_path.parent.mkdir(parents=True, exist_ok=True)
    handler = logging.FileHandler(log_path, mode="a", encoding="utf-8", delay=False)
    setattr(handler, _MANAGED_ATTR, True)
    handler.setFormatter(RedactingFormatter(LOG_FORMAT))
    handler.addFilter(SecretRedactionFilter())
    logger.addHandler(handler)
    return logger
