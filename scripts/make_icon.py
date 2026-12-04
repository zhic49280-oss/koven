"""生成仓库自用应用图标（纯标准库，不联网、不依赖 Pillow）。

输出：``apps/desktop/build/icon.ico``（256×256，PNG 压缩的 ICO 条目）。
图案：深蓝底 + 三个青色/蓝色节点组成的「swarm」三角，白色连线。
electron-builder / rcedit 都接受 PNG-in-ICO（Vista+ 格式；NSIS 安装器已废弃，不再需要安装包图标）。
"""

from __future__ import annotations

import math
import struct
import sys
import zlib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = REPO_ROOT / "apps" / "desktop" / "build" / "icon.ico"

SIZE = 256
RADIUS = 46


def _segment_distance(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    abx, aby = bx - ax, by - ay
    length_sq = abx * abx + aby * aby
    if length_sq == 0:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * abx + (py - ay) * aby) / length_sq))
    return math.hypot(px - (ax + t * abx), py - (ay + t * aby))


def render_rgba() -> bytearray:
    """纵向渐变底（#0B1220 → #12233D），圆角外透明，节点 + 连线。"""
    nodes = [(80.0, 176.0), (180.0, 156.0), (128.0, 66.0)]
    node_colors = [(56, 189, 248), (99, 102, 241), (34, 211, 238)]
    node_radius = 22.0
    line_width = 7.0

    rows = bytearray()
    for y in range(SIZE):
        rows.append(0)  # PNG filter: None
        for x in range(SIZE):
            # 圆角矩形 alpha
            cx = min(max(x, RADIUS), SIZE - 1 - RADIUS)
            cy = min(max(y, RADIUS), SIZE - 1 - RADIUS)
            outside = math.hypot(x - cx, y - cy) - RADIUS
            if outside > 0:
                rows.extend((0, 0, 0, 0))
                continue

            t = y / (SIZE - 1)
            r = round(11 + (18 - 11) * t)
            g = round(18 + (35 - 18) * t)
            b = round(32 + (61 - 32) * t)

            # 连线：先画线再画节点，节点覆盖交点
            for i in range(3):
                ax, ay = nodes[i]
                bx, by = nodes[(i + 1) % 3]
                if _segment_distance(x, y, ax, ay, bx, by) <= line_width:
                    r, g, b = 148, 163, 184

            for i, (nx, ny) in enumerate(nodes):
                distance = math.hypot(x - nx, y - ny)
                if distance <= node_radius:
                    nr, ng, nb = node_colors[i]
                    # 轻微内发光：边缘混入白色
                    edge = max(0.0, min(1.0, 1.0 - distance / node_radius))
                    mix = 0.35 * edge
                    r = round(nr * (1 - mix) + 255 * mix)
                    g = round(ng * (1 - mix) + 255 * mix)
                    b = round(nb * (1 - mix) + 255 * mix)

            alpha = 255
            if outside > -1.5:  # 1.5px 抗锯齿边
                alpha = round(255 * max(0.0, min(1.0, 1.0 + outside / 1.5)))
            rows.extend((r, g, b, alpha))
    return rows


def png_bytes(raw: bytearray) -> bytes:
    def chunk(tag: bytes, payload: bytes) -> bytes:
        return (
            struct.pack(">I", len(payload))
            + tag
            + payload
            + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", SIZE, SIZE, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
        + chunk(b"IEND", b"")
    )


def ico_bytes(png: bytes) -> bytes:
    # ICONDIR + 单个 256×256 条目（宽/高字段 0 表示 256）。
    header = struct.pack("<HHH", 0, 1, 1)
    entry = struct.pack(
        "<BBBBHHII",
        0,  # width 256
        0,  # height 256
        0,  # color count
        0,  # reserved
        1,  # planes
        32,  # bit count
        len(png),
        6 + 16,  # image offset
    )
    return header + entry + png


def main(argv: list[str]) -> int:
    out = Path(argv[1]).resolve() if len(argv) > 1 else DEFAULT_OUT
    out.parent.mkdir(parents=True, exist_ok=True)
    data = ico_bytes(png_bytes(render_rgba()))
    out.write_bytes(data)
    print(f"[icon] wrote {out} ({len(data)} bytes, {SIZE}x{SIZE} PNG-in-ICO)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
