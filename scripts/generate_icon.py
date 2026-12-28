"""Generate a high-resolution Windows 11 Fluent-style 3D glassmorphic app icon (PNG + multi-size ICO)."""

from __future__ import annotations

import io
import math
import os
import struct
import sys
from typing import List, Tuple

from PIL import Image, ImageChops, ImageDraw, ImageFilter


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def _lerp_color(
    c1: Tuple[int, int, int], c2: Tuple[int, int, int], t: float
) -> Tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    return (
        int(round(_lerp(c1[0], c2[0], t))),
        int(round(_lerp(c1[1], c2[1], t))),
        int(round(_lerp(c1[2], c2[2], t))),
    )


def _make_diagonal_gradient(
    size: int,
    c_tl: Tuple[int, int, int],
    c_mid: Tuple[int, int, int],
    c_br: Tuple[int, int, int],
    glow_center: Tuple[float, float] = (0.30, 0.25),
    glow_color: Tuple[int, int, int] = (56, 189, 248),
    glow_strength: float = 0.35,
) -> Image.Image:
    """Create a smooth RGB gradient at a compact resolution and upscale cleanly with bicubic filtering."""
    grid = 256
    img = Image.new("RGB", (grid, grid))
    px = img.load()
    gx, gy = glow_center

    for y in range(grid):
        ny = y / (grid - 1)
        for x in range(grid):
            nx = x / (grid - 1)
            diag = (nx * 0.58 + ny * 0.42)
            if diag < 0.5:
                base = _lerp_color(c_tl, c_mid, diag * 2.0)
            else:
                base = _lerp_color(c_mid, c_br, (diag - 0.5) * 2.0)

            dist = math.hypot(nx - gx, ny - gy)
            glow = max(0.0, 1.0 - dist / 0.68) ** 2 * glow_strength
            px[x, y] = _lerp_color(base, glow_color, glow)

    return img.resize((size, size), Image.Resampling.BICUBIC).convert("RGBA")


def _draw_rounded_triangle(
    canvas_size: int,
    vertices: Tuple[Tuple[float, float], Tuple[float, float], Tuple[float, float]],
    corner_radius: float,
    fill: Tuple[int, int, int, int],
) -> Image.Image:
    """Render a smooth rounded-corner play triangle by inset vertices + thick rounded strokes & vertex discs."""
    layer = Image.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)

    # Compute centroid to inset vertices slightly so outer silhouette matches desired bounds
    cx = sum(v[0] for v in vertices) / 3.0
    cy = sum(v[1] for v in vertices) / 3.0
    inset_verts = []
    for vx, vy in vertices:
        dx, dy = vx - cx, vy - cy
        length = max(math.hypot(dx, dy), 1.0)
        scale = max(0.2, (length - corner_radius * 0.85) / length)
        inset_verts.append((cx + dx * scale, cy + dy * scale))

    draw.polygon(inset_verts, fill=fill)
    r = corner_radius
    for i in range(3):
        x1, y1 = inset_verts[i]
        x2, y2 = inset_verts[(i + 1) % 3]
        draw.line([(x1, y1), (x2, y2)], fill=fill, width=int(round(r * 2)))
        draw.ellipse((x1 - r, y1 - r, x1 + r, y1 + r), fill=fill)

    return layer


def _encode_bmp_dib_ico_frame(img_rgba: Image.Image) -> bytes:
    """Encode an RGBA image (<256x256) as a strict Win32 32-bit BGRA BITMAPINFOHEADER DIB + 1-bit AND mask."""
    w, h = img_rgba.size
    rgba = img_rgba.convert("RGBA")
    raw_rgba = rgba.tobytes()

    # Bottom-up BGRA pixel array
    xor_rows = bytearray()
    and_row_stride = ((w + 31) // 32) * 4
    and_rows = bytearray()

    for y in range(h - 1, -1, -1):
        row_start = y * w * 4
        and_row = bytearray(and_row_stride)
        for x in range(w):
            p = row_start + x * 4
            r, g, b, a = raw_rgba[p], raw_rgba[p + 1], raw_rgba[p + 2], raw_rgba[p + 3]
            xor_rows.extend((b, g, r, a))
            if a == 0:
                and_row[x // 8] |= 1 << (7 - (x % 8))
        and_rows.extend(and_row)

    image_size = len(xor_rows) + len(and_rows)
    # BITMAPINFOHEADER (40 bytes): biHeight is doubled (h * 2) to account for XOR + AND masks in ICO spec
    bih = struct.pack(
        "<IiiHHIIiiII",
        40,          # biSize
        w,           # biWidth
        h * 2,       # biHeight (XOR + AND combined height)
        1,           # biPlanes
        32,          # biBitCount
        0,           # biCompression (BI_RGB)
        image_size,  # biSizeImage
        0,           # biXPelsPerMeter
        0,           # biYPelsPerMeter
        0,           # biClrUsed
        0,           # biClrImportant
    )
    return bih + bytes(xor_rows) + bytes(and_rows)


def _save_win32_standard_ico(master_rgba: Image.Image, ico_path: str) -> None:
    """Write a Visual-Studio-grade Windows .ico: descending sizes, 256=PNG, 128..16=32-bit BGRA DIB."""
    sizes = [256, 128, 64, 48, 32, 24, 16]
    payloads: List[Tuple[int, bytes]] = []

    for dim in sizes:
        frame = master_rgba.resize((dim, dim), Image.Resampling.LANCZOS)
        if dim >= 256:
            buf = io.BytesIO()
            frame.save(buf, format="PNG", optimize=True)
            payloads.append((dim, buf.getvalue()))
        else:
            payloads.append((dim, _encode_bmp_dib_ico_frame(frame)))

    count = len(payloads)
    header = struct.pack("<HHH", 0, 1, count)
    offset = 6 + 16 * count
    dir_entries = bytearray()
    blobs = bytearray()

    for dim, blob in payloads:
        w_byte = 0 if dim >= 256 else dim
        h_byte = 0 if dim >= 256 else dim
        dir_entries.extend(
            struct.pack(
                "<BBBBHHII",
                w_byte,      # bWidth
                h_byte,      # bHeight
                0,           # bColorCount
                0,           # bReserved
                1,           # wPlanes
                32,          # wBitCount
                len(blob),   # dwBytesInRes
                offset,      # dwImageOffset
            )
        )
        blobs.extend(blob)
        offset += len(blob)

    with open(ico_path, "wb") as fp:
        fp.write(header)
        fp.write(dir_entries)
        fp.write(blobs)


def generate_fluent_icon(assets_dir: str) -> None:
    os.makedirs(assets_dir, exist_ok=True)
    S = 1024  # 4x supersampled master canvas
    canvas = Image.new("RGBA", (S, S), (0, 0, 0, 0))

    # 1. Main Video App Tile (Fluent rounded squircle)
    tile_box = (44, 44, 924, 924)
    tile_radius = 204

    # Soft outer ambient shadow under main tile
    tile_shadow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(tile_shadow)
    sdraw.rounded_rectangle(
        (tile_box[0] + 8, tile_box[1] + 22, tile_box[2] + 8, tile_box[3] + 22),
        radius=tile_radius,
        fill=(4, 9, 24, 155),
    )
    tile_shadow = tile_shadow.filter(ImageFilter.GaussianBlur(24))
    canvas = Image.alpha_composite(canvas, tile_shadow)

    # Rich midnight-indigo -> electric sapphire -> deep cyan gradient fill
    bg_grad = _make_diagonal_gradient(
        S,
        c_tl=(15, 23, 58),
        c_mid=(29, 78, 216),
        c_br=(14, 116, 144),
        glow_center=(0.28, 0.22),
        glow_color=(96, 165, 250),
        glow_strength=0.42,
    )
    tile_mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(tile_mask).rounded_rectangle(tile_box, radius=tile_radius, fill=255)

    tile_layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    tile_layer.paste(bg_grad, (0, 0), tile_mask)

    # Subtle top frosted glass sheen arc inside main tile
    sheen = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    sh_draw = ImageDraw.Draw(sheen)
    sh_draw.ellipse((-120, -260, 1020, 470), fill=(255, 255, 255, 26))
    sheen_masked = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    sheen_masked.paste(sheen, (0, 0), tile_mask)
    tile_layer = Image.alpha_composite(tile_layer, sheen_masked)

    # Frosted inner glass media screen card inside the main tile
    inner_glass = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ig_draw = ImageDraw.Draw(inner_glass)
    ig_box = (146, 152, 822, 770)
    ig_draw.rounded_rectangle(
        ig_box,
        radius=120,
        fill=(255, 255, 255, 26),
        outline=(255, 255, 255, 68),
        width=5,
    )
    # Subtle glowing MP4 progress bar accent near bottom of inner media screen
    ig_draw.rounded_rectangle((226, 688, 742, 712), radius=12, fill=(255, 255, 255, 42))
    ig_draw.rounded_rectangle((226, 688, 556, 712), radius=12, fill=(56, 189, 248, 225))
    ig_draw.ellipse((538, 678, 582, 722), fill=(255, 255, 255, 245))
    tile_layer = Image.alpha_composite(tile_layer, inner_glass)

    # Specular 1.5px glass rim around main tile
    ImageDraw.Draw(tile_layer).rounded_rectangle(
        (tile_box[0] + 2, tile_box[1] + 2, tile_box[2] - 2, tile_box[3] - 2),
        radius=tile_radius,
        outline=(255, 255, 255, 92),
        width=6,
    )
    canvas = Image.alpha_composite(canvas, tile_layer)

    # 2. Central Smooth-Cornered 3D White Play Emblem inside media screen
    play_verts = ((385.0, 286.0), (385.0, 588.0), (642.0, 437.0))
    play_shadow = _draw_rounded_triangle(
        S,
        tuple((x + 6, y + 18) for x, y in play_verts),  # type: ignore[arg-type]
        corner_radius=34.0,
        fill=(7, 18, 48, 130),
    ).filter(ImageFilter.GaussianBlur(18))
    canvas = Image.alpha_composite(canvas, play_shadow)

    play_shape = _draw_rounded_triangle(
        S, play_verts, corner_radius=34.0, fill=(255, 255, 255, 255)
    )
    # Tint play triangle with a crisp ice-white -> sky-white vertical sheen
    play_alpha = play_shape.split()[3]
    play_grad = _make_diagonal_gradient(
        S,
        c_tl=(255, 255, 255),
        c_mid=(240, 249, 255),
        c_br=(186, 230, 253),
        glow_center=(0.35, 0.30),
        glow_color=(255, 255, 255),
        glow_strength=0.5,
    )
    play_colored = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    play_colored.paste(play_grad, (0, 0), play_alpha)
    canvas = Image.alpha_composite(canvas, play_colored)

    # 3. Overlapping Bottom-Right Vibrant Emerald-Cyan Download Badge
    bx1, by1, bx2, by2 = 576, 576, 984, 984
    b_cx = (bx1 + bx2) / 2.0
    b_cy = (by1 + by2) / 2.0

    badge_shadow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(badge_shadow).ellipse(
        (bx1 - 6, by1 + 14, bx2 + 6, by2 + 26), fill=(3, 10, 28, 185)
    )
    badge_shadow = badge_shadow.filter(ImageFilter.GaussianBlur(22))
    canvas = Image.alpha_composite(canvas, badge_shadow)

    badge_grad = _make_diagonal_gradient(
        S,
        c_tl=(6, 182, 212),
        c_mid=(16, 185, 129),
        c_br=(5, 150, 105),
        glow_center=(0.68, 0.65),
        glow_color=(110, 231, 183),
        glow_strength=0.45,
    )
    badge_mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(badge_mask).ellipse((bx1, by1, bx2, by2), fill=255)

    badge_layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    badge_layer.paste(badge_grad, (0, 0), badge_mask)
    ImageDraw.Draw(badge_layer).ellipse(
        (bx1 + 3, by1 + 3, bx2 - 3, by2 - 3),
        outline=(255, 255, 255, 175),
        width=8,
    )
    canvas = Image.alpha_composite(canvas, badge_layer)

    # Crisp Bold White Download Arrow + Tray inside the Emerald Badge
    arrow_layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    adraw = ImageDraw.Draw(arrow_layer)

    # Arrow vertical shaft (rounded rectangle)
    shaft_w = 54
    adraw.rounded_rectangle(
        (b_cx - shaft_w / 2, by1 + 84, b_cx + shaft_w / 2, by1 + 244),
        radius=26,
        fill=(255, 255, 255, 255),
    )
    # Smooth rounded downward arrowhead chevron/triangle
    head_tri = _draw_rounded_triangle(
        S,
        ((b_cx - 106, by1 + 198), (b_cx + 106, by1 + 198), (b_cx, by1 + 308)),
        corner_radius=20.0,
        fill=(255, 255, 255, 255),
    )
    arrow_layer = Image.alpha_composite(arrow_layer, head_tri)

    # Bottom pill tray bar
    adraw = ImageDraw.Draw(arrow_layer)
    adraw.rounded_rectangle(
        (b_cx - 102, by1 + 324, b_cx + 102, by1 + 356),
        radius=16,
        fill=(255, 255, 255, 240),
    )

    # Subtle shadow behind white download arrow
    arrow_alpha = arrow_layer.split()[3]
    arrow_sh = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    arrow_sh_mask = ImageChops.offset(arrow_alpha, 0, 10).filter(ImageFilter.GaussianBlur(10))
    arrow_sh.paste((2, 64, 48, 120), (0, 0), arrow_sh_mask)

    canvas = Image.alpha_composite(canvas, arrow_sh)
    canvas = Image.alpha_composite(canvas, arrow_layer)

    # Export high-res PNG (256) and strict Win32 multi-size Windows ICO (256=PNG, 128..16=BGRA DIB)
    png_256 = canvas.resize((256, 256), Image.Resampling.LANCZOS)

    png_path = os.path.join(assets_dir, "app_icon.png")
    png_256.save(png_path, format="PNG")

    ico_path = os.path.join(assets_dir, "app_icon.ico")
    _save_win32_standard_ico(canvas, ico_path)

    print(f"[ICON] Generated crisp PNG: {png_path} ({os.path.getsize(png_path)} bytes)")
    print(f"[ICON] Generated strict Win32 multi-res ICO: {ico_path} ({os.path.getsize(ico_path)} bytes)")


if __name__ == "__main__":
    out_dir = (
        sys.argv[1]
        if len(sys.argv) > 1
        else os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets")
    )
    generate_fluent_icon(out_dir)
