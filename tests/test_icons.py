# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 jameslapc
"""App icon sources and generated installer artwork."""
from __future__ import annotations

import struct
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ICONS = ROOT / "packaging" / "icons"


def png_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise AssertionError(f"{path} is not a PNG")
    width, height = struct.unpack(">II", data[16:24])
    return width, height


def ico_sizes(path: Path) -> set[int]:
    data = path.read_bytes()
    reserved, kind, count = struct.unpack_from("<HHH", data, 0)
    if reserved != 0 or kind != 1:
        raise AssertionError(f"{path} is not an ICO")
    sizes = set()
    for index in range(count):
        width, height = struct.unpack_from("<BB", data, 6 + index * 16)
        sizes.add(256 if width == 0 else width)
        if height not in (0, width) and not (width == 0 and height == 0):
            raise AssertionError(f"{path} has a non-square layer")
    return sizes


def icns_chunks(path: Path) -> list[tuple[bytes, bytes]]:
    data = path.read_bytes()
    if data[:4] != b"icns":
        raise AssertionError(f"{path} is not an ICNS")
    offset = 8
    chunks = []
    while offset + 8 <= len(data):
        tag = data[offset : offset + 4]
        length = struct.unpack(">I", data[offset + 4 : offset + 8])[0]
        if length < 8 or offset + length > len(data):
            raise AssertionError(f"{path} has a truncated chunk")
        chunks.append((tag, data[offset + 8 : offset + length]))
        offset += length
    return chunks


def icns_types(path: Path) -> set[bytes]:
    return {tag for tag, _payload in icns_chunks(path)}


def argb_size(payload: bytes) -> tuple[int, int]:
    if payload[:4] != b"ARGB":
        raise AssertionError("small ICNS chunk is not ARGB")
    for size in (16, 32):
        try:
            offset = 4
            pixels = size * size
            for _channel in range(4):
                decoded = bytearray()
                while len(decoded) < pixels:
                    control = payload[offset]
                    offset += 1
                    if control >= 0x80:
                        decoded.extend(bytes([payload[offset]]) * (control - 125))
                        offset += 1
                    else:
                        count = control + 1
                        decoded.extend(payload[offset : offset + count])
                        offset += count
                if len(decoded) != pixels:
                    raise AssertionError("channel overrun")
            if offset == len(payload):
                return size, size
        except (AssertionError, IndexError):
            continue
    raise AssertionError("ARGB payload did not decode as 16x16 or 32x32")


def bmp_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    if data[:2] != b"BM":
        raise AssertionError(f"{path} is not a BMP")
    width, height = struct.unpack_from("<ii", data, 18)
    return width, abs(height)


class TestIconAssets(unittest.TestCase):
    def test_source_svgs_exist_and_use_brand_colors(self):
        main = (ICONS / "suncomm-control-center.svg").read_text(encoding="utf-8")
        small = (ICONS / "suncomm-control-center-small.svg").read_text(encoding="utf-8")
        for text in (main, small):
            self.assertIn("#151515", text)
            self.assertIn("#e0218a", text)
            self.assertIn("#00c2e0", text)
            self.assertIn("#e6e6e6", text)
            self.assertIn("Liberalis Control Center", text)
            self.assertNotIn("Suncomm Control Center", text)
            self.assertNotIn("ASUS", text)
            self.assertNotIn("ROG", text)
            self.assertNotIn("Quectel", text)
            self.assertNotIn("#4f8cff", text)
        self.assertIn("#7b2ff7", main)
        self.assertIn("opacity=\".6\"", main)
        self.assertNotIn("opacity=\".6\"", small)

    def test_windows_ico_has_required_layers(self):
        path = ICONS / "suncomm-control-center.ico"
        self.assertTrue(path.is_file())
        self.assertEqual(ico_sizes(path), {16, 24, 32, 48, 64, 256})

    def test_macos_icns_has_iconset_sizes_through_1024(self):
        path = ICONS / "suncomm-control-center.icns"
        self.assertTrue(path.is_file())
        tags = icns_types(path)
        for tag in (b"ic04", b"ic05", b"icp6", b"ic07", b"ic08", b"ic09", b"ic10", b"ic11", b"ic12", b"ic13", b"ic14"):
            self.assertIn(tag, tags)
        self.assertNotIn(b"icp4", tags)
        self.assertNotIn(b"icp5", tags)
        chunks = dict(icns_chunks(path))
        self.assertEqual(argb_size(chunks[b"ic04"]), (16, 16))
        self.assertEqual(argb_size(chunks[b"ic05"]), (32, 32))
        # Finder uses the first matching small representation for the volume icon.
        self.assertEqual([tag for tag, _payload in icns_chunks(path)[:2]], [b"ic04", b"ic05"])

    def test_linux_hicolor_pngs_and_scalable_svg(self):
        hicolor = ICONS / "linux" / "hicolor"
        for size in (16, 22, 24, 32, 48, 64, 128, 256, 512):
            path = hicolor / f"{size}x{size}" / "apps" / "suncomm-control-center.png"
            self.assertTrue(path.is_file(), path)
            self.assertEqual(png_size(path), (size, size))
        svg = hicolor / "scalable" / "apps" / "suncomm-control-center.svg"
        self.assertTrue(svg.is_file())
        self.assertEqual(png_size(ICONS / "suncomm-control-center.png"), (256, 256))

    def test_in_app_favicon_and_window_icons_exist(self):
        brand = ROOT / "static" / "brand"
        self.assertTrue((brand / "app-icon.svg").is_file())
        self.assertEqual(png_size(brand / "favicon-32.png"), (32, 32))
        self.assertEqual(ico_sizes(brand / "favicon.ico"), {16, 24, 32, 48, 64, 256})
        html = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
        self.assertIn("brand/app-icon.svg", html)
        self.assertIn("brand/favicon.ico", html)

    def test_windows_wizard_images_have_dpi_sizes(self):
        windows = ROOT / "packaging" / "windows"
        for width, height in ((202, 386), (269, 515), (336, 643), (430, 824)):
            path = windows / f"wizard-image-{width}x{height}.bmp"
            self.assertTrue(path.is_file(), path)
            self.assertEqual(bmp_size(path), (width, height))
        for size in (58, 77, 97, 124):
            path = windows / f"wizard-small-{size}.bmp"
            self.assertTrue(path.is_file(), path)
            self.assertEqual(bmp_size(path), (size, size))
        iss = (windows / "suncomm.iss").read_text(encoding="utf-8")
        self.assertIn("WizardImageFile=wizard-image-202x386.bmp", iss)
        self.assertIn("WizardSmallImageFile=wizard-small-58.bmp", iss)
        self.assertIn("LicenseFile=", iss)
        self.assertIn("PrivilegesRequired=lowest", iss)
        self.assertIn("Also delete your Liberalis Control Center settings?", iss)
        self.assertIn("AppName=Liberalis Control Center", iss)
        self.assertIn("PURGESETTINGS", iss)

    def test_macos_dmg_backgrounds_exist(self):
        macos = ROOT / "packaging" / "macos"
        self.assertEqual(png_size(macos / "dmg-background.png"), (660, 400))
        self.assertEqual(png_size(macos / "dmg-background@2x.png"), (1320, 800))
        self.assertTrue((macos / "dmg-background.tiff").is_file())
        settings = (macos / "dmg_settings.py").read_text(encoding="utf-8")
        self.assertIn("hide_extensions = []", settings)
        self.assertIn("icon_locations", settings)
        self.assertIn("Applications", settings)
        self.assertNotIn("Path(__file__)", settings)
        self.assertIn("SUNCOMM_DMG_APP", settings)
        self.assertIn("window_rect = ((200, 120), (660, 432))", settings)
        self.assertIn("(160, 200)", settings)
        self.assertIn("(500, 200)", settings)
        self.assertIn("hide = extra_names", settings)
        maker = (ROOT / "packaging" / "make_icons.py").read_text(encoding="utf-8")
        self.assertIn("DMG_BG = (0x76, 0x76, 0x78)", maker)
        self.assertNotIn("Soft watermark", maker)
        self.assertNotIn("faded", maker)
        ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        self.assertIn("macos_dmg_window_light.png", ci)
        self.assertIn("macos_dmg_window_dark.png", ci)
        self.assertIn("set dark mode to", ci)


if __name__ == "__main__":
    unittest.main()
