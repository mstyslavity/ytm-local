"""Generate macOS (.icns + 1024px PNG) and Android adaptive/legacy launcher icons from a source image."""

from __future__ import annotations

import argparse
from collections import deque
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


def _strip_border_color(img: Image.Image, target_rgb: tuple[int, int, int], tol: int) -> Image.Image:
    """BFS flood-fill from image edges to turn contiguous border color transparent cleanly."""
    rgba = img.convert("RGBA")
    w, h = rgba.size
    px = rgba.load()
    tr, tg, tb = target_rgb
    visited = bytearray(w * h)
    q: deque[tuple[int, int]] = deque()

    def matches(x: int, y: int) -> bool:
        r, g, b, a = px[x, y]
        if a == 0:
            return False
        return max(abs(r - tr), abs(g - tg), abs(b - tb)) <= tol

    for x in range(w):
        for y in (0, h - 1):
            idx = y * w + x
            if not visited[idx] and matches(x, y):
                visited[idx] = 1
                q.append((x, y))
    for y in range(h):
        for x in (0, w - 1):
            idx = y * w + x
            if not visited[idx] and matches(x, y):
                visited[idx] = 1
                q.append((x, y))

    while q:
        cx, cy = q.popleft()
        px[cx, cy] = (0, 0, 0, 0)
        for nx, ny in ((cx - 1, cy), (cx + 1, cy), (cx, cy - 1), (cx, cy + 1)):
            if 0 <= nx < w and 0 <= ny < h:
                idx = ny * w + nx
                if not visited[idx] and matches(nx, ny):
                    visited[idx] = 1
                    q.append((nx, ny))

    return rgba


def _prepare_clean_source(src_path: Path) -> tuple[Image.Image, Image.Image, tuple[int, int, int]]:
    """
    Load uploaded icon, trim outer rounded white corners cleanly (inset inside the uniform squircle interior),
    isolate the foreground subject with zero halo artifacts, and return:
      1. `tile_img`: full-bleed square over uniform backdrop (proportionally framed)
      2. `subject_crop`: isolated transparent-background foreground artwork
      3. `bg_rgb`: exact RGB of the background
    """
    raw = Image.open(src_path).convert("RGBA")
    w, h = raw.size
    # Sample uniform backdrop color inside top/side margin away from rounded corners & subject
    sample_pt = (w // 2, max(0, int(h * 0.08)))
    sr, sg, sb, _ = raw.getpixel(sample_pt)
    bg_rgb = (sr, sg, sb)

    # Check if corners have white outside a uniform rounded square; inset crop into uniform interior
    cr, cg, cb, _ = raw.getpixel((0, 0))
    if min(cr, cg, cb) >= 230:
        margin_x = int(w * 0.11)
        margin_y = int(h * 0.11)
        interior = raw.crop((margin_x, margin_y, w - margin_x, h - margin_y))
    else:
        interior = raw

    subject_rgba = _strip_border_color(interior, bg_rgb, tol=24)

    # Clean tiny disconnected edge specks if any, then crop tight around the subject
    sbbox = subject_rgba.getbbox()
    if sbbox:
        sx0, sy0, sx1, sy1 = sbbox
        subject_crop = subject_rgba.crop((sx0, sy0, sx1, sy1))
    else:
        subject_crop = subject_rgba

    # Reconstruct full-bleed square tile over clean uniform bg_rgb with balanced 12% margin
    side = max(subject_crop.width, subject_crop.height)
    pad_frac = 0.12
    tile_s = int(round(side * (1.0 + pad_frac * 2)))
    tile_img = Image.new("RGBA", (tile_s, tile_s), (*bg_rgb, 255))
    ox = (tile_s - subject_crop.width) // 2
    oy = (tile_s - subject_crop.height) // 2
    tile_img.paste(subject_crop, (ox, oy), subject_crop)

    return tile_img, subject_crop, bg_rgb


def build_mac_icon(src_path: Path, out_png: Path, out_icns: Path) -> tuple[Image.Image, Image.Image, tuple[int, int, int]]:
    """Build macOS Dock-proportioned squircle .png and .icns with clean transparency outside rounded corners."""
    tile_full, subject_crop, bg_rgb = _prepare_clean_source(src_path)

    canvas_size = 1024
    tile_size = 824
    pad = (canvas_size - tile_size) // 2
    corner_radius = 185

    tile = tile_full.resize((tile_size, tile_size), Image.Resampling.LANCZOS)
    mask = _make_squircle_mask(tile_size, corner_radius)

    shadow_layer = Image.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))
    shadow_alpha = mask.point(lambda a: int(a * 0.45))
    shadow_fill = Image.new("RGBA", (tile_size, tile_size), (0, 0, 0, 255))
    shadow_fill.putalpha(shadow_alpha)
    shadow_layer.paste(shadow_fill, (pad, pad + 14))
    shadow_layer = shadow_layer.filter(ImageFilter.GaussianBlur(radius=22))

    framed = Image.new("RGBA", (tile_size, tile_size), (0, 0, 0, 0))
    framed.paste(tile, (0, 0), mask)

    rim = Image.new("RGBA", (tile_size, tile_size), (0, 0, 0, 0))
    rim_draw = ImageDraw.Draw(rim)
    rim_draw.rounded_rectangle(
        (2, 2, tile_size - 3, tile_size - 3),
        radius=corner_radius - 2,
        outline=(255, 255, 255, 36),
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

    return tile_full, subject_crop, bg_rgb


def build_android_icons(res_dir: Path, tile_full: Image.Image, subject_crop: Image.Image, bg_rgb: tuple[int, int, int]) -> None:
    """Generate Android Adaptive Icon (mipmap-anydpi-v26) + legacy mipmap ic_launcher & ic_launcher_round PNGs."""
    # 1. Foreground transparent layer centered inside 62% safe-zone of 108dp adaptive grid
    def make_fg(px: int) -> Image.Image:
        canvas = Image.new("RGBA", (px, px), (0, 0, 0, 0))
        safe = int(round(px * 0.62))
        sw, sh = subject_crop.size
        scale = min(safe / sw, safe / sh)
        nw, nh = max(1, int(round(sw * scale))), max(1, int(round(sh * scale)))
        fg_art = subject_crop.resize((nw, nh), Image.Resampling.LANCZOS)
        canvas.paste(fg_art, ((px - nw) // 2, (px - nh) // 2), fg_art)
        return canvas

    def make_legacy_round(px: int) -> Image.Image:
        bg = tile_full.resize((px, px), Image.Resampling.LANCZOS)
        mask = Image.new("L", (px * 4, px * 4), 0)
        ImageDraw.Draw(mask).ellipse((0, 0, px * 4 - 1, px * 4 - 1), fill=255)
        mask = mask.resize((px, px), Image.Resampling.LANCZOS)
        out = Image.new("RGBA", (px, px), (0, 0, 0, 0))
        out.paste(bg, (0, 0), mask)
        return out

    def make_legacy_square(px: int) -> Image.Image:
        bg = tile_full.resize((px, px), Image.Resampling.LANCZOS)
        mask = _make_squircle_mask(px, int(round(px * 0.20)))
        out = Image.new("RGBA", (px, px), (0, 0, 0, 0))
        out.paste(bg, (0, 0), mask)
        return out

    densities = {
        "mdpi": (48, 108),
        "hdpi": (72, 162),
        "xhdpi": (96, 216),
        "xxhdpi": (144, 324),
        "xxxhdpi": (192, 432),
    }
    for dens, (legacy_px, fg_px) in densities.items():
        d_dir = res_dir / f"mipmap-{dens}"
        d_dir.mkdir(parents=True, exist_ok=True)
        make_legacy_square(legacy_px).save(d_dir / "ic_launcher.png", format="PNG")
        make_legacy_round(legacy_px).save(d_dir / "ic_launcher_round.png", format="PNG")
        make_fg(fg_px).save(d_dir / "ic_launcher_foreground.png", format="PNG")

    anydpi = res_dir / "mipmap-anydpi-v26"
    anydpi.mkdir(parents=True, exist_ok=True)
    adaptive_xml = """<?xml version="1.0" encoding="utf-8"?>
<adaptive-icon xmlns:android="http://schemas.android.com/apk/res/android">
    <background android:drawable="@color/ic_launcher_background" />
    <foreground android:drawable="@mipmap/ic_launcher_foreground" />
    <monochrome android:drawable="@mipmap/ic_launcher_foreground" />
</adaptive-icon>
"""
    (anydpi / "ic_launcher.xml").write_text(adaptive_xml, encoding="utf-8")
    (anydpi / "ic_launcher_round.xml").write_text(adaptive_xml, encoding="utf-8")

    hex_bg = f"#{bg_rgb[0]:02X}{bg_rgb[1]:02X}{bg_rgb[2]:02X}"
    values_dir = res_dir / "values"
    values_dir.mkdir(parents=True, exist_ok=True)
    (values_dir / "colors.xml").write_text(
        f'<?xml version="1.0" encoding="utf-8"?>\n<resources>\n    <color name="ic_launcher_background">{hex_bg}</color>\n</resources>\n',
        encoding="utf-8",
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Build macOS and Android icons")
    parser.add_argument("--src", required=True, type=Path)
    parser.add_argument("--out-png", required=True, type=Path)
    parser.add_argument("--out-icns", required=True, type=Path)
    parser.add_argument("--android-res", type=Path, default=None)
    args = parser.parse_args()
    tile_full, subject_crop, bg_rgb = build_mac_icon(args.src, args.out_png, args.out_icns)
    if args.android_res is not None:
        build_android_icons(args.android_res, tile_full, subject_crop, bg_rgb)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
