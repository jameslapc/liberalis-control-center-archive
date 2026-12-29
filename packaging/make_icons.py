#!/usr/bin/env python3
# Copyright (C) 2026 jameslapc
# SPDX-License-Identifier: GPL-3.0-or-later
"""Generate every app-icon and installer-art asset from the source SVGs.

Replace packaging/icons/suncomm-control-center.svg (and the small variant),
then run:

    python3 packaging/make_icons.py
"""
from __future__ import annotations

import io
import shutil
import struct
import subprocess
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ICON_DIR = ROOT / "packaging" / "icons"
SOURCE_SVG = ICON_DIR / "suncomm-control-center.svg"
SMALL_SVG = ICON_DIR / "suncomm-control-center-small.svg"
LINUX_DIR = ICON_DIR / "linux" / "hicolor"
WINDOWS_DIR = ROOT / "packaging" / "windows"
MACOS_DIR = ROOT / "packaging" / "macos"
STATIC_BRAND = ROOT / "static" / "brand"

# Classic theme tokens from static/tokens.css
BG = (0x15, 0x15, 0x15, 255)
ELEV = (0x23, 0x23, 0x26, 255)
SURFACE = (0x1B, 0x1B, 0x1E, 255)
TEXT = (0xE6, 0xE6, 0xE6, 255)
ACCENT = (0x4F, 0x8C, 0xFF, 255)
ACCENT_STRONG = (0x6F, 0xA0, 0xFF, 255)
MUTED = (0xA0, 0xA0, 0xA0, 255)

ICO_SIZES = (16, 24, 32, 48, 64, 256)
SMALL_SIZES = {16, 24, 32}
HICOLOR_SIZES = (16, 22, 24, 32, 48, 64, 128, 256, 512)
# ic04/ic05 must be ARGB. PNG payloads in those slots, and in the legacy
# icp4/icp5 slots, are drawn as color noise by Finder at 16 and 32 px.
# Keep the small ARGB chunks first; some Finder paths ignore them at the end.
ICNS_CHUNKS = (
    (b"ic04", 16, "argb"),
    (b"ic05", 32, "argb"),
    (b"ic11", 32, "png"),
    (b"ic12", 64, "png"),
    (b"icp6", 64, "png"),
    (b"ic07", 128, "png"),
    (b"ic13", 256, "png"),
    (b"ic08", 256, "png"),
    (b"ic09", 512, "png"),
    (b"ic14", 512, "png"),
    (b"ic10", 1024, "png"),
)
# Inno Setup 6.7 modern wizard image areas at 100/125/150/200% DPI.
WIZARD_LARGE = ((202, 386), (269, 515), (336, 643), (430, 824))
WIZARD_SMALL = (58, 77, 97, 124)
DMG_SIZE = (660, 400)
# Mid gray so Finder labels stay readable in both appearances:
# black in light mode, white in dark mode.
DMG_BG = (0x76, 0x76, 0x78)
DMG_FOOTER = (0x68, 0x68, 0x6C)
MAC_TILE = 824
MAC_CANVAS = 1024


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)


def write_png_rgba(path: Path, width: int, height: int, pixels: bytes) -> None:
    raw = bytearray()
    stride = width * 4
    for y in range(height):
        raw.append(0)
        raw.extend(pixels[y * stride : (y + 1) * stride])
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + _png_chunk(b"IEND", b"")
    )


def read_png_rgba(path: Path) -> tuple[int, int, bytes]:
    try:
        from PIL import Image
    except ImportError as exc:  # pragma: no cover - generation-time dependency
        raise SystemExit("Pillow is required to generate icons: pip install pillow") from exc
    image = Image.open(path).convert("RGBA")
    return image.size[0], image.size[1], image.tobytes()


def rasterize_svg(svg: Path, size: int, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        import cairosvg

        cairosvg.svg2png(url=str(svg), write_to=str(dest), output_width=size, output_height=size)
        return
    except Exception:
        pass
    chrome = _find_chrome()
    if chrome is None:
        raise SystemExit(
            "Need cairosvg or Chrome/Chromium/Edge to rasterize SVG. "
            "Install with: pip install cairosvg pillow"
        )
    html = dest.with_suffix(".html")
    html.write_text(
        "<!doctype html><html><head><style>"
        f"html,body{{margin:0;padding:0;background:transparent;width:{size}px;height:{size}px;overflow:hidden}}"
        f"img{{display:block;width:{size}px;height:{size}px}}"
        "</style></head><body>"
        f'<img src="{svg.resolve().as_uri()}" width="{size}" height="{size}">'
        "</body></html>",
        encoding="utf-8",
    )
    subprocess.check_call(
        [
            chrome,
            "--headless=new",
            "--disable-gpu",
            "--hide-scrollbars",
            "--default-background-color=00000000",
            f"--window-size={size},{size}",
            f"--screenshot={dest}",
            html.resolve().as_uri(),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    html.unlink(missing_ok=True)


def _find_chrome() -> str | None:
    names = (
        "google-chrome",
        "google-chrome-stable",
        "chromium",
        "chromium-browser",
        "msedge",
        "microsoft-edge",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    )
    for name in names:
        path = shutil.which(name) if not Path(name).is_file() else name
        if path:
            return path
        if Path(name).is_file():
            return name
    return None


def source_for_size(size: int) -> Path:
    if size in SMALL_SIZES and SMALL_SVG.is_file():
        return SMALL_SVG
    return SOURCE_SVG


def render_icon(size: int, dest: Path) -> Path:
    rasterize_svg(source_for_size(size), size, dest)
    return dest


def write_ico(path: Path, pngs: dict[int, Path]) -> None:
    entries = []
    payloads = []
    offset = 6 + 16 * len(ICO_SIZES)
    for size in ICO_SIZES:
        data = pngs[size].read_bytes()
        width = 0 if size >= 256 else size
        entries.append(struct.pack("<BBBBHHII", width, width, 0, 0, 1, 32, len(data), offset))
        payloads.append(data)
        offset += len(data)
    path.write_bytes(struct.pack("<HHH", 0, 1, len(ICO_SIZES)) + b"".join(entries) + b"".join(payloads))


def _icns_rle(data: bytes) -> bytes:
    """ICNS PackBits variant: literals of 1-128, repeats of 3-130."""
    out = bytearray()
    i = 0
    n = len(data)
    while i < n:
        run = 1
        while i + run < n and run < 130 and data[i + run] == data[i]:
            run += 1
        if run >= 3:
            out.append(run + 125)
            out.append(data[i])
            i += run
            continue
        lit = 1
        while i + lit < n and lit < 128:
            if i + lit + 2 < n and data[i + lit] == data[i + lit + 1] == data[i + lit + 2]:
                break
            lit += 1
        out.append(lit - 1)
        out.extend(data[i : i + lit])
        i += lit
    return bytes(out)


def argb_payload(png: Path) -> bytes:
    from PIL import Image

    image = Image.open(png).convert("RGBA")
    pixels = image.tobytes()
    channels = (pixels[3::4], pixels[0::4], pixels[1::4], pixels[2::4])
    return b"ARGB" + b"".join(_icns_rle(channel) for channel in channels)


def write_icns(path: Path, pngs: dict[int, Path]) -> None:
    chunks = []
    for tag, size, kind in ICNS_CHUNKS:
        data = argb_payload(pngs[size]) if kind == "argb" else pngs[size].read_bytes()
        chunks.append(tag + struct.pack(">I", 8 + len(data)) + data)
    body = b"".join(chunks)
    path.write_bytes(b"icns" + struct.pack(">I", 8 + len(body)) + body)


def macos_canvas(src_png: Path, dest: Path, canvas: int = MAC_CANVAS, tile: int = MAC_TILE) -> None:
    from PIL import Image, ImageFilter

    icon = Image.open(src_png).convert("RGBA")
    # Crop away the source SVG padding, then place the tile on Apple's
    # 824/1024 icon grid with a light drop shadow.
    bbox = icon.getbbox()
    if bbox:
        icon = icon.crop(bbox)
    fitted = icon.resize((tile, tile), Image.Resampling.LANCZOS)
    shadow = Image.new("RGBA", (canvas, canvas), (0, 0, 0, 0))
    shade = Image.new("RGBA", (tile, tile), (0, 0, 0, 0))
    alpha = fitted.split()[-1].point(lambda value: int(value * 0.38))
    shade.putalpha(alpha)
    shade = shade.filter(ImageFilter.GaussianBlur(radius=max(8, canvas // 64)))
    origin = (canvas - tile) // 2
    shadow.paste(shade, (origin, origin + max(6, canvas // 85)), shade)
    canvas_img = Image.new("RGBA", (canvas, canvas), (0, 0, 0, 0))
    canvas_img.alpha_composite(shadow)
    canvas_img.alpha_composite(fitted, (origin, origin))
    dest.parent.mkdir(parents=True, exist_ok=True)
    canvas_img.save(dest, "PNG")


def _fill(pixels: bytearray, width: int, height: int, color: tuple[int, int, int, int]) -> None:
    r, g, b, a = color
    for i in range(0, width * height * 4, 4):
        pixels[i : i + 4] = bytes((r, g, b, a))


def _blend(pixels: bytearray, width: int, x: int, y: int, color: tuple[int, int, int, int]) -> None:
    if x < 0 or y < 0 or x >= width:
        return
    idx = (y * width + x) * 4
    if idx < 0 or idx + 3 >= len(pixels):
        return
    sr, sg, sb, sa = color
    if sa == 255:
        pixels[idx : idx + 4] = bytes((sr, sg, sb, 255))
        return
    dr, dg, db, da = pixels[idx : idx + 4]
    out_a = sa + da * (255 - sa) // 255
    if out_a == 0:
        pixels[idx : idx + 4] = b"\x00\x00\x00\x00"
        return
    pixels[idx] = (sr * sa + dr * da * (255 - sa) // 255) // out_a
    pixels[idx + 1] = (sg * sa + dg * da * (255 - sa) // 255) // out_a
    pixels[idx + 2] = (sb * sa + db * da * (255 - sa) // 255) // out_a
    pixels[idx + 3] = out_a


def _paste_icon(pixels: bytearray, canvas_w: int, canvas_h: int, icon: Path, box: tuple[int, int, int, int]) -> None:
    from PIL import Image

    x, y, w, h = box
    image = Image.open(icon).convert("RGBA").resize((w, h), Image.Resampling.LANCZOS)
    data = image.tobytes()
    for iy in range(h):
        for ix in range(w):
            px = x + ix
            py = y + iy
            if px < 0 or py < 0 or px >= canvas_w or py >= canvas_h:
                continue
            src = (iy * w + ix) * 4
            _blend(pixels, canvas_w, px, py, tuple(data[src : src + 4]))  # type: ignore[arg-type]


def write_wizard_large(path: Path, width: int, height: int, icon: Path) -> None:
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (width, height), BG[:3])
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, width, max(6, height // 48)), fill=ACCENT[:3])
    draw.rectangle((0, height - max(10, height // 28), width, height), fill=ELEV[:3])
    icon_size = int(width * 0.62)
    icon_img = Image.open(icon).convert("RGBA").resize((icon_size, icon_size), Image.Resampling.LANCZOS)
    ix = (width - icon_size) // 2
    iy = int(height * 0.18)
    image.paste(icon_img, (ix, iy), icon_img)
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, "BMP")


def write_wizard_small(path: Path, size: int, icon: Path) -> None:
    from PIL import Image

    image = Image.new("RGB", (size, size), BG[:3])
    pad = max(2, size // 16)
    icon_img = Image.open(icon).convert("RGBA").resize((size - pad * 2, size - pad * 2), Image.Resampling.LANCZOS)
    image.paste(icon_img, (pad, pad), icon_img)
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, "BMP")


def write_dmg_background(path: Path, scale: int, icon: Path) -> None:
    from PIL import Image, ImageDraw

    del icon  # The app icon in the window is the tower mark; no background watermark.
    width, height = DMG_SIZE[0] * scale, DMG_SIZE[1] * scale
    image = Image.new("RGB", (width, height), DMG_BG)
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, width, 8 * scale), fill=ACCENT[:3])
    draw.rectangle((0, height - 18 * scale, width, height), fill=DMG_FOOTER)
    # Arrow from the app slot toward Applications, level with the icon centers.
    y = 200 * scale
    x0 = 250 * scale
    x1 = 410 * scale
    draw.line((x0, y, x1, y), fill=ACCENT_STRONG[:3], width=max(4, 6 * scale))
    draw.polygon(
        [(x1, y), (x1 - 22 * scale, y - 14 * scale), (x1 - 22 * scale, y + 14 * scale)],
        fill=ACCENT[:3],
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, "PNG")


def write_bmp_from_png(png: Path, bmp: Path) -> None:
    from PIL import Image

    Image.open(png).convert("RGB").save(bmp, "BMP")


def generate() -> None:
    if not SOURCE_SVG.is_file():
        raise SystemExit(f"Missing source SVG: {SOURCE_SVG}")
    try:
        from PIL import Image  # noqa: F401
    except ImportError as exc:
        raise SystemExit("Pillow is required to generate icons: pip install pillow") from exc

    ICON_DIR.mkdir(parents=True, exist_ok=True)
    work = ICON_DIR / ".work"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir()

    needed = set(ICO_SIZES) | set(HICOLOR_SIZES) | {1024, 128, 256, 64, 48, 32, 16, 24}
    rendered: dict[int, Path] = {}
    for size in sorted(needed):
        rendered[size] = render_icon(size, work / f"icon-{size}.png")

    mac_src = work / "icon-1024.png"
    mac_pngs: dict[int, Path] = {}
    macos_canvas(mac_src, work / "mac-1024.png")
    from PIL import Image

    mac_master = Image.open(work / "mac-1024.png").convert("RGBA")
    for size in (16, 32, 64, 128, 256, 512, 1024):
        dest = work / f"mac-{size}.png"
        if size in SMALL_SIZES:
            # Small iconset slots still use the hand-tuned mark, then sit on
            # the macOS padded canvas so Dock/Finder keep the Apple grid.
            small = Image.open(rendered[size]).convert("RGBA")
            bbox = small.getbbox()
            if bbox:
                small = small.crop(bbox)
            canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
            tile = max(1, round(size * MAC_TILE / MAC_CANVAS))
            fitted = small.resize((tile, tile), Image.Resampling.LANCZOS)
            origin = (size - tile) // 2
            canvas.alpha_composite(fitted, (origin, origin))
            canvas.save(dest, "PNG")
        else:
            mac_master.resize((size, size), Image.Resampling.LANCZOS).save(dest, "PNG")
        mac_pngs[size] = dest

    write_ico(ICON_DIR / "suncomm-control-center.ico", rendered)
    write_icns(ICON_DIR / "suncomm-control-center.icns", mac_pngs)
    shutil.copy2(rendered[256], ICON_DIR / "suncomm-control-center.png")
    shutil.copy2(SOURCE_SVG, ICON_DIR / "suncomm-control-center-scalable.svg")

    if LINUX_DIR.exists():
        shutil.rmtree(LINUX_DIR)
    for size in HICOLOR_SIZES:
        dest = LINUX_DIR / f"{size}x{size}" / "apps" / "suncomm-control-center.png"
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(rendered[size], dest)
    scalable = LINUX_DIR / "scalable" / "apps" / "suncomm-control-center.svg"
    scalable.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(SOURCE_SVG, scalable)

    STATIC_BRAND.mkdir(parents=True, exist_ok=True)
    shutil.copy2(SOURCE_SVG, STATIC_BRAND / "app-icon.svg")
    shutil.copy2(rendered[32], STATIC_BRAND / "favicon-32.png")
    write_ico(STATIC_BRAND / "favicon.ico", rendered)

    WINDOWS_DIR.mkdir(parents=True, exist_ok=True)
    large_files = []
    for width, height in WIZARD_LARGE:
        name = f"wizard-image-{width}x{height}.bmp"
        write_wizard_large(WINDOWS_DIR / name, width, height, rendered[256])
        large_files.append(name)
    small_files = []
    for size in WIZARD_SMALL:
        name = f"wizard-small-{size}.bmp"
        src = rendered[32] if size <= 77 else rendered[128]
        write_wizard_small(WINDOWS_DIR / name, size, src)
        small_files.append(name)
    (WINDOWS_DIR / "wizard-images.txt").write_text(
        "WizardImageFile=" + ",".join(large_files) + "\n"
        "WizardSmallImageFile=" + ",".join(small_files) + "\n",
        encoding="utf-8",
    )

    MACOS_DIR.mkdir(parents=True, exist_ok=True)
    write_dmg_background(MACOS_DIR / "dmg-background.png", 1, rendered[256])
    write_dmg_background(MACOS_DIR / "dmg-background@2x.png", 2, rendered[256])
    from PIL import Image

    one = Image.open(MACOS_DIR / "dmg-background.png").convert("RGB")
    two = Image.open(MACOS_DIR / "dmg-background@2x.png").convert("RGB")
    one.save(
        MACOS_DIR / "dmg-background.tiff",
        save_all=True,
        append_images=[two],
        dpi=(72, 72),
    )

    shutil.rmtree(work)
    print(f"Wrote icons from {SOURCE_SVG.name}")


def main() -> int:
    generate()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
