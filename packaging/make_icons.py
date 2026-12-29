#!/usr/bin/env python3
# Copyright (C) 2026 jameslapc
# SPDX-License-Identifier: GPL-3.0-or-later
"""Write a simple PNG and ICO for the GUI installers."""
from __future__ import annotations

import struct
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "packaging" / "icons"


def _chunk(tag: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)


def write_png(path: Path, size: int = 128) -> None:
    rows = []
    for y in range(size):
        row = bytearray([0])
        for x in range(size):
            # Dark rounded square with a light router bar, matching the SVG mark.
            edge = x < 8 or y < 8 or x >= size - 8 or y >= size - 8
            bar = 40 <= y <= 88 and 20 <= x <= size - 20
            if edge:
                row.extend((0, 0, 0, 0))
            elif bar:
                row.extend((207, 207, 207, 255))
            else:
                row.extend((27, 27, 30, 255))
        rows.append(bytes(row))
    raw = b"".join(rows)
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw, 9)) + _chunk(b"IEND", b"")
    path.write_bytes(png)


def write_ico(path: Path, png_path: Path) -> None:
    png = png_path.read_bytes()
    # ICO with one PNG image. Width/height 0 means 256; we use 128.
    header = struct.pack("<HHH", 0, 1, 1)
    entry = struct.pack("<BBBBHHII", 128, 128, 0, 0, 1, 32, len(png), 22)
    path.write_bytes(header + entry + png)


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    png = OUT / "liberalis-control-center.png"
    ico = OUT / "liberalis-control-center.ico"
    write_png(png)
    write_ico(ico, png)
    print(f"Wrote {png}")
    print(f"Wrote {ico}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
