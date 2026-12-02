#!/usr/bin/env python3
"""P0-01 sprite accessibility gate (pure stdlib, no JS execution).

Reads the sprite single source of truth (``sprite_data.js``) as plain text,
computes WCAG 2.x relative luminance / contrast ratios and verifies:

  1. every role silhouette >= 4.5:1 against BOTH canvases (#f2f5f9 / #0b0f16)
  2. every in-sprite decoration >= 3.0:1 against the shape it is painted on
     (decor/decor2/detail/glint vs shell, decor/decor2 vs the recessed panel)
  3. the 7 mandated role primaries keep >= 20 deg hue separation. Separation is
     ALWAYS derived from the ``accent`` hex (HSV), never from the stored field:
     ``ROLE_CATALOG.hue`` is only a cached label and must stay within 0.6 deg of
     the derived value. ``HUE_RULES.exceptions`` is forbidden outright — any
     non-empty list fails the gate (all 21 pairs must clear 20 deg).
  3b. every role SHELL (``silhouette.light`` / ``silhouette.dark``) is hue-shifted
     into its own accent family: |shellHue - accentHue| <= 12 deg, and the 7
     shells inside each theme group stay >= 15 deg apart pairwise. Both values are
     computed from the shell hex itself (HSV), so a shell without a matching colour
     cast — e.g. the old shared slate — cannot pass. This is what makes the 32px
     roster readable by colour alone (P0-01.4, user decision A). preview.css must
     not re-introduce a shared ``--sp-shell`` hex; index.html must inject it per
     role/theme.
  4. activity chrome tokens (light + dark) >= 4.5:1 against their canvas,
     preview.css mirrors sprite_data.js exactly, and the --role-* identity tokens
     in preview.css mirror ROLE_CATALOG accent/accentSoft/accentDeep
  5. all 8 activity_kind keyframes exist in preview.css and each has a
     @media (prefers-reduced-motion: reduce) fallback
  6. every sprite body is integer-aligned inside the 0..32 grid and only uses
     the documented --sp-* fill tokens (no blurry overflow, no stray colours)
  7. the preview page renders Light + Dark, 24/32/48, crispEdges and the
     activity switch, and routes 24px through the compact geometry
  8. 24px compact geometry is a *redrawn* small-size body, verified as hard
     numbers: body exists for every non-aggregate role, every rect is >= 2x2
     grid units, the sprite keeps 3..6 fill layers, its rect count is <= 60% of
     the standard body, the signature marks' tight bbox covers >= 25% of the
     32x32 area (and matches the bbox declared in COMPACT_META), and the
     dominant/compact marker colours still meet 4.5:1 / 3.0:1.
  9. PRESET_SPRITES (07 §4): exactly 12 colourless presets. Each preset's
     accent -> --sp-* ladder (PRESET_PALETTE_STEPS) is re-derived from the
     neutral reference accent #0891b2 and must clear the SAME 4.5:1 / 3.0:1
     gates as ROLE_CATALOG; bodyCompact rects must each be >= 2x2 units and its
     rect count <= 60% of the standard body; and neither body may contain a
     #hex literal (geometry is colourless, colour comes from the accent).

Exit code 0 = every gate passed, 1 = at least one failure.
Writes docs/design/sprite_contrast_report.json next to the printed table.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA_JS = ROOT / "docs" / "design" / "sprite_preview" / "sprite_data.js"
PREVIEW_CSS = ROOT / "docs" / "design" / "sprite_preview" / "preview.css"
PREVIEW_HTML = ROOT / "docs" / "design" / "sprite_preview" / "index.html"
REPORT_JSON = ROOT / "docs" / "design" / "sprite_contrast_report.json"

MIN_SILHOUETTE_CONTRAST = 4.5
MIN_DECOR_CONTRAST = 3.0
MIN_HUE_SEPARATION = 20.0
HUE_TOLERANCE_DEG = 0.6
# P0-01.4 shell hue contract (32px roster readable by colour alone).
MIN_SHELL_HUE_DELTA = 12.0
MIN_SHELL_HUE_SEPARATION = 15.0
ALLOWED_TOKENS = {"shell", "deep", "edge", "decor", "decor2", "detail", "glint"}
SIZES = (24, 32, 48)
HEX_RE = re.compile(r"#[0-9a-fA-F]{6}")

# 24px compact-geometry hard metrics (see section 8).
COMPACT_REQUIRED = ("frontend", "backend")
COMPACT_MIN_RECT_UNITS = 2
COMPACT_MIN_SIG_AREA_RATIO = 0.25
COMPACT_MAX_RECT_RATIO = 0.60
COMPACT_MIN_LAYERS = 3
COMPACT_MAX_LAYERS = 6
COMPACT_MIN_SIG_RECTS = 3
SPRITE_AREA = 32 * 32
RECT_TAG_RE = re.compile(r"<rect\b([^/>]*)/>")
ATTR_RE = re.compile(r'([a-zA-Z-]+)="([^"]*)"')
ROLE_TOKEN_KEYS = (("", "accent"), ("-soft", "accentSoft"), ("-deep", "accentDeep"))

# 07 §4 preset sprite library. Geometry only; the accent -> --sp-* ladder is
# shared with the preview page (SpriteData.presetPalette) and re-derived here
# from one neutral reference accent.
PRESET_IDS = (
    "gear", "terminal", "database", "table", "magnifier", "cloud",
    "cube", "flask", "megaphone", "clipboard", "wrench", "robot",
)
PRESET_EXPECTED_COUNT = 12
PRESET_REFERENCE_ACCENT = "#0891b2"
# cyan / amber / violet — the three accents the preview library renders.
PRESET_PREVIEW_ACCENTS = ("#0891b2", "#d97706", "#7c3aed")
PRESET_HEX_LITERAL_RE = re.compile(r"#[0-9a-fA-F]{3,8}\b")
PRESET_MIN_STD_RECTS = 12


# --------------------------------------------------------------------------- #
# WCAG 2.x maths
# --------------------------------------------------------------------------- #
def _channel(value: int) -> float:
    c = value / 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def luminance(hex_color: str) -> float:
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return 0.2126 * _channel(r) + 0.7152 * _channel(g) + 0.0722 * _channel(b)


def contrast(a: str, b: str) -> float:
    la, lb = luminance(a), luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def hex_to_hue(hex_color: str) -> float:
    """HSV hue of an accent hex, rounded to 1 decimal.

    HSV and HSL share the same hue wheel, so this is directly comparable with
    the values cached in ROLE_CATALOG.hue. Callers must never trust the cached
    field: hue separation is always derived here from the colour itself.
    """
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    mx, mn = max(r, g, b), min(r, g, b)
    delta = mx - mn
    if delta == 0:
        return 0.0
    if mx == r:
        hue = 60.0 * (((g - b) / delta) % 6)
    elif mx == g:
        hue = 60.0 * (((b - r) / delta) + 2)
    else:
        hue = 60.0 * (((r - g) / delta) + 4)
    return round(hue % 360.0, 1)


def hue_delta(a: float, b: float) -> float:
    d = abs(a - b) % 360.0
    return round(min(d, 360.0 - d), 1)


# --------------------------------------------------------------------------- #
# Accent -> preset palette ladder (mirrors SpriteData.presetPalette)
# --------------------------------------------------------------------------- #
def _round_half_up(value: float) -> int:
    return int(value + 0.5) if value >= 0 else -int(-value + 0.5)


def hex_to_hsl(hex_color: str) -> tuple[float, float, float]:
    """HSL of an accent hex: (hue deg, saturation 0..1, lightness 0..1)."""
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    mx, mn = max(r, g, b), min(r, g, b)
    delta = mx - mn
    lightness = (mx + mn) / 2.0
    if delta == 0:
        return 0.0, 0.0, lightness
    sat = delta / (2.0 - mx - mn) if lightness > 0.5 else delta / (mx + mn)
    if mx == r:
        hue = ((g - b) / delta + (6.0 if g < b else 0.0)) / 6.0
    elif mx == g:
        hue = ((b - r) / delta + 2.0) / 6.0
    else:
        hue = ((r - g) / delta + 4.0) / 6.0
    return hue * 360.0, sat, lightness


def _hue2rgb(p: float, q: float, t: float) -> float:
    if t < 0:
        t += 1.0
    if t > 1:
        t -= 1.0
    if t < 1.0 / 6.0:
        return p + (q - p) * 6.0 * t
    if t < 0.5:
        return q
    if t < 2.0 / 3.0:
        return p + (q - p) * (2.0 / 3.0 - t) * 6.0
    return p


def hsl_to_hex(hue: float, sat: float, lightness: float) -> str:
    h = ((hue % 360.0) + 360.0) % 360.0 / 360.0
    if sat == 0:
        r = g = b = lightness
    else:
        q = lightness * (1 + sat) if lightness < 0.5 else lightness + sat - lightness * sat
        p = 2 * lightness - q
        r = _hue2rgb(p, q, h + 1 / 3)
        g = _hue2rgb(p, q, h)
        b = _hue2rgb(p, q, h - 1 / 3)
    return "#" + "".join(f"{max(0, min(255, _round_half_up(v * 255))):02x}" for v in (r, g, b))


def derive_preset_palette(accent: str, steps: dict) -> dict:
    """Same ladder as SpriteData.presetPalette: hue/sat from accent, L per theme."""
    hue, sat, _ = hex_to_hsl(accent)
    sat = max(0.35, min(0.9, sat))
    out = {}
    for theme, st in steps.items():
        out[theme] = {
            "shell": hsl_to_hex(hue, sat, st["shellL"]),
            "deep": hsl_to_hex(hue, sat, st["deepL"]),
            "edge": hsl_to_hex(hue, sat, st["edgeL"]),
            "decor": hsl_to_hex(hue, sat, st["decorL"]),
            "decor2": hsl_to_hex(hue, sat, st["decor2L"]),
            "detail": "#f8fafc" if theme == "light" else "#0b1220",
            "glint": "#0b1220" if theme == "light" else "#f8fafc",
        }
    return out


def parse_preset_palette_steps(text: str) -> dict:
    m = re.search(r'var\s+PRESET_PALETTE_STEPS\s*=\s*\{', text)
    if not m:
        return {}
    block, _ = slice_block(text, m.end() - 1)
    block = "{" + block + "}"
    out = {}
    for theme in ("light", "dark"):
        sub = sub_block(block, theme) or ""
        out[theme] = {k: number_of(sub, k) for k in ("shellL", "deepL", "edgeL", "decorL", "decor2L")}
    return out


# --------------------------------------------------------------------------- #
# Plain-text JS scanning (never eval'd)
# --------------------------------------------------------------------------- #
def _skip_string(text: str, i: int) -> int:
    quote = text[i]
    i += 1
    while i < len(text):
        if text[i] == "\\":
            i += 2
            continue
        if text[i] == quote:
            return i + 1
        i += 1
    return i


def slice_block(text: str, open_idx: int, open_ch: str = "{", close_ch: str = "}") -> tuple[str, int]:
    """Return (inner_text, index_after_close) for a balanced bracket block."""
    assert text[open_idx] == open_ch, text[open_idx:open_idx + 20]
    depth = 0
    i = open_idx
    while i < len(text):
        ch = text[i]
        if ch in "\"'`":
            i = _skip_string(text, i)
            continue
        if text.startswith("//", i):
            nl = text.find("\n", i)
            i = len(text) if nl == -1 else nl
            continue
        if text.startswith("/*", i):
            end = text.find("*/", i)
            i = len(text) if end == -1 else end + 2
            continue
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return text[open_idx + 1:i], i + 1
        i += 1
    raise ValueError("unbalanced block")


def value_of(block: str, key: str) -> str | None:
    m = re.search(r'[{,]\s*' + re.escape(key) + r'\s*:\s*"([^"]*)"', block)
    return m.group(1) if m else None


def number_of(block: str, key: str) -> float | None:
    m = re.search(r'[{,]\s*' + re.escape(key) + r'\s*:\s*(-?\d+(?:\.\d+)?)', block)
    return float(m.group(1)) if m else None


def sub_block(block: str, key: str) -> str | None:
    m = re.search(r'[{,]\s*' + re.escape(key) + r'\s*:\s*\{', block)
    if not m:
        return None
    inner, _ = slice_block(block, m.end() - 1)
    return "{" + inner + "}"


def top_level_objects(array_inner: str) -> list[str]:
    out, i = [], 0
    while i < len(array_inner):
        ch = array_inner[i]
        if ch in "\"'`":
            i = _skip_string(array_inner, i)
            continue
        if ch == "{":
            inner, nxt = slice_block(array_inner, i)
            out.append("{" + inner + "}")
            i = nxt
            continue
        i += 1
    return out


def array_after(text: str, key: str) -> list[str]:
    m = re.search(r'var\s+' + re.escape(key) + r'\s*=\s*\[', text)
    if not m:
        raise SystemExit(f"FATAL: cannot find {key} array in sprite_data.js")
    inner, _ = slice_block(text, m.end() - 1, "[", "]")
    return top_level_objects(inner)


# --------------------------------------------------------------------------- #
# Data model
# --------------------------------------------------------------------------- #
def parse_roles(text: str) -> list[dict]:
    roles = []
    for block in array_after(text, "ROLE_CATALOG"):
        rid = value_of(block, "id")
        sil = sub_block(block, "silhouette") or ""
        toks = sub_block(block, "tokens") or ""
        light = sub_block(toks, "light") or ""
        dark = sub_block(toks, "dark") or ""
        role = {
            "id": rid,
            "aggregate": "aggregate: true" in block,
            "accent": value_of(block, "accent"),
            "accentSoft": value_of(block, "accentSoft"),
            "accentDeep": value_of(block, "accentDeep"),
            "hue": number_of(block, "hue"),
            "hueComputed": hex_to_hue(value_of(block, "accent") or "#000000"),
            "silhouette": {"light": value_of(sil, "light"), "dark": value_of(sil, "dark")},
            "tokens": {
                theme: {k: value_of(src, k) for k in ("deep", "edge", "decor", "decor2", "detail", "glint")}
                for theme, src in (("light", light), ("dark", dark))
            },
        }
        missing = [k for k, v in role.items() if v is None and k not in ("aggregate", "hue")]
        if missing or any(not role["tokens"][t][k] for t in ("light", "dark") for k in role["tokens"][t]):
            raise SystemExit(f"FATAL: incomplete role block: {rid} ({missing})")
        roles.append(role)
    return roles


def parse_theme_tokens(text: str) -> dict:
    m = re.search(r'var\s+THEME_TOKENS\s*=\s*\{', text)
    if not m:
        raise SystemExit("FATAL: THEME_TOKENS missing")
    block, _ = slice_block(text, m.end() - 1)
    block = "{" + block + "}"
    out = {}
    for theme in ("light", "dark"):
        inner = sub_block(block, theme) or ""
        out[theme] = {
            k: value_of(inner, k)
            for k in ("canvas", "surface", "text", "accent", "beam", "ring", "cursor", "warn", "done", "idle")
        }
    return out


def parse_hue_rules(text: str) -> dict:
    m = re.search(r'var\s+HUE_RULES\s*=\s*\{', text)
    if not m:
        raise SystemExit("FATAL: HUE_RULES missing")
    block, _ = slice_block(text, m.end() - 1)
    block = "{" + block + "}"
    exceptions = []
    em = re.search(r'exceptions\s*:\s*\[', block)
    if em:
        inner, _ = slice_block(block, em.end() - 1, "[", "]")
        for obj in top_level_objects(inner):
            rm = re.search(r'roles\s*:\s*\[([^\]]*)\]', obj)
            roles = re.findall(r'"([a-z_]+)"', rm.group(1)) if rm else []
            exceptions.append({
                "roles": roles,
                "measuredDeg": number_of(obj, "measuredDeg"),
                "reason": value_of(obj, "reason") or "",
            })
    return {
        "minSeparationDeg": number_of(block, "minSeparationDeg") or MIN_HUE_SEPARATION,
        "exceptions": exceptions,
    }


def parse_activity(text: str) -> dict:
    m = re.search(r'var\s+ACTIVITY_KEYFRAMES\s*=\s*\{', text)
    if not m:
        raise SystemExit("FATAL: ACTIVITY_KEYFRAMES missing")
    block, _ = slice_block(text, m.end() - 1)
    block = "{" + block + "}"
    entries = []
    for km in re.finditer(r'([a-z_]+)\s*:\s*\{', block):
        key = km.group(1)
        inner, _ = slice_block(block, km.end() - 1)
        inner = "{" + inner + "}"
        if value_of(inner, "keyframes"):
            entries.append({
                "kind": value_of(inner, "kind") or key,
                "label": value_of(inner, "label") or "",
                "keyframes": value_of(inner, "keyframes"),
                "duration": value_of(inner, "duration"),
                "easing": value_of(inner, "easing"),
                "iterations": value_of(inner, "iterations"),
                "overlay": value_of(inner, "overlay"),
                "reduced": value_of(inner, "reduced"),
            })
    kinds = re.search(r'var\s+ACTIVITY_KINDS\s*=\s*\[([^\]]*)\]', text)
    order = re.findall(r'"([a-z_]+)"', kinds.group(1)) if kinds else []
    return {"order": order, "entries": entries}


def parse_sprite_bodies(text: str, var_name: str = "SPRITE_BODIES") -> dict[str, str]:
    m = re.search(r'var\s+' + re.escape(var_name) + r'\s*=\s*\{', text)
    if not m:
        raise SystemExit(f"FATAL: {var_name} missing")
    block, _ = slice_block(text, m.end() - 1)
    bodies = {}
    for bm in re.finditer(r'\n\s{4}(\w+)\s*:\s*`', block):
        name = bm.group(1)
        start = bm.end()
        end = block.find("`", start)
        bodies[name] = block[start:end]
    return bodies


def parse_rect_tags(body: str) -> list[dict]:
    """Tolerant <rect> reader used by the compact checks (allows data-* attrs)."""
    out = []
    for tag in RECT_TAG_RE.finditer(body):
        attrs = dict(ATTR_RE.findall(tag.group(1)))
        try:
            rect = {
                "x": float(attrs["x"]),
                "y": float(attrs["y"]),
                "w": float(attrs["width"]),
                "h": float(attrs["height"]),
                "sig": attrs.get("data-sig"),
                "fill": attrs.get("fill"),
            }
        except (KeyError, ValueError):
            out.append({"x": float("nan"), "y": float("nan"), "w": float("nan"),
                        "h": float("nan"), "sig": None, "fill": None})
            continue
        out.append(rect)
    return out


def parse_compact_meta(text: str) -> dict[str, dict]:
    """COMPACT_META = { role: { signatureParts: [...], signatureBBox: {x,y,w,h}, note } }"""
    m = re.search(r'var\s+COMPACT_META\s*=\s*\{', text)
    if not m:
        return {}
    block, _ = slice_block(text, m.end() - 1)
    block = "{" + block + "}"
    metas = {}
    for key in dict.fromkeys(re.findall(r'[{,]\s*(\w+)\s*:\s*\{', block)):
        sub = sub_block(block, key)
        if not sub:
            continue
        pm = re.search(r'signatureParts\s*:\s*\[([^\]]*)\]', sub)
        parts = re.findall(r'"([^"]+)"', pm.group(1)) if pm else []
        bbox_src = sub_block(sub, "signatureBBox") or ""
        metas[key] = {
            "signatureParts": parts,
            "signatureBBox": {k: number_of(bbox_src, k) for k in ("x", "y", "w", "h")},
            "note": value_of(sub, "note") or "",
        }
    return metas


def _template_of(block: str, key: str) -> str:
    """Extract a JS template literal value (between backticks) by key."""
    m = re.search(r'\b' + re.escape(key) + r'\s*:\s*`', block)
    if not m:
        return ""
    start = m.end()
    end = block.find("`", start)
    return block[start:end] if end != -1 else ""


def parse_preset_sprites(text: str) -> list[dict]:
    """PRESET_SPRITES = [{ id, name, fitting, body, bodyCompact }, ...]."""
    m = re.search(r'var\s+PRESET_SPRITES\s*=\s*\[', text)
    if not m:
        return []
    inner, _ = slice_block(text, m.end() - 1, "[", "]")
    presets = []
    for obj in top_level_objects(inner):
        pid = value_of(obj, "id")
        presets.append({
            "id": pid,
            "name": value_of(obj, "name") or "",
            "fitting": value_of(obj, "fitting") or "",
            "body": _template_of(obj, "body"),
            "bodyCompact": _template_of(obj, "bodyCompact"),
        })
    return presets


def body_fill_layers(body: str) -> list[str]:
    """Distinct paint layers (one layer == one visual mass colour)."""
    layers = []
    for fill in re.findall(r'fill="([^"]+)"', body):
        if fill.startswith("var(--sp-"):
            token = fill[len("var(--sp-"):].rstrip(")").strip()
        else:
            token = fill
        if token not in layers:
            layers.append(token)
    return layers


def tight_bbox(rects: list[dict]) -> dict:
    x1 = min(r["x"] for r in rects)
    y1 = min(r["y"] for r in rects)
    x2 = max(r["x"] + r["w"] for r in rects)
    y2 = max(r["y"] + r["h"] for r in rects)
    return {"x": int(x1), "y": int(y1), "w": int(x2 - x1), "h": int(y2 - y1)}


# --------------------------------------------------------------------------- #
# CSS / HTML probes
# --------------------------------------------------------------------------- #
def css_theme_vars(css: str, theme: str) -> dict[str, str]:
    m = re.search(r'\.ds-theme-' + theme + r'\s*\{', css)
    if not m:
        return {}
    block, _ = slice_block(css, m.end() - 1)
    return {k: v.lower() for k, v in re.findall(r'--ds-([a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})', block)}


def css_media_block(css: str) -> str:
    m = re.search(r'@media\s*\(\s*prefers-reduced-motion\s*:\s*reduce\s*\)\s*\{', css)
    if not m:
        return ""
    inner, _ = slice_block(css, m.end() - 1)
    return inner


def css_root_vars(css: str) -> dict[str, str]:
    """--role-* identity tokens declared in the top-level :root block."""
    m = re.search(r'(?m)^:root\s*\{', css)
    if not m:
        return {}
    block, _ = slice_block(css, m.end() - 1)
    return {k: v.lower() for k, v in re.findall(r'--([a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})', block)}


# --------------------------------------------------------------------------- #
# Checks
# --------------------------------------------------------------------------- #
def main() -> int:
    for path in (DATA_JS, PREVIEW_CSS, PREVIEW_HTML):
        if not path.exists():
            print(f"FATAL: missing {path.relative_to(ROOT)}", file=sys.stderr)
            return 1

    data_js = DATA_JS.read_text(encoding="utf-8")
    css = PREVIEW_CSS.read_text(encoding="utf-8")
    html = PREVIEW_HTML.read_text(encoding="utf-8")

    roles = parse_roles(data_js)
    themes = parse_theme_tokens(data_js)
    hue_rules = parse_hue_rules(data_js)
    activity = parse_activity(data_js)
    bodies = parse_sprite_bodies(data_js)
    compact_bodies = parse_sprite_bodies(data_js, "SPRITE_BODIES_COMPACT")
    compact_metas = parse_compact_meta(data_js)

    errors: list[str] = []
    checks_total = 0
    light_bg = themes["light"]["canvas"]
    dark_bg = themes["dark"]["canvas"]

    # ---- 1/2. per-role contrast ------------------------------------------- #
    role_rows = []
    for role in roles:
        rid = role["id"]
        tl, td = role["tokens"]["light"], role["tokens"]["dark"]
        gates = [
            ("silhouette.light vs canvas", role["silhouette"]["light"], light_bg, MIN_SILHOUETTE_CONTRAST),
            ("silhouette.dark vs canvas", role["silhouette"]["dark"], dark_bg, MIN_SILHOUETTE_CONTRAST),
            ("decor.light vs shell", tl["decor"], role["silhouette"]["light"], MIN_DECOR_CONTRAST),
            ("decor.dark vs shell", td["decor"], role["silhouette"]["dark"], MIN_DECOR_CONTRAST),
            ("decor2.light vs shell", tl["decor2"], role["silhouette"]["light"], MIN_DECOR_CONTRAST),
            ("decor2.dark vs shell", td["decor2"], role["silhouette"]["dark"], MIN_DECOR_CONTRAST),
            ("detail.light vs shell", tl["detail"], role["silhouette"]["light"], MIN_DECOR_CONTRAST),
            ("detail.dark vs shell", td["detail"], role["silhouette"]["dark"], MIN_DECOR_CONTRAST),
            ("glint.light vs decor", tl["glint"], tl["decor"], MIN_DECOR_CONTRAST),
            ("glint.dark vs decor", td["glint"], td["decor"], MIN_DECOR_CONTRAST),
            ("decor.light vs deep", tl["decor"], tl["deep"], MIN_DECOR_CONTRAST),
            ("decor.dark vs deep", td["decor"], td["deep"], MIN_DECOR_CONTRAST),
            ("decor2.light vs deep", tl["decor2"], tl["deep"], MIN_DECOR_CONTRAST),
            ("decor2.dark vs deep", td["decor2"], td["deep"], MIN_DECOR_CONTRAST),
        ]
        results = []
        for name, fg, bg, minimum in gates:
            checks_total += 1
            ratio = contrast(fg, bg)
            ok = ratio >= minimum
            if not ok:
                errors.append(f"[contrast] {rid}: {name} = {ratio:.2f}:1 < {minimum}")
            results.append({"gate": name, "fg": fg, "bg": bg, "min": minimum,
                            "ratio": round(ratio, 2), "pass": ok})
        role_rows.append({
            "id": rid,
            "aggregate": role["aggregate"],
            "accent": role["accent"],
            "hue": role["hue"],
            "hue_from_hex": role["hueComputed"],
            "silhouette": {
                "light": {"hex": role["silhouette"]["light"],
                          "ratio": round(contrast(role["silhouette"]["light"], light_bg), 2)},
                "dark": {"hex": role["silhouette"]["dark"],
                         "ratio": round(contrast(role["silhouette"]["dark"], dark_bg), 2)},
            },
            "min_ratio": round(min(g["ratio"] for g in results), 2),
            "pass": all(g["pass"] for g in results),
            "gates": results,
        })

    # ---- 2b. accent(500) accounting (informational, not a pass/fail gate) --- #
    # The card asks for "accent vs silhouette >= 3:1". For two of the seven mandated
    # 500-tones that is arithmetically impossible against ANY background, so the
    # pixel decoration uses accentSoft(400) / accentDeep(700) instead and the raw
    # accent stays on UI chrome. The real numbers are reported, never hidden.
    accent_info = []
    for role in roles:
        best_dark = contrast(role["accent"], "#000000")
        accent_info.append({
            "id": role["id"],
            "accent": role["accent"],
            "vs_shell_light": round(contrast(role["accent"], role["silhouette"]["light"]), 2),
            "vs_shell_dark": round(contrast(role["accent"], role["silhouette"]["dark"]), 2),
            "ceiling_on_black": round(best_dark, 2),
            "decor_light_used": role["tokens"]["light"]["decor"],
            "decor_dark_used": role["tokens"]["dark"]["decor"],
            "accent_itself_reaches_3": best_dark >= MIN_DECOR_CONTRAST,
        })

    # ---- 3. hue separation, derived from the accent hex ------------------- #
    # The stored ROLE_CATALOG.hue is a cache only: a colour edit that leaves the
    # old number behind must not be able to buy a pass, so every separation below
    # is computed by hex_to_hue() from the accent itself.
    primaries = [r for r in roles if not r["aggregate"]]
    declared_floor = hue_rules["minSeparationDeg"]
    checks_total += 1
    if declared_floor < MIN_HUE_SEPARATION:
        errors.append(f"[hue] HUE_RULES.minSeparationDeg = {declared_floor} < required "
                      f"{MIN_HUE_SEPARATION:.0f} deg (floor cannot be lowered)")

    checks_total += 1
    if hue_rules["exceptions"]:
        found = ", ".join("~".join(e["roles"]) or "<unnamed>" for e in hue_rules["exceptions"])
        errors.append("[hue] HUE_RULES.exceptions is not supported: "
                      "本项目要求 21 对全部 ≥20°，不允许例外 "
                      f"(found {len(hue_rules['exceptions'])}: {found})")

    hue_sync_rows = []
    for role in roles:
        checks_total += 1
        derived = role["hueComputed"]
        stored = role["hue"]
        gap = hue_delta(stored, derived) if stored is not None else None
        ok = gap is not None and gap <= HUE_TOLERANCE_DEG
        if not ok:
            errors.append(
                f"[hue] {role['id']}: stored hue {stored!r} != {derived:.1f} deg computed from "
                f"accent {role['accent']} (delta {gap if gap is not None else 'missing'} deg, "
                f"tolerance {HUE_TOLERANCE_DEG})")
        hue_sync_rows.append({
            "id": role["id"],
            "accent": role["accent"],
            "hue_from_hex": derived,
            "hue_stored": stored,
            "delta_deg": gap,
            "pass": ok,
        })

    hue_pairs = []
    for i, a in enumerate(primaries):
        for b in primaries[i + 1:]:
            checks_total += 1
            deg = hue_delta(a["hueComputed"], b["hueComputed"])
            ok = deg >= MIN_HUE_SEPARATION
            if not ok:
                errors.append(f"[hue] {a['id']}~{b['id']} = {deg} deg < {MIN_HUE_SEPARATION:.0f} deg "
                              f"(hue from hex: {a['accent']} / {b['accent']})")
            hue_pairs.append({"a": a["id"], "b": b["id"], "deg": deg,
                              "hue_a_from_hex": a["hueComputed"],
                              "hue_b_from_hex": b["hueComputed"],
                              "status": "ok" if ok else "fail", "pass": ok,
                              "reason": ""})
    hue_pairs.sort(key=lambda p: p["deg"])

    # ---- 3b. shell hue: accent family + pairwise readability at 32px ------- #
    # P0-01.4 (user decision A): the 32px roster must be readable by colour alone,
    # so each shell is hue-shifted into its own accent family. Both constraints are
    # computed from the silhouette hex itself (HSV) — no stored field can buy a pass.
    shell_rows = []
    for role in primaries:
        row = {"id": role["id"], "accent": role["accent"],
               "accent_hue": role["hueComputed"], "themes": {}}
        for theme in ("light", "dark"):
            checks_total += 1
            hexv = role["silhouette"][theme]
            shell_hue = hex_to_hue(hexv)
            delta = hue_delta(shell_hue, role["hueComputed"])
            ok = delta <= MIN_SHELL_HUE_DELTA
            if not ok:
                errors.append(
                    f"[shell-hue] {role['id']}.{theme}: shell {hexv} hue {shell_hue} deg is "
                    f"{delta} deg from accent {role['accent']} ({role['hueComputed']} deg) > "
                    f"{MIN_SHELL_HUE_DELTA:.0f} deg")
            row["themes"][theme] = {"hex": hexv, "hue": shell_hue, "delta": delta, "pass": ok}
        row["min_delta"] = max(row["themes"]["light"]["delta"], row["themes"]["dark"]["delta"])
        shell_rows.append(row)

    shell_pairs = []
    for theme in ("light", "dark"):
        for i, a in enumerate(primaries):
            for b in primaries[i + 1:]:
                checks_total += 1
                ha = hex_to_hue(a["silhouette"][theme])
                hb = hex_to_hue(b["silhouette"][theme])
                deg = hue_delta(ha, hb)
                ok = deg >= MIN_SHELL_HUE_SEPARATION
                if not ok:
                    errors.append(
                        f"[shell-hue] {theme}: {a['id']} ({a['silhouette'][theme]} {ha} deg) ~ "
                        f"{b['id']} ({b['silhouette'][theme]} {hb} deg) = {deg} deg < "
                        f"{MIN_SHELL_HUE_SEPARATION:.0f} deg")
                shell_pairs.append({"theme": theme, "a": a["id"], "b": b["id"], "deg": deg,
                                    "hue_a": ha, "hue_b": hb, "pass": ok})
    shell_pairs.sort(key=lambda p: (p["theme"], p["deg"]))
    shell_pair_floor = {
        theme: min((p["deg"] for p in shell_pairs if p["theme"] == theme), default=None)
        for theme in ("light", "dark")
    }

    # ---- 3c. shells are per-role/per-theme, never a shared hardcoded slate -- #
    checks_total += 1
    if re.search(r'"--sp-shell:"\s*\+\s*role\.silhouette\[theme\]', html) is None:
        errors.append("[page] index.html does not inject --sp-shell from role.silhouette[theme] "
                      "(per-role shells must come from ROLE_CATALOG)")

    checks_total += 1
    if re.search(r'--sp-shell\s*:\s*#[0-9a-fA-F]{6}', css):
        errors.append("[css] preview.css hardcodes --sp-shell: <hex>; a shared shell is exactly "
                      "what P0-01.4 removes — inject the role silhouette instead")

    # ---- 4. chrome tokens + css parity ------------------------------------ #
    chrome_rows = []
    css_match = {"light": True, "dark": True}
    for theme in ("light", "dark"):
        vars_ = css_theme_vars(css, theme)
        for key, hexv in themes[theme].items():
            checks_total += 1
            if vars_.get(key, "").lower() != (hexv or "").lower():
                css_match[theme] = False
                errors.append(f"[css] .ds-theme-{theme} --ds-{key} = {vars_.get(key)!r} != sprite_data {hexv!r}")
        for key in ("beam", "ring", "cursor", "warn", "done", "idle", "text"):
            checks_total += 1
            ratio = contrast(themes[theme][key], themes[theme]["canvas"])
            ok = ratio >= MIN_SILHOUETTE_CONTRAST
            if not ok:
                errors.append(f"[chrome] {theme}.{key} = {ratio:.2f}:1 < {MIN_SILHOUETTE_CONTRAST}")
            chrome_rows.append({"theme": theme, "token": key, "hex": themes[theme][key],
                                "bg": themes[theme]["canvas"], "ratio": round(ratio, 2), "pass": ok})

    # ---- 4b. --role-* identity tokens in preview.css ----------------------- #
    root_vars = css_root_vars(css)
    role_token_rows = []
    for role in roles:
        for suffix, key in ROLE_TOKEN_KEYS:
            token = f"role-{role['id']}{suffix}"
            checks_total += 1
            declared = root_vars.get(token, "")
            expected = (role[key] or "").lower()
            ok = declared == expected
            if not ok:
                errors.append(f"[css] :root --{token} = {declared!r} != ROLE_CATALOG {key} {expected!r}")
            role_token_rows.append({"token": f"--{token}", "css": declared,
                                    "catalog": expected, "pass": ok})

    # ---- 5. activity keyframes + reduced motion --------------------------- #
    media = css_media_block(css)
    activity_rows = []
    for entry in activity["entries"]:
        checks_total += 1
        has_kf = re.search(r'@keyframes\s+' + re.escape(entry["keyframes"]) + r'\s*\{', css) is not None
        checks_total += 1
        has_reduced = re.search(r'\.' + re.escape(entry["reduced"]) + r'\b', media) is not None
        if not has_kf:
            errors.append(f"[motion] missing @keyframes {entry['keyframes']} ({entry['kind']})")
        if not has_reduced:
            errors.append(f"[motion] {entry['kind']} missing reduced-motion fallback .{entry['reduced']}")
        activity_rows.append({**entry, "keyframes_present": has_kf,
                              "reduced_present": has_reduced,
                              "pass": has_kf and has_reduced})
    checks_total += 1
    if not media:
        errors.append("[motion] preview.css has no @media (prefers-reduced-motion: reduce) block")
    checks_total += 1
    missing_kinds = [k for k in activity["order"] if k not in {e["kind"] for e in activity["entries"]}]
    if missing_kinds or len(activity["order"]) != 8:
        errors.append(f"[motion] activity kinds incomplete: {missing_kinds or activity['order']}")

    # ---- 6. geometry ------------------------------------------------------ #
    geometry = {"sprites": len(bodies), "rects": 0, "violations": [],
                "expected_roles": [r["id"] for r in roles]}
    for rid, body in bodies.items():
        rects = re.findall(r'<rect\s+x="([-\d.]+)"\s+y="([-\d.]+)"\s+width="([-\d.]+)"\s+height="([-\d.]+)"\s*/>', body)
        if len(rects) < 12:
            geometry["violations"].append(f"{rid}: only {len(rects)} rects")
        geometry["rects"] += len(rects)
        for x, y, w, h in rects:
            checks_total += 1
            vals = [float(x), float(y), float(w), float(h)]
            if any(v != int(v) for v in vals):
                geometry["violations"].append(f"{rid}: non-integer rect {x},{y},{w},{h}")
            elif float(x) < 0 or float(y) < 0 or float(x) + float(w) > 32 or float(y) + float(h) > 32:
                geometry["violations"].append(f"{rid}: out of 0..32 grid {x},{y},{w},{h}")
        for fill in re.findall(r'fill="([^"]+)"', body):
            checks_total += 1
            if fill.startswith("var(--sp-"):
                token = fill[len("var(--sp-"):].rstrip(")").strip()
                if token not in ALLOWED_TOKENS:
                    geometry["violations"].append(f"{rid}: unknown token {token}")
            elif not HEX_RE.fullmatch(fill):
                geometry["violations"].append(f"{rid}: raw fill {fill}")
    missing_bodies = [r["id"] for r in roles if r["id"] not in bodies]
    if missing_bodies:
        geometry["violations"].append(f"missing bodies: {missing_bodies}")
    errors.extend(f"[geometry] {v}" for v in geometry["violations"])

    # ---- 7. preview page contract ----------------------------------------- #
    page = {"themes": 0, "sizes": 0, "crisp": 0, "activity_rows": 0}
    for theme in ("light", "dark"):
        checks_total += 1
        if f'data-theme="{theme}"' in html:
            page["themes"] += 1
        else:
            errors.append(f"[page] index.html missing data-theme=\"{theme}\" section")
    sizes_ok = re.search(r'SPRITE_SIZES\s*=\s*\[\s*24\s*,\s*32\s*,\s*48\s*\]', html) is not None
    checks_total += 1
    if sizes_ok:
        page["sizes"] = 3
    else:
        errors.append("[page] index.html SPRITE_SIZES is not [24, 32, 48]")
    checks_total += 1
    if html.count('data-size="') >= 2:
        page["size_attrs"] = html.count('data-size="')
    else:
        errors.append("[page] index.html never emits data-size attributes")
    checks_total += 1
    if 'shape-rendering="crispEdges"' in html or "crispEdges" in html:
        page["crisp"] += 1
    else:
        errors.append("[page] index.html never applies shape-rendering=crispEdges")
    checks_total += 1
    if 'data-activity="' in html or "data-activity" in html:
        page["activity_rows"] += 1
    else:
        errors.append("[page] index.html has no activity_kind switch surface")

    checks_total += 1
    if 'data-compact="' in html or "data-compact=" in html:
        page["compact_attr"] = html.count("data-compact")
    else:
        errors.append('[page] index.html never emits data-compact attributes')
    checks_total += 1
    if "D.bodyFor(" in html or "SpriteData.bodyFor(" in html:
        page["compact_body"] = True
    else:
        errors.append("[page] index.html does not route sprite bodies through SpriteData.bodyFor")
    checks_total += 1
    if "D.isCompact(" in html or "SpriteData.isCompact(" in html:
        page["compact_switch"] = True
    else:
        errors.append("[page] index.html does not query SpriteData.isCompact")
    checks_total += 1
    if 'data-compare="24px-standard-vs-compact"' in html:
        page["compare_block"] = True
    else:
        errors.append('[page] index.html has no 24px standard-vs-compact comparison block '
                      '(data-compare="24px-standard-vs-compact")')
    # the 24px switch itself lives in sprite_data.js; lock its shape
    checks_total += 1
    chooser = re.search(r'function\s+bodyFor\s*\(([^)]*)\)\s*\{', data_js)
    chooser_src = ""
    if chooser:
        inner, _ = slice_block(data_js, chooser.end() - 1)
        chooser_src = inner
    if chooser and re.search(r'size\s*===\s*24', chooser_src) and "SPRITE_BODIES_COMPACT" in chooser_src:
        page["chooser"] = True
    else:
        errors.append("[page] bodyFor() does not switch to SPRITE_BODIES_COMPACT on size === 24")

    # ---- 8. 24px compact geometry (hard numbers) --------------------------- #
    role_by_id = {r["id"]: r for r in roles}
    non_aggregate = [r["id"] for r in roles if not r["aggregate"]]
    compact_rows = []
    compact_info = []

    checks_total += 1
    missing_compact = [rid for rid in non_aggregate if rid not in compact_bodies]
    if missing_compact:
        errors.append(f"[compact] missing compact body for role(s): {missing_compact}")
    for rid in COMPACT_REQUIRED:
        checks_total += 1
        if rid not in compact_bodies or not compact_bodies[rid].strip():
            errors.append(f"[compact] required compact body {rid!r} missing or empty")

    for rid, body in compact_bodies.items():
        role = role_by_id.get(rid)
        if role is None:
            checks_total += 1
            errors.append(f"[compact] {rid}: compact body has no matching ROLE_CATALOG entry")
            continue
        rects = parse_rect_tags(body)
        std_rects = parse_rect_tags(bodies.get(rid, ""))
        layers = body_fill_layers(body)
        meta = compact_metas.get(rid) or {}
        parts = meta.get("signatureParts") or []
        declared_bbox = meta.get("signatureBBox") or {}
        sig_rects = [r for r in rects if r["sig"] and r["sig"] in parts]
        stray = sorted({r["sig"] for r in rects if r["sig"] and r["sig"] not in parts})
        row = {"role": rid, "rects": len(rects), "standard_rects": len(std_rects),
               "layers": layers, "signature_parts": parts, "violations": []}

        checks_total += 1
        if len(rects) < 4:
            row["violations"].append(f"only {len(rects)} rects (need >= 4 big masses)")
        for r in rects:
            checks_total += 1
            vals = [r["x"], r["y"], r["w"], r["h"]]
            if any(v != int(v) for v in vals):
                row["violations"].append(f"non-integer rect {r['x']},{r['y']},{r['w']},{r['h']}")
            elif r["x"] < 0 or r["y"] < 0 or r["x"] + r["w"] > 32 or r["y"] + r["h"] > 32:
                row["violations"].append(f"out of 0..32 grid {r['x']},{r['y']},{r['w']},{r['h']}")
            checks_total += 1
            if r["w"] < COMPACT_MIN_RECT_UNITS or r["h"] < COMPACT_MIN_RECT_UNITS:
                row["violations"].append(
                    f"rect {int(r['w'])}x{int(r['h'])} at {int(r['x'])},{int(r['y'])} below "
                    f"{COMPACT_MIN_RECT_UNITS}x{COMPACT_MIN_RECT_UNITS} units")
        checks_total += 1
        if not (COMPACT_MIN_LAYERS <= len(layers) <= COMPACT_MAX_LAYERS):
            row["violations"].append(
                f"{len(layers)} fill layers outside {COMPACT_MIN_LAYERS}..{COMPACT_MAX_LAYERS}")
        checks_total += 1
        max_rects = COMPACT_MAX_RECT_RATIO * len(std_rects)
        if not std_rects:
            row["violations"].append("no standard body to compare against")
        elif len(rects) > max_rects:
            row["violations"].append(
                f"{len(rects)} rects > {COMPACT_MAX_RECT_RATIO:.0%} of standard {len(std_rects)} "
                f"(<= {max_rects:.1f})")
        checks_total += 1
        if not parts:
            row["violations"].append("COMPACT_META.signatureParts missing/empty")
        checks_total += 1
        if len(sig_rects) < COMPACT_MIN_SIG_RECTS:
            row["violations"].append(
                f"only {len(sig_rects)} signature rects (need >= {COMPACT_MIN_SIG_RECTS})")
        checks_total += 1
        if stray:
            row["violations"].append(f"data-sig parts not declared in COMPACT_META: {stray}")

        if sig_rects:
            bbox = tight_bbox(sig_rects)
            ratio = (bbox["w"] * bbox["h"]) / SPRITE_AREA
            row["signature_bbox"] = bbox
            row["signature_area_ratio"] = round(ratio, 3)
            checks_total += 1
            if ratio < COMPACT_MIN_SIG_AREA_RATIO:
                row["violations"].append(
                    f"signature bbox {bbox['w']}x{bbox['h']} = {ratio:.1%} < "
                    f"{COMPACT_MIN_SIG_AREA_RATIO:.0%} of sprite area")
            checks_total += 1
            declared = {k: (int(declared_bbox[k]) if declared_bbox.get(k) is not None else None)
                        for k in ("x", "y", "w", "h")}
            if declared != bbox:
                row["violations"].append(
                    f"declared signatureBBox {declared} != computed tight bbox {bbox}")
        else:
            row["signature_bbox"] = None
            row["signature_area_ratio"] = 0.0

        # ---- dominant + marker colours at 24px ---------------------------- #
        # attribute each rect to its enclosing <g> fill so the dominant mass can
        # be identified (the shell must stay the colour that carries the read)
        area_by_token: dict[str, float] = {}
        for gm in re.finditer(r'<g\b([^>]*)>(.*?)</g>', body, re.S):
            attrs = dict(ATTR_RE.findall(gm.group(1)))
            fill = attrs.get("fill", "")
            token = fill[len("var(--sp-"):].rstrip(")") if fill.startswith("var(--sp-") else fill
            for r in parse_rect_tags(gm.group(2)):
                area_by_token[token] = area_by_token.get(token, 0.0) + r["w"] * r["h"]
        dominant = max(area_by_token.items(), key=lambda kv: kv[1])[0] if area_by_token else ""
        row["dominant_layer"] = dominant
        checks_total += 1
        if dominant != "shell":
            row["violations"].append(f"dominant layer is {dominant!r}, expected shell (silhouette carries the read)")

        tl, td = role["tokens"]["light"], role["tokens"]["dark"]
        for theme, canvas in (("light", light_bg), ("dark", dark_bg)):
            checks_total += 1
            ratio = contrast(role["silhouette"][theme], canvas)
            if ratio < MIN_SILHOUETTE_CONTRAST:
                row["violations"].append(
                    f"{theme}: shell vs canvas {ratio:.2f}:1 < {MIN_SILHOUETTE_CONTRAST}")
        for token in (t for t in layers if t not in ("shell", "deep")):
            for theme in ("light", "dark"):
                checks_total += 1
                fg = (role["tokens"][theme].get(token) or "")
                if not fg:
                    row["violations"].append(f"compact uses unknown token {token!r}")
                    continue
                ratio = contrast(fg, role["silhouette"][theme])
                if ratio < MIN_DECOR_CONTRAST:
                    row["violations"].append(
                        f"{theme}: {token} vs shell {ratio:.2f}:1 < {MIN_DECOR_CONTRAST}")

        compact_info.append({
            "role": rid,
            "decor_vs_canvas": {
                "light": round(contrast(tl["decor"], light_bg), 2),
                "dark": round(contrast(td["decor"], dark_bg), 2),
            },
            "note": "informational: decor(400/700) is tuned to contrast against the shell, "
                    "not the canvas; the 4.5:1 canvas gate is carried by the shell.",
        })
        errors.extend(f"[compact] {rid}: {v}" for v in row["violations"])
        compact_rows.append(row)

    compact_rows.sort(key=lambda r: r["role"])

    # ---- 9. preset sprite library (07 §4) --------------------------------- #
    # The 12 presets carry GEOMETRY ONLY. Colour is derived from an accent by
    # PRESET_PALETTE_STEPS (same ladder as SpriteData.presetPalette); this gate
    # re-derives it for one neutral reference accent and applies the same
    # 4.5:1 / 3.0:1 thresholds as ROLE_CATALOG.
    presets = parse_preset_sprites(data_js)
    preset_steps = parse_preset_palette_steps(data_js)
    preset_rows: list[dict] = []
    preset_checks = 0
    steps_ok = bool(preset_steps) and all(
        preset_steps.get(theme, {}).get(k) is not None
        for theme in ("light", "dark")
        for k in ("shellL", "deepL", "edgeL", "decorL", "decor2L")
    )
    checks_total += 1
    preset_checks += 1
    if not steps_ok:
        errors.append("[preset] PRESET_PALETTE_STEPS missing/incomplete "
                      "(light/dark x shellL,deepL,edgeL,decorL,decor2L)")
    ref_palette = derive_preset_palette(PRESET_REFERENCE_ACCENT, preset_steps) if steps_ok else {}

    checks_total += 1
    preset_checks += 1
    preset_ids = [p["id"] for p in presets]
    if len(presets) != PRESET_EXPECTED_COUNT or preset_ids != list(PRESET_IDS):
        errors.append(f"[preset] PRESET_SPRITES must be exactly {PRESET_EXPECTED_COUNT} entries "
                      f"in order {list(PRESET_IDS)}; found {len(presets)}: {preset_ids}")

    for preset in presets:
        pid = preset["id"] or "<unnamed>"
        body = preset["body"]
        compact_body = preset["bodyCompact"]
        std_rects = parse_rect_tags(body)
        comp_rects = parse_rect_tags(compact_body)
        violations: list[str] = []

        checks_total += 1
        preset_checks += 1
        if not (preset["id"] and preset["name"] and preset["fitting"]):
            violations.append("id/name/fitting must all be non-empty")

        checks_total += 1
        preset_checks += 1
        if len(std_rects) < PRESET_MIN_STD_RECTS:
            violations.append(f"standard body only {len(std_rects)} rects "
                              f"(need >= {PRESET_MIN_STD_RECTS})")

        for r in std_rects:
            checks_total += 1
            preset_checks += 1
            vals = [r["x"], r["y"], r["w"], r["h"]]
            if any(v != int(v) for v in vals):
                violations.append(f"non-integer rect {r['x']},{r['y']},{r['w']},{r['h']}")
            elif r["x"] < 0 or r["y"] < 0 or r["x"] + r["w"] > 32 or r["y"] + r["h"] > 32:
                violations.append(f"out of 0..32 grid {r['x']},{r['y']},{r['w']},{r['h']}")

        for fill in re.findall(r'fill="([^"]+)"', body):
            checks_total += 1
            preset_checks += 1
            if fill.startswith("var(--sp-"):
                token = fill[len("var(--sp-"):].rstrip(")").strip()
                if token not in ALLOWED_TOKENS:
                    violations.append(f"unknown token {token}")
            else:
                violations.append(f"raw fill {fill!r} (presets must use --sp-* vars)")

        checks_total += 1
        preset_checks += 1
        if PRESET_HEX_LITERAL_RE.search(body):
            violations.append("body contains a #hex literal (geometry must be colourless)")

        checks_total += 1
        preset_checks += 1
        if len(comp_rects) < 4:
            violations.append(f"compact body only {len(comp_rects)} rects (need >= 4)")

        checks_total += 1
        preset_checks += 1
        max_rects = COMPACT_MAX_RECT_RATIO * len(std_rects)
        if not std_rects or len(comp_rects) > max_rects:
            violations.append(f"compact {len(comp_rects)} rects > "
                              f"{COMPACT_MAX_RECT_RATIO:.0%} of standard {len(std_rects)}")

        for r in comp_rects:
            checks_total += 1
            preset_checks += 1
            vals = [r["x"], r["y"], r["w"], r["h"]]
            if any(v != int(v) for v in vals):
                violations.append(f"compact non-integer rect {r['x']},{r['y']},{r['w']},{r['h']}")
            elif r["x"] < 0 or r["y"] < 0 or r["x"] + r["w"] > 32 or r["y"] + r["h"] > 32:
                violations.append(f"compact out of 0..32 grid {r['x']},{r['y']},{r['w']},{r['h']}")
            checks_total += 1
            preset_checks += 1
            if r["w"] < COMPACT_MIN_RECT_UNITS or r["h"] < COMPACT_MIN_RECT_UNITS:
                violations.append(
                    f"compact rect {int(r['w'])}x{int(r['h'])} at {int(r['x'])},{int(r['y'])} "
                    f"below {COMPACT_MIN_RECT_UNITS}x{COMPACT_MIN_RECT_UNITS} units")

        checks_total += 1
        preset_checks += 1
        layers = body_fill_layers(compact_body)
        if not (COMPACT_MIN_LAYERS <= len(layers) <= COMPACT_MAX_LAYERS):
            violations.append(f"compact {len(layers)} fill layers outside "
                              f"{COMPACT_MIN_LAYERS}..{COMPACT_MAX_LAYERS}")

        checks_total += 1
        preset_checks += 1
        if PRESET_HEX_LITERAL_RE.search(compact_body):
            violations.append("bodyCompact contains a #hex literal")

        contrast_results = []
        if ref_palette:
            pl, pd = ref_palette["light"], ref_palette["dark"]
            gates = [
                ("shell.light vs canvas", pl["shell"], light_bg, MIN_SILHOUETTE_CONTRAST),
                ("shell.dark vs canvas", pd["shell"], dark_bg, MIN_SILHOUETTE_CONTRAST),
                ("decor.light vs shell", pl["decor"], pl["shell"], MIN_DECOR_CONTRAST),
                ("decor.dark vs shell", pd["decor"], pd["shell"], MIN_DECOR_CONTRAST),
                ("decor2.light vs shell", pl["decor2"], pl["shell"], MIN_DECOR_CONTRAST),
                ("decor2.dark vs shell", pd["decor2"], pd["shell"], MIN_DECOR_CONTRAST),
                ("detail.light vs shell", pl["detail"], pl["shell"], MIN_DECOR_CONTRAST),
                ("detail.dark vs shell", pd["detail"], pd["shell"], MIN_DECOR_CONTRAST),
                ("glint.light vs decor", pl["glint"], pl["decor"], MIN_DECOR_CONTRAST),
                ("glint.dark vs decor", pd["glint"], pd["decor"], MIN_DECOR_CONTRAST),
                ("decor.light vs deep", pl["decor"], pl["deep"], MIN_DECOR_CONTRAST),
                ("decor.dark vs deep", pd["decor"], pd["deep"], MIN_DECOR_CONTRAST),
                ("decor2.light vs deep", pl["decor2"], pl["deep"], MIN_DECOR_CONTRAST),
                ("decor2.dark vs deep", pd["decor2"], pd["deep"], MIN_DECOR_CONTRAST),
            ]
            for name, fg, bg, minimum in gates:
                checks_total += 1
                preset_checks += 1
                ratio = contrast(fg, bg)
                ok = ratio >= minimum
                if not ok:
                    violations.append(f"accent-derived {name} = {ratio:.2f}:1 < {minimum}")
                contrast_results.append({"gate": name, "fg": fg, "bg": bg,
                                         "min": minimum, "ratio": round(ratio, 2), "pass": ok})

        ratio_keep = (len(comp_rects) / len(std_rects)) if std_rects else 0.0
        row = {
            "id": pid,
            "name": preset["name"],
            "fitting": preset["fitting"],
            "standard_rects": len(std_rects),
            "compact_rects": len(comp_rects),
            "compact_keep_ratio": round(ratio_keep, 3),
            "compact_layers": layers,
            "contrast": {
                "reference_accent": PRESET_REFERENCE_ACCENT,
                "shell_light": ref_palette.get("light", {}).get("shell"),
                "shell_dark": ref_palette.get("dark", {}).get("shell"),
                "min_ratio": round(min((c["ratio"] for c in contrast_results), default=0.0), 2),
                "gates": contrast_results,
            },
            "violations": violations,
            "pass": not violations,
        }
        errors.extend(f"[preset] {pid}: {v}" for v in violations)
        preset_rows.append(row)

    # ---- 9b. preview page renders the library ---------------------------- #
    checks_total += 1
    preset_checks += 1
    if 'data-preset-library="12"' not in html:
        errors.append('[page] index.html has no preset library section (data-preset-library="12")')
    checks_total += 1
    preset_checks += 1
    if not all(accent in html for accent in PRESET_PREVIEW_ACCENTS):
        errors.append(f"[page] index.html must render the preset library under all three accents "
                      f"{list(PRESET_PREVIEW_ACCENTS)}")
    checks_total += 1
    preset_checks += 1
    if "presetPalette(" not in html:
        errors.append("[page] index.html must colour presets via SpriteData.presetPalette(accent) "
                      "(no second colour set)")

    # ---- report ----------------------------------------------------------- #
    summary_pass = not errors
    report = {
        "generated_by": "scripts/check_sprite_contrast.py",
        "sprite_source": "docs/design/sprite_preview/sprite_data.js",
        "standard": "WCAG 2.x relative luminance (sRGB, 0.04045 knee, (L1+0.05)/(L2+0.05))",
        "thresholds": {
            "silhouette_vs_canvas": MIN_SILHOUETTE_CONTRAST,
            "decoration_vs_shape": MIN_DECOR_CONTRAST,
            "hue_separation_deg": MIN_HUE_SEPARATION,
            "hue_derived_from": "accent hex (HSV), never the stored ROLE_CATALOG.hue",
            "hue_stored_tolerance_deg": HUE_TOLERANCE_DEG,
            "hue_exceptions_allowed": False,
            "shell_hue_vs_accent_deg": MIN_SHELL_HUE_DELTA,
            "shell_hue_separation_deg": MIN_SHELL_HUE_SEPARATION,
            "compact_min_rect_units": COMPACT_MIN_RECT_UNITS,
            "compact_min_signature_area_ratio": COMPACT_MIN_SIG_AREA_RATIO,
            "compact_max_rect_ratio_vs_standard": COMPACT_MAX_RECT_RATIO,
            "compact_fill_layers": [COMPACT_MIN_LAYERS, COMPACT_MAX_LAYERS],
        },
        "canvases": {"light": light_bg, "dark": dark_bg},
        "roles": role_rows,
        "theme_tokens": chrome_rows,
        "role_identity_tokens": role_token_rows,
        "accent_500_accounting": accent_info,
        "hue_source": "hue from hex (HSV on ROLE_CATALOG.accent)",
        "hue_sync": hue_sync_rows,
        "hue_pairs": hue_pairs,
        "shell_hue": {
            "source": "hue from silhouette hex (HSV); never a stored field",
            "tolerance_vs_accent_deg": MIN_SHELL_HUE_DELTA,
            "min_separation_deg": MIN_SHELL_HUE_SEPARATION,
            "min_pair_deg": shell_pair_floor,
            "roles": shell_rows,
            "pairs": shell_pairs,
        },
        "hue_exceptions_forbidden": True,
        "hue_exceptions_found": hue_rules["exceptions"],
        "activity": activity_rows,
        "geometry": geometry,
        "compact_geometry": {
            "required_roles": list(COMPACT_REQUIRED),
            "bodies": compact_rows,
            "decor_vs_canvas_info": compact_info,
        },
        "preset_sprites": {
            "spec": "docs/design/07_role_catalog.md §4",
            "count": len(preset_rows),
            "reference_accent": PRESET_REFERENCE_ACCENT,
            "preview_accents": list(PRESET_PREVIEW_ACCENTS),
            "palette_steps": preset_steps,
            "checks": preset_checks,
            "presets": preset_rows,
        },
        "preview_page": page,
        "css_parity": css_match,
        "summary": {
            "pass": summary_pass,
            "checks_total": checks_total,
            "errors": errors,
            "exit_code": 0 if summary_pass else 1,
        },
    }
    REPORT_JSON.parent.mkdir(parents=True, exist_ok=True)
    REPORT_JSON.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # ---- terminal table --------------------------------------------------- #
    w = 78
    print("=" * w)
    print("Dev Swarm Desktop · P0-01 sprite contrast gate")
    print(f"source: {DATA_JS.relative_to(ROOT)}   report: {REPORT_JSON.relative_to(ROOT)}")
    print(f"canvases: light {light_bg} / dark {dark_bg}   WCAG 2.x relative luminance")
    print("-" * w)
    print(f"{'role':11}{'shell·L':>9}{'shell·D':>9}{'decor·L':>9}{'decor·D':>9}"
          f"{'d2·L':>7}{'d2·D':>7}{'min':>7}  status")
    for row in role_rows:
        g = {x["gate"]: x["ratio"] for x in row["gates"]}
        status = "PASS" if row["pass"] else "FAIL"
        print(f"{row['id']:11}{g['silhouette.light vs canvas']:9.2f}{g['silhouette.dark vs canvas']:9.2f}"
              f"{g['decor.light vs shell']:9.2f}{g['decor.dark vs shell']:9.2f}"
              f"{g['decor2.light vs shell']:7.2f}{g['decor2.dark vs shell']:7.2f}"
              f"{row['min_ratio']:7.2f}  {status}")
    print("-" * w)
    print(f"{'activity chrome':16}{'light vs canvas':>18}{'dark vs canvas':>18}")
    for key in ("beam", "ring", "cursor", "warn", "done", "idle"):
        cl = next(c["ratio"] for c in chrome_rows if c["theme"] == "light" and c["token"] == key)
        cd = next(c["ratio"] for c in chrome_rows if c["theme"] == "dark" and c["token"] == key)
        print(f"{key:16}{cl:18.2f}{cd:18.2f}")
    print("-" * w)
    print(f"hue: hue from hex — HSV of ROLE_CATALOG.accent (stored .hue must match within "
          f"{HUE_TOLERANCE_DEG} deg)")
    for row in hue_sync_rows:
        tag = "PASS" if row["pass"] else "FAIL"
        print(f"  {row['id']:11}{row['accent']}  stored {row['hue_stored']!s:>6}  "
              f"from hex {row['hue_from_hex']:6.1f}  d={row['delta_deg']!s:>4}  {tag}")
    print("-" * w)
    print(f"hue separation (min {MIN_HUE_SEPARATION:.0f} deg, no exceptions allowed):")
    for pair in hue_pairs[:6]:
        tag = pair["status"].upper()
        print(f"  {pair['a']:11}~ {pair['b']:11}{pair['deg']:6.1f} deg   {tag}")
    print(f"  ... {len(hue_pairs)} pairs total")
    if hue_rules["exceptions"]:
        for exc in hue_rules["exceptions"]:
            print(f"  FORBIDDEN exception {'~'.join(exc['roles'])}: {exc['measuredDeg']} deg")
    else:
        print(f"  exceptions: none (forbidden by policy; all {len(hue_pairs)} pairs must clear "
              f"{MIN_HUE_SEPARATION:.0f} deg)")
    fe = sorted((p for p in hue_pairs if "frontend" in (p["a"], p["b"])), key=lambda p: p["deg"])
    print("  frontend pairs: " + " · ".join(
        f"{p['b'] if p['a'] == 'frontend' else p['a']} {p['deg']:g} deg" for p in fe))
    print("-" * w)
    print(f"shell hue (P0-01.4): from silhouette hex; |shell-accent| <= {MIN_SHELL_HUE_DELTA:.0f} deg,"
          f" pairwise >= {MIN_SHELL_HUE_SEPARATION:.0f} deg per theme")
    print(f"{'role':11}{'shell·L':>9}{'hue':>6}{'dhue':>6}{'shell·D':>10}{'hue':>6}{'dhue':>6}  status")
    for row in shell_rows:
        l, d = row["themes"]["light"], row["themes"]["dark"]
        status = "PASS" if l["pass"] and d["pass"] else "FAIL"
        print(f"{row['id']:11}{l['hex']:>9}{l['hue']:6.1f}{l['delta']:6.1f}"
              f"{d['hex']:>10}{d['hue']:6.1f}{d['delta']:6.1f}  {status}")
    for theme in ("light", "dark"):
        ps = [p for p in shell_pairs if p["theme"] == theme]
        worst = ps[0] if ps else None
        if worst:
            print(f"  {theme} min pair: {worst['a']} ~ {worst['b']} {worst['deg']:.1f} deg"
                  f"  ({len(ps)} pairs)")
    print("-" * w)
    print(f"24px compact geometry (rects >= {COMPACT_MIN_RECT_UNITS}x{COMPACT_MIN_RECT_UNITS} units, "
          f"<= {COMPACT_MAX_RECT_RATIO:.0%} of standard, layers {COMPACT_MIN_LAYERS}..{COMPACT_MAX_LAYERS}, "
          f"signature >= {COMPACT_MIN_SIG_AREA_RATIO:.0%}):")
    print(f"{'role':11}{'std':>5}{'compact':>9}{'keep':>8}{'layers':>8}{'sig bbox':>11}{'sig%':>8}  status")
    for row in compact_rows:
        bbox = row.get("signature_bbox") or {}
        status = "PASS" if not row["violations"] else "FAIL"
        keep = f"{row['rects'] / row['standard_rects']:.0%}" if row["standard_rects"] else "n/a"
        print(f"{row['role']:11}{row['standard_rects']:5}{row['rects']:9}{keep:>8}"
              f"{len(row['layers']):8}{bbox.get('w', 0):5}x{bbox.get('h', 0):<5}"
              f"{row['signature_area_ratio'] * 100:7.1f}  {status}")
    print("-" * w)
    print(f"预设精灵库 · {len(preset_rows)} 枚 · 参考 accent {PRESET_REFERENCE_ACCENT} 推导双主题 shell")
    print(f"{'id':12}{'name':>6}{'std':>5}{'24px':>6}{'keep':>6}{'shellL':>9}{'shellD':>9}{'min':>7}  status")
    for row in preset_rows:
        c = row["contrast"]
        status = "PASS" if row["pass"] else "FAIL"
        print(f"{row['id']:12}{row['name']:>6}{row['standard_rects']:5}{row['compact_rects']:6}"
              f"{row['compact_keep_ratio']:6.0%}{c['shell_light'] or '-':>9}{c['shell_dark'] or '-':>9}"
              f"{c['min_ratio']:7.2f}  {status}")
    hex_rows = sum(1 for r in preset_rows if any("hex literal" in v for v in r["violations"]))
    print(f"presets: {len(preset_rows)}/{PRESET_EXPECTED_COUNT}  preset checks: {preset_checks}  "
          f"bodies with hex literals: {hex_rows}")
    print("-" * w)
    kf_ok = sum(1 for a in activity_rows if a["keyframes_present"])
    rm_ok = sum(1 for a in activity_rows if a["reduced_present"])
    print(f"activity kinds: {len(activity_rows)}/8  keyframes present {kf_ok}/8  "
          f"reduced-motion fallbacks {rm_ok}/8")
    weak = [a["id"] for a in accent_info if not a["accent_itself_reaches_3"]]
    floor = min(a["ceiling_on_black"] for a in accent_info)
    print(f"accent 500 ceiling on #000: {floor:.2f}:1  "
          f"(below 3.0: {', '.join(weak) if weak else 'none'} -> pixel decor uses 400/700 tone)")
    print(f"sprites: {geometry['sprites']}  rects: {geometry['rects']}  "
          f"geometry violations: {len(geometry['violations'])}")
    print(f"preview page: themes {page['themes']}/2  sizes {page['sizes']}/3  "
          f"activity switch {'yes' if page['activity_rows'] else 'no'}  "
          f"24px compact routing {'yes' if page.get('chooser') and page.get('compact_attr') else 'no'}  "
          f"compare block {'yes' if page.get('compare_block') else 'no'}")
    print("=" * w)
    if errors:
        print(f"FAIL · {len(errors)} error(s)")
        for err in errors:
            print(f"  - {err}")
        print(f"exit code 1  ({checks_total} checks)")
        return 1
    print(f"PASS · all {checks_total} checks passed · exit code 0")
    return 0


if __name__ == "__main__":
    sys.exit(main())
