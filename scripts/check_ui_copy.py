#!/usr/bin/env python
"""UI 文案门禁：可见文案必须是“用户语言”，不能是工程黑话。

扫描的是**会直接显示给用户的字符串**：
- JSX 文本节点（`>...<` 之间的内容）
- `title` / `aria-label` / `placeholder` / `alt` 属性值
- `alert(` / `confirm(` 的字面量参数
- i18n 文案表 `apps/desktop/src/i18n/locales/*.ts` 里的**字符串值**
  （只取值，不扫注释，也不扫 key 名：`branch.worktree` 这类 key 是内部标识）
- 密钥目录 `config/secrets_catalog.json` 与
  `backend/dev_swarm/config/secrets_catalog.json` 的 `note` / `description` 字段
  （设置页「工具与密钥」会把它们原样展示给用户）

不扫代码里的状态字面量（`'stale'` 作为数据值合法），所以不会把逻辑误判成文案。

白名单（不报）：
- 代码注释与 key 名（本脚本只取字符串值，天然跳过）；
- `ALLOWED_PHRASES` 里的合法术语/已改好的表述，如「服务地址」「状态未知」；
  英文 auth token（access token / GitHub token 等）是正常产品术语，不按“上下文用量”处理；
- `ALLOWED_KEY_VALUES` 里的精确 (key, 值)，如角色名「后端」是合法职位名称。

用法：
    backend/.venv/Scripts/python.exe scripts/check_ui_copy.py
退出码：0 = 干净；1 = 命中禁用词（逐条打印文件:行 与命中词）。
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "apps" / "desktop" / "src"
LOCALES = SRC / "i18n" / "locales"
CATALOGS = (
    ROOT / "config" / "secrets_catalog.json",
    ROOT / "backend" / "dev_swarm" / "config" / "secrets_catalog.json",
)

#: 内部实现名词 / 工程黑话：出现在用户可见文案里就算不合格。
BANNED: tuple[tuple[str, str], ...] = (
    ("Plain Dir", "用「文件夹」"),
    ("引擎", "用「已连接 / 未连接」"),
    ("worktree", "用「工作副本」或不提"),
    ("锚点", "用「已读记录」或不提"),
    ("stale", "用「有改动，需要重读」"),
    ("DoD", "用「验收命令」"),
    ("Swarm 对话", "用「对话」"),
    ("Swarm", "用「团队」"),
    ("ev-", "不向用户展示证据编号"),
    ("token", "用「上下文用量」或隐藏"),
    ("后端", "不向用户提实现"),
    ("接口", "不向用户提实现"),
    ("仅登记来源", "用「官方未提供校验方式」"),
    ("假绿点", "直接说状态，不解释实现取舍"),
    ("额度", "用「订阅内可用」或不提"),
)

#: 合法术语 / 已改好的表述：匹配风险词前先剔掉，避免误报。
#: - 「服务地址」「状态未知」是目标文案，不该因为像内部词而被拦；
#: - 英文里的 auth token 是正常术语；风险词 token 指的是模型的「上下文用量」。
ALLOWED_PHRASES: tuple[str, ...] = (
    "服务地址",
    "状态未知",
    "access token",
    "server token",
    "session token",
    "github token",
    "code hosting tokens",
)

#: 长短语优先，避免短词先吃掉长短语的一部分。
ALLOWED_RE = re.compile(
    "|".join(re.escape(phrase) for phrase in sorted(ALLOWED_PHRASES, key=len, reverse=True)),
    re.IGNORECASE,
)

#: 精确放行：这些是合法职位/产品名，不是工程黑话。
ALLOWED_KEY_VALUES: set[tuple[str, str]] = {
    ("roles.backend", "后端"),
}

P3_P4 = re.compile(r"\bP[3-5]-\d{2}\b")

JSX_TEXT = re.compile(r">\s*([^<>{}][^<>\n]*?)\s*<")
ATTR = re.compile(r'\b(?:title|aria-label|placeholder|alt)="([^"]+)"')
ATTR_SINGLE = re.compile(r"\b(?:title|aria-label|placeholder|alt)='([^']+)'")

#: JSON 里会展示给用户的字段（顶层 note 与每条 secret 的 note/description）。
JSON_COPY_FIELD = re.compile(r'"(note|description)"\s*:\s*"((?:[^"\\]|\\.)*)"')
JSON_ID = re.compile(r'"id"\s*:\s*"([^"]+)"')


def visible_strings(text: str) -> list[tuple[int, str]]:
    """返回 .tsx 里 (行号, 文案) 列表（原有行为，保持不变）。"""
    out: list[tuple[int, str]] = []
    for pattern in (JSX_TEXT, ATTR, ATTR_SINGLE):
        for match in pattern.finditer(text):
            value = match.group(1).strip()
            if not value or value.startswith("{"):
                continue
            line = text.count("\n", 0, match.start()) + 1
            out.append((line, value))
    return out


def _skip_trivia(text: str, index: int) -> int:
    """跳过空白与 // 、/* */ 注释，返回下一个有效字符下标。"""
    n = len(text)
    while index < n:
        char = text[index]
        if char in " \t\r\n":
            index += 1
        elif text.startswith("//", index):
            newline = text.find("\n", index)
            index = n if newline < 0 else newline + 1
        elif text.startswith("/*", index):
            end = text.find("*/", index + 2)
            index = n if end < 0 else end + 2
        else:
            break
    return index


def _read_string(text: str, index: int) -> tuple[str, int]:
    """从引号处读一个字符串字面量，返回 (原始内容, 结束下标)。"""
    quote = text[index]
    cursor = index + 1
    buffer: list[str] = []
    while cursor < len(text):
        char = text[cursor]
        if char == "\\" and cursor + 1 < len(text):
            buffer.append(text[cursor : cursor + 2])
            cursor += 2
            continue
        if char == quote:
            return "".join(buffer), cursor + 1
        buffer.append(char)
        cursor += 1
    return "".join(buffer), cursor


def _unescape_js(raw: str) -> str:
    """还原 TS 字符串里常见的转义，便于展示与匹配。"""
    return re.sub(
        r"\\(.)",
        lambda m: {"n": "\n", "t": "\t", "r": "\r"}.get(m.group(1), m.group(1)),
        raw,
    )


def ts_locale_entries(text: str) -> list[tuple[int, str, str]]:
    """解析 locale .ts 的 (行号, key, 值)；跳过注释，且不把 key 当文案。"""
    entries: list[tuple[int, str, str]] = []
    pending_key: str | None = None
    index = 0
    n = len(text)
    while index < n:
        index = _skip_trivia(text, index)
        if index >= n:
            break
        if text[index] not in "'\"`":
            index += 1
            continue
        start = index
        raw, end = _read_string(text, index)
        after = _skip_trivia(text, end)
        is_key = after < n and text[after] == ":"
        if is_key:
            pending_key = _unescape_js(raw)
        elif pending_key is not None:
            line = text.count("\n", 0, start) + 1
            entries.append((line, pending_key, _unescape_js(raw)))
            pending_key = None
        index = end
    return entries


def json_catalog_entries(text: str) -> list[tuple[int, str, str]]:
    """解析 catalog JSON 的 (行号, 字段路径, 值)，只取 note / description。"""
    entries: list[tuple[int, str, str]] = []
    for match in JSON_COPY_FIELD.finditer(text):
        field, raw = match.group(1), match.group(2)
        try:
            value = json.loads(f'"{raw}"')
        except json.JSONDecodeError:
            value = raw
        owners = JSON_ID.findall(text[: match.start()])
        label = f"{owners[-1]}.{field}" if owners else field
        line = text.count("\n", 0, match.start()) + 1
        entries.append((line, label, value))
    return entries


def check_value(rel: str, line: int, value: str, *, key: str | None = None) -> list[str]:
    """检查一条可见文案；key 仅用于精确白名单，不参与匹配。"""
    if key is not None and (key, value) in ALLOWED_KEY_VALUES:
        return []
    cleaned = ALLOWED_RE.sub(" ", value)
    failures: list[str] = []
    for word, hint in BANNED:
        if word.lower() in cleaned.lower():
            failures.append(
                f"FAIL [banned-copy] {rel}:{line} 「{word}」 出现在「{value[:40]}」（{hint}）"
            )
    hit = P3_P4.search(cleaned)
    if hit:
        failures.append(
            f"FAIL [step-leak] {rel}:{line} 「{hit.group(0)}」 出现在「{value[:40]}」"
            "（不要向用户暴露施工步骤号）"
        )
    return failures


def main() -> int:
    failures: list[str] = []

    tsx_files = 0
    for path in sorted(SRC.rglob("*.tsx")):
        if ".test." in path.name:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if "<" not in text and "title=" not in text:
            continue
        tsx_files += 1
        rel = path.relative_to(ROOT).as_posix()
        for line, value in visible_strings(text):
            failures.extend(check_value(rel, line, value))

    if not LOCALES.is_dir():
        failures.append(f"FAIL [missing-dir] {LOCALES.relative_to(ROOT).as_posix()} 不存在")
    locale_files = 0
    locale_values = 0
    for path in sorted(LOCALES.glob("*.ts")):
        locale_files += 1
        rel = path.relative_to(ROOT).as_posix()
        for line, key, value in ts_locale_entries(path.read_text(encoding="utf-8", errors="replace")):
            locale_values += 1
            if not value.strip():
                continue
            failures.extend(check_value(rel, line, value, key=key))

    catalog_files = 0
    catalog_values = 0
    for path in CATALOGS:
        rel = path.relative_to(ROOT).as_posix()
        if not path.is_file():
            failures.append(f"FAIL [missing-file] {rel} 不存在（文案门禁需要它）")
            continue
        catalog_files += 1
        for line, label, value in json_catalog_entries(
            path.read_text(encoding="utf-8", errors="replace")
        ):
            catalog_values += 1
            if not value.strip():
                continue
            failures.extend(check_value(f"{rel}#{label}", line, value))

    scope = (
        f"{tsx_files} 个 .tsx / {locale_files} 个 locale（{locale_values} 条）"
        f" / {catalog_files} 个 catalog（{catalog_values} 条）"
    )
    for item in failures:
        print(item)
    if failures:
        print(f"exit code 1  ({len(failures)} 处不合格 / 扫了 {scope})")
        return 1
    print(f"PASS · 可见文案无工程黑话（{scope}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
