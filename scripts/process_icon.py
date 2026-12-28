"""Convert a raw square icon PNG into a smooth anti-aliased rounded-squircle PNG + multi-size Windows ICO."""

from __future__ import annotations

import os
import sys
from PIL import Image, ImageChops, ImageDraw


def _autocrop_whitespace_borders(img: Image.Image) -> Image.Image:
    """If the generated artwork has an outer solid white/light margin around a squircle, trim cleanly."""
    rgb = img.convert("RGB")
    w, h = rgb.size
    # Sample 4 corners; only trim if all 4 corners are near-white (>240)
    corners = [
        rgb.getpixel((2, 2)),
        rgb.getpixel((w - 3, 2)),
        rgb.getpixel((2, h - 3)),
        rgb.getpixel((w - 3, h - 3)),
    ]
    if all(min(c) > 238 for c in corners):
        bg = Image.new("RGB", (w, h), (255, 255, 255))
        diff = ImageChops.difference(rgb, bg)
        bbox = diff.point(lambda p: 255 if p > 18 else 0).getbbox()
        if bbox:
            bw = bbox[2] - bbox[0]
            bh = bbox[3] - bbox[1]
            if bw > w * 0.55 and bh > h * 0.55:
                side = max(bw, bh)
                cx = (bbox[0] + bbox[2]) // 2
                cy = (bbox[1] + bbox[3]) // 2
                half = side // 2
                left = max(0, cx - half)
                top = max(0, cy - half)
                right = min(w, left + side)
                bottom = min(h, top + side)
                return img.crop((left, top, right, bottom))
    # Ensure square center crop
    side = min(w, h)
    left = (w - side) // 2
    top = (h - side) // 2
    return img.crop((left, top, left + side, top + side))


def _apply_rounded_squircle_mask(img: Image.Image, size: int = 512) -> Image.Image:
    """Apply a 4x supersampled anti-aliased Windows 11 rounded-square mask + subtle rim highlight."""
    img_resized = img.convert("RGBA").resize((size, size), Image.Resampling.LANCZOS)

    ss = size * 4
    radius = int(ss * 0.225)  # Windows 11 / modern squircle corner radius (~22.5%)
    mask_hi = Image.new("L", (ss, ss), 0)
    draw = ImageDraw.Draw(mask_hi)
    draw.rounded_rectangle((4, 4, ss - 5, ss - 5), radius=radius, fill=255)
    mask = mask_hi.resize((size, size), Image.Resampling.LANCZOS)

    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(img_resized, (0, 0), mask)

    # Subtle 1px inner glass border for crisp contrast on both dark and light Windows taskbars
    overlay_hi = Image.new("RGBA", (ss, ss), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay_hi)
    odraw.rounded_rectangle(
        (6, 6, ss - 7, ss - 7),
        radius=radius,
        outline=(255, 255, 255, 48),
        width=6,
    )
    overlay = overlay_hi.resize((size, size), Image.Resampling.LANCZOS)
    return Image.alpha_composite(out, overlay)


def build_icons(source_png: str, assets_dir: str) -> None:
    os.makedirs(assets_dir, exist_ok=True)
    raw = Image.open(source_png)
    cropped = _autocrop_whitespace_borders(raw)
    master = _apply_rounded_squircle_mask(cropped, size=512)

    png_256 = master.resize((256, 256), Image.Resampling.LANCZOS)
    png_path = os.path.join(assets_dir, "app_icon.png")
    png_256.save(png_path, format="PNG")

    ico_path = os.path.join(assets_dir, "app_icon.ico")
    ico_sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    master.save(ico_path, format="ICO", sizes=ico_sizes)

    print(f"[ICON] Saved PNG: {png_path} ({os.path.getsize(png_path)} bytes)")
    print(f"[ICON] Saved ICO: {ico_path} ({os.path.getsize(ico_path)} bytes)")


if __name__ == "__main__":
    if len(sys.argv) < 3:
        raise SystemExit("Usage: python process_icon.py <source_png> <assets_dir>")
    build_icons(sys.argv[1], sys.argv[2])
