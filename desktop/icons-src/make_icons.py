"""Generate placeholder icons with the stdlib only (no Pillow).

app-icon.png: 1024x1024 green rounded square with a white "C" ring.
tray-template.png: 44x44 black-on-transparent ring (macOS template image).
Run: python3 icons-src/make_icons.py && pnpm tauri icon icons-src/app-icon.png
"""

import math
import struct
import sys
import zlib
from pathlib import Path


def png(path: Path, w: int, h: int, pixel) -> None:
    rows = bytearray()
    for y in range(h):
        rows.append(0)
        for x in range(w):
            rows.extend(pixel(x + 0.5, y + 0.5))

    def chunk(t: bytes, d: bytes) -> bytes:
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)

    data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
    data += chunk(b"IDAT", zlib.compress(bytes(rows), 9)) + chunk(b"IEND", b"")
    path.write_bytes(data)


def ring(x, y, cx, cy, r_out, r_in, gap_deg):
    d = math.hypot(x - cx, y - cy)
    if not (r_in <= d <= r_out):
        return False
    ang = math.degrees(math.atan2(y - cy, x - cx))  # 0 = right
    return abs(ang) > gap_deg  # opening on the right makes a "C"


def rounded(x, y, size, radius):
    cx = min(max(x, radius), size - radius)
    cy = min(max(y, radius), size - radius)
    return math.hypot(x - cx, y - cy) <= radius


def main() -> None:
    root = Path(__file__).parent
    S = 1024
    green = (30, 77, 43, 255)
    gold = (200, 195, 114, 255)

    def app(x, y):
        if not rounded(x, y, S, 200):
            return (0, 0, 0, 0)
        if ring(x, y, S / 2, S / 2, 330, 210, 40):
            return (255, 255, 255, 255)
        if math.hypot(x - S / 2, y - S / 2) <= 70:
            return gold
        return green

    png(root / "app-icon.png", S, S, app)

    T = 44

    def tray(x, y):
        on = ring(x, y, T / 2, T / 2, 19, 12, 40) or math.hypot(x - T / 2, y - T / 2) <= 4.5
        return (0, 0, 0, 255) if on else (0, 0, 0, 0)

    out = Path(sys.argv[1]) if len(sys.argv) > 1 else root.parent / "src-tauri" / "icons"
    out.mkdir(parents=True, exist_ok=True)
    png(out / "tray-template.png", T, T, tray)


if __name__ == "__main__":
    main()
