"""本地存储层（分层 1）：数据目录、JSON 配置、日志脱敏。

只允许依赖 ``schemas`` 与标准库；业务层通过本包访问磁盘，禁止自行拼数据目录。
"""

from __future__ import annotations

from .attachments import (
    ALLOWED_MIME_TYPES,
    MAX_ATTACHMENT_BYTES,
    MIME_BY_EXT,
    AttachmentError,
    AttachmentMeta,
    AttachmentStore,
    AttachmentTooLargeError,
    UnsupportedAttachmentError,
)
from .config_store import CONFIG_FILENAMES, DEFAULT_CONFIGS, ConfigStore
from .logging_setup import (
    LOG_FORMAT,
    LOGGER_NAME,
    RedactingFormatter,
    SecretRedactionFilter,
    redact_secrets,
    setup_logging,
)
from .paths import (
    DEFAULT_APP_DIR_NAME,
    MANAGED_DIRS,
    AppPaths,
    PathEscapeError,
    default_home,
)

__all__ = [
    "AppPaths",
    "PathEscapeError",
    "MANAGED_DIRS",
    "DEFAULT_APP_DIR_NAME",
    "default_home",
    "AttachmentStore",
    "AttachmentMeta",
    "AttachmentError",
    "AttachmentTooLargeError",
    "UnsupportedAttachmentError",
    "ALLOWED_MIME_TYPES",
    "MAX_ATTACHMENT_BYTES",
    "MIME_BY_EXT",
    "ConfigStore",
    "CONFIG_FILENAMES",
    "DEFAULT_CONFIGS",
    "setup_logging",
    "redact_secrets",
    "SecretRedactionFilter",
    "RedactingFormatter",
    "LOGGER_NAME",
    "LOG_FORMAT",
]
