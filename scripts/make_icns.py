"""Generate a macOS squircle 1024x1024 PNG and .icns bundle from a source image."""

from __future__ import annotations

import argparse
import shutil
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter


def _make_squircle_mask(size: int, radius: int) -> Image.Image:
    """Create a smooth superellipse-like rounded-square alpha mask at 4x supersampling."""
    scale = 4
    s = size * scale
    r = radius * scale
    mask = Image.new("L", (s, s), 0)
    draw = ImageDraw.Draw(mask)
    draw.rounded_rectangle((0, 0, s - 1, s - 1), radius=r, fill=255)
    return mask.resize((size, size), Image.Resampling.LANCZOS)


def build_mac_icon(src_path: Path, out_png: Path, out_icns: Path) -> None:
    """Crop/frame source artwork into a macOS Dock-proportioned squircle .png and .icns."""
    img = Image.open(src_path).convert("RGBA")
    w, h = img.size
    side = min(w, h)
    # Center horizontally; bias slightly toward bottom/center so spiked collar stays cleanly framed
    left = (w - side) // 2
    top = max(0, min(h - side, int((h - side) * 0.55)))
    cropped = img.crop((left, top, left + side, top + side))

    canvas_size = 1024
    tile_size = 824
    pad = (canvas_size - tile_size) // 2
    corner_radius = 185

    tile = cropped.resize((tile_size, tile_size), Image.Resampling.LANCZOS)
    mask = _make_squircle_mask(tile_size, corner_radius)

    # Soft macOS Dock drop shadow behind the squircle tile
    shadow_layer = Image.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))
    shadow_alpha = mask.point(lambda a: int(a * 0.48))
    shadow_fill = Image.new("RGBA", (tile_size, tile_size), (0, 0, 0, 255))
    shadow_fill.putalpha(shadow_alpha)
    shadow_layer.paste(shadow_fill, (pad, pad + 14))
    shadow_layer = shadow_layer.filter(ImageFilter.GaussianBlur(radius=22))

    # Apply squircle mask and subtle inner highlight rim
    framed = Image.new("RGBA", (tile_size, tile_size), (0, 0, 0, 0))
    framed.paste(tile, (0, 0), mask)

    rim = Image.new("RGBA", (tile_size, tile_size), (0, 0, 0, 0))
    rim_draw = ImageDraw.Draw(rim)
    rim_draw.rounded_rectangle(
        (2, 2, tile_size - 3, tile_size - 3),
        radius=corner_radius - 2,
        outline=(255, 255, 255, 38),
        width=3,
    )
    rim_alpha = ImageChops.multiply(rim.split()[3], mask)
    rim.putalpha(rim_alpha)
    framed = Image.alpha_composite(framed, rim)

    final_img = Image.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))
    final_img = Image.alpha_composite(final_img, shadow_layer)
    final_img.paste(framed, (pad, pad), framed)

    out_png.parent.mkdir(parents=True, exist_ok=True)
    final_img.save(out_png, format="PNG")

    with tempfile.TemporaryDirectory() as td:
        iconset = Path(td) / "AppIcon.iconset"
        iconset.mkdir()
        sizes = [
            (16, "icon_16x16.png"),
            (32, "icon_16x16@2x.png"),
            (32, "icon_32x32.png"),
            (64, "icon_32x32@2x.png"),
            (128, "icon_128x128.png"),
            (256, "icon_128x128@2x.png"),
            (256, "icon_256x256.png"),
            (512, "icon_256x256@2x.png"),
            (512, "icon_512x512.png"),
            (1024, "icon_512x512@2x.png"),
        ]
        for px, name in sizes:
            resized = final_img.resize((px, px), Image.Resampling.LANCZOS)
            resized.save(iconset / name, format="PNG")

        out_icns.parent.mkdir(parents=True, exist_ok=True)
        iconutil = shutil.which("iconutil") or "/usr/bin/iconutil"
        subprocess.run([iconutil, "-c", "icns", str(iconset), "-o", str(out_icns)], check=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Build macOS squircle PNG and .icns icon")
    parser.add_argument("--src", required=True, type=Path)
    parser.add_argument("--out-png", required=True, type=Path)
    parser.add_argument("--out-icns", required=True, type=Path)
    args = parser.parse_args()
    build_mac_icon(args.src, args.out_png, args.out_icns)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
